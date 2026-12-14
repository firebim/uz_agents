"""``job_runs``: one row per ``pipeline``/``remind`` run (spec 050 §3.3, REQ-050-12·14).

The row's lifecycle is tied to the job lock (000 REQ-000-19): :func:`tracked` wraps a job
function, so the row is written only by a run that already holds the lock. Runs skipped for
``demo_mode`` or a taken lock never reach the wrapper and leave no row.

1. close every ``running`` row of the same job left by a dead process: ``failed``,
   ``error_code="abandoned"``, ``finished_at`` = now (``RealClock``);
2. insert this run as ``running`` (``business_date`` = the run's business date);
3. on return: ``succeeded`` plus the summary (notices, issues, ``NotifyReport``);
   on an exception: ``failed`` with the exception class name only (000 REQ-000-26).

Times are ``RealClock`` UTC. Display status (DT-050-16~19) is computed on read.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from sqlalchemy import JSON, Column, Date, Engine, String, update
from sqlmodel import Field, Session, SQLModel, col, select

from app.core.locks import JobContext, JobFunction
from app.notify.store import UtcDateTime
from app.schemas.admin import JobDisplayStatus, JobRun, JobRunNotice, JobRunView
from app.schemas.notice import PipelineRunRequest
from app.schemas.notify import NotifyReport

__all__ = [
    "ABANDONED_AFTER",
    "ABANDONED_CODE",
    "RECENT_RUNS",
    "JobRunRow",
    "JobSummary",
    "create_job_run_tables",
    "close_abandoned",
    "start_run",
    "finish_run",
    "fail_run",
    "tracked",
    "display_status",
    "to_view",
    "recent_runs",
    "get_run",
]

logger = logging.getLogger("app.jobs")

ABANDONED_AFTER = dt.timedelta(minutes=30)
"""DT-050-16·17: a ``running`` row older than this is shown as ``abandoned`` (050 Q11)."""

ABANDONED_CODE = "abandoned"
"""``error_code`` of a ``running`` row closed by the next run (REQ-050-12)."""

RECENT_RUNS = 10
"""REQ-050-7: the dashboard shows this many runs."""


class JobRunRow(SQLModel, table=True):
    """``job_runs`` (050 §3.3). Maps 1:1 onto :class:`app.schemas.admin.JobRun`."""

    __tablename__ = "job_runs"

    run_id: str = Field(sa_column=Column(String(64), primary_key=True))
    job: str = Field(sa_column=Column(String(16), nullable=False, index=True))
    trigger: str = Field(sa_column=Column(String(8), nullable=False))
    request: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    business_date: dt.date = Field(sa_column=Column(Date, nullable=False))
    clock_source: str = Field(sa_column=Column(String(8), nullable=False))
    started_at: dt.datetime = Field(sa_column=Column(UtcDateTime(), nullable=False, index=True))
    finished_at: dt.datetime | None = Field(
        default=None, sa_column=Column(UtcDateTime(), nullable=True)
    )
    status: str = Field(sa_column=Column(String(16), nullable=False))
    error_code: str | None = Field(default=None, sa_column=Column(String(100), nullable=True))
    notices: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    issues: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    notify_report: dict[str, Any] | None = Field(
        default=None, sa_column=Column(JSON, nullable=True)
    )


def create_job_run_tables(engine: Engine) -> None:
    """Create ``job_runs`` if it is missing."""
    SQLModel.metadata.create_all(engine, tables=[JobRunRow.__table__])  # type: ignore[list-item]


@dataclass
class JobSummary:
    """What a finished run records (050 §3.3 ``notices``, ``issues``, ``notify_report``)."""

    notices: list[JobRunNotice] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    notify_report: NotifyReport | None = None


def close_abandoned(engine: Engine, job: str, now: dt.datetime) -> int:
    """REQ-050-12: close ``running`` rows of ``job`` left by a dead run. Returns the count.

    Call only while holding the job's lock: then no live run of ``job`` exists.
    """
    with Session(engine) as session:
        result = session.execute(
            update(JobRunRow)
            .where(col(JobRunRow.job) == job, col(JobRunRow.status) == "running")
            .values(status="failed", error_code=ABANDONED_CODE, finished_at=now)
        )
        session.commit()
        closed = int(result.rowcount or 0)  # type: ignore[attr-defined]
    if closed:
        logger.warning("job_runs_abandoned job=%s rows=%d", job, closed)
    return closed


def start_run(ctx: JobContext) -> None:
    """Insert the ``running`` row of ``ctx`` (after :func:`close_abandoned`)."""
    request = ctx.request if isinstance(ctx.request, PipelineRunRequest) else None
    row = JobRunRow(
        run_id=ctx.run_id,
        job=ctx.job,
        trigger=ctx.trigger,
        request=request.model_dump(mode="json") if request is not None else None,
        business_date=ctx.business.today,
        clock_source=ctx.business.clock_source,
        started_at=ctx.real_clock.now(),
        status="running",
    )
    with Session(ctx.engine) as session:
        session.add(row)
        session.commit()


def _set_request(row: JobRunRow, request: PipelineRunRequest | None) -> None:
    if request is not None and row.request is None:
        row.request = request.model_dump(mode="json")


def finish_run(
    ctx: JobContext, summary: JobSummary, request: PipelineRunRequest | None = None
) -> None:
    """Mark the run ``succeeded`` with its summary."""
    with Session(ctx.engine) as session:
        row = session.get(JobRunRow, ctx.run_id)
        if row is None:  # pragma: no cover - start_run always ran first
            return
        row.status = "succeeded"
        row.finished_at = ctx.real_clock.now()
        row.notices = [n.model_dump(mode="json") for n in summary.notices]
        row.issues = list(summary.issues)
        row.notify_report = (
            summary.notify_report.model_dump(mode="json") if summary.notify_report else None
        )
        _set_request(row, request)
        session.add(row)
        session.commit()


def fail_run(
    ctx: JobContext,
    error: BaseException,
    summary: JobSummary | None = None,
    request: PipelineRunRequest | None = None,
) -> None:
    """Mark the run ``failed``. Only the exception class name is stored (REQ-000-26)."""
    with Session(ctx.engine) as session:
        row = session.get(JobRunRow, ctx.run_id)
        if row is None:  # pragma: no cover
            return
        row.status = "failed"
        row.finished_at = ctx.real_clock.now()
        row.error_code = type(error).__name__
        if summary is not None:
            row.notices = [n.model_dump(mode="json") for n in summary.notices]
            row.issues = list(summary.issues)
            row.notify_report = (
                summary.notify_report.model_dump(mode="json") if summary.notify_report else None
            )
        _set_request(row, request)
        session.add(row)
        session.commit()


TrackedBody = Callable[[JobContext, JobSummary], object]
"""A job body that fills the summary as it goes (kept even when it raises)."""


def tracked(
    body: TrackedBody, request_of: Callable[[JobContext], PipelineRunRequest | None] | None = None
) -> JobFunction:
    """Wrap a job body with the ``job_runs`` lifecycle of REQ-050-12.

    ``request_of`` gives the effective ``PipelineRunRequest`` (the CLI's default request is
    not in ``ctx.request``), stored on the row.
    """

    def job(ctx: JobContext) -> object:
        close_abandoned(ctx.engine, ctx.job, ctx.real_clock.now())
        request = request_of(ctx) if request_of is not None else None
        if request is not None and not isinstance(ctx.request, PipelineRunRequest):
            ctx = _with_request(ctx, request)
        start_run(ctx)
        summary = JobSummary()
        try:
            result = body(ctx, summary)
        except BaseException as exc:
            fail_run(ctx, exc, summary, request)
            raise
        finish_run(ctx, summary, request)
        return result

    return job


def _with_request(ctx: JobContext, request: PipelineRunRequest) -> JobContext:
    return replace(ctx, request=request)


# --- reading -----------------------------------------------------------------------------


def display_status(status: str, started_at: dt.datetime, now: dt.datetime) -> JobDisplayStatus:
    """DT-050-16~19. Age = ``now`` (``RealClock``) - ``started_at``."""
    if status == "running":
        return "running" if now - started_at <= ABANDONED_AFTER else "abandoned"
    if status == "succeeded":
        return "succeeded"
    return "failed"


def _to_model(row: JobRunRow) -> JobRun:
    return JobRun(
        run_id=row.run_id,
        job=row.job,  # type: ignore[arg-type]
        trigger=row.trigger,  # type: ignore[arg-type]
        request=PipelineRunRequest.model_validate(row.request) if row.request else None,
        business_date=row.business_date,
        clock_source=row.clock_source,  # type: ignore[arg-type]
        started_at=row.started_at,
        finished_at=row.finished_at,
        status=row.status,  # type: ignore[arg-type]
        error_code=row.error_code,
        notices=[JobRunNotice.model_validate(n) for n in row.notices or []],
        issues=list(row.issues or []),
        notify_report=NotifyReport.model_validate(row.notify_report) if row.notify_report else None,
    )


def to_view(row: JobRunRow, now: dt.datetime) -> JobRunView:
    run = _to_model(row)
    return JobRunView(
        **run.model_dump(), display_status=display_status(run.status, run.started_at, now)
    )


def recent_runs(session: Session, now: dt.datetime, limit: int = RECENT_RUNS) -> list[JobRunView]:
    """REQ-050-7: the latest ``limit`` runs, ``started_at`` descending."""
    stmt = (
        select(JobRunRow)
        .order_by(col(JobRunRow.started_at).desc(), col(JobRunRow.run_id))
        .limit(limit)
    )
    return [to_view(r, now) for r in session.exec(stmt)]


def get_run(session: Session, run_id: str) -> JobRunRow | None:
    return session.get(JobRunRow, run_id)
