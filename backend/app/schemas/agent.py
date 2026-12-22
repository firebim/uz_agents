"""Pull chat agent, Playground and trace contracts (spec 060 §3.1·§3.2, ADR-0006).

``AgentCommentary`` is the JSON Schema of the ``synthesize`` LLM call. Everything else is
made by the server: facts (verdicts, dates, thresholds, links) live in ``AgentCard``, which
only ``app/agent/cards.py`` fills in, never in LLM text (constitution 1).

Request models hide their input in validation errors, so a rejected message cannot put a
passport number into an exception log (REQ-060-9).
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Any, Literal, Self

from pydantic import ConfigDict, Field, model_validator

from app.schemas.common import ContractModel, Lang

__all__ = [
    "AnswerType",
    "SlotName",
    "AgentToolName",
    "AgentCardKind",
    "AgentMode",
    "AgentChannel",
    "AgentRunStatus",
    "AgentStepKind",
    "AgentStepStatus",
    "PersonaId",
    "AGENT_MESSAGE_MAX_CHARS",
    "CALLBACK_DATA_MAX_BYTES",
    "AgentCommentary",
    "CalendarProposal",
    "AgentCard",
    "AgentChatRequest",
    "AgentChatResponse",
    "AgentUsage",
    "AgentRunSummary",
    "AgentStep",
    "AgentTraceDetail",
    "PlaygroundChatRequest",
    "PlaygroundChatResponse",
    "PlaygroundBudget",
    "AgentMetricsResponse",
]

AnswerType = Literal[
    "eligibility", "compare", "what_if", "clarify", "fraud", "out_of_scope", "general"
]
"""Decides the ``commentary`` policy of ``output_guard`` (060 DT-060-13~17)."""

SlotName = Literal["registered_ym", "industry", "eps_topik_score", "birth_year"]
"""Facts the agent may ask for: exactly the ones allowed past the LLM boundary (060 §3.3).
The birthday is asked as a year only (REQ-060-9)."""

AgentToolName = Literal[
    "list_opportunities",
    "get_notice_detail",
    "simulate_eligibility",
    "get_fraud_guidance",
    "get_my_profile",
    "get_my_opportunities",
    "propose_calendar",
]
"""The 4 stateless tools, then the 3 server-bound user tools (REQ-060-5)."""

AgentCardKind = Literal["eligibility", "notice", "profile", "fraud", "out_of_scope", "offline"]

AgentMode = Literal["prod", "demo", "playground", "eval"]
"""``agent_runs.mode``. Only ``prod`` forbids step payloads (DT-060-27·28)."""

AgentChannel = Literal["telegram", "api", "playground"]
"""Where the turn came from. Only ``telegram`` can show a working calendar button."""

AgentRunStatus = Literal[
    "running", "ok", "fallback_offline", "fallback_cached", "abandoned", "error"
]
"""``agent_runs.status`` (DT-060-9~12, REQ-060-16)."""

AgentStepKind = Literal["guard", "llm", "tool", "respond"]
AgentStepStatus = Literal["ok", "blocked", "error"]

PersonaId = Literal["D", "E", "H", "unregistered"]
"""Server-fixed synthetic personas of the public Playground (REQ-060-15)."""

AGENT_MESSAGE_MAX_CHARS = 1000
"""Cap applied by ``input_guard`` after ``Cf`` characters are removed (REQ-060-9)."""

CALLBACK_DATA_MAX_BYTES = 64
"""Telegram's ``callback_data`` limit (REQ-060-8)."""

_RAW_MESSAGE_MAX_CHARS = 4096
"""Transport bound (Telegram's own message limit), before ``input_guard`` runs."""

_Code = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
"""Coarse machine codes only: free text, URLs and handles cannot match (REQ-060-19)."""


class _UserInput(ContractModel):
    """Base of request bodies that carry user text (REQ-060-9: no ``input_value`` in logs)."""

    model_config = ConfigDict(hide_input_in_errors=True)


# --- LLM output ---


class AgentCommentary(ContractModel):
    """``synthesize`` structured output (060 §3.2). The only free text the LLM contributes.

    Length, number and contact rules are left to ``output_guard``: a violation there drops
    the commentary but keeps the cards (REQ-060-13). Every field is required so the schema
    also works in strict JSON Schema mode.
    """

    answer_type: AnswerType
    commentary: str = Field(
        description="Short guidance without numbers, dates or comparisons. Empty for fraud "
        "and out_of_scope."
    )
    asked_slots: list[SlotName] = Field(
        description="Facts asked from the user. Only with answer_type clarify, else []."
    )

    @model_validator(mode="after")
    def _slots_only_when_clarifying(self) -> Self:
        if self.asked_slots and self.answer_type != "clarify":
            raise ValueError('asked_slots is only allowed with answer_type "clarify"')
        return self


# --- deterministic cards ---


class CalendarProposal(ContractModel):
    """Calendar confirmation button (REQ-060-8). ``callback_data`` is ``null`` for a preview
    that cannot send anything (DT-060-23)."""

    notice_id: str = Field(min_length=1)
    callback_data: str | None

    @model_validator(mode="after")
    def _fits_telegram(self) -> Self:
        data = self.callback_data
        if data is not None and not 1 <= len(data.encode("utf-8")) <= CALLBACK_DATA_MAX_BYTES:
            raise ValueError(f"callback_data must be 1-{CALLBACK_DATA_MAX_BYTES} bytes")
        return self


