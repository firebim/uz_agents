"""Combining condition results into a status (020 DT-020-35~41, REQ-020-8).

Within a group one ``pass`` is enough (OR); every group must pass (AND).
"""

from __future__ import annotations

from collections.abc import Sequence

from app.schemas.eligibility import ConditionOutcome, ConditionResult, EligibilityStatus

__all__ = ["group_outcomes", "combine"]


def group_outcomes(results: Sequence[ConditionResult]) -> dict[int, ConditionOutcome]:
    """Outcome per group: any ``pass`` -> pass, all ``fail`` -> fail, otherwise unknown."""
    by_group: dict[int, list[ConditionOutcome]] = {}
    for r in results:
        by_group.setdefault(r.group, []).append(r.result)
    outcomes: dict[int, ConditionOutcome] = {}
    for group, values in by_group.items():
        if "pass" in values:
            outcomes[group] = "pass"
        elif all(v == "fail" for v in values):
            outcomes[group] = "fail"
        else:
            outcomes[group] = "unknown"
    return outcomes


def _codes(results: Sequence[ConditionResult], groups: set[int]) -> list[str]:
    codes: list[str] = []
    for r in sorted(results, key=lambda r: (r.group, r.condition_id)):
        if r.group in groups and r.result != "pass" and r.code and r.code not in codes:
            codes.append(r.code)
    return codes


def combine(
    results: Sequence[ConditionResult], *, selected: bool
) -> tuple[EligibilityStatus, list[str]]:
    """Status and reason codes. ``codes`` are unique, in (group, condition_id) order."""
    if selected:
        return "not_eligible", ["already_selected"]
    if not results:
        return "eligible", ["no_conditions"]
    outcomes = group_outcomes(results)
    failed = {g for g, o in outcomes.items() if o == "fail"}
    if failed:
        return "not_eligible", _codes(results, failed)
    unknown = {g for g, o in outcomes.items() if o == "unknown"}
    if unknown:
        return "needs_check", _codes(results, unknown)
    return "eligible", []
