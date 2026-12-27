"""Database engine, sessions and the ``app_settings`` table (spec 000 REQ-000-4·12).

Production uses Supabase Postgres. Tests use SQLite (in memory or a temp file); the same
code paths run on both.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, text
from sqlalchemy.pool import StaticPool
from sqlmodel import Field, Session, SQLModel, create_engine, select

__all__ = [
    "APP_SETTINGS_ID",
    "DB_CONNECT_TIMEOUT_SECONDS",
    "DB_POOL_SIZE",
    "DB_MAX_OVERFLOW",
    "DB_POOL_RECYCLE_SECONDS",
    "AppSettings",
    "normalize_database_url",
    "make_engine",
    "create_core_tables",
    "session_scope",
    "read_clock_date",
    "write_clock_date",
    "db_clock_reader",
    "check_db",
]

APP_SETTINGS_ID = 1
"""``app_settings`` holds a single row with this id."""

DB_CONNECT_TIMEOUT_SECONDS = 5
"""Matches the ``/health`` limit (REQ-000-13)."""

DB_POOL_SIZE = 5
DB_MAX_OVERFLOW = 5
DB_POOL_RECYCLE_SECONDS = 300
"""Caps per-process connections for Supabase Free Session Pooler."""


class AppSettings(SQLModel, table=True):
    """Singleton runtime settings row. ``clock_date`` is ``DATE NULL`` (REQ-000-4)."""

    __tablename__ = "app_settings"

    id: int = Field(default=APP_SETTINGS_ID, primary_key=True)
    clock_date: dt.date | None = Field(default=None, nullable=True)


def normalize_database_url(url: str) -> str:
    """Map bare Postgres URLs to the installed ``psycopg`` v3 driver.

    Render and Supabase connection strings frequently use ``postgres://`` (rejected by
    SQLAlchemy 2) or bare ``postgresql://`` (leaving driver selection implicit). Explicit
    drivers such as ``postgresql+psycopg://`` and non-Postgres URLs are returned unchanged.
    """
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


def make_engine(url: str) -> Engine:
    """Create an engine for ``url`` (Postgres in production, SQLite in tests)."""
    if url.startswith("sqlite"):
        kwargs: dict[str, object] = {"connect_args": {"check_same_thread": False}}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool  # one shared in-memory database
        return create_engine(url, **kwargs)
    normalized = normalize_database_url(url)
    connect_args: dict[str, object] = {}
    pool_kwargs: dict[str, object] = {}
    if normalized.startswith("postgresql"):
        connect_args["connect_timeout"] = DB_CONNECT_TIMEOUT_SECONDS
        pool_kwargs["pool_size"] = DB_POOL_SIZE
        pool_kwargs["max_overflow"] = DB_MAX_OVERFLOW
        pool_kwargs["pool_recycle"] = DB_POOL_RECYCLE_SECONDS
    return create_engine(normalized, pool_pre_ping=True, connect_args=connect_args, **pool_kwargs)


def create_core_tables(engine: Engine) -> None:
    """Create the tables owned by 000 (``app_settings``) if they are missing."""
    SQLModel.metadata.create_all(engine, tables=[AppSettings.__table__])  # type: ignore[list-item]


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    """A session that commits on success and rolls back on error."""
    with Session(engine) as session:
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise


def read_clock_date(session: Session) -> dt.date | None:
    """``app_settings.clock_date`` or ``None`` when unset or the row is missing."""
    row = session.exec(select(AppSettings).where(AppSettings.id == APP_SETTINGS_ID)).first()
    return row.clock_date if row is not None else None


def write_clock_date(session: Session, value: dt.date | None) -> None:
    """Set or clear ``app_settings.clock_date`` (REQ-000-4). Caller commits."""
    row = session.get(AppSettings, APP_SETTINGS_ID)
    if row is None:
        row = AppSettings(id=APP_SETTINGS_ID, clock_date=value)
    else:
        row.clock_date = value
    session.add(row)


def db_clock_reader(engine: Engine) -> Callable[[], dt.date | None]:
    """A ``BusinessClock`` DB source that reads ``clock_date`` with a fresh session."""

    def read() -> dt.date | None:
        with Session(engine) as session:
            return read_clock_date(session)

    return read


def check_db(engine: Engine) -> dt.date | None:
    """``/health`` probe: ``SELECT 1`` and read ``app_settings`` (REQ-000-12).

    Returns ``clock_date``. Raises on any DB error.
    """
    with Session(engine) as session:
        session.execute(text("SELECT 1")).scalar_one()
        return read_clock_date(session)
