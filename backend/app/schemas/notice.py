"""Notice contracts (spec 010 §3.1, §3.3, §3.5; condition params from 020 §3.3).

``NoticeForRules`` / ``Condition`` are what 010 hands to the rules engine (020). Every date
in them was parsed by code from a verified quote (constitution 2); the LLM never produces
dates (see ``app.schemas.extraction``).
"""

from __future__ import annotations

import datetime as dt
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Literal, Self

from pydantic import Field, model_validator

from app.schemas.common import ContractModel, Industry, SourceKind

__all__ = [
    "ConditionType",
    "CONDITION_TYPES",
    "NoticeKind",
    "Verification",
    "PipelineMode",
    "LlmMode",
    "NoticeEventKind",
    "ValidityAfterParams",
    "ExpiringWithinMonthsParams",
    "BirthYearRangeParams",
    "MinScoreParams",
    "IndustryParams",
    "NoParams",
    "CONDITION_PARAMS",
    "Condition",
    "NoticeForRules",
    "NoticeEvent",
    "NoticeDetail",
    "PipelineRunRequest",
]

ConditionType = Literal[
    "validity_after",
    "expiring_within_months",
    "on_list",
    "birth_year_range",
    "min_score",
    "industry",
    "registration_pending",
    "other",
]
"""The 8 condition types (010 §3.2, 020 §3.3)."""

CONDITION_TYPES: tuple[ConditionType, ...] = (
    "validity_after",
    "expiring_within_months",
    "on_list",
    "birth_year_range",
    "min_score",
    "industry",
    "registration_pending",
    "other",
)

NoticeKind = Literal["opportunity", "info"]
"""Version kind (010 DT-010-20~27). ``null`` when the LLM was not used or failed."""

Verification = Literal["passed", "held", "extract_failed"]
"""Version verification state (010 DT-010-20~27). Only ``passed`` can be the current version."""

PipelineMode = SourceKind
"""``pipeline --mode`` (010 §3.1). Same values as ``SourceKind``: the mode becomes the
notice's ``source_kind`` (010 DT-010-28~32)."""

LlmMode = Literal["live", "recorded"]
"""``pipeline --llm`` (010 REQ-010-11)."""

NoticeEventKind = Literal["notice_verified", "deadline_changed"]
"""Version history event kind (010 REQ-010-18)."""


# --- Condition params (020 §3.3). Dates are ISO strings inside ``Condition.params`` JSON. ---


class ValidityAfterParams(ContractModel):
    """``validity_after``: expiry >= add_months(anchor_date, months)."""

    anchor_date: dt.date | None
    months: int = Field(ge=0)


class ExpiringWithinMonthsParams(ContractModel):
    """``expiring_within_months``: anchor <= expiry <= add_months(anchor, months).

    ``null`` values are filled in by 020 (``published_on``, 6 months) and marked inferred.
    """

    anchor_date: dt.date | None
    months: int | None = Field(ge=1)


class BirthYearRangeParams(ContractModel):
    """``birth_year_range``: inclusive bounds, at least one, ``born_from <= born_to``."""

    born_from: dt.date | None
    born_to: dt.date | None

    @model_validator(mode="after")
    def _bounds(self) -> Self:
        if self.born_from is None and self.born_to is None:
            raise ValueError("born_from or born_to is required")
        if self.born_from is not None and self.born_to is not None:
            if self.born_from > self.born_to:
                raise ValueError("born_from must be <= born_to")
        return self


class MinScoreParams(ContractModel):
    """``min_score``: EPS-TOPIK score >= min_score."""

    min_score: int = Field(ge=0, le=200)


class IndustryParams(ContractModel):
    """``industry``: candidate's current roster industry is in ``industries``."""

    industries: list[Industry] = Field(min_length=1)


class NoParams(ContractModel):
    """``on_list``, ``registration_pending``, ``other``: no params (``{}``)."""


CONDITION_PARAMS: dict[ConditionType, type[ContractModel]] = {
    "validity_after": ValidityAfterParams,
    "expiring_within_months": ExpiringWithinMonthsParams,
    "on_list": NoParams,
    "birth_year_range": BirthYearRangeParams,
    "min_score": MinScoreParams,
    "industry": IndustryParams,
    "registration_pending": NoParams,
    "other": NoParams,
}
"""Params model for each condition type (020 §3.3)."""


