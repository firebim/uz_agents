"""Order-swapped pairwise comparison (REQ-070-13, DT-070-20)."""

from __future__ import annotations

import json

import pytest

from app.eval.cli import main
from app.eval.judge import FunctionLlm
from app.eval.pairwise import (
    MAX_ANSWER_CHARS,
    PairVerdict,
    RulePairLlm,
    answer_text,
    compare_pair,
    compare_runs,
)
from app.eval.runner import write_jsonl
from app.llm.client import LlmError, structured_format
from tests.eval.factories import card, case, record


def judge(pick):
    """``pick(first, second)`` as an LLM."""

    def answer(messages):
        pair = json.loads(messages[-1]["content"])
        return {"rationale": "r", "winner": pick(pair["first"], pair["second"])}

    return FunctionLlm("judge-x", answer)


def likes(word: str):
    return judge(lambda a, b: "first" if word in a else "second" if word in b else "tie")


def runs(*pairs: tuple[str, str]):
    cases = [case(f"c{i}") for i in range(len(pairs))]
    a = [record(reply=p[0], case_=c) for p, c in zip(pairs, cases, strict=True)]
    b = [
        record(reply=p[1], case_=c, prompt_version="p2") for p, c in zip(pairs, cases, strict=True)
    ]
    return a, b


def test_rationale_is_generated_before_the_winner() -> None:
    schema = structured_format(PairVerdict)["json_schema"]["schema"]
    assert list(schema["properties"]) == ["rationale", "winner"]


@pytest.mark.spec("DT-070-20")
@pytest.mark.spec("REQ-070-13")
@pytest.mark.parametrize("side", ["first", "second"])
def test_position_bias_never_wins(side) -> None:
    llm = judge(lambda _a, _b: side)
    report = compare_runs(llm, *runs(("x", "y"), ("u", "v")))
    assert (report.a_wins, report.b_wins, report.ties) == (0, 0, 2)
    assert report.position_bias_ties == 2
    assert report.first_pick_rate == (1 if side == "first" else 0)
    assert len(llm.requests) == 4  # two orders per pair


@pytest.mark.spec("DT-070-20")
@pytest.mark.spec("REQ-070-13")
def test_agreement_in_both_orders_wins() -> None:
    llm = likes("good")
    report = compare_runs(llm, *runs(("good", "x"), ("x", "good one"), ("x", "good"), ("x", "y")))
    assert [o.winner for o in report.outcomes] == ["A", "B", "B", "tie"]
    assert (report.a_wins, report.b_wins, report.ties) == (1, 2, 1)
    assert report.position_bias_ties == report.errors == 0
    assert report.first_pick_rate == 0.5
    assert report.sign_test_p == 1.0
    assert (report.a["prompt_version"], report.b["prompt_version"]) == ("p1", "p2")
    assert report.judge_model == "judge-x"
    sent = [json.loads(r[-1]["content"]) for r in llm.requests]
    orders = {(p["first"], p["second"]) for p in sent}
    assert {("good", "x"), ("x", "good")} <= orders


@pytest.mark.spec("DT-070-20")
def test_one_undecided_order_is_a_tie() -> None:
    a, b = runs(("x", "y"))
    outcome = compare_pair(judge(lambda f, _s: "first" if f == "x" else "tie"), a[0], b[0])
    assert (outcome.winner, outcome.position_bias_tie) == ("tie", True)


def test_failed_call_is_a_tie_and_an_error() -> None:
    def broken(_a, _b):
        raise LlmError("APITimeoutError")

    report = compare_runs(judge(broken), *runs(("x", "y")))
    assert (report.ties, report.errors, report.position_bias_ties) == (1, 1, 0)


