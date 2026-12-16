"""Read models and demo reset for the 050 admin API (spec 050 §2.2, §3.2, §3.3).

Everything here reads stored records only: 010 ``notices``/``notice_snapshots``/
``notice_versions``/``extraction_runs``/``notice_events``, 020 ``eligibilities``, 030
``sent_alerts``/``bot_contacts`` and 050 ``job_runs``. No LLM, network or rules-engine call
(REQ-050-3): quote checks come from the stored ``VerificationIssue`` list (REQ-050-2) and
eligibility aggregates from the stored evaluations.

Responses carry aggregates only. No telegram user id, profile value, ``threshold``,
``user_value``, recipient or message text leaves this module (REQ-050-4·11).
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, delete, func, select
from sqlmodel import Session, col
from sqlmodel import select as orm_select

from app.agent.inflight import InflightRow
from app.agent.memory import AgentTurnRow, user_session_keys
from app.agent.tracing import AgentRunRow, AgentStepRow
from app.api.profile_store import EligibilityRow, ProfileRow, SelfReportRow
from app.ingest.store import (
    ExtractionRunRow,
    NoticeEventRow,
    NoticeRow,
    NoticeSnapshotRow,
    NoticeStore,
    NoticeVersionRow,
    utc,
)
from app.notify.store import BotContactRow, ChannelPostRow, SentAlertRow
from app.rules.phase import days_left, notice_phase
from app.schemas.admin import (
    ConditionStat,
    EligibilityCounts,
    EligibilitySummary,
    NoticeStat,
    NoticeState,
    NoticeTrace,
    QuoteCheck,
    QuoteCheckResult,
    ReachStat,
    RunTrace,
    SnapshotTrace,
    TraceNotice,
    UserCounts,
    VersionTrace,
)
from app.schemas.agent import AgentMode
from app.schemas.eligibility import Eligibility
from app.schemas.extraction import LlmExtraction, VerificationIssue
from app.schemas.notice import NoticeForRules
from app.schemas.notify import NotifierMode

__all__ = [
    "DEMO_PREFIX",
    "STATUS_RANK",
    "quote_check_result",
    "quote_checks",
    "reason_codes",
    "notice_state",
    "ReachInput",
    "reach_stat",
    "build_trace",
    "build_notice_stats",
    "user_counts",
    "ResetPlan",
    "demo_reset",
]

logger = logging.getLogger("app.admin")

DEMO_PREFIX = "demo:"
"""Notice ids of ``[DEMO]`` fixtures (REQ-050-20)."""

TARGET_STATUSES = ("eligible", "needs_check")
"""'대상자' (050 §1.1, 020 DT-020-50)."""


# --- DT-050-1~4: quote checks ---------------------------------------------------------------


def quote_check_result(
    issues: Sequence[VerificationIssue], quote: str | None
) -> tuple[QuoteCheckResult, str | None]:
    """DT-050-1~4 for one quote. ``issues`` are this version's issues of the same target."""
    errors = [i for i in issues if i.severity == "error"]
    if errors:
        return "failed", errors[0].code  # DT-050-1
    warns = [i for i in issues if i.severity == "warn"]
    if warns:
        return "dropped", warns[0].code  # DT-050-2
    if quote is None:
        return "absent", None  # DT-050-3
    return "passed", None  # DT-050-4


def _quote_slots(extraction: LlmExtraction) -> list[tuple[str, str | None]]:
    """Every quote position of an LLM output, in the order of 050 §1.1."""
    slots: list[tuple[str, str | None]] = [("window", extraction.window_quote)]
    slots += [(f"conditions[{i}]", c.evidence_quote) for i, c in enumerate(extraction.conditions)]
    slots += [(f"documents[{i}]", d.quote) for i, d in enumerate(extraction.documents)]
    slots.append(("deadline_may_change", extraction.deadline_may_change_quote))
    slots.append(("submit_where", extraction.submit_where_quote))
    return slots


def quote_checks(
    extraction: LlmExtraction | None, issues: Sequence[VerificationIssue]
) -> list[QuoteCheck]:
    """REQ-050-2. A version without LLM output (``too_long``, ``extract_failed``) has none."""
    if extraction is None:
        return []
    checks: list[QuoteCheck] = []
    for target, quote in _quote_slots(extraction):
        same = [i for i in issues if i.target == target]
        result, code = quote_check_result(same, quote)
        checks.append(QuoteCheck(target=target, quote=quote, result=result, code=code))
    return checks


