"""The agent as a hand-built LangGraph ``StateGraph`` (060 REQ-060-1, DT-060-9~12).

::

    input_guard -> agent <-> tools
                     |
                     +-> synthesize -> output_guard -> respond

* ``agent`` picks tools (``tools``, no ``response_format``); ``synthesize`` writes the prose
  (``response_format``, no ``tools``). The server answers HTTP 400 to both at once.
* Text next to tool calls is dropped: nothing in it has been checked.
* An ``LlmError`` in either of them goes straight to ``respond``, which answers from the rule
  engine, marked ``[OFFLINE]``. Any other exception is a bug and is not hidden.

The compiled graph keeps nothing between turns and has no checkpointer; the memory of a
conversation is ``agent_turns``. Importing LangGraph is slow and takes tens of MB, so import
this module only where a turn is run.
"""

from __future__ import annotations

import json
import logging
import secrets
from dataclasses import replace
from typing import Any, Literal, get_args

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context

from app.agent.fallback import current_opportunities
from app.agent.hooks import AgentHooks
from app.agent.prompts import synthesize_prompt, system_prompt, untrusted
from app.agent.state import MAX_LLM_ROUNDS, AgentState, LoggedCall, TurnContext
from app.agent.tools import (
    SimulateEligibilityArgs,
    ToolCall,
    ToolRegistry,
    ToolTurn,
    build_registry,
)
from app.agent.tracing import StepRecorder, machine_code
from app.llm.client import ChatOptions, LlmError, LlmToolCall, LlmUsage
from app.schemas.agent import AgentCard, AgentCommentary, SlotName

__all__ = ["AgentGraph", "build_agent_graph", "run_graph"]

logger = logging.getLogger("app.agent.graph")

AgentGraph = CompiledStateGraph[AgentState, TurnContext, AgentState, AgentState]

_MAX_STEPS = 40
"""LangGraph's own limit. ``MAX_LLM_ROUNDS`` ends every turn long before it."""

_SLOTS = set(get_args(SlotName))
_SAFETY_KINDS = ("fraud", "out_of_scope")
_REFUSED = ("blocked_provenance", "duplicate_call")
"""Tool errors that are a guard's decision. The others are the model's or ours."""


def _options(ctx: TurnContext) -> ChatOptions:
    """Options of the next LLM call, with no more time than the turn has left."""
    if ctx.deadline is None:
        return ctx.options
    left = ctx.deadline - ctx.timer()
    if left <= 0:
        raise LlmError("turn_timeout")
    return replace(ctx.options, timeout=min(ctx.options.time_limit, left))


def _simulated_facts(call: LlmToolCall) -> dict[str, Any]:
    """The facts of a simulation that worked, as the tool read them."""
    args = SimulateEligibilityArgs.model_validate(json.loads(call.arguments))
    return args.model_dump(mode="json", include=_SLOTS, exclude_none=True)


def _readable(arguments: str) -> Any:
    """Tool arguments for a trace payload: as data if they are JSON, else the text."""
    try:
        return json.loads(arguments)
    except (ValueError, RecursionError):  # the second one: thousands of brackets
        return arguments


