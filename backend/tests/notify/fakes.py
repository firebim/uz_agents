"""Fakes and builders shared by the 030 tests.

Telegram is a fake HTTP server behind ``httpx.MockTransport``; no real Bot API call is ever
made. ``RealClock`` is a ``FixedRealClock``.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy import Engine

from app.api import calendar as calendar_api
from app.api import telegram as telegram_api
from app.core.clock import BusinessDate, FixedRealClock
from app.core.db import make_engine
from app.core.settings import load_settings
from app.main import create_app
from app.notify.dispatch import dispatch, make_render_context
from app.notify.notifier import NotifierConfig, TelegramBotApi, build_notifier
from app.notify.render import NoticeInfo, RenderContext
from app.notify.store import create_notify_tables
from app.schemas.eligibility import AlertIntent, ProfileInput
from app.schemas.notify import NotifyReport

D = dt.date.fromisoformat
BOT_TOKEN = "1234567890:TEST-bot-token-not-a-real-one"
WEBHOOK_SECRET = "test-webhook-secret-value"
MINIAPP_URL = "https://app.example.pages.dev"
MINIAPP_LINK = "https://t.me/uz_agents_bot/app"
REAL_NOW = dt.datetime(2027, 7, 4, 3, 0, tzinfo=dt.UTC)  # 08:00 in Tashkent
DEMO_DAY = BusinessDate(D("2027-07-04"), "admin")
DEADLINE = D("2027-07-14")
OPEN_ON = D("2027-07-04")

ENV = {
    "DATABASE_URL": "sqlite://",
    "TELEGRAM_BOT_TOKEN": BOT_TOKEN,
    "TELEGRAM_WEBHOOK_SECRET": WEBHOOK_SECRET,
    "LLM_BASE_URL": "http://llm.test",
    "LLM_API_KEY": "test-llm-key-value",
    "LLM_MODEL": "qwen-test",
    "ADMIN_TOKEN": "test-admin-token-value",
    "APP_ENV": "development",
    "CORS_ORIGINS": "https://app.example.pages.dev",
    "MINIAPP_URL": MINIAPP_URL,
    "API_BASE_URL": "https://api.example.test",
    "ALLOW_MOCK_AUTH": "true",
}


# --- Fake Telegram -----------------------------------------------------------------------

Reply = tuple[int, dict[str, Any]] | type[Exception]


@dataclass
class Call:
    method: str
    payload: dict[str, Any]
    raw: bytes


@dataclass
class FakeTelegram:
    """Records every Bot API call and answers from a per-method script (default ``ok``)."""

    script: dict[str, list[Reply]] = field(default_factory=dict)
    calls: list[Call] = field(default_factory=list)
    on_call: Callable[[Call], None] | None = None
    next_message_id: int = 100

    def queue(self, method: str, *replies: Reply) -> None:
        self.script.setdefault(method, []).extend(replies)

    def handler(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        raw = request.read()
        try:
            payload = json.loads(raw) if raw else {}
        except ValueError:
            payload = {}  # multipart (sendDocument)
        call = Call(method, payload, raw)
        self.calls.append(call)
        if self.on_call is not None:
            self.on_call(call)
        replies = self.script.get(method)
        reply: Reply = replies.pop(0) if replies else (200, {})
        if isinstance(reply, type):
            raise reply("fake transport error", request=request)  # type: ignore[call-arg]
        status, body = reply
        if status == 200 and not body:
            self.next_message_id += 1
            body = {"ok": True, "result": {"message_id": self.next_message_id}}
        return httpx.Response(status, json=body)

    def methods(self) -> list[str]:
        return [c.method for c in self.calls]

    def sent(self, method: str = "sendMessage") -> list[Call]:
        return [c for c in self.calls if c.method == method]


def error(status: int, description: str = "error", retry_after: Any = None) -> Reply:
    body: dict[str, Any] = {"ok": False, "error_code": status, "description": description}
    if retry_after is not None:
        body["parameters"] = {"retry_after": retry_after}
    return (status, body)


def bot_api(fake: FakeTelegram, clock: FixedRealClock) -> TelegramBotApi:
    return TelegramBotApi(BOT_TOKEN, real_clock=clock, transport=httpx.MockTransport(fake.handler))


# --- Builders ----------------------------------------------------------------------------


def engine() -> Engine:
    eng = make_engine("sqlite://")
    create_notify_tables(eng)
    return eng


def notice_info(
    id_: str = "demo:welding-2027",
    *,
    source_kind: str = "demo_fixture",
    snapshot_at: dt.datetime | None = None,
    deadline: dt.date | None = DEADLINE,
    open_on: dt.date | None = OPEN_ON,
    title: str = "Payvandchilar uchun EPS tanlovi",
    titles: dict[str, str] | None = None,
    kind: str | None = "opportunity",
    verification: str = "passed",
    source_url: str | None = None,
    version: int = 1,
) -> NoticeInfo:
    return NoticeInfo(
        id=id_,
        version=version,
        kind=kind,  # type: ignore[arg-type]
        verification=verification,  # type: ignore[arg-type]
        source_kind=source_kind,  # type: ignore[arg-type]
        source_url=source_url if source_url is not None else f"https://gov.uz/news/{id_}",
        snapshot_at=snapshot_at,
        open_on=open_on,
        deadline=deadline,
        html_title=title,
        titles=titles or {},
    )


def intent(
    user_id: int = 7001,
    *,
    kind: str = "new_notice",
    notice: NoticeInfo | None = None,
    deadline: dt.date | None | str = "notice",
    previous_deadline: dt.date | None = None,
    status: str | None = "eligible",
    today: dt.date = DEMO_DAY.today,
    expiry_earliest: dt.date | None = None,
) -> AlertIntent:
    if kind == "expiry_90d":
        return AlertIntent(
            user_id=user_id,
            kind="expiry_90d",
            notice_id=None,
            deadline=None,
            previous_deadline=None,
            days_left=None,
            status=None,
            codes=[],
            business_date=today,
            source_kind=None,
            source_url=None,
            snapshot_at=None,
            expiry_earliest=expiry_earliest or D("2027-10-01"),
        )
    n = notice or notice_info()
    dl = n.deadline if deadline == "notice" else deadline
    return AlertIntent(
        user_id=user_id,
        kind=kind,  # type: ignore[arg-type]
        notice_id=n.id,
        deadline=dl,  # type: ignore[arg-type]
        previous_deadline=previous_deadline,
        days_left=None if dl is None else (dl - today).days,  # type: ignore[operator]
        status=status,  # type: ignore[arg-type]
        codes=[],
        business_date=today,
        source_kind=n.source_kind,
        source_url=n.source_url,
        snapshot_at=n.snapshot_at,
        expiry_earliest=None,
    )


def profile(lang: str | None = "ko", registered_ym: str = "2025-02", **extra: Any) -> ProfileInput:
    """``registered_ym`` 2025-02 -> expiry month 2027-02 (24 months)."""
    return ProfileInput.model_validate(
        {"registered_ym": registered_ym, "industry": "manufacturing", "lang": lang, **extra}
    )


@dataclass
class World:
    """Notices and profiles visible to 030, plus the DB, clock and fake Telegram."""

    engine: Engine = field(default_factory=engine)
    clock: FixedRealClock = field(default_factory=lambda: FixedRealClock(REAL_NOW))
    fake: FakeTelegram = field(default_factory=FakeTelegram)
    notices: dict[str, NoticeInfo] = field(default_factory=dict)
    profiles: dict[int, ProfileInput] = field(default_factory=dict)
    sleeps: list[float] = field(default_factory=list)

    def add(self, n: NoticeInfo) -> NoticeInfo:
        self.notices[n.id] = n
        return n

    def ctx(self, business: BusinessDate = DEMO_DAY) -> RenderContext:
        return make_render_context(
            self.engine, business, notices=self.notices.get, profiles=self.profiles.get
        )

    def config(self, mode: str = "dm", channel_map: dict[str, int] | None = None):
        return NotifierConfig(
            mode=mode,  # type: ignore[arg-type]
            miniapp_url=MINIAPP_URL,
            channel_map=channel_map or {},
            miniapp_link=MINIAPP_LINK,
        )

    def run(
        self,
        intents: list[AlertIntent],
        *,
        mode: str = "dm",
        channel_map: dict[str, int] | None = None,
        business: BusinessDate = DEMO_DAY,
        run_id: str = "run-1",
    ) -> NotifyReport:
        notifier = build_notifier(
            self.config(mode, channel_map),
            api=bot_api(self.fake, self.clock),
            real_clock=self.clock,
            sleep=self.sleeps.append,
            monotonic=lambda: 0.0,
        )
        return dispatch(
            intents,
            engine=self.engine,
            notifier=notifier,
            ctx=self.ctx(business),
            real_clock=self.clock,
            run_id=run_id,
        )

    def app(self, **env: str) -> FastAPI:
        settings = load_settings("api", {**ENV, **env})
        app = create_app(settings, engine=self.engine, real_clock=self.clock, jobs={})
        telegram_api.configure_notify_api(
            app,
            notices=self.notices.get,
            profiles=self.profiles.get,
            bot_api=bot_api(self.fake, self.clock),
        )
        app.include_router(telegram_api.router)
        app.include_router(calendar_api.router)
        return app


def counts(report: NotifyReport) -> dict[str, int]:
    """Non-zero report columns."""
    data = report.model_dump(exclude={"run_id", "business_date", "notifier_mode"})
    return {k: v for k, v in data.items() if v}
