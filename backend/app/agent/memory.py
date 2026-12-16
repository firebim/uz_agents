"""Conversation memory in ``agent_turns`` (060 REQ-060-3·4, DT-060-26, ADR-0006 V3).

A turn leaves behind what the *user* wrote (masked) and what the *server* knows: enum codes,
ids of notices that exist, facts a simulation accepted, kinds of the cards shown. There is no
column and no field for the LLM's prose. A model that was talked into writing "next time, do
X" therefore cannot pass that order on to its next turn. :func:`history_messages` builds the
assistant side of the next request from those codes.

Which turns belong to a conversation:

* they are not older than 7 days of ``RealClock``;
* with a demo clock, they were made with a demo clock on the same business date. Moving the
  clock starts a new conversation, and moving it back finds the old one again;
* with the system clock, they were made with the system clock too. A chat goes on after
  midnight, but never picks up what was said to a demo clock, not even when that clock showed
  the real date. ``clock_source`` is stored for this: the date alone cannot tell.

Needs no LangGraph, so table creation stays cheap.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from collections.abc import Mapping, Sequence
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import (
    JSON,
    Column,
    Date,
    Engine,
    Index,
    Integer,
    String,
    Text,
    delete,
    inspect,
    text,
)
from sqlmodel import Field as Col
from sqlmodel import Session, SQLModel, col, func, select

from app.agent.tools import CardRef
from app.core.clock import BusinessDate
from app.notify.store import UtcDateTime
from app.schemas.agent import AgentCardKind, AnswerType, SlotName
from app.schemas.common import Industry

__all__ = [
    "TURN_TTL",
    "HISTORY_TURNS",
    "SimSlots",
    "ShownCard",
    "StoredTurn",
    "AgentTurnRow",
    "TurnMemory",
    "SqlTurnMemory",
    "create_agent_tables",
    "trim_turns",
    "user_session_keys",
    "shown_cards",
    "history_messages",
]

logger = logging.getLogger("app.agent.memory")

TURN_TTL = dt.timedelta(days=7)
"""REQ-060-4."""

HISTORY_TURNS = 6
"""Most earlier turns sent to the LLM. Simulated facts are carried along past this limit."""


class _Stored(BaseModel):
    """``extra="forbid"``: a field for free text cannot slip in through a JSON column."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class SimSlots(_Stored):
    """Facts of successful ``simulate_eligibility`` calls (060 §3.3: allowed for the LLM)."""

    registered_ym: str | None = Field(default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")
    industry: Industry | None = None
    eps_topik_score: int | None = None
    birth_year: int | None = None

    def facts(self) -> dict[str, Any]:
        """Only what is known."""
        return self.model_dump(mode="json", exclude_none=True)

    def merged(self, newer: Mapping[str, Any]) -> SimSlots:
        """These facts, replaced where the user has given a newer one."""
        return SimSlots.model_validate(self.facts() | dict(newer))


class ShownCard(_Stored):
    kind: AgentCardKind
    notice_id: str | None = None
    """Only for a trusted notice (see :func:`shown_cards`)."""


class StoredTurn(_Stored):
    """One finished turn. ``answer_type`` is ``None`` when it ended ``[OFFLINE]``."""

    user_text_masked: str
    answer_type: AnswerType | None
    asked_slots: tuple[SlotName, ...] = ()
    referenced_notice_ids: tuple[str, ...] = ()
    accumulated_sim_slots: SimSlots = SimSlots()
    cards_shown: tuple[ShownCard, ...] = ()


_UNKNOWN_CLOCK = "unknown"
"""``clock_source`` of rows older than the column. No conversation continues them."""


class AgentTurnRow(SQLModel, table=True):
    """``agent_turns`` (060 §3.2). ``session_key`` is opaque here; the channel makes it."""

    __tablename__ = "agent_turns"
    __table_args__ = (Index("ix_agent_turns_thread", "session_key", "business_date", "id"),)

    id: int | None = Col(default=None, primary_key=True)
    session_key: str = Col(sa_column=Column(String(128), nullable=False))
    business_date: dt.date = Col(sa_column=Column(Date, nullable=False))
    clock_source: str = Col(
        sa_column=Column(String(8), nullable=False, server_default=_UNKNOWN_CLOCK)
    )
    """``system`` or ``demo``. A value set by an admin and one from the environment are the
    same clock to the user, so both are ``demo``."""
    turn_index: int = Col(sa_column=Column(Integer, nullable=False))
    user_text_masked: str = Col(sa_column=Column(Text, nullable=False))
    answer_type: str | None = Col(default=None, sa_column=Column(String(16), nullable=True))
    asked_slots: list[str] = Col(default_factory=list, sa_column=Column(JSON, nullable=False))
    referenced_notice_ids: list[str] = Col(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )
    accumulated_sim_slots: dict[str, Any] = Col(
        default_factory=dict, sa_column=Column(JSON, nullable=False)
    )
    cards_shown: list[dict[str, Any]] = Col(
        default_factory=list, sa_column=Column(JSON, nullable=False)
    )
    created_at: dt.datetime = Col(sa_column=Column(UtcDateTime(), nullable=False))
    expires_at: dt.datetime = Col(sa_column=Column(UtcDateTime(), nullable=False, index=True))


def create_agent_tables(engine: Engine) -> None:
    """Create ``agent_turns`` if it is missing. A table from before ``clock_source`` (T-23)
    gets the column; its rows stay until they expire, but belong to no conversation."""
    SQLModel.metadata.create_all(engine, tables=[AgentTurnRow.__table__])  # type: ignore[attr-defined]
    if "clock_source" in {c["name"] for c in inspect(engine).get_columns("agent_turns")}:
        return
    with engine.begin() as connection:
        connection.execute(
            text(
                "ALTER TABLE agent_turns ADD COLUMN clock_source VARCHAR(8) NOT NULL "
                f"DEFAULT '{_UNKNOWN_CLOCK}'"
            )
        )


class TurnMemory(Protocol):
    """Where a conversation is kept. Times come from the caller's clocks."""

    def load(self, session_key: str, date: BusinessDate, now: dt.datetime) -> list[StoredTurn]:
        """The turns of this conversation, oldest first."""
        ...

    def append(
        self, session_key: str, date: BusinessDate, now: dt.datetime, turn: StoredTurn
    ) -> None:
        """Keep a finished turn. ``now`` is when it started."""
        ...


_FIELDS = tuple(StoredTurn.model_fields)


def _clock(date: BusinessDate) -> str:
    return "demo" if date.demo_mode else "system"


class SqlTurnMemory:
    """:class:`TurnMemory` over ``agent_turns``. Each call uses its own short session."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def load(self, session_key: str, date: BusinessDate, now: dt.datetime) -> list[StoredTurn]:
        query = (
            select(AgentTurnRow)
            .where(
                AgentTurnRow.session_key == session_key,
                AgentTurnRow.clock_source == _clock(date),
                col(AgentTurnRow.expires_at) > now,
            )
            .order_by(col(AgentTurnRow.id).desc())
        )
        if date.demo_mode:
            query = query.where(AgentTurnRow.business_date == date.today)
        turns: list[StoredTurn] = []
        with Session(self._engine) as session:
            for row in session.exec(query):
                try:
                    data = {name: getattr(row, name) for name in _FIELDS}
                    turns.append(StoredTurn.model_validate(data))
                except ValidationError:
                    logger.warning("agent_turn_unreadable id=%s", row.id)
                    continue
                if len(turns) == HISTORY_TURNS:
                    break
        return turns[::-1]

    def append(
        self, session_key: str, date: BusinessDate, now: dt.datetime, turn: StoredTurn
    ) -> None:
        with Session(self._engine) as session:
            session.execute(delete(AgentTurnRow).where(col(AgentTurnRow.expires_at) <= now))
            last = session.exec(
                select(func.max(AgentTurnRow.turn_index)).where(
                    AgentTurnRow.session_key == session_key,
                    AgentTurnRow.business_date == date.today,
                    AgentTurnRow.clock_source == _clock(date),
                )
            ).one()
            data = turn.model_dump(mode="json", exclude={"accumulated_sim_slots"})
            session.add(
                AgentTurnRow(
                    session_key=session_key,
                    business_date=date.today,
                    clock_source=_clock(date),
                    turn_index=(last or 0) + 1,
                    accumulated_sim_slots=turn.accumulated_sim_slots.facts(),
                    created_at=now,
                    expires_at=now + TURN_TTL,
                    **data,
                )
            )
            session.commit()


def trim_turns(engine: Engine, prefix: str, keep: int) -> None:
    """Keep only the newest ``keep`` turns of the sessions that start with ``prefix``. The 7 days
    of the TTL are no limit for a public page that anybody can write to."""
    table = AgentTurnRow.__table__  # type: ignore[attr-defined]
    mine = table.c.session_key.startswith(prefix, autoescape=True)
    with engine.begin() as connection:
        newest = select(table.c.id).where(mine).order_by(table.c.id.desc())
        edge = connection.execute(newest.offset(keep).limit(1)).scalar_one_or_none()
        if edge is not None:
            connection.execute(delete(table).where(mine, table.c.id <= edge))


def user_session_keys(user_id: int) -> dict[Literal["telegram", "api"], str]:
    """``session_key`` of a real user's conversations, one per channel. Everything that reads or
    deletes a user's turns takes the keys from here."""
    return {"telegram": f"telegram:{user_id}", "api": f"api:{user_id}"}


def shown_cards(refs: Sequence[CardRef], trusted: frozenset[str]) -> tuple[ShownCard, ...]:
    """What to remember of the cards. A notice that only the LLM named, possibly out of a
    forwarded message, is kept without its id."""
    cards: list[ShownCard] = []
    for ref in refs:
        named = ref.notice is not None and ref.notice.id in trusted
        cards.append(ShownCard(kind=ref.kind, notice_id=ref.notice.id if named else None))
    return tuple(dict.fromkeys(cards))


def history_messages(turns: Sequence[StoredTurn]) -> list[dict[str, Any]]:
    """Earlier turns for the next request: the user's masked words and a server record."""
    messages: list[dict[str, Any]] = []
    for turn in turns:
        record = {
            "answer_type": turn.answer_type or "offline",
            "asked_slots": list(turn.asked_slots),
            "notice_ids": list(turn.referenced_notice_ids),
            "simulated_facts": turn.accumulated_sim_slots.facts(),
            "cards_shown": [c.model_dump(mode="json", exclude_none=True) for c in turn.cards_shown],
        }
        messages.append({"role": "user", "content": turn.user_text_masked})
        messages.append({"role": "assistant", "content": json.dumps(record)})
    return messages
