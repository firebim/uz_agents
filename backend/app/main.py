"""FastAPI app factory (spec 000 §3.1·3.3, REQ-000-11·16·26·27).

Run with ``uvicorn app.main:create_app --factory`` (from ``backend/``). The factory reads
and checks the environment; a bad configuration stops the start and logs only the
variable names (REQ-000-27).

``create_app`` assembles every router: system (000), ``me``/``opportunities`` (020),
``notices`` (010), ``telegram``/``calendar`` (030), ``admin`` (050) and ``agent``/``playground``
(060, without importing LangGraph until the first turn). The routers' storage
ports are wired here to the database (``SqlProfileStore``, ``SqlNoticeReader``), the
initData user (000 REQ-000-8, with 030 REQ-030-8 on every authenticated request) and the
business date (000 REQ-000-1).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.agent.budget import create_budget_tables
from app.agent.inflight import create_inflight_table
from app.agent.memory import create_agent_tables
from app.agent.tracing import create_trace_tables
from app.api import admin as admin_api
from app.api import agent as agent_api
from app.api import calendar as calendar_api
from app.api import clock as clock_api
from app.api import config as config_api
from app.api import health as health_api
from app.api import jobs as jobs_api
from app.api import me as me_api
from app.api import notices as notices_api
from app.api import opportunities as opportunities_api
from app.api import playground as playground_api
from app.api import profile_store
from app.api import telegram as telegram_api
from app.api.deps import FIXTURES_DIR, ApiError, AppServices, current_user, get_services
from app.core.auth import AuthError, AuthUser
from app.core.clock import RealClock, SystemClock
from app.core.db import create_core_tables, make_engine
from app.core.locks import JobFunction
from app.core.logging import install_log_masking
from app.core.settings import Settings, load_settings
from app.ingest.store import create_notice_tables
from app.jobs import JobWiring, build_jobs, sql_notice_info
from app.jobs.job_runs import create_job_run_tables
from app.llm.client import ChatLlm
from app.notify.notifier import TelegramBotApi
from app.notify.store import create_notify_tables
from app.rules.phase import notice_phase
from app.schemas.common import ErrorResponse, Lang
from app.schemas.notice import NoticeForRules

__all__ = ["create_app", "CORS_METHODS", "CORS_HEADERS"]

logger = logging.getLogger("app.main")

OTLP_FLUSH_SECONDS = 4.0
"""Added to ``telegram_agent.DRAIN_SECONDS`` this stays below the 30 s that Render gives us."""

CORS_METHODS = ["GET", "PUT", "POST", "OPTIONS"]
"""REQ-000-16."""

CORS_HEADERS = ["Authorization", "Content-Type"]
"""REQ-000-16. ``X-Admin-Token`` is server-to-server only and deliberately absent."""

_HTTP_CODES = {404: "not_found", 405: "method_not_allowed"}


def _error(status: int, code: str, message_key: str = "error.generic", headers=None):
    body = ErrorResponse(code=code, message_key=message_key).model_dump()
    return JSONResponse(status_code=status, content=body, headers=headers)


def create_all_tables(engine: Engine) -> None:
    """Every table of 000~060, created if missing (idempotent)."""
    create_core_tables(engine)
    create_notice_tables(engine)
    create_notify_tables(engine)
    profile_store.create_profile_tables(engine)
    create_job_run_tables(engine)
    create_agent_tables(engine)
    create_inflight_table(engine)
    create_trace_tables(engine)
    create_budget_tables(engine)


# --- router wiring ----------------------------------------------------------------------------


def _store(services: Annotated[AppServices, Depends(get_services)]) -> profile_store.ProfileStore:
    return profile_store.SqlProfileStore(services.engine)


def _user(
    services: Annotated[AppServices, Depends(get_services)],
    user: Annotated[AuthUser, Depends(current_user)],
    authorization: Annotated[str | None, Header()] = None,
) -> profile_store.CurrentUser:
    """The initData user for the 010/020 routers. Applies 030 REQ-030-8 (DT-030-5·6)."""
    telegram_api.apply_init_data_write_access(services, user, authorization)
    return profile_store.CurrentUser(user.id, user.language_code)


def _today(services: Annotated[AppServices, Depends(get_services)]):  # noqa: ANN202 - date
    return services.business_clock().today()


def _notice_reader(
    services: Annotated[AppServices, Depends(get_services)],
) -> notices_api.NoticeReader:
    return notices_api.SqlNoticeReader(services.engine)


def _notice_lang(
    services: Annotated[AppServices, Depends(get_services)],
    user: Annotated[profile_store.CurrentUser, Depends(profile_store.get_current_user)],
) -> Lang:
    """Stored profile ``lang``, else the first-visit rule (000 REQ-000-21)."""
    profile = profile_store.SqlProfileStore(services.engine).get_profile(user.user_id)
    if profile is not None and profile.lang is not None:
        return profile.lang
    return profile_store.default_lang(user.language_code)


def _calendar_url(
    services: Annotated[AppServices, Depends(get_services)],
) -> notices_api.CalendarUrlBuilder:
    """030 §3.1 ``calendar_url`` with this request's business date for the phase."""
    today = services.business_clock().today()
    base = services.settings.api_base_url

    def build(notice: NoticeForRules, lang: Lang) -> str | None:
        if not base:
            return None
        phase = notice_phase(notice.open_on, notice.deadline, today)
        return calendar_api.build_calendar_url(
            base, notice.id, lang=lang, deadline=notice.deadline, phase=phase
        )

    return build


