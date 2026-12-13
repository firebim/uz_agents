"""Dispatching alerts end to end with a fake Telegram (030 AC-030-1·2, REQ-030-9~12)."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlmodel import Session

from app.core.source_label import MIGRATION_NEWS_LIST_URL
from app.notify.claim import ALERTS, claim
from app.notify.dispatch import dedupe_key
from app.notify.store import apply_dm_event, list_sent_alerts, sent_alert_records
from app.rules.alerts import notice_alert_intent, sent_records
from app.rules.evaluate import evaluate
from app.schemas.notify import NotifyReport
from tests.notify.fakes import (
    MINIAPP_URL,
    REAL_NOW,
    D,
    World,
    counts,
    intent,
    notice_info,
    profile,
)
from tests.rules import factories

USER_D = 7001
NOTICE_ID = "demo:welding-2027"


def _world() -> World:
    w = World()
    w.profiles[USER_D] = profile("ko")
    with Session(w.engine) as session:
        apply_dm_event(session, USER_D, "start", REAL_NOW - dt.timedelta(days=1))
        session.commit()
    return w


@pytest.mark.spec("AC-030-1")
@pytest.mark.spec("REQ-030-12")
def test_demo_new_notice_message() -> None:
    w = _world()
    n = w.add(notice_info(NOTICE_ID, title="Payvand ishchilari tanlovi (DEMO)"))
    report = w.run([intent(USER_D, notice=n)])

    assert counts(report) == {"sent": 1}
    assert (report.business_date, report.notifier_mode) == (D("2027-07-04"), "dm")
    (call,) = w.fake.calls
    assert call.method == "sendMessage"
    assert call.payload["chat_id"] == USER_D
    assert call.payload["parse_mode"] == "HTML"
    assert call.payload["text"].split("\n") == [
        "[DEMO]",
        "확인해 볼 새 이주청 공지가 있습니다.",
        "<b>Payvand ishchilari tanlovi (DEMO)</b>",
        "공지에 적힌 조건에 맞습니다(선발을 뜻하지 않습니다).",
        "마감: 2027-07-14 (D-10)",
        f"이주청 원문: {MIGRATION_NEWS_LIST_URL}",
        "이 봇은 선발·접수를 대신하지 않습니다. 서류는 본인이 이주청 지부에 직접 냅니다.",
        "시연 기준일: 2027-07-04",
    ]
    (button,) = call.payload["reply_markup"]["inline_keyboard"][0]
    assert button["web_app"] == {"url": f"{MINIAPP_URL}?notice=demo%3Awelding-2027"}
    (row,) = list_sent_alerts(Session(w.engine))
    assert (row.status, row.business_date, row.sent_at) == ("sent", D("2027-07-04"), REAL_NOW)
    assert (row.claimed_at, row.channel, row.recipient, row.lang) == (
        REAL_NOW,
        "dm",
        "dm:7001",
        "ko",
    )
    assert row.telegram_message_id == w.fake.next_message_id

    # The same notice as a snapshot starts with [CACHED] and the Tashkent time.
    w2 = _world()
    snap = w2.add(
        notice_info(
            NOTICE_ID,
            source_kind="snapshot",
            snapshot_at=dt.datetime(2026, 10, 8, 3, 5, tzinfo=dt.UTC),
        )
    )
    w2.run([intent(USER_D, notice=snap)])
    assert w2.fake.calls[0].payload["text"].split("\n")[0] == "[CACHED] 2026-10-08 08:05"


@pytest.mark.spec("AC-030-2")
@pytest.mark.spec("REQ-030-9")
def test_concurrent_and_crash_idempotent() -> None:
    # ① pipeline notify and remind handle the same intent at the same time.
    w = _world()
    n = w.add(notice_info(NOTICE_ID))
    other: list[NotifyReport] = []

    def remind_meanwhile(call) -> None:  # runs while pipeline's sendMessage is in flight
        if not other:
            other.append(w.run([intent(USER_D, notice=n)], run_id="remind"))

    w.fake.on_call = remind_meanwhile
    first = w.run([intent(USER_D, notice=n)], run_id="pipeline")
    assert len(w.fake.sent()) == 1
    assert counts(first) == {"sent": 1}
    assert counts(other[0]) == {"skipped_duplicate": 1}

    # ② claimed, then the process died before sending; remind runs 11 minutes later.
    w = _world()
    n = w.add(notice_info(NOTICE_ID))
    i = intent(USER_D, notice=n)
    crashed_at = REAL_NOW
    got = claim(
        w.engine,
        ALERTS,
        dedupe_key(i),
        recipient_status="allowed",
        now=crashed_at,
        values={
            "user_id": USER_D,
            "kind": i.kind,
            "notice_id": i.notice_id,
            "deadline": i.deadline,
            "business_date": i.business_date,
            "channel": "dm",
            "recipient": "dm:7001",
            "lang": "ko",
        },
    )
    assert got.claimed
    w.clock.set(crashed_at + dt.timedelta(minutes=11))
    report = w.run([i], run_id="remind")
    assert w.fake.sent() == []
    assert counts(report) == {"unknown": 1}
    (row,) = list_sent_alerts(Session(w.engine))
    assert (row.status, row.sent_at) == ("unknown", crashed_at)  # DT-030-14

    # 020 reads the unknown row as a sent record: no new_notice next time.
    p = factories.profile(eps_topik_score=85)
    rules_notice = factories.notice(
        [factories.cond("min_score", {"min_score": 80}, notice_id=NOTICE_ID)],
        id_=NOTICE_ID,
        open_on=D("2027-07-04"),
        deadline=D("2027-07-14"),
    )
    today = D("2027-07-04")
    eligibility = evaluate(p, rules_notice, None, evaluated_on=today)
    sent = sent_records(sent_alert_records(Session(w.engine)))
    kwargs = {"user_id": USER_D, "profile": p, "notice": rules_notice}
    assert notice_alert_intent(**kwargs, eligibility=eligibility, sent=sent, today=today) is None
    assert notice_alert_intent(**kwargs, eligibility=eligibility, sent=[], today=today) is not None


@pytest.mark.spec("REQ-030-11")
@pytest.mark.parametrize(
    "notice",
    [
        None,
        notice_info(NOTICE_ID, kind="info"),
        notice_info(NOTICE_ID, kind=None),
        notice_info(NOTICE_ID, verification="held"),
        notice_info(NOTICE_ID, source_url=""),
        notice_info(NOTICE_ID, source_kind="snapshot", snapshot_at=None),
    ],
    ids=["missing", "info", "kind-null", "held", "no-url", "snapshot-without-time"],
)
def test_notice_not_sendable(notice) -> None:
    w = _world()
    if notice is not None:
        w.add(notice)
    i = intent(USER_D, notice=notice_info(NOTICE_ID))  # intent made while it was sendable
    report = w.run([i])
    assert counts(report) == {"notice_not_sendable": 1}
    assert w.fake.calls == []
    assert list_sent_alerts(Session(w.engine)) == []  # no claim either


@pytest.mark.spec("REQ-030-10")
def test_log_notifier_records_without_sending() -> None:
    w = _world()
    n = w.add(notice_info(NOTICE_ID))
    report = w.run([intent(USER_D, notice=n)], mode="log")
    assert counts(report) == {"sent": 1}
    assert report.notifier_mode == "log"
    assert w.fake.calls == []
    (row,) = list_sent_alerts(Session(w.engine))
    assert (row.status, row.recipient, row.telegram_message_id) == ("sent", "log", None)
    assert row.sent_at == REAL_NOW


@pytest.mark.spec("DT-030-11")
@pytest.mark.spec("DT-030-12")
def test_no_dm_and_already_sent() -> None:
    w = World()
    n = w.add(notice_info(NOTICE_ID))
    assert counts(w.run([intent(USER_D, notice=n)])) == {"skipped_no_dm": 1}
    with Session(w.engine) as session:
        apply_dm_event(session, USER_D, "start", REAL_NOW)
        session.commit()
    assert counts(w.run([intent(USER_D, notice=n)])) == {"sent": 1}
    assert counts(w.run([intent(USER_D, notice=n)])) == {"skipped_duplicate": 1}
