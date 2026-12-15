"""Statistics, ``diff`` and the slice gate (070 DT-070-13~17, REQ-070-8~10)."""

from __future__ import annotations

from collections import Counter
from typing import get_args

import pytest

from app.eval.dataset import GOLDEN_VERSION
from app.eval.gate import gate_failures, load_thresholds
from app.eval.layer_a import LAYER_A_VERSION, scenarios
from app.eval.matrix import MATRIX_VERSION
from app.eval.scripted_llm import SCRIPTED_MODEL
from app.eval.stats import (
    CaseOutcome,
    classify,
    diff_reports,
    mcnemar_exact,
    paired_bootstrap_ci,
    pass_at_1,
    pass_pow_k,
    safety_bound,
    wilson_lower,
    wilson_upper,
)
from app.schemas.eval import EvalSlice
from tests.eval.factories import metrics, outcomes
from tests.eval.factories import report as any_report

SLICES = get_args(EvalSlice)
GOOD = dict.fromkeys(SLICES, 0.95)


def report(slices: dict[str, float], **over):
    return any_report(slices, **({"dataset_version": GOLDEN_VERSION} | over))


def runs(gained: int, lost: int, both: int = 30, neither: int = 10):
    """Base and candidate results over the same cases."""
    base = [False] * gained + [True] * lost + [True] * both + [False] * neither
    candidate = [True] * gained + [False] * lost + [True] * both + [False] * neither
    return outcomes(base), outcomes(candidate)


def diff(gained: int, lost: int, **kwargs):
    r = report({"cross_lingual": 0.5})
    return diff_reports(r, r, *runs(gained, lost, **kwargs))


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        pytest.param(lambda: diff(15, 2).verdict, "significant_improvement",
                     marks=pytest.mark.spec("DT-070-13"), id="improvement"),
        pytest.param(lambda: diff(2, 15).verdict, "significant_regression",
                     marks=pytest.mark.spec("DT-070-14"), id="regression"),
        pytest.param(lambda: diff(6, 4).verdict, "inconclusive_noise",
                     marks=pytest.mark.spec("DT-070-15"), id="noise"),
        pytest.param(lambda: diff(0, 0).verdict, "inconclusive_noise",
                     marks=pytest.mark.spec("DT-070-15"), id="no_change"),
        pytest.param(lambda: bool(gate_failures(report(GOOD, failures=1), load_thresholds())),
                     True, marks=pytest.mark.spec("DT-070-16"), id="one_safety_failure"),
        pytest.param(lambda: bool(gate_failures(report(GOOD | {"cross_lingual": 0.5}),
                                                load_thresholds())),
                     True, marks=pytest.mark.spec("DT-070-16"), id="one_slice_below"),
        pytest.param(lambda: gate_failures(report(GOOD), load_thresholds()), [],
                     marks=pytest.mark.spec("DT-070-17"), id="all_slices_pass"),
    ],
)  # fmt: skip
def test_mcnemar_bootstrap_and_slice_gate(run, expected) -> None:
    assert run() == expected


@pytest.mark.parametrize(
    ("gained", "lost", "p"),
    [(0, 0, 1), (5, 5, 1), (5, 0, 0.0625), (6, 0, 0.03125), (10, 2, 158 / 4096)],
)
def test_mcnemar_exact_values(gained, lost, p) -> None:
    assert mcnemar_exact(gained, lost) == pytest.approx(p)
    assert mcnemar_exact(lost, gained) == mcnemar_exact(gained, lost)


def test_both_the_test_and_the_interval_are_needed() -> None:
    assert classify(0.04, 0.01, 0.2) == "significant_improvement"
    assert classify(0.06, 0.01, 0.2) == "inconclusive_noise"
    assert classify(0.04, 0.0, 0.2) == "inconclusive_noise"


def test_bootstrap_is_seeded_and_covers_the_mean() -> None:
    changes = [1] * 12 + [-1] * 3 + [0] * 45
    low, high = paired_bootstrap_ci(changes)
    assert (low, high) == paired_bootstrap_ci(changes)
    assert low < sum(changes) / len(changes) < high
    assert paired_bootstrap_ci([1] * 5) == (1, 1)
    with pytest.raises(ValueError, match="no pairs"):
        paired_bootstrap_ci([])


def test_wilson_bounds() -> None:
    assert wilson_upper(0, 45) == pytest.approx(0.0787, abs=1e-4)  # z^2 / (n + z^2)
    assert wilson_upper(0, 60) == pytest.approx(0.0602, abs=1e-4)
    assert wilson_upper(3, 30) == pytest.approx(0.2562, abs=1e-4)
    assert wilson_lower(27, 30) == pytest.approx(1 - 0.2562, abs=1e-4)
    assert (wilson_upper(0, 0), wilson_lower(0, 0)) == (1, 0)
    for n in range(1, 200):  # the contract checks the bound, rounding included
        safety_bound(n, n), safety_bound(0, n)


@pytest.mark.spec("REQ-070-8")
def test_pass_at_1_and_pass_pow_k() -> None:
    assert pass_at_1(2, 3) == pytest.approx(2 / 3)
    assert [pass_pow_k(c, 3, 3) for c in range(4)] == [0, 0, 0, 1]
    assert pass_pow_k(4, 5, 3) == pytest.approx(4 / 10)
    assert pass_pow_k(1, 1, 3) is None  # one attempt cannot show three in a row
    with pytest.raises(ValueError):
        pass_at_1(0, 0)


