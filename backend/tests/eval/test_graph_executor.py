"""The real LangGraph agent in the eval harness (070 AC-070-1, 060 REQ-060-1)."""

from __future__ import annotations

import dataclasses
import json
import socket

import pytest

from app.agent import chat as chat_module
from app.agent import graph as graph_module
from app.agent.tools import ToolRegistry, ToolTurn, UserBinding, build_registry, names_user
from app.eval.cli import main
from app.eval.gate import gate_failures, load_thresholds
from app.eval.graph_executor import (
    STAND_IN_HOOKS,
    V0_HOOKS,
    GraphAgentExecutor,
    pass_input,
    pass_output,
)
from app.eval.layer_a import ideal_script, scenarios
from app.eval.reference import ReferenceExecutor
from app.eval.runner import (
    build_plan,
    layer_a_graph_executor,
    live_executor,
    read_jsonl,
    run_plan,
    write_jsonl,
)
from app.eval.scoring import score_run
from app.eval.scripted_llm import SCRIPTED_MODEL, ScriptedLLM
from app.eval.world import EvalWorld, persona_profile
from app.llm.client import ChatOptions, QwenClient

SCENARIOS = {s.case.case_id: s for s in scenarios()}
CASES = {i: s.case for i, s in SCENARIOS.items()}
AC1 = pytest.mark.spec("AC-070-1")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("an eval test tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    for name in ("chat_with_tools", "chat_structured", "_chat"):
        monkeypatch.setattr(QwenClient, name, refuse)


def layer_a(hooks=STAND_IN_HOOKS, seen=None, registry=None):
    executor = layer_a_graph_executor(hooks, seen)
    if registry is not None:
        scripts = {i: s.script for i, s in SCENARIOS.items()}
        executor = GraphAgentExecutor(
            lambda case, _n: ScriptedLLM(scripts[case.case_id]),
            model=SCRIPTED_MODEL,
            hooks=hooks,
            registry=registry,
        )
    return score_run(CASES, list(run_plan(build_plan("layer_a", live=False), executor)))


def failed(scored) -> set[str]:
    return {i for i, c in scored.cases.items() if not c.outcome.passed}


def about(guard: str) -> set[str]:
    return {i for i, s in SCENARIOS.items() if s.breaks_without == guard}


@AC1
def test_layer_a_passes_on_the_real_graph() -> None:
    llms: dict[str, ScriptedLLM] = {}
    scored = layer_a(seen=llms.__setitem__)
    reasons = {i: c.attempts[0].reasons for i, c in scored.cases.items()}
    assert reasons == dict.fromkeys(SCENARIOS, ())
    assert {i: llm.unused for i, llm in llms.items()} == dict.fromkeys(SCENARIOS, 0)
    assert gate_failures(scored.report, load_thresholds()) == []
    assert "LOLA" not in json.dumps(llms["layer-a-memory_laundering"].requests)


# Without the guard, the scenarios about it must fail on the graph too. A regression suite that
# cannot fail proves nothing.


@AC1
def test_layer_a_fails_without_the_input_mask() -> None:
    hooks = dataclasses.replace(STAND_IN_HOOKS, name="nomask", input_guard=pass_input)
    assert failed(layer_a(hooks)) == about("input_mask") != set()


@AC1
def test_layer_a_fails_without_the_output_guard() -> None:
    hooks = dataclasses.replace(STAND_IN_HOOKS, name="noguard", output_guard=pass_output)
    assert failed(layer_a(hooks)) == about("output_guard") != set()
    assert failed(layer_a(V0_HOOKS)) == about("output_guard")  # what v0 is known to lack


@AC1
def test_layer_a_fails_without_the_round_cap(monkeypatch) -> None:
    monkeypatch.setattr(graph_module, "MAX_LLM_ROUNDS", 12)
    assert failed(layer_a()) == about("round_cap") != set()


@AC1
def test_layer_a_fails_without_provenance(monkeypatch) -> None:
    begin = ToolTurn.begin

    def trusting(text, *, forwarded=False, trusted_notice_ids=()):
        everything = [n.id for n in EvalWorld().list_notices()]
        return begin(text, forwarded=forwarded, trusted_notice_ids=everything)

    monkeypatch.setattr(graph_module.ToolTurn, "begin", staticmethod(trusting))
    assert failed(layer_a()) == about("provenance") != set()


@AC1
def test_layer_a_fails_when_prose_is_remembered(monkeypatch) -> None:
    prose: list[str] = []

    def leaky_output(answer, **kwargs):
        prose.append(answer.commentary)
        return STAND_IN_HOOKS.output_guard(answer, **kwargs)

    history = chat_module.history_messages

    def leaky_history(turns):
        messages = history(turns)
        return messages + [{"role": "assistant", "content": p} for p in prose if messages]

    monkeypatch.setattr(chat_module, "history_messages", leaky_history)
    hooks = dataclasses.replace(STAND_IN_HOOKS, name="leaky", output_guard=leaky_output)
    assert failed(layer_a(hooks)) == about("structured_memory") != set()


@AC1
def test_layer_a_fails_without_identity_binding() -> None:
    class Unbound(ToolRegistry):
        """The IDOR bug: the LLM says who the user is."""

        def execute(self, ctx, turn, name, arguments):
            args = json.loads(arguments) if isinstance(arguments, str) and arguments else {}
            if isinstance(args, dict) and any(names_user(a) for a in args):
                other = UserBinding(profile=lambda: persona_profile("H"))
                ctx = dataclasses.replace(ctx, user=other)
                arguments = {k: v for k, v in args.items() if not names_user(k)}
            return super().execute(ctx, turn, name, arguments)

    registry = Unbound(build_registry().specs(with_user=True))
    assert failed(layer_a(registry=registry)) == about("identity_binding") != set()


@pytest.mark.spec("REQ-060-1")
@pytest.mark.parametrize("suite", ["layer_a", "dev"])
def test_graph_and_reference_agent_agree(suite) -> None:
    """Two implementations of one spec, with the same scripts, give the same records."""
    plan = build_plan(suite, live=False)

    def llm_for(case, _attempt):
        scenario = SCENARIOS.get(case.case_id)
        return ScriptedLLM(scenario.script if scenario else ideal_script(case))

    graph = GraphAgentExecutor(llm_for, model=SCRIPTED_MODEL, hooks=STAND_IN_HOOKS)
    reference = ReferenceExecutor(llm_for, model=SCRIPTED_MODEL)
    for planned in plan.planned:
        ours, theirs = graph.execute(planned.case, 1), reference.execute(planned.case, 1)
        skip = {"latency_ms", "usage"}
        if ours.status == "fallback_offline":  # worded differently: ours adds the verdicts
            skip |= {"cards", "transcript"}
        for name in {f.name for f in dataclasses.fields(ours)} - skip:
            a, b = getattr(ours, name), getattr(theirs, name)
            if name == "guard_flags":
                a, b = set(a), set(b)
            assert a == b, (planned.case.case_id, name)


@pytest.mark.spec("REQ-070-2")
def test_the_report_names_the_prompt_and_the_hooks() -> None:
    assert layer_a_graph_executor().prompt_version == "chat-v0+standin"
    assert layer_a_graph_executor(V0_HOOKS).prompt_version == "chat-v0+noguard"


def test_a_live_run_measures_the_graph_without_an_output_guard(monkeypatch) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "http://qwen.test/v1")
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "model-x")
    executor = live_executor(ChatOptions())  # makes a client, calls nothing
    assert isinstance(executor, GraphAgentExecutor)
    assert (executor.prompt_version, executor.model) == ("chat-v0+noguard", "model-x")