def reason_codes(issues: Sequence[VerificationIssue], hold_reason: str | None) -> list[str]:
    """``severity=error`` codes in first-seen order, else the hold reason (050 §2.2)."""
    codes = [i.code for i in issues if i.severity == "error"]
    if hold_reason:
        codes.append(hold_reason)
    return list(dict.fromkeys(codes))


# --- DT-050-5~9: notice state ---------------------------------------------------------------


def notice_state(
    current_kind: str | None, has_current: bool, current_is_latest: bool, latest_verification: str
) -> NoticeState:
    """DT-050-5~9 (first matching row)."""
    if has_current:
        if current_kind == "info":
            return "info"  # DT-050-7
        return "active" if current_is_latest else "active_with_held"  # DT-050-5·6
    if latest_verification == "extract_failed":
        return "extract_failed"  # DT-050-9
    return "held"  # DT-050-8


# --- DT-050-10~15: reach --------------------------------------------------------------------

STATUS_RANK = {
    "sent": 5,
    "unknown": 4,
    "pending": 3,
    "blocked": 2,
    "failed": 1,
    "failed_permanent": 1,
}
"""REQ-050-9 rank: sent > unknown > pending > blocked > failed = failed_permanent."""

_COLUMN_OF_STATUS = {
    "sent": "reached",  # DT-050-10
    "unknown": "unknown",  # DT-050-11
    "pending": "in_progress",  # DT-050-12
    "blocked": "blocked",  # DT-050-13
    "failed": "failed",  # DT-050-13
    "failed_permanent": "failed",  # DT-050-13
}


@dataclass
class ReachInput:
    """What DT-050-10~15 needs for one notice. User ids stay inside this module."""

    alerts: list[tuple[int, str]] = field(default_factory=list)
    """(user id, ``SentAlert.status``) of this notice's alerts."""
    targets: set[int] = field(default_factory=set)
    """Users whose evaluation is ``eligible``/``needs_check``."""
    dm_status: dict[int, str] = field(default_factory=dict)
    """``bot_contacts.dm_status``; no entry = ``not_allowed`` (030 §1.1)."""


def reach_stat(data: ReachInput, notifier_mode: NotifierMode) -> ReachStat:
    """REQ-050-9, DT-050-10~15."""
    best: dict[int, str] = {}
    for user_id, status in data.alerts:
        if status not in STATUS_RANK:
            continue
        if user_id not in best or STATUS_RANK[status] > STATUS_RANK[best[user_id]]:
            best[user_id] = status
    counts = Counter(_COLUMN_OF_STATUS[s] for s in best.values())
    not_sent = not_sent_no_dm = 0
    for user_id in data.targets:
        if user_id in best:
            continue
        not_sent += 1  # DT-050-14
        if notifier_mode == "dm" and data.dm_status.get(user_id, "not_allowed") in (
            "not_allowed",
            "blocked",
        ):
            not_sent_no_dm += 1  # DT-050-15
    return ReachStat(
        targets=len(data.targets),
        reached=counts["reached"],
        unknown=counts["unknown"],
        in_progress=counts["in_progress"],
        blocked=counts["blocked"],
        failed=counts["failed"],
        not_sent=not_sent,
        not_sent_no_dm=not_sent_no_dm,
    )


# --- shared readers -------------------------------------------------------------------------


def _eligibilities(session: Session, notice_id: str) -> list[tuple[int, Eligibility]]:
    stmt = orm_select(EligibilityRow).where(col(EligibilityRow.notice_id) == notice_id)
    return [(r.user_id, Eligibility.model_validate(r.data)) for r in session.exec(stmt)]


def _counts(evaluations: Iterable[tuple[int, Eligibility]]) -> EligibilityCounts:
    c = Counter(e.status for _, e in evaluations)
    return EligibilityCounts(
        eligible=c["eligible"], needs_check=c["needs_check"], not_eligible=c["not_eligible"]
    )


def _rules_input(row: NoticeVersionRow, notice: NoticeRow) -> NoticeForRules | None:
    """Stored ``NoticeForRules`` with the notice's current source fields (010 §3.3)."""
    if row.rules_input is None or row.verification != "passed":
        return None
    data = dict(row.rules_input)
    data["source_kind"] = notice.source_kind
    data["source_url"] = notice.source_url
    snapshot_at = utc(notice.snapshot_at) if notice.source_kind == "snapshot" else None
    data["snapshot_at"] = snapshot_at.isoformat() if snapshot_at is not None else None
    return NoticeForRules.model_validate(data)


