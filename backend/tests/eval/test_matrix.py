"""Dimension tuples and the rule engine oracle (070 REQ-070-4)."""

from __future__ import annotations

import datetime as dt
from collections import Counter

import pytest

from app.core.clock import FixedBusinessClock
from app.eval.dataset import load_dev
from app.eval.matrix import (
    LIVE_SAMPLE,
    CaseTuple,
    build_case,
    build_matrix,
    case_tuples,
    live_sample,
)
from app.eval.world import EVAL_DATE, EvalWorld, persona_profile
from app.rules.evaluate import evaluate
from app.schemas.eligibility import ProfileInput

CLOCK = FixedBusinessClock(EVAL_DATE)


def verdict(state: str, edge: str, persona: str = "D") -> str | None:
    t = CaseTuple(persona, state, "what_if", "en", edge)  # type: ignore[arg-type]
    return build_case(t, CLOCK, EvalWorld()).constraints.card_verdict


@pytest.mark.spec("REQ-070-4")
@pytest.mark.parametrize(
    ("state", "at_bound", "beside", "expected"),
    [
        ("open", "score_at_min", "score_below_min", "not_eligible"),
        ("open_other", "score_at_min", "score_below_min", "not_eligible"),
        ("upcoming", "birth_first_year", "birth_year_before", "not_eligible"),
        # ">= 6 months" holds on the first day of the month; "> 6 months" would not.
        ("open_other", "validity_exact", "validity_month_short", "not_eligible"),
        ("open", "none", "score_missing", "needs_check"),
        ("closing", "wrong_industry", "wrong_industry", "not_eligible"),
    ],
)
def test_bounds_are_inclusive(state, at_bound, beside, expected) -> None:
    if at_bound != beside:
        assert verdict(state, at_bound) == "eligible"
    assert verdict(state, beside) == expected


def test_size_and_balance() -> None:
    cases = build_matrix()
    assert len(cases) >= 300
    assert len(set(Counter(c.lang for c in cases).values())) == 1  # same in every language
    verdicts = Counter(c.constraints.card_verdict for c in cases)
    assert all(verdicts[v] >= 40 for v in ("eligible", "not_eligible", "needs_check"))


def test_questions_state_every_fact_they_are_scored_on() -> None:
    for case in build_matrix():
        for slot, value in case.constraints.expected_slots.items():
            if slot != "industry":  # written as a word of the language
                assert str(value) in case.turns[0].text, case.case_id


def test_live_sample_is_stratified_and_stable() -> None:
    cases = build_matrix()
    sample = live_sample(cases)
    assert len({c.case_id for c in sample}) == LIVE_SAMPLE == 30
    assert sample == live_sample(list(reversed(cases)))
    strata = Counter((c.intent, c.lang) for c in sample)
    assert len(strata) == 12 and set(strata.values()) == {2, 3}
    assert len({c.persona_id for c in sample}) >= 3


def test_the_clock_is_the_only_date() -> None:
    later = FixedBusinessClock(dt.date(2027, 7, 21))
    t = CaseTuple("D", "open", "calendar", "en", "none")
    assert build_case(t, CLOCK, EvalWorld()).constraints.must_call == ["propose_calendar"]
    closed = build_case(t, later, EvalWorld())
    assert closed.constraints.must_call == [] and closed.business_date == dt.date(2027, 7, 21)


def test_tuples_without_meaning_are_left_out() -> None:
    tuples = set(case_tuples())
    assert CaseTuple("unregistered", "open", "my_verdict", "en", "none") not in tuples
    assert CaseTuple("D", "no_deadline", "what_if", "en", "score_at_min") not in tuples
    assert CaseTuple("D", "closed", "calendar", "en", "none") in tuples


@pytest.mark.spec("REQ-070-2")
def test_hand_written_dev_verdicts_agree_with_the_rules() -> None:
    """``dev.jsonl`` was written by hand. This catches a wrong expectation, or a rule or
    world change that silently moved one."""
    world, checked = EvalWorld(), 0
    for case in load_dev():
        want = case.constraints
        if want.card_verdict is None:
            continue
        facts = want.expected_slots
        profile = ProfileInput(**facts) if facts else persona_profile(case.persona_id)
        for notice_id in want.expected_notice_ids:
            notice = world.get_notice(notice_id)
            assert profile is not None and notice is not None
            found = evaluate(profile, notice, None, evaluated_on=case.business_date)
            assert found.status == want.card_verdict, (case.case_id, notice_id)
            checked += 1
    assert checked >= 25
