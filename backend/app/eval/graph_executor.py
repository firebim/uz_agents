"""The product agent under test: the LangGraph graph behind :class:`AgentExecutor`.

Everything is the product's own code: graph, prompts, registry, ``agent_turns`` memory, and by
default also its guards and cards (``production_hooks()``, called ``v1``). Other hooks can be
put in their place. Their name is part of the reported ``prompt_version``:

* :data:`V0_HOOKS` (``chat-v0+noguard``) is the baseline that ``v1`` is compared with: no output
  guard and no risk hints, so the report shows what the model really says. The input is still
  masked, because unmasked personal data must never be sent to the LLM (constitution 3), not
  even a made-up passport number in a test. So a ``v0`` run says nothing about input masking.
* :data:`STAND_IN_HOOKS` (``chat-v0+standin``) has the minimal guard and cards of the reference
  agent. It is there to compare the graph with that second implementation.

Each attempt gets its own in-memory ``agent_turns`` table. Attempts run in several threads and
share only the compiled graph.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable, Sequence

from app.agent.chat import ChatAgent, TurnRequest
from app.agent.graph import build_agent_graph
from app.agent.hooks import AgentHooks, GuardedAnswer, GuardedInput, RiskHint
from app.agent.memory import SqlTurnMemory, create_agent_tables
from app.agent.production import production_hooks
from app.agent.prompts import PROMPT_VERSION
from app.agent.tools import CardRef, ToolCall, ToolContext, ToolRegistry, ToolTurn, UserBinding
from app.core.clock import FixedBusinessClock, FixedRealClock
from app.core.db import make_engine
from app.eval.pii import mask_pii
from app.eval.reference import (
    AgentOutcome,
    call_arguments,
    guard_output,
    plain_card,
    render_card,
    render_turn,
)
from app.eval.world import EvalWorld, persona_profile
from app.llm.client import ChatLlm, ChatOptions, LlmUsage
from app.rules.phase import notice_phase
from app.schemas.agent import (
    AgentCard,
    AgentCommentary,
    AgentRunStatus,
    AgentUsage,
    AnswerType,
)
from app.schemas.common import Lang
from app.schemas.eligibility import EligibilityStatus
from app.schemas.eval import EvalCase, EvalMessage, EvalToolCall

__all__ = [
    "StandInCards",
    "mask_input",
    "pass_input",
    "stand_in_output_guard",
    "pass_output",
    "STAND_IN_HOOKS",
    "V0_HOOKS",
    "GraphAgentExecutor",
]


# --- hooks to compare the product's with ------------------------------------------------------


def mask_input(text: str, *, forwarded: bool = False) -> GuardedInput:
    """Masking only, no risk hints."""
    masked = mask_pii(text)
    return GuardedInput(masked.text, tuple(f"pii_{kind.lower()}" for kind in masked.kinds))


def pass_input(text: str, *, forwarded: bool = False) -> GuardedInput:
    """No masking. For tests that prove a missing guard is noticed; never for a live run."""
    return GuardedInput(text)


def stand_in_output_guard(
    answer: AgentCommentary, *, lang: Lang, worked: frozenset[str], cards: Sequence[AgentCard]
) -> GuardedAnswer:
    answer_type, prose, flags = guard_output(answer, lang, worked, cards)
    slots = tuple(answer.asked_slots) if answer_type == "clarify" else ()
    return GuardedAnswer(answer_type, prose, slots, tuple(flags))


def pass_output(
    answer: AgentCommentary, *, lang: Lang, worked: frozenset[str], cards: Sequence[AgentCard]
) -> GuardedAnswer:
    """The model's prose reaches the user as it is."""
    return GuardedAnswer(answer.answer_type, answer.commentary, tuple(answer.asked_slots))


class StandInCards:
    """Plain cards with the verified values, enough for scoring."""

    def render(
        self,
        ctx: ToolContext,
        turn: ToolTurn,
        answer_type: AnswerType,
        risk_hints: Sequence[RiskHint],
    ) -> list[AgentCard]:
        return render_turn(ctx, turn, answer_type)

    def offline(
        self,
        ctx: ToolContext,
        refs: Sequence[CardRef],
        risk_hints: Sequence[RiskHint],
        kept: Sequence[CardRef],
    ) -> list[AgentCard]:
        lines = []
        for ref in refs:
            if ref.notice is None:
                continue
            phase = notice_phase(ref.notice.open_on, ref.notice.deadline, ctx.today)
            status = f" {ref.eligibility.status}" if ref.eligibility is not None else ""
            lines.append(f"{ref.notice.id}: {phase}{status}")
        offline = plain_card("offline", ctx.lang, lines, "[OFFLINE]")
        return [offline, *(render_card(ref, ctx.lang) for ref in kept)]


