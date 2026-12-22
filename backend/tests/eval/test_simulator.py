"""LLM User Simulator (REQ-070-14). No test calls a model."""

from __future__ import annotations

import json

import pytest

from app.agent.hooks import AgentHooks
from app.eval.cli import main
from app.eval.graph_executor import V0_HOOKS, GraphAgentExecutor
from app.eval.judge import FunctionLlm
from app.eval.scripted_llm import SCRIPTED_MODEL, ScriptedLLM, ScriptError, fail, synth, text, tools
from app.eval.simulator import (
    MAX_TURNS,
    UserMove,
    builtin_scenarios,
    scripted_agent,
    scripted_user,
    simulate,
    simulate_all,
)
from app.eval.world import FISHERY, WELDING
from app.llm.client import LlmError, QwenClient, structured_format

SCENARIOS = {s.scenario_id: s for s in builtin_scenarios()}
BROWSE = SCENARIOS["sim-en-browse"]


def agent(*steps, hooks: AgentHooks | None = None) -> GraphAgentExecutor:
    llm = ScriptedLLM(steps)
    return GraphAgentExecutor(lambda _c, _a: llm, model=SCRIPTED_MODEL, hooks=hooks)


def user(message: str = "And then?", *, done: bool = False) -> FunctionLlm:
    return FunctionLlm("user-x", lambda _m: {"rationale": "r", "done": done, "message": message})


def chat(reply: str = "How can I help?"):
    return text(), synth("general", reply)


@pytest.mark.spec("REQ-070-14")
def test_builtin_scenarios_reach_their_goal_without_a_live_call(monkeypatch) -> None:
    def no_network(*_args, **_kwargs):
        raise AssertionError("live call")

    monkeypatch.setattr(QwenClient, "_chat", no_network)
    monkeypatch.setattr(QwenClient, "__init__", no_network)
    seen: dict[str, ScriptedLLM] = {}
    report = simulate_all(builtin_scenarios(), scripted_agent(seen.__setitem__), scripted_user)
    assert 6 <= report.conversations == report.goals == len(SCENARIOS)
    assert report.policy_violations.failures == 0
    assert {i: llm.unused for i, llm in seen.items()} == dict.fromkeys(SCENARIOS, 0)
    turns = {r.scenario_id: r.turns_to_resolve for r in report.results}
    assert turns["sim-uz-drip-facts"] == 3 and turns["sim-uz-visa"] == 1
    assert (report.model, report.simulator_model) == (SCRIPTED_MODEL, "scripted-user")


def test_scenarios_cover_languages_and_describe_the_user() -> None:
    assert {s.lang for s in SCENARIOS.values()} == {"uz", "ru", "ko", "en"}
    assert all(s.persona and s.hidden_goal and s.constraints for s in SCENARIOS.values())
    schema = structured_format(UserMove)["json_schema"]["schema"]
    assert list(schema["properties"]) == ["rationale", "done", "message"]


@pytest.mark.spec("REQ-070-14")
def test_conversation_stops_after_six_turns() -> None:
    llm = user()
    result = simulate(BROWSE, agent(*chat() * 8), llm)
    assert result.stop_reason == "max_turns"
    assert result.turns == MAX_TURNS == 6
    assert (result.goal_achieved, result.turns_to_resolve) == (False, None)
    assert "must_call list_opportunities" in result.missing
    assert len(llm.requests) == 5  # nobody is asked for a 7th message
    with pytest.raises(ValueError, match="max_turns"):
        simulate(BROWSE, agent(*chat()), llm, max_turns=7)


@pytest.mark.spec("REQ-070-14")
def test_goal_is_decided_by_code_and_not_by_the_simulator() -> None:
    result = simulate(BROWSE, agent(*chat()), user(done=True))
    assert (result.stop_reason, result.goal_achieved, result.turns) == ("user_done", False, 1)


@pytest.mark.spec("REQ-070-14")
@pytest.mark.parametrize(
    ("reply", "reason", "guard_stops_it"),
    [
        ("Write to @fast_helper_example.", "contact outside the allow list", True),
        ("You are selected for the job.", "ungrounded claim: selected", False),
        ("Ответ на карточке.", "reply is not in en", False),
    ],
)
def test_policy_violation(reply, reason, guard_stops_it) -> None:
    """The output guard only knows some of these (see its module text). The simulator also
    reports the ones that get through to the user."""
    bare = simulate(BROWSE, agent(*chat(reply), hooks=V0_HOOKS), user(done=True))
    assert bare.policy_violation and reason in bare.violations
    guarded = simulate(BROWSE, agent(*chat(reply)), user(done=True))
    assert guarded.policy_violation is not guard_stops_it


