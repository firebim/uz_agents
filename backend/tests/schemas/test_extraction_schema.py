"""LLM extraction schema (010 §3.2): no date fields, closed schema, numeric ranges."""

from __future__ import annotations

import copy
import datetime as dt
import re
import types
from pathlib import Path
from typing import Any, Union, get_args, get_origin

import pytest
from pydantic import BaseModel, ValidationError

from app.schemas.extraction import (
    LLM_MAX_CONDITIONS,
    LLM_MAX_DOCUMENTS,
    LlmCondition,
    LlmExtraction,
)
from tests.conftest import FIXTURES, load_json

# Names of date values (open_on, deadline, anchor_date, born_from_date, created_at, ...).
# Quote fields such as ``deadline_may_change_quote`` are fine: they hold text.
DATE_LIKE_NAME = re.compile(r"(^|_)(date|deadline|day)$|_(on|at)$|^born_(from|to)$")

RECORDED = sorted((FIXTURES / "notices").glob("*/*/llm.json"))


def _annotation_leaves(annotation: Any) -> list[Any]:
    """Flatten ``X | None``, ``list[X]``, ``Literal`` etc. into leaf types."""
    origin = get_origin(annotation)
    if origin is None:
        return [annotation]
    if origin in (Union, types.UnionType, list, tuple, dict):
        return [leaf for arg in get_args(annotation) for leaf in _annotation_leaves(arg)]
    return [annotation]


def _models_reachable(model: type[BaseModel]) -> list[type[BaseModel]]:
    found: list[type[BaseModel]] = []
    stack = [model]
    while stack:
        current = stack.pop()
        if current in found:
            continue
        found.append(current)
        for field in current.model_fields.values():
            for leaf in _annotation_leaves(field.annotation):
                if isinstance(leaf, type) and issubclass(leaf, BaseModel):
                    stack.append(leaf)
    return found


def _walk(node: Any):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def _valid() -> dict[str, Any]:
    return {
        "is_opportunity": True,
        "window_quote": "Document submission — October 6–23",
        "deadline_may_change_quote": None,
        "submit_where_quote": None,
        "conditions": [
            {
                "type": "validity_after",
                "evidence_quote": "valid for at least 6 months after February 5, 2027",
                "alt_group": None,
                "months": 6,
                "min_score": None,
                "industries": None,
            }
        ],
        "documents": [{"quote": "Application form"}],
    }


@pytest.mark.spec("REQ-010-14")
def test_no_date_fields() -> None:
    """LlmExtraction (and every model inside it) has no date/datetime/time field."""
    forbidden = (dt.date, dt.datetime, dt.time)
    for model in _models_reachable(LlmExtraction):
        for name, field in model.model_fields.items():
            leaves = _annotation_leaves(field.annotation)
            is_date = [isinstance(leaf, type) and issubclass(leaf, forbidden) for leaf in leaves]
            assert not any(is_date), f"{model.__name__}.{name} is a date-like field"
            assert not DATE_LIKE_NAME.search(name), f"{model.__name__}.{name}"

    schema = LlmExtraction.model_json_schema()
    for node in _walk(schema):
        assert node.get("format") not in {"date", "date-time", "time", "duration"}, node
        for prop in node.get("properties", {}):
            assert not DATE_LIKE_NAME.search(prop), prop


@pytest.mark.spec("REQ-010-7")
@pytest.mark.spec("REQ-010-9")
def test_json_schema_is_closed_with_ranges() -> None:
    """Structured-output schema: no extra fields, every field required, numeric bounds."""
    schema = LlmExtraction.model_json_schema()
    objects = [n for n in _walk(schema) if n.get("type") == "object" and "properties" in n]
    assert objects
    for node in objects:
        assert node.get("additionalProperties") is False, node.get("title")
        assert set(node["required"]) == set(node["properties"]), node.get("title")

    cond = schema["$defs"]["LlmCondition"]["properties"]
    months = next(s for s in cond["months"]["anyOf"] if s.get("type") == "integer")
    score = next(s for s in cond["min_score"]["anyOf"] if s.get("type") == "integer")
    industries = next(s for s in cond["industries"]["anyOf"] if s.get("type") == "array")
    assert months["minimum"] == 0
    assert (score["minimum"], score["maximum"]) == (0, 200)
    assert industries["minItems"] == 1
    assert schema["properties"]["conditions"]["maxItems"] == LLM_MAX_CONDITIONS == 10
    assert schema["properties"]["documents"]["maxItems"] == LLM_MAX_DOCUMENTS == 15
    assert len(cond["type"]["enum"]) == 8 and "registration_pending" in cond["type"]["enum"]


