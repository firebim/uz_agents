"""Shared API dependencies: services, errors, business date, auth (spec 000 §3.3, REQ-000-8·10).

``create_app`` stores one :class:`AppServices` in ``app.state.services``. Routers read it
through the dependencies below so tests can inject a fixed clock, an SQLite engine and fake
jobs.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy import Engine
from sqlmodel import Session

from app.core.auth import AuthError, AuthUser, authenticate, authorize_admin
from app.core.clock import BusinessClock, BusinessDate, RealClock
from app.core.db import db_clock_reader
from app.core.locks import JobFunction
from app.core.settings import Settings

__all__ = [
    "ApiError",
    "AppServices",
    "get_services",
    "get_session",
    "get_business_date",
    "current_user",
    "require_admin",
    "CurrentUser",
    "AdminUser",
    "Services",
    "Business",
]

HEALTH_TIMEOUT_SECONDS = 5.0
"""REQ-000-13: ``/health`` gives up on the DB after this long."""

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "fixtures"
"""Repository ``fixtures/`` (same root as ``app.jobs.pipeline.FIXTURES_DIR``)."""


class ApiError(Exception):
    """An error answered with ``ErrorResponse`` (000 §3.3)."""

    def __init__(self, status: int, code: str, message_key: str = "error.generic") -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message_key = message_key


@dataclass
class AppServices:
    """Process-wide services for the API."""

    settings: Settings
    engine: Engine
    real_clock: RealClock
    jobs: Mapping[str, JobFunction] = field(default_factory=dict)
    health_timeout_seconds: float = HEALTH_TIMEOUT_SECONDS
    fixtures_dir: Path = FIXTURES_DIR

    def business_clock(self) -> BusinessClock:
        """``BusinessClock`` reading ``app_settings.clock_date`` on every resolve (REQ-000-4)."""
        return BusinessClock(
            self.real_clock,
            env_today=self.settings.clock_today,
            db_clock_date=db_clock_reader(self.engine),
        )


def get_services(request: Request) -> AppServices:
    return request.app.state.services


Services = Annotated[AppServices, Depends(get_services)]


def get_session(services: Services) -> Iterator[Session]:
    with Session(services.engine) as session:
        yield session


def get_business_date(services: Services) -> BusinessDate:
    """The business date for this request (REQ-000-1·4, DT-000-8~10)."""
    return services.business_clock().resolve()


Business = Annotated[BusinessDate, Depends(get_business_date)]


def current_user(
    services: Services,
    authorization: Annotated[str | None, Header()] = None,
) -> AuthUser:
    """Mini app user from ``Authorization`` (REQ-000-8, DT-000-1~7·16). 401 on failure."""
    settings = services.settings
    try:
        return authenticate(
            authorization,
            bot_token=settings.telegram_bot_token.get_secret_value(),
            allow_mock_auth=settings.allow_mock_auth,
            now=services.real_clock.now(),  # REQ-000-3: real time, not the business date
        )
    except AuthError as exc:
        raise ApiError(exc.status, exc.code) from None


CurrentUser = Annotated[AuthUser, Depends(current_user)]


def require_admin(
    services: Services,
    authorization: Annotated[str | None, Header()] = None,
    x_admin_token: Annotated[str | None, Header(alias="X-Admin-Token")] = None,
) -> AuthUser | None:
    """REQ-000-10: ``X-Admin-Token`` or an admin Telegram user, else 403 ``admin_forbidden``."""
    settings = services.settings
    try:
        return authorize_admin(
            admin_token_header=x_admin_token,
            authorization=authorization,
            admin_token=settings.admin_token.get_secret_value(),
            admin_telegram_ids=settings.admin_telegram_ids,
            bot_token=settings.telegram_bot_token.get_secret_value(),
            allow_mock_auth=settings.allow_mock_auth,
            now=services.real_clock.now(),
        )
    except AuthError as exc:
        raise ApiError(exc.status, exc.code) from None


AdminUser = Annotated[AuthUser | None, Depends(require_admin)]
