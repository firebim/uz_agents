"""``LogNotifier``: writes messages to the log instead of sending (spec 030 §3.2).

Development and tests only; refused with ``APP_ENV=production`` (REQ-030-22). Each intent is
recorded like DT-030-20 (``sent``, ``telegram_message_id=null``).
"""

from __future__ import annotations

import logging

from app.core.clock import RealClock
from app.notify.dm import user_lang
from app.notify.notifier import Delivery, DeliveryResult, NotifierConfig
from app.notify.render import (
    OutgoingMessage,
    RenderContext,
    render_expiry_alert,
    render_notice_alert,
)
from app.schemas.eligibility import AlertIntent
from app.schemas.notify import NotifierMode

__all__ = ["LogNotifier"]

logger = logging.getLogger("app.notify.log")


class LogNotifier:
    """``NOTIFIER_MODE=log``: one delivery per intent to ``log``."""

    mode: NotifierMode = "log"

    def __init__(self, config: NotifierConfig, *, real_clock: RealClock) -> None:
        self._config = config
        self._real_clock = real_clock
        self.delivered: list[Delivery] = []

    def plan(self, intents: list[AlertIntent], ctx: RenderContext) -> list[Delivery]:
        deliveries: list[Delivery] = []
        for intent in intents:
            lang = user_lang(ctx, intent.user_id)
            if intent.kind == "expiry_90d":
                text = render_expiry_alert(intent, ctx.profiles(intent.user_id), lang, ctx)
            else:
                notice = ctx.notices(intent.notice_id or "")
                if notice is None:
                    continue
                text = render_notice_alert(intent, notice, lang, ctx, personal=True)
            deliveries.append(
                Delivery(
                    recipient="log",
                    chat_id=None,
                    intents=(intent,),
                    lang=lang,
                    message=OutgoingMessage(text),
                )
            )
        return deliveries

    def deliver(self, delivery: Delivery) -> DeliveryResult:
        assert delivery.message is not None
        self.delivered.append(delivery)
        intent = delivery.intents[0]
        logger.info(
            "log_notifier kind=%s notice=%s lang=%s\n%s",
            intent.kind,
            intent.notice_id,
            delivery.lang,
            delivery.message.text,
        )
        return DeliveryResult("sent", self._real_clock.now(), None)
