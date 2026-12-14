"""Claim, send and record alert intents (spec 030 REQ-030-9·11~13, §3.2 ⓐ~ⓔ).

``pipeline`` notify (010/T-13) and ``remind`` both call :func:`dispatch` (or
:func:`notify_intents` from a job). For every mode it:

1. orders intents (REQ-030-13) and drops intents whose notice is no longer sendable
   (REQ-030-11, ``notice_not_sendable``);
2. lets the ``Notifier`` plan deliveries;
3. claims each intent's ``sent_alerts`` row (DT-030-10~16) and, for channel posts, the
   ``post_key`` (§3.2);
4. sends only deliveries with at least one claimed intent and records the result on the
   claimed rows only (DT-030-20~26);
5. returns a ``NotifyReport`` counted per user intent and logs it.
"""

from __future__ import annotations

import datetime as dt
import logging
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from sqlalchemy import Engine
from sqlmodel import Session

from app.core.clock import BusinessDate, RealClock
from app.core.locks import JobContext
from app.notify.claim import (
    ALERTS,
    POSTS,
    Claim,
    finish_reused,
    record_result,
    release_claim,
    report_column,
)
from app.notify.claim import claim as claim_key
from app.notify.notifier import (
    Delivery,
    DeliveryResult,
    Notifier,
    NotifierConfig,
    TelegramBotApi,
    build_notifier,
)
from app.notify.render import (
    NoticeInfo,
    NoticeReader,
    ProfileReader,
    RenderContext,
    is_sendable,
)
from app.notify.store import apply_dm_event, get_dm_status, get_lang_hint
from app.schemas.eligibility import AlertIntent
from app.schemas.notify import DmStatus, NotifyReport

__all__ = [
    "REPORT_COLUMNS",
    "dedupe_key",
    "order_intents",
    "make_render_context",
    "dispatch",
    "NotifyDeps",
    "notify_intents",
]

logger = logging.getLogger("app.notify")

REPORT_COLUMNS = (
    "sent",
    "unknown",
    "failed",
    "blocked",
    "skipped_duplicate",
    "skipped_no_dm",
    "skipped_failed",
    "skipped_channel_unmapped",
    "notice_not_sendable",
    "reused_channel_post",
)


def dedupe_key(intent: AlertIntent) -> str:
    """030 §3.3 ``dedupe_key``."""
    if intent.kind == "expiry_90d":
        return f"e:{intent.user_id}:{intent.expiry_earliest.isoformat()}"  # type: ignore[union-attr]
    deadline = intent.deadline.isoformat() if intent.deadline else "-"
    return (
        f"n:{intent.user_id}:{intent.notice_id}:{intent.kind}:{deadline}:"
        f"{intent.business_date.isoformat()}"
    )


def order_intents(intents: Iterable[AlertIntent]) -> list[AlertIntent]:
    """REQ-030-13: per user, notice alerts by ``deadline`` (``null`` last), then expiry."""
    return sorted(
        intents,
        key=lambda i: (
            i.user_id,
            i.kind == "expiry_90d",
            i.deadline is None,
            i.deadline or dt.date.min,
            i.notice_id or "",
        ),
    )


def make_render_context(
    engine: Engine,
    business: BusinessDate,
    *,
    notices: NoticeReader,
    profiles: ProfileReader,
) -> RenderContext:
    """A ``RenderContext`` whose ``lang_hint`` comes from ``bot_contacts``."""

    def lang_hint(user_id: int):  # noqa: ANN202 - Lang | None
        with Session(engine) as session:
            return get_lang_hint(session, user_id)

    return RenderContext(
        business_date=business.today,
        clock_source=business.clock_source,
        notices=notices,
        profiles=profiles,
        lang_hints=lang_hint,
    )


