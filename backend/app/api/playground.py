"""``POST /playground/chat``: the public demo of the agent (060 REQ-060-15·19, DT-060-29·30).

Open to everybody, so it can do nothing: the user is a synthetic persona chosen from four, the
notices are synthetic, no button sends anything. What is left to protect is the LLM server, with
a budget per day and address, and the database, where traces and turns are kept by count.

Nobody is refused. Over the budget the same question gets an ``[OFFLINE]`` answer of the rule
engine, and HTTP 200. The answer carries its own trace, so the page needs no right to read any
other.
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.concurrency import run_in_threadpool

from app.agent.budget import client_ip
from app.agent.chat import TurnRequest
from app.agent.memory import trim_turns
from app.agent.tools import UserBinding
from app.agent.tracing import TurnTrace
from app.api.agent_runtime import AgentRuntime, Runtime, chat_response
from app.api.deps import ApiError, AppServices, Services
from app.eval.world import persona_profile
from app.schemas.agent import PlaygroundChatRequest, PlaygroundChatResponse
from app.schemas.common import ErrorResponse

__all__ = ["KEEP_TURNS", "SESSION_PREFIX", "router"]

router = APIRouter(tags=["playground"])

SESSION_PREFIX = "playground:"
KEEP_TURNS = 2000
"""Remembered turns of all visitors together."""


def _store(services: AppServices, runtime: AgentRuntime, trace: TurnTrace) -> None:
    runtime.tracer.store(trace)
    trim_turns(services.engine, SESSION_PREFIX, KEEP_TURNS)


@router.post(
    "/playground/chat",
    response_model=PlaygroundChatResponse,
    responses={422: {"model": ErrorResponse}},
)
async def post_playground_chat(
    body: PlaygroundChatRequest,
    request: Request,
    services: Services,
    runtime: Runtime,
    after: BackgroundTasks,
) -> PlaygroundChatResponse:
    if not body.message.strip():
        raise ApiError(422, "invalid_request", "error.invalid_input")
    ip = client_ip(
        request.headers.getlist("x-forwarded-for"),
        request.client.host if request.client else None,
        services.settings.trusted_proxy_hops,
    )
    persona = body.persona_id
    # The persona is part of the key: what one was told is nothing that another one knows.
    session_key = f"{SESSION_PREFIX}{persona}:{body.session_id}"
    trace = runtime.tracer.open(
        channel="playground",
        session_key=session_key,
        lang=body.lang,
        mode="playground",
        attrs={"app.persona_id": persona},
    )
    turn = TurnRequest(
        session_key=session_key,
        text=body.message,
        lang=body.lang,
        channel="playground",
        user=UserBinding(profile=lambda: persona_profile(persona)),
        trace=trace,
        limit_key=f"ip:{ip}",  # a visitor can make up any number of session ids
    )
    try:
        result = await runtime.playground.answer(turn, admit=lambda: runtime.budget.take(ip))
    except Exception:
        # A response with an error runs no background tasks.
        await run_in_threadpool(runtime.tracer.store, trace)
        raise
    after.add_task(_store, services, runtime, trace)
    return PlaygroundChatResponse(
        reply=chat_response(trace, body.lang, result), trace=trace.detail()
    )
