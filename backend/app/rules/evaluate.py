"""Eligibility of one user for one notice (020 REQ-020-2·3·8, DT-020-33·64).

``evaluate`` is a function of profile, notice, conditions and self report only.
``evaluated_on`` is copied into the result for the record and never used in a rule.
"""

from __future__ import annotations

import datetime as dt

from app.rules.combine import combine
from app.rules.conditions import evaluate_condition, parse_params
from app.rules.expiry import expiry_window
from app.rules.input_hash import RULES_VERSION, compute_input_hash
from app.schemas.eligibility import ConditionResult, Eligibility, OnList, ProfileInput
from app.schemas.notice import NoticeForRules

__all__ = [
    "RULES_VERSION",
    "is_target",
    "has_on_list_condition",
    "evaluate_conditions",
    "passed_by_list",
    "evaluate",
]


def is_target(notice: NoticeForRules) -> bool:
    """Only verified opportunities are evaluated or alerted (REQ-020-3)."""
    return notice.kind == "opportunity" and notice.verification == "passed"


def has_on_list_condition(notice: NoticeForRules) -> bool:
    """True when the notice has a usable ``on_list`` condition.

    An ``on_list`` condition with broken params is ``other`` (REQ-020-9), so it neither
    turns on the list override (DT-020-33) nor accepts a self report (REQ-020-6).
    """
    return any(c.type == "on_list" and parse_params(c) is not None for c in notice.conditions)


def evaluate_conditions(
    profile: ProfileInput, notice: NoticeForRules, on_list: OnList | None
) -> list[ConditionResult]:
    """All condition results in (group, condition_id) order, with the on_list override.

    DT-020-33: when the notice has an ``on_list`` condition and the user reports ``yes``,
    inferred conditions pass. DT-020-64: without an ``on_list`` condition a leftover ``yes``
    changes nothing.
    """
    window = expiry_window(profile)
    list_wins = on_list == "yes" and has_on_list_condition(notice)
    results: list[ConditionResult] = []
    for condition in sorted(notice.conditions, key=lambda c: (c.group, c.id)):
        result = evaluate_condition(
            condition,
            profile,
            published_on=notice.published_on,
            on_list=on_list,
            window=window,
        )
        if list_wins and result.result != "pass" and result.inferred:
            result = result.model_copy(
                update={"result": "pass", "code": None, "threshold": None, "user_value": None}
            )
        results.append(result)
    return results


def passed_by_list(
    profile: ProfileInput, notice: NoticeForRules, on_list: OnList | None
) -> frozenset[str]:
    """Ids of the conditions that pass only through DT-020-33. A pass carries no reason, so
    without this a card would say that the user's own date meets them."""
    if on_list != "yes":
        return frozenset()
    results = evaluate_conditions(profile, notice, on_list)
    alone = evaluate_conditions(profile, notice, None)
    return frozenset(
        result.condition_id
        for result, own in zip(results, alone, strict=True)
        if result.inferred and result.result == "pass" and own.result != "pass"
    )


def evaluate(
    profile: ProfileInput,
    notice: NoticeForRules,
    on_list: OnList | None,
    *,
    evaluated_on: dt.date,
) -> Eligibility:
    results = evaluate_conditions(profile, notice, on_list)
    status, codes = combine(results, selected=profile.selected)
    return Eligibility(
        status=status,
        codes=codes,
        conditions=results,
        rules_version=RULES_VERSION,
        evaluated_on=evaluated_on,
        input_hash=compute_input_hash(profile, notice, on_list),
    )
