"""``TelegramChannel``: one post per expiry-month channel (spec 030 §3.2, AC-030-5).

Intents with the same (``notice_id``, ``kind``, ``deadline``, ``previous_deadline``, user's
expiry month) become one post in ``TELEGRAM_CHANNEL_MAP[month]``. Posts are in ``uz``, carry
no status line or personal value, and use a ``url`` button to the mini app link. A month
missing from the map is not sent (``skipped_channel_unmapped``). Which user rows are closed
how (ⓐ~ⓔ) is decided by the dispatcher from the ``post_key`` claim.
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
    expiry_month_of,
    miniapp_link_url,
    render_channel_expiry,
    render_notice_alert,
)
from app.notify.templates import translate
from app.schemas.common import Lang
from app.schemas.eligibility import AlertIntent
from app.schemas.notify import NotifierMode

__all__ = ["CHANNEL_LANG", "TelegramChannel", "post_key"]

CHANNEL_LANG: Lang = "uz"
"""Channel posts are in Uzbek (030 §3.2)."""


def post_key(chat_id: int, intent: AlertIntent, month: str) -> str:
    """030 §3.3 ``post_key``. Expiry posts are keyed by month only, not by date."""
    if intent.kind == "expiry_90d":
        return f"c:{chat_id}:expiry_90d:{month}"
    deadline = intent.deadline.isoformat() if intent.deadline else "-"
    return f"c:{chat_id}:{intent.notice_id}:{intent.kind}:{deadline}"


def _month(intent: AlertIntent, ctx: RenderContext) -> str | None:
    if intent.kind == "expiry_90d":
        earliest = intent.expiry_earliest
        return f"{earliest.year:04d}-{earliest.month:02d}" if earliest else None
    profile = ctx.profiles(intent.user_id)
    return expiry_month_of(profile) if profile is not None else None


class TelegramChannel:
    """``NOTIFIER_MODE=channel``."""

    mode: NotifierMode = "channel"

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
        groups: dict[tuple[object, ...], list[AlertIntent]] = {}
        months: dict[tuple[object, ...], str | None] = {}
        for intent in intents:
            month = _month(intent, ctx)
            key = (intent.notice_id, intent.kind, intent.deadline, intent.previous_deadline, month)
            groups.setdefault(key, []).append(intent)
            months[key] = month
        deliveries: list[Delivery] = []
        for key, members in groups.items():
            month = months[key]
            chat_id = self._config.channel_map.get(month) if month else None
            if chat_id is None:
                deliveries.append(
                    Delivery(
                        recipient="channel:unmapped",
                        chat_id=None,
                        intents=tuple(members),
                        lang=CHANNEL_LANG,
                        message=None,
                        skip="channel_unmapped",
                    )
                )
                continue
            assert month is not None
            message = self._render(members[0], month, ctx)
            if message is None:
                continue
            deliveries.append(
                Delivery(
                    recipient=f"channel:{chat_id}",
                    chat_id=chat_id,
                    intents=tuple(members),
                    lang=CHANNEL_LANG,
                    message=message,
                    post_key=post_key(chat_id, members[0], month),
                )
            )
        return deliveries

    def _render(
        self, intent: AlertIntent, month: str, ctx: RenderContext
    ) -> OutgoingMessage | None:
        lang = CHANNEL_LANG
        link = self._config.miniapp_link
        if intent.kind == "expiry_90d":
            text = render_channel_expiry(month, lang, ctx)
            return OutgoingMessage(text, Button("url", translate(lang, "button.open_app"), link))
        notice = ctx.notices(intent.notice_id or "")
        if notice is None:
            return None
        intro = translate(lang, "channel.intro", month=month)
        text = render_notice_alert(intent, notice, lang, ctx, personal=False, intro=intro)
        url = miniapp_link_url(link, notice.id)
        return OutgoingMessage(text, Button("url", translate(lang, "button.open_notice"), url))

    def deliver(self, delivery: Delivery) -> DeliveryResult:
        assert delivery.chat_id is not None and delivery.message is not None
        self._limiter.wait(delivery.chat_id)
        return send_with_policy(
            self._api,
            "sendMessage",
            delivery.message.payload(delivery.chat_id),
            to_channel=True,
            sleep=self._sleep,
        )
