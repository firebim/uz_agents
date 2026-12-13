"""``GET /opportunities`` and ``PUT /me/notices/{id}/self-report`` (020 §3.1).

The user id comes only from verified initData; ``{id}`` is a notice id, so a user can
never read or write someone else's evaluation or report (020 §4).
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from app.api.profile_store import (
    CurrentUser,
    ProfileStore,
    build_opportunity,
    error_response,
    get_current_user,
    get_profile_store,
    get_today,
    target_notices,
)
from app.rules.evaluate import has_on_list_condition, is_target
from app.schemas.common import ErrorResponse
from app.schemas.eligibility import Opportunity, SelfReportInput

__all__ = ["router", "sort_key"]

router = APIRouter(tags=["opportunities"])

StoreDep = Annotated[ProfileStore, Depends(get_profile_store)]
UserDep = Annotated[CurrentUser, Depends(get_current_user)]
TodayDep = Annotated[dt.date, Depends(get_today)]

_STATUS_ORDER = {"eligible": 0, "needs_check": 1, "not_eligible": 2}
_PHASE_ORDER = {"open": 0, "upcoming": 1, "closed": 2}


def sort_key(opportunity: Opportunity) -> tuple[int, int, int, dt.date, str]:
    """Status, phase, deadline ascending with ``null`` last, notice id (020 §3.1)."""
    notice = opportunity.notice
    return (
        _STATUS_ORDER[opportunity.eligibility.status],
        _PHASE_ORDER[notice.phase],
        1 if notice.deadline is None else 0,
        notice.deadline or dt.date.min,
        notice.id,
    )


@router.get(
    "/opportunities",
    response_model=list[Opportunity],
    responses={409: {"model": ErrorResponse}},
)
def list_opportunities(
    store: StoreDep,
    user: UserDep,
    today: TodayDep,
    include_closed: Annotated[bool, Query()] = False,
) -> list[Opportunity] | JSONResponse:
    profile = store.get_profile(user.user_id)
    if profile is None:
        return error_response(409, "profile_required")  # REQ-020-10
    items = [
        build_opportunity(store, user.user_id, profile, notice, today)
        for notice in target_notices(store)
    ]
    if not include_closed:
        items = [o for o in items if o.notice.phase != "closed"]
    return sorted(items, key=sort_key)


@router.put(
    "/me/notices/{notice_id}/self-report",
    response_model=Opportunity,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def put_self_report(
    notice_id: str,
    body: SelfReportInput,
    store: StoreDep,
    user: UserDep,
    today: TodayDep,
) -> Opportunity | JSONResponse:
    """Save the report and re-evaluate only this notice (REQ-020-6)."""
    profile = store.get_profile(user.user_id)
    if profile is None:
        return error_response(409, "profile_required")  # REQ-020-10
    notice = store.get_notice(notice_id)
    if notice is None or not is_target(notice):
        return error_response(404, "notice_not_found")
    if not has_on_list_condition(notice):
        return error_response(422, "on_list_not_applicable")
    store.set_self_report(user.user_id, notice_id, body.on_list)
    return build_opportunity(store, user.user_id, profile, notice, today)
