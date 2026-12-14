"""Shared contracts (spec 000 §3.4) and enums used by several specs.

Single source of truth for API / web / LLM contracts (constitution 7). After changing a
model here, regenerate ``docs/contracts/`` and ``web/src/types/contracts.ts`` with
``uv run python scripts/contracts.py`` (from ``backend/``).
"""

from __future__ import annotations

import datetime as dt
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = [
    "Lang",
    "LANGUAGES",
    "ClockSource",
    "SourceKind",
    "Industry",
    "JobName",
    "ConfigResponse",
    "HealthResponse",
    "ClockSetRequest",
    "JobAccepted",
    "ErrorResponse",
]


class ContractModel(BaseModel):
    """Base for every contract model: unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")


Lang = Literal["uz", "ru", "ko", "en"]
"""UI / message language (000 §3.4)."""

LANGUAGES: tuple[Lang, ...] = ("uz", "ru", "ko", "en")
"""Order of ``ConfigResponse.languages`` (000 §3.4)."""

ClockSource = Literal["system", "env", "admin"]
"""Where the business date came from (000 DT-000-8~10)."""

SourceKind = Literal["live", "snapshot", "demo_fixture"]
"""Origin of a notice's original text (000 §1.1, DT-000-12~15)."""

Industry = Literal["manufacturing", "construction", "agriculture", "fishery", "service"]
"""EPS industry (020 §3.2). Also used by the LLM extraction schema (010 §3.2)."""

JobName = Literal["pipeline", "remind"]
"""Job names (000 §1.1, REQ-000-17)."""


class ConfigResponse(ContractModel):
    """``GET /config`` (000 §3.4). ``demo_mode == (clock_source != "system")``."""

    today: dt.date = Field(description="Business date (Asia/Tashkent), YYYY-MM-DD.")
    clock_source: ClockSource
    demo_mode: bool
    languages: list[Lang]

    @model_validator(mode="after")
    def _demo_mode_matches_clock_source(self) -> Self:
        if self.demo_mode != (self.clock_source != "system"):
            raise ValueError('demo_mode must equal (clock_source != "system")')
        return self


class HealthResponse(ContractModel):
    """``GET /health`` (000 REQ-000-12·13). ``status == "ok"`` iff ``db == "ok"``."""

    status: Literal["ok", "degraded"]
    db: Literal["ok", "error"]
    business_date: dt.date | None
    clock_source: ClockSource | None
    version: str = Field(description="First 7 characters of the deployed git commit.")

    @model_validator(mode="after")
    def _status_matches_db(self) -> Self:
        if (self.status == "ok") != (self.db == "ok"):
            raise ValueError('status must be "ok" exactly when db is "ok"')
        if self.db == "error" and (self.business_date is not None or self.clock_source is not None):
            raise ValueError('business_date and clock_source must be null when db is "error"')
        return self


class ClockSetRequest(ContractModel):
    """``PUT /admin/clock`` body (000 REQ-000-4). ``null`` clears the DB value."""

    date: dt.date | None


class JobAccepted(ContractModel):
    """``POST /admin/jobs/{job}`` 202 response (000 §3.4). The job runs in the background."""

    job: JobName
    run_id: str


class ErrorResponse(ContractModel):
    """Every error response (000 §3.3): reason code and UI key."""

    code: str
    message_key: str
