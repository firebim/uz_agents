"""Where the guardrails and the card renderer plug into the graph (060 REQ-060-9~13).

The graph decides *when* a guard runs, a hook decides *what* it does. The product's hooks are
``app.agent.production.production_hooks()``; the eval harness has weaker ones to compare with.

:class:`AgentHooks` has no defaults on purpose. A graph without PII masking has to be asked
for by name, it cannot come from a forgotten argument (constitution 3).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from app.agent.tools import CardRef, ToolContext, ToolTurn
from app.schemas.agent import AgentCard, AgentCommentary, AnswerType, SlotName
from app.schemas.common import Lang

__all__ = [
    "RiskHint",
    "GuardedInput",
    "GuardedAnswer",
    "InputGuard",
    "OutputGuard",
    "CardRenderer",
    "AgentHooks",
]

RiskHint = Literal["fraud", "out_of_scope"]
"""Which fixed card to add at the end of the answer. Never shown to the LLM (REQ-060-10)."""


@dataclass(frozen=True)
class GuardedInput:
    """User text that may be sent to the LLM and stored."""

    text: str
    flags: tuple[str, ...] = ()
    risk_hints: tuple[RiskHint, ...] = ()


@dataclass(frozen=True)
class GuardedAnswer:
    """What is left of the LLM's answer. A blocked ``commentary`` is a fixed sentence here."""

    answer_type: AnswerType
    commentary: str
    asked_slots: tuple[SlotName, ...] = ()
    flags: tuple[str, ...] = ()


class InputGuard(Protocol):
    """Runs first, before anything is stored or sent (REQ-060-9)."""

    def __call__(self, text: str, *, forwarded: bool = False) -> GuardedInput:
        """``forwarded``: somebody else wrote ``text``, so a contact in it is a risk hint."""
        ...


class OutputGuard(Protocol):
    """Checks the prose only. The cards are already rendered and stay whatever it decides."""

    def __call__(
        self,
        answer: AgentCommentary,
        *,
        lang: Lang,
        worked: frozenset[str],
        cards: Sequence[AgentCard],
    ) -> GuardedAnswer:
        """``worked``: names of the tools that gave a result in this turn (DT-060-17)."""
        ...


class CardRenderer(Protocol):
    """Writes every fact the user sees, from server data (REQ-060-12)."""

    def render(
        self,
        ctx: ToolContext,
        turn: ToolTurn,
        answer_type: AnswerType,
        risk_hints: Sequence[RiskHint],
    ) -> list[AgentCard]:
        """The cards of a normal answer."""
        ...

    def offline(
        self,
        ctx: ToolContext,
        refs: Sequence[CardRef],
        risk_hints: Sequence[RiskHint],
        kept: Sequence[CardRef],
    ) -> list[AgentCard]:
        """The cards of a turn without an LLM answer: ``[OFFLINE]`` over the current
        opportunities ``refs`` (DT-060-12), then the fixed safety cards (DT-060-20).

        ``kept``: safety cards a tool had already made when the LLM failed. An outage must
        not take the fraud card away from somebody who is being asked for money.
        """
        ...


@dataclass(frozen=True)
class AgentHooks:
    """One set of hooks. ``name`` becomes part of the reported prompt version, so that runs
    with different guards are never compared as the same agent."""

    name: str
    input_guard: InputGuard
    output_guard: OutputGuard
    cards: CardRenderer