def _wire_routers(
    app: FastAPI,
    services: AppServices,
    bot_api: TelegramBotApi | None,
    agent_llm: Callable[[], ChatLlm] | None,
) -> None:
    store = profile_store.SqlProfileStore(services.engine)
    telegram_api.configure_notify_api(
        app,
        notices=sql_notice_info(services.engine),
        profiles=store.get_profile,
        bot_api=bot_api,
        init_db=False,  # create_all_tables already ran
        agent_llm=agent_llm,
    )
    overrides = app.dependency_overrides
    overrides[profile_store.get_profile_store] = _store
    overrides[profile_store.get_current_user] = _user
    overrides[profile_store.get_today] = _today
    overrides[notices_api.get_notice_reader] = _notice_reader
    overrides[notices_api.get_notice_lang] = _notice_lang
    overrides[notices_api.get_calendar_url_builder] = _calendar_url


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message_key)

    @app.exception_handler(AuthError)
    async def _auth_error(_: Request, exc: AuthError) -> JSONResponse:
        return _error(exc.status, exc.code)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, __: RequestValidationError) -> JSONResponse:
        # Every body/path validation failure is 422 invalid_request (000 §3.3).
        return _error(422, "invalid_request", "error.invalid_input")

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, f"http_{exc.status_code}")
        return _error(exc.status_code, code, headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.error("unhandled_error error=%s", type(exc).__name__)
        return _error(500, "internal_error")


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Chat turns outlive their webhook request, so they are picked up and waited for here
    (REQ-060-14)."""
    agent = app.state.notify.agent
    try:
        await asyncio.to_thread(app.state.agent.traces.reclaim)
    except Exception as exc:  # DB asleep: start anyway, like ``create_app``
        logger.error("agent_trace_reclaim_failed error=%s", type(exc).__name__)
    await agent.start()
    yield
    try:
        await agent.stop()
    finally:
        # After the turns, which store their traces last.
        otlp = app.state.agent.otlp
        if otlp is not None and not await asyncio.to_thread(otlp.flush, OTLP_FLUSH_SECONDS):
            logger.warning("agent_trace_export_unfinished")


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    real_clock: RealClock | None = None,
    jobs: Mapping[str, JobFunction] | None = None,
    init_db: bool = True,
    bot_api: TelegramBotApi | None = None,
    job_wiring: Mapping[str, object] | None = None,
    fixtures_dir: Path | None = None,
    agent_llm: Callable[[], ChatLlm] | None = None,
) -> FastAPI:
    """Build the API. Arguments other than ``settings`` are for tests.

    ``bot_api`` replaces the Telegram client (fake HTTP in tests); ``job_wiring`` passes
    extra ``JobWiring`` fields (e.g. ``llm_factory``) to the built-in ``pipeline``/``remind``;
    ``agent_llm`` makes the LLM of the chat agent.
    """
    if settings is None:
        settings = load_settings("api")  # raises ConfigError (REQ-000-11·27)
    install_log_masking(settings.secret_values())  # REQ-000-26

    if engine is None:
        engine = make_engine(settings.database_url.get_secret_value())
    if init_db:
        try:
            create_all_tables(engine)
        except Exception as exc:  # DB asleep or down: start anyway, /health reports it
            logger.warning("db_init_failed error=%s", type(exc).__name__)

    clock = real_clock or SystemClock()
    if bot_api is None:
        bot_api = TelegramBotApi(settings.telegram_bot_token.get_secret_value(), real_clock=clock)
    fixtures = fixtures_dir or FIXTURES_DIR
    if jobs is None:
        wiring = JobWiring(
            settings=settings,
            real_clock=clock,
            bot_api=bot_api,
            fixtures_dir=fixtures,
            **dict(job_wiring or {}),  # type: ignore[arg-type]
        )
        jobs = build_jobs(wiring)

    app = FastAPI(title="uz_agents API", version=settings.version, lifespan=_lifespan)
    services = AppServices(
        settings=settings, engine=engine, real_clock=clock, jobs=jobs, fixtures_dir=fixtures
    )
    app.state.services = services

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),  # exact origins, never "*" (REQ-000-16)
        allow_methods=CORS_METHODS,
        allow_headers=CORS_HEADERS,
        allow_credentials=False,
    )
    _install_error_handlers(app)

    _wire_routers(app, services, bot_api, agent_llm)

    app.include_router(health_api.router)
    app.include_router(config_api.router)
    app.include_router(clock_api.router)
    app.include_router(jobs_api.router)
    app.include_router(admin_api.router)
    app.include_router(me_api.router)
    app.include_router(opportunities_api.router)
    app.include_router(notices_api.router)
    app.include_router(calendar_api.router)
    app.include_router(telegram_api.router)
    app.include_router(agent_api.router)
    app.include_router(playground_api.router)
    return app