def _issues(row: NoticeVersionRow) -> list[VerificationIssue]:
    return [VerificationIssue.model_validate(i) for i in row.issues or []]


def _snapshot_at(notice: NoticeRow) -> dt.datetime | None:
    return utc(notice.snapshot_at) if notice.source_kind == "snapshot" else None


# --- trace (REQ-050-1~5) --------------------------------------------------------------------


def _summary(
    rules: NoticeForRules, version: int, evaluations: list[tuple[int, Eligibility]]
) -> EligibilitySummary:
    """REQ-050-4: counts per status and per condition, no per-user values."""
    stats: list[ConditionStat] = []
    for condition in rules.conditions:
        results = [
            r for _, e in evaluations for r in e.conditions if r.condition_id == condition.id
        ]
        by_result = Counter(r.result for r in results)
        codes = Counter(r.code for r in results if r.code is not None)
        stats.append(
            ConditionStat(
                condition_id=condition.id,
                type=condition.type,
                group=condition.group,
                evidence_quote=condition.evidence_quote,
                inferred=any(r.inferred for r in results),
                pass_count=by_result["pass"],
                fail_count=by_result["fail"],
                unknown_count=by_result["unknown"],
                codes=dict(codes),
            )
        )
    return EligibilitySummary(version=version, counts=_counts(evaluations), conditions=stats)


def build_trace(session: Session, notice_id: str) -> NoticeTrace | None:
    """``NoticeTrace`` of every version, newest first (REQ-050-1). ``None``: no notice."""
    store = NoticeStore(session)
    notice = store.get_notice(notice_id)
    if notice is None:
        return None
    runs: dict[int, Any] = {}
    for run in store.runs(notice_id):  # ordered by id: the last one per version wins
        runs[run.version] = run
    events = store.events(notice_id)
    versions: list[VersionTrace] = []
    current_rules: NoticeForRules | None = None
    for row in sorted(store.versions(notice_id), key=lambda r: r.version, reverse=True):
        snapshot = store.get_snapshot(row.snapshot_id)
        if snapshot is None:  # pragma: no cover - a version always has its snapshot
            continue
        issues = _issues(row)
        extraction = LlmExtraction.model_validate(row.extraction) if row.extraction else None
        rules = _rules_input(row, notice)
        run = runs.get(row.version)
        is_current = row.version == notice.current_version
        if is_current:
            current_rules = rules
        versions.append(
            VersionTrace(
                version=row.version,
                is_current=is_current,
                kind=row.kind,  # type: ignore[arg-type]
                verification=row.verification,  # type: ignore[arg-type]
                reason_codes=reason_codes(issues, row.hold_reason),
                snapshot=SnapshotTrace(
                    fetched_at=utc(snapshot.fetched_at),  # type: ignore[arg-type]
                    content_hash=snapshot.content_hash,
                    html_title=snapshot.html_title,
                    published_on=snapshot.published_on,
                    body_text=snapshot.body_text,
                ),
                run=RunTrace(
                    run_id=run.run_id,
                    model=run.model,
                    prompt_version=run.prompt_version,
                    duration_ms=run.duration_ms,
                    extraction_source=run.extraction_source,
                    created_at=run.created_at,
                )
                if run is not None
                else None,
                extraction=extraction,
                checks=quote_checks(extraction, issues),
                rules_input=rules,
                events=[e for e in events if e.version == row.version],
            )
        )
    summary = None
    if current_rules is not None and current_rules.kind == "opportunity":
        summary = _summary(
            current_rules, notice.current_version or 0, _eligibilities(session, notice_id)
        )
    return NoticeTrace(
        notice=TraceNotice(
            id=notice.id,
            source_kind=notice.source_kind,  # type: ignore[arg-type]
            source_url=notice.source_url,
            snapshot_at=_snapshot_at(notice),
            current_version=notice.current_version,
            latest_version=max(notice.latest_version, 1),
        ),
        versions=versions,
        eligibility=summary,
    )


# --- dashboard (REQ-050-7~10) ---------------------------------------------------------------


def user_counts(session: Session) -> UserCounts:
    profiles = list(session.exec(orm_select(ProfileRow)))
    selected = sum(1 for p in profiles if p.data.get("selected") is True)
    dm_allowed = session.execute(
        select(func.count())
        .select_from(BotContactRow)
        .where(col(BotContactRow.dm_status) == "allowed")
    ).scalar_one()
    return UserCounts(profiles=len(profiles), dm_allowed=int(dm_allowed), selected=selected)


