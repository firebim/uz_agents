"""The one path that sends a deadline calendar to a user (030 §3.1, DT-030-43~46).

``POST /me/notices/{id}/calendar/send`` and the 060 ``propose_calendar`` confirmation button
both call :meth:`CalendarService.send`, so the write-access check, the 60 second window, the
``blocked`` transition and ``sendDocument`` cannot drift apart. The service knows nothing
about HTTP: it raises :class:`CalendarError` with a reason code and each caller maps it.

``user_id`` always comes from the server (verified initData, or the signed callback's
sender), never from a request body or an LLM argument (constitution 11).
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable, MutableMapping
from typing import Literal

from sqlalchemy import Engine
from sqlmodel import Session

from app.core.clock import BusinessDate, RealClock
from app.notify.dm import send_dm_document
from app.notify.ics import build_ics, check_calendar, ics_filename
from app.notify.notifier import TelegramBotApi
from app.notify.render import NoticeInfo, NoticeReader, ProfileReader, render_plain
from app.notify.store import apply_dm_event, get_dm_status, get_lang_hint
from app.notify.templates import resolve_lang
from app.schemas.common import Lang
from app.schemas.notify import CalendarSendResult

__all__ = [
    "CALENDAR_RESEND_WINDOW",
    "CalendarErrorCode",
    "CalendarError",
    "CalendarService",
    "require_calendar_notice",
]

CALENDAR_RESEND_WINDOW = dt.timedelta(seconds=60)
"""DT-030-45: a second send within this of a successful one for the same (user, notice)
is refused (030 Q9)."""

CalendarErrorCode = Literal[
    "notice_not_found",
    "calendar_unavailable",
    "write_access_required",
    "calendar_send_too_often",
    "telegram_send_failed",
]


class CalendarError(Exception):
    """The calendar was not sent. ``code`` is the API reason code (030 §2.2)."""

    def __init__(self, code: CalendarErrorCode) -> None:
        super().__init__(code)
        self.code: CalendarErrorCode = code


def require_calendar_notice(notices: NoticeReader, notice_id: str) -> NoticeInfo:
    """The notice if it can have a calendar file, else ``CalendarError`` (DT-030-40·41)."""
    notice = notices(notice_id)
    status = check_calendar(notice)
    if status != "ok":
        raise CalendarError(status)
    assert notice is not None  # check_calendar answered "ok"
    return notice


class CalendarService:
    """Sends the ``.ics`` of one notice to one user's private chat.

    ``sent_at`` (last success per (user, notice)) and ``lock`` belong to the process and are
    passed in, so instances are cheap and all share the same window. A send that is under way
    counts as well: a double press, or the button and the mini app at the same moment, gives
    one file.
    """

    def __init__(
        self,
        *,
        engine: Engine,
        bot_api: TelegramBotApi,
        notices: NoticeReader,
        profiles: ProfileReader,
        real_clock: RealClock,
        business: Callable[[], BusinessDate],
        sent_at: MutableMapping[tuple[int, str], dt.datetime],
        lock: threading.Lock,
    ) -> None:
        self._engine = engine
        self._bot_api = bot_api
        self._notices = notices
        self._profiles = profiles
        self._real_clock = real_clock
        self._business = business
        self._sent_at = sent_at
        self._lock = lock

    def send(self, user_id: int, notice_id: str) -> CalendarSendResult:
        """Check in DT-030-43~46 order, then one ``sendDocument``. Not an alert: no
        ``SentAlert`` row (REQ-030-21)."""
        notice = require_calendar_notice(self._notices, notice_id)  # DT-030-43
        with Session(self._engine) as session:
            status = get_dm_status(session, user_id)
        if status != "allowed":
            raise CalendarError("write_access_required")  # DT-030-44
        key = (user_id, notice_id)
        now = self._real_clock.now()
        with self._lock:  # checked and taken in one step, so two presses cannot both pass
            last = self._sent_at.get(key)
            if last is not None and now - last < CALENDAR_RESEND_WINDOW:
                raise CalendarError("calendar_send_too_often")  # DT-030-45
            self._sent_at[key] = now
        sent = False
        try:
            result = self._deliver(user_id, notice, now)
            sent = result.sent
        finally:
            with self._lock:
                if sent:
                    self._sent_at[key] = self._real_clock.now()
                elif last is None:  # only a successful send counts (030 §2.2)
                    self._sent_at.pop(key, None)
                else:
                    self._sent_at[key] = last
        return result

    def _deliver(self, user_id: int, notice: NoticeInfo, now: dt.datetime) -> CalendarSendResult:
        """One ``sendDocument`` and its outcome (DT-030-46)."""
        lang = self._lang(user_id)
        result = send_dm_document(
            self._bot_api,
            user_id,
            filename=ics_filename(notice.id),
            content=build_ics(notice, lang, dtstamp=now),
            caption=render_plain("calendar.caption", lang, self._business()),
        )
        if result.outcome == "sent":
            return CalendarSendResult(sent=True)
        if result.outcome == "blocked":
            with Session(self._engine) as session:  # DT-030-7
                apply_dm_event(session, user_id, "send_forbidden", self._real_clock.now())
                session.commit()
            raise CalendarError("write_access_required")
        raise CalendarError("telegram_send_failed")

    def _lang(self, user_id: int) -> Lang:
        """REQ-030-14: profile ``lang`` -> ``lang_hint`` -> ``uz``."""
        profile = self._profiles(user_id)
        with Session(self._engine) as session:
            hint = get_lang_hint(session, user_id)
        return resolve_lang(profile.lang if profile else None, hint)