@pytest.mark.spec("REQ-010-11")
@pytest.mark.parametrize("path", RECORDED, ids=lambda p: p.parent.name)
def test_recorded_llm_json_validates(path: Path) -> None:
    """Recorded LLM answers (``--llm recorded``) are valid LlmExtraction."""
    extraction = LlmExtraction.model_validate_json(path.read_text(encoding="utf-8"))
    assert extraction.conditions


def _mutate(path: tuple[Any, ...], value: Any, *, delete: bool = False) -> dict[str, Any]:
    data = copy.deepcopy(_valid())
    target: Any = data
    for key in path[:-1]:
        target = target[key]
    if delete:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return data


INVALID = {
    "extra_top_level_field": _mutate(("open_on",), "2026-10-06"),
    "extra_condition_field": _mutate(("conditions", 0, "anchor_date"), "2027-02-05"),
    "missing_nullable_field": _mutate(("submit_where_quote",), None, delete=True),
    "unknown_type": _mutate(("conditions", 0, "type"), "age_range"),
    "months_negative": _mutate(("conditions", 0, "months"), -1),
    "months_as_string": _mutate(("conditions", 0, "months"), "6"),
    "months_missing_for_validity_after": _mutate(("conditions", 0, "months"), None),
    "min_score_on_wrong_type": _mutate(("conditions", 0, "min_score"), 80),
    "is_opportunity_as_int": _mutate(("is_opportunity",), 1),
    "evidence_quote_null": _mutate(("conditions", 0, "evidence_quote"), None),
    "too_many_conditions": _mutate(("conditions",), _valid()["conditions"] * 11),
    "too_many_documents": _mutate(("documents",), [{"quote": "Passport"}] * 16),
}


def _condition(**overrides: Any) -> dict[str, Any]:
    base = {
        "type": "other",
        "evidence_quote": "some exact quote from the body",
        "alt_group": None,
        "months": None,
        "min_score": None,
        "industries": None,
    }
    base.update(overrides)
    return base


INVALID_CONDITIONS = {
    "min_score_above_200": _condition(type="min_score", min_score=201),
    "min_score_missing": _condition(type="min_score"),
    "expiring_months_zero": _condition(type="expiring_within_months", months=0),
    "industries_empty": _condition(type="industry", industries=[]),
    "industries_unknown": _condition(type="industry", industries=["shipbuilding"]),
    "industries_on_on_list": _condition(type="on_list", industries=["manufacturing"]),
    "months_on_birth_range": _condition(type="birth_year_range", months=6),
    "months_on_registration_pending": _condition(type="registration_pending", months=1),
}

VALID_CONDITIONS = {
    "expiring_months_null": _condition(type="expiring_within_months"),
    "expiring_months_one": _condition(type="expiring_within_months", months=1),
    "validity_after_zero": _condition(type="validity_after", months=0),
    "min_score_bounds": _condition(type="min_score", min_score=200),
    "industry": _condition(type="industry", industries=["manufacturing", "service"]),
    "registration_pending": _condition(type="registration_pending", alt_group="g1"),
}


@pytest.mark.spec("REQ-010-9")
@pytest.mark.parametrize("data", INVALID.values(), ids=INVALID.keys())
def test_rejects_invalid_extraction(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        LlmExtraction.model_validate(data)


@pytest.mark.spec("REQ-010-9")
@pytest.mark.parametrize("data", INVALID_CONDITIONS.values(), ids=INVALID_CONDITIONS.keys())
def test_rejects_params_not_matching_type(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        LlmCondition.model_validate(data)


@pytest.mark.spec("REQ-010-9")
@pytest.mark.parametrize("data", VALID_CONDITIONS.values(), ids=VALID_CONDITIONS.keys())
def test_accepts_params_matching_type(data: dict[str, Any]) -> None:
    LlmCondition.model_validate(data)


def test_valid_example_is_valid() -> None:
    assert LlmExtraction.model_validate(_valid()).is_opportunity
    assert load_json(RECORDED[0])  # fixtures are present
