"""Bot and notification contracts (spec 030 §3.1, §3.3).

``BotContact``, ``SentAlert``, ``ChannelPost`` and ``TelegramUpdateSeen`` describe the DB
rows (tables ``bot_contacts``, ``sent_alerts``, ``channel_posts``, ``telegram_updates``).
"""

from __future__ import annotations

import datetime as dt
from typing import Literal, Self

from pydantic import Field, model_validator

from app.schemas.common import ContractModel, Lang
from app.schemas.eligibility import AlertKind

__all__ = [
    "DmStatus",
    "NotifierMode",
    "SendStatus",
    "NotifyStatus",
    "BotContact",
    "SentAlert",
    "NotifyReport",
    "ChannelPost",
    "TelegramUpdateSeen",
    "CalendarSendResult",
]

DmStatus = Literal["allowed", "not_allowed", "blocked"]
"""Can the bot message the user first (030 §1.1). No row = ``not_allowed``."""

NotifierMode = Literal["dm", "channel", "log"]
"""``NOTIFIER_MODE`` (030 REQ-030-10)."""

SendStatus = Literal["pending", "sent", "unknown", "failed", "failed_permanent", "blocked"]
"""``SentAlert`` / ``ChannelPost`` status (030 §3.3). Sent records = ``sent``, ``unknown``."""

_DM_ALLOWED: dict[str, bool | None] = {"allowed": True, "blocked": False, "not_allowed": None}


class NotifyStatus(ContractModel):
    """``GET /me/notify`` 200 (030 REQ-030-7)."""

    dm_status: DmStatus
    dm_allowed: bool | None = Field(
        description="allowed -> true, blocked -> false, not_allowed -> null."
    )
    notifier_mode: NotifierMode

    @model_validator(mode="after")
    def _dm_allowed_matches(self) -> Self:
        if self.dm_allowed is not _DM_ALLOWED[self.dm_status]:
            raise ValueError("dm_allowed must follow dm_status (030 REQ-030-7)")
        return self


class BotContact(ContractModel):
    """Row of ``bot_contacts`` (030 §3.3). ``user_id`` = telegram user id = private chat id."""

    user_id: int
    dm_status: DmStatus
    dm_status_at: dt.datetime
    lang_hint: Lang | None
    last_help_at: dt.datetime | None


class SentAlert(ContractModel):
    """Row of ``sent_alerts`` (030 §3.3). ``dedupe_key`` is unique."""

    id: int
    dedupe_key: str
    user_id: int
    kind: AlertKind
    notice_id: str | None
    deadline: dt.date | None
    previous_deadline: dt.date | None
    expiry_earliest: dt.date | None
    business_date: dt.date
    channel: NotifierMode
    recipient: str
    lang: Lang
    status: SendStatus
    attempts: int = Field(ge=0)
    claimed_at: dt.datetime
    sent_at: dt.datetime | None
    telegram_message_id: int | None
    error_code: str | None

    @model_validator(mode="after")
    def _sent_records_have_sent_at(self) -> Self:
        if self.status in ("sent", "unknown") and self.sent_at is None:
            raise ValueError("sent and unknown rows must have sent_at")
        return self


class NotifyReport(ContractModel):
    """Per-run notify counts (030 REQ-030-9), counted per user intent."""

    run_id: str
    business_date: dt.date
    notifier_mode: NotifierMode
    sent: int
    unknown: int
    failed: int
    blocked: int
    skipped_duplicate: int
    skipped_no_dm: int
    skipped_failed: int
    skipped_channel_unmapped: int
    notice_not_sendable: int
    reused_channel_post: int


class ChannelPost(ContractModel):
    """Row of ``channel_posts`` (030 §3.3). ``post_key`` is unique."""

    post_key: str
    chat_id: int
    business_date: dt.date
    status: SendStatus
    attempts: int = Field(ge=0)
    claimed_at: dt.datetime
    sent_at: dt.datetime | None
    telegram_message_id: int | None
    error_code: str | None


class TelegramUpdateSeen(ContractModel):
    """Row of ``telegram_updates`` (030 REQ-030-1)."""

    update_id: int
    received_at: dt.datetime


class CalendarSendResult(ContractModel):
    """``POST /me/notices/{id}/calendar/send`` 200 body ``{"sent": true}`` (030 §3.1)."""

    sent: Literal[True]
