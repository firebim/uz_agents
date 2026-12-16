"""One user message in, one answer out: clock, memory and graph together (060 REQ-060-3·4).

The clock is read once per turn. The tools, the system prompt and the memory thread all get
that one business date, so moving the demo clock in the middle of a turn cannot mix two dates.
With the system clock the date is taken from the same instant that the turn is stored with, so
midnight cannot fall between the two.

If the LLM fails and the caller gave a ``fallback``, the same graph runs once more with it
(DT-060-12). Both runs are one turn: one clock reading and one row of memory. Importing this
module does not import LangGraph.

Turns of the same conversation must not overlap; the caller serializes them (REQ-060-14, T-25).
Turns of different conversations may run at the same time on one :class:`ChatAgent`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from app.agent.memory import SimSlots, StoredTurn, TurnMemory, history_messages, shown_cards
from app.agent.state import TURN_TIMEOUT_SECONDS, AgentState, LoggedCall, TurnContext
from app.agent.tools import CardRef, NoticeSource, ToolContext, UserBinding
from app.agent.tracing import NO_TRACE, TurnTrace
from app.core.clock import BusinessClock, BusinessDate, RealClock, tashkent_date
from app.llm.client import ChatLlm, ChatOptions, LlmUsage
from app.schemas.agent import AgentCard, AgentChannel, AgentRunStatus, AnswerType, SlotName
from app.schemas.common import Lang

if TYPE_CHECKING:
    from app.agent.graph import AgentGraph

__all__ = ["TurnRequest", "TurnResult", "ChatAgent"]

logger = logging.getLogger("app.agent.chat")


@dataclass(frozen=True)
class TurnRequest:
    """A message as the server received it. ``text`` is raw, so no ``repr`` shows it."""

    session_key: str
    text: str = field(repr=False)
    lang: Lang
    channel: AgentChannel
    forwarded: bool = False
    user: UserBinding | None = field(default=None, repr=False)
    callback_key: bytes | None = field(default=None, repr=False)
    trace: TurnTrace | None = field(default=None, repr=False)
    limit_key: str | None = field(default=None, repr=False)
    """Whom the turn limits count. ``None``: the conversation."""


@dataclass(frozen=True)
class TurnResult:
    status: AgentRunStatus
    answer_type: AnswerType | None
    """``None`` after a ``fallback_offline``."""
    commentary: str
    asked_slots: tuple[SlotName, ...]
    cards: tuple[AgentCard, ...]
    guard_flags: tuple[str, ...]
    error: str | None
    rounds: int
    usage: LlmUsage
    user_text: str = field(repr=False)
    """What the user wrote, masked."""
    calls: tuple[LoggedCall, ...] = field(repr=False)
    refs: tuple[CardRef, ...] = field(repr=False)
    """Server data behind ``cards``. Empty after a ``fallback_offline``."""


def _answered(state: AgentState) -> bool:
    """Whether the cards shown are those of the turn's tools, not the offline summary."""
    return state["status"] != "fallback_offline"


def _prefer_cached(failed: AgentState, second: AgentState) -> AgentState:
    """The prepared answer if it found anything to show, else the offline summary."""
    if second["status"] != "ok" or not second["cards"]:
        return failed
    for flag in failed["turn"].guard_flags:
        second["turn"].flag(flag)
    # A safety card that only the failed run had stays (DT-060-20).
    shown = {card.kind for card in second["cards"]}
    kept = [
        card
        for card in failed["cards"]
        if card.kind in ("fraud", "out_of_scope") and card.kind not in shown
    ]
    return {
        **second,
        "status": "fallback_cached",
        "cards": [*second["cards"], *kept],
        "error": failed["error"],
        "round": failed["round"],
        "usage": failed["usage"],
        "calls": (*failed["calls"], *second["calls"]),
    }


