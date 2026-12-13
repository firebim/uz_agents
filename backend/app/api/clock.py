"""``PUT /admin/clock`` (spec 000 REQ-000-4, §3.4).

Sets or clears ``app_settings.clock_date``. The API and the job CLI read it on their next
request or run (DT-000-8~10).
"""

from __future__ import annotations

import datetime as dt
import json
import re

from fastapi import APIRouter, Request
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool

from app.api.config import config_response
from app.api.deps import AdminUser, ApiError, AppServices, Services
from app.core.db import write_clock_date
from app.schemas.common import ClockSetRequest, ConfigResponse, ErrorResponse

router = APIRouter(tags=["admin"])

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _invalid() -> ApiError:
    return ApiError(422, "invalid_request", "error.invalid_input")


@router.put(
    "/admin/clock",
    response_model=ConfigResponse,
    responses={403: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
async def put_clock(
    body: ClockSetRequest, request: Request, services: Services, _admin: AdminUser
) -> ConfigResponse:
    # Only strict ``YYYY-MM-DD`` or null: no timestamps, datetimes or numbers.
    try:
        raw = json.loads(await request.body())
    except ValueError:
        raise _invalid() from None
    value = raw.get("date") if isinstance(raw, dict) else None
    if value is not None and not (isinstance(value, str) and _ISO_DATE.match(value)):
        raise _invalid()

    return await run_in_threadpool(_save, services, body.date)


def _save(services: AppServices, value: dt.date | None) -> ConfigResponse:
    with Session(services.engine) as session:
        write_clock_date(session, value)
        session.commit()
    return config_response(services.business_clock().resolve())
