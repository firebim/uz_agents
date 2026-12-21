"""Notify tables and their small helpers (spec 030 §3.3, DT-030-1~7, REQ-030-1).

Tables: ``bot_contacts``, ``sent_alerts``, ``channel_posts``, ``telegram_updates``. Times are
``RealClock`` UTC (REQ-030-12); they are stored as UTC and always read back timezone-aware,
on Postgres and on SQLite (tests) alike.

The contract models are in ``app.schemas.notify``; the rows here map onto them 1:1.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from sqlalchemy import BigInteger, Column, Connection, Date, DateTime, Engine, String
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator
from sqlmodel import Field, Session, SQLModel, select

from app.schemas.common import LANGUAGES, Lang
from app.schemas.notify import BotContact, DmStatus, SentAlert

__all__ = [
    "UtcDateTime",
    "BotContactRow",
    "SentAlertRow",
    "ChannelPostRow",
    "TelegramUpdateRow",
    "NOTIFY_TABLES",
    "create_notify_tables",
    "insert_ignore",
    "DmEvent",
    "next_dm_status",
    "get_contact",
    "get_dm_status",
    "get_lang_hint",
    "apply_dm_event",
    "mark_update_seen",
    "list_sent_alerts",
    "sent_alert_records",
]


class UtcDateTime(TypeDecorator[dt.datetime]):
    """Aware UTC datetimes on every backend (SQLite drops the offset, so store naive UTC)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: dt.datetime | None, dialect: Dialect) -> Any:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime; use RealClock (UTC)")
        value = value.astimezone(dt.UTC)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value: Any, dialect: Dialect) -> dt.datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=dt.UTC)
        return value.astimezone(dt.UTC)


def _ts(nullable: bool = False) -> Any:
    return Field(sa_column=Column(UtcDateTime(), nullable=nullable))


class BotContactRow(SQLModel, table=True):
    """``bot_contacts`` (030 §3.3). No row = ``not_allowed``."""

    __tablename__ = "bot_contacts"

    user_id: int = Field(sa_column=Column(BigInteger, primary_key=True, autoincrement=False))
    dm_status: str = Field(sa_column=Column(String(16), nullable=False))
    dm_status_at: dt.datetime = _ts()
    lang_hint: str | None = Field(default=None, sa_column=Column(String(2), nullable=True))
    last_help_at: dt.datetime | None = _ts(nullable=True)


class SentAlertRow(SQLModel, table=True):
    """``sent_alerts`` (030 §3.3). ``dedupe_key`` is unique (claim, REQ-030-9)."""

    __tablename__ = "sent_alerts"

    id: int | None = Field(default=None, primary_key=True)
    dedupe_key: str = Field(sa_column=Column(String(200), nullable=False, unique=True))
    user_id: int = Field(sa_column=Column(BigInteger, nullable=False, index=True))
    kind: str = Field(sa_column=Column(String(32), nullable=False))
    notice_id: str | None = Field(default=None, sa_column=Column(String(200), nullable=True))
    deadline: dt.date | None = Field(default=None, sa_column=Column(Date, nullable=True))
    previous_deadline: dt.date | None = Field(default=None, sa_column=Column(Date, nullable=True))
    expiry_earliest: dt.date | None = Field(default=None, sa_column=Column(Date, nullable=True))
    business_date: dt.date = Field(sa_column=Column(Date, nullable=False))
    channel: str = Field(sa_column=Column(String(16), nullable=False))
    recipient: str = Field(sa_column=Column(String(64), nullable=False))
    lang: str = Field(sa_column=Column(String(2), nullable=False))
    status: str = Field(sa_column=Column(String(20), nullable=False))
    attempts: int = Field(default=1)
    claimed_at: dt.datetime = _ts()
    sent_at: dt.datetime | None = _ts(nullable=True)
    telegram_message_id: int | None = Field(
        default=None, sa_column=Column(BigInteger, nullable=True)
    )
    error_code: str | None = Field(default=None, sa_column=Column(String(200), nullable=True))


class ChannelPostRow(SQLModel, table=True):
    """``channel_posts`` (030 §3.3). ``post_key`` is unique."""

    __tablename__ = "channel_posts"

    post_key: str = Field(sa_column=Column(String(200), primary_key=True))
    chat_id: int = Field(sa_column=Column(BigInteger, nullable=False))
    business_date: dt.date = Field(sa_column=Column(Date, nullable=False))
    status: str = Field(sa_column=Column(String(20), nullable=False))
    attempts: int = Field(default=1)
    claimed_at: dt.datetime = _ts()
    sent_at: dt.datetime | None = _ts(nullable=True)
    telegram_message_id: int | None = Field(
        default=None, sa_column=Column(BigInteger, nullable=True)
    )
    error_code: str | None = Field(default=None, sa_column=Column(String(200), nullable=True))


class TelegramUpdateRow(SQLModel, table=True):
    """``telegram_updates`` (REQ-030-1). Only ``update_id`` is kept, never the body."""

    __tablename__ = "telegram_updates"

    update_id: int = Field(sa_column=Column(BigInteger, primary_key=True, autoincrement=False))
    received_at: dt.datetime = _ts()


