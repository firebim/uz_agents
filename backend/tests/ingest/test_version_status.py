"""Version ``kind``/``verification`` (010 REQ-010-16·17, DT-010-20~27) and conditions (§3.3)."""

from __future__ import annotations

import datetime as dt

import pytest

from app.ingest.verify import (
    assign_groups,
    build_rules_input,
    condition_id,
    verify_version,
)
from tests.ingest.factories import llm_condition, llm_output

D = dt.date.fromisoformat
P = D("2026-10-08")
BODY = (
    "Candidates registered in the manufacturing sector may apply.\n"
    "Contact the Migration Agency branch in your area of residence by 18 October.\n"
    "Those who scored 80 points or higher on the EPS-TOPIK.\n"
    "Those born after January 1, 1992.\n"
    "▪️ copy of passport (color);\n"
    "The stated deadlines may change depending on the number of applications.\n"
    "Documents are accepted at the territorial branches."
)
WINDOW = "contact the Migration Agency branch in your area of residence by 18 October"
SCORE = llm_condition(
    "min_score", "Those who scored 80 points or higher on the EPS-TOPIK", min_score=80
)
BIRTH = llm_condition("birth_year_range", "Those born after January 1, 1992")


def case(id_, *, extraction=None, outcome="ok", published=P, expected, variant=""):
    return pytest.param(
        extraction,
        outcome,
        published,
        expected,
        id=f"{id_}{variant}",
        marks=pytest.mark.spec(id_),
    )


CASES = [
    case("DT-010-20", outcome="too_long", expected=(None, "held", "too_long", [])),
    case("DT-010-21", outcome="llm_failed", expected=(None, "extract_failed", "llm_failed", [])),
    case(
        "DT-010-22",
        extraction=llm_output(is_opportunity=False),
        published=None,
        expected=("info", "passed", None, []),
    ),
    case(
        "DT-010-23",
        extraction=llm_output(conditions=[SCORE]),
        expected=("opportunity", "held", "window_missing", []),
    ),
    case(
        "DT-010-23",
        extraction=llm_output(window_quote="by 25 October in your area", conditions=[SCORE]),
        expected=("opportunity", "held", None, [("window", "quote_not_found")]),
        variant="-quote-not-found",
    ),
    case(
        "DT-010-23",
        extraction=llm_output(window_quote="Those born after January 1, 1992", conditions=[SCORE]),
        expected=("opportunity", "held", None, [("window", "window_missing")]),
        variant="-only-lower-bound",
    ),
    case(
        "DT-010-23",
        extraction=llm_output(window_quote="   ", conditions=[SCORE]),
        expected=("opportunity", "held", None, [("window", "quote_missing")]),
        variant="-blank-quote",
    ),
    case(
        "DT-010-24",
        extraction=llm_output(window_quote=WINDOW),
        expected=("opportunity", "held", "no_conditions", []),
    ),
    case(
        "DT-010-25",
        extraction=llm_output(
            window_quote=WINDOW,
            conditions=[
                SCORE,
                llm_condition(
                    "min_score",
                    "Those who scored 80 points or higher on the EPS-TOPIK",
                    min_score=85,
                ),
            ],
        ),
        expected=("opportunity", "held", None, [("conditions[1]", "number_not_in_quote")]),
    ),
    case(
        "DT-010-25",
        extraction=llm_output(
            window_quote=WINDOW,
            conditions=[llm_condition("birth_year_range", "Those born in the year 1992 only")],
        ),
        expected=("opportunity", "held", None, [("conditions[0]", "quote_not_found")]),
        variant="-quote",
    ),
    case(
        "DT-010-26",
        extraction=llm_output(window_quote=WINDOW, conditions=[SCORE]),
        published=None,
        expected=(
            "opportunity",
            "held",
            "published_on_missing",
            [("window", "published_on_missing")],
        ),
    ),
    case(
        "DT-010-27",
        extraction=llm_output(
            window_quote=WINDOW,
            conditions=[SCORE, BIRTH, llm_condition("other", "Candidates registered in the")],
        ),
        expected=("opportunity", "passed", None, []),
    ),
]


@pytest.mark.parametrize(("extraction", "outcome", "published", "expected"), CASES)
def test_kind_and_verification(extraction, outcome, published, expected):
    result = verify_version(
        notice_id="govuz:1",
        body_text=BODY,
        published_on=published,
        extraction=extraction,
        outcome=outcome,
    )
    kind, verification, hold_reason, errors = expected
    assert result.kind == kind
    assert result.verification == verification
    assert result.hold_reason == hold_reason
    assert [(i.target, i.code) for i in result.issues if i.severity == "error"] == errors
    rules = build_rules_input(
        notice_id="govuz:1",
        version=1,
        result=result,
        published_on=published,
        source_kind="live",
        source_url="https://gov.uz/en/migration/news/view/1",
        snapshot_at=None,
    )
    # REQ-010-16: only passed versions (with a published date) reach 020.
    if verification == "passed" and published is not None:
        assert rules is not None and rules.verification == "passed"
    else:
        assert rules is None


