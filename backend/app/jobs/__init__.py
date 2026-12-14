"""Job functions ``pipeline`` and ``remind`` and their wiring (000 REQ-000-17, 050 REQ-050-12).

``JOBS`` maps each ``JobName`` to the function that the cron CLI (``python -m app.jobs``)
and ``POST /admin/jobs/{job}`` both run. The functions here only assemble parts owned by
other specs:

- ``pipeline`` (010) with the 020 evaluate hook (REQ-020-5) and the 030 notify hook
  (REQ-020-11 ``pipeline`` mode, REQ-030-9);
- ``remind`` (020/030) over the database;
- the ``job_runs`` record of every run that holds the lock (050 REQ-050-12, :mod:`job_runs`).

:func:`build_jobs` takes the settings and the outside clients explicitly (the API passes its
own, tests pass fakes). ``JOBS`` builds them lazily from the environment on first use.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import Engine
from sqlmodel import Session

from app.api.profile_store import SqlProfileStore, ensure_eligibility, target_notices
from app.core.clock import BusinessDate, RealClock
from app.core.locks import JobContext, JobFunction
from app.ingest.store import NoticeStore, utc
from app.jobs.job_runs import JobSummary, tracked
from app.notify.render import NoticeInfo, NoticeReader
from app.schemas.admin import JobRunNotice
from app.schemas.common import LANGUAGES
from app.schemas.eligibility import Eligibility, ProfileInput
from app.schemas.notice import NoticeForRules, PipelineRunRequest

if TYPE_CHECKING:
    import httpx

    from app.core.settings import Settings
    from app.jobs.pipeline import PipelineReport
    from app.llm.client import LlmClient
    from app.notify.notifier import TelegramBotApi

__all__ = [
    "JOBS",
    "JobWiring",
    "SqlRemindSource",
    "sql_notice_info",
    "evaluate_all",
    "pipeline_summary",
    "build_jobs",
]

logger = logging.getLogger("app.jobs")


# --- 010 -> 030 reader -----------------------------------------------------------------------


def sql_notice_info(engine: Engine) -> NoticeReader:
    """030 ``NoticeReader`` over the 010 tables: the current version, read fresh each call."""

    def read(notice_id: str) -> NoticeInfo | None:
        with Session(engine) as session:
            store = NoticeStore(session)
            notice = store.get_notice(notice_id)
            row = store.current_version_row(notice_id)
            if notice is None or row is None:
                return None
            rules = store.rules_input(notice_id)
            snapshot = store.get_snapshot(row.snapshot_id)
            titles: dict[str, str] = {}
            for lang in LANGUAGES:
                title = store.notice_title(notice_id, lang)
                if snapshot is None or title != snapshot.html_title:
                    titles[lang] = title
            return NoticeInfo(
                id=notice.id,
                version=row.version,
                kind=row.kind,  # type: ignore[arg-type]
                verification=row.verification,  # type: ignore[arg-type]
                source_kind=notice.source_kind,  # type: ignore[arg-type]
                source_url=notice.source_url,
                snapshot_at=utc(notice.snapshot_at) if notice.source_kind == "snapshot" else None,
                open_on=rules.open_on if rules is not None else None,
                deadline=rules.deadline if rules is not None else None,
                html_title=snapshot.html_title if snapshot is not None else notice.id,
                titles=titles,
            )

    return read


class SqlRemindSource:
    """``RemindSource`` (030 ``remind``) over the 010/020 tables."""

    def __init__(self, engine: Engine) -> None:
        self.store = SqlProfileStore(engine)
        self._notice_info = sql_notice_info(engine)

    def profiles(self) -> list[tuple[int, ProfileInput]]:
        return self.store.list_profiles()

    def notices(self) -> Sequence[NoticeForRules]:
        return self.store.list_notices()

    def eligibility(
        self, user_id: int, profile: ProfileInput, notice: NoticeForRules, today: dt.date
    ) -> Eligibility | None:
        on_list = self.store.get_self_report(user_id, notice.id)
        return ensure_eligibility(self.store, user_id, profile, notice, today, on_list)

    def notice_info(self, notice_id: str) -> NoticeInfo | None:
        return self._notice_info(notice_id)

    def profile(self, user_id: int) -> ProfileInput | None:
        return self.store.get_profile(user_id)


def evaluate_all(engine: Engine, today: dt.date) -> int:
    """020 REQ-020-5: every profile x every target notice; only changed rows are saved."""
    store = SqlProfileStore(engine)
    notices = target_notices(store)
    pairs = 0
    for user_id, profile in store.list_profiles():
        for notice in notices:
            on_list = store.get_self_report(user_id, notice.id)
            ensure_eligibility(store, user_id, profile, notice, today, on_list)
            pairs += 1
    return pairs


# --- job summaries ---------------------------------------------------------------------------

_ISSUE_OF_STATUS = {
    "fetch_failed": "fetch_failed",
    "fallback_snapshot": "fetch_failed",
    "fixture_kind_mismatch": "fixture_kind_mismatch",
    "fixture_invalid": "fixture_invalid",
    "failed": "notice_failed",
}


def pipeline_summary(engine: Engine, report: PipelineReport, summary: JobSummary) -> None:
    """Fill ``job_runs.notices``/``issues`` from a ``PipelineReport`` (050 §3.3)."""
    issues: list[str] = []
    if report.list_failures:
        issues.append("list_fetch_failed")
    notices: list[JobRunNotice] = []
    with Session(engine) as session:
        store = NoticeStore(session)
        for outcome in report.outcomes:
            code = _ISSUE_OF_STATUS.get(outcome.status)
            if code is not None:
                issues.append(code)
            if outcome.version is not None and outcome.verification is not None:
                notices.append(
                    JobRunNotice(
                        notice_id=outcome.notice_id,
                        version=outcome.version,
                        verification=outcome.verification,  # type: ignore[arg-type]
                        new_version=True,
                    )
                )
                continue
            notice = store.get_notice(outcome.notice_id)
            row = (
                store.get_version(outcome.notice_id, notice.latest_version)
                if notice is not None and notice.latest_version > 0
                else None
            )
            if row is not None:  # seen, no new version (same hash, REQ-000-18)
                notices.append(
                    JobRunNotice(
                        notice_id=outcome.notice_id,
                        version=row.version,
                        verification=row.verification,  # type: ignore[arg-type]
                        new_version=False,
                    )
                )
    summary.notices = notices
    summary.issues = list(dict.fromkeys(issues))


# --- assembly --------------------------------------------------------------------------------


@dataclass
class JobWiring:
    """Outside parts of the jobs. ``None`` clients mean "build from settings when needed"."""

    settings: Settings
    real_clock: RealClock
    bot_api: TelegramBotApi | None = None
    llm_factory: Callable[[], LlmClient] | None = None
    http_client_factory: Callable[[], httpx.Client] | None = None
    fixtures_dir: Path | None = None

    def notify_deps(self, engine: Engine):  # noqa: ANN201 - NotifyDeps
        from app.notify.dispatch import NotifyDeps
        from app.notify.notifier import TelegramBotApi, load_notifier_config

        config = load_notifier_config(self.settings)
        api = self.bot_api
        if api is None and config.mode != "log":
            api = TelegramBotApi(
                self.settings.telegram_bot_token.get_secret_value(), real_clock=self.real_clock
            )
            self.bot_api = api
        source = SqlRemindSource(engine)
        return NotifyDeps(
            config=config, api=api, notices=source.notice_info, profiles=source.profile
        )

    def llm(self) -> Callable[[], LlmClient]:
        if self.llm_factory is not None:
            return self.llm_factory
        settings = self.settings

        def factory() -> LlmClient:
            from app.llm.client import QwenClient

            return QwenClient(
                base_url=settings.llm_base_url.get_secret_value(),
                api_key=settings.llm_api_key.get_secret_value(),
                model=settings.llm_model,
            )

        return factory


def _pipeline_request(default: PipelineRunRequest | None) -> Callable[[JobContext], Any]:
    def request_of(ctx: JobContext) -> PipelineRunRequest:
        if isinstance(ctx.request, PipelineRunRequest):
            return ctx.request
        return default or PipelineRunRequest()

    return request_of


def build_jobs(
    wiring: JobWiring, *, default_request: PipelineRunRequest | None = None
) -> dict[str, JobFunction]:
    """``{"pipeline": ..., "remind": ...}`` with hooks and ``job_runs`` tracking.

    ``default_request`` is the CLI's request; the API passes its own in ``ctx.request``.
    """
    from app.jobs.pipeline import FIXTURES_DIR, PipelineDeps, PipelineNoticeError, run_pipeline
    from app.jobs.remind import compute_intents
    from app.notify.dispatch import notify_intents
    from app.notify.store import sent_alert_records

    request_of = _pipeline_request(default_request)

    def pipeline_body(ctx: JobContext, summary: JobSummary) -> PipelineReport:
        notify_deps = wiring.notify_deps(ctx.engine)

        def evaluate(_notices: Sequence[NoticeForRules], business: BusinessDate) -> None:
            evaluate_all(ctx.engine, business.today)

        def notify(_report: PipelineReport, business: BusinessDate) -> None:
            source = SqlRemindSource(ctx.engine)
            with Session(ctx.engine) as session:
                sent = sent_alert_records(session)
            intents = compute_intents(source, sent, business.today, "pipeline")
            summary.notify_report = notify_intents(ctx, intents, notify_deps)

        deps = PipelineDeps(
            real_clock=ctx.real_clock,
            llm_factory=wiring.llm(),
            http_client_factory=wiring.http_client_factory,
            fixtures_dir=wiring.fixtures_dir or FIXTURES_DIR,
            evaluate=evaluate,
            notify=notify,
        )
        try:
            report = run_pipeline(
                ctx.engine, request_of(ctx), deps, run_id=ctx.run_id, business=ctx.business
            )
        except PipelineNoticeError as exc:
            # The other notices were committed: record them and every issue of the run.
            if exc.report is not None:
                pipeline_summary(ctx.engine, exc.report, summary)
            if "notice_failed" not in summary.issues:
                summary.issues = [*summary.issues, "notice_failed"]
            raise
        pipeline_summary(ctx.engine, report, summary)
        return report

    def remind_body(ctx: JobContext, summary: JobSummary) -> object:
        from app.jobs.remind import run_remind

        deps = wiring.notify_deps(ctx.engine)
        report = run_remind(ctx, source=SqlRemindSource(ctx.engine), deps=deps)
        summary.notify_report = report
        return report

    return {
        "pipeline": tracked(pipeline_body, request_of),
        "remind": tracked(remind_body),
    }


class _LazyJobs(Mapping[str, JobFunction]):
    """``JOBS``: built from the environment (``load_settings("cli")``) on first call."""

    _names = ("pipeline", "remind")

    def __getitem__(self, name: str) -> JobFunction:
        if name not in self._names:
            raise KeyError(name)

        def run(ctx: JobContext) -> object:
            from app.core.settings import load_settings

            wiring = JobWiring(settings=load_settings("cli"), real_clock=ctx.real_clock)
            return build_jobs(wiring)[name](ctx)

        return run

    def __iter__(self) -> Iterator[str]:
        return iter(self._names)

    def __len__(self) -> int:
        return len(self._names)


JOBS: Mapping[str, JobFunction] = _LazyJobs()
"""000 REQ-000-17: the job functions by ``JobName``."""
