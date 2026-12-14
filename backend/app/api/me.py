"""``GET /me`` and ``PUT /me/profile`` (020 §3.1, REQ-020-4)."""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.api.profile_store import (
    CurrentUser,
    ProfileStore,
    default_lang,
    ensure_eligibility,
    error_response,
    get_current_user,
    get_profile_store,
    get_today,
    target_notices,
)
from app.rules.expiry import ProfileError, expiry_info, validate_profile
from app.schemas.common import ErrorResponse
from app.schemas.eligibility import MeResponse, ProfileInput

__all__ = ["router"]

router = APIRouter(tags=["me"])

StoreDep = Annotated[ProfileStore, Depends(get_profile_store)]
UserDep = Annotated[CurrentUser, Depends(get_current_user)]
TodayDep = Annotated[dt.date, Depends(get_today)]


def _me(profile: ProfileInput | None, today: dt.date) -> MeResponse:
    if profile is None:
        return MeResponse(profile=None, expiry=None)
    return MeResponse(profile=profile, expiry=expiry_info(profile, today))


@router.get("/me", response_model=MeResponse)
def get_me(store: StoreDep, user: UserDep, today: TodayDep) -> MeResponse:
    return _me(store.get_profile(user.user_id), today)


@router.put(
    "/me/profile",
    response_model=MeResponse,
    responses={422: {"model": ErrorResponse}},
)
def put_profile(
    body: ProfileInput, store: StoreDep, user: UserDep, today: TodayDep
) -> MeResponse | JSONResponse:
    """Check (DT-020-1~5·61·62), save, then re-evaluate every target notice.

    ``closed`` notices are included; unchanged rows are skipped by ``input_hash``.
    """
    try:
        validate_profile(body, today)
    except ProfileError as err:
        return error_response(422, err.code)
    stored = store.get_profile(user.user_id)
    lang = body.lang or (stored.lang if stored else None) or default_lang(user.language_code)
    profile = body.model_copy(update={"lang": lang})
    store.save_profile(user.user_id, profile)
    for notice in target_notices(store):
        on_list = store.get_self_report(user.user_id, notice.id)
        ensure_eligibility(store, user.user_id, profile, notice, today, on_list)
    return _me(profile, today)
