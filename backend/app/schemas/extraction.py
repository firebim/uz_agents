"""LLM extraction contract and verification records (spec 010 §3.2, §3.4, REQ-010-22).

``LlmExtraction`` is the JSON Schema the LLM must answer with (structured output). It has
no ``date``/``datetime`` field: dates are parsed by code from verified quotes only
(constitution 2, 010 REQ-010-14). Unknown fields are rejected, wrong-type params are
rejected and numeric ranges are part of the schema (010 REQ-010-9).
"""

from __future__ import annotations

import datetime as dt
from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from app.schemas.common import ContractModel, Industry
from app.schemas.notice import ConditionType, NoticeKind, Verification

__all__ = [
    "LLM_MAX_CONDITIONS",
    "LLM_MAX_DOCUMENTS",
    "ExtractionSource",
    "IssueSeverity",
    "LlmCondition",
    "LlmDocument",
    "LlmExtraction",
    "VerificationIssue",
    "ExtractionRun",
]

LLM_MAX_CONDITIONS = 10
LLM_MAX_DOCUMENTS = 15

ExtractionSource = Literal["llm", "cache", "recorded"]
"""Where a version's extraction came from (010 REQ-010-22, 050 REQ-050-5)."""

IssueSeverity = Literal["error", "warn"]

# Params each condition type may carry; every other param must be null (010 §3.2).
_LLM_PARAMS: dict[str, frozenset[str]] = {
    "validity_after": frozenset({"months"}),
    "expiring_within_months": frozenset({"months"}),
    "on_list": frozenset(),
    "birth_year_range": frozenset(),
    "min_score": frozenset({"min_score"}),
    "industry": frozenset({"industries"}),
    "registration_pending": frozenset(),
    "other": frozenset(),
}
_REQUIRED_LLM_PARAMS: dict[str, frozenset[str]] = {
    "validity_after": frozenset({"months"}),
    "min_score": frozenset({"min_score"}),
    "industry": frozenset({"industries"}),
}


class _LlmModel(ContractModel):
    # strict: no "6" -> 6 or 1 -> True coercion of LLM output (010 REQ-010-9).
    model_config = ConfigDict(extra="forbid", strict=True)


class LlmCondition(_LlmModel):
    """One condition as the LLM sees it (010 §3.2). Params not used by ``type`` must be null."""

    type: ConditionType
    evidence_quote: str = Field(
        description="Exact, contiguous quote from the notice body that states this condition."
    )
    alt_group: str | None = Field(
        description="Conditions sharing the same alt_group string are alternatives (OR)."
    )
    months: int | None = Field(
        ge=0,
        description=(
            "validity_after: required, >= 0. expiring_within_months: >= 1 or null if the "
            "notice gives no number. Otherwise null."
        ),
    )
    min_score: int | None = Field(
        ge=0, le=200, description="min_score: required EPS-TOPIK score. Otherwise null."
    )
    industries: list[Industry] | None = Field(
        min_length=1, description="industry: required, at least one. Otherwise null."
    )

    @model_validator(mode="after")
    def _params_match_type(self) -> Self:
        allowed = _LLM_PARAMS[self.type]
        for name in ("months", "min_score", "industries"):
            value = getattr(self, name)
            if value is not None and name not in allowed:
                raise ValueError(f"{name} must be null for type {self.type}")
            if value is None and name in _REQUIRED_LLM_PARAMS.get(self.type, frozenset()):
                raise ValueError(f"{name} is required for type {self.type}")
        if self.type == "expiring_within_months" and self.months is not None and self.months < 1:
            raise ValueError("months must be >= 1 for expiring_within_months")
        return self


class LlmDocument(_LlmModel):
    """A required document, as an exact quote."""

    quote: str


class LlmExtraction(_LlmModel):
    """Structured output requested from the LLM (010 §3.2). No date fields by design."""

    is_opportunity: bool = Field(
        description="True if the notice opens an application or document-submission window "
        "for SPAS candidates."
    )
    window_quote: str | None = Field(
        description="Exact quote stating the application window or deadline."
    )
    deadline_may_change_quote: str | None = Field(
        description="Exact quote saying the schedule may change, or null."
    )
    submit_where_quote: str | None = Field(
        description="Exact quote saying where to submit documents, or null."
    )
    conditions: list[LlmCondition] = Field(max_length=LLM_MAX_CONDITIONS)
    documents: list[LlmDocument] = Field(max_length=LLM_MAX_DOCUMENTS)


class VerificationIssue(ContractModel):
    """A verification problem with one quote (010 §3.4)."""

    target: str = Field(
        pattern=r"^(window|conditions\[\d+\]|documents\[\d+\]|deadline_may_change|submit_where)$"
    )
    code: str = Field(description="Reason code from 010 §2.2.")
    severity: IssueSeverity


class ExtractionRun(ContractModel):
    """Per-version extraction record (010 REQ-010-22, 050 REQ-050-13). No keys or headers."""

    run_id: str
    notice_id: str
    version: int = Field(ge=1)
    model: str
    prompt_version: str
    duration_ms: int = Field(ge=0)
    extraction_source: ExtractionSource
    issues: list[VerificationIssue]
    kind: NoticeKind | None
    verification: Verification
    created_at: dt.datetime
