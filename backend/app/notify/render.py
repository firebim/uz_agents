"""Message rendering (spec 030 REQ-030-14~17, DT-030-30~34, §3.2 buttons).

A notice alert is built from blocks, in this order, skipping empty ones (REQ-030-15):
source mark -> headline -> notice title -> status line -> date lines -> original link ->
no-brokerage footer -> demo-clock footer. Every outside value is HTML-escaped and the text
is kept within 4096 characters by shortening only the notice title (REQ-030-17).
"""

from __future__ import annotations

import base64
import datetime as dt
import html
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import quote

from app.core.clock import BusinessDate
from app.core.source_label import source_label
from app.notify.templates import translate
from app.rules.expiry import expiry_window
from app.schemas.common import ClockSource, Lang, SourceKind
from app.schemas.eligibility import AlertIntent, ProfileInput
from app.schemas.notice import NoticeKind, Verification

__all__ = [
    "MAX_MESSAGE_LENGTH",
    "NoticeInfo",
    "NoticeReader",
    "ProfileReader",
    "RenderContext",
    "Button",
    "CallbackButton",
    "OutgoingMessage",
    "escape",
    "telegram_length",
    "d_label",
    "is_sendable",
    "miniapp_notice_url",
    "startapp_param",
    "miniapp_link_url",
    "expiry_month_of",
    "demo_footer",
    "render_notice_alert",
    "render_expiry_alert",
    "render_channel_expiry",
    "render_plain",
]

MAX_MESSAGE_LENGTH = 4096
"""Telegram ``sendMessage`` text limit (REQ-030-17)."""

ELLIPSIS = "…"


@dataclass(frozen=True)
class NoticeInfo:
    """The current version of a notice as 030 needs it (from 010).

    ``titles`` are 010's summary titles by language; :meth:`title` falls back to
    ``html_title`` (REQ-030-15). ``version`` is the effective version number (``SEQUENCE``).
    """

    id: str
    version: int
    kind: NoticeKind | None
    verification: Verification
    source_kind: SourceKind
    source_url: str | None
    snapshot_at: dt.datetime | None
    open_on: dt.date | None
    deadline: dt.date | None
    html_title: str
    titles: Mapping[str, str] = field(default_factory=dict)

    def title(self, lang: Lang) -> str:
        return self.titles.get(lang) or self.html_title


NoticeReader = Callable[[str], NoticeInfo | None]
"""Reads a notice's current version by id (``None`` if there is none)."""

ProfileReader = Callable[[int], ProfileInput | None]
"""Reads a user's stored profile (``None`` if there is none)."""


@dataclass(frozen=True)
class RenderContext:
    """What rendering needs for one run (030 §3.2)."""

    business_date: dt.date
    clock_source: ClockSource
    notices: NoticeReader
    profiles: ProfileReader
    lang_hints: Callable[[int], Lang | None] = lambda _user_id: None


@dataclass(frozen=True)
class Button:
    """One inline keyboard button: ``web_app`` (DM) or ``url`` (channel)."""

    kind: Literal["web_app", "url"]
    text: str
    url: str

    def reply_markup(self) -> dict[str, object]:
        if self.kind == "web_app":
            button: dict[str, object] = {"text": self.text, "web_app": {"url": self.url}}
        else:
            button = {"text": self.text, "url": self.url}
        return {"inline_keyboard": [[button]]}


@dataclass(frozen=True)
class CallbackButton:
    """An inline button that sends ``data`` back to the bot as a ``callback_query`` (060)."""

    text: str
    data: str


