"""Profile, eligibility and alert-intent contracts (spec 020 §3.2)."""

from __future__ import annotations

import datetime as dt
from typing import Literal, Self

from pydantic import Field, model_validator

from app.schemas.common import ContractModel, Industry, Lang, SourceKind
from app.schemas.notice import ConditionType, SourceInvariant

__all__ = [
    "Industry",
    "OnList",
    "ConditionOutcome",
    "EligibilityStatus",
    "Phase",
    "AlertKind",
    "ProfileInput",
    "ExpiryInfo",
    "MeResponse",
    "SelfReportInput",
    "ConditionResult",
    "Eligibility",
    "NoticeBrief",
    "Opportunity",
    "AlertIntent",
]

OnList = Literal["yes", "no"]
"""Self-reported list membership; ``null`` means unknown (020 §1.1)."""

ConditionOutcome = Literal["pass", "fail", "unknown"]
EligibilityStatus = Literal["eligible", "not_eligible", "needs_check"]
Phase = Literal["upcoming", "open", "closed"]
AlertKind = Literal["new_notice", "deadline_d7", "deadline_d2", "deadline_changed", "expiry_90d"]

_YEAR_MONTH = r"^[0-9]{4}-(0[1-9]|1[0-2])$"


class ProfileInput(ContractModel):
    """``PUT /me/profile`` body and stored profile (020 §3.2).

    ``birth_year <= today's year`` and the DT-020-4·5 checks need the business date, so
    they are done by the rules engine, not here.
    """

    registered_ym: str = Field(pattern=_YEAR_MONTH, description="SPAS registration YYYY-MM.")
    expiry_date_exact: dt.date | None = None
    industry: Industry
    eps_topik_score: int | None = Field(default=None, ge=0, le=200)
    birth_year: int | None = Field(default=None, ge=1900)
    selected: bool = Field(default=False, description="User says they got a work contract.")
    lang: Lang | None = None


class ExpiryInfo(ContractModel):
    """Expiry window (020 DT-020-1~5). ``days_to_expiry = expiry_earliest - today``."""

    expiry_month: str = Field(pattern=_YEAR_MONTH)
    expiry_earliest: dt.date
    expiry_latest: dt.date
    exact: bool
    days_to_expiry: int


class MeResponse(ContractModel):
    """``GET /me``, ``PUT /me/profile`` 200. Both ``null`` when there is no profile."""

    profile: ProfileInput | None
    expiry: ExpiryInfo | None


class SelfReportInput(ContractModel):
    """``PUT /me/notices/{id}/self-report`` body. ``null`` = unknown."""

    on_list: OnList | None


class ConditionResult(ContractModel):
    """Evaluation of one condition (020 §3.2). ``code``/``threshold``/``user_value`` are
    ``null`` on ``pass``."""

    condition_id: str
    type: ConditionType
    group: int = Field(ge=1)
    result: ConditionOutcome
    code: str | None
    threshold: str | None
    user_value: str | None
    inferred: bool
    evidence_quote: str


class Eligibility(ContractModel):
    """Eligibility of one user for one notice (020 §3.2)."""

    status: EligibilityStatus
    codes: list[str]
    conditions: list[ConditionResult]
    rules_version: str
    evaluated_on: dt.date = Field(description="Business date of evaluation (record only).")
    input_hash: str


class NoticeBrief(SourceInvariant):
    """Notice summary inside ``Opportunity`` (020 §3.2)."""

    id: str
    title: str
    source_kind: SourceKind
    source_url: str = Field(min_length=1)
    snapshot_at: dt.datetime | None
    published_on: dt.date
    open_on: dt.date | None
    deadline: dt.date | None
    phase: Phase
    days_left: int | None


class Opportunity(ContractModel):
    """``GET /opportunities`` item (020 §3.2)."""

    notice: NoticeBrief
    eligibility: Eligibility
    on_list: OnList | None


class AlertIntent(ContractModel):
    """Intent to send one kind of alert to one user now (020 §3.2). Sending is 030."""

    user_id: int
    kind: AlertKind
    notice_id: str | None
    deadline: dt.date | None
    previous_deadline: dt.date | None
    days_left: int | None
    status: EligibilityStatus | None
    codes: list[str]
    business_date: dt.date
    source_kind: SourceKind | None
    source_url: str | None
    snapshot_at: dt.datetime | None
    expiry_earliest: dt.date | None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind == "expiry_90d":
            if self.expiry_earliest is None:
                raise ValueError("expiry_earliest is required for expiry_90d")
        elif self.notice_id is None or self.source_kind is None or not self.source_url:
            raise ValueError("notice alerts need notice_id, source_kind and source_url")
        if self.source_kind == "snapshot" and self.snapshot_at is None:
            raise ValueError('snapshot_at is required when source_kind is "snapshot"')
        return self
