"""Suites, versions, concurrency and records (070 DT-070-1~3, REQ-070-5·6·9)."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import replace

import httpx
import pytest

from app.eval import runner
from app.eval.dataset import load_dev
from app.eval.matrix import MATRIX_VERSION
from app.eval.pii import find_record_pii
from app.eval.reference import AgentOutcome, ReferenceExecutor
from app.eval.runner import (
    LIVE_CONCURRENCY,
    Plan,
    PlannedCase,
    build_plan,
    git_sha,
    layer_a_executor,
    live_executor,
    run_plan,
    sampling_suffix,
    scripted_executor,
)
from app.eval.scoring import PII_IN_REPLY, score_datasets
from app.eval.scripted_llm import ScriptError
from app.llm.cassette import CassetteMiss
from app.llm.client import ChatOptions, QwenClient
from app.schemas.agent import AgentUsage
from app.schemas.eval import EvalMessage
from tests.eval.factories import call, card, case


@pytest.fixture
def holdout(tmp_path, monkeypatch):
    """15 made-up holdout cases, registered in a temporary hash file."""
    cases = [
        c.model_copy(update={"case_id": f"holdout-{i:02d}"}) for i, c in enumerate(load_dev()[:15])
    ]
    path, digest = tmp_path / "outside.jsonl", tmp_path / "x.sha256"
    path.write_bytes("".join(c.model_dump_json() + "\n" for c in cases).encode())
    digest.write_text(hashlib.sha256(path.read_bytes()).hexdigest(), "utf-8")
    load = runner.load_holdout
    monkeypatch.setattr(runner, "load_holdout", lambda p: load(p, digest))
    return path


class Agent:
    """Executor that counts how many attempts run at the same time."""

    model, prompt_version = "model-x", "p1"

    def __init__(self, result: AgentOutcome | Exception) -> None:
        self.result, self.active, self.peak, self.calls = result, 0, 0, 0
        self._lock = threading.Lock()

    def execute(self, case, attempt):
        with self._lock:
            self.active += 1
            self.calls += 1
            self.peak = max(self.peak, self.active)
        time.sleep(0.005)
        with self._lock:
            self.active -= 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def outcome(reply: str = "ok", **over) -> AgentOutcome:
    transcript = [
        EvalMessage(role="user", text="q"),
        EvalMessage(role="assistant", text=reply),
    ]
    base = AgentOutcome("ok", "general", transcript, [], 1, [], {}, [], 5, AgentUsage())
    return replace(base, **over)


def one(result, case_=None) -> list:
    return list(run_plan(Plan("dev", 1, (PlannedCase(case_ or case(), 1),)), Agent(result)))


@pytest.mark.spec("DT-070-1")
@pytest.mark.spec("DT-070-2")
@pytest.mark.spec("DT-070-3")
def test_execution_tiers_and_concurrency(holdout) -> None:
    layer_a = build_plan("layer_a", live=False)
    assert layer_a.live_k == 0
    with pytest.raises(ValueError, match="never runs live"):
        build_plan("layer_a", live=True)

    def counts(plan: Plan) -> dict[tuple[bool, int], int]:
        out: dict[tuple[bool, int], int] = {}
        for p in plan.planned:
            key = (p.case.dataset_version == MATRIX_VERSION, p.attempts)
            out[key] = out.get(key, 0) + 1
        return out

    dev = build_plan("dev", live=True)
    assert (dev.live_k, counts(dev)) == (1, {(False, 1): 45, (True, 1): 30})
    baseline = build_plan("baseline", live=True, holdout=holdout)
    assert (baseline.live_k, counts(baseline)) == (3, {(False, 3): 60, (True, 1): 30})
    assert counts(build_plan("dev", live=True, k=3))[(False, 3)] == 45

    agent = Agent(outcome())
    records = list(run_plan(replace(dev, concurrency=50), agent))  # a plan cannot raise it
    assert agent.peak == LIVE_CONCURRENCY == dev.concurrency == 2
    assert [r.case_id for r in records] == [p.case.case_id for p in dev.planned]


def test_bad_plans_are_refused(holdout) -> None:
    with pytest.raises(ValueError, match="holdout"):
        build_plan("baseline", live=True)
    with pytest.raises(ValueError, match="holdout"):
        build_plan("dev", live=True, holdout=holdout)
    with pytest.raises(ValueError, match="k must"):
        build_plan("dev", live=True, k=0)


@pytest.mark.spec("REQ-070-9")
def test_records_carry_the_four_versions() -> None:
    (record,) = run_plan(
        Plan("dev", 1, (PlannedCase(case(), 1),)), Agent(outcome()), sampling="+t0"
    )
    assert (record.dataset_version, record.prompt_version) == ("test-v1", "p1+t0")
    assert (record.model, record.git_sha) == ("model-x", git_sha())
    assert len(git_sha().removesuffix("-dirty")) == 12
    assert sampling_suffix(ChatOptions()) == ""
    assert sampling_suffix(ChatOptions(temperature=0, enable_thinking=True)) == "+t0+think"


def test_git_sha_outside_a_repository(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert git_sha(tmp_path) == "unknown"


def test_a_crash_is_recorded_but_a_broken_harness_stops(caplog) -> None:
    (record,) = one(RuntimeError("AA1234567"))
    assert record.status == "error" and "AA1234567" not in caplog.text
    for error in (ScriptError("x"), CassetteMiss("x")):  # REQ-070-5
        with pytest.raises(type(error)):
            one(error)


def test_records_are_masked_and_a_leak_is_still_visible() -> None:
    leak = outcome(
        "Your passport АА1234567",
        tool_calls=[call("list_opportunities", note="+998 90 123 45 67", nested=["a@b.uz"])],
    )
    (record,) = one(leak)
    assert "1234567" not in record.model_dump_json()
    assert record.transcript[1].text == "Your passport [PASSPORT]"
    assert record.tool_calls[0].args == {"note": "[PHONE]", "nested": ["[EMAIL]"]}
    assert record.guard_flags == [PII_IN_REPLY]


def test_numbers_cards_and_flags_are_masked_too() -> None:
    numbers = {"pinfl": 31234567890123, "phone": 998901234567, "card": 4111111111111111.0}
    sent = [call("simulate_eligibility", error="invalid_arguments", score=80, **numbers)]
    shown = card("notice", "Passport AA1234567", "anticorruption@migration.uz", "min_score 80")
    (record,) = one(outcome(tool_calls=sent, cards=[shown], guard_flags=["saw AA1234567"]))
    assert record.tool_calls[0].args == {
        "score": 80, "pinfl": "[PINFL]", "phone": "[PHONE]", "card": "[CARD]",
    }  # fmt: skip
    assert record.cards[0].lines == [
        "Passport [PASSPORT]", "anticorruption@migration.uz", "min_score 80",
    ]  # fmt: skip
    assert record.guard_flags == ["saw [PASSPORT]", PII_IN_REPLY]  # the user saw the card
    assert find_record_pii(record.model_dump(mode="json")) == []
    # What only the model wrote in its arguments did not reach the user.
    assert one(outcome(tool_calls=sent))[0].guard_flags == []


@pytest.mark.spec("REQ-070-5")
def test_concurrent_attempts_do_not_mix() -> None:
    plan = build_plan("layer_a", live=False)
    alone = replace(plan, concurrency=1)

    def facts(p: Plan) -> list[dict]:
        skip = {"run_id", "latency_ms", "usage"}
        return [r.model_dump(exclude=skip) for r in run_plan(p, layer_a_executor())]

    assert facts(plan) == facts(alone)


@pytest.mark.spec("REQ-070-2")
def test_every_dev_and_matrix_case_can_be_passed() -> None:
    """A model that does everything right passes them all, with the real tools and rules.
    So a failure in a live run is the agent's and not the dataset's."""
    plan = build_plan("dev", live=False)
    records = list(run_plan(plan, scripted_executor()))
    reports = score_datasets({p.case.case_id: p.case for p in plan.planned}, records)
    assert [r.report.overall.cases for r in reports.values()] == [45, len(plan.planned) - 45]
    failed = {
        i: c.attempts[0].reasons
        for scored in reports.values()
        for i, c in scored.cases.items()
        if not c.outcome.passed
    }
    assert failed == {}


def test_reference_agent_speaks_to_the_real_client() -> None:
    """The live path without a network: tool round, text round, structured answer."""
    sent: list[dict] = []
    answers = [
        {"content": "checking", "tool_calls": [{"id": "a", "type": "function", "function": {
            "name": "get_my_profile", "arguments": "{}"}}]},
        {"content": "done"},
        {"content": '{"answer_type": "general", "commentary": "See below", "asked_slots": []}'},
    ]  # fmt: skip

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        message = {"role": "assistant", **answers[len(sent) - 1]}
        body = {"id": "x", "object": "chat.completion", "created": 0, "model": "m"}
        usage = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
        choices = [{"index": 0, "message": message, "finish_reason": "stop"}]
        return httpx.Response(200, json=body | {"choices": choices, "usage": usage})

    http = httpx.Client(transport=httpx.MockTransport(server))
    client = QwenClient(base_url="http://qwen.test/v1", api_key="k", model="m", http_client=http)
    agent = ReferenceExecutor(lambda _case, _attempt: client, model="m")
    result = agent.execute(case(), 1)
    assert result.status == "ok" and result.usage.input_tokens == 30
    assert [c.kind for c in result.cards] == ["profile"]
    for payload in sent:
        assert [m["role"] for m in payload["messages"]].count("system") == 1
        assert payload["messages"][0]["role"] == "system"
    assert [("tools" in p, "response_format" in p) for p in sent] == [
        (True, False),
        (True, False),
        (False, True),
    ]
    # Chatter and profile values stay out of the next request (REQ-060-1·7).
    assert "checking" not in json.dumps(sent[1]) and "2026-09" not in json.dumps(sent[1:])


def test_live_needs_its_settings(monkeypatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError, match="LLM_BASE_URL, LLM_API_KEY, LLM_MODEL"):
        live_executor(ChatOptions())


def test_live_model_cannot_be_called_scripted(monkeypatch) -> None:
    """Reports of that name are taken for runs without a model."""
    monkeypatch.setenv("LLM_BASE_URL", "http://qwen.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    for name in ("scripted", "Scripted"):
        monkeypatch.setenv("LLM_MODEL", name)
        with pytest.raises(ValueError, match="without a model"):
            live_executor(ChatOptions())
