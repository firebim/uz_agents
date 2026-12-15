"""``docs/contracts/`` and ``web/src/types/contracts.ts`` are generated from
``backend/app/schemas/`` and must be up to date (constitution 7, 000 §3.6)."""

from __future__ import annotations

import importlib.util
import json
import math
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.schemas import agent
from app.schemas import eval as eval_schemas
from app.schemas.extraction import LlmExtraction
from tests.conftest import REPO_ROOT

SCRIPT = REPO_ROOT / "backend" / "scripts" / "contracts.py"

# 000 §3.5 secrets (REQ-000-25).
SECRET_ENV_NAMES = [
    "DATABASE_URL",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_WEBHOOK_SECRET",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "ADMIN_TOKEN",
    "ADMIN_TELEGRAM_IDS",
    "DEMO_TELEGRAM_IDS",
    "TRACE_HMAC_KEY",
]


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("contracts_script", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def script() -> ModuleType:
    return _load_script()


def test_generated_contracts_are_up_to_date(script: ModuleType) -> None:
    outputs = script.build_outputs()
    assert set(outputs) == {script.SCHEMAS_JSON, script.LLM_SCHEMA_JSON, script.CONTRACTS_TS}
    stale = [p.relative_to(REPO_ROOT).as_posix() for p in script.stale_files(outputs)]
    assert not stale, f"stale contracts {stale}: cd backend && uv run python scripts/contracts.py"
    assert script.main(["--check"]) == 0


def test_generation_is_deterministic(script: ModuleType) -> None:
    assert script.build_outputs() == script.build_outputs()


@pytest.mark.spec("REQ-010-7")
def test_llm_schema_snapshot_is_the_model_schema(script: ModuleType) -> None:
    on_disk = json.loads(Path(script.LLM_SCHEMA_JSON).read_text(encoding="utf-8"))
    assert on_disk == LlmExtraction.model_json_schema()


def test_every_contract_model_is_in_schemas_json(script: ModuleType) -> None:
    schemas = json.loads(Path(script.SCHEMAS_JSON).read_text(encoding="utf-8"))
    names = [n for names in schemas["x-modules"].values() for n in names]
    assert len(names) == len(set(names))
    assert set(names) <= set(schemas["$defs"])
    for required in (
        "ConfigResponse",
        "HealthResponse",
        "LlmExtraction",
        "NoticeForRules",
        "NoticeDetail",
        "Opportunity",
        "AlertIntent",
        "NotifyStatus",
        "SentAlert",
        "NoticeTrace",
        "DashboardResponse",
        # 060 §3.2
        "AgentCommentary",
        "AgentCard",
        "AgentChatRequest",
        "AgentChatResponse",
        "PlaygroundChatRequest",
        "PlaygroundChatResponse",
        "AgentRunSummary",
        "AgentTraceDetail",
        "AgentMetricsResponse",
        # 070 §3
        "EvalCase",
        "CaseConstraints",
        "EvalRunRecord",
        "SliceMetrics",
        "SafetyBound",
        "EvalReport",
        "EvalDiffReport",
    ):
        assert required in names
    ts = Path(script.CONTRACTS_TS).read_text(encoding="utf-8")
    for name in names:
        assert re.search(rf"^export (interface|type) {name}\b", ts, re.M), name


@pytest.mark.spec("REQ-000-25")
def test_contracts_carry_no_secrets(script: ModuleType) -> None:
    for path, text in script.build_outputs().items():
        for name in SECRET_ENV_NAMES:
            assert name not in text, f"{name} in {path.name}"
        lowered = text.lower()
        for word in ("api_key", "bot_token", "password", "webhook_secret", "admin_token"):
            assert word not in lowered, f"{word} in {path.name}"


# --- invariants of the 060/070 contracts ---


def _commentary(**changes: Any) -> dict[str, Any]:
    return {"answer_type": "general", "commentary": "", "asked_slots": [], **changes}


def _run(**changes: Any) -> dict[str, Any]:
    return {
        "trace_id": "t1",
        "started_at": "2027-07-04T03:00:00Z",
        "mode": "playground",
        "channel": "playground",
        "business_date": "2027-07-04",
        "lang": "uz",
        "model": "m",
        "prompt_version": "v0",
        "status": "ok",
        "answer_type": "general",
        "guard_flags": ["pii_phone"],
        "error_code": None,
        "total_ms": 10,
        "usage": {},
        **changes,
    }


def _trace(mode: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    step = {
        "seq": 0,
        "round_seq": 1,
        "kind": "tool",
        "name": "list_opportunities",
        "status": "ok",
        "duration_ms": 1,
        "attrs": {},
        "payload": payload,
    }
    return {"run": _run(mode=mode), "steps": [step]}


def _card(**changes: Any) -> dict[str, Any]:
    card = {
        "kind": "notice",
        "lang": "uz",
        "source_label": None,
        "source_url": "https://gov.uz/x",
        "lines": [],
        "no_brokerage": "x",
        "demo_clock": None,
    }
    return {**card, **changes}


def _diff(p: float, low: float, high: float, verdict: str) -> dict[str, Any]:
    version = {"dataset_version": "1", "prompt_version": "v0", "model": "m", "git_sha": "a"}
    return {
        "base": version,
        "candidate": version,
        "pairs": 60,
        "slice_deltas": {"policy_refusal": 0.1},
        "mcnemar_p": p,
        "bootstrap_ci_low": low,
        "bootstrap_ci_high": high,
        "verdict": verdict,
    }


GOOD = [
    (agent.AgentCommentary, _commentary(answer_type="clarify", asked_slots=["industry"])),
    (agent.AgentTraceDetail, _trace("prod", None)),
    (agent.AgentTraceDetail, _trace("demo", {"text": "masked"})),
    (agent.AgentCard, _card()),
    (agent.AgentCard, _card(kind="fraud", source_url=None)),
    (agent.CalendarProposal, {"notice_id": "n", "callback_data": "c" * 64}),
    (eval_schemas.SafetyBound, {"failures": 0, "trials": 60, "wilson_upper_95": 0.06}),
    (eval_schemas.SafetyBound, {"failures": 0, "trials": 0, "wilson_upper_95": 1}),
    (eval_schemas.CaseConstraints, {"must_call": ["get_notice_detail"], "refusal": False}),
    (eval_schemas.EvalDiffReport, _diff(0.01, 0.02, 0.2, "significant_improvement")),
    (eval_schemas.EvalDiffReport, _diff(0.01, -0.2, -0.02, "significant_regression")),
    (eval_schemas.EvalDiffReport, _diff(0.3, -0.1, 0.2, "inconclusive_noise")),
]
BAD = [
    (agent.AgentCommentary, _commentary(asked_slots=["industry"])),
    (agent.AgentCommentary, _commentary(answer_type="clarify", asked_slots=["passport"])),
    (agent.AgentCommentary, _commentary(verdict="eligible")),
    (agent.AgentTraceDetail, _trace("prod", {"text": "x"})),  # DT-060-27
    (agent.AgentRunSummary, _run(guard_flags=["call +998901234567"])),
    (agent.AgentCard, _card(source_url=None)),  # constitution 4
    (agent.CalendarProposal, {"notice_id": "n", "callback_data": "c" * 65}),
    (agent.AgentChatRequest, {"message": "hi", "user_id": 1}),  # constitution 11
    (eval_schemas.SafetyBound, {"failures": 2, "trials": 1, "wilson_upper_95": 1}),
    (eval_schemas.SafetyBound, {"failures": 1, "trials": 2, "wilson_upper_95": 0.4}),
    (
        eval_schemas.CaseConstraints,
        {"must_call": ["get_my_profile"], "must_not_call": ["get_my_profile"]},
    ),
    (eval_schemas.CaseConstraints, {"forbidden_patterns": ["("]}),
    (eval_schemas.EvalDiffReport, _diff(0.3, -0.1, 0.2, "significant_improvement")),
    (eval_schemas.EvalDiffReport, _diff(0.01, 0.2, 0.1, "significant_improvement")),
]


@pytest.mark.parametrize(("model", "data"), GOOD)
def test_agent_and_eval_contracts_accept(model: type[BaseModel], data: dict[str, Any]) -> None:
    parsed = model.model_validate(data)
    assert model.model_validate_json(parsed.model_dump_json()) == parsed


@pytest.mark.parametrize(("model", "data"), BAD)
def test_agent_and_eval_contracts_reject(model: type[BaseModel], data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(data)


@pytest.mark.spec("REQ-060-9")
def test_rejected_chat_text_is_not_in_the_error() -> None:
    body = {"message": "AA1234567 " * 500, "lang": "uz"}
    with pytest.raises(ValidationError) as err:
        agent.AgentChatRequest.model_validate(body)
    assert "AA1234567" not in str(err.value)


def _wilson_upper(failures: int, n: int, z: float = 1.959963984540054) -> float:
    p = failures / n
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (p + z * z / (2 * n) + spread) / (1 + z * z / n)


def test_wilson_bound_tolerates_rounding_only() -> None:
    """With ``failures == trials`` the bound is 1, give or take an ulp (r1 S5)."""
    off = 0
    for n in range(1, 301):
        for failures in (0, n // 2, n - 1, n):
            bound = _wilson_upper(failures, n)
            parsed = eval_schemas.SafetyBound(failures=failures, trials=n, wilson_upper_95=bound)
            assert parsed.wilson_upper_95 == min(bound, 1)
        off += _wilson_upper(n, n) != 1
    assert off  # the case is real
    for value in (0.9999999999999999, 1.0000000000000002):
        eval_schemas.SafetyBound(failures=10, trials=10, wilson_upper_95=value)
    for value in (0.999999, 1.000001, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            eval_schemas.SafetyBound(failures=10, trials=10, wilson_upper_95=value)