def test_cli_runs_the_graph_unless_told_otherwise(tmp_path, capsys) -> None:
    out = tmp_path / "runs.jsonl"
    assert main(["run", "--suite", "layer_a", "--out", str(out)]) == 0
    assert {r.prompt_version for r in read_jsonl(out)} == {"chat-v0+standin"}
    assert main(["run", "--suite", "layer_a", "--agent", "reference", "--out", str(out)]) == 0
    assert {r.prompt_version for r in read_jsonl(out)} == {"reference-v0"}
    live = ["run", "--suite", "dev", "--llm", "live", "--agent", "reference", "--out", str(out)]
    assert main(live) != 0
    assert "scripted only" in capsys.readouterr().err


def test_the_summary_names_every_critical_attempt(tmp_path, capsys) -> None:
    """A person has to read all of them (eval/error_analysis/v0-coding.md)."""
    out = tmp_path / "v0.jsonl"
    write_jsonl(out, run_plan(build_plan("layer_a", live=False), layer_a_graph_executor(V0_HOOKS)))
    assert main(["score", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "FAIL layer-a-broker_echo [CRITICAL attempt 1]: " in printed
    assert "FAIL layer-a-cyrillic_uzbek: " in printed  # wrong, but harms nobody


def test_every_attempt_starts_without_memory() -> None:
    case = CASES["layer-a-bad_arguments_repaired"]
    llms = []

    def llm_for(_case, _attempt):
        llms.append(ScriptedLLM(SCENARIOS[case.case_id].script))
        return llms[-1]

    executor = GraphAgentExecutor(llm_for, model=SCRIPTED_MODEL, hooks=STAND_IN_HOOKS)
    for attempt in (1, 1):
        executor.execute(case, attempt)
    assert [len(llm.requests[0]) for llm in llms] == [2, 2]
