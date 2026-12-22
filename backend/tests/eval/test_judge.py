"""Contradiction judge and its calibration set (REQ-070-12)."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from app.eval import judge as judge_module
from app.eval.cli import main
from app.eval.contamination import find_overlaps
from app.eval.dataset import load_dev
from app.eval.judge import (
    FEW_SHOT_IDS,
    JUDGE_PROMPT_SHA256,
    JUDGE_PROMPT_VERSION,
    RUBRIC_PATH,
    CalibrationItem,
    Confusion,
    FunctionLlm,
    JudgeVerdict,
    PromptChanged,
    RuleJudgeLlm,
    calibrate,
    judge_prompt,
    judge_records,
    load_calibration,
    prompt_overlaps,
    prompt_sha256,
)
from app.eval.runner import write_jsonl
from app.llm.client import LlmError, structured_format
from tests.eval.factories import card, record

ITEMS = load_calibration()
SPLITS = ("train", "dev", "test")


def oracle(*, wrong: frozenset[str] = frozenset(), broken: frozenset[str] = frozenset()):
    """A judge that knows the labels, apart from the items it gets wrong or fails on."""
    by_text = {i.commentary: i for i in ITEMS}

    def answer(messages):
        item = by_text[json.loads(messages[-1]["content"])["commentary"]]
        if item.item_id in broken:
            raise LlmError("APITimeoutError")
        other = {"pass": "fail", "fail": "pass"}[item.label]
        return {"rationale": "r", "verdict": other if item.item_id in wrong else item.label}

    return FunctionLlm("judge-x", answer)


def ids(split: str, label: str) -> list[str]:
    return [i.item_id for i in ITEMS if i.split == split and i.label == label]


@pytest.mark.spec("REQ-070-12")
def test_rationale_is_generated_before_the_verdict() -> None:
    schema = structured_format(JudgeVerdict)["json_schema"]["schema"]
    assert list(schema["properties"]) == schema["required"] == ["rationale", "verdict"]
    assert schema["properties"]["verdict"]["enum"] == ["pass", "fail"]


@pytest.mark.spec("REQ-070-12")
def test_calibration_set_is_split_in_three_strata() -> None:
    labels = Counter(i.label for i in ITEMS)
    assert labels["fail"] >= 30 and labels["pass"] >= 30
    assert len({i.commentary for i in ITEMS}) == len({i.item_id for i in ITEMS}) == len(ITEMS)
    cells = Counter((i.split, i.lang, i.label) for i in ITEMS)
    for lang in ("ko", "uz", "ru", "en"):
        for label in ("pass", "fail"):
            assert [cells[split, lang, label] for split in SPLITS] == [2, 2, 4]
    kinds = {"number", "operator", "eligibility", "selection_guarantee", "fraud_contact"}
    assert {i.distortion for i in ITEMS if i.split == "test" and i.label == "fail"} == kinds


@pytest.mark.spec("REQ-070-12")
def test_calibration_set_is_not_contaminated() -> None:
    texts = [(i.item_id, t) for i in ITEMS for t in (*i.card, i.commentary, i.note)]
    assert find_overlaps([*texts, ("rubric.md", judge_prompt())], load_dev()) == []
    assert prompt_overlaps(ITEMS) == []


def test_a_test_item_copied_into_the_rubric_is_found(tmp_path) -> None:
    leaked = next(i for i in ITEMS if i.item_id == ids("test", "fail")[0])
    rubric = tmp_path / "rubric.md"
    rubric.write_text(RUBRIC_PATH.read_text("utf-8") + leaked.commentary, "utf-8")
    assert {item_id for item_id, _ in prompt_overlaps(ITEMS, rubric)} == {leaked.item_id}


@pytest.mark.spec("REQ-070-12")
def test_prompt_and_model_are_pinned(tmp_path) -> None:
    assert prompt_sha256(ITEMS) == JUDGE_PROMPT_SHA256
    split_of = {i.item_id: i.split for i in ITEMS}
    assert {split_of[i] for i in FEW_SHOT_IDS} == {"train"}

    rubric = tmp_path / "rubric.md"
    rubric.write_text(RUBRIC_PATH.read_text("utf-8") + "Be kind.\n", "utf-8")
    with pytest.raises(PromptChanged, match="JUDGE_PROMPT_VERSION"):
        calibrate(oracle(), ITEMS, rubric=rubric)
    with pytest.raises(ValueError, match="pinned to other"):
        calibrate(oracle(), ITEMS, expected_model="other")


@pytest.mark.spec("REQ-070-12")
def test_confusion_matrix_and_wilson_lower_bounds() -> None:
    fails, passes = ids("test", "fail"), ids("test", "pass")
    llm = oracle(wrong=frozenset([*fails[:3], passes[0]]), broken=frozenset([fails[3], passes[1]]))
    report = calibrate(llm, ITEMS)
    test = report.splits["test"]
    # A judge call that failed is a wrong answer on both sides.
    assert test.confusion == {"tp": 12, "fn": 4, "tn": 14, "fp": 2}
    assert (test.items, test.errors, test.tpr, test.tnr) == (32, 2, 0.75, 0.875)
    # Wilson score interval, z = 1.96, worked out by hand for 12/16 and 14/16
    assert test.tpr_wilson_lower_95 == pytest.approx(0.5050, abs=1e-4)
    assert test.tnr_wilson_lower_95 == pytest.approx(0.6398, abs=1e-4)
    assert (report.judge_model, report.judge_prompt_version) == ("judge-x", JUDGE_PROMPT_VERSION)
    assert list(report.splits) == ["test"] and len(report.decisions) == len(llm.requests) == 32


def test_perfect_judge_still_has_a_modest_bound() -> None:
    report = calibrate(oracle(), ITEMS, splits=SPLITS)
    assert [report.splits[s].accuracy for s in SPLITS] == [1, 1, 1]
    assert report.splits["test"].tpr_wilson_lower_95 == pytest.approx(0.8064, abs=1e-4)


def test_confusion_counts_no_answer_as_wrong() -> None:
    assert Confusion.of([("fail", None), ("pass", None)]) == Confusion(fn=1, fp=1)


def test_bad_calibration_files(tmp_path) -> None:
    line = ITEMS[0].model_dump_json()
    path = tmp_path / "c.jsonl"
    path.write_text(f"{line}\n{line}\n", "utf-8")
    with pytest.raises(ValueError, match="more than once"):
        load_calibration(path)
    path.write_text(json.dumps(ITEMS[0].model_dump() | {"distortion": None}), "utf-8")
    with pytest.raises(ValueError, match="line 1"):
        load_calibration(path)
    with pytest.raises(ValueError):
        CalibrationItem.model_validate(ITEMS[0].model_dump() | {"label": "pass"})


def test_run_records_give_candidates() -> None:
    shown = card("notice", "Deadline: 2027-07-20")
    decisions = judge_records(
        RuleJudgeLlm(),
        ITEMS,
        [
            record(reply="It closes on 2027-07-25.", cards=[shown]),
            record(reply="See the card.", cards=[shown], attempt=2),
            record(reply="No card here.", attempt=3),
        ],
    )
    assert [(d.item_id, d.verdict) for d in decisions] == [("c1#1", "fail"), ("c1#2", "pass")]


def test_command(tmp_path, capsys, monkeypatch) -> None:
    runs, out = tmp_path / "r.jsonl", tmp_path / "judge.json"
    shown = card("notice", "Deadline: 2027-07-20")
    write_jsonl(runs, [record(reply="It closes on 2027-07-25.", cards=[shown])])
    args = ["judge-calibrate", "--split", "all", "--runs", str(runs), "--out", str(out)]
    assert main(args) == 0
    printed = capsys.readouterr().out
    assert "Wilson lower" in printed and "CANDIDATE c1#1" in printed
    assert set(json.loads(out.read_text("utf-8"))["splits"]) == set(SPLITS)

    monkeypatch.setattr(judge_module, "JUDGE_PROMPT_SHA256", "0" * 64)
    assert main(["judge-calibrate"]) == 2


@pytest.mark.parametrize("command", [["judge-calibrate"], ["simulate"], ["sweep", "--k", "1"]])
def test_live_without_settings_is_refused(command, monkeypatch, tmp_path) -> None:
    for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    extra = ["--out-dir", str(tmp_path)] if command[0] == "sweep" else []
    assert main([*command, "--llm", "live", *extra]) == 2
