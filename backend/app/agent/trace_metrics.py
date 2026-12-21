"""The numbers of ``GET /admin/agent/metrics`` (060 REQ-060-18, ADR-0006 D7): counts and rates
over finished turns, the size of the database, and which of them got worse.

**Drift.** The window is compared with the 7 windows before it. A code appears if a number got
clearly worse than in that time, or if it is bad in itself, which also works in the first days.
Below :data:`MIN_TURNS` turns nothing is said: one outage in three turns is no trend. Only ``prod``
turns count for it. The Playground is open to everybody and answers ``[OFFLINE]`` over its budget
on purpose, so its visitors could otherwise raise an alarm, or hide one, about the real service.
The numbers next to the warnings are about the turns of all modes.

The window is real time (``RealClock``): it is about the service, not about a business date.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Engine, select, text

from app.agent.tracing import AgentRunRow, usage_from_row
from app.schemas.agent import AgentMetricsResponse, AgentMode, PlaygroundBudget

__all__ = [
    "FREE_DB_BYTES",
    "MIN_TURNS",
    "STORAGE_WARN_RATIO",
    "OPERATIONAL_FLAGS",
    "WindowStats",
    "agent_metrics",
    "database_size",
    "drift_codes",
    "storage_warning",
    "window_stats",
]

logger = logging.getLogger("app.agent.trace_metrics")

FREE_DB_BYTES = 500 * 1024 * 1024
STORAGE_WARN_RATIO = 0.7
"""060 §4: warn above 350 MB of the free 500 MB."""

MIN_TURNS = 10
BASELINE_WINDOWS = 7

OPERATIONAL_FLAGS = frozenset({"llm_failed", "loop_stopped", "duplicate_tool", "rate_limited"})
"""Flags about the LLM or the load. They are not a guard that was triggered."""

_RUNS = AgentRunRow.__table__  # type: ignore[attr-defined]


def storage_warning(size: int | None) -> bool:
    return size is not None and size > FREE_DB_BYTES * STORAGE_WARN_RATIO


def database_size(engine: Engine) -> int | None:
    """``pg_database_size``. ``None`` for SQLite, and if the server does not answer it."""
    if engine.dialect.name != "postgresql":
        return None
    try:
        with engine.connect() as conn:
            size = conn.execute(text("SELECT pg_database_size(current_database())"))
            return int(size.scalar_one())
    except Exception as exc:
        logger.warning("db_size_failed error=%s", type(exc).__name__)
        return None


@dataclass(frozen=True)
class WindowStats:
    """Finished turns of a period. Rates and percentiles are ``None`` without any."""

    turns: int = 0
    p50_ms: int | None = None
    p95_ms: int | None = None
    guard_rate: float | None = None
    fallback_rate: float | None = None
    tokens_per_success: float | None = None
    """Tokens of all turns for each one that the LLM answered: failed turns cost too."""


def _percentile(ordered: Sequence[int], q: float) -> int | None:
    """Nearest rank, so it is a latency that was really measured."""
    return ordered[math.ceil(q * len(ordered)) - 1] if ordered else None


def window_stats(
    engine: Engine, start: dt.datetime, end: dt.datetime, *, mode: AgentMode | None = None
) -> WindowStats:
    """Turns that started in ``(start, end]`` and ended, of one ``mode`` or of all. ``running``
    and ``abandoned`` ones have no result to count."""
    columns = (_RUNS.c.status, _RUNS.c.total_ms, _RUNS.c.guard_flags, _RUNS.c.usage)
    query = select(*columns).where(
        _RUNS.c.started_at > start,
        _RUNS.c.started_at <= end,
        _RUNS.c.status.not_in(("running", "abandoned")),
    )
    if mode is not None:
        query = query.where(_RUNS.c.mode == mode)
    with engine.connect() as conn:
        rows = conn.execute(query).all()
    if not rows:
        return WindowStats()
    times = sorted(row.total_ms for row in rows if row.total_ms is not None)
    usages = [usage_from_row(row.usage) for row in rows]
    answered = sum(row.status == "ok" for row in rows)
    tokens = sum(u.input_tokens + u.output_tokens for u in usages)
    return WindowStats(
        turns=len(rows),
        p50_ms=_percentile(times, 0.50),
        p95_ms=_percentile(times, 0.95),
        guard_rate=sum(bool(set(r.guard_flags) - OPERATIONAL_FLAGS) for r in rows) / len(rows),
        fallback_rate=sum(r.status.startswith("fallback_") for r in rows) / len(rows),
        tokens_per_success=tokens / answered if answered else None,
    )


@dataclass(frozen=True)
class _Watch:
    """``code`` if ``field`` is above ``ceiling``, or above the baseline by ``plus``/``times``."""

    code: str
    field: str
    ceiling: float = math.inf
    plus: float = 0.0
    times: float = 1.0


_WATCHED = (
    _Watch("fallback_rate_high", "fallback_rate", ceiling=0.3, plus=0.1),
    _Watch("guard_rate_high", "guard_rate", plus=0.15),
    _Watch("p95_ms_high", "p95_ms", ceiling=30_000, times=1.5),
    _Watch("tokens_per_task_high", "tokens_per_success", times=1.5),
)


def drift_codes(current: WindowStats, baseline: WindowStats) -> list[str]:
    if current.turns < MIN_TURNS:
        return []
    codes = []
    for watch in _WATCHED:
        value, usual = getattr(current, watch.field), getattr(baseline, watch.field)
        limit = watch.ceiling
        if baseline.turns >= MIN_TURNS and usual is not None:
            limit = min(limit, usual * watch.times + watch.plus)
        if value is not None and value > limit:
            codes.append(watch.code)
    return codes


def agent_metrics(
    engine: Engine,
    now: dt.datetime,
    *,
    window_hours: int,
    budget: PlaygroundBudget,
    write_failures: int = 0,
) -> AgentMetricsResponse:
    """``write_failures``: traces that this process could not store. The numbers are too low
    then, so it is reported like a drift."""
    window = dt.timedelta(hours=window_hours)
    start = now - window
    current = window_stats(engine, start, now)
    service = window_stats(engine, start, now, mode="prod")
    usual = window_stats(engine, start - BASELINE_WINDOWS * window, start, mode="prod")
    size = database_size(engine)
    return AgentMetricsResponse(
        window_hours=window_hours,
        turns=current.turns,
        p50_ms=current.p50_ms,
        p95_ms=current.p95_ms,
        guard_triggered_rate=current.guard_rate,
        offline_fallback_rate=current.fallback_rate,
        tokens_per_successful_task=current.tokens_per_success,
        playground_budget=budget,
        db_size_bytes=size,
        storage_warning=storage_warning(size),
        drift_warnings=[
            *drift_codes(service, usual),
            *(["trace_write_failed"] if write_failures else []),
        ],
    )
