"""010 -> 020 contract (010 §3.3 = 020 §3.3): NoticeForRules, Condition, params."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import ValidationError

from app.schemas.eligibility import ConditionResult
from app.schemas.notice import (
    CONDITION_PARAMS,
    CONDITION_TYPES,
    Condition,
    ConditionType,
    NoticeDetail,
    NoticeForRules,
)
from tests.conftest import FIXTURES, load_json

EXPECTED = sorted((FIXTURES / "expected").glob("*.extraction.json"))

# 020 §3.3 NoticeForRules fields, plus what 010 §3.3 adds (version, deadline_may_change,
# conditions).
FIELDS_020 = {
    "id",
    "kind",
    "verification",
    "published_on",
    "open_on",
    "deadline",
    "source_kind",
    "source_url",
    "snapshot_at",
}
FIELDS_010_EXTRA = {"version", "deadline_may_change", "conditions"}
CONDITION_FIELDS = {"id", "notice_id", "type", "group", "params", "evidence_quote"}
EIGHT_TYPES = {
    "validity_after",
    "expiring_within_months",
    "on_list",
    "birth_year_range",
    "min_score",
    "industry",
    "registration_pending",
    "other",
}
# 020 §3.3 params table.
PARAMS_020 = {
    "validity_after": {"anchor_date", "months"},
    "expiring_within_months": {"anchor_date", "months"},
    "on_list": set(),
    "birth_year_range": {"born_from", "born_to"},
    "min_score": {"min_score"},
    "industry": {"industries"},
    "registration_pending": set(),
    "other": set(),
}


@pytest.mark.spec("REQ-010-16")
def test_notice_for_rules_matches_020() -> None:
    assert set(NoticeForRules.model_fields) == FIELDS_020 | FIELDS_010_EXTRA
    assert set(Condition.model_fields) == CONDITION_FIELDS
    assert set(get_args(ConditionType)) == set(CONDITION_TYPES) == EIGHT_TYPES
    assert len(CONDITION_TYPES) == 8
    assert set(CONDITION_PARAMS) == EIGHT_TYPES
    for type_, model in CONDITION_PARAMS.items():
        assert set(model.model_fields) == PARAMS_020[type_], type_
    # 020 ConditionResult and 010 NoticeDetail use the same condition types.
    assert ConditionResult.model_fields["type"].annotation is ConditionType
    assert NoticeDetail.model_fields["conditions"].annotation == list[Condition]


@pytest.mark.spec("REQ-010-16")
@pytest.mark.parametrize("path", EXPECTED, ids=lambda p: p.name.split(".")[0])
def test_expected_rules_input_validates(path: Path) -> None:
    """T-07 expected ``rules_input`` fits the contract, params included."""
    rules_input = load_json(path)["rules_input"]
    notice = NoticeForRules.model_validate(rules_input)
    assert notice.verification == "passed" and notice.kind == "opportunity"
    assert notice.source_kind == "snapshot" and notice.snapshot_at is not None
    for condition in notice.conditions:
        assert condition.notice_id == notice.id
        assert condition.id.startswith("c") and len(condition.id) == 11
        CONDITION_PARAMS[condition.type].model_validate(condition.params)
    # JSON round trip keeps the same values (dates stay ISO strings inside params).
    assert notice.model_dump(mode="json") == rules_input


def _rules_input(**overrides: Any) -> dict[str, Any]:
    data = load_json(EXPECTED[0])["rules_input"]
    data.update(overrides)
    return data


@pytest.mark.spec("REQ-020-15")
@pytest.mark.parametrize(
    ("source_kind", "snapshot_at", "ok"),
    [
        ("snapshot", "2026-12-13T07:44:53Z", True),
        ("snapshot", None, False),
        ("live", None, True),
        ("live", "2026-12-13T07:44:53Z", False),
        ("demo_fixture", None, True),
    ],
)
def test_snapshot_at_iff_snapshot(source_kind: str, snapshot_at: str | None, ok: bool) -> None:
    data = _rules_input(source_kind=source_kind, snapshot_at=snapshot_at)
    if ok:
        NoticeForRules.model_validate(data)
    else:
        with pytest.raises(ValidationError):
            NoticeForRules.model_validate(data)


def test_source_url_must_not_be_empty() -> None:
    with pytest.raises(ValidationError):
        NoticeForRules.model_validate(_rules_input(source_url=""))


@pytest.mark.spec("REQ-020-9")
def test_broken_params_reach_rules_engine() -> None:
    """Condition keeps raw params so 020 can mark broken ones ``unsupported_condition``."""
    data = _rules_input()
    data["conditions"][0]["params"] = {"anchor_date": "not-a-date"}
    notice = NoticeForRules.model_validate(data)
    with pytest.raises(ValidationError):
        CONDITION_PARAMS[notice.conditions[0].type].model_validate(notice.conditions[0].params)


@pytest.mark.spec("REQ-020-9")
@pytest.mark.parametrize(
    ("type_", "params"),
    [
        ("validity_after", {"anchor_date": "2027-02-05"}),
        ("validity_after", {"anchor_date": None, "months": -1}),
        ("expiring_within_months", {"anchor_date": None, "months": 0}),
        ("birth_year_range", {"born_from": None, "born_to": None}),
        ("birth_year_range", {"born_from": "2006-12-31", "born_to": "1992-01-02"}),
        ("min_score", {"min_score": 201}),
        ("industry", {"industries": []}),
        ("industry", {"industries": ["shipbuilding"]}),
        ("on_list", {"months": 6}),
    ],
)
def test_params_constraints(type_: str, params: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CONDITION_PARAMS[type_].model_validate(params)  # type: ignore[index]


def test_params_parse_dates() -> None:
    params = CONDITION_PARAMS["birth_year_range"].model_validate(
        {"born_from": "1992-01-02", "born_to": None}
    )
    assert params.born_from == dt.date(1992, 1, 2)  # type: ignore[attr-defined]
