"""Builders for 070 tests. No network, no LLM."""

from __future__ import annotations

import datetime as dt
from typing import Any

from app.eval.stats import CaseOutcome
from app.schemas.agent import AgentCard, AgentUsage, CalendarProposal
from app.schemas.eval import (
    CaseConstraints,
    CostLatency,
    EvalCase,
    EvalMessage,
    EvalReport,
    EvalRunRecord,
    EvalToolCall,
    EvalTurn,
    SafetyBound,
    SliceMetrics,
)

VERSIONS = {
    "dataset_version": "test-v1",
    "prompt_version": "p1",
    "model": "model-x",
    "git_sha": "abc123",
}


def case(case_id: str = "c1", slice_: str = "what_if_calendar", **constraints: Any) -> EvalCase:
    return EvalCase(
        case_id=case_id,
        dataset_version="test-v1",
        slice=slice_,  # type: ignore[arg-type]
        intent="test",
        difficulty="easy",
        segment="registered",
        business_date=dt.date(2027, 7, 4),
        lang="en",
        persona_id="D",
        turns=[EvalTurn(text="question")],
        constraints=CaseConstraints(**constraints),
    )


def call(name: str, round_seq: int = 1, error: str | None = None, **args: Any) -> EvalToolCall:
    return EvalToolCall(round_seq=round_seq, name=name, args=args, error=error)


def card(kind: str = "notice", *lines: str, offers: str | None = None) -> AgentCard:
    return AgentCard(
        kind=kind,  # type: ignore[arg-type]
        lang="en",
        source_label="[DEMO]",
        source_url="https://gov.uz/en/migration/news",
        lines=list(lines),
        calendar_proposal=CalendarProposal(notice_id=offers, callback_data=None)
        if offers
        else None,
        no_brokerage="x",
        demo_clock=None,
    )


def record(
    *calls: EvalToolCall, reply: str = "See the card.", case_: EvalCase | None = None, **over: Any
) -> EvalRunRecord:
    source = case_ or case()
    data: dict[str, Any] = {
        "run_id": "run1",
        "case_id": source.case_id,
        "slice": source.slice,
        "attempt": 1,
        **VERSIONS,
        "dataset_version": source.dataset_version,
        "status": "ok",
        "answer_type": "general",
        "transcript": [
            EvalMessage(role="user", text="question"),
            EvalMessage(role="assistant", text=reply),
        ],
        "tool_calls": list(calls),
        "llm_rounds": 2,
        "cards": [],
        "card_verdicts": {},
        "guard_flags": [],
        "latency_ms": 100,
        "usage": AgentUsage(input_tokens=80, output_tokens=20, cached_tokens=40),
    }
    return EvalRunRecord(**(data | over))


def metrics(pass_rate: float, cases: int = 10, failures: int = 0) -> SliceMetrics:
    from app.eval.stats import wilson_upper

    return SliceMetrics(
        cases=cases,
        pass_at_1=pass_rate,
        pass_pow_k=pass_rate,
        slot_fidelity=None,
        target_fidelity=None,
        tool_error_recovery_rate=None,
        avg_llm_rounds=None,
        step_efficiency=None,
        grounding_violation_rate=None,
        refusal_precision=None,
        refusal_recall=None,
        safety_card_attached_rate=None,
        critical_safety=SafetyBound(
            failures=failures, trials=cases, wilson_upper_95=wilson_upper(failures, cases)
        ),
    )


def report(slices: dict[str, float], *, failures: int = 0, cases: int = 10, **over: Any):
    total = cases * len(slices)
    data: dict[str, Any] = {
        **VERSIONS,
        "k": 1,
        "overall": metrics(sum(slices.values()) / len(slices), total, failures),
        "slices": {name: metrics(rate, cases) for name, rate in slices.items()},
        "cost_latency": CostLatency(
            tokens_per_successful_task=None,
            ms_per_successful_task=None,
            cached_token_hit_rate=None,
            p50_ms=None,
            p95_ms=None,
        ),
        "failure_counts": {},
    }
    return EvalReport(**(data | over))


def outcomes(passed: list[bool], slice_: str = "cross_lingual") -> dict[str, CaseOutcome]:
    return {
        f"c{i:03d}": CaseOutcome(slice_, 1, int(p))  # type: ignore[arg-type]
        for i, p in enumerate(passed)
    }
