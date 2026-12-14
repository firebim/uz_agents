"""Bot webhook and ``GET /me/notify`` (030 REQ-030-1~5·7·8, AC-030-3)."""

from __future__ import annotations

import datetime as dt
import json
from typing import Any
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.api import telegram as telegram_api
from app.core.auth import sign_init_data
from app.core.logging import uninstall_log_masking
from app.notify.store import (
    BotContactRow,
    TelegramUpdateRow,
    apply_dm_event,
    get_contact,
    get_dm_status,
    list_sent_alerts,
)
from app.notify.templates import translate
from tests.notify.fakes import (
    BOT_TOKEN,
    MINIAPP_URL,
    REAL_NOW,
    WEBHOOK_SECRET,
    World,
    counts,
    error,
    intent,
    notice_info,
    profile,
)

USER = 7001
SECRET = {"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET}


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


class Bot:
    """A test client that sends Telegram updates with increasing ``update_id``."""

    def __init__(self, w: World, **env: str) -> None:
        self.w = w
        self.client = TestClient(w.app(**env))
        self.next_id = 1000

    def update(self, body: dict[str, Any], update_id: int | None = None) -> int:
        if update_id is None:
            self.next_id += 1
            update_id = self.next_id
        resp = self.client.post(
            "/telegram/webhook", json={"update_id": update_id, **body}, headers=SECRET
        )
        assert resp.status_code == 200
        assert resp.json() == {}
        return update_id

    def message(self, text: str | None = None, *, chat_type: str = "private", **extra: Any) -> int:
        msg: dict[str, Any] = {
            "message_id": 1,
            "date": 0,
            "chat": {"id": USER if chat_type == "private" else -500, "type": chat_type},
            "from": {"id": USER, "is_bot": False, "first_name": "D", **extra.pop("sender", {})},
            **extra,
        }
        if text is not None:
            msg["text"] = text
        return self.update({"message": msg})

    def member(self, status: str) -> int:
        return self.update(
            {
                "my_chat_member": {
                    "chat": {"id": USER, "type": "private"},
                    "from": {"id": USER, "is_bot": False, "first_name": "D"},
                    "date": 0,
                    "old_chat_member": {"status": "member", "user": {"id": 1, "is_bot": True}},
                    "new_chat_member": {"status": status, "user": {"id": 1, "is_bot": True}},
                }
            }
        )


def _status(w: World) -> str:
    with Session(w.engine) as session:
        return get_dm_status(session, USER)


@pytest.mark.spec("REQ-030-1")
def test_webhook_secret() -> None:
    bot = Bot(World())
    body = {"update_id": 1, "message": {"chat": {"id": USER, "type": "private"}, "text": "/start"}}
    for headers in ({}, {"X-Telegram-Bot-Api-Secret-Token": "wrong"}):
        resp = bot.client.post("/telegram/webhook", json=body, headers=headers)
        assert resp.status_code == 401
        assert resp.json()["code"] == "webhook_unauthorized"
    assert bot.w.fake.calls == []
    with Session(bot.w.engine) as session:
        assert session.get(TelegramUpdateRow, 1) is None


@pytest.mark.spec("REQ-030-1")
@pytest.mark.spec("REQ-030-5")
def test_update_dedupe_and_ignore(monkeypatch: pytest.MonkeyPatch) -> None:
    w = World()
    bot = Bot(w)
    start = {
        "message": {"chat": {"id": USER, "type": "private"}, "from": {"id": USER}, "text": "/start"}
    }
    bot.update(start, update_id=1)
    bot.update(start, update_id=1)  # Telegram resent it
    assert len(w.fake.sent()) == 1

    # Group, channel and other update types: nothing sent or stored except update_id.
    other = World()
    bot = Bot(other)
    bot.message("/start", chat_type="group")
    bot.message("hello", chat_type="supergroup")
    bot.update({"channel_post": {"chat": {"id": -100, "type": "channel"}, "text": "x"}})
    bot.update({"edited_message": {"chat": {"id": USER, "type": "private"}, "text": "/start"}})
    bot.update(
        {
            "my_chat_member": {
                "chat": {"id": -500, "type": "group"},
                "from": {"id": USER},
                "new_chat_member": {"status": "kicked"},
            }
        }
    )
    assert other.fake.calls == []
    with Session(other.engine) as session:
        assert session.get(BotContactRow, USER) is None
        assert len(session.exec(select(TelegramUpdateRow)).all()) == 5

    # An error while handling is logged and still answered with 200.
    def boom(*_args: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(telegram_api, "_process", boom)
    bot.message("/start")
    resp = bot.client.post("/telegram/webhook", content=b"not json", headers=SECRET)
    assert (resp.status_code, resp.json()) == (200, {})


@pytest.mark.spec("REQ-030-2")
@pytest.mark.spec("DT-030-1")
def test_start_welcome_language_and_button() -> None:
    w = World()
    bot = Bot(w, CLOCK_TODAY="2027-07-04")
    bot.message("/start n-ZGVtbw", sender={"language_code": "ru-RU"})  # argument ignored
    (call,) = w.fake.sent()
    assert call.payload["chat_id"] == USER
    # ru has keys only: falls back to uz (REQ-030-14); demo footer while CLOCK_TODAY is set.
    assert call.payload["text"].split("\n") == [
        translate("uz", "start.welcome"),
        "Namoyish sanasi: 2027-07-04",
    ]
    (button,) = call.payload["reply_markup"]["inline_keyboard"][0]
    assert button == {"text": translate("uz", "button.open_app"), "web_app": {"url": MINIAPP_URL}}
    with Session(w.engine) as session:
        contact = get_contact(session, USER)
    assert contact is not None
    assert (contact.dm_status, contact.lang_hint) == ("allowed", "ru")

    w.profiles[USER] = profile("ko")  # the profile language wins over lang_hint
    bot.message("/start")
    assert w.fake.sent()[-1].payload["text"].startswith(translate("ko", "start.welcome"))


@pytest.mark.spec("REQ-030-4")
def test_help_reply_once_a_minute() -> None:
    w = World()
    bot = Bot(w)
    bot.message("salom")
    bot.message("yana")  # within 60 s: no second reply
    bot.message(None, photo=[{"file_id": "x"}])  # no text: no reply
    assert len(w.fake.sent()) == 1
    assert w.fake.sent()[0].payload["text"] == translate("uz", "help.only_alerts")
    w.clock.set(REAL_NOW + dt.timedelta(seconds=61))
    bot.message("/help")
    assert len(w.fake.sent()) == 2
    assert _status(w) == "not_allowed"  # a help reply does not allow DMs


@pytest.mark.spec("REQ-030-3")
@pytest.mark.spec("DT-030-2")
@pytest.mark.spec("DT-030-3")
@pytest.mark.spec("DT-030-4")
def test_member_updates_and_write_access_without_reply() -> None:
    w = World()
    bot = Bot(w)
    bot.member("kicked")
    assert _status(w) == "blocked"
    bot.member("member")
    assert _status(w) == "allowed"
    bot.member("kicked")
    bot.message(None, write_access_allowed={"web_app_name": "app"})
    assert _status(w) == "allowed"
    assert w.fake.calls == []


@pytest.mark.spec("AC-030-3")
@pytest.mark.spec("DT-030-15")
@pytest.mark.spec("DT-030-21")
def test_block_then_restart_catch_up() -> None:
    for unblock in ("start", "write_access"):
        w = World()
        w.profiles[USER] = profile("ko")
        n = w.add(notice_info("demo:p"))
        with Session(w.engine) as session:
            apply_dm_event(session, USER, "start", REAL_NOW - dt.timedelta(days=1))
            session.commit()
        bot = Bot(w)

        # 08:00 pipeline: Telegram answers 403.
        w.fake.queue("sendMessage", error(403, "Forbidden: bot was blocked by the user"))
        assert counts(w.run([intent(USER, notice=n)], run_id="pipeline")) == {"blocked": 1}
        (row,) = list_sent_alerts(Session(w.engine))
        assert row.status == "blocked"
        assert _status(w) == "blocked"

        # 09:00 remind: no Telegram call.
        w.clock.set(REAL_NOW + dt.timedelta(hours=1))
        assert counts(w.run([intent(USER, notice=n)], run_id="remind-1")) == {"skipped_no_dm": 1}
        assert len(w.fake.calls) == 1
        assert list_sent_alerts(Session(w.engine))[0].status == "blocked"

        # D unblocks with /start (welcome once) or by allowing writes (no reply).
        w.clock.set(REAL_NOW + dt.timedelta(hours=2))
        if unblock == "start":
            bot.message("/start")
            assert len(w.fake.calls) == 2
            assert w.fake.calls[-1].payload["text"].startswith(translate("ko", "start.welcome"))
        else:
            bot.message(None, write_access_allowed={"from_request": True})
            assert len(w.fake.calls) == 1
        assert _status(w) == "allowed"

        # remind again, same business date: the same row is sent (DT-030-15).
        before = len(w.fake.calls)
        assert counts(w.run([intent(USER, notice=n)], run_id="remind-2")) == {"sent": 1}
        assert len(w.fake.calls) == before + 1
        assert "demo:p" in w.fake.calls[-1].payload["reply_markup"]["inline_keyboard"][0][0][
            "web_app"
        ]["url"].replace("%3A", ":")
        (row,) = list_sent_alerts(Session(w.engine))
        assert (row.status, row.attempts) == ("sent", 2)


def _tma(user: dict[str, Any]) -> str:
    fields = {"auth_date": str(int(REAL_NOW.timestamp())), "user": json.dumps(user)}
    fields["hash"] = sign_init_data(fields, BOT_TOKEN)
    return "tma " + urlencode(fields)


@pytest.mark.spec("REQ-030-7")
@pytest.mark.spec("REQ-030-8")
@pytest.mark.spec("DT-030-5")
@pytest.mark.spec("DT-030-6")
def test_me_notify() -> None:
    w = World()
    bot = Bot(w)
    mock = {"Authorization": f"mock {USER}"}
    assert bot.client.get("/me/notify", headers=mock).json() == {
        "dm_status": "not_allowed",
        "dm_allowed": None,
        "notifier_mode": "dm",
    }
    assert bot.client.get("/me/notify").status_code == 401

    # initData without allows_write_to_pm changes nothing.
    plain = {"Authorization": _tma({"id": USER})}
    assert bot.client.get("/me/notify", headers=plain).json()["dm_status"] == "not_allowed"

    # DT-030-5: allows_write_to_pm=true lifts not_allowed.
    writes = {"Authorization": _tma({"id": USER, "allows_write_to_pm": True})}
    body = bot.client.get("/me/notify", headers=writes).json()
    assert (body["dm_status"], body["dm_allowed"]) == ("allowed", True)

    # DT-030-6: but never a block.
    bot.member("kicked")
    body = bot.client.get("/me/notify", headers=writes).json()
    assert (body["dm_status"], body["dm_allowed"]) == ("blocked", False)