class _Run:
    def __init__(
        self,
        engine: Engine,
        notifier: Notifier,
        ctx: RenderContext,
        real_clock: RealClock,
    ) -> None:
        self.engine = engine
        self.notifier = notifier
        self.ctx = ctx
        self.real_clock = real_clock
        self.counts = dict.fromkeys(REPORT_COLUMNS, 0)

    def count(self, column: str, n: int = 1) -> None:
        self.counts[column] += n

    def recipient_status(self, intent: AlertIntent) -> DmStatus:
        if self.notifier.mode != "dm":
            return "allowed"  # channel and log recipients are always allowed (§2.2)
        with Session(self.engine) as session:
            return get_dm_status(session, intent.user_id)

    def claim_intent(self, intent: AlertIntent, delivery: Delivery) -> Claim:
        return claim_key(
            self.engine,
            ALERTS,
            dedupe_key(intent),
            recipient_status=self.recipient_status(intent),
            now=self.real_clock.now(),
            values={
                "user_id": intent.user_id,
                "kind": intent.kind,
                "notice_id": intent.notice_id,
                "deadline": intent.deadline,
                "previous_deadline": intent.previous_deadline,
                "expiry_earliest": intent.expiry_earliest,
                "business_date": self.ctx.business_date,
                "channel": self.notifier.mode,
                "recipient": delivery.recipient,
                "lang": delivery.lang,
            },
        )

    def send(self, delivery: Delivery) -> DeliveryResult:
        try:
            return self.notifier.deliver(delivery)
        except Exception as exc:  # unexpected: it may have gone out, never resend
            logger.error("notify_deliver_error error=%s", type(exc).__name__)
            return DeliveryResult("unknown", self.real_clock.now(), error_code="internal_error")

    def record(self, keys: list[str], result: DeliveryResult) -> None:
        record_result(
            self.engine,
            ALERTS,
            keys,
            outcome=result.outcome,
            sent_at=result.sent_at,
            telegram_message_id=result.telegram_message_id,
            error_code=result.error_code,
        )
        self.count(report_column(result.outcome), len(keys))

    def handle(self, delivery: Delivery) -> None:
        if delivery.skip == "channel_unmapped":
            self.count("skipped_channel_unmapped", len(delivery.intents))
            return
        claimed: list[tuple[AlertIntent, Claim]] = []
        for intent in delivery.intents:
            got = self.claim_intent(intent, delivery)
            if got.claimed:
                claimed.append((intent, got))
            else:
                self.count(report_column(got.kind))
        if not claimed:
            return  # nothing claimed: no send (REQ-030-9)
        keys = [c.key for _, c in claimed]
        if delivery.post_key is None:
            result = self.send(delivery)
            self.record(keys, result)
            if result.outcome == "blocked" and self.notifier.mode == "dm":
                with Session(self.engine) as session:  # DT-030-7
                    for intent, _ in claimed:
                        apply_dm_event(
                            session, intent.user_id, "send_forbidden", self.real_clock.now()
                        )
                    session.commit()
            return
        self.handle_post(delivery, keys)

    def handle_post(self, delivery: Delivery, keys: list[str]) -> None:
        """030 §3.2 ⓐ~ⓔ: claim the channel post, then close this run's user rows."""
        assert delivery.post_key is not None and delivery.chat_id is not None
        post = claim_key(
            self.engine,
            POSTS,
            delivery.post_key,
            recipient_status="allowed",
            now=self.real_clock.now(),
            values={"chat_id": delivery.chat_id, "business_date": self.ctx.business_date},
        )
        if post.claimed:  # ⓐ
            result = self.send(delivery)
            record_result(
                self.engine,
                POSTS,
                [post.key],
                outcome=result.outcome,
                sent_at=result.sent_at,
                telegram_message_id=result.telegram_message_id,
                error_code=result.error_code,
            )
            self.record(keys, result)
            return
        now = self.real_clock.now()
        if post.kind == "duplicate_sent":  # ⓑ
            finish_reused(
                self.engine,
                keys,
                outcome="sent",
                now=now,
                telegram_message_id=post.telegram_message_id,
            )
            self.count("sent", len(keys))
            self.count("reused_channel_post", len(keys))
        elif post.kind in ("duplicate_unknown", "became_unknown"):  # ⓒ
            finish_reused(self.engine, keys, outcome="unknown", now=now)
            self.count("unknown", len(keys))
            self.count("reused_channel_post", len(keys))
        elif post.kind == "duplicate_pending":  # ⓓ
            release_claim(self.engine, keys)
            self.count("skipped_duplicate", len(keys))
        else:  # ⓔ skipped_failed (DT-030-16)
            finish_reused(
                self.engine,
                keys,
                outcome="failed_permanent",
                now=now,
                error_code=post.error_code,
            )
            self.count("skipped_failed", len(keys))


def dispatch(
    intents: Iterable[AlertIntent],
    *,
    engine: Engine,
    notifier: Notifier,
    ctx: RenderContext,
    real_clock: RealClock,
    run_id: str,
) -> NotifyReport:
    """Send ``intents`` through ``notifier`` with claiming and recording (REQ-030-9)."""
    cache: dict[str, NoticeInfo | None] = {}

    def notice(notice_id: str) -> NoticeInfo | None:
        if notice_id not in cache:
            cache[notice_id] = ctx.notices(notice_id)  # re-read right before sending
        return cache[notice_id]

    run = _Run(engine, notifier, replace(ctx, notices=notice), real_clock)
    sendable: list[AlertIntent] = []
    for intent in order_intents(intents):
        if intent.notice_id is not None and not is_sendable(notice(intent.notice_id)):
            run.count("notice_not_sendable")  # REQ-030-11: no claim, no send
            continue
        sendable.append(intent)
    for delivery in notifier.plan(sendable, run.ctx):
        run.handle(delivery)
    report = NotifyReport(
        run_id=run_id,
        business_date=ctx.business_date,
        notifier_mode=notifier.mode,
        **run.counts,
    )
    logger.info("notify_report %s", report.model_dump_json())
    return report


@dataclass(frozen=True)
class NotifyDeps:
    """What a job needs to notify: settings, the Bot API and the 010/020 readers."""

    config: NotifierConfig
    api: TelegramBotApi | None
    notices: NoticeReader
    profiles: ProfileReader
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic

    def notifier(self, real_clock: RealClock) -> Notifier:
        return build_notifier(
            self.config,
            api=self.api,
            real_clock=real_clock,
            sleep=self.sleep,
            monotonic=self.monotonic,
        )


def notify_intents(
    job: JobContext, intents: Iterable[AlertIntent], deps: NotifyDeps
) -> NotifyReport:
    """Entry point for ``pipeline`` notify and ``remind`` (REQ-030-9·12)."""
    ctx = make_render_context(
        job.engine, job.business, notices=deps.notices, profiles=deps.profiles
    )
    return dispatch(
        intents,
        engine=job.engine,
        notifier=deps.notifier(job.real_clock),
        ctx=ctx,
        real_clock=job.real_clock,
        run_id=job.run_id,
    )
