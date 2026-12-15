"""``remind`` and ``bot_setup`` CLIs (030 REQ-030-6·9, 000 REQ-000-17). Telegram is mocked."""

from __future__ import annotations

import datetime as dt
import logging

import httpx
import pytest
from sqlmodel import Session

from app.api.profile_store import InMemoryProfileStore, ensure_eligibility
from app.core.clock import FixedRealClock
from app.core.db import make_engine
from app.core.logging import uninstall_log_masking
from app.jobs import bot_setup, remind
from app.notify.render import NoticeInfo
from app.notify.store import apply_dm_event, create_notify_tables, list_sent_alerts
from app.notify.templates import translate
from tests.notify.fakes import (
    BOT_TOKEN,
    ENV,
    MINIAPP_URL,
    WEBHOOK_SECRET,
    FakeTelegram,
    bot_api,
    error,
    notice_info,
)
from tests.rules import factories

USER = 7001
NOTICE_ID = "demo:welding-2027"
REAL_NOW = dt.datetime(2027, 7, 7, 4, 0, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


class Source:
    """A ``RemindSource`` over 020's in-memory store."""

    def __init__(self, store: InMemoryProfileStore, infos: dict[str, NoticeInfo]) -> None:
        self.store = store
        self.infos = infos

    def profiles(self):
        return list(self.store.profiles.items())

    def notices(self):
        return self.store.list_notices()

    def eligibility(self, user_id, profile, notice, today):
        on_list = self.store.get_self_report(user_id, notice.id)
        return ensure_eligibility(self.store, user_id, profile, notice, today, on_list)

    def notice_info(self, notice_id: str):
        return self.infos.get(notice_id)

    def profile(self, user_id: int):
        return self.store.get_profile(user_id)


def _source() -> Source:
    store = InMemoryProfileStore()
    store.save_profile(USER, factories.profile(eps_topik_score=85, lang="ko"))
    store.add_notice(
        factories.notice(
            [factories.cond("min_score", {"min_score": 80}, notice_id=NOTICE_ID)],
            id_=NOTICE_ID,
            open_on=dt.date(2027, 7, 4),
            deadline=dt.date(2027, 7, 14),
        )
    )
    return Source(store, {NOTICE_ID: notice_info(NOTICE_ID)})


def _start(engine, clock) -> None:
    create_notify_tables(engine)
    with Session(engine) as session:
        apply_dm_event(session, USER, "start", clock.now())
        session.commit()


@pytest.mark.spec("REQ-030-9")
@pytest.mark.spec("REQ-000-17")
def test_remind_cli_sends_once_and_skips_in_demo_mode() -> None:
    engine = make_engine("sqlite://")
    clock = FixedRealClock(REAL_NOW)  # business date 2027-07-07 (system clock)
    fake = FakeTelegram()
    _start(engine, clock)
    source = _source()

    def run(*argv: str, **env: str) -> int:
        return remind.main(
            list(argv),
            environ={**ENV, **env},
            engine=engine,
            real_clock=clock,
            source_factory=lambda _engine: source,
            api=bot_api(fake, clock),
        )

    assert run() == 0
    # First remind on 07-07: new_notice (catch-up) has priority over D-7 (REQ-020-12).
    (call,) = fake.sent()
    assert call.payload["text"].split("\n")[1] == translate("ko", "alert.new_notice")
    assert "D-7" in call.payload["text"]
    (row,) = list_sent_alerts(Session(engine))
    assert (row.kind, row.status, row.business_date) == ("new_notice", "sent", dt.date(2027, 7, 7))

    assert run() == 0  # 020 reads the sent record: nothing new today
    assert len(fake.sent()) == 1

    # demo_mode (CLOCK_TODAY set): cron skips without --allow-demo.
    assert run(CLOCK_TODAY="2027-07-12") == 0
    assert len(fake.sent()) == 1
    assert run("--allow-demo", CLOCK_TODAY="2027-07-12") == 0
    assert fake.sent()[-1].payload["text"].split("\n")[1] == translate("ko", "alert.deadline_d2")


@pytest.mark.spec("REQ-030-22")
def test_remind_cli_fails_on_bad_config_or_broken_source() -> None:
    engine = make_engine("sqlite://")
    clock = FixedRealClock(REAL_NOW)
    # A bad NOTIFIER_MODE fails before the run, with and without an injected source.
    assert remind.main([], environ={**ENV, "NOTIFIER_MODE": "fax"}, engine=engine) == 1
    assert (
        remind.main(
            [],
            environ={**ENV, "NOTIFIER_MODE": "fax"},
            engine=engine,
            source_factory=lambda _engine: _source(),
        )
        == 1
    )

    # A source that cannot be read makes the job fail (exit 1, REQ-000-17).
    def broken(_engine: object) -> remind.RemindSource:
        raise RuntimeError("profile storage unavailable")

    assert remind.main([], environ=ENV, engine=engine, real_clock=clock, source_factory=broken) == 1


def _setup_env(**overrides: str) -> dict[str, str]:
    return {
        "TELEGRAM_BOT_TOKEN": BOT_TOKEN,
        "TELEGRAM_WEBHOOK_SECRET": WEBHOOK_SECRET,
        "MINIAPP_URL": MINIAPP_URL,
        "API_BASE_URL": "https://api.example.test/",
        **overrides,
    }


def _run_setup(fake: FakeTelegram, **env: str) -> int:
    return bot_setup.main(
        [],
        environ=_setup_env(**env),
        transport=httpx.MockTransport(fake.handler),
        real_clock=FixedRealClock(REAL_NOW),
    )


@pytest.mark.spec("REQ-030-6")
def test_bot_setup_calls_in_order(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeTelegram()
    for method in ("setWebhook", "setChatMenuButton", "setMyCommands"):
        fake.queue(method, (200, {"ok": True, "result": True}))
    with caplog.at_level(logging.INFO):
        assert _run_setup(fake) == 0
    assert fake.methods() == ["setWebhook", "setChatMenuButton", "setMyCommands"]
    webhook, menu, commands = (c.payload for c in fake.calls)
    assert webhook == {
        "url": "https://api.example.test/telegram/webhook",
        "secret_token": WEBHOOK_SECRET,
        "allowed_updates": ["message", "my_chat_member", "callback_query"],
    }
    assert menu["menu_button"]["type"] == "web_app"
    assert menu["menu_button"]["web_app"] == {"url": MINIAPP_URL}
    assert commands["commands"][0]["command"] == "start"
    assert BOT_TOKEN not in caplog.text and WEBHOOK_SECRET not in caplog.text

    # Running again with the same settings makes the same calls.
    again = FakeTelegram()
    assert _run_setup(again) == 0
    assert [c.payload for c in again.calls] == [c.payload for c in fake.calls]


@pytest.mark.spec("REQ-030-6")
def test_bot_setup_fails_with_exit_code_1(caplog: pytest.LogCaptureFixture) -> None:
    fake = FakeTelegram()
    fake.queue("setChatMenuButton", error(400, "Bad Request: invalid url"))
    assert _run_setup(fake) == 1
    assert fake.methods() == ["setWebhook", "setChatMenuButton", "setMyCommands"]

    down = FakeTelegram()
    down.queue("setWebhook", httpx.ConnectError)
    assert _run_setup(down) == 1

    caplog.clear()
    with caplog.at_level(logging.ERROR):
        assert _run_setup(FakeTelegram(), TELEGRAM_WEBHOOK_SECRET=" ", API_BASE_URL="") == 1
    assert "TELEGRAM_WEBHOOK_SECRET" in caplog.text and "API_BASE_URL" in caplog.text
    assert BOT_TOKEN not in caplog.text