class AgentCard(ContractModel):
    """One card rendered by ``app/agent/cards.py`` from verified data (REQ-060-12)."""

    kind: AgentCardKind
    lang: Lang
    source_label: str | None = Field(description="[DEMO], [CACHED] or [OFFLINE] mark, if any.")
    source_url: str | None = Field(description="Original notice link. Required for notices.")
    lines: list[str]
    calendar_proposal: CalendarProposal | None = None
    no_brokerage: str = Field(min_length=1, description="No-brokerage footer in lang.")
    demo_clock: str | None = Field(description="Demo business date footer while demo_mode.")

    @model_validator(mode="after")
    def _notice_cards_link_the_original(self) -> Self:
        if self.kind in ("eligibility", "notice") and not self.source_url:
            raise ValueError("eligibility and notice cards need source_url (constitution 4)")
        return self


# --- chat ---


class AgentChatRequest(_UserInput):
    """``POST /agent/chat`` body (060 §3.1). The user comes from initData, never from here."""

    message: str = Field(min_length=1, max_length=_RAW_MESSAGE_MAX_CHARS)
    lang: Lang | None = None


class AgentChatResponse(ContractModel):
    """``POST /agent/chat`` 200: guarded commentary plus deterministic cards."""

    trace_id: str
    status: AgentRunStatus
    lang: Lang
    answer_type: AnswerType
    commentary: str = Field(description="After output_guard; a fixed sentence if it was dropped.")
    asked_slots: list[SlotName]
    cards: list[AgentCard]


# --- trace ---


class AgentUsage(ContractModel):
    """``agent_runs.usage``. ``input_tokens``/``output_tokens`` are OTel ``gen_ai.usage.*``."""

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cached_tokens: int = Field(default=0, ge=0)
    reasoning_chars: int = Field(default=0, ge=0)
    llm_ms: int = Field(default=0, ge=0)
    tool_ms: int = Field(default=0, ge=0)
    guard_ms: int = Field(default=0, ge=0)


class AgentRunSummary(ContractModel):
    """``GET /admin/agent/traces`` item: one ``agent_runs`` row without user identifiers.

    ``session_ref`` is left out: even a rotating HMAC is not needed to read a trace.
    """

    trace_id: str
    started_at: dt.datetime
    mode: AgentMode
    channel: AgentChannel
    business_date: dt.date
    lang: Lang
    model: str
    prompt_version: str
    status: AgentRunStatus
    answer_type: AnswerType | None
    guard_flags: list[_Code] = Field(description="Coarse guard codes such as pii_phone.")
    error_code: _Code | None
    total_ms: int | None = Field(ge=0, description="null while the run is still running.")
    usage: AgentUsage


class AgentStep(ContractModel):
    """One ``agent_steps`` span. Parallel tool calls share a ``round_seq``."""

    seq: int = Field(ge=0)
    round_seq: int = Field(ge=0)
    kind: AgentStepKind
    name: str
    status: AgentStepStatus
    duration_ms: int = Field(ge=0)
    attrs: dict[str, Any] = Field(description="OTel GenAI attributes. No user text.")
    payload: dict[str, Any] | None = Field(description="Masked and cut; always null in prod.")


class AgentTraceDetail(ContractModel):
    """``GET /admin/agent/traces/{trace_id}`` 200 and the Playground trace panel."""

    run: AgentRunSummary
    steps: list[AgentStep]

    @model_validator(mode="after")
    def _no_payload_in_prod(self) -> Self:
        if self.run.mode == "prod" and any(s.payload is not None for s in self.steps):
            raise ValueError("prod traces must not carry step payloads (DT-060-27)")
        return self


# --- Playground ---


class PlaygroundChatRequest(_UserInput):
    """``POST /playground/chat`` body. Only synthetic personas, no real user (REQ-060-15)."""

    persona_id: PersonaId
    message: str = Field(min_length=1, max_length=_RAW_MESSAGE_MAX_CHARS)
    lang: Lang
    session_id: str = Field(
        pattern=r"^[A-Za-z0-9_-]{8,64}$", description="Random id made by the browser tab."
    )


class PlaygroundChatResponse(ContractModel):
    """``POST /playground/chat`` 200: the reply and its own trace."""

    reply: AgentChatResponse
    trace: AgentTraceDetail

    @model_validator(mode="after")
    def _trace_is_this_playground_run(self) -> Self:
        if self.trace.run.mode != "playground":
            raise ValueError('the Playground only returns traces with mode "playground"')
        if self.trace.run.trace_id != self.reply.trace_id:
            raise ValueError("trace must belong to this reply")
        return self


# --- metrics ---


class PlaygroundBudget(ContractModel):
    """Today's live Playground budget (REQ-060-15·18)."""

    business_date: dt.date
    live_count: int = Field(ge=0)
    daily_limit: int = Field(ge=1)
    used_ratio: float = Field(ge=0)


class AgentMetricsResponse(ContractModel):
    """``GET /admin/agent/metrics`` 200 (REQ-060-18). Counts and rates only.

    Rates and percentiles are ``null`` when the window has no finished turn.
    """

    window_hours: int = Field(ge=1)
    turns: int = Field(ge=0)
    p50_ms: int | None = Field(ge=0)
    p95_ms: int | None = Field(ge=0)
    guard_triggered_rate: float | None = Field(ge=0, le=1)
    offline_fallback_rate: float | None = Field(ge=0, le=1)
    tokens_per_successful_task: float | None = Field(
        ge=0, description="Tokens of all turns per turn that the LLM answered."
    )
    playground_budget: PlaygroundBudget
    db_size_bytes: int | None = Field(ge=0, description="null when the DB cannot report it.")
    storage_warning: bool = Field(description="true above 70% of the free DB size.")
    drift_warnings: list[_Code] = Field(description="Codes of metrics that drifted in 24 h.")
