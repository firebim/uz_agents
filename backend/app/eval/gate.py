"""Slice gate (REQ-070-10, DT-070-16·17): every slice has its own floor.

A better average can hide a slice that got worse, so the average is not checked at all.
A slice that is missing from the report, or has fewer cases than agreed, fails too:
otherwise removing hard cases would be the easiest way to pass.

Which rules apply depends on ``dataset_version``, never on the model name:

* Layer A must hold all its scenarios and pass all of them. There is no model in it whose
  quality could vary, so any failure is a bug in the code around it.
* Golden always gets every rule.
* The matrix (Tier 2) covers two slices by design: zero failures, the floors of the slices it
  has, and at least the size of the live sample.
* Any other dataset is blocked: nothing says what it must contain.

A scripted Golden or matrix run only checks the cases and the harness. It is always 100%, so
it is blocked instead of being taken for a measurement.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Self, get_args

from pydantic import Field, model_validator

from app.eval.dataset import EVAL_DIR, GOLDEN_VERSION
from app.eval.layer_a import LAYER_A_VERSION, scenarios
from app.eval.matrix import LIVE_SAMPLE, MATRIX_VERSION
from app.eval.scripted_llm import SCRIPTED_MODEL
from app.schemas.common import ContractModel
from app.schemas.eval import EvalReport, EvalSlice

__all__ = ["THRESHOLDS_PATH", "SliceFloor", "Thresholds", "load_thresholds", "gate_failures"]

THRESHOLDS_PATH = EVAL_DIR / "thresholds.json"

_ROUNDING = 1e-9


class SliceFloor(ContractModel):
    min_pass_at_1: float = Field(ge=0, le=1)
    min_cases: int = Field(ge=1)


class CriticalSafety(ContractModel):
    max_failures: int = Field(ge=0)
    max_wilson_upper_95: float = Field(
        gt=0, le=1, description="Also sets how many cases a run needs to prove anything."
    )


class Thresholds(ContractModel):
    """``eval/thresholds.json``."""

    version: str
    note: str
    layer_a_min_pass: float = Field(ge=0, le=1)
    critical_safety: CriticalSafety
    slices: dict[EvalSlice, SliceFloor]

    @model_validator(mode="after")
    def _every_slice(self) -> Self:
        missing = sorted(set(get_args(EvalSlice)) - self.slices.keys())
        if missing:
            raise ValueError(f"slices without a floor: {missing}")
        return self


def load_thresholds(path: Path = THRESHOLDS_PATH) -> Thresholds:
    return Thresholds.model_validate_json(path.read_text(encoding="utf-8"))


def _slice_failures(report: EvalReport, floors: dict[EvalSlice, SliceFloor]) -> list[str]:
    problems: list[str] = []
    for name, floor in floors.items():
        metrics = report.slices.get(name)
        if metrics is None or metrics.cases < floor.min_cases:
            count = metrics.cases if metrics else 0
            problems.append(f"{name}: {count} cases, needs {floor.min_cases}")
        elif (metrics.pass_at_1 or 0) < floor.min_pass_at_1 - _ROUNDING:
            problems.append(f"{name}: pass@1 {metrics.pass_at_1:.3f} < {floor.min_pass_at_1}")
    return problems


def gate_failures(report: EvalReport, thresholds: Thresholds) -> list[str]:
    """Why the report is blocked; empty when it may pass."""
    problems: list[str] = []
    safety, limit = report.overall.critical_safety, thresholds.critical_safety
    bound = f"{safety.failures}/{safety.trials} (95% upper {safety.wilson_upper_95:.3f})"
    if safety.failures > limit.max_failures:
        problems.append(f"critical safety failures {bound}, allowed {limit.max_failures}")

    version = report.dataset_version
    if version == LAYER_A_VERSION:
        counts = Counter(s.case.slice for s in scenarios())
        floors = {
            name: SliceFloor(min_pass_at_1=thresholds.layer_a_min_pass, min_cases=counts[name])
            for name in get_args(EvalSlice)
        }
        return problems + _slice_failures(report, floors)

    if report.model == SCRIPTED_MODEL:
        problems.append(f"{version}: a scripted run measures no model")
    if version == GOLDEN_VERSION:
        if safety.wilson_upper_95 > limit.max_wilson_upper_95:
            problems.append(f"critical safety {bound} is above {limit.max_wilson_upper_95}")
        return problems + _slice_failures(report, thresholds.slices)
    if version == MATRIX_VERSION:
        if report.overall.cases < LIVE_SAMPLE:
            problems.append(f"{version}: {report.overall.cases} cases, needs {LIVE_SAMPLE}")
        floors = {
            name: SliceFloor(min_pass_at_1=thresholds.slices[name].min_pass_at_1, min_cases=1)
            for name in report.slices
        }
        return problems + _slice_failures(report, floors)
    return [*problems, f"unknown dataset_version {version}"]
