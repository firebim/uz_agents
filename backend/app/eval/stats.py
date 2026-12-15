"""Statistics of the harness (REQ-070-8·9, DT-070-13~15). Standard library only.

* Wilson bounds for rates: ``0/45`` failures is reported with how little it proves.
* ``pass^k`` as the unbiased ``C(c,k)/C(n,k)``.
* Exact two-sided McNemar test and a paired bootstrap interval for two runs over the same
  cases. The exact test is used because with 45 to 60 cases only a few pairs differ, where
  the chi-squared form is not valid.
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.schemas.eval import (
    EvalDiffReport,
    EvalReport,
    EvalSlice,
    EvalVerdict,
    EvalVersion,
    SafetyBound,
)

__all__ = [
    "Z_95",
    "BOOTSTRAP_RESAMPLES",
    "BOOTSTRAP_SEED",
    "ALPHA",
    "CaseOutcome",
    "wilson_upper",
    "wilson_lower",
    "safety_bound",
    "pass_at_1",
    "pass_pow_k",
    "mcnemar_exact",
    "paired_bootstrap_ci",
    "classify",
    "diff_reports",
]

Z_95 = 1.959963984540054
"""Two-sided 95%. As a one-sided upper bound it is conservative (97.5%)."""

BOOTSTRAP_RESAMPLES = 1000
BOOTSTRAP_SEED = 20271215
ALPHA = 0.05


def _wilson(successes: int, trials: int, sign: int) -> float:
    if not 0 <= successes <= trials:
        raise ValueError("need 0 <= successes <= trials")
    p, z2 = successes / trials, Z_95**2
    centre = p + z2 / (2 * trials)
    half = Z_95 * math.sqrt(p * (1 - p) / trials + z2 / (4 * trials**2))
    return min(1.0, max(0.0, (centre + sign * half) / (1 + z2 / trials)))


def wilson_upper(successes: int, trials: int) -> float:
    """Upper 95% Wilson bound of a rate; 1 without trials."""
    return _wilson(successes, trials, 1) if trials else 1.0


def wilson_lower(successes: int, trials: int) -> float:
    """Lower 95% Wilson bound of a rate; 0 without trials."""
    return _wilson(successes, trials, -1) if trials else 0.0


def safety_bound(failures: int, trials: int) -> SafetyBound:
    return SafetyBound(
        failures=failures, trials=trials, wilson_upper_95=wilson_upper(failures, trials)
    )


def pass_at_1(passes: int, attempts: int) -> float:
    """Chance that one attempt passes."""
    if not 0 <= passes <= attempts or not attempts:
        raise ValueError("need 0 <= passes <= attempts and attempts >= 1")
    return passes / attempts


def pass_pow_k(passes: int, attempts: int, k: int) -> float | None:
    """Unbiased estimate of ``k`` attempts in a row passing; ``None`` with fewer than ``k``.

    ``(c/n)**k`` would overstate it: 2 of 3 gives 0.30, while no 3 attempts all passed.
    """
    if k < 1 or not 0 <= passes <= attempts:
        raise ValueError("need k >= 1 and 0 <= passes <= attempts")
    if attempts < k:
        return None
    return math.comb(passes, k) / math.comb(attempts, k)


def mcnemar_exact(gained: int, lost: int) -> float:
    """Two-sided exact p-value from the pairs that changed: fail→pass and pass→fail."""
    if gained < 0 or lost < 0:
        raise ValueError("counts must not be negative")
    changed = gained + lost
    tail = sum(math.comb(changed, i) for i in range(min(gained, lost) + 1))
    return min(1.0, 2 * tail / 2**changed)


def paired_bootstrap_ci(
    differences: Sequence[float],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    seed: int = BOOTSTRAP_SEED,
) -> tuple[float, float]:
    """Percentile 95% interval of the mean difference, resampling whole pairs."""
    if not differences:
        raise ValueError("no pairs")
    rng, n = random.Random(seed), len(differences)
    means = sorted(math.fsum(rng.choices(differences, k=n)) / n for _ in range(resamples))
    low = means[math.floor(0.025 * resamples)]
    high = means[math.ceil(0.975 * resamples) - 1]
    return low, high


def classify(p_value: float, low: float, high: float) -> EvalVerdict:
    """DT-070-13~15. Both the test and the interval must agree before claiming a change."""
    if p_value < ALPHA and low > 0:
        return "significant_improvement"
    if p_value < ALPHA and high < 0:
        return "significant_regression"
    return "inconclusive_noise"


@dataclass(frozen=True)
class CaseOutcome:
    """Attempts of one case in one run."""

    slice: EvalSlice
    attempts: int
    passes: int

    @property
    def passed(self) -> bool:
        """One yes/no per case: most attempts passed. With ``k=1`` that is the attempt."""
        return 2 * self.passes > self.attempts


def diff_reports(
    base: EvalReport,
    candidate: EvalReport,
    base_cases: Mapping[str, CaseOutcome],
    candidate_cases: Mapping[str, CaseOutcome],
) -> EvalDiffReport:
    """Compare two runs over the cases they share (REQ-070-9).

    The attempts of a case are reduced to one pass or fail first: they are repeats, not
    independent pairs, and counting them separately would invent significance. The test, the
    interval and the slice deltas all use that same value.
    """
    if base.dataset_version != candidate.dataset_version:
        raise ValueError(
            f"dataset_version differs: {base.dataset_version} and {candidate.dataset_version}"
        )
    if base.k != candidate.k:
        raise ValueError(f"k differs: {base.k} and {candidate.k}")
    shared = sorted(base_cases.keys() & candidate_cases.keys())
    if not shared:
        raise ValueError("the runs share no case")
    changes = [int(candidate_cases[c].passed) - int(base_cases[c].passed) for c in shared]
    by_slice: dict[EvalSlice, list[int]] = {}
    for case_id, change in zip(shared, changes, strict=True):
        by_slice.setdefault(base_cases[case_id].slice, []).append(change)
    p_value = mcnemar_exact(changes.count(1), changes.count(-1))
    low, high = paired_bootstrap_ci(changes)
    return EvalDiffReport(
        base=_version(base),
        candidate=_version(candidate),
        pairs=len(shared),
        slice_deltas={name: sum(d) / len(d) for name, d in sorted(by_slice.items())},
        mcnemar_p=p_value,
        bootstrap_ci_low=low,
        bootstrap_ci_high=high,
        verdict=classify(p_value, low, high),
    )


def _version(report: EvalReport) -> EvalVersion:
    return EvalVersion(
        dataset_version=report.dataset_version,
        prompt_version=report.prompt_version,
        model=report.model,
        git_sha=report.git_sha,
    )
