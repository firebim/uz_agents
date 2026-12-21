"""State and server context of one agent turn (060 REQ-060-1·3).

Everything a turn remembers is in :class:`AgentState`, which LangGraph makes new for every
``invoke``. The compiled graph, the registry and the hooks are shared between requests and
hold nothing about any of them (V4).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, TypedDict

from app.agent.hooks import RiskHint
from app.agent.tools import ToolContext, ToolTurn
from app.agent.tracing import NO_TRACE, StepRecorder
from app.llm.client import ChatLlm, ChatOptions, LlmToolCall, LlmUsage
from app.schemas.agent import (
    AgentCard,
    AgentCommentary,
    AgentRunStatus,
    AnswerType,
    SlotName,
)

__all__ = [
    "MAX_LLM_ROUNDS",
    "TURN_TIMEOUT_SECONDS",
    "Message",
    "LoggedCall",
    "AgentState",
    "TurnContext",
]

MAX_LLM_ROUNDS = 4
"""Agent answers per turn. Tool calls in the last one are not run (DT-060-10)."""

TURN_TIMEOUT_SECONDS = 30.0
"""All LLM calls of one turn together (REQ-060-2)."""

Message = dict[str, Any]
"""One OpenAI-style chat message."""


@dataclass(frozen=True)
class LoggedCall:
    """A tool call that was answered, for the trace and for eval records. ``arguments`` is
    the model's own text: never store it as memory and never show it to the user."""

    round: int
    name: str
    arguments: str = field(repr=False)
    error: str | None = None


class AgentState(TypedDict, total=False):
    """The channels of the graph. A node returns only the keys it changes."""

    # Given by the server.
    raw_text: str
    """Emptied by ``input_guard``: no later node can read unmasked text."""
    forwarded: bool
    history: Sequence[Message]
    trusted_notice_ids: Sequence[str]

    # Set by input_guard.
    masked_text: str
    """What the user wrote, masked."""
    sent_text: str
    """The same inside untrusted tags when it was forwarded. This is what is remembered."""
    risk_hints: tuple[RiskHint, ...]
    messages: list[Message]
    """What the LLM has been sent so far."""
    turn: ToolTurn
    """Cards, proposals, trusted ids and guard flags of this turn."""

    # Set by agent and tools.
    round: int
    pending: tuple[LlmToolCall, ...]
    calls: tuple[LoggedCall, ...]
    sim_slots: dict[str, Any]
    loop_stopped: bool
    usage: LlmUsage
    error: str | None
    """Why the LLM gave no answer. Once set, the turn ends ``[OFFLINE]``."""

    # Set by synthesize, output_guard and respond.
    answer: AgentCommentary
    status: AgentRunStatus
    answer_type: AnswerType | None
    commentary: str
    asked_slots: tuple[SlotName, ...]
    cards: list[AgentCard]


@dataclass(frozen=True)
class TurnContext:
    """Read-only server side of one turn, given to the nodes by LangGraph's ``Runtime``.

    It is apart from the state so that clients, and readers closed over a user, are never
    channel values.
    """

    llm: ChatLlm
    tools: ToolContext
    timer: Callable[[], float]
    options: ChatOptions = ChatOptions()
    deadline: float | None = None
    """``timer()`` value after which no LLM call starts. ``None``: no limit."""
    trace: StepRecorder = NO_TRACE
    """Where the nodes report their spans. They only write to it."""
