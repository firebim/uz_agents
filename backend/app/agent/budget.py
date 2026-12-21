"""How much the public Playground may cost a day (060 REQ-060-15, DT-060-29·30, V8·V9).

Two counters in the database: one for everybody together and one per address, at 5% of it. They
are rows and not process memory, because the free service restarts whenever it has been idle, and
each restart would hand out the whole budget again (V9).

A day here is the real day in Tashkent (``RealClock``), not the business date. What is limited is
real cost: with the business date, a demo clock that stands still would never give a new budget,
and every move of it would give one for free. Without a demo clock the two are the same.

The address comes from :func:`client_ip`, which counts from the right end of
``X-Forwarded-For``. Our own proxies write that end; everything before it can be made up by the
caller (V8). Stored is a daily HMAC, never the address.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import logging
from collections.abc import Sequence
from typing import Any, Literal

from sqlalchemy import Column, Date, Engine, Integer, String, delete, select, update
from sqlmodel import Field, SQLModel

from app.agent.tracing import daily_hmac
from app.core.clock import RealClock, tashkent_date
from app.notify.store import UtcDateTime, insert_ignore
from app.schemas.agent import PlaygroundBudget

__all__ = [
    "Admission",
    "PlaygroundBudgetRow",
    "PlaygroundIpRow",
    "DailyBudget",
    "client_ip",
    "create_budget_tables",
    "ip_limit",
]

logger = logging.getLogger("app.agent.budget")

Admission = Literal["live", "rate_limited", "budget_unavailable"]
"""``budget_unavailable``: the database did not answer. Nobody is let through then, as an LLM
bill without a limit is worse than an ``[OFFLINE]`` answer."""

_UNKNOWN = "unknown"


class PlaygroundBudgetRow(SQLModel, table=True):
    """``playground_daily_budgets`` (060 §3.2): live turns of everybody on one day."""

    __tablename__ = "playground_daily_budgets"

    business_date: dt.date = Field(sa_column=Column(Date, primary_key=True))
    live_count: int = Field(default=0, sa_column=Column(Integer, nullable=False))
    updated_at: dt.datetime = Field(sa_column=Column(UtcDateTime(), nullable=False))


class PlaygroundIpRow(SQLModel, table=True):
    """``playground_ip_budgets``: live turns of one address on one day. Only today's are kept."""

    __tablename__ = "playground_ip_budgets"

    business_date: dt.date = Field(sa_column=Column(Date, primary_key=True))
    ip_hmac: str = Field(sa_column=Column(String(32), primary_key=True))
    live_count: int = Field(default=0, sa_column=Column(Integer, nullable=False))
    updated_at: dt.datetime = Field(sa_column=Column(UtcDateTime(), nullable=False))


_DAYS = PlaygroundBudgetRow.__table__  # type: ignore[attr-defined]
_IPS = PlaygroundIpRow.__table__  # type: ignore[attr-defined]


def create_budget_tables(engine: Engine) -> None:
    SQLModel.metadata.create_all(engine, tables=[_DAYS, _IPS])


# --- whose request it is ----------------------------------------------------------------------


def _address(text: str) -> str | None:
    """One spelling per visitor. An IPv6 network has 2^64 addresses for one line at home, so it
    counts as one."""
    try:
        ip = ipaddress.ip_address(text.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((int(ip), 64), strict=False).network_address) + "/64"
    return str(ip)


def client_ip(forwarded_for: Sequence[str], peer: str | None, hops: int) -> str:
    """The address to count, with ``hops`` trusted proxies in front of the service
    (``TRUSTED_PROXY_HOPS``).

    ``forwarded_for`` are the ``X-Forwarded-For`` headers in the order received. ``0`` proxies:
    the header is ignored. Otherwise the ``hops``-th entry from the right, which the outermost
    trusted proxy wrote. With fewer entries, or one that is no address, the request did not come
    that way: the peer counts, and no other entry is believed.
    """
    entries = [entry for header in forwarded_for for entry in header.split(",")]
    if 0 < hops <= len(entries) and (found := _address(entries[-hops])):
        return found
    return _address(peer or "") or _UNKNOWN


# --- the budget -------------------------------------------------------------------------------


def ip_limit(daily_limit: int) -> int:
    """5% of everybody's budget, at least one turn (REQ-060-15)."""
    return max(1, daily_limit // 20)


class _Full(Exception):
    """Over a limit. Raised to roll back what was counted already."""


class DailyBudget:
    """The two counters. Safe for several threads and processes: each limit is part of the
    ``UPDATE`` that counts, so two requests cannot both take the last turn."""

    def __init__(self, engine: Engine, clock: RealClock, *, daily_limit: int, key: str) -> None:
        self._engine = engine
        self._clock = clock
        self._limit = daily_limit
        self._key = key

    def take(self, ip: str) -> Admission:
        """Count one live turn for ``ip``, or nothing at all if either limit is reached."""
        try:
            return self._take(ip)
        except _Full:
            return "rate_limited"
        except Exception as exc:
            logger.error("playground_budget_failed error=%s", type(exc).__name__)
            return "budget_unavailable"

    def _take(self, ip: str) -> Admission:
        now = self._clock.now()
        today = tashkent_date(now)
        ref = daily_hmac(self._key, "playground-ip", today, ip)
        mine = (_IPS.c.business_date == today) & (_IPS.c.ip_hmac == ref)
        zero = {"business_date": today, "live_count": 0, "updated_at": now}
        with self._engine.begin() as conn:
            # Always in this order, so that two requests cannot wait for each other.
            insert_ignore(conn, _IPS, {**zero, "ip_hmac": ref}, "business_date", "ip_hmac")
            self._count(conn, _IPS, mine, ip_limit(self._limit), now)
            if insert_ignore(conn, _DAYS, zero, "business_date"):
                conn.execute(delete(_IPS).where(_IPS.c.business_date < today))
            self._count(conn, _DAYS, _DAYS.c.business_date == today, self._limit, now)
        return "live"

    @staticmethod
    def _count(conn: Any, table: Any, where: Any, limit: int, now: dt.datetime) -> None:
        one_more = {"live_count": table.c.live_count + 1, "updated_at": now}
        query = update(table).where(where, table.c.live_count < limit).values(one_more)
        if conn.execute(query).rowcount != 1:
            raise _Full

    def today(self) -> PlaygroundBudget:
        """For the admin metrics (REQ-060-18)."""
        today = tashkent_date(self._clock.now())
        query = select(_DAYS.c.live_count).where(_DAYS.c.business_date == today)
        with self._engine.connect() as conn:
            count = conn.execute(query).scalar_one_or_none() or 0
        return PlaygroundBudget(
            business_date=today,
            live_count=count,
            daily_limit=self._limit,
            used_ratio=count / self._limit,
        )