def _trace_llm(
    ctx: TurnContext,
    name: str,
    round_seq: int,
    started: float,
    *,
    usage: LlmUsage | None = None,
    error: LlmError | None = None,
    attrs: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    shared: dict[str, Any] = {
        "gen_ai.operation.name": "chat",
        "gen_ai.request.model": ctx.llm.model,
    }
    if usage is not None:
        shared |= {
            "gen_ai.usage.input_tokens": usage.prompt_tokens,
            "gen_ai.usage.output_tokens": usage.completion_tokens,
            "app.cached_tokens": usage.cached_tokens,
            "app.reasoning_chars": usage.reasoning_chars,
        }
    if error is not None:
        shared["error.type"] = machine_code(error.reason)
    ctx.trace.step(
        "llm",
        name,
        round_seq,
        started=started,
        status="ok" if error is None else "error",
        attrs={**shared, **(attrs or {})},
        payload=payload,
    )


def _trace_respond(
    trace: StepRecorder, round_seq: int, started: float, status: str, cards: list[AgentCard]
) -> None:
    """Kinds of cards only. What is written on them can be a user's profile."""
    attrs = {"app.status": status, "app.cards": [card.kind for card in cards]}
    trace.step("respond", "respond", round_seq, started=started, attrs=attrs)


def build_agent_graph(hooks: AgentHooks, registry: ToolRegistry | None = None) -> AgentGraph:
    """Compile the graph. The result can be shared by all requests and threads."""
    tool_registry = registry or build_registry()

    def input_guard(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        ctx, trace = runtime.context.tools, runtime.context.trace
        started = trace.clock()
        guarded = hooks.input_guard(state["raw_text"], forwarded=state["forwarded"])
        trace.step(
            "guard",
            "input_guard",
            0,
            started=started,
            attrs={"app.guard_flags": list(guarded.flags), "app.forwarded": state["forwarded"]},
            payload={"text": guarded.text},
        )
        turn = ToolTurn.begin(
            guarded.text,
            forwarded=state["forwarded"],
            trusted_notice_ids=state["trusted_notice_ids"],
        )
        for flag in guarded.flags:
            turn.flag(flag)
        text = guarded.text
        if state["forwarded"]:  # stored like this too, so it stays marked in later turns
            text = untrusted(text, secrets.token_hex(8))
        return {
            "raw_text": "",
            "masked_text": guarded.text,
            "sent_text": text,
            "risk_hints": guarded.risk_hints,
            "turn": turn,
            "messages": [
                {"role": "system", "content": system_prompt(ctx.today, ctx.lang)},
                *state["history"],
                {"role": "user", "content": text},
            ],
            "round": 0,
            "pending": (),
            "calls": (),
            "sim_slots": {},
            "loop_stopped": False,
            "usage": LlmUsage(),
            "error": None,
        }

    def agent(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        ctx, number = runtime.context, state["round"] + 1
        schemas = tool_registry.openai_tools(with_user=ctx.tools.user is not None)
        started = ctx.trace.clock()
        try:
            answer = ctx.llm.chat_with_tools(state["messages"], schemas, options=_options(ctx))
        except LlmError as exc:
            _trace_llm(ctx, "agent", number, started, error=exc)
            return {"round": number, "pending": (), "error": exc.reason}
        asked = [{"name": c.name, "arguments": _readable(c.arguments)} for c in answer.tool_calls]
        _trace_llm(
            ctx,
            "agent",
            number,
            started,
            usage=answer.usage,
            attrs={"app.tool_calls": len(asked)},
            # Text next to the calls is dropped unchecked, so not even the trace repeats it.
            payload={"tool_calls": asked, "content_dropped_chars": len(answer.content or "")},
        )
        update: AgentState = {
            "round": number,
            "pending": (),
            "usage": state["usage"] + answer.usage,
        }
        if answer.tool_calls and number >= MAX_LLM_ROUNDS:  # DT-060-10
            state["turn"].flag("loop_stopped")
            update["loop_stopped"] = True
        elif answer.tool_calls:  # DT-060-9; ``to_message`` leaves the text out
            update["pending"] = answer.tool_calls
            update["messages"] = [*state["messages"], answer.to_message()]
        # Text without tool calls is dropped too: ``synthesize`` writes the answer.
        return update

    def after_agent(state: AgentState) -> Literal["tools", "synthesize", "respond"]:
        if state["error"] is not None:
            return "respond"
        return "tools" if state["pending"] else "synthesize"

    def tools(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        pending = state["pending"]
        results = tool_registry.execute_round(  # refuses repeated calls (DT-060-11)
            runtime.context.tools,
            state["turn"],
            [ToolCall(call.name, call.arguments) for call in pending],
        )
        messages, calls = list(state["messages"]), list(state["calls"])
        slots = dict(state["sim_slots"])
        for call, result in zip(pending, results, strict=True):
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result.to_json()})
            calls.append(LoggedCall(state["round"], call.name, call.arguments, result.error))
            name = call.name if tool_registry.knows(call.name) else "unknown_tool"
            runtime.context.trace.step(
                "tool",
                name,
                state["round"],
                duration_ms=result.duration_ms,
                status="ok"
                if result.error is None
                else "blocked"
                if result.error in _REFUSED
                else "error",
                attrs={
                    "gen_ai.operation.name": "execute_tool",
                    "gen_ai.tool.name": name,
                    **({"error.type": result.error} if result.error else {}),
                },
                payload={"arguments": _readable(call.arguments), "result": result.content},
            )
            if call.name == "simulate_eligibility" and result.error is None:
                slots |= _simulated_facts(call)
        return {"messages": messages, "calls": tuple(calls), "sim_slots": slots, "pending": ()}

    def synthesize(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        ctx = runtime.context
        prompt = synthesize_prompt(ctx.tools.lang, cut_short=state["loop_stopped"])
        # As a user message: some chat templates refuse a second system message, and another
        # first one would lose the server's prefix cache.
        messages = [*state["messages"], {"role": "user", "content": prompt}]
        started = ctx.trace.clock()
        try:
            final = ctx.llm.chat_structured(messages, AgentCommentary, options=_options(ctx))
        except LlmError as exc:
            _trace_llm(ctx, "synthesize", state["round"], started, error=exc)
            return {"error": exc.reason}
        _trace_llm(
            ctx,
            "synthesize",
            state["round"],
            started,
            usage=final.usage,
            attrs={"gen_ai.output.type": "json", "app.answer_type": final.value.answer_type},
            # Without a payload for now: ``output_guard`` decides whether the draft may be shown.
        )
        return {"answer": final.value, "usage": state["usage"] + final.usage}

    def after_synthesize(state: AgentState) -> Literal["output_guard", "respond"]:
        return "output_guard" if state["error"] is None else "respond"

    def output_guard(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        ctx, answer, turn = runtime.context.tools, state["answer"], state["turn"]
        trace = runtime.context.trace
        started = trace.clock()
        cards = hooks.cards.render(ctx, turn, answer.answer_type, state["risk_hints"])
        guarded = hooks.output_guard(
            answer,
            lang=ctx.lang,
            worked=frozenset(c.name for c in state["calls"] if c.error is None),
            cards=cards,
        )
        for flag in guarded.flags:
            turn.flag(flag)
        # What the guard keeps from the user must not reach the public trace viewer either.
        trace.set_payload(
            "synthesize",
            {"blocked": True, "flags": list(guarded.flags)}
            if guarded.flags
            else answer.model_dump(mode="json"),
        )
        trace.step(
            "guard",
            "output_guard",
            state["round"],
            started=started,
            status="blocked" if guarded.flags else "ok",
            attrs={
                "app.guard_flags": list(guarded.flags),
                "app.answer_type": guarded.answer_type,
            },
            payload={"commentary": guarded.commentary},
        )
        return {
            "cards": cards,
            "answer_type": guarded.answer_type,
            "commentary": guarded.commentary,
            "asked_slots": guarded.asked_slots,
        }

    def respond(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        trace = runtime.context.trace
        started = trace.clock()
        if state["error"] is None:
            _trace_respond(trace, state["round"], started, "ok", state["cards"])
            return {"status": "ok"}
        logger.warning("agent_llm_failed round=%d reason=%s", state["round"], state["error"])
        state["turn"].flag("llm_failed")
        ctx = runtime.context.tools
        cards = hooks.cards.offline(
            ctx,
            current_opportunities(tool_registry, ctx),
            state["risk_hints"],
            [ref for ref in state["turn"].cards if ref.kind in _SAFETY_KINDS],
        )
        _trace_respond(trace, state["round"], started, "fallback_offline", cards)
        return {  # DT-060-12, and DT-060-20 holds during an outage too
            "status": "fallback_offline",
            "cards": cards,
            "answer_type": None,
            "commentary": "",
            "asked_slots": (),
        }

    graph = StateGraph(AgentState, context_schema=TurnContext)
    graph.add_node("input_guard", input_guard)
    graph.add_node("agent", agent)
    graph.add_node("tools", tools)
    graph.add_node("synthesize", synthesize)
    graph.add_node("output_guard", output_guard)
    graph.add_node("respond", respond)
    graph.add_edge(START, "input_guard")
    graph.add_edge("input_guard", "agent")
    graph.add_conditional_edges("agent", after_agent)
    graph.add_edge("tools", "agent")
    graph.add_conditional_edges("synthesize", after_synthesize)
    graph.add_edge("output_guard", "respond")
    graph.add_edge("respond", END)
    return graph.compile()


def run_graph(graph: AgentGraph, state: AgentState, context: TurnContext) -> AgentState:
    """Run one turn. LangSmith stays off whatever the environment says: its tracer would send
    the state, with the user's text, to an outside service (constitution 3)."""
    with tracing_context(enabled=False):
        result = graph.invoke(state, context=context, config={"recursion_limit": _MAX_STEPS})
    return result  # type: ignore[return-value]
