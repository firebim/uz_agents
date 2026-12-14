"""Deadline calendar API (spec 030 REQ-030-19~21, DT-030-40~46, §3.1 ``calendar_url``).

* ``GET /notices/{id}/calendar.ics?lang=``: no auth, no user data in the file.
* ``POST /me/notices/{id}/calendar/send``: the same file through the bot's ``sendDocument``
  when the mini app cannot use ``downloadFile``. Not an alert: no ``SentAlert`` row.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Header, Query
from fastapi.responses import Response
from sqlmodel import Session

from app.api.deps import ApiError, Business, CurrentUser, Services
from app.api.telegram import (
    NotifyApiServices,
    NotifyServices,
    apply_init_data_write_access,
    user_lang,
)
from app.notify.dm import send_dm_document
from app.notify.ics import build_ics, check_calendar, ics_filename
from app.notify.render import NoticeInfo, render_plain
from app.notify.store import apply_dm_event, get_dm_status
from app.schemas.common import LANGUAGES, ErrorResponse, Lang
from app.schemas.eligibility import Phase
from app.schemas.notify import CalendarSendResult

__all__ = ["CALENDAR_RESEND_WINDOW", "router", "build_calendar_url"]

CALENDAR_RESEND_WINDOW = dt.timedelta(seconds=60)
"""DT-030-45: a successful send for the same (user, notice) within this is 429 (030 Q9)."""

router = APIRouter(tags=["calendar"])

_ERRORS = {code: {"model": ErrorResponse} for code in (404, 409, 429, 502)}


def build_calendar_url(
    api_base_url: str,
    notice_id: str,
    *,
    lang: Lang,
    deadline: dt.date | None,
    phase: Phase,
) -> str | None:
    """``NoticeDetail.calendar_url`` (030 §3.1): ``null`` without a deadline or when closed."""
    if deadline is None or phase == "closed":
        return None
    base = api_base_url.rstrip("/")
    return f"{base}/notices/{quote(notice_id, safe='')}/calendar.ics?lang={lang}"


def _check(notify: NotifyApiServices, notice_id: str) -> NoticeInfo:
    notice = notify.notices(notice_id)
    status = check_calendar(notice)
    if status != "ok" or notice is None:
        raise ApiError(404, status)  # DT-030-40·41 (and DT-030-43)
    return notice


@router.get(
    "/notices/{notice_id}/calendar.ics",
    response_class=Response,
    responses={200: {"content": {"text/calendar": {}}}, 404: {"model": ErrorResponse}},
)
def get_calendar_ics(
    notice_id: str,
    services: Services,
    notify: NotifyServices,
    lang: Annotated[str | None, Query()] = None,
) -> Response:
    """REQ-030-19, DT-030-40~42. Unknown or missing ``lang`` = ``uz``."""
    notice = _check(notify, notice_id)
    chosen: Lang = lang if lang in LANGUAGES else "uz"  # type: ignore[assignment]
    body = build_ics(notice, chosen, dtstamp=services.real_clock.now())
    return Response(
        content=body,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{ics_filename(notice_id)}"'},
    )


@router.post(
    "/me/notices/{notice_id}/calendar/send",
    response_model=CalendarSendResult,
    responses=_ERRORS,
)
def send_calendar(
    notice_id: str,
    services: Services,
    notify: NotifyServices,
    user: CurrentUser,
    business: Business,
    authorization: Annotated[str | None, Header()] = None,
) -> CalendarSendResult:
    """REQ-030-21, DT-030-43~46. No profile needed."""
    apply_init_data_write_access(services, user, authorization)
    notice = _check(notify, notice_id)  # DT-030-43
    with Session(services.engine) as session:
        status = get_dm_status(session, user.id)
    if status != "allowed":
        raise ApiError(409, "write_access_required")  # DT-030-44
    key = (user.id, notice_id)
    now = services.real_clock.now()
    with notify.lock:
        last = notify.calendar_sent.get(key)
    if last is not None and now - last < CALENDAR_RESEND_WINDOW:
        raise ApiError(429, "calendar_send_too_often")  # DT-030-45
    lang = user_lang(services, notify, user.id)
    result = send_dm_document(
        notify.bot_api,
        user.id,
        filename=ics_filename(notice_id),
        content=build_ics(notice, lang, dtstamp=now),
        caption=render_plain("calendar.caption", lang, business),
    )
    if result.outcome == "sent":  # DT-030-46
        with notify.lock:
            notify.calendar_sent[key] = services.real_clock.now()
        return CalendarSendResult(sent=True)
    if result.outcome == "blocked":
        with Session(services.engine) as session:  # DT-030-7
            apply_dm_event(session, user.id, "send_forbidden", services.real_clock.now())
            session.commit()
        raise ApiError(409, "write_access_required")
    raise ApiError(502, "telegram_send_failed")