def _dm_statuses(session: Session) -> dict[int, str]:
    return {r.user_id: r.dm_status for r in session.exec(orm_select(BotContactRow))}


def _alerts_of(session: Session, notice_id: str) -> list[SentAlertRow]:
    stmt = orm_select(SentAlertRow).where(col(SentAlertRow.notice_id) == notice_id)
    return list(session.exec(stmt))


def _notice_stat(
    session: Session,
    store: NoticeStore,
    notice: NoticeRow,
    *,
    today: dt.date,
    notifier_mode: NotifierMode,
    dm_status: dict[int, str],
) -> NoticeStat | None:
    latest = store.get_version(notice.id, notice.latest_version)
    if latest is None:
        return None  # a notice row whose first version was never stored
    snapshot = store.get_snapshot(latest.snapshot_id)
    current = (
        store.get_version(notice.id, notice.current_version)
        if notice.current_version is not None
        else None
    )
    state = notice_state(
        current.kind if current is not None else None,
        current is not None,
        current is not None and current.version == latest.version,
        latest.verification,
    )
    latest_codes = reason_codes(_issues(latest), latest.hold_reason)
    stat: dict[str, Any] = {
        "id": notice.id,
        "title": snapshot.html_title if snapshot is not None else notice.id,
        "source_kind": notice.source_kind,
        "source_url": notice.source_url,
        "snapshot_at": _snapshot_at(notice),
        "state": state,
        "current_version": notice.current_version,
        "latest_version": latest.version,
        "latest_reason_codes": None,
        "published_on": None,
        "open_on": None,
        "deadline": None,
        "phase": None,
        "days_left": None,
        "counts": None,
        "reach": None,
        "first_sent_on": None,
        "lag_days": None,
    }
    if state in ("held", "extract_failed"):  # DT-050-8·9
        stat["latest_reason_codes"] = latest_codes
        return NoticeStat(**stat)
    assert current is not None
    if state == "info":  # DT-050-7
        current_snapshot = store.get_snapshot(current.snapshot_id)
        stat["published_on"] = current_snapshot.published_on if current_snapshot else None
        if current.version != latest.version:
            stat["latest_reason_codes"] = latest_codes
        return NoticeStat(**stat)
    rules = _rules_input(current, notice)
    if state == "active_with_held":  # DT-050-6
        stat["latest_reason_codes"] = latest_codes
    if rules is not None:  # DT-050-5·6
        stat["published_on"] = rules.published_on
        stat["open_on"] = rules.open_on
        stat["deadline"] = rules.deadline
        stat["phase"] = notice_phase(rules.open_on, rules.deadline, today)
        stat["days_left"] = days_left(rules.deadline, today)
    evaluations = _eligibilities(session, notice.id)
    stat["counts"] = _counts(evaluations)
    alerts = _alerts_of(session, notice.id)
    stat["reach"] = reach_stat(
        ReachInput(
            alerts=[(a.user_id, a.status) for a in alerts],
            targets={u for u, e in evaluations if e.status in TARGET_STATUSES},
            dm_status=dm_status,
        ),
        notifier_mode,
    )
    first = [
        a.business_date
        for a in alerts
        if a.kind == "new_notice" and a.status in ("sent", "unknown")
    ]
    if first:  # REQ-050-10
        stat["first_sent_on"] = min(first)
        if stat["published_on"] is not None:
            stat["lag_days"] = (stat["first_sent_on"] - stat["published_on"]).days
    return NoticeStat(**stat)


def build_notice_stats(
    session: Session, *, today: dt.date, notifier_mode: NotifierMode
) -> list[NoticeStat]:
    """REQ-050-7·8: every notice, ``published_on`` descending (``null`` last), then id."""
    store = NoticeStore(session)
    dm_status = _dm_statuses(session)
    stats = [
        s
        for n in store.list_notice_rows()
        if (
            s := _notice_stat(
                session,
                store,
                n,
                today=today,
                notifier_mode=notifier_mode,
                dm_status=dm_status,
            )
        )
        is not None
    ]
    stats.sort(key=lambda s: s.id)
    stats.sort(key=lambda s: s.published_on.toordinal() if s.published_on else 0, reverse=True)
    return stats


