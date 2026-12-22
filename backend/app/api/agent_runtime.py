"""The chat agent of this process and everything its three channels share (060 §3.1).

Telegram, ``POST /agent/chat`` and ``POST /playground/chat`` answer through
:class:`~app.agent.service.AgentService`. There are two of them, because the Playground lives in
another world: the synthetic notices and personas of the eval harness on 2027-07-04. It is given
no reader of profiles or notices of the real database, so it has none to misuse (REQ-060-15). Being
the world of the eval harness, a bad answer there can be replayed as a test case
(``app.eval promote-failure --trace-id``).

Both use one :class:`~app.agent.service.TurnGate`: they call the same LLM server.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated

from fastapi import Depends, Request

from app.agent.budget import DailyBudget
from app.agent.chat import TurnResult
from app.agent.memory import SqlTurnMemory
from app.agent.production import PRODUCT_VERSION
from app.agent.service import AgentService, TurnGate, TurnLimits
from app.agent.tools import NoticeSource, ServerIdentity, SqlNoticeSource, UserBinding
from app.agent.tracing import DbTraceSink, JsonLogTraceSink, Tracer, TraceSink, TurnTrace
from app.api.deps import AppServices
from app.api.profile_store import SqlProfileStore
from app.core.clock import FixedBusinessClock
from app.core.settings import Settings
from app.eval.world import EVAL_DATE, EvalWorld
from app.llm.client import ChatLlm, QwenClient
from app.notify.render import ProfileReader
from app.schemas.agent import AgentChatResponse
from app.schemas.common import Lang

if TYPE_CHECKING:
    from app.agent.otlp_sink import OtlpTraceSink

__all__ = ["AgentRuntime", "Runtime", "chat_response", "make_agent_runtime"]


@dataclass(frozen=True)
class AgentRuntime:
    users: AgentService
    """Real users, on the real notices."""
    playground: AgentService
    """Synthetic personas, on the synthetic notices."""
    traces: DbTraceSink
    tracer: Tracer
    budget: DailyBudget
    bind: Callable[[ServerIdentity], UserBinding]
    notices: NoticeSource
    otlp: OtlpTraceSink | None = None
    """Set with ``OTLP_ENDPOINT`` only. The app flushes it when it ends (060 §3.5)."""


def _otlp_sink(settings: Settings, secrets: list[str]) -> OtlpTraceSink | None:
    """``None``, and the module is not even imported, without ``OTLP_ENDPOINT``."""
    if not settings.otlp_endpoint:
        return None
    from app.agent.otlp_sink import OtlpTraceSink

    auth = settings.otlp_auth_header.get_secret_value()
    return OtlpTraceSink(
        settings.otlp_endpoint,
        headers={"Authorization": auth} if auth else None,
        secret_values=secrets,
    )


def make_agent_runtime(
    services: AppServices, profiles: ProfileReader, llm: Callable[[], ChatLlm] | None = None
) -> AgentRuntime:
    """Cheap: the LLM client and the graph are made on the first turn. ``llm`` replaces the Qwen
    client in tests."""
    settings, engine, clock = services.settings, services.engine, services.real_clock
    reports = SqlProfileStore(engine)
    secrets = settings.secret_values()
    trace_key = settings.trace_hmac_key.get_secret_value()
    daily_limit = settings.playground_daily_limit

    def qwen() -> ChatLlm:
        return QwenClient(
            base_url=settings.llm_base_url.get_secret_value(),
            api_key=settings.llm_api_key.get_secret_value(),
            model=settings.llm_model,
        )

    def bind(who: ServerIdentity) -> UserBinding:
        return UserBinding(
            profile=lambda: profiles(who.user_id),
            on_list=lambda notice_id: reports.get_self_report(who.user_id, notice_id),
            identity=who,
        )

    notices = SqlNoticeSource(engine)
    memory, gate = SqlTurnMemory(engine), TurnGate()
    traces = DbTraceSink(engine, clock)
    otlp = _otlp_sink(settings, secrets)
    sinks: list[TraceSink] = [traces, JsonLogTraceSink()]
    if otlp is not None:
        sinks.append(otlp)
    return AgentRuntime(
        users=AgentService(
            llm=llm or qwen,
            secrets=secrets,
            clock=services.business_clock(),
            real_clock=clock,
            memory=memory,
            notices=notices,
            gate=gate,
        ),
        playground=AgentService(
            llm=llm or qwen,
            secrets=secrets,
            clock=FixedBusinessClock(EVAL_DATE),
            real_clock=clock,
            memory=memory,
            notices=EvalWorld(),
            gate=gate,
            # The turn limits are for users (REQ-060-14). Here the budget decides who gets a live
            # answer (DT-060-29), and it never allows more than this.
            limits=TurnLimits(per_minute=daily_limit, per_day=daily_limit),
        ),
        traces=traces,
        tracer=Tracer(
            sinks,
            key=trace_key,
            prompt_version=PRODUCT_VERSION,
            secret_values=secrets,
        ),
        budget=DailyBudget(engine, clock, daily_limit=daily_limit, key=trace_key),
        bind=bind,
        notices=notices,
        otlp=otlp,
    )


def get_agent_runtime(request: Request) -> AgentRuntime:
    return request.app.state.agent


Runtime = Annotated[AgentRuntime, Depends(get_agent_runtime)]


def chat_response(trace: TurnTrace, lang: Lang, result: TurnResult) -> AgentChatResponse:
    return AgentChatResponse(
        trace_id=trace.trace_id,
        status=result.status,
        lang=lang,
        # An ``[OFFLINE]`` summary answers no kind of question in particular.
        answer_type=result.answer_type or "general",
        commentary=result.commentary,
        asked_slots=list(result.asked_slots),
        cards=list(result.cards),
    )