class ChatAgent:
    """Runs turns. Keeps no state of any turn or user."""

    def __init__(
        self,
        graph: AgentGraph,
        *,
        clock: BusinessClock,
        real_clock: RealClock,
        memory: TurnMemory,
        notices: NoticeSource,
        options: ChatOptions | None = None,
        timer: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._graph = graph
        self._clock = clock
        self._real_clock = real_clock
        self._memory = memory
        self._notices = notices
        self._options = options or ChatOptions()
        self._timer = timer

    def run_turn(
        self, request: TurnRequest, llm: ChatLlm, fallback: ChatLlm | None = None
    ) -> TurnResult:
        from app.agent.graph import run_graph  # slow, so only where a turn is run

        now, date = self._real_clock.now(), self._clock.resolve()
        if not date.demo_mode:
            date = BusinessDate(tashkent_date(now), date.clock_source)
        if request.trace is not None:
            request.trace.begin(date, now, llm.model)
        tools = ToolContext(
            today=date.today,
            clock_source=date.clock_source,
            lang=request.lang,
            channel=request.channel,
            notices=self._notices,
            user=request.user,
            callback_key=request.callback_key,
        )
        earlier: list[StoredTurn] = []
        try:
            earlier = self._memory.load(request.session_key, date, now)
        except Exception as exc:  # a chat without memory is better than none
            logger.error("agent_memory_read_failed error=%s", type(exc).__name__)

        # One call with thinking may take longer than a whole normal turn (eval runs only).
        limited = not self._options.enable_thinking
        context = TurnContext(
            llm=llm,
            tools=tools,
            timer=self._timer,
            options=self._options,
            deadline=self._timer() + TURN_TIMEOUT_SECONDS if limited else None,
            trace=request.trace or NO_TRACE,
        )
        start: AgentState = {
            "raw_text": request.text,
            "forwarded": request.forwarded,
            "history": history_messages(earlier),
            "trusted_notice_ids": sorted({i for t in earlier for i in t.referenced_notice_ids}),
        }
        state = run_graph(self._graph, start, context)
        if state["status"] == "fallback_offline" and fallback is not None:
            if request.trace is not None:
                request.trace.begin(date, now, fallback.model)
            # It answers at once, so the time that the failed LLM used up does not matter.
            second = run_graph(self._graph, start, replace(context, llm=fallback, deadline=None))
            state = _prefer_cached(state, second)

        try:
            self._memory.append(request.session_key, date, now, self._summary(state, earlier))
        except Exception as exc:  # the answer is ready: deliver it
            logger.error("agent_memory_write_failed error=%s", type(exc).__name__)
        return self._result(state)

    def _summary(self, state: AgentState, earlier: list[StoredTurn]) -> StoredTurn:
        """What is kept of the turn: codes and ids, nothing the LLM wrote (DT-060-26)."""
        turn = state["turn"]
        # The user may have typed an id that does not exist. Only real ones are kept.
        known = {notice.id for notice in self._notices.list_notices()}
        trusted = turn.allowed_notice_ids & known
        before = earlier[-1].accumulated_sim_slots if earlier else SimSlots()
        return StoredTurn(
            user_text_masked=state["sent_text"],
            answer_type=state["answer_type"],
            asked_slots=state["asked_slots"],
            referenced_notice_ids=tuple(sorted(trusted)),
            accumulated_sim_slots=before.merged(state["sim_slots"]),
            cards_shown=shown_cards(turn.cards if _answered(state) else (), trusted),
        )

    @staticmethod
    def _result(state: AgentState) -> TurnResult:
        turn = state["turn"]
        return TurnResult(
            status=state["status"],
            answer_type=state["answer_type"],
            commentary=state["commentary"],
            asked_slots=state["asked_slots"],
            cards=tuple(state["cards"]),
            guard_flags=tuple(turn.guard_flags),
            error=state["error"],
            rounds=state["round"],
            usage=state["usage"],
            user_text=state["masked_text"],
            calls=state["calls"],
            refs=tuple(turn.cards) if _answered(state) else (),
        )
