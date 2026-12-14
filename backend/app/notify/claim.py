"""Claiming and result recording (spec 030 DT-030-10~16·20~26, REQ-030-9·12).

A claim commits a ``pending`` row *before* anything is sent, so two runs (``pipeline``
notify and ``remind``) can never both send the same alert. The winner is decided only by
``INSERT … ON CONFLICT DO NOTHING`` and conditional ``UPDATE`` row counts (REQ-030-9).
The same table of rules claims user alerts (``sent_alerts.dedupe_key``) and channel posts
(``channel_posts.post_key``, §3.2).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Engine, Table, delete, select, update

from app.notify.store import ChannelPostRow, SentAlertRow, insert_ignore
from app.schemas.notify import DmStatus, SendStatus

__all__ = [
    "PENDING_TTL",
    "MAX_ATTEMPTS",
    "ClaimKind",
    "Claim",
    "ClaimTarget",
    "ALERTS",
    "POSTS",
    "claim",
    "Outcome",
    "record_result",
    "finish_reused",
    "release_claim",
    "report_column",
]

PENDING_TTL = dt.timedelta(minutes=10)
"""DT-030-13·14: a ``pending`` row older than this is taken as a crashed send (030 Q9)."""

MAX_ATTEMPTS = 3
"""DT-030-15·16: ``failed`` rows are retried until ``attempts`` reaches this (030 Q9)."""

ClaimKind = Literal[
    "claimed",  # DT-030-10 (inserted) or DT-030-15 (re-claimed): send now
    "skipped_no_dm",  # DT-030-11
    "duplicate_sent",  # DT-030-12 (row is sent)
    "duplicate_unknown",  # DT-030-12 (row is unknown)
    "duplicate_pending",  # DT-030-13
    "became_unknown",  # DT-030-14
    "skipped_failed",  # DT-030-16
]

Outcome = Literal["sent", "blocked", "failed", "failed_permanent", "unknown"]
"""Final row status after a send (DT-030-20~26)."""


@dataclass(frozen=True)
class Claim:
    """What the claim decided, with the row as it was seen (for channel ⓑ~ⓔ)."""

    kind: ClaimKind
    key: str
    attempts: int = 0
    inserted: bool = False
    telegram_message_id: int | None = None
    error_code: str | None = None

    @property
    def claimed(self) -> bool:
        return self.kind == "claimed"


@dataclass(frozen=True)
class ClaimTarget:
    """A claimable table and its unique key column."""

    table: Table
    key: str


ALERTS = ClaimTarget(SentAlertRow.__table__, "dedupe_key")  # type: ignore[arg-type]
POSTS = ClaimTarget(ChannelPostRow.__table__, "post_key")  # type: ignore[arg-type]


def _aware(value: dt.datetime) -> dt.datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=dt.UTC)


def claim(
    engine: Engine,
    target: ClaimTarget,
    key: str,
    *,
    recipient_status: DmStatus,
    now: dt.datetime,
    values: dict[str, Any],
) -> Claim:
    """Apply DT-030-10~16 to ``key`` and commit the result before returning.

    ``recipient_status`` is the DM status for DM rows and ``allowed`` for channel and log
    rows. ``values`` are the columns of a new row (key, status and times are set here).
    """
    table, col = target.table, target.table.c[target.key]
    for _ in range(5):  # a lost race only re-reads the row
        with engine.begin() as conn:
            row = conn.execute(select(table).where(col == key)).mappings().first()
            if row is None:
                if recipient_status != "allowed":
                    return Claim("skipped_no_dm", key)  # DT-030-11
                new = {
                    **values,
                    target.key: key,
                    "status": "pending",
                    "attempts": 1,
                    "claimed_at": now,
                    "sent_at": None,
                    "telegram_message_id": None,
                    "error_code": None,
                }
                if insert_ignore(conn, table, new, target.key):
                    return Claim("claimed", key, attempts=1, inserted=True)  # DT-030-10
                continue
            status: SendStatus = row["status"]
            attempts: int = row["attempts"]
            seen = {
                "attempts": attempts,
                "telegram_message_id": row["telegram_message_id"],
                "error_code": row["error_code"],
            }
            if status == "sent":
                return Claim("duplicate_sent", key, **seen)  # DT-030-12
            if status == "unknown":
                return Claim("duplicate_unknown", key, **seen)  # DT-030-12
            if status == "pending":
                claimed_at = _aware(row["claimed_at"])
                if now - claimed_at < PENDING_TTL:
                    return Claim("duplicate_pending", key, **seen)  # DT-030-13
                moved = conn.execute(
                    update(table)
                    .where(col == key, table.c.status == "pending", table.c.attempts == attempts)
                    .where(table.c.claimed_at <= now - PENDING_TTL)
                    .values(status="unknown", sent_at=table.c.claimed_at)
                ).rowcount
                if moved == 1:
                    return Claim("became_unknown", key, **seen)  # DT-030-14
                continue
            if status == "failed_permanent" or (status == "failed" and attempts >= MAX_ATTEMPTS):
                return Claim("skipped_failed", key, **seen)  # DT-030-16
            # ``blocked`` or ``failed`` with attempts < 3
            if recipient_status != "allowed":
                return Claim("skipped_no_dm", key, **seen)  # DT-030-11
            moved = conn.execute(
                update(table)
                .where(col == key, table.c.status == status, table.c.attempts == attempts)
                .values(
                    status="pending",
                    attempts=attempts + 1,
                    claimed_at=now,
                    error_code=None,
                )
            ).rowcount
            if moved == 1:
                return Claim("claimed", key, attempts=attempts + 1)  # DT-030-15
    raise RuntimeError("claim did not settle")  # pragma: no cover - needs 5 lost races


def record_result(
    engine: Engine,
    target: ClaimTarget,
    keys: list[str],
    *,
    outcome: Outcome,
    sent_at: dt.datetime | None,
    telegram_message_id: int | None = None,
    error_code: str | None = None,
) -> None:
    """Write a DT-030-20~26 result onto claimed (``pending``) rows."""
    if not keys:
        return
    table, col = target.table, target.table.c[target.key]
    with engine.begin() as conn:
        conn.execute(
            update(table)
            .where(col.in_(keys), table.c.status == "pending")
            .values(
                status=outcome,
                sent_at=sent_at if outcome in ("sent", "unknown") else None,
                telegram_message_id=telegram_message_id if outcome == "sent" else None,
                error_code=error_code,
            )
        )


def finish_reused(
    engine: Engine,
    keys: list[str],
    *,
    outcome: Literal["sent", "unknown", "failed_permanent"],
    now: dt.datetime,
    telegram_message_id: int | None = None,
    error_code: str | None = None,
) -> None:
    """Close user rows from an existing channel post (030 §3.2 ⓑ·ⓒ·ⓔ)."""
    record_result(
        engine,
        ALERTS,
        keys,
        outcome=outcome,
        sent_at=now,
        telegram_message_id=telegram_message_id,
        error_code=error_code,
    )


def release_claim(engine: Engine, keys: list[str]) -> None:
    """030 §3.2 ⓓ: delete this run's pending user rows and leave them to the next run."""
    if not keys:
        return
    table = ALERTS.table
    with engine.begin() as conn:
        conn.execute(delete(table).where(table.c.dedupe_key.in_(keys), table.c.status == "pending"))


_REPORT_OF_OUTCOME = {
    "sent": "sent",
    "unknown": "unknown",
    "blocked": "blocked",
    "failed": "failed",
    "failed_permanent": "failed",
}

_REPORT_OF_CLAIM = {
    "skipped_no_dm": "skipped_no_dm",
    "duplicate_sent": "skipped_duplicate",
    "duplicate_unknown": "skipped_duplicate",
    "duplicate_pending": "skipped_duplicate",
    "became_unknown": "unknown",
    "skipped_failed": "skipped_failed",
}


def report_column(value: str) -> str:
    """``NotifyReport`` column for a claim kind or a send outcome (030 §2.2)."""
    return _REPORT_OF_CLAIM.get(value) or _REPORT_OF_OUTCOME[value]
