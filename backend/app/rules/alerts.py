"""Alert intents (020 DT-020-50~60·65, REQ-020-11~15).

"Sent records" are 030 ``SentAlert`` rows whose status is ``sent`` or ``unknown``, read in
``sent_at`` order. For one notice:

- the *latest record* is the one with the greatest ``sent_at``;
- the *current-deadline records* are the trailing run (in ``sent_at`` order) whose
  ``deadline`` equals the notice's current ``deadline`` (``None == None``);
- a record's *days left when sent* is ``deadline - business_date``.

D-7 and D-2 are "not yet sent inside the window", so a missed ``remind`` run catches up
(020 §4). Any record counts, so an intent sent at some ``days_left`` covers lower-ranked
intents at that ``days_left`` (REQ-020-12).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from app.rules.evaluate import is_target
from app.rules.expiry import expiry_window
from app.rules.phase import days_left, notice_phase
from app.schemas.eligibility import AlertIntent, AlertKind, Eligibility, ProfileInput
from app.schemas.notice import NoticeForRules
from app.schemas.notify import SentAlert

__all__ = [
    "AlertMode",
    "ALERT_PRIORITY",
    "EXPIRY_ALERT_DAYS",
    "SentRecord",
    "sent_records",
    "notice_alert_intent",
    "expiry_alert_intent",
    "alert_intents_for_user",
]

AlertMode = Literal["pipeline", "remind"]
"""``pipeline`` computes DT-020-50·56 only; ``remind`` computes all (REQ-020-11)."""

ALERT_PRIORITY: tuple[AlertKind, ...] = (
    "deadline_changed",
    "new_notice",
    "deadline_d2",
    "deadline_d7",
)
"""One intent per (user, notice) per run, highest first (REQ-020-12)."""

EXPIRY_ALERT_DAYS = 90
TARGET_STATUSES = ("eligible", "needs_check")
SENT_STATUSES = ("sent", "unknown")


@dataclass(frozen=True)
class SentRecord:
    """The part of a 030 ``SentAlert`` that 020 reads (REQ-020-11)."""

    user_id: int
    kind: AlertKind
    notice_id: str | None
    deadline: dt.date | None
    business_date: dt.date
    sent_at: dt.datetime
    expiry_earliest: dt.date | None = None


def sent_records(alerts: Iterable[SentAlert]) -> list[SentRecord]:
    """``sent``/``unknown`` rows as ``SentRecord`` in ``sent_at`` order."""
    records = [
        SentRecord(
            user_id=a.user_id,
            kind=a.kind,
            notice_id=a.notice_id,
            deadline=a.deadline,
            business_date=a.business_date,
            sent_at=a.sent_at,
            expiry_earliest=a.expiry_earliest,
        )
        for a in alerts
        if a.status in SENT_STATUSES and a.sent_at is not None
    ]
    return sorted(records, key=lambda r: r.sent_at)


def _sent_days_left(record: SentRecord) -> int | None:
    return None if record.deadline is None else (record.deadline - record.business_date).days


def _current_deadline_records(
    records: Sequence[SentRecord], deadline: dt.date | None
) -> list[SentRecord]:
    run: list[SentRecord] = []
    for record in reversed(records):
        if record.deadline != deadline:
            break
        run.append(record)
    return run


def _covered(records: Sequence[SentRecord], limit: int) -> bool:
    for r in records:
        sent = _sent_days_left(r)
        if sent is not None and sent <= limit:
            return True
    return False


def notice_alert_intent(
    *,
    user_id: int,
    profile: ProfileInput,
    notice: NoticeForRules,
    eligibility: Eligibility,
    sent: Sequence[SentRecord],
    today: dt.date,
    mode: AlertMode = "remind",
) -> AlertIntent | None:
    """The one alert intent for (user, notice) today, or ``None``.

    ``sent`` may hold records of other users or notices; only this pair's are read.
    """
    if profile.selected or not is_target(notice):  # DT-020-57, REQ-020-3
        return None
    if eligibility.status not in TARGET_STATUSES:  # DT-020-51
        return None
    phase = notice_phase(notice.open_on, notice.deadline, today)
    if phase == "closed":  # DT-020-52
        return None
    records = sorted(
        (r for r in sent if r.user_id == user_id and r.notice_id == notice.id),
        key=lambda r: r.sent_at,
    )
    left = days_left(notice.deadline, today)
    candidates: dict[AlertKind, dt.date | None] = {}
    if not records:
        candidates["new_notice"] = None  # DT-020-50
    elif records[-1].deadline != notice.deadline:
        candidates["deadline_changed"] = records[-1].deadline  # DT-020-56
    if mode == "remind" and left is not None:  # DT-020-55: no D-7/D-2 without a deadline
        current = _current_deadline_records(records, notice.deadline)
        if 0 <= left <= 2 and not _covered(current, 2):
            candidates["deadline_d2"] = None  # DT-020-54
        elif 3 <= left <= 7 and not _covered(current, 7):
            candidates["deadline_d7"] = None  # DT-020-53
    for kind in ALERT_PRIORITY:
        if kind in candidates:
            return AlertIntent(
                user_id=user_id,
                kind=kind,
                notice_id=notice.id,
                deadline=notice.deadline,
                previous_deadline=candidates[kind],
                days_left=left,
                status=eligibility.status,
                codes=list(eligibility.codes),
                business_date=today,
                source_kind=notice.source_kind,
                source_url=notice.source_url,
                snapshot_at=notice.snapshot_at,
                expiry_earliest=None,
            )
    return None  # DT-020-65 and any row that does not match


def expiry_alert_intent(
    *,
    user_id: int,
    profile: ProfileInput,
    sent: Sequence[SentRecord],
    today: dt.date,
) -> AlertIntent | None:
    """``expiry_90d`` once per ``expiry_earliest`` value (DT-020-58~60, REQ-020-14)."""
    if profile.selected:  # DT-020-57
        return None
    earliest = expiry_window(profile).earliest
    d = (earliest - today).days
    if not 0 <= d <= EXPIRY_ALERT_DAYS:  # DT-020-60
        return None
    for r in sent:
        if r.user_id == user_id and r.kind == "expiry_90d" and r.expiry_earliest == earliest:
            return None  # DT-020-59
    return AlertIntent(  # DT-020-58
        user_id=user_id,
        kind="expiry_90d",
        notice_id=None,
        deadline=None,
        previous_deadline=None,
        days_left=None,
        status=None,
        codes=[],
        business_date=today,
        source_kind=None,
        source_url=None,
        snapshot_at=None,
        expiry_earliest=earliest,
    )


def alert_intents_for_user(
    *,
    user_id: int,
    profile: ProfileInput,
    notices: Iterable[NoticeForRules],
    eligibilities: Mapping[str, Eligibility],
    sent: Sequence[SentRecord],
    today: dt.date,
    mode: AlertMode,
) -> list[AlertIntent]:
    """Every intent for one user in one run: notices by id, then ``expiry_90d`` (remind).

    ``eligibilities`` maps notice id to the stored evaluation; notices without one are
    skipped.
    """
    intents: list[AlertIntent] = []
    for notice in sorted(notices, key=lambda n: n.id):
        eligibility = eligibilities.get(notice.id)
        if eligibility is None:
            continue
        intent = notice_alert_intent(
            user_id=user_id,
            profile=profile,
            notice=notice,
            eligibility=eligibility,
            sent=sent,
            today=today,
            mode=mode,
        )
        if intent is not None:
            intents.append(intent)
    if mode == "remind":
        expiry = expiry_alert_intent(user_id=user_id, profile=profile, sent=sent, today=today)
        if expiry is not None:
            intents.append(expiry)
    return intents
