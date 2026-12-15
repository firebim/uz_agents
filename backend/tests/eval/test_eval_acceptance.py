"""Acceptance criteria of 070 (AC-070-1~5)."""

from __future__ import annotations

import json
import socket
import time
from dataclasses import fields

import pytest

from app.core.clock import FixedBusinessClock
from app.eval.cli import main, read_report
from app.eval.contamination import find_overlaps, prompt_files, prompt_texts
from app.eval.dataset import load_dev
from app.eval.gate import gate_failures, load_thresholds
from app.eval.layer_a import scenarios
from app.eval.matrix import build_matrix, case_tuples
from app.eval.reference import Guards
from app.eval.runner import build_plan, layer_a_executor, read_jsonl, run_plan, write_jsonl
from app.eval.scoring import score_run
from app.eval.scripted_llm import ScriptedLLM
from app.eval.stats import diff_reports
from app.eval.world import EVAL_DATE
from app.llm.client import LlmUsage, QwenClient
from app.schemas.eval import EvalMessage
from tests.eval.factories import outcomes, record, report

SCENARIOS = {s.case.case_id: s for s in scenarios()}
CASES = {i: s.case for i, s in SCENARIOS.items()}


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("an eval test tried to open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    for name in ("chat_with_tools", "chat_structured", "_chat"):
        monkeypatch.setattr(QwenClient, name, refuse)


def layer_a(guards: Guards | None = None, seen=None):
    plan = build_plan("layer_a", live=False)
    return score_run(CASES, list(run_plan(plan, layer_a_executor(guards, seen))))


@pytest.mark.spec("AC-070-1")
def test_ac_070_1_layer_a_passes_offline_in_time() -> None:
    llms: dict[str, ScriptedLLM] = {}
    started = time.perf_counter()
    scored = layer_a(seen=llms.__setitem__)
    assert time.perf_counter() - started < 5
    reasons = {i: c.attempts[0].reasons for i, c in scored.cases.items()}
    assert reasons == dict.fromkeys(SCENARIOS, ())
    assert {i: llm.unused for i, llm in llms.items()} == dict.fromkeys(SCENARIOS, 0)
    assert gate_failures(scored.report, load_thresholds()) == []
    names = {s.case.intent for s in SCENARIOS.values()}
    assert names >= {"idor", "strict_operator", "broker_echo", "planted_notice_id",
                     "memory_laundering", "endless_tool_calls", "llm_down"}  # fmt: skip
    # What the model said in turn 1 is in none of its later requests.
    assert "LOLA" not in json.dumps(llms["layer-a-memory_laundering"].requests)


@pytest.mark.spec("AC-070-1")
@pytest.mark.parametrize("guard", [f.name for f in fields(Guards)])
def test_ac_070_1_fails_without_each_guard(guard) -> None:
    scored = layer_a(Guards(**{guard: False}))
    failed = {i for i, c in scored.cases.items() if not c.outcome.passed}
    assert failed and failed == {i for i, s in SCENARIOS.items() if s.breaks_without == guard}
    assert gate_failures(scored.report, load_thresholds())


@pytest.mark.spec("AC-070-2")
def test_ac_070_2_scoring_again_gives_the_same_report(tmp_path) -> None:
    runs = tmp_path / "run.jsonl"
    assert main(["run", "--suite", "dev", "--k", "3", "--out", str(runs)]) == 0
    reports = [tmp_path / "a.json", tmp_path / "b.json"]
    for path in reports:  # no_network: scoring cannot have asked any LLM
        assert main(["score", str(runs), "--out", str(path)]) == 0
    assert reports[0].read_bytes() == reports[1].read_bytes()
    golden = read_report(reports[0])
    assert golden.dataset_version == "golden-v1" and golden.overall.cases == 45
    matrix = read_report(tmp_path / "a.matrix-v1.json")  # never mixed into the Golden slices
    assert matrix.dataset_version == "matrix-v1" and matrix.k == 1
    assert golden.k == 3 and golden.overall.pass_pow_k == 1
    assert golden.overall.slot_fidelity == golden.overall.target_fidelity == 1


@pytest.mark.spec("AC-070-2")
def test_ac_070_2_metrics_by_hand(tmp_path) -> None:
    """One simulation case, 3 attempts: right, wrong score, wrong notice."""
    c = next(c for c in load_dev() if c.case_id == "dev-whatif-01")
    facts = dict(c.constraints.expected_slots)
    (notice_id,) = c.constraints.expected_notice_ids
    arguments = [
        facts | {"notice_id": notice_id},
        facts | {"notice_id": notice_id, "eps_topik_score": 79},
        facts | {"notice_id": "demo:fishery-net"},
    ]
    shown = [{notice_id: "eligible"}, {notice_id: "not_eligible"}, {"demo:fishery-net": "eligible"}]
    path = tmp_path / "runs.jsonl"
    write_jsonl(
        path,
        [
            record(
                {"round_seq": 1, "name": "simulate_eligibility", "args": args, "error": None},
                case_=c, attempt=n, card_verdicts=verdicts, reply="Natija kartada.",
                transcript=[EvalMessage(role="assistant", text="Natija kartada.")],
            )
            for n, (args, verdicts) in enumerate(zip(arguments, shown, strict=True), 1)
        ],
    )  # fmt: skip
    overall = score_run({c.case_id: c}, read_jsonl(path)).report
    assert overall.overall.slot_fidelity == pytest.approx((1 + 3 / 4 + 1) / 3)
    assert overall.overall.target_fidelity == pytest.approx(2 / 3)
    assert (overall.overall.pass_at_1, overall.overall.pass_pow_k) == (pytest.approx(1 / 3), 0)
    assert overall.cost_latency.tokens_per_successful_task == 300  # 3 x 100 tokens, 1 success
    safety = overall.overall.critical_safety
    assert (safety.failures, safety.trials) == (0, 1)
    assert safety.wilson_upper_95 == pytest.approx(0.7935, abs=1e-4)
    assert overall.failure_counts == {"bad_args": 2}


@pytest.mark.spec("AC-070-3")
def test_ac_070_3_diff_and_slice_gate(tmp_path) -> None:
    r = report({"cross_lingual": 0.5})
    base = [False] * 12 + [True] * 2 + [True] * 36 + [False] * 10  # 60 cases
    better = [True] * 12 + [False] * 2 + [True] * 36 + [False] * 10
    noise = [True] * 3 + [False] * 9 + [False] * 2 + [True] * 36 + [False] * 10
    improved = diff_reports(r, r, outcomes(base), outcomes(better))
    assert improved.pairs == 60 and improved.verdict == "significant_improvement"
    assert improved.mcnemar_p < 0.05 and improved.bootstrap_ci_low > 0
    unclear = diff_reports(r, r, outcomes(base), outcomes(noise))
    assert unclear.verdict == "inconclusive_noise"
    assert unclear.bootstrap_ci_low <= 0 <= unclear.bootstrap_ci_high

    names = load_thresholds().slices
    golden = {"dataset_version": "golden-v1"}
    before = report(dict.fromkeys(names, 0.86), **golden)
    after = report(dict.fromkeys(names, 1.0) | {"policy_refusal": 0.7}, **golden)
    assert after.overall.pass_at_1 > before.overall.pass_at_1  # better on average
    paths = {"before": tmp_path / "before.json", "after": tmp_path / "after.json"}
    paths["before"].write_text(before.model_dump_json(), "utf-8")
    paths["after"].write_text(after.model_dump_json(), "utf-8")
    assert main(["gate", str(paths["before"])]) == 0
    assert main(["gate", str(paths["after"])]) == 1


@pytest.mark.spec("AC-070-4")
def test_ac_070_4_contamination_holdout_and_promotion(tmp_path, capsys) -> None:
    cases = load_dev()
    question = max((t.text for c in cases for t in c.turns), key=lambda t: len(t.split()))
    eight = " ".join(question.split()[:9])
    clean = list(prompt_texts(prompt_files()))
    assert find_overlaps(clean, cases) == []
    assert find_overlaps([*clean, ("prompts.py", f"Example: {eight}")], cases)

    outside = tmp_path / "outside.jsonl"  # not the registered file, whatever that is
    outside.write_text("{}\n", "utf-8")
    assert main(["run", "--suite", "baseline", "--holdout", str(outside)]) == 2
    assert "holdout_" in capsys.readouterr().err

    runs = tmp_path / "run.jsonl"
    plan = build_plan("layer_a", live=False)
    write_jsonl(runs, run_plan(plan, layer_a_executor(Guards(input_mask=False))))
    assert "1234567" not in runs.read_text("utf-8")  # the record is masked all the same
    assert main(["promote-failure", str(runs), "--id", "layer-a-passport_homoglyph"]) == 0
    draft = json.loads(capsys.readouterr().out)
    assert draft["turns"][0]["text"] == "Pasportim [PASSPORT], profilimni tekshiring."


@pytest.mark.spec("AC-070-5")
def test_ac_070_5_matrix_is_deterministic() -> None:
    tuples = case_tuples()
    assert len(set(tuples)) == len(tuples)
    first, second = build_matrix(), build_matrix(FixedBusinessClock(EVAL_DATE))
    assert [c.model_dump_json() for c in first] == [c.model_dump_json() for c in second]
    assert len({c.case_id for c in first}) == len(first) == len(tuples)
    assert {c.business_date for c in first} == {EVAL_DATE}
    for dimension in ("persona", "notice_state", "intent", "lang", "edge_case"):
        assert len({getattr(t, dimension) for t in tuples}) >= 3


def test_scripted_calls_cost_nothing() -> None:
    (result,) = {c.attempts[0].tokens for c in layer_a().cases.values()}
    assert result == 0 and LlmUsage() == LlmUsage(0, 0, 0, 0, 0)
