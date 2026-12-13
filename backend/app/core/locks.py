"""Job locks and the shared job runner (spec 000 REQ-000-17·19).

A job (``pipeline``, ``remind``) runs only while it holds a *session-level* advisory lock
on the shared DB, keyed by job name. The lock lives on one DB connection that stays open
for the whole run; if the process dies the connection drops and Postgres releases the
lock by itself (REQ-000-19, §4).

* Postgres: ``pg_try_advisory_lock(key)`` / ``pg_advisory_unlock(key)``.
* SQLite (local tests): a process-wide registry that ties the lock to the holder's DBAPI
  connection the same way, so a closed or invalidated connection frees the lock.

API callers answer 409 ``job_running`` when the lock is taken; the CLI skips with exit
code 0. The CLI also skips with exit code 0 when ``demo_mode`` is on and it was not given
``--allow-demo`` (REQ-000-17).
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Connection, Engine, text

from app.core.clock import BusinessClock, BusinessDate, RealClock
from app.schemas.common import JobName

__all__ = [
    "JOB_NAMES",
    "JobTrigger",
    "JobContext",
    "JobFunction",
    "JobLock",
    "advisory_key",
    "try_acquire_job_lock",
    "job_lock",
    "cli_should_skip",
    "new_run_id",
    "run_job_cli",
]

logger = logging.getLogger("app.jobs")

JOB_NAMES: tuple[JobName, ...] = ("pipeline", "remind")
JobTrigger = Literal["cli", "api"]


def advisory_key(job: str) -> int:
    """Stable signed 64-bit advisory lock key for a job name."""
    digest = hashlib.sha256(f"uz_agents:job:{job}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


# --- SQLite adapter -----------------------------------------------------------------

_sqlite_guard = threading.Lock()
# (database url, key) -> DBAPI connection that holds the lock. sqlite3 connections cannot be
# weakly referenced; a closed holder counts as released, like a dropped Postgres session.
_sqlite_holders: dict[tuple[str, int], Any] = {}


def _dbapi_alive(dbapi_conn: Any) -> bool:
    try:
        dbapi_conn.total_changes  # noqa: B018 - raises once the connection is closed
    except sqlite3.ProgrammingError:
        return False
    return True


def _sqlite_try_lock(conn: Connection, key: int) -> bool:
    dbapi_conn = conn.connection.dbapi_connection
    slot = (conn.engine.url.render_as_string(hide_password=False), key)
    with _sqlite_guard:
        holder = _sqlite_holders.get(slot)
        if holder is not None and _dbapi_alive(holder):
            return False
        _sqlite_holders[slot] = dbapi_conn
        return True


def _sqlite_unlock(conn: Connection, key: int) -> None:
    slot = (conn.engine.url.render_as_string(hide_password=False), key)
    with _sqlite_guard:
        if _sqlite_holders.get(slot) is conn.connection.dbapi_connection:
            del _sqlite_holders[slot]


# --- Lock handle ----------------------------------------------------------------------


class JobLock:
    """A held job lock. Keeps its DB connection open until :meth:`release`."""

    def __init__(self, job: str, conn: Connection) -> None:
        self.job = job
        self.key = advisory_key(job)
        self.connection = conn
        self._released = False

    @property
    def released(self) -> bool:
        return self._released

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        conn = self.connection
        try:
            if conn.dialect.name == "postgresql":
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": self.key})
                conn.commit()
            elif conn.dialect.name == "sqlite":
                _sqlite_unlock(conn, self.key)
        finally:
            conn.close()


def try_acquire_job_lock(engine: Engine, job: str) -> JobLock | None:
    """Take the lock for ``job`` without waiting. ``None`` if another run holds it."""
    conn = engine.connect()
    try:
        key = advisory_key(job)
        if conn.dialect.name == "postgresql":
            got = bool(conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key}).scalar())
            conn.commit()  # keep the session-level lock, end the transaction
        elif conn.dialect.name == "sqlite":
            got = _sqlite_try_lock(conn, key)
        else:  # pragma: no cover - only Postgres and SQLite are supported
            raise RuntimeError(f"job locks are not supported on {conn.dialect.name}")
    except BaseException:
        conn.close()
        raise
    if not got:
        conn.close()
        return None
    return JobLock(job, conn)


@contextmanager
def job_lock(engine: Engine, job: str) -> Iterator[JobLock | None]:
    """Hold the job lock for the ``with`` block; yields ``None`` when it is taken."""
    lock = try_acquire_job_lock(engine, job)
    try:
        yield lock
    finally:
        if lock is not None:
            lock.release()


# --- Shared runner --------------------------------------------------------------------


@dataclass(frozen=True)
class JobContext:
    """What a job function gets. ``business`` is resolved once, at the start of the run."""

    run_id: str
    job: JobName
    trigger: JobTrigger
    business: BusinessDate
    real_clock: RealClock
    engine: Engine
    lock: JobLock
    request: Any = None  # PipelineRunRequest for ``pipeline`` from the API (010 §3.1)


JobFunction = Callable[[JobContext], object]


def new_run_id() -> str:
    """Run id shared by ``JobAccepted.run_id`` and ``job_runs.run_id`` (050)."""
    return uuid.uuid4().hex


def cli_should_skip(business: BusinessDate, *, allow_demo: bool) -> bool:
    """REQ-000-17: cron CLI skips while ``demo_mode`` is on unless ``--allow-demo``."""
    return business.demo_mode and not allow_demo


def run_job_cli(
    job: JobName,
    func: JobFunction,
    *,
    engine: Engine,
    business_clock: BusinessClock,
    real_clock: RealClock,
    allow_demo: bool = False,
) -> int:
    """Run ``job`` from the CLI and return the process exit code (REQ-000-17·19).

    0 when the job ran, was skipped for ``demo_mode`` or is already running elsewhere;
    1 when the job raised.
    """
    business = business_clock.resolve()
    if cli_should_skip(business, allow_demo=allow_demo):
        logger.info("job_skipped job=%s reason=demo_mode", job)
        return 0
    with job_lock(engine, job) as lock:
        if lock is None:
            logger.info("job_skipped job=%s reason=job_running", job)
            return 0
        business = business_clock.resolve()  # re-read under the lock
        ctx = JobContext(
            run_id=new_run_id(),
            job=job,
            trigger="cli",
            business=business,
            real_clock=real_clock,
            engine=engine,
            lock=lock,
        )
        try:
            func(ctx)
        except Exception as exc:
            logger.error(
                "job_failed job=%s run_id=%s error=%s", job, ctx.run_id, type(exc).__name__
            )
            return 1
    return 0
