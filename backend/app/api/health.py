"""``GET /health`` (spec 000 REQ-000-12·13).

Runs a real DB query (``SELECT 1`` and an ``app_settings`` read) so the cron ping also keeps
Supabase awake. A DB error or a query slower than 5 seconds gives 503 ``degraded``.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.api.deps import Services
from app.core.clock import BusinessClock
from app.core.db import check_db
from app.schemas.common import HealthResponse

router = APIRouter(tags=["system"])
logger = logging.getLogger("app.health")


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse, "description": "DB error or timeout"}},
)
async def health(services: Services) -> JSONResponse:
    version = services.settings.version
    try:
        clock_date = await asyncio.wait_for(
            run_in_threadpool(check_db, services.engine),
            timeout=services.health_timeout_seconds,
        )
    except Exception as exc:  # DB down, timeout, anything: report degraded (REQ-000-13)
        logger.warning("health_db_error error=%s", type(exc).__name__)
        body = HealthResponse(
            status="degraded", db="error", business_date=None, clock_source=None, version=version
        )
        return JSONResponse(status_code=503, content=body.model_dump(mode="json"))

    business = BusinessClock(
        services.real_clock,
        env_today=services.settings.clock_today,
        db_clock_date=lambda: clock_date,
    ).resolve()
    body = HealthResponse(
        status="ok",
        db="ok",
        business_date=business.today,
        clock_source=business.clock_source,
        version=version,
    )
    return JSONResponse(status_code=200, content=body.model_dump(mode="json"))
