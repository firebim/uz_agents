"""Claiming (030 §2.2 '선점', DT-030-10~16, REQ-030-9)."""

from __future__ import annotations

import datetime as dt
import threading
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import insert, select

from app.core.db import make_engine
from app.notify.claim import ALERTS, POSTS, claim, report_column
from app.notify.store import create_notify_tables
from tests.notify.fakes import REAL_NOW, D, engine

KEY = "n:7001:demo:welding-2027:new_notice:2027-07-14:2027-07-04"
VALUES = {
    "user_id": 7001,
    "kind": "new_notice",
    "notice_id": "demo:welding-2027",
    "deadline": D("2027-07-14"),
    "previous_deadline": None,
    "expiry_earliest": None,
    "business_date": D("2027-07-04"),
    "channel": "dm",
    "recipient": "dm:7001",
    "lang": "ko",
}
MIN = dt.timedelta(minutes=1)


def _row(status: str, attempts: int = 1, age: dt.timedelta = 60 * MIN) -> dict[str, Any]:
    claimed_at = REAL_NOW - age
    sent_at = claimed_at if status in ("sent", "unknown") else None
    return {
        **VALUES,
        "dedupe_key": KEY,
        "status": status,
        "attempts": attempts,
        "claimed_at": claimed_at,
        "sent_at": sent_at,
        "telegram_message_id": 55 if status == "sent" else None,
        "error_code": "boom" if status.startswith("failed") else None,
    }


def p(spec_id: str, existing, recipient, kind, after, **extra):
    return pytest.param(
        existing,
        recipient,
        kind,
        after,
        id=f"{spec_id}-{extra.get('name', kind)}",
        marks=pytest.mark.spec(spec_id),
    )


CASES = [
    p("DT-030-10", None, "allowed", "claimed", ("pending", 1, REAL_NOW)),
    p("DT-030-11", None, "not_allowed", "skipped_no_dm", None, name="none-not_allowed"),
    p("DT-030-11", None, "blocked", "skipped_no_dm", None, name="none-blocked"),
    p("DT-030-11", _row("blocked"), "blocked", "skipped_no_dm", ("blocked", 1), name="blocked"),
    p("DT-030-11", _row("failed", 2), "not_allowed", "skipped_no_dm", ("failed", 2), name="fail"),
    p("DT-030-12", _row("sent"), "allowed", "duplicate_sent", ("sent", 1)),
    p("DT-030-12", _row("unknown"), "blocked", "duplicate_unknown", ("unknown", 1)),
    p("DT-030-13", _row("pending", age=5 * MIN), "allowed", "duplicate_pending", ("pending", 1)),
    p("DT-030-14", _row("pending", age=11 * MIN), "blocked", "became_unknown", ("unknown", 1)),
    p("DT-030-15", _row("blocked"), "allowed", "claimed", ("pending", 2, REAL_NOW), name="unblk"),
    p("DT-030-15", _row("failed", 2), "allowed", "claimed", ("pending", 3, REAL_NOW), name="retry"),
    p("DT-030-16", _row("failed", 3), "allowed", "skipped_failed", ("failed", 3), name="3tries"),
    p("DT-030-16", _row("failed_permanent"), "allowed", "skipped_failed", ("failed_permanent", 1)),
]


@pytest.mark.parametrize(("existing", "recipient", "kind", "after"), CASES)
def test_claim(existing, recipient, kind, after) -> None:
    eng = engine()
    table = ALERTS.table
    if existing is not None:
        with eng.begin() as conn:
            conn.execute(insert(table).values(**existing))
    got = claim(eng, ALERTS, KEY, recipient_status=recipient, now=REAL_NOW, values=VALUES)
    assert got.kind == kind
    with eng.connect() as conn:
        row = conn.execute(select(table).where(table.c.dedupe_key == KEY)).mappings().first()
    if after is None:
        assert row is None  # nothing inserted (DT-030-11)
        return
    assert row is not None
    assert (row["status"], row["attempts"]) == after[:2]
    if len(after) == 3:
        assert row["claimed_at"] == after[2]
    if kind == "became_unknown":
        assert row["sent_at"] == row["claimed_at"] == REAL_NOW - 11 * MIN  # DT-030-14
    if kind in ("duplicate_sent",):
        assert got.telegram_message_id == 55


@pytest.mark.spec("DT-030-10")
@pytest.mark.spec("DT-030-12")
def test_claim_report_columns() -> None:
    assert report_column("skipped_no_dm") == "skipped_no_dm"
    assert report_column("duplicate_pending") == "skipped_duplicate"
    assert report_column("became_unknown") == "unknown"
    assert report_column("skipped_failed") == "skipped_failed"
    assert report_column("failed_permanent") == "failed"


@pytest.mark.spec("DT-030-10")
@pytest.mark.spec("DT-030-12")
def test_channel_post_key_uses_the_same_table() -> None:
    eng = engine()
    values = {"chat_id": -1001, "business_date": D("2027-07-04")}
    first = claim(eng, POSTS, "c:-1001:x", recipient_status="allowed", now=REAL_NOW, values=values)
    second = claim(eng, POSTS, "c:-1001:x", recipient_status="allowed", now=REAL_NOW, values=values)
    assert (first.kind, second.kind) == ("claimed", "duplicate_pending")


@pytest.mark.spec("REQ-030-9")
def test_concurrent_claims_only_one_wins(tmp_path: Path) -> None:
    """Two runs claim the same key at the same moment: the unique key decides."""
    url = f"sqlite:///{(tmp_path / 'race.db').as_posix()}"
    eng = make_engine(url)
    create_notify_tables(eng)
    results: list[str] = []
    barrier = threading.Barrier(4)

    def worker() -> None:
        barrier.wait()
        got = claim(eng, ALERTS, KEY, recipient_status="allowed", now=REAL_NOW, values=VALUES)
        results.append(got.kind)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["claimed"] + ["duplicate_pending"] * 3
