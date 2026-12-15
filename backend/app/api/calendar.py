"""Deadline calendar API (spec 030 REQ-030-19~21, DT-030-40~46, §3.1 ``calendar_url``).

* ``GET /notices/{id}/calendar.ics?lang=``: no auth, no user data in the file.
* ``POST /me/notices/{id}/calendar/send``: the same file through the bot's ``sendDocument``
  when the mini app cannot use ``downloadFile``. Not an alert: no ``SentAlert`` row. The
  rules live in ``app.notify.calendar_service``, shared with the 060 confirmation button.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Header, Query
from fastapi.responses import Response

from app.api.deps import ApiError, AppServices, CurrentUser, Services
from app.api.telegram import (
    NotifyApiServices,
    NotifyServices,
    apply_init_data_write_access,
)
from app.notify.calendar_service import (
    CALENDAR_RESEND_WINDOW,
    CalendarError,
    CalendarErrorCode,
    CalendarService,
    require_calendar_notice,
)
from app.notify.ics import build_ics, ics_filename
from app.schemas.common import LANGUAGES, ErrorResponse, Lang
from app.schemas.eligibility import Phase
from app.schemas.notify import CalendarSendResult

__all__ = ["CALENDAR_RESEND_WINDOW", "router", "build_calendar_url", "make_calendar_service"]

router = APIRouter(tags=["calendar"])

_STATUS: dict[CalendarErrorCode, int] = {
    "notice_not_found": 404,  # DT-030-40·43
    "calendar_unavailable": 404,  # DT-030-41·43
    "write_access_required": 409,  # DT-030-44·46
    "calendar_send_too_often": 429,  # DT-030-45
    "telegram_send_failed": 502,  # DT-030-46
}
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


def _api_error(exc: CalendarError) -> ApiError:
    return ApiError(_STATUS[exc.code], exc.code)


def make_calendar_service(services: AppServices, notify: NotifyApiServices) -> CalendarService:
    """The calendar service over this process's state.

    The 60 s window lives in ``notify``, so every caller in the process (this route and the
    060 ``callback_query`` handler) shares one window.
    """
    return CalendarService(
        engine=services.engine,
        bot_api=notify.bot_api,
        notices=notify.notices,
        profiles=notify.profiles,
        real_clock=services.real_clock,
        business=lambda: services.business_clock().resolve(),
        sent_at=notify.calendar_sent,
        lock=notify.lock,
    )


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
    try:
        notice = require_calendar_notice(notify.notices, notice_id)
    except CalendarError as exc:
        raise _api_error(exc) from None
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
    authorization: Annotated[str | None, Header()] = None,
) -> CalendarSendResult:
    """REQ-030-21, DT-030-43~46. No profile needed."""
    apply_init_data_write_access(services, user, authorization)
    try:
        return make_calendar_service(services, notify).send(user.id, notice_id)
    except CalendarError as exc:
        raise _api_error(exc) from None
