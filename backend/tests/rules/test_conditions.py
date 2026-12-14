"""One-condition evaluation (020 DT-020-10~34·63·64·66, REQ-020-8·9).

Each case builds a notice, evaluates it with ``evaluate_conditions`` (so the on_list
override of DT-020-33·64 is included) and checks the target condition's result, reason
code, ``threshold``/``user_value`` strings (020 §3.2) and ``inferred`` flag.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.rules.evaluate import evaluate_conditions
from app.schemas.eligibility import OnList
from app.schemas.notice import Condition
from tests.rules.factories import D, cond, notice, profile

VA = {"anchor_date": "2027-02-05", "months": 6}
EW = {"anchor_date": "2026-10-08", "months": 6}
EW_NULL = {"anchor_date": None, "months": None}
BIRTH = {"born_from": "1992-01-01", "born_to": "2006-12-31"}
EW_RANGE = "2026-10-08~2027-04-08"


def month(ym: str) -> dict[str, Any]:
    """Profile whose expiry month is ``ym`` (registered 24 months before)."""
    year, mon = ym.split("-")
    return {"registered_ym": f"{int(year) - 2:04d}-{mon}"}


def exact(day: str) -> dict[str, Any]:
    reg = D(day).replace(day=1)
    return {"registered_ym": f"{reg.year - 2:04d}-{reg.month:02d}", "expiry_date_exact": day}


ONE = "c-target"


def case(
    id_: str,
    conditions: list[Condition],
    user: dict[str, Any],
    expected: tuple[str, str | None, str | None, str | None],
    *,
    inferred: bool = False,
    on_list: OnList | None = None,
    type_: str | None = None,
    variant: str = "",
):
    return pytest.param(
        conditions,
        user,
        on_list,
        expected,
        inferred,
        type_,
        id=f"{id_}{variant}",
        marks=pytest.mark.spec(id_),
    )


def single(type_: str, params: dict[str, Any] | None = None) -> list[Condition]:
    return [cond(type_, params, id_=ONE)]


CASES = [
    case("DT-020-10", single("validity_after", VA), month("2027-09"), ("pass", None, None, None)),
    case(
        "DT-020-11",
        single("validity_after", VA),
        month("2027-08"),
        ("unknown", "validity_boundary_month", "2027-08-05", "2027-08-01~2027-08-31"),
    ),
    case(
        "DT-020-12",
        single("validity_after", VA),
        month("2027-02"),
        ("fail", "validity_too_short", "2027-08-05", "2027-02-01~2027-02-28"),
    ),
    case(
        "DT-020-13", single("validity_after", VA), exact("2027-08-05"), ("pass", None, None, None)
    ),
    case(
        "DT-020-14",
        single("validity_after", VA),
        exact("2027-08-04"),
        ("fail", "validity_too_short", "2027-08-05", "2027-08-04"),
    ),
    case(
        "DT-020-15",
        single("validity_after", {"anchor_date": "2026-08-31", "months": 6}),
        exact("2027-02-28"),
        ("pass", None, None, None),
    ),
    case(
        "DT-020-15",
        single("validity_after", {"anchor_date": "2026-08-31", "months": 6}),
        exact("2027-02-27"),
        ("fail", "validity_too_short", "2027-02-28", "2027-02-27"),
        variant="-day-before",
    ),
    case(
        "DT-020-16",
        single("expiring_within_months", EW),
        month("2026-12"),
        ("pass", None, None, None),
    ),
    case(
        "DT-020-17",
        single("expiring_within_months", EW),
        month("2027-04"),
        ("unknown", "expiry_window_boundary_month", EW_RANGE, "2027-04-01~2027-04-30"),
    ),
    case(
        "DT-020-18",
        single("expiring_within_months", EW),
        month("2027-09"),
        ("fail", "expiry_not_near", EW_RANGE, "2027-09-01~2027-09-30"),
    ),
    case(
        "DT-020-19",
        single("expiring_within_months", EW),
        month("2026-09"),
        ("fail", "already_expired", EW_RANGE, "2026-09-01~2026-09-30"),
    ),
    case(
        "DT-020-63",
        single("expiring_within_months", EW),
        month("2026-10"),
        ("unknown", "expiry_window_boundary_month", EW_RANGE, "2026-10-01~2026-10-31"),
    ),
    case(
        "DT-020-20",
        single("expiring_within_months", EW_NULL),
        month("2027-02"),
        ("pass", None, None, None),
        inferred=True,
    ),
    case(
        "DT-020-20",
        single("expiring_within_months", EW_NULL),
        month("2027-09"),
        ("fail", "expiry_not_near", EW_RANGE, "2027-09-01~2027-09-30"),
        inferred=True,
        variant="-threshold",
    ),
    case(
        "DT-020-21",
        single("birth_year_range", BIRTH),
        {"birth_year": 1996},
        ("pass",) + (None,) * 3,
    ),
    case(
        "DT-020-22",
        single("birth_year_range", BIRTH),
        {"birth_year": 1991},
        ("fail", "birth_out_of_range", "1992-01-01~2006-12-31", "1991"),
    ),
    case(
        "DT-020-22",
        single("birth_year_range", BIRTH),
        {"birth_year": 2007},
        ("fail", "birth_out_of_range", "1992-01-01~2006-12-31", "2007"),
        variant="-after",
    ),
    case(
        "DT-020-23",
        single("birth_year_range", {"born_from": "1992-06-01", "born_to": None}),
        {"birth_year": 1992},
        ("unknown", "birth_boundary_year", "1992-06-01~", "1992"),
    ),
    case(
        "DT-020-23",
        single("birth_year_range", {"born_from": None, "born_to": "2006-06-30"}),
        {"birth_year": 2006},
        ("unknown", "birth_boundary_year", "~2006-06-30", "2006"),
        variant="-upper",
    ),
    case(
        "DT-020-24",
        single("birth_year_range", BIRTH),
        {"birth_year": None},
        ("unknown", "birth_year_missing", "1992-01-01~2006-12-31", None),
    ),
    case(
        "DT-020-25",
        single("min_score", {"min_score": 80}),
        {"eps_topik_score": 80},
        ("pass",) + (None,) * 3,
    ),
    case(
        "DT-020-26",
        single("min_score", {"min_score": 80}),
        {"eps_topik_score": 79},
        ("fail", "score_below_min", "80", "79"),
    ),
    case(
        "DT-020-27",
        single("min_score", {"min_score": 80}),
        {"eps_topik_score": None},
        ("unknown", "score_missing", "80", None),
    ),
    case(
        "DT-020-28",
        single("industry", {"industries": ["manufacturing"]}),
        {"industry": "manufacturing"},
        ("pass", None, None, None),
    ),
    case(
        "DT-020-29",
        single("industry", {"industries": ["manufacturing"]}),
        {"industry": "service"},
        ("fail", "industry_mismatch", "manufacturing", "service"),
    ),
    case(
        "DT-020-29",
        single("industry", {"industries": ["manufacturing", "construction"]}),
        {"industry": "service"},
        ("fail", "industry_mismatch", "manufacturing,construction", "service"),
        variant="-list",
    ),
    case("DT-020-30", single("on_list"), {}, ("pass", None, None, None), on_list="yes"),
    case("DT-020-31", single("on_list"), {}, ("fail", "on_list_no", None, "no"), on_list="no"),
    case("DT-020-32", single("on_list"), {}, ("unknown", "on_list_unknown", None, None)),
    # DT-020-33: an on_list condition and a "yes" report make inferred conditions pass.
    case(
        "DT-020-33",
        [cond("on_list", group=1), cond("expiring_within_months", EW_NULL, group=2, id_=ONE)],
        month("2027-09"),
        ("pass", None, None, None),
        inferred=True,
        on_list="yes",
        variant="-fail",
    ),
    case(
        "DT-020-33",
        [
            cond("on_list", group=1),
            cond("validity_after", {"anchor_date": None, "months": 10}, group=2, id_=ONE),
        ],
        month("2027-08"),
        ("pass", None, None, None),
        inferred=True,
        on_list="yes",
        variant="-unknown",
    ),
    case(
        "DT-020-33",
        [cond("on_list", group=1), cond("expiring_within_months", EW, group=2, id_=ONE)],
        month("2027-09"),
        ("fail", "expiry_not_near", EW_RANGE, "2027-09-01~2027-09-30"),
        on_list="yes",
        variant="-not-inferred",
    ),
    case(
        "DT-020-33",
        [cond("on_list", group=1), cond("expiring_within_months", EW_NULL, group=2, id_=ONE)],
        month("2027-09"),
        ("fail", "expiry_not_near", EW_RANGE, "2027-09-01~2027-09-30"),
        inferred=True,
        on_list="no",
        variant="-report-no",
    ),
    case(
        "DT-020-64",
        single("expiring_within_months", EW_NULL),
        month("2027-09"),
        ("fail", "expiry_not_near", EW_RANGE, "2027-09-01~2027-09-30"),
        inferred=True,
        on_list="yes",
    ),
    case(
        "DT-020-66",
        single("registration_pending"),
        {"registered_ym": "2025-02"},
        ("fail", "already_registered", None, "2025-02"),
    ),
    case("DT-020-34", single("other"), {}, ("unknown", "unsupported_condition", None, None)),
    case(
        "DT-020-34",
        single("validity_after", {"anchor_date": "2027-02-05"}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-missing-params",
    ),
    case(
        "DT-020-34",
        single("min_score", {"min_score": 300}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-score-range",
    ),
    case(
        "DT-020-34",
        single("birth_year_range", {"born_from": "2000-01-01", "born_to": "1990-01-01"}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-reversed-birth",
    ),
    case(
        "DT-020-34",
        single("birth_year_range", {"born_from": None, "born_to": None}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-no-birth-bound",
    ),
    case(
        "DT-020-34",
        single("industry", {"industries": []}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-empty-industries",
    ),
    case(
        "DT-020-34",
        single("expiring_within_months", {"anchor_date": None, "months": 0}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-zero-months",
    ),
    case(
        "DT-020-34",
        single("on_list", {"extra": 1}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-extra-key",
    ),
    case(
        "DT-020-34",
        single("validity_after", {"anchor_date": "2027-02-05", "months": 1_000_000}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-months-overflow",
    ),
    case(
        "DT-020-34",
        single("expiring_within_months", {"anchor_date": None, "months": 10**9}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-window-overflow",
    ),
    case(
        "DT-020-64",
        [
            cond("on_list", {"extra": 1}, group=1),
            cond("expiring_within_months", EW_NULL, group=2, id_=ONE),
        ],
        month("2027-09"),
        ("fail", "expiry_not_near", EW_RANGE, "2027-09-01~2027-09-30"),
        inferred=True,
        on_list="yes",
        variant="-broken-on-list",
    ),
    case(
        "DT-020-34",
        single("validity_after", {"anchor_date": "not a date", "months": 6}),
        {},
        ("unknown", "unsupported_condition", None, None),
        type_="other",
        variant="-bad-date",
    ),
]


@pytest.mark.parametrize(("conditions", "user", "on_list", "expected", "inferred", "type_"), CASES)
def test_condition_eval(
    conditions: list[Condition],
    user: dict[str, Any],
    on_list: OnList | None,
    expected: tuple[str, str | None, str | None, str | None],
    inferred: bool,
    type_: str | None,
) -> None:
    n = notice(conditions, published_on=D("2026-10-08"))
    results = evaluate_conditions(profile(**user), n, on_list)
    assert len(results) == len(conditions)
    (target,) = [r for r in results if r.condition_id == ONE]
    assert (target.result, target.code, target.threshold, target.user_value) == expected
    assert target.inferred is inferred
    assert target.type == (type_ or conditions[[c.id for c in conditions].index(ONE)].type)
    assert target.evidence_quote == "quote"


@pytest.mark.spec("DT-020-34")
@pytest.mark.spec("REQ-020-9")
def test_unknown_type_is_other_and_evaluation_continues() -> None:
    weird = Condition.model_construct(
        id="c-weird",
        notice_id="test:1",
        type="age_range",
        group=1,
        params={"min": 20, "max": 35},
        evidence_quote="aged 20-35",
    )
    good = cond("min_score", {"min_score": 80}, group=2)
    n = notice([good]).model_copy(update={"conditions": [weird, good]})
    results = evaluate_conditions(profile(), n, None)
    assert [(r.condition_id, r.type, r.result, r.code) for r in results] == [
        ("c-weird", "other", "unknown", "unsupported_condition"),
        (good.id, "min_score", "pass", None),
    ]


@pytest.mark.spec("REQ-020-8")
def test_results_are_in_group_then_id_order() -> None:
    conditions = [
        cond("min_score", {"min_score": 80}, group=2, id_="cb"),
        cond("other", group=1, id_="cz"),
        cond("other", group=2, id_="ca"),
        cond("industry", {"industries": ["service"]}, group=1, id_="cy"),
    ]
    results = evaluate_conditions(profile(), notice(conditions), None)
    assert [(r.group, r.condition_id) for r in results] == [
        (1, "cy"),
        (1, "cz"),
        (2, "ca"),
        (2, "cb"),
    ]