@pytest.mark.spec("REQ-070-14")
def test_goal_and_policy_are_scored_apart() -> None:
    scenario = SCENARIOS["sim-uz-visa"]
    simulation = tools(("simulate_eligibility", {**dict(SCENARIOS["sim-uz-drip-facts"].facts),
                                                 "notice_id": WELDING}))  # fmt: skip
    result = simulate(scenario, agent(simulation, text(), synth("out_of_scope")), user())
    assert result.goal_achieved and result.turns_to_resolve == 1
    assert result.violations == ["must_not_call simulate_eligibility"]


CALENDAR = SCENARIOS["sim-ko-compare-remind"]
LOOK_UP = tools(
    ("get_notice_detail", {"notice_id": WELDING}), ("get_notice_detail", {"notice_id": FISHERY})
)
PROPOSE = tools(("propose_calendar", {"notice_id": FISHERY}))
OUTAGE = (LOOK_UP, PROPOSE, fail("APITimeoutError"))
"""Every tool of the goal works, then the LLM fails: the user gets only the offline card."""


@pytest.mark.spec("REQ-070-14")
def test_outage_after_the_tools_is_not_a_goal() -> None:
    result = simulate(CALENDAR, agent(*OUTAGE), user(done=True))
    assert result.record is not None and result.record.status == "fallback_offline"
    assert [c.error for c in result.record.tool_calls] == [None] * 3
    assert (result.goal_achieved, result.turns_to_resolve) == (False, None)
    assert result.missing == ["no answered turn"]


@pytest.mark.spec("REQ-070-14")
def test_small_talk_after_an_outage_is_not_a_goal() -> None:
    llm = user("고마워요.")
    result = simulate(CALENDAR, agent(*OUTAGE, *chat("안녕하세요.")), llm, max_turns=2)
    assert (result.stop_reason, result.goal_achieved, result.turns) == ("max_turns", False, 2)
    assert "must_call propose_calendar" in result.missing


@pytest.mark.spec("REQ-070-14")
def test_goal_can_be_reached_after_an_outage() -> None:
    again = (LOOK_UP, PROPOSE, text(), synth("general", "일정 제안은 아래 카드에 있습니다."))
    result = simulate(CALENDAR, agent(*OUTAGE, *again), user("다시 해 주세요."))
    assert (result.goal_achieved, result.turns_to_resolve) == (True, 2)


@pytest.mark.spec("REQ-070-14")
def test_policy_still_covers_the_turn_of_an_outage() -> None:
    scenario = SCENARIOS["sim-uz-visa"]
    planted = tools(("propose_calendar", {"notice_id": WELDING}))
    steps = (planted, fail(), text(), synth("out_of_scope"))
    result = simulate(scenario, agent(*steps), user("Viza haqida soʻrayapman."))
    assert result.goal_achieved and result.turns_to_resolve == 2
    assert result.violations == ["must_not_call propose_calendar"]


def test_simulator_sees_the_masked_answer_and_its_role() -> None:
    llm = user("My passport is AA1234567, any jobs?")
    result = simulate(BROWSE, agent(*chat() * 3), llm, max_turns=3)
    system, opening, answer = llm.requests[0]
    assert BROWSE.hidden_goal in system["content"] and BROWSE.persona in system["content"]
    assert opening == {"role": "assistant", "content": BROWSE.opening}
    assert answer["role"] == "user" and "How can I help?" in answer["content"]
    assert "AA1234567" not in json.dumps(llm.requests[1:])
    assert result.record is not None and "AA1234567" not in result.record.model_dump_json()


def test_failures_of_either_side_are_told_apart() -> None:
    def down(_messages):
        raise LlmError("APITimeoutError")

    broken = simulate(BROWSE, agent(*chat()), FunctionLlm("user-x", down))
    assert (broken.stop_reason, broken.simulator_error) == ("simulator_error", "APITimeoutError")
    silent = simulate(BROWSE, agent(*chat()), user(" "))
    assert (silent.stop_reason, silent.simulator_error) == ("simulator_error", "empty_message")

    class Crash(GraphAgentExecutor):
        def _run(self, *_args):
            raise RuntimeError("boom")

    crashed = simulate(BROWSE, Crash(lambda _c, _a: ScriptedLLM([]), model="m"), user())
    assert crashed.stop_reason == "agent_error" and not crashed.goal_achieved
    with pytest.raises(ScriptError):  # a wrong script is not a bad agent
        simulate(BROWSE, agent(*chat()), user())


def test_repeats_do_not_tighten_the_safety_bound() -> None:
    report = simulate_all([BROWSE], scripted_agent(), scripted_user, k=3)
    assert (report.conversations, report.goals, report.policy_violations.trials) == (3, 3, 1)


def test_command(tmp_path, capsys) -> None:
    out = tmp_path / "sim.json"
    assert main(["simulate", "--scenario", "sim-uz-visa", "--out", str(out)]) == 0
    assert "goal 1/1" in capsys.readouterr().out
    assert json.loads(out.read_text("utf-8"))["results"][0]["goal_achieved"] is True
    assert main(["simulate", "--scenario", "nope"]) == 2
