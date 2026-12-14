"""``GET /config`` (spec 000 §3.3·3.4, REQ-000-5·6).

The mini app takes "today" from here, never from the browser clock (REQ-000-6).
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import Business
from app.core.clock import BusinessDate
from app.schemas.common import LANGUAGES, ConfigResponse

router = APIRouter(tags=["system"])


def config_response(business: BusinessDate) -> ConfigResponse:
    """``ConfigResponse`` for a resolved business date (``demo_mode`` follows the source)."""
    return ConfigResponse(
        today=business.today,
        clock_source=business.clock_source,
        demo_mode=business.demo_mode,
        languages=list(LANGUAGES),
    )


@router.get("/config", response_model=ConfigResponse)
def get_config(business: Business) -> ConfigResponse:
    return config_response(business)
