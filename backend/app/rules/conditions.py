"""Evaluation of one condition (020 DT-020-10~34·63·64·66, REQ-020-8·9).

A value known only as a range ``[lo, hi]`` is compared with a threshold ``T``:

- "value >= T": ``lo >= T`` pass, ``hi < T`` fail, otherwise unknown.
- "value <= T": ``hi <= T`` pass, ``lo > T`` fail, otherwise unknown.

Every bound is inclusive. This module never reads the business date (REQ-020-2).
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import ValidationError

from app.rules.expiry import ExpiryWindow, add_months, expiry_window
from app.schemas.eligibility import ConditionOutcome, ConditionResult, OnList, ProfileInput
from app.schemas.notice import (
    CONDITION_PARAMS,
    BirthYearRangeParams,
    Condition,
    ExpiringWithinMonthsParams,
    IndustryParams,
    MinScoreParams,
    ValidityAfterParams,
)

__all__ = [
    "NEAR_EXPIRY_DEFAULT_MONTHS",
    "evaluate_condition",
    "parse_params",
    "is_inferred",
]

NEAR_EXPIRY_DEFAULT_MONTHS = 6
"""Default window of ``expiring_within_months`` when ``months`` is null (020 §2.2, Q4)."""


def parse_params(condition: Condition) -> Any | None:
    """Validated params model, or ``None`` if the type or params are unsupported."""
    model = CONDITION_PARAMS.get(condition.type)
    if model is None:
        return None
    try:
        return model.model_validate(condition.params)
    except (ValidationError, TypeError, ValueError):
        return None


def is_inferred(condition: Condition) -> bool:
    """True when 020 filled in the anchor date or months (020 §1.1 ``inferred``)."""
    params = parse_params(condition)
    if isinstance(params, ValidityAfterParams):
        return params.anchor_date is None
    if isinstance(params, ExpiringWithinMonthsParams):
        return params.anchor_date is None or params.months is None
    return False


def _range(lo: dt.date, hi: dt.date) -> str:
    return lo.isoformat() if lo == hi else f"{lo.isoformat()}~{hi.isoformat()}"


def _result(
    condition: Condition,
    outcome: ConditionOutcome,
    *,
    code: str | None = None,
    threshold: str | None = None,
    user_value: str | None = None,
    inferred: bool = False,
    type_override: str | None = None,
) -> ConditionResult:
    if outcome == "pass":
        code = threshold = user_value = None
    return ConditionResult(
        condition_id=condition.id,
        type=type_override or condition.type,  # type: ignore[arg-type]
        group=condition.group,
        result=outcome,
        code=code,
        threshold=threshold,
        user_value=user_value,
        inferred=inferred,
        evidence_quote=condition.evidence_quote,
    )


def _unsupported(condition: Condition) -> ConditionResult:
    return _result(condition, "unknown", code="unsupported_condition", type_override="other")


def _validity_after(
    condition: Condition, params: ValidityAfterParams, window: ExpiryWindow, published_on: dt.date
) -> ConditionResult:
    inferred = params.anchor_date is None
    anchor = params.anchor_date or published_on
    t = add_months(anchor, params.months)
    detail = {"threshold": t.isoformat(), "user_value": _range(window.earliest, window.latest)}
    if window.earliest >= t:
        return _result(condition, "pass", inferred=inferred)
    if window.latest < t:
        return _result(condition, "fail", code="validity_too_short", inferred=inferred, **detail)
    return _result(
        condition, "unknown", code="validity_boundary_month", inferred=inferred, **detail
    )


def _expiring_within(
    condition: Condition,
    params: ExpiringWithinMonthsParams,
    window: ExpiryWindow,
    published_on: dt.date,
) -> ConditionResult:
    inferred = params.anchor_date is None or params.months is None
    anchor = params.anchor_date or published_on
    months = params.months if params.months is not None else NEAR_EXPIRY_DEFAULT_MONTHS
    t = add_months(anchor, months)
    detail = {
        "threshold": f"{anchor.isoformat()}~{t.isoformat()}",
        "user_value": _range(window.earliest, window.latest),
        "inferred": inferred,
    }
    lo, hi = window.earliest, window.latest
    if lo >= anchor and hi <= t:
        return _result(condition, "pass", inferred=inferred)
    if hi < anchor:
        return _result(condition, "fail", code="already_expired", **detail)
    if lo > t:
        return _result(condition, "fail", code="expiry_not_near", **detail)
    return _result(condition, "unknown", code="expiry_window_boundary_month", **detail)


def _birth_year_range(
    condition: Condition, params: BirthYearRangeParams, birth_year: int | None
) -> ConditionResult:
    born_from, born_to = params.born_from, params.born_to
    threshold = (
        f"{born_from.isoformat() if born_from else ''}~{born_to.isoformat() if born_to else ''}"
    )
    if birth_year is None:
        return _result(condition, "unknown", code="birth_year_missing", threshold=threshold)
    lo, hi = dt.date(birth_year, 1, 1), dt.date(birth_year, 12, 31)
    detail = {"threshold": threshold, "user_value": str(birth_year)}
    if (born_from is not None and hi < born_from) or (born_to is not None and lo > born_to):
        return _result(condition, "fail", code="birth_out_of_range", **detail)
    if (born_from is None or lo >= born_from) and (born_to is None or hi <= born_to):
        return _result(condition, "pass")
    return _result(condition, "unknown", code="birth_boundary_year", **detail)


def _min_score(condition: Condition, params: MinScoreParams, score: int | None) -> ConditionResult:
    threshold = str(params.min_score)
    if score is None:
        return _result(condition, "unknown", code="score_missing", threshold=threshold)
    if score >= params.min_score:
        return _result(condition, "pass")
    return _result(
        condition, "fail", code="score_below_min", threshold=threshold, user_value=str(score)
    )


def _industry(condition: Condition, params: IndustryParams, industry: str) -> ConditionResult:
    if industry in params.industries:
        return _result(condition, "pass")
    return _result(
        condition,
        "fail",
        code="industry_mismatch",
        threshold=",".join(params.industries),
        user_value=industry,
    )


def _on_list(condition: Condition, on_list: OnList | None) -> ConditionResult:
    if on_list == "yes":
        return _result(condition, "pass")
    if on_list == "no":
        return _result(condition, "fail", code="on_list_no", user_value="no")
    return _result(condition, "unknown", code="on_list_unknown")


def _registration_pending(condition: Condition, profile: ProfileInput) -> ConditionResult:
    if profile.registered_ym:
        return _result(
            condition, "fail", code="already_registered", user_value=profile.registered_ym
        )
    return _result(condition, "pass")


def evaluate_condition(
    condition: Condition,
    profile: ProfileInput,
    *,
    published_on: dt.date,
    on_list: OnList | None,
    window: ExpiryWindow | None = None,
) -> ConditionResult:
    """Evaluate one condition without the on_list override (DT-020-33 is in ``evaluate``)."""
    params = parse_params(condition)
    if params is None or condition.type == "other":
        return _unsupported(condition)
    window = window or expiry_window(profile)
    match condition.type:
        case "validity_after":
            return _validity_after(condition, params, window, published_on)
        case "expiring_within_months":
            return _expiring_within(condition, params, window, published_on)
        case "birth_year_range":
            return _birth_year_range(condition, params, profile.birth_year)
        case "min_score":
            return _min_score(condition, params, profile.eps_topik_score)
        case "industry":
            return _industry(condition, params, profile.industry)
        case "on_list":
            return _on_list(condition, on_list)
        case "registration_pending":
            return _registration_pending(condition, profile)
    return _unsupported(condition)