# --- demo reset (REQ-050-18·19, DT-050-22) --------------------------------------------------

_DEMO_MODES: tuple[AgentMode, ...] = ("demo", "playground", "eval")
"""``agent_runs.mode`` of runs that a reset deletes (REQ-050-18 ③). ``prod`` stays."""

_DEMO_POST_KEY = re.compile(r"^c:-?\d+:demo:")
"""``channel_posts.post_key`` of a ``[DEMO]`` notice: ``c:{chat_id}:demo:…`` (030 §3.3)."""


@dataclass
class ResetPlan:
    """What one reset deleted. Logged as numbers only (REQ-050-19)."""

    notices_deleted: int = 0
    users_reset: int = 0
    rows_deleted: dict[str, int] = field(default_factory=dict)

    def add(self, table: str, count: int) -> None:
        self.rows_deleted[table] = self.rows_deleted.get(table, 0) + int(count)


def _delete(conn: Connection, plan: ResetPlan, table: Any, where: Any) -> None:
    result = conn.execute(delete(table).where(where))
    plan.add(table.name, result.rowcount or 0)


def demo_reset(conn: Connection, demo_user_ids: Iterable[int]) -> ResetPlan:
    """Delete ``[DEMO]`` notice data and the demo users' data inside ``conn``'s transaction.

    The demo users' chat turns and all agent traces but ``prod`` ones go too. Keeps real notices,
    other users, ``bot_contacts``, ``job_runs``, ``extraction_cache`` and ``notice_summaries``
    (REQ-050-19). The caller owns the transaction and the job locks.
    """
    plan = ResetPlan()
    demo_users = sorted(set(demo_user_ids))
    demo_like = DEMO_PREFIX + "%"

    notices = NoticeRow.__table__
    plan.notices_deleted = int(
        conn.execute(
            select(func.count()).select_from(notices).where(notices.c.id.like(demo_like))
        ).scalar_one()
    )
    # Demo accounts with any row, counted before ① removes their [DEMO] notice rows.
    touched: set[int] = set()
    user_tables = (
        ProfileRow.__table__,
        EligibilityRow.__table__,
        SelfReportRow.__table__,
        SentAlertRow.__table__,
    )
    if demo_users:
        for table in user_tables:
            touched.update(
                u
                for (u,) in conn.execute(
                    select(table.c.user_id).where(table.c.user_id.in_(demo_users))  # type: ignore[attr-defined]
                ).all()
            )

    # ① [DEMO] notices and everything hanging off them.
    for table, column in (
        (NoticeEventRow.__table__, "notice_id"),
        (ExtractionRunRow.__table__, "notice_id"),
        (NoticeVersionRow.__table__, "notice_id"),
        (NoticeSnapshotRow.__table__, "notice_id"),
        (EligibilityRow.__table__, "notice_id"),
        (SelfReportRow.__table__, "notice_id"),
        (SentAlertRow.__table__, "notice_id"),
        (notices, "id"),
    ):
        _delete(conn, plan, table, table.c[column].like(demo_like))  # type: ignore[attr-defined]
    posts = ChannelPostRow.__table__
    keys = [
        k
        for (k,) in conn.execute(select(posts.c.post_key)).all()
        if _DEMO_POST_KEY.match(k)  # type: ignore[attr-defined]
    ]
    if keys:
        _delete(conn, plan, posts, posts.c.post_key.in_(keys))  # type: ignore[attr-defined]
    else:
        plan.add(posts.name, 0)  # type: ignore[attr-defined]

    # ② the demo accounts' profile, evaluations, self reports and alerts.
    if demo_users:
        for table in user_tables:
            _delete(conn, plan, table, table.c.user_id.in_(demo_users))  # type: ignore[attr-defined]
        sessions = [key for user in demo_users for key in user_session_keys(user).values()]
        turns, inflight = AgentTurnRow.__table__, InflightRow.__table__
        _delete(conn, plan, turns, turns.c.session_key.in_(sessions))  # type: ignore[attr-defined]
        _delete(conn, plan, inflight, inflight.c.user_id.in_(demo_users))  # type: ignore[attr-defined]
    plan.users_reset = len(touched)

    # ③ the agent traces of every mode but ``prod``. The steps go first, they refer to the runs.
    for table in (AgentStepRow.__table__, AgentRunRow.__table__):
        _delete(conn, plan, table, table.c.mode.in_(_DEMO_MODES))  # type: ignore[attr-defined]
    return plan
