"""2026 replay: real notices 229236 and 231352 on 2026-10-08 (020 AC-020-1, intent §3).

Reads the T-07 ``rules_input`` of both notices and checks that all 16 cases of
``fixtures/expected/replay-2026-10-08.eligibility.json`` match exactly: expiry window,
phase, ``days_left``, full ``Eligibility`` (status, codes, every condition) and the
``pipeline`` notify intent with no sent records.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.rules.alerts import notice_alert_intent
from app.rules.evaluate import evaluate
from app.rules.expiry import expiry_window
from app.rules.phase import days_left, notice_phase
from tests.rules.factories import (
    REPLAY_DATE,
    cond,
    notice,
    profile,
    replay_expected,
    replay_notices,
)

EXPECTED = replay_expected()
NOTICES = replay_notices()
CASES = EXPECTED["results"]


def test_replay_fixture_shape() -> None:
    assert EXPECTED["business_date"] == REPLAY_DATE.isoformat()
    assert len(CASES) == 16
    assert len({c["case"] for c in CASES}) == 16
    assert EXPECTED["sent_records"] == []


@pytest.mark.spec("AC-020-1")
@pytest.mark.parametrize("case", CASES, ids=[c["case"] for c in CASES])
def test_replay_2026(case: dict[str, Any]) -> None:
    p = profile(**EXPECTED["personas"][case["persona"]])
    n = NOTICES[case["notice_id"]]

    window = expiry_window(p)
    assert {
        "expiry_earliest": window.earliest.isoformat(),
        "expiry_latest": window.latest.isoformat(),
        "exact": window.exact,
    } == case["expiry"]
    assert notice_phase(n.open_on, n.deadline, REPLAY_DATE) == case["phase"]
    assert days_left(n.deadline, REPLAY_DATE) == case["days_left"]

    e = evaluate(p, n, case["on_list"], evaluated_on=REPLAY_DATE)
    assert (
        e.model_dump(mode="json", include={"status", "codes", "conditions"}) == case["eligibility"]
    )
    assert e.evaluated_on == REPLAY_DATE

    intent = notice_alert_intent(
        user_id=1,
        profile=p,
        notice=n,
        eligibility=e,
        sent=[],
        today=REPLAY_DATE,
        mode="pipeline",
    )
    assert (intent.kind if intent else None) == case["pipeline_notify_intent"]
    if intent:
        assert intent.source_kind == "snapshot"
        assert intent.source_url == n.source_url
        assert intent.snapshot_at == n.snapshot_at


@pytest.mark.spec("AC-020-1")
def test_replay_all_cases_match() -> None:
    """Summary check: 100% of the replay cases match (intent '판정이 맞다')."""
    matched = 0
    for case in CASES:
        p = profile(**EXPECTED["personas"][case["persona"]])
        e = evaluate(p, NOTICES[case["notice_id"]], case["on_list"], evaluated_on=REPLAY_DATE)
        if (
            e.model_dump(mode="json", include={"status", "codes", "conditions"})
            == case["eligibility"]
        ):
            matched += 1
    assert matched == len(CASES) == 16


# --- AC-020-1 hand fixture (020 §5): the conditions written in the AC itself -------------

SHIP = notice(
    [
        cond("validity_after", {"anchor_date": "2027-02-05", "months": 6}, group=1, id_="c1a"),
        cond("registration_pending", group=1, id_="c1b"),
        cond("min_score", {"min_score": 80}, group=2, id_="c2"),
        cond(
            "birth_year_range",
            {"born_from": "1992-01-02", "born_to": "2006-12-31"},
            group=3,
            id_="c3",
        ),
    ],
    id_="hand:ship",
    published_on=REPLAY_DATE,
)
SWITCH = notice(
    [
        cond("on_list", group=1, id_="c1"),
        cond("expiring_within_months", {"anchor_date": None, "months": None}, group=2, id_="c2"),
        cond("industry", {"industries": ["manufacturing"]}, group=3, id_="c3"),
    ],
    id_="hand:switch",
    published_on=REPLAY_DATE,
)
A = profile(registered_ym="2025-02")
B = profile(registered_ym="2025-09")


@pytest.mark.spec("AC-020-1")
def test_ac_020_1_hand_fixture() -> None:
    a_ship = evaluate(A, SHIP, None, evaluated_on=REPLAY_DATE)
    assert a_ship.status == "not_eligible"
    assert a_ship.codes == ["validity_too_short", "already_registered"]
    validity = a_ship.conditions[0]
    assert (validity.threshold, validity.user_value) == ("2027-08-05", "2027-02-01~2027-02-28")
    assert evaluate(B, SHIP, None, evaluated_on=REPLAY_DATE).status == "eligible"

    a_switch = evaluate(A, SWITCH, None, evaluated_on=REPLAY_DATE)
    assert (a_switch.status, a_switch.codes) == ("needs_check", ["on_list_unknown"])
    b_switch = evaluate(B, SWITCH, None, evaluated_on=REPLAY_DATE)
    assert (b_switch.status, b_switch.codes) == ("not_eligible", ["expiry_not_near"])

    assert evaluate(A, SWITCH, "yes", evaluated_on=REPLAY_DATE).status == "eligible"
    b_yes = evaluate(B, SWITCH, "yes", evaluated_on=REPLAY_DATE)
    assert b_yes.status == "eligible"  # DT-020-33: the inferred condition yields to the list
    assert b_yes.conditions[1].inferred is True and b_yes.conditions[1].result == "pass"


@pytest.mark.spec("AC-020-1")
def test_different_people_get_different_results() -> None:
    by_notice: dict[str, set[str]] = {}
    for case in CASES:
        by_notice.setdefault(case["notice_id"], set()).add(case["eligibility"]["status"])
    assert all(len(statuses) > 1 for statuses in by_notice.values())
