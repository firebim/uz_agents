"""Channel mode by configuration only (030 AC-030-5, §3.2 ⓐ~ⓔ, DT-030-26)."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import insert
from sqlmodel import Session

from app.notify.claim import POSTS
from app.notify.render import startapp_param
from app.notify.store import list_sent_alerts
from app.notify.templates import translate
from tests.notify.fakes import (
    MINIAPP_LINK,
    REAL_NOW,
    D,
    World,
    counts,
    error,
    intent,
    notice_info,
    profile,
)

CHAT = -1001
MAP = {"2027-02": CHAT}
FEB_A, FEB_B, MARCH, LATE_FEB = 7001, 7002, 7003, 7004
NOTICE_ID = "govuz:231352"


def _world() -> World:
    w = World()
    w.profiles[FEB_A] = profile("ko", "2025-02")
    w.profiles[FEB_B] = profile("ru", "2025-02")
    w.profiles[MARCH] = profile("ko", "2025-03")
    w.profiles[LATE_FEB] = profile("en", "2025-02")
    w.add(notice_info(NOTICE_ID, source_kind="live"))
    return w


def _intents(w: World, *users: int):
    n = w.notices[NOTICE_ID]
    status = {FEB_A: "eligible", FEB_B: "needs_check"}
    return [intent(u, notice=n, status=status.get(u, "eligible")) for u in users]


@pytest.mark.spec("AC-030-5")
@pytest.mark.spec("REQ-030-10")
def test_channel_mode_by_config() -> None:
    w = _world()
    report = w.run(_intents(w, FEB_A, FEB_B, MARCH), mode="channel", channel_map=MAP)

    assert counts(report) == {"sent": 2, "skipped_channel_unmapped": 1}
    assert report.notifier_mode == "channel"
    (call,) = w.fake.sent()
    assert call.payload["chat_id"] == CHAT
    text = call.payload["text"]
    assert translate("uz", "channel.intro", month="2027-02") in text
    assert "https://gov.uz/news/govuz:231352" in text
    for key in ("status.eligible", "status.needs_check"):
        assert translate("uz", key) not in text  # no status line in a shared post
    for user in (FEB_A, FEB_B, MARCH):
        assert str(user) not in text
    (button,) = call.payload["reply_markup"]["inline_keyboard"][0]
    assert button == {
        "text": translate("uz", "button.open_notice"),
        "url": f"{MINIAPP_LINK}?startapp={startapp_param(NOTICE_ID)}",
    }
    rows = list_sent_alerts(Session(w.engine))
    assert {r.user_id for r in rows} == {FEB_A, FEB_B}
    assert {r.telegram_message_id for r in rows} == {w.fake.next_message_id}
    assert {(r.status, r.channel, r.recipient, r.lang) for r in rows} == {
        ("sent", "channel", f"channel:{CHAT}", "uz")
    }

    # ⓑ A user with the same expiry month onboards later: the post is reused.
    w.clock.set(REAL_NOW + dt.timedelta(hours=3))
    report = w.run(_intents(w, LATE_FEB), mode="channel", channel_map=MAP, run_id="r2")
    assert len(w.fake.sent()) == 1  # still one post
    assert counts(report) == {"sent": 1, "reused_channel_post": 1}
    late = next(r for r in list_sent_alerts(Session(w.engine)) if r.user_id == LATE_FEB)
    assert (late.status, late.telegram_message_id) == ("sent", w.fake.next_message_id)
    assert late.sent_at == REAL_NOW + dt.timedelta(hours=3)


def _seed_post(w: World, status: str, *, age: dt.timedelta, error_code: str | None = None):
    key = f"c:{CHAT}:{NOTICE_ID}:new_notice:2027-07-14"
    claimed_at = REAL_NOW - age
    with w.engine.begin() as conn:
        conn.execute(
            insert(POSTS.table).values(
                post_key=key,
                chat_id=CHAT,
                business_date=D("2027-07-04"),
                status=status,
                attempts=3 if status == "failed" else 1,
                claimed_at=claimed_at,
                sent_at=claimed_at if status in ("sent", "unknown") else None,
                telegram_message_id=None,
                error_code=error_code,
            )
        )


@pytest.mark.spec("AC-030-5")
@pytest.mark.parametrize(
    ("post_status", "age", "row_status", "report"),
    [
        ("unknown", dt.timedelta(hours=1), "unknown", {"unknown": 1, "reused_channel_post": 1}),
        ("pending", dt.timedelta(minutes=11), "unknown", {"unknown": 1, "reused_channel_post": 1}),
        ("pending", dt.timedelta(minutes=2), None, {"skipped_duplicate": 1}),
        ("failed", dt.timedelta(hours=1), "failed_permanent", {"skipped_failed": 1}),
    ],
    ids=["c-unknown", "c-stale-pending", "d-fresh-pending", "e-failed"],
)
def test_existing_post_closes_user_rows(post_status, age, row_status, report) -> None:
    w = _world()
    _seed_post(w, post_status, age=age, error_code="http_500" if post_status == "failed" else None)
    got = w.run(_intents(w, FEB_A), mode="channel", channel_map=MAP)
    assert w.fake.calls == []
    assert counts(got) == report
    rows = list_sent_alerts(Session(w.engine))
    if row_status is None:
        assert rows == []  # ⓓ left to the next run
        return
    (row,) = rows
    assert row.status == row_status
    assert row.telegram_message_id is None
    if row_status == "unknown":
        assert row.sent_at == REAL_NOW  # this run's time
    else:
        assert row.error_code == "http_500"  # ⓔ copies the post's error


@pytest.mark.spec("AC-030-5")
@pytest.mark.spec("DT-030-26")
def test_channel_forbidden_stops_for_good() -> None:
    w = _world()
    w.fake.queue("sendMessage", error(403, "Forbidden: bot is not a member of the channel chat"))
    report = w.run(_intents(w, FEB_A, FEB_B), mode="channel", channel_map=MAP)
    assert counts(report) == {"failed": 2}
    rows = list_sent_alerts(Session(w.engine))
    assert {(r.status, r.error_code) for r in rows} == {("failed_permanent", "channel_forbidden")}

    again = w.run(_intents(w, FEB_A, FEB_B), mode="channel", channel_map=MAP, run_id="r2")
    late = w.run(_intents(w, LATE_FEB), mode="channel", channel_map=MAP, run_id="r3")
    assert len(w.fake.calls) == 1  # no call after the 403
    assert counts(again) == {"skipped_failed": 2}
    assert counts(late) == {"skipped_failed": 1}


@pytest.mark.spec("AC-030-5")
@pytest.mark.spec("DT-030-34")
def test_channel_expiry_post_has_no_personal_values() -> None:
    w = _world()
    w.profiles[FEB_A] = profile("ko", "2025-02", expiry_date_exact=D("2027-02-17"))
    intents = [
        intent(FEB_A, kind="expiry_90d", expiry_earliest=D("2027-02-17")),
        intent(FEB_B, kind="expiry_90d", expiry_earliest=D("2027-02-01")),
    ]
    report = w.run(intents, mode="channel", channel_map=MAP)
    # Different expiry_earliest values but the same month: one post, one post_key.
    assert counts(report) == {"sent": 2}
    (call,) = w.fake.sent()
    text = call.payload["text"]
    assert text.startswith(translate("uz", "channel.expiry_intro", month="2027-02"))
    assert "2027-02-17" not in text and "2027-02-01" not in text
    (button,) = call.payload["reply_markup"]["inline_keyboard"][0]
    assert button["url"] == MINIAPP_LINK
