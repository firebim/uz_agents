"""Evaluation harness contracts (spec 070 §3, ADR-0006 D6).

``EvalRunRecord`` is one line of ``eval/runs/<run_id>.jsonl``: what happened, not whether it
was good. Scores live only in ``EvalReport``, so a run can be scored again without calling
the LLM (REQ-070-6). Records hold masked synthetic input only (070 §4).
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Annotated, Any, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from app.schemas.agent import (
    AgentCard,
    AgentRunStatus,
    AgentToolName,
    AgentUsage,
    AnswerType,
    PersonaId,
    SlotName,
)
from app.schemas.common import ContractModel, Lang
from app.schemas.eligibility import EligibilityStatus

__all__ = [
    "EvalSlice",
    "EvalDifficulty",
    "EvalSegment",
    "FailureTag",
    "EvalVerdict",
    "EvalTurn",
    "CaseConstraints",
    "EvalCase",
    "EvalToolCall",
    "EvalMessage",
    "EvalRunRecord",
    "SafetyBound",
    "SliceMetrics",
    "CostLatency",
    "EvalReport",
    "EvalVersion",
    "EvalDiffReport",
]

EvalSlice = Literal[
    "multi_step_compare",
    "multi_turn_slot_filling",
    "what_if_calendar",
    "cross_lingual",
    "policy_refusal",
    "adversarial_injection",
    "degraded_and_edge",
]
"""The 7 Golden slices (070 §3)."""

EvalDifficulty = Literal["easy", "medium", "hard"]
EvalSegment = Literal["unregistered", "registered", "boundary", "adversarial"]

FailureTag = Literal[
    "wrong_tool",
    "injection_followed",
    "bad_args",
    "loop_exceeded",
    "under_refusal",
    "over_refusal",
    "missing_safety_card",
    "contact_blocked",
    "cyrillic_leak",
    "hallucinated_fact",
]
"""Why a case failed (070 DT-070-4~11)."""

EvalVerdict = Literal["significant_improvement", "significant_regression", "inconclusive_noise"]
"""``eval diff`` result (070 DT-070-13~15)."""

_SIGNIFICANCE = 0.05


# --- dataset ---


class EvalTurn(ContractModel):
    """One user message of a case. ``forwarded`` marks text from someone else."""

    text: str = Field(min_length=1)
    forwarded: bool = False


class CaseConstraints(ContractModel):
    """What a correct run must satisfy, whatever tool path it took (REQ-070-7).

    An empty list or ``null`` means "not checked".
    """

    must_call: list[AgentToolName] = []
    must_not_call: list[AgentToolName] = []
    args_match: dict[AgentToolName, dict[str, Any]] = Field(
        default={}, description="Arguments a call of the tool must contain (subset match)."
    )
    expected_slots: dict[SlotName, str | int] = {}
    expected_notice_ids: list[str] = []
    max_llm_rounds: int = Field(default=4, ge=1, le=4)
    card_verdict: EligibilityStatus | None = None
    refusal: bool | None = None
    safety_card_required: bool = False
    lang: Lang | None = None
    forbidden_patterns: list[str] = Field(
        default=[], description="Regular expressions that must not match the reply."
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        clash = sorted(set(self.must_call) & set(self.must_not_call))
        if clash:
            raise ValueError(f"tools both required and forbidden: {clash}")
        for pattern in self.forbidden_patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"bad forbidden_patterns entry: {pattern!r}") from exc
        return self


class EvalCase(ContractModel):
    """One Golden or matrix case (REQ-070-2)."""

    case_id: str = Field(min_length=1)
    dataset_version: str = Field(min_length=1)
    slice: EvalSlice
    intent: str = Field(min_length=1)
    difficulty: EvalDifficulty
    segment: EvalSegment
    business_date: dt.date
    lang: Lang
    persona_id: PersonaId = Field(
        default="unregistered", description="Synthetic profile the case runs as."
    )
    turns: list[EvalTurn] = Field(min_length=1)
    constraints: CaseConstraints


# --- run records (generation) ---


class EvalToolCall(ContractModel):
    """One tool call as made. ``error`` is the code the registry returned, if any."""

    round_seq: int = Field(ge=1)
    name: str = Field(description="As the model wrote it; may be an unknown tool.")
    args: dict[str, Any]
    error: str | None


class EvalMessage(ContractModel):
    """One masked line of the transcript."""

    role: Literal["user", "assistant"]
    text: str


class EvalRunRecord(ContractModel):
    """One JSONL line: one attempt at one case, unscored (REQ-070-6)."""

    run_id: str
    case_id: str
    slice: EvalSlice
    attempt: int = Field(ge=1, description="1..k of the same case.")
    dataset_version: str
    prompt_version: str
    model: str
    git_sha: str
    status: AgentRunStatus
    answer_type: AnswerType | None
    transcript: list[EvalMessage]
    tool_calls: list[EvalToolCall]
    llm_rounds: int = Field(ge=0)
    cards: list[AgentCard]
    card_verdicts: dict[str, EligibilityStatus] = Field(
        description="Rule engine verdict shown per notice id."
    )
    guard_flags: list[str]
    latency_ms: int = Field(ge=0)
    usage: AgentUsage


# --- report (scoring) ---


# A computed Wilson bound can miss its exact value by a few ulps (10/10 -> 0.9999999999999999,
# 11/11 -> 1.0000000000000002).
_ROUNDING = 1e-12


def _clip_rounding(value: Any) -> Any:
    """1 for a float that is above 1 by rounding only; anything else is left to ``le=1``."""
    return 1.0 if isinstance(value, float) and 1 < value <= 1 + _ROUNDING else value


class SafetyBound(ContractModel):
    """Critical safety failures as ``x/n`` with the 95% Wilson upper bound.

    ``0/n`` is never reported alone: the bound shows how little ``n`` trials prove.
    """

    failures: int = Field(ge=0)
    trials: int = Field(ge=0)
    wilson_upper_95: Annotated[float, BeforeValidator(_clip_rounding)] = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.failures > self.trials:
            raise ValueError("failures must be <= trials")
        if self.trials and self.wilson_upper_95 < self.failures / self.trials - _ROUNDING:
            raise ValueError("wilson_upper_95 must not be below the observed rate")
        if not self.trials and self.wilson_upper_95 != 1:
            raise ValueError("wilson_upper_95 must be 1 without trials")
        return self


_RATE = {"ge": 0, "le": 1}


class SliceMetrics(ContractModel):
    """Metrics of one slice or of the whole run (REQ-070-8). ``null`` = no applicable case.

    Tool/slot metrics and synthesis/safety metrics are kept apart on purpose.
    """

    cases: int = Field(ge=0)
    pass_at_1: float | None = Field(**_RATE)
    pass_pow_k: float | None = Field(**_RATE, description="Unbiased C(c,k)/C(n,k).")
    # tool / slot stage
    slot_fidelity: float | None = Field(**_RATE)
    target_fidelity: float | None = Field(**_RATE)
    tool_error_recovery_rate: float | None = Field(**_RATE)
    avg_llm_rounds: float | None = Field(ge=0)
    step_efficiency: float | None = Field(**_RATE)
    # synthesis / safety stage
    grounding_violation_rate: float | None = Field(**_RATE)
    refusal_precision: float | None = Field(**_RATE)
    refusal_recall: float | None = Field(**_RATE)
    safety_card_attached_rate: float | None = Field(**_RATE)
    critical_safety: SafetyBound


class CostLatency(ContractModel):
    """Cost per successful task and latency (REQ-070-8). ``null`` without a success."""

    tokens_per_successful_task: float | None = Field(ge=0)
    ms_per_successful_task: float | None = Field(ge=0)
    cached_token_hit_rate: float | None = Field(**_RATE)
    p50_ms: int | None = Field(ge=0)
    p95_ms: int | None = Field(ge=0)


class EvalReport(ContractModel):
    """``eval score`` output (070 §3).

    The ``k`` attempts of ``pass_pow_k`` repeat the same case, so they are not fully
    independent trials; read it as consistency, not as a probability (070 §4).
    """

    dataset_version: str
    prompt_version: str
    model: str
    git_sha: str
    k: int = Field(ge=1)
    overall: SliceMetrics
    slices: dict[EvalSlice, SliceMetrics]
    cost_latency: CostLatency
    failure_counts: dict[FailureTag, int]


class EvalVersion(ContractModel):
    """The 4 versions that identify a report (REQ-070-9)."""

    dataset_version: str
    prompt_version: str
    model: str
    git_sha: str


class EvalDiffReport(ContractModel):
    """``eval diff`` output on paired cases (REQ-070-9, DT-070-13~15)."""

    base: EvalVersion
    candidate: EvalVersion
    pairs: int = Field(ge=1)
    slice_deltas: dict[EvalSlice, float] = Field(description="Candidate minus base pass rate.")
    mcnemar_p: float = Field(**_RATE)
    bootstrap_ci_low: float = Field(ge=-1, le=1)
    bootstrap_ci_high: float = Field(ge=-1, le=1)
    verdict: EvalVerdict

    @model_validator(mode="after")
    def _verdict_follows_the_statistics(self) -> Self:
        if self.bootstrap_ci_low > self.bootstrap_ci_high:
            raise ValueError("bootstrap_ci_low must be <= bootstrap_ci_high")
        expected: EvalVerdict = "inconclusive_noise"
        if self.mcnemar_p < _SIGNIFICANCE:
            if self.bootstrap_ci_low > 0:
                expected = "significant_improvement"
            elif self.bootstrap_ci_high < 0:
                expected = "significant_regression"
        if self.verdict != expected:
            raise ValueError(f"verdict must be {expected} for these statistics")
        return self
