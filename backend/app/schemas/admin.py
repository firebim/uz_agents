"""Trace, dashboard, job-run and demo-reset contracts (spec 050 §3.2, §3.3).

Admin responses carry aggregates only: no telegram user id, profile value, threshold,
user value, recipient, message text or secret (050 REQ-050-4·11).
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import Field

from app.schemas.common import ClockSource, ConfigResponse, ContractModel, JobName, SourceKind
from app.schemas.eligibility import Phase
from app.schemas.extraction import ExtractionSource, LlmExtraction
from app.schemas.notice import (
    ConditionType,
    NoticeEvent,
    NoticeForRules,
    NoticeKind,
    PipelineRunRequest,
    SourceInvariant,
    Verification,
)
from app.schemas.notify import NotifierMode, NotifyReport

__all__ = [
    "QuoteCheckResult",
    "NoticeState",
    "JobTrigger",
    "JobStatus",
    "JobDisplayStatus",
    "TraceNotice",
    "SnapshotTrace",
    "RunTrace",
    "QuoteCheck",
    "VersionTrace",
    "EligibilityCounts",
    "ConditionStat",
    "EligibilitySummary",
    "NoticeTrace",
    "UserCounts",
    "ReachStat",
    "NoticeStat",
    "JobRunNotice",
    "JobRun",
    "JobRunView",
    "DashboardResponse",
    "DemoResetResult",
]

QuoteCheckResult = Literal["passed", "failed", "dropped", "absent"]
"""DT-050-1~4."""

NoticeState = Literal["active", "active_with_held", "info", "held", "extract_failed"]
"""DT-050-5~9."""

JobTrigger = Literal["cli", "api"]
JobStatus = Literal["running", "succeeded", "failed"]
JobDisplayStatus = Literal["running", "abandoned", "succeeded", "failed"]
"""DT-050-16~19."""


# --- Trace (050 §3.2) ---


class TraceNotice(SourceInvariant):
    """``NoticeTrace.notice``: current values from ``notices``."""

    id: str
    source_kind: SourceKind
    source_url: str = Field(min_length=1)
    snapshot_at: dt.datetime | None
    current_version: int | None
    latest_version: int = Field(ge=1)


class SnapshotTrace(ContractModel):
    """``VersionTrace.snapshot`` from 010 ``notice_snapshots``."""

    fetched_at: dt.datetime
    content_hash: str
    html_title: str
    published_on: dt.date | None
    body_text: str


class RunTrace(ContractModel):
    """``VersionTrace.run``: latest ``extraction_runs`` row of the version."""

    run_id: str
    model: str
    prompt_version: str
    duration_ms: int = Field(ge=0)
    extraction_source: ExtractionSource
    created_at: dt.datetime


class QuoteCheck(ContractModel):
    """How one LLM quote fared in 010 verification (050 DT-050-1~4)."""

    target: str
    quote: str | None
    result: QuoteCheckResult
    code: str | None


class VersionTrace(ContractModel):
    """One version of a notice, newest first in ``NoticeTrace.versions``."""

    version: int = Field(ge=1)
    is_current: bool
    kind: NoticeKind | None
    verification: Verification
    reason_codes: list[str]
    snapshot: SnapshotTrace
    run: RunTrace | None
    extraction: LlmExtraction | None
    checks: list[QuoteCheck]
    rules_input: NoticeForRules | None
    events: list[NoticeEvent]


class EligibilityCounts(ContractModel):
    """Number of eligibility rows per status for one notice (020)."""

    eligible: int
    needs_check: int
    not_eligible: int


class ConditionStat(ContractModel):
    """Per-condition aggregate. ``pass`` is a Python keyword, hence ``pass_count``."""

    condition_id: str
    type: ConditionType
    group: int = Field(ge=1)
    evidence_quote: str
    inferred: bool
    pass_count: int
    fail_count: int
    unknown_count: int
    codes: dict[str, int] = Field(description="Number of users per reason code.")


class EligibilitySummary(ContractModel):
    """Aggregate eligibility of the current version (050 REQ-050-4)."""

    version: int = Field(ge=1)
    counts: EligibilityCounts
    conditions: list[ConditionStat]


class NoticeTrace(ContractModel):
    """``GET /admin/notices/{id}/trace`` 200 (050 REQ-050-1)."""

    notice: TraceNotice
    versions: list[VersionTrace]
    eligibility: EligibilitySummary | None


# --- Dashboard (050 §3.3) ---


class UserCounts(ContractModel):
    """``DashboardResponse.users``."""

    profiles: int
    dm_allowed: int
    selected: int


class ReachStat(ContractModel):
    """Delivery aggregate for one notice (050 DT-050-10~15)."""

    targets: int
    reached: int
    unknown: int
    in_progress: int
    blocked: int
    failed: int
    not_sent: int
    not_sent_no_dm: int


class NoticeStat(SourceInvariant):
    """Dashboard row for one notice (050 DT-050-5~9)."""

    id: str
    title: str = Field(description="html_title of the latest version.")
    source_kind: SourceKind
    source_url: str = Field(min_length=1)
    snapshot_at: dt.datetime | None
    state: NoticeState
    current_version: int | None
    latest_version: int = Field(ge=1)
    latest_reason_codes: list[str] | None
    published_on: dt.date | None
    open_on: dt.date | None
    deadline: dt.date | None
    phase: Phase | None
    days_left: int | None
    counts: EligibilityCounts | None
    reach: ReachStat | None
    first_sent_on: dt.date | None
    lag_days: int | None


class JobRunNotice(ContractModel):
    """A notice seen by a ``pipeline`` run."""

    notice_id: str
    version: int = Field(ge=1)
    verification: Verification
    new_version: bool


class JobRun(ContractModel):
    """Row of ``job_runs`` (050 §3.3, REQ-050-12). ``run_id`` = ``JobAccepted.run_id``."""

    run_id: str
    job: JobName
    trigger: JobTrigger
    request: PipelineRunRequest | None
    business_date: dt.date
    clock_source: ClockSource
    started_at: dt.datetime
    finished_at: dt.datetime | None
    status: JobStatus
    error_code: str | None = Field(description="Exception class name only, no message.")
    notices: list[JobRunNotice]
    issues: list[str]
    notify_report: NotifyReport | None


class JobRunView(JobRun):
    """``JobRun`` plus ``display_status`` (050 DT-050-16~19)."""

    display_status: JobDisplayStatus


class DashboardResponse(ContractModel):
    """``GET /admin/dashboard`` 200 (050 REQ-050-7)."""

    config: ConfigResponse
    notifier_mode: NotifierMode
    users: UserCounts
    notices: list[NoticeStat]
    runs: list[JobRunView]


class DemoResetResult(ContractModel):
    """``POST /admin/demo/reset`` 200 (050 REQ-050-18)."""

    notices_deleted: int
    users_reset: int
    rows_deleted: dict[str, int] = Field(description="Deleted rows per table name.")
