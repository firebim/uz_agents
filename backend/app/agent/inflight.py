"""Telegram turns in progress, so that a restart does not lose one silently (REQ-060-14·16, V9).

The webhook answers 200 before the turn runs, and Telegram does not send the update again. If
the process dies in between, only this table knows that somebody is waiting. A row is written
in the same transaction that marks the update as seen. :func:`reclaim` turns what a dead
process left behind into ``abandoned`` and says who should be asked to send the question again.

A process that lives on can fail to deliver as well, when Telegram cannot be reached. Such a turn
becomes ``undelivered``, and the next start takes it over in the same way.

The table is about delivery, not about what happened inside a turn: the trace (``agent_runs``,
T-26) is separate and neither needs the other. It holds no text. Finished rows keep their guard
codes, also those of a refused calendar button (DT-060-24), and are deleted after 7 days.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Any

from sqlalchemy import JSON, BigInteger, Column, Engine, String, delete, update
from sqlmodel import Field, Session, SQLModel, col, select

from app.notify.store import UtcDateTime

__all__ = [
    "KEEP_FINISHED",
    "ASK_AGAIN_WITHIN",
    "InflightRow",
    "create_inflight_table",
    "open_turn",
    "finish_turn",
    "mark_undelivered",
    "record_refusal",
    "reclaim",
]

KEEP_FINISHED = dt.timedelta(days=7)
"""As long as the turn itself is remembered (``agent_turns``)."""

ASK_AGAIN_WITHIN = dt.timedelta(days=1)
"""Nobody is written to about an older question than this. The service can sleep for days."""


class InflightRow(SQLModel, table=True):
    """``agent_inflight``: one Telegram update that the agent took over."""

    __tablename__ = "agent_inflight"

    update_id: int = Field(sa_column=Column(BigInteger, primary_key=True, autoincrement=False))
    user_id: int = Field(sa_column=Column(BigInteger, nullable=False))
    status: str = Field(sa_column=Column(String(16), nullable=False, index=True))
    guard_flags: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    started_at: dt.datetime = Field(sa_column=Column(UtcDateTime(), nullable=False))
    finished_at: dt.datetime | None = Field(
        default=None, sa_column=Column(UtcDateTime(), nullable=True)
    )


def create_inflight_table(engine: Engine) -> None:
    SQLModel.metadata.create_all(engine, tables=[InflightRow.__table__])  # type: ignore[attr-defined]


def open_turn(session: Session, update_id: int, user_id: int, now: dt.datetime) -> None:
    """The turn is ours from now on. The caller commits, together with ``mark_update_seen``."""
    session.add(InflightRow(update_id=update_id, user_id=user_id, status="running", started_at=now))


def finish_turn(
    engine: Engine, update_id: int, now: dt.datetime, guard_flags: Sequence[str] = ()
) -> None:
    """Nothing more is owed: the answer or a note about the failure went out, or the user has
    blocked the bot."""
    with Session(engine) as session:
        session.execute(
            update(InflightRow)
            .where(col(InflightRow.update_id) == update_id)
            .values(status="done", guard_flags=list(guard_flags), finished_at=now)
        )
        session.commit()


def mark_undelivered(
    engine: Engine, update_ids: Sequence[int], guard_flags: Sequence[str] | None = None
) -> None:
    """The user got no (whole) answer and no note about it. The next :func:`reclaim` finds the
    rows again. ``guard_flags`` replaces the stored ones if given."""
    values: dict[str, Any] = {"status": "undelivered", "finished_at": None}
    if guard_flags is not None:
        values["guard_flags"] = list(guard_flags)
    with Session(engine) as session:
        session.execute(
            update(InflightRow).where(col(InflightRow.update_id).in_(update_ids)).values(**values)
        )
        session.commit()


def record_refusal(
    engine: Engine, update_id: int, user_id: int, now: dt.datetime, guard_flags: Sequence[str]
) -> None:
    """A calendar button that was not genuine (DT-060-24). Nothing was sent."""
    with Session(engine) as session:
        session.add(
            InflightRow(
                update_id=update_id,
                user_id=user_id,
                status="refused",
                guard_flags=list(guard_flags),
                started_at=now,
                finished_at=now,
            )
        )
        session.commit()


def reclaim(engine: Engine, now: dt.datetime) -> dict[int, list[int]]:
    """Close what the last process left ``running`` or ``undelivered``. Returns the users to ask
    again, once each, with their updates.

    Call it before the first update is accepted: every ``running`` row is then somebody
    else's. It is committed before anyone is written to, so a crash in between costs a notice
    and never repeats one. If a notice cannot be sent, give its updates to
    :func:`mark_undelivered`.
    """
    with Session(engine) as session:
        session.execute(
            delete(InflightRow).where(col(InflightRow.finished_at) < now - KEEP_FINISHED)
        )
        lost = session.exec(
            select(InflightRow)
            .where(col(InflightRow.status).in_(("running", "undelivered")))
            .order_by(col(InflightRow.started_at), col(InflightRow.update_id))
        ).all()
        users: dict[int, list[int]] = {}
        for row in lost:
            if now - row.started_at <= ASK_AGAIN_WITHIN:
                users.setdefault(row.user_id, []).append(row.update_id)
            row.status = "abandoned"
            row.finished_at = now
            session.add(row)
        session.commit()
    return users