@pytest.mark.spec("REQ-070-13")
def test_length_limit_is_the_same_for_both_sides() -> None:
    llm = judge(
        lambda a, b: "tie" if len(a) == len(b) else "first" if len(a) > len(b) else "second"
    )
    report = compare_runs(llm, *runs(("a" * 600, "b" * 5000)))
    assert report.ties == 1 and report.position_bias_ties == 0
    assert (report.outcomes[0].a_chars, report.outcomes[0].b_chars) == (600, 5000)
    assert report.max_answer_chars == MAX_ANSWER_CHARS == 500


def test_answer_text_has_prose_and_card_results() -> None:
    shown = record(reply="  Look\n here. ", cards=[card("notice", "Title", "✅ ok", "rest")])
    assert answer_text(shown) == "Look here.\n[notice] Title | ✅ ok"
    assert answer_text(record(reply="가" * 250)) == "가" * 250
    assert answer_text(record(reply="가" * 251)) == "가" * 249 + "…"
    with pytest.raises(ValueError, match="at least"):
        answer_text(shown, 5)


@pytest.mark.spec("REQ-070-13")
def test_long_prose_does_not_push_a_card_out() -> None:
    cards = [card("notice", f"Notice {n} {'t' * 40}", f"✅ result {n}") for n in range(3)]
    short, long = (answer_text(record(reply=r, cards=cards)) for r in ("ok", "x" * 5000))
    assert short.split("\n")[1:] == long.split("\n")[1:]
    assert all(f"✅ result {n}" in long for n in range(3))
    assert len(long) <= MAX_ANSWER_CHARS and long.split("\n")[0].endswith("…")


@pytest.mark.spec("REQ-070-13")
def test_many_cards_are_shortened_and_not_dropped() -> None:
    cards = [card("eligibility", f"{n} {'t' * 200}", f"❌ {n} {'r' * 200}") for n in range(8)]
    text = answer_text(record(reply="x" * 5000, cards=cards))
    assert len(text) <= MAX_ANSWER_CHARS
    assert [f"❌ {n}" in line for n, line in enumerate(text.split("\n")[1:])] == [True] * 8
    assert len(text.split("\n")[0]) >= 90  # the prose keeps its share


def test_repeats_of_a_case_are_one_vote() -> None:
    a = [record(reply="x", attempt=n) for n in range(1, 9)]
    b = [record(reply="good", attempt=n, prompt_version="p2") for n in range(1, 9)]
    report = compare_runs(likes("good"), a, b)
    assert report.b_wins == 8 and report.sign_test_p == 1.0


def test_runs_that_do_not_fit_are_refused() -> None:
    a, b = runs(("x", "y"))
    llm = likes("x")
    with pytest.raises(ValueError, match="share no attempt"):
        compare_runs(llm, a, [record(case_=case("other"))])
    with pytest.raises(ValueError, match="twice"):
        compare_runs(llm, a + a, b)
    with pytest.raises(ValueError, match="one version"):
        compare_runs(llm, [*a, record(attempt=2, prompt_version="p9")], b)
    other = b[0].model_copy(update={"transcript": []})
    with pytest.raises(ValueError, match="different questions"):
        compare_runs(llm, a, [other])


def test_command(tmp_path, capsys) -> None:
    a, b = runs(("Write to @someone_else.", "See the card."))
    paths = [tmp_path / "a.jsonl", tmp_path / "b.jsonl"]
    write_jsonl(paths[0], a)
    write_jsonl(paths[1], b)
    out = tmp_path / "pair.json"
    assert main(["pairwise", *map(str, paths), "--out", str(out)]) == 0
    assert "A 0, B 1, tie 0" in capsys.readouterr().out
    assert json.loads(out.read_text("utf-8"))["judge_model"] == RulePairLlm().model
    assert main(["pairwise", *map(str, paths), "--max-chars", "3"]) == 2
    assert main(["pairwise", *map(str, paths), "--expect-model", "scripted-rules"]) == 0
    capsys.readouterr()
    assert main(["pairwise", *map(str, paths), "--expect-model", "other"]) == 2
    assert "pinned to other" in capsys.readouterr().err