NOTIFY_TABLES = (
    BotContactRow.__table__,
    SentAlertRow.__table__,
    ChannelPostRow.__table__,
    TelegramUpdateRow.__table__,
)


def create_notify_tables(engine: Engine) -> None:
    """Create the 030 tables if they are missing."""
    SQLModel.metadata.create_all(engine, tables=list(NOTIFY_TABLES))  # type: ignore[arg-type]


def insert_ignore(
    conn: Connection | Session, table: Any, values: dict[str, Any], *key: str
) -> bool:
    """``INSERT … ON CONFLICT (key) DO NOTHING``; ``True`` when the row was inserted. ``key``: the
    columns of the unique key."""
    bind = conn.get_bind() if isinstance(conn, Session) else conn
    if bind.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    stmt = insert(table).values(**values).on_conflict_do_nothing(index_elements=list(key))
    return conn.execute(stmt).rowcount == 1


# --- DM status (DT-030-1~7) -------------------------------------------------------------

DmEvent = Literal[
    "start",  # DT-030-1
    "kicked",  # DT-030-2
    "member",  # DT-030-3
    "write_access_allowed",  # DT-030-4
    "init_data_allows_write",  # DT-030-5·6
    "send_forbidden",  # DT-030-7
]

_EVENT_STATUS: dict[str, DmStatus] = {
    "start": "allowed",
    "kicked": "blocked",
    "member": "allowed",
    "write_access_allowed": "allowed",
    "send_forbidden": "blocked",
}


def next_dm_status(current: DmStatus, event: DmEvent) -> DmStatus:
    """The DM status after ``event`` (030 §2.2 'DM 허용 상태')."""
    if event == "init_data_allows_write":
        # DT-030-5·6: initData alone never lifts a block.
        return "allowed" if current == "not_allowed" else current
    return _EVENT_STATUS[event]


def get_contact(session: Session, user_id: int) -> BotContact | None:
    row = session.get(BotContactRow, user_id)
    if row is None:
        return None
    return BotContact(
        user_id=row.user_id,
        dm_status=row.dm_status,  # type: ignore[arg-type]
        dm_status_at=row.dm_status_at,
        lang_hint=row.lang_hint if row.lang_hint in LANGUAGES else None,  # type: ignore[arg-type]
        last_help_at=row.last_help_at,
    )


def get_dm_status(session: Session, user_id: int) -> DmStatus:
    """``dm_status`` of a user; no row = ``not_allowed`` (030 §1.1)."""
    row = session.get(BotContactRow, user_id)
    return row.dm_status if row is not None else "not_allowed"  # type: ignore[return-value]


def get_lang_hint(session: Session, user_id: int) -> Lang | None:
    row = session.get(BotContactRow, user_id)
    if row is None or row.lang_hint not in LANGUAGES:
        return None
    return row.lang_hint  # type: ignore[return-value]


def apply_dm_event(
    session: Session,
    user_id: int,
    event: DmEvent,
    now: dt.datetime,
    *,
    lang_hint: Lang | None = None,
) -> DmStatus:
    """Apply a DT-030-1~7 event. ``dm_status_at`` changes only when the status changes.

    ``lang_hint`` (``/start``, REQ-030-2) is stored when given. The caller commits.
    """
    row = session.get(BotContactRow, user_id)
    current: DmStatus = row.dm_status if row is not None else "not_allowed"  # type: ignore[assignment]
    new = next_dm_status(current, event)
    if row is None:
        if new == "not_allowed" and lang_hint is None:
            return new  # nothing to record; no row already means not_allowed
        row = BotContactRow(user_id=user_id, dm_status=new, dm_status_at=now)
    elif new != current:
        row.dm_status = new
        row.dm_status_at = now
    if lang_hint is not None:
        row.lang_hint = lang_hint
    session.add(row)
    return new


def mark_update_seen(session: Session, update_id: int, now: dt.datetime) -> bool:
    """REQ-030-1: record ``update_id``; ``True`` only the first time. The caller commits."""
    return insert_ignore(
        session,
        TelegramUpdateRow.__table__,
        {"update_id": update_id, "received_at": now},
        "update_id",
    )


# --- Sent records (read by 020, REQ-020-11) ------------------------------------------------


def _to_model(row: SentAlertRow) -> SentAlert:
    data = row.model_dump()
    return SentAlert.model_validate(data)


def list_sent_alerts(session: Session) -> list[SentAlert]:
    """Every ``sent_alerts`` row as the contract model, by ``id``."""
    rows = session.exec(select(SentAlertRow).order_by(SentAlertRow.id)).all()  # type: ignore[arg-type]
    return [_to_model(r) for r in rows]


def sent_alert_records(session: Session) -> list[SentAlert]:
    """Sent records (``sent``/``unknown``) for 020's alert timing (REQ-020-11)."""
    stmt = select(SentAlertRow).where(SentAlertRow.status.in_(("sent", "unknown")))  # type: ignore[union-attr]
    return [_to_model(r) for r in session.exec(stmt).all()]
