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
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Literal, get_args

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langsmith import tracing_context

from app.agent.hooks import AgentHooks
from app.agent.prompts import synthesize_prompt, system_prompt, untrusted
from app.agent.state import MAX_LLM_ROUNDS, AgentState, LoggedCall, TurnContext
from app.agent.tools import (
    CardRef,
    SimulateEligibilityArgs,
    ToolCall,
    ToolContext,
    ToolRegistry,
    ToolTurn,
    build_registry,
)
from app.llm.client import ChatOptions, LlmError, LlmToolCall, LlmUsage
from app.schemas.agent import AgentCommentary, SlotName

__all__ = ["AgentGraph", "build_agent_graph", "run_graph"]

logger = logging.getLogger("app.agent.graph")

AgentGraph = CompiledStateGraph[AgentState, TurnContext, AgentState, AgentState]

_MAX_STEPS = 40
"""LangGraph's own limit. ``MAX_LLM_ROUNDS`` ends every turn long before it."""

_SLOTS = set(get_args(SlotName))
_SAFETY_KINDS = ("fraud", "out_of_scope")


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


def _current_opportunities(registry: ToolRegistry, ctx: ToolContext) -> Sequence[CardRef]:
    """What the rule engine can say without an LLM: the user's verdicts, or the open notices
    when there is no profile. The registry turns every failure into "nothing found"."""
    turn = ToolTurn()
    if registry.execute(ctx, turn, "get_my_opportunities", {}).error is None:
        return turn.cards
    turn = ToolTurn()
    listed = registry.execute(ctx, turn, "list_opportunities", {}).content
    for item in listed.get("notices", ()):
        registry.execute(ctx, turn, "get_notice_detail", {"notice_id": item["notice_id"]})
    return turn.cards


def build_agent_graph(hooks: AgentHooks, registry: ToolRegistry | None = None) -> AgentGraph:
    """Compile the graph. The result can be shared by all requests and threads."""
    tool_registry = registry or build_registry()

    def input_guard(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        ctx = runtime.context.tools
        guarded = hooks.input_guard(state["raw_text"], forwarded=state["forwarded"])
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
        try:
            answer = ctx.llm.chat_with_tools(state["messages"], schemas, options=_options(ctx))
        except LlmError as exc:
            return {"round": number, "pending": (), "error": exc.reason}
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
            if call.name == "simulate_eligibility" and result.error is None:
                slots |= _simulated_facts(call)
        return {"messages": messages, "calls": tuple(calls), "sim_slots": slots, "pending": ()}

    def synthesize(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        ctx = runtime.context
        prompt = synthesize_prompt(ctx.tools.lang, cut_short=state["loop_stopped"])
        # As a user message: some chat templates refuse a second system message, and another
        # first one would lose the server's prefix cache.
        messages = [*state["messages"], {"role": "user", "content": prompt}]
        try:
            final = ctx.llm.chat_structured(messages, AgentCommentary, options=_options(ctx))
        except LlmError as exc:
            return {"error": exc.reason}
        return {"answer": final.value, "usage": state["usage"] + final.usage}

    def after_synthesize(state: AgentState) -> Literal["output_guard", "respond"]:
        return "output_guard" if state["error"] is None else "respond"

    def output_guard(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        ctx, answer, turn = runtime.context.tools, state["answer"], state["turn"]
        cards = hooks.cards.render(ctx, turn, answer.answer_type, state["risk_hints"])
        guarded = hooks.output_guard(
            answer,
            lang=ctx.lang,
            worked=frozenset(c.name for c in state["calls"] if c.error is None),
            cards=cards,
        )
        for flag in guarded.flags:
            turn.flag(flag)
        return {
            "cards": cards,
            "answer_type": guarded.answer_type,
            "commentary": guarded.commentary,
            "asked_slots": guarded.asked_slots,
        }

    def respond(state: AgentState, runtime: Runtime[TurnContext]) -> AgentState:
        if state["error"] is None:
            return {"status": "ok"}
        logger.warning("agent_llm_failed round=%d reason=%s", state["round"], state["error"])
        state["turn"].flag("llm_failed")
        ctx = runtime.context.tools
        return {  # DT-060-12, and DT-060-20 holds during an outage too
            "status": "fallback_offline",
            "cards": hooks.cards.offline(
                ctx,
                _current_opportunities(tool_registry, ctx),
                state["risk_hints"],
                [ref for ref in state["turn"].cards if ref.kind in _SAFETY_KINDS],
            ),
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