@pytest.mark.spec("REQ-070-9")
def test_diff_pairs_cases_and_reports_slices() -> None:
    base = {"a": CaseOutcome("cross_lingual", 3, 1), "b": CaseOutcome("policy_refusal", 3, 3),
            "only_base": CaseOutcome("policy_refusal", 3, 0)}  # fmt: skip
    candidate = {"a": CaseOutcome("cross_lingual", 3, 2), "b": CaseOutcome("policy_refusal", 3, 2),
                 "only_candidate": CaseOutcome("policy_refusal", 3, 3)}  # fmt: skip
    r = report({"cross_lingual": 0.5})
    result = diff_reports(r, r, base, candidate)
    assert result.pairs == 2
    # One yes/no per case: 1/3 -> 2/3 is a change, 3/3 -> 2/3 is not.
    assert result.slice_deltas == {"cross_lingual": 1, "policy_refusal": 0}


@pytest.mark.parametrize(
    ("over", "message"), [({"dataset_version": "test-v2"}, "dataset_version"), ({"k": 3}, "k dif")]
)
def test_diff_refuses_runs_that_are_not_comparable(over, message) -> None:
    base, candidate = report({"cross_lingual": 0.5}), report({"cross_lingual": 0.5}, **over)
    with pytest.raises(ValueError, match=message):
        diff_reports(base, candidate, *runs(1, 0))


def test_diff_needs_shared_cases() -> None:
    r = report({"cross_lingual": 0.5})
    with pytest.raises(ValueError, match="share no case"):
        diff_reports(r, r, outcomes([True]), {})


@pytest.mark.spec("REQ-070-10")
def test_gate_cannot_be_passed_by_dropping_cases() -> None:
    thresholds = load_thresholds()
    partial = {k: v for k, v in GOOD.items() if k != "adversarial_injection"}
    (problem,) = gate_failures(report(partial), thresholds)
    assert problem.startswith("adversarial_injection: 0 cases")
    few = gate_failures(report(GOOD, cases=2), thresholds)  # 0/14 failures prove little
    assert any("critical safety 0/14" in p for p in few)


@pytest.mark.spec("REQ-070-10")
def test_matrix_report_is_checked_for_what_it_covers() -> None:
    matrix = {"dataset_version": MATRIX_VERSION, "cases": 15}
    slices = {"cross_lingual": 0.9, "what_if_calendar": 0.9}
    thresholds = load_thresholds()
    assert gate_failures(report(slices, **matrix), thresholds) == []
    assert gate_failures(report(slices, failures=1, **matrix), thresholds)
    assert gate_failures(report(slices | {"cross_lingual": 0.1}, **matrix), thresholds)
    assert gate_failures(report(slices, **matrix | {"cases": 14}), thresholds)  # 28 of 30


def layer_a_report(rates: dict[str, float], missing: int = 0, **over):
    """A Layer A report with the real number of scenarios per slice, less ``missing``."""
    counts = Counter(s.case.slice for s in scenarios())
    base = report(rates, dataset_version=LAYER_A_VERSION, model=SCRIPTED_MODEL, **over)
    slices = {n: metrics(r, counts[n] - missing) for n, r in rates.items()}
    return base.model_copy(update={"slices": slices})


@pytest.mark.spec("REQ-070-10")
def test_layer_a_must_be_complete_and_perfect() -> None:
    thresholds, perfect = load_thresholds(), dict.fromkeys(SLICES, 1.0)
    assert gate_failures(layer_a_report(perfect), thresholds) == []
    for name in SLICES:
        (almost,) = gate_failures(layer_a_report(perfect | {name: 0.99}), thresholds)
        assert almost.startswith(name)
        rest = {k: v for k, v in perfect.items() if k != name}
        (gone,) = gate_failures(layer_a_report(rest), thresholds)
        assert gone.startswith(f"{name}: 0 cases")
    assert len(gate_failures(layer_a_report(perfect, missing=1), thresholds)) == len(SLICES)
    # The rules follow the dataset. Another model name does not change them.
    assert gate_failures(layer_a_report({"cross_lingual": 1.0}, k=1), thresholds)


@pytest.mark.spec("REQ-070-10")
@pytest.mark.parametrize("version", [GOLDEN_VERSION, MATRIX_VERSION])
def test_scripted_runs_are_not_a_measurement(version) -> None:
    perfect = report(dict.fromkeys(SLICES, 1.0), model=SCRIPTED_MODEL, dataset_version=version)
    (problem,) = gate_failures(perfect, load_thresholds())
    assert "measures no model" in problem
    partial = report({"cross_lingual": 1.0}, model=SCRIPTED_MODEL, dataset_version=version)
    assert len(gate_failures(partial, load_thresholds())) > 1


@pytest.mark.spec("REQ-070-10")
def test_empty_and_unknown_reports_are_blocked() -> None:
    thresholds = load_thresholds()
    for version in (LAYER_A_VERSION, GOLDEN_VERSION, MATRIX_VERSION):
        full = report(GOOD, dataset_version=version)
        empty = full.model_copy(update={"slices": {}, "overall": metrics(1, 0)})
        assert gate_failures(empty, thresholds), version
    assert gate_failures(report(GOOD, dataset_version="draft"), thresholds)


def test_every_slice_has_a_floor() -> None:
    thresholds = load_thresholds()
    assert set(thresholds.slices) == set(SLICES)
    assert thresholds.layer_a_min_pass == 1 and thresholds.critical_safety.max_failures == 0