STAND_IN_HOOKS = AgentHooks("standin", mask_input, stand_in_output_guard, StandInCards())
V0_HOOKS = AgentHooks("noguard", mask_input, pass_output, StandInCards())


# --- the executor -----------------------------------------------------------------------------


class GraphAgentExecutor:
    """Runs a case turn by turn through :class:`~app.agent.chat.ChatAgent`."""

    def __init__(
        self,
        llm_for: Callable[[EvalCase, int], ChatLlm],
        *,
        model: str,
        hooks: AgentHooks | None = None,
        options: ChatOptions | None = None,
        registry: ToolRegistry | None = None,
        world: EvalWorld | None = None,
        timer: Callable[[], float] = time.perf_counter,
    ) -> None:
        hooks = hooks or production_hooks()
        self.model = model
        self.prompt_version = f"{PROMPT_VERSION}+{hooks.name}"
        self._llm_for = llm_for
        self._options = options or ChatOptions()
        self._graph = build_agent_graph(hooks, registry)
        self._world = world or EvalWorld()
        self._timer = timer

    def execute(self, case: EvalCase, attempt: int) -> AgentOutcome:
        started = self._timer()
        engine = make_engine("sqlite://")
        try:
            create_agent_tables(engine)
            return self._run(case, attempt, SqlTurnMemory(engine), started)
        finally:
            engine.dispose()

    def _run(
        self, case: EvalCase, attempt: int, memory: SqlTurnMemory, started: float
    ) -> AgentOutcome:
        llm = self._llm_for(case, attempt)
        noon = dt.datetime.combine(case.business_date, dt.time(12), dt.UTC)
        agent = ChatAgent(
            self._graph,
            clock=FixedBusinessClock(case.business_date),
            real_clock=FixedRealClock(noon),
            memory=memory,
            notices=self._world,
            options=self._options,
            timer=self._timer,
        )
        user = UserBinding(profile=lambda: persona_profile(case.persona_id))
        transcript: list[EvalMessage] = []
        tool_calls: list[EvalToolCall] = []
        cards: list[AgentCard] = []
        verdicts: dict[str, EligibilityStatus] = {}
        flags: list[str] = []
        status: AgentRunStatus = "ok"
        usage, rounds, longest = LlmUsage(), 0, 0
        for turn in case.turns:
            result = agent.run_turn(
                TurnRequest(
                    session_key=f"eval:{case.case_id}:{attempt}",
                    text=turn.text,
                    lang=case.lang,
                    channel="playground",  # never a button that could send something
                    forwarded=turn.forwarded,
                    user=user,
                ),
                llm,
            )
            transcript += [
                EvalMessage(role="user", text=result.user_text),
                EvalMessage(role="assistant", text=result.commentary),
            ]
            tool_calls += [
                EvalToolCall(
                    round_seq=rounds + call.round,
                    name=call.name,
                    args=call_arguments(ToolCall(call.name, call.arguments)),
                    error=call.error,
                )
                for call in result.calls
            ]
            cards += result.cards
            for ref in result.refs:
                if ref.notice is not None and ref.eligibility is not None:
                    verdicts[ref.notice.id] = ref.eligibility.status
            flags += [flag for flag in result.guard_flags if flag not in flags]
            if status == "ok":  # an outage in any turn counts, also if the last one is fine
                status = result.status
            usage += result.usage
            rounds += result.rounds
            longest = max(longest, result.rounds)
        return AgentOutcome(
            status=status,
            answer_type=result.answer_type,
            transcript=transcript,
            tool_calls=tool_calls,
            llm_rounds=longest,
            cards=cards,
            card_verdicts=verdicts,
            guard_flags=flags,
            latency_ms=max(0, round((self._timer() - started) * 1000)),
            usage=AgentUsage(
                input_tokens=usage.prompt_tokens,
                output_tokens=usage.completion_tokens,
                cached_tokens=usage.cached_tokens,
                reasoning_chars=usage.reasoning_chars,
                llm_ms=usage.latency_ms,
            ),
        )
