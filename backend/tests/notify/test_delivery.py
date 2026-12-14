"""Telegram responses (030 §2.2 '텔레그램 응답', DT-030-20~26) and send limits (REQ-030-13)."""

from __future__ import annotations

import httpx
import pytest
from sqlmodel import Session

from app.notify.notifier import RateLimiter
from app.notify.store import apply_dm_event, get_dm_status, list_sent_alerts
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

USER = 7001
CHAT = -1001


def _world(mode: str) -> World:
    w = World()
    w.profiles[USER] = profile()
    if mode == "dm":
        with Session(w.engine) as session:
            apply_dm_event(session, USER, "start", REAL_NOW)
            session.commit()
    return w


def case(spec_id, mode, replies, status, report, sleeps=(), error_code=None, name=""):
    return pytest.param(
        mode,
        replies,
        status,
        report,
        list(sleeps),
        error_code,
        id=f"{spec_id}-{name or status}",
        marks=pytest.mark.spec(spec_id),
    )


CASES = [
    case("DT-030-20", "dm", [], "sent", "sent"),
    case("DT-030-20", "channel", [], "sent", "sent", name="channel"),
    case(
        "DT-030-21",
        "dm",
        [error(403, "Forbidden: bot was blocked by the user")],
        "blocked",
        "blocked",
    ),
    case(
        "DT-030-26",
        "channel",
        [error(403, "Forbidden: bot is not a member")],
        "failed_permanent",
        "failed",
        error_code="channel_forbidden",
    ),
    case("DT-030-22", "dm", [error(429, retry_after=5)], "sent", "sent", sleeps=[5.0]),
    case(
        "DT-030-22",
        "dm",
        [error(429, retry_after=30), error(500)],
        "failed",
        "failed",
        sleeps=[30.0],
        error_code="http_500",
        name="retry-then-5xx",
    ),
    case(
        "DT-030-23",
        "dm",
        [error(429, retry_after=31)],
        "failed",
        "failed",
        error_code="rate_limited",
        name="429-over-30s",
    ),
    case(
        "DT-030-23",
        "dm",
        [error(429, retry_after=2), error(429, retry_after=2)],
        "failed",
        "failed",
        sleeps=[2.0],
        error_code="rate_limited",
        name="second-429",
    ),
    case(
        "DT-030-23",
        "dm",
        [error(429)],
        "failed",
        "failed",
        error_code="rate_limited",
        name="429-no-retry_after",
    ),
    case(
        "DT-030-23",
        "dm",
        [error(429, retry_after="5")],
        "failed",
        "failed",
        error_code="rate_limited",
        name="429-bad-retry_after",
    ),
    case("DT-030-23", "dm", [error(502)], "failed", "failed", error_code="http_502", name="5xx"),
    case(
        "DT-030-23",
        "dm",
        [httpx.ConnectError],
        "failed",
        "failed",
        error_code="connect_error",
        name="connect",
    ),
    case("DT-030-24", "dm", [httpx.ReadTimeout], "unknown", "unknown", error_code="timeout"),
    case(
        "DT-030-24",
        "dm",
        [httpx.RemoteProtocolError],
        "unknown",
        "unknown",
        error_code="timeout",
        name="dropped",
    ),
    case(
        "DT-030-25",
        "dm",
        [error(400, "Bad Request: can't parse entities")],
        "failed_permanent",
        "failed",
        error_code="Bad Request: can't parse entities",
    ),
]


@pytest.mark.parametrize(("mode", "replies", "status", "report", "sleeps", "error_code"), CASES)
def test_telegram_response(mode, replies, status, report, sleeps, error_code) -> None:
    w = _world(mode)
    n = w.add(notice_info())
    w.fake.queue("sendMessage", *replies)
    got = w.run([intent(USER, notice=n)], mode=mode, channel_map={"2027-02": CHAT})

    assert counts(got) == {report: 1}
    rows = list_sent_alerts(Session(w.engine))
    assert [r.status for r in rows] == [status]
    row = rows[0]
    assert row.error_code == error_code
    assert w.sleeps == sleeps
    if status in ("sent", "unknown"):
        assert row.sent_at == REAL_NOW  # request time (DT-030-20·24)
    else:
        assert row.sent_at is None
    assert (row.telegram_message_id is not None) == (status == "sent")
    with Session(w.engine) as session:
        dm = get_dm_status(session, USER)
    if mode == "dm":
        assert dm == ("blocked" if status == "blocked" else "allowed")  # DT-030-7
    if mode == "channel":
        assert w.fake.sent()[0].payload["chat_id"] == CHAT
        assert (
            w.fake.sent()[0]
            .payload["reply_markup"]["inline_keyboard"][0][0]["url"]
            .startswith(MINIAPP_LINK)
        )


@pytest.mark.spec("DT-030-23")
@pytest.mark.spec("DT-030-15")
def test_failed_is_retried_on_the_next_run_up_to_three_times() -> None:
    w = _world("dm")
    n = w.add(notice_info())
    w.fake.queue("sendMessage", error(500), error(500), error(500))
    reports = [counts(w.run([intent(USER, notice=n)], run_id=f"r{i}")) for i in range(4)]
    assert reports == [{"failed": 1}, {"failed": 1}, {"failed": 1}, {"skipped_failed": 1}]
    assert len(w.fake.sent()) == 3
    (row,) = list_sent_alerts(Session(w.engine))
    assert (row.status, row.attempts) == ("failed", 3)


@pytest.mark.spec("REQ-030-13")
def test_rate_limits() -> None:
    clock = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(round(seconds, 6))
        clock[0] += seconds

    limiter = RateLimiter(monotonic=lambda: clock[0], sleep=sleep)
    limiter.wait(1)
    limiter.wait(1)  # same chat: 1 a second
    assert slept == [1.0]
    slept.clear()
    for chat in range(100, 125):  # 25 more chats inside the same second
        limiter.wait(chat)
    assert slept == [1.0]  # the 26th send of the window waits for it to roll over


@pytest.mark.spec("REQ-030-13")
def test_send_order_per_user() -> None:
    w = _world("dm")
    late = w.add(notice_info("n:late", deadline=D("2027-07-20"), title="late"))
    none = w.add(notice_info("n:none", deadline=None, title="nodeadline"))
    early = w.add(notice_info("n:early", deadline=D("2027-07-10"), title="early"))
    intents = [
        intent(USER, kind="expiry_90d", expiry_earliest=D("2027-09-01")),
        intent(USER, notice=none),
        intent(USER, notice=late),
        intent(USER, notice=early),
    ]
    w.run(intents)
    texts = [c.payload["text"] for c in w.fake.sent()]
    order = ["early", "late", "nodeadline"]
    for i, title in enumerate(order):
        assert title in texts[i]
    assert "2027-09" in texts[3]  # expiry_90d last