class Condition(ContractModel):
    """One verified condition (010 §3.3 = 020 §3.3).

    ``params`` is kept as plain JSON (dates as ISO strings) so the rules engine can treat
    broken params as ``unsupported_condition`` instead of failing (020 REQ-020-9). Validate
    it with ``CONDITION_PARAMS[type]``.
    """

    id: str = Field(description='"c" + first 10 hex chars of a SHA-256 (010 §3.3).')
    notice_id: str
    type: ConditionType
    group: int = Field(ge=1, description="Same group = OR, groups = AND (020 §1.1).")
    params: dict[str, Any]
    evidence_quote: str


class SourceInvariant(ContractModel):
    """Adds the 010 §3.5 invariant to models that carry source fields.

    Subclasses declare ``source_kind``, ``source_url`` (non-empty) and ``snapshot_at``;
    ``source_kind == "snapshot"`` iff ``snapshot_at`` is set.
    """

    @model_validator(mode="after")
    def _snapshot_at_iff_snapshot(self) -> Self:
        kind = getattr(self, "source_kind")  # noqa: B009 - declared by subclasses
        at = getattr(self, "snapshot_at")  # noqa: B009
        if (kind == "snapshot") != (at is not None):
            raise ValueError('snapshot_at must be set exactly when source_kind is "snapshot"')
        return self


class NoticeForRules(SourceInvariant):
    """What 010 passes to 020 for the current (``passed``) version (010 §3.3, 020 §3.3)."""

    id: str
    version: int = Field(ge=1)
    kind: NoticeKind
    verification: Verification
    published_on: dt.date
    open_on: dt.date | None
    deadline: dt.date | None = Field(description="Last day of the window, inclusive.")
    deadline_may_change: bool
    source_kind: SourceKind
    source_url: str = Field(min_length=1)
    snapshot_at: dt.datetime | None
    conditions: list[Condition]


class NoticeEvent(ContractModel):
    """Version history event for 050 (010 §3.3). Unique per (notice_id, version, kind)."""

    notice_id: str
    version: int = Field(ge=1)
    kind: NoticeEventKind
    old_deadline: dt.date | None
    new_deadline: dt.date | None
    created_at: dt.datetime


class NoticeDetail(SourceInvariant):
    """``GET /notices/{id}`` 200 (010 §3.5, ``calendar_url`` by 030 §3.1)."""

    id: str
    title: str = Field(description="Summary in the user's lang, else html_title.")
    html_title: str
    source_kind: SourceKind
    source_url: str = Field(min_length=1)
    snapshot_at: dt.datetime | None
    published_on: dt.date
    open_on: dt.date | None
    deadline: dt.date | None
    deadline_may_change: bool
    conditions: list[Condition]
    documents: list[str]
    submit_where: str | None
    calendar_url: str | None


class PipelineRunRequest(ContractModel):
    """Optional body of ``POST /admin/jobs/pipeline`` (010 §3.1). Defaults = CLI defaults.

    ``path`` is a notice directory relative to ``fixtures/notices/real/`` (``snapshot``) or
    ``fixtures/notices/demo/`` (``demo_fixture``). Symlink escapes are checked when resolving.
    """

    mode: PipelineMode = "live"
    path: str | None = None
    llm: LlmMode = "live"

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.mode == "live":
            if self.llm == "recorded":
                raise ValueError("llm=recorded is only allowed with snapshot or demo_fixture")
            if self.path is not None:
                raise ValueError("path is only allowed with snapshot or demo_fixture")
            return self
        if self.path is None or not self.path.strip():
            raise ValueError("path is required with snapshot or demo_fixture")
        posix, windows = PurePosixPath(self.path), PureWindowsPath(self.path)
        if posix.is_absolute() or windows.is_absolute() or windows.drive or windows.root:
            raise ValueError("path must be relative")
        if ".." in posix.parts or ".." in windows.parts:
            raise ValueError("path must not contain '..'")
        return self
