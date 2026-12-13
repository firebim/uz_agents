"""FastAPI app factory (spec 000 §3.1·3.3, REQ-000-11·16·26·27).

Run with ``uvicorn app.main:create_app --factory`` (from ``backend/``). The factory reads
and checks the environment; a bad configuration stops the start and logs only the
variable names (REQ-000-27).
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import clock as clock_api
from app.api import config as config_api
from app.api import health as health_api
from app.api import jobs as jobs_api
from app.api.deps import ApiError, AppServices
from app.core.auth import AuthError
from app.core.clock import RealClock, SystemClock
from app.core.db import create_core_tables, make_engine
from app.core.locks import JobFunction
from app.core.logging import install_log_masking
from app.core.settings import Settings, load_settings
from app.schemas.common import ErrorResponse

__all__ = ["create_app", "CORS_METHODS", "CORS_HEADERS"]

logger = logging.getLogger("app.main")

CORS_METHODS = ["GET", "PUT", "POST", "OPTIONS"]
"""REQ-000-16."""

CORS_HEADERS = ["Authorization", "Content-Type"]
"""REQ-000-16. ``X-Admin-Token`` is server-to-server only and deliberately absent."""

_HTTP_CODES = {404: "not_found", 405: "method_not_allowed"}


def _error(status: int, code: str, message_key: str = "error.generic", headers=None):
    body = ErrorResponse(code=code, message_key=message_key).model_dump()
    return JSONResponse(status_code=status, content=body, headers=headers)


def _default_jobs() -> Mapping[str, JobFunction]:
    """Job functions registered by ``app.jobs`` as ``JOBS`` (T-13/T-14), if any yet."""
    module = importlib.import_module("app.jobs")
    return dict(getattr(module, "JOBS", {}))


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


def create_app(
    settings: Settings | None = None,
    *,
    engine: Engine | None = None,
    real_clock: RealClock | None = None,
    jobs: Mapping[str, JobFunction] | None = None,
    init_db: bool = True,
) -> FastAPI:
    """Build the API. Arguments other than ``settings`` are for tests."""
    if settings is None:
        settings = load_settings("api")  # raises ConfigError (REQ-000-11·27)
    install_log_masking(settings.secret_values())  # REQ-000-26

    if engine is None:
        engine = make_engine(settings.database_url.get_secret_value())
    if init_db:
        try:
            create_core_tables(engine)
        except Exception as exc:  # DB asleep or down: start anyway, /health reports it
            logger.warning("db_init_failed error=%s", type(exc).__name__)

    app = FastAPI(title="uz_agents API", version=settings.version)
    app.state.services = AppServices(
        settings=settings,
        engine=engine,
        real_clock=real_clock or SystemClock(),
        jobs=_default_jobs() if jobs is None else jobs,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),  # exact origins, never "*" (REQ-000-16)
        allow_methods=CORS_METHODS,
        allow_headers=CORS_HEADERS,
        allow_credentials=False,
    )
    _install_error_handlers(app)

    app.include_router(health_api.router)
    app.include_router(config_api.router)
    app.include_router(clock_api.router)
    app.include_router(jobs_api.router)
    return app
