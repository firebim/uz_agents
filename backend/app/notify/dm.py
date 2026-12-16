"""``TelegramDM``: one alert = one private message (spec 030 §3.2, default mode).

Also the other private-chat sends of 030, so the bot token stays inside ``app.notify``
(REQ-000-29): webhook replies (REQ-030-2·4) and the calendar ``sendDocument`` (REQ-030-21).
"""

from __future__ import annotations

import time
from collections.abc import Callable

from app.notify.notifier import (
    Delivery,
    DeliveryResult,
    NotifierConfig,
    RateLimiter,
    TelegramBotApi,
    send_with_policy,
)
from app.notify.render import (
    Button,
    OutgoingMessage,
    RenderContext,
    miniapp_notice_url,
    render_expiry_alert,
    render_notice_alert,
)
from app.notify.templates import resolve_lang, translate
from app.schemas.common import Lang
from app.schemas.eligibility import AlertIntent
from app.schemas.notify import NotifierMode

__all__ = ["TelegramDM", "user_lang", "send_dm_message", "send_dm_document"]


def user_lang(ctx: RenderContext, user_id: int) -> Lang:
    """REQ-030-14 language for one user."""
    profile = ctx.profiles(user_id)
    return resolve_lang(profile.lang if profile else None, ctx.lang_hints(user_id))


class TelegramDM:
    """``NOTIFIER_MODE=dm``: ``sendMessage`` to ``dm:{user_id}`` with a ``web_app`` button."""

    mode: NotifierMode = "dm"

    def __init__(
        self,
        config: NotifierConfig,
        *,
        api: TelegramBotApi,
        limiter: RateLimiter,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config
        self._api = api
        self._limiter = limiter
        self._sleep = sleep

    def plan(self, intents: list[AlertIntent], ctx: RenderContext) -> list[Delivery]:
        deliveries: list[Delivery] = []
        for intent in intents:
            lang = user_lang(ctx, intent.user_id)
            if intent.kind == "expiry_90d":
                text = render_expiry_alert(intent, ctx.profiles(intent.user_id), lang, ctx)
                button = Button(
                    "web_app", translate(lang, "button.open_app"), self._config.miniapp_url
                )
            else:
                assert intent.notice_id is not None
                notice = ctx.notices(intent.notice_id)
                if notice is None:  # the dispatcher drops unsendable notices first
                    continue
                text = render_notice_alert(intent, notice, lang, ctx, personal=True)
                button = Button(
                    "web_app",
                    translate(lang, "button.open_notice"),
                    miniapp_notice_url(self._config.miniapp_url, intent.notice_id),
                )
            deliveries.append(
                Delivery(
                    recipient=f"dm:{intent.user_id}",
                    chat_id=intent.user_id,
                    intents=(intent,),
                    lang=lang,
                    message=OutgoingMessage(text, button),
                )
            )
        return deliveries

    def deliver(self, delivery: Delivery) -> DeliveryResult:
        assert delivery.chat_id is not None and delivery.message is not None
        self._limiter.wait(delivery.chat_id)
        return send_with_policy(
            self._api,
            "sendMessage",
            delivery.message.payload(delivery.chat_id),
            to_channel=False,
            sleep=self._sleep,
        )


def _no_wait(_seconds: float) -> None:
    pass


def send_dm_message(
    api: TelegramBotApi,
    chat_id: int,
    message: OutgoingMessage,
    *,
    sleep: Callable[[float], None] = _no_wait,
) -> DeliveryResult:
    """One private message outside a run. No wait before the 429 retry, because a webhook
    reply runs inside a request. A background sender passes a real ``sleep``."""
    return send_with_policy(
        api, "sendMessage", message.payload(chat_id), to_channel=False, sleep=sleep
    )


def send_dm_document(
    api: TelegramBotApi,
    chat_id: int,
    *,
    filename: str,
    content: bytes,
    caption: str,
    mime: str = "text/calendar",
) -> DeliveryResult:
    """``sendDocument`` as a multipart upload (REQ-030-21). No retry wait (API request)."""
    return send_with_policy(
        api,
        "sendDocument",
        {"chat_id": str(chat_id), "caption": caption, "parse_mode": "HTML"},
        to_channel=False,
        sleep=lambda _s: None,
        files={"document": (filename, content, mime)},
    )
