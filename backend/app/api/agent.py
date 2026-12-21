"""``POST /agent/chat``: the chat agent for a user of the mini app (060 §3.1, REQ-060-5).

Who asks comes from initData only (constitution 11). It is the agent of the Telegram chat, with
the same guards, limits and notices. A calendar button would not work outside of Telegram, so
there is a preview instead (DT-060-23).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.concurrency import run_in_threadpool

from app.agent.chat import TurnRequest
from app.agent.memory import user_session_keys
from app.agent.service import TurnLimited
from app.agent.tools import ServerIdentity
from app.api.agent_runtime import Runtime, chat_response
from app.api.deps import ApiError, Services
from app.api.profile_store import CurrentUser, get_current_user
from app.api.telegram import NotifyServices, user_lang
from app.schemas.agent import AgentChatRequest, AgentChatResponse
from app.schemas.common import ErrorResponse

__all__ = ["router"]

router = APIRouter(tags=["agent"])


@router.post(
    "/agent/chat",
    response_model=AgentChatResponse,
    responses={code: {"model": ErrorResponse} for code in (401, 422, 429)},
)
async def post_agent_chat(
    body: AgentChatRequest,
    user: Annotated[CurrentUser, Depends(get_current_user)],
    services: Services,
    notify: NotifyServices,
    runtime: Runtime,
    after: BackgroundTasks,
) -> AgentChatResponse:
    if not body.message.strip():
        raise ApiError(422, "invalid_request", "error.invalid_input")
    lang = body.lang or await run_in_threadpool(user_lang, services, notify, user.user_id)
    session_key = user_session_keys(user.user_id)["api"]
    trace = runtime.tracer.open(
        channel="api",
        session_key=session_key,
        lang=lang,
        synthetic_user=user.user_id in services.settings.demo_telegram_ids,
    )
    turn = TurnRequest(
        session_key=session_key,
        text=body.message,
        lang=lang,
        channel="api",
        user=runtime.bind(ServerIdentity(user.user_id)),
        trace=trace,
        limit_key=f"user:{user.user_id}",  # together with the Telegram chat
    )
    try:
        result = await runtime.users.answer(turn, strict=True)
    except TurnLimited:
        raise ApiError(429, "rate_limited") from None
    except Exception:
        # A response with an error runs no background tasks.
        await run_in_threadpool(runtime.tracer.store, trace)
        raise
    after.add_task(runtime.tracer.store, trace)
    return chat_response(trace, lang, result)