@pytest.mark.spec("DT-010-27")
def test_passed_values_come_from_quotes():
    result = verify_version(
        notice_id="govuz:1",
        body_text=BODY,
        published_on=P,
        extraction=llm_output(window_quote=WINDOW, conditions=[SCORE, BIRTH]),
    )
    assert result.passed
    assert (result.open_on, result.deadline) == (None, D("2026-10-18"))
    params = {c.type: c.params for c in result.conditions}
    assert params["min_score"] == {"min_score": 80}
    assert params["birth_year_range"] == {"born_from": "1992-01-02", "born_to": None}


@pytest.mark.spec("REQ-010-17")
def test_warn_items_dropped_without_changing_verification():
    result = verify_version(
        notice_id="govuz:1",
        body_text=BODY,
        published_on=P,
        extraction=llm_output(
            window_quote=WINDOW,
            conditions=[SCORE],
            documents=[{"quote": "copy of passport (color)"}, {"quote": "Birth certificate"}],
            deadline_may_change_quote="Deadlines will surely change",
            submit_where_quote="Documents are accepted online",
        ),
    )
    assert result.verification == "passed"
    assert result.documents == ["copy of passport (color)"]
    assert result.deadline_may_change is False
    assert result.submit_where is None
    assert {(i.target, i.code, i.severity) for i in result.issues} == {
        ("documents[1]", "quote_not_found", "warn"),
        ("deadline_may_change", "quote_not_found", "warn"),
        ("submit_where", "quote_not_found", "warn"),
    }


@pytest.mark.spec("REQ-010-17")
def test_warn_items_kept_when_verified():
    result = verify_version(
        notice_id="govuz:1",
        body_text=BODY,
        published_on=P,
        extraction=llm_output(
            window_quote=WINDOW,
            conditions=[SCORE],
            deadline_may_change_quote="The stated deadlines may change",
            submit_where_quote="Documents are accepted at the territorial branches",
        ),
    )
    assert result.deadline_may_change is True
    assert result.submit_where == "Documents are accepted at the territorial branches"
    assert result.issues == []


@pytest.mark.spec("REQ-010-16")
def test_condition_id_and_groups():
    # 010 §3.3 serialization, checked against the T-07 expected id.
    assert (
        condition_id(
            "birth_year_range",
            {"born_from": "1992-01-02", "born_to": None},
            "Those born after January 1, 1992",
        )
        == "c09bcaf1c44"
    )
    # Normalization makes the id stable across cosmetic quote changes.
    assert condition_id("other", {}, "A  “b” — c") == condition_id("other", {}, 'a "b" - c')
    assert assign_groups(["x", None, "x", "y", None]) == [1, 2, 1, 3, 4]


@pytest.mark.spec("REQ-010-16")
def test_duplicate_conditions_kept_once():
    result = verify_version(
        notice_id="govuz:1",
        body_text=BODY,
        published_on=P,
        extraction=llm_output(window_quote=WINDOW, conditions=[SCORE, SCORE, BIRTH]),
    )
    assert [c.type for c in result.conditions] == ["min_score", "birth_year_range"]
    assert [c.group for c in result.conditions] == [1, 2]


@pytest.mark.spec("DT-010-26")
def test_reason_codes_have_no_duplicates():
    result = verify_version(
        notice_id="govuz:1",
        body_text=BODY,
        published_on=None,
        extraction=llm_output(window_quote=WINDOW, conditions=[SCORE, BIRTH]),
    )
    # The yearless window fails for the missing published date and the hold is the same code.
    assert [i.code for i in result.issues] == ["published_on_missing"]
    assert result.hold_reason == "published_on_missing"
    assert result.reason_codes == ["published_on_missing"]


@pytest.mark.spec("DT-010-25")
def test_window_issue_kept_with_condition_errors():
    result = verify_version(
        notice_id="govuz:1",
        body_text=BODY,
        published_on=P,
        extraction=llm_output(
            window_quote="Those born after January 1, 1992",
            conditions=[llm_condition("other", "not in the body at all")],
        ),
    )
    assert result.verification == "held"
    assert result.reason_codes == ["window_missing", "quote_not_found"]