@dataclass(frozen=True)
class OutgoingMessage:
    """A rendered ``sendMessage`` (``parse_mode=HTML``, link previews off).

    ``button`` is the one link button of a 030 message. ``callbacks`` are the confirmation
    buttons of a 060 answer, one per row. No message has both.
    """

    text: str
    button: Button | None = None
    callbacks: tuple[CallbackButton, ...] = ()

    def payload(self, chat_id: int) -> dict[str, object]:
        body: dict[str, object] = {
            "chat_id": chat_id,
            "text": self.text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if self.button is not None:
            body["reply_markup"] = self.button.reply_markup()
        elif self.callbacks:
            rows = [[{"text": b.text, "callback_data": b.data}] for b in self.callbacks]
            body["reply_markup"] = {"inline_keyboard": rows}
        return body


def escape(text: str) -> str:
    """HTML-escape an outside value for ``parse_mode=HTML`` (REQ-030-17)."""
    return html.escape(text, quote=False)


def telegram_length(text: str) -> int:
    """Length as Telegram counts it (UTF-16 code units). Markup counted too: conservative."""
    return len(text.encode("utf-16-le")) // 2


def d_label(days: int) -> str:
    """``D-n``; ``D-day`` when 0 (030 §2.2 '문구 블록')."""
    return "D-day" if days == 0 else f"D-{days}"


def is_sendable(notice: NoticeInfo | None) -> bool:
    """REQ-030-11: opportunity, verified, has an original URL, snapshot has ``snapshot_at``."""
    return (
        notice is not None
        and notice.kind == "opportunity"
        and notice.verification == "passed"
        and bool(notice.source_url)
        and (notice.source_kind != "snapshot" or notice.snapshot_at is not None)
    )


def _with_query(base: str, query: str) -> str:
    return f"{base}{'&' if '?' in base else '?'}{query}"


def miniapp_notice_url(miniapp_url: str, notice_id: str) -> str:
    """DM ``web_app`` button URL: ``{MINIAPP_URL}?notice={url-encoded id}`` (030 §3.1)."""
    return _with_query(miniapp_url, f"notice={quote(notice_id, safe='')}")


def startapp_param(notice_id: str) -> str:
    """``n-{base64url(id) without padding}``: only ``[A-Za-z0-9_-]`` (030 §3.1)."""
    encoded = base64.urlsafe_b64encode(notice_id.encode("utf-8")).decode("ascii")
    return f"n-{encoded.rstrip('=')}"


def miniapp_link_url(link: str, notice_id: str) -> str:
    """Channel ``url`` button: ``{TELEGRAM_MINIAPP_LINK}?startapp=n-…`` (030 §3.2)."""
    return _with_query(link, f"startapp={startapp_param(notice_id)}")


def expiry_month_of(profile: ProfileInput) -> str:
    """The user's expiry month ``YYYY-MM`` (020 §1.1)."""
    return expiry_window(profile).expiry_month


def demo_footer(clock_source: ClockSource, business_date: dt.date, lang: Lang) -> str | None:
    """REQ-030-16: ``footer.demo_clock`` while ``clock_source`` is not ``system``."""
    if clock_source == "system":
        return None
    return escape(translate(lang, "footer.demo_clock", date=business_date.isoformat()))


def _line(lang: Lang, key: str, **params: object) -> str:
    return escape(translate(lang, key, **params))


def _fit(blocks: list[str | None], title: str | None) -> str:
    """Join blocks with the title (``None`` slot) and shorten the title to fit 4096."""

    def build(t: str | None) -> str:
        parts: list[str] = []
        for block in blocks:
            if block is None:
                if t:
                    parts.append(f"<b>{escape(t)}</b>")
            elif block:
                parts.append(block)
        return "\n".join(parts)

    text = build(title)
    if telegram_length(text) <= MAX_MESSAGE_LENGTH or not title:
        return text
    lo, hi = 0, len(title) - 1  # largest n with build(title[:n] + "…") fitting
    best = None
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = build(title[:mid].rstrip() + ELLIPSIS)
        if telegram_length(candidate) <= MAX_MESSAGE_LENGTH:
            best, lo = candidate, mid + 1
        else:
            hi = mid - 1
    return best if best is not None else build(ELLIPSIS)


def _date_lines(intent: AlertIntent, notice: NoticeInfo, lang: Lang, today: dt.date) -> list[str]:
    """DT-030-30~33 date lines (dates as ``YYYY-MM-DD``, REQ-030-17)."""
    deadline = intent.deadline
    left = intent.days_left
    if left is None and deadline is not None:
        left = (deadline - today).days

    def deadline_line() -> str:
        if deadline is None:
            return _line(lang, "line.deadline_unknown")
        return _line(lang, "line.deadline", deadline=deadline.isoformat(), d=d_label(left or 0))

    if intent.kind == "new_notice":  # DT-030-30
        lines = []
        if notice.open_on is not None and notice.open_on > today:
            lines.append(_line(lang, "line.opens_on", open_on=notice.open_on.isoformat()))
        return [*lines, deadline_line()]
    if intent.kind in ("deadline_d7", "deadline_d2"):  # DT-030-31·32
        return [deadline_line()]
    if intent.kind == "deadline_changed":  # DT-030-33
        none = translate(lang, "word.none")
        prev = intent.previous_deadline.isoformat() if intent.previous_deadline else none
        new = deadline.isoformat() if deadline else none
        return [_line(lang, "line.deadline_changed", previous=prev, deadline=new)]
    raise ValueError(f"not a notice alert: {intent.kind}")


def render_notice_alert(
    intent: AlertIntent,
    notice: NoticeInfo,
    lang: Lang,
    ctx: RenderContext,
    *,
    personal: bool = True,
    intro: str | None = None,
) -> str:
    """DM (``personal``: with the status line) or channel (``intro``, no status) text."""
    label = source_label(
        notice.source_kind, source_url=notice.source_url or "", snapshot_at=notice.snapshot_at
    )
    status = None
    if personal and intent.status in ("eligible", "needs_check"):
        status = _line(lang, f"status.{intent.status}")
    blocks: list[str | None] = [
        escape(label.mark) if label.mark else "",
        escape(intro) if intro else "",
        _line(lang, f"alert.{intent.kind}"),
        None,  # notice title
        status or "",
        *_date_lines(intent, notice, lang, ctx.business_date),
        _line(lang, "line.source", url=label.link),
        _line(lang, "footer.no_brokerage"),
        demo_footer(ctx.clock_source, ctx.business_date, lang) or "",
    ]
    return _fit(blocks, notice.title(lang))


def render_expiry_alert(
    intent: AlertIntent, profile: ProfileInput | None, lang: Lang, ctx: RenderContext
) -> str:
    """DT-030-34 for a DM: exact expiry date if entered, else the ``YYYY-MM`` of earliest."""
    earliest = intent.expiry_earliest
    assert earliest is not None  # AlertIntent guarantees it for expiry_90d
    if profile is not None and profile.expiry_date_exact is not None:
        expiry = profile.expiry_date_exact.isoformat()
    else:
        expiry = f"{earliest.year:04d}-{earliest.month:02d}"
    days = (earliest - ctx.business_date).days
    blocks: list[str | None] = [
        _line(lang, "alert.expiry_90d"),
        _line(lang, "line.expiry", expiry=expiry, days=days),
        _line(lang, "footer.no_brokerage"),
        demo_footer(ctx.clock_source, ctx.business_date, lang) or "",
    ]
    return _fit(blocks, None)


def render_channel_expiry(month: str, lang: Lang, ctx: RenderContext) -> str:
    """Channel ``expiry_90d``: only ``channel.expiry_intro``, no personal values (§3.2)."""
    blocks: list[str | None] = [
        _line(lang, "channel.expiry_intro", month=month),
        _line(lang, "footer.no_brokerage"),
        demo_footer(ctx.clock_source, ctx.business_date, lang) or "",
    ]
    return _fit(blocks, None)


def render_plain(key: str, lang: Lang, business: BusinessDate | None) -> str:
    """A one-line bot message (``start.welcome``, ``help.only_alerts``, captions)."""
    blocks: list[str | None] = [_line(lang, key)]
    if business is not None:
        blocks.append(demo_footer(business.clock_source, business.today, lang) or "")
    return _fit(blocks, None)
