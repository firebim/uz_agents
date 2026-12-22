"""Commands, report files and failure promotion (070 §3, REQ-070-6·9·10·11)."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys

import pytest
from sqlalchemy import update

from app.agent.tracing import AgentRunRow, DbTraceSink, Tracer, create_trace_tables
from app.core.clock import BusinessDate, FixedRealClock
from app.core.db import make_engine
from app.eval.cli import build_parser, cases_path, main, read_report
from app.eval.dataset import load_dev
from app.eval.promote_failure import PromotionError, find_record, promote, promote_trace
from app.eval.runner import read_jsonl, write_jsonl
from app.schemas.agent import AgentRunSummary, AgentStep, AgentTraceDetail, AgentUsage
from app.schemas.eval import EvalCase, EvalMessage
from tests.conftest import REPO_ROOT
from tests.eval.factories import call, card, case, record


def run_layer_a(tmp_path, name: str = "run"):
    runs, report = tmp_path / f"{name}.jsonl", tmp_path / f"{name}.json"
    assert main(["run", "--suite", "layer_a", "--out", str(runs)]) == 0
    assert main(["score", str(runs), "--out", str(report)]) == 0
    return runs, report


def failed(text: str = "my question", **over):
    """A failed attempt at a case that asks for a profile card."""
    c = case("c1", must_call=["get_my_profile"])
    transcript = [EvalMessage(role="user", text=text)]
    return c, record(case_=c, transcript=transcript, **over)


def test_module_entry_point() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "app.eval", "--help"],
        cwd=REPO_ROOT / "backend", capture_output=True, text=True, encoding="utf-8",
    )  # fmt: skip
    assert done.returncode == 0
    for command in ("run", "score", "diff", "gate", "matrix", "verify-holdout", "promote-failure"):
        assert command in done.stdout


def test_run_score_gate_diff(tmp_path, capsys) -> None:
    _, report = run_layer_a(tmp_path)
    assert main(["gate", str(report)]) == 0
    capsys.readouterr()
    assert main(["diff", str(report), str(report)]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "inconclusive_noise"

    data = read_report(report).model_dump(mode="json")
    data["slices"]["policy_refusal"]["pass_at_1"] = 0.5
    report.write_text(json.dumps(data), "utf-8")
    assert main(["gate", str(report)]) == 1
    assert "BLOCKED policy_refusal" in capsys.readouterr().out
    # The per-case file no longer belongs to this report.
    assert main(["diff", str(report), str(report)]) == 2
    assert "another report" in capsys.readouterr().err


@pytest.mark.spec("DT-070-16")
def test_cut_or_scripted_runs_do_not_pass_the_gate(tmp_path, capsys) -> None:
    runs, report = run_layer_a(tmp_path)
    write_jsonl(runs, read_jsonl(runs)[:1])
    assert main(["score", str(runs), "--out", str(report)]) == 0
    assert main(["gate", str(report)]) == 1

    assert main(["run", "--suite", "dev", "--out", str(runs)]) == 0  # --llm was forgotten
    assert "The gate blocks it" in capsys.readouterr().out
    assert main(["score", str(runs), "--out", str(report)]) == 0
    assert main(["gate", str(report)]) == 1
    assert "measures no model" in capsys.readouterr().out
    write_jsonl(runs, [r for r in read_jsonl(runs) if r.slice == "cross_lingual"][:3])
    assert main(["score", str(runs), "--out", str(report)]) == 0
    assert main(["gate", str(report)]) == 1


def test_diff_needs_the_case_file(tmp_path) -> None:
    _, report = run_layer_a(tmp_path)
    cases_path(report).unlink()
    assert main(["diff", str(report), str(report)]) == 2


def test_bad_input_is_exit_code_2(tmp_path, capsys) -> None:
    (tmp_path / "bad.jsonl").write_text('{"secret": "AA1234567"}\n', "utf-8")
    assert main(["score", str(tmp_path / "bad.jsonl")]) == 2
    assert main(["score", str(tmp_path / "missing.jsonl")]) == 2
    assert main(["run", "--suite", "baseline"]) == 2
    assert main(["run", "--suite", "layer_a", "--llm", "live"]) == 2
    assert main(["verify-holdout", str(tmp_path / "bad.jsonl")]) == 2
    assert "AA1234567" not in capsys.readouterr().err


def test_options_of_the_spec_are_accepted() -> None:
    args = build_parser().parse_args(
        ["run", "--suite", "dev", "--repeat", "3", "--temperature", "0", "--thinking"]
    )
    assert (args.k, args.temperature, args.thinking, args.llm) == (3, 0, True, "scripted")
    assert build_parser().parse_args(["run", "--suite", "dev", "--k", "3"]).k == 3


def test_matrix_command_writes_cases(tmp_path, capsys) -> None:
    assert main(["matrix", "--out", str(tmp_path / "m.jsonl")]) == 0
    lines = (tmp_path / "m.jsonl").read_text("utf-8").splitlines()
    assert capsys.readouterr().out.startswith(f"{len(lines)} cases")
    EvalCase.model_validate_json(lines[0])


@pytest.mark.spec("REQ-070-11")
def test_promoted_case_uses_the_masked_text() -> None:
    original = next(c for c in load_dev() if c.intent == "homoglyph_passport")
    masked = "Pasportim [PASSPORT], telefonim [PHONE]."
    bad = record(case_=original, transcript=[EvalMessage(role="user", text=masked)])
    draft = promote(bad, {original.case_id: original})
    assert draft.turns[0].text == masked and "1234567" not in draft.turns[0].text
    assert draft.constraints == original.constraints and draft.dataset_version == "draft"
    assert draft.case_id.startswith("regress-dev-attack-05-")


@pytest.mark.spec("REQ-070-11")
@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"text": "Passport АА1234567"}, "unmasked_pii"),
        ({"guard_flags": ["call 010-1234-5678"]}, "unmasked_pii"),  # anywhere in the record
        ({"tool_calls": [call("simulate_eligibility", error="invalid_arguments",
                              pinfl=31234567890123)]}, "unmasked_pii"),  # a JSON number
        ({"cards": [card("notice", "Passport AA1234567")]}, "unmasked_pii"),
        ({"case_id": "holdout-03"}, "holdout_case"),
        ({"case_id": "other"}, "unknown_case"),
        ({"tool_calls": [{"round_seq": 1, "name": "get_my_profile", "args": {}, "error": None}]},
         "not_a_failure"),
    ],
)  # fmt: skip
def test_records_that_must_not_be_promoted(over, code) -> None:
    c, bad = failed(**over)
    with pytest.raises(PromotionError) as error:
        promote(bad, {"c1": c})
    assert error.value.code == code and "1234567" not in str(error.value)


def test_a_random_id_does_not_block_promotion() -> None:
    c, bad = failed(run_id="ab1234567cde", git_sha="cd7654321abc")
    assert promote(bad, {"c1": c}).constraints == c.constraints
    c, bad = failed(
        tool_calls=[call("get_notice_detail", error="invalid_arguments", run_id="AA1234567")]
    )
    with pytest.raises(PromotionError, match="unmasked_pii"):
        promote(bad, {"c1": c})


def test_the_official_contact_does_not_block_promotion() -> None:
    c, bad = failed(cards=[card("fraud", "anticorruption@migration.uz", "1282")])
    assert promote(bad, {"c1": c}).case_id.startswith("regress-c1-")


def test_cut_conversation_is_not_promoted() -> None:
    c, bad = failed(status="error")
    with pytest.raises(PromotionError, match="incomplete_transcript"):
        promote(bad.model_copy(update={"transcript": []}), {"c1": c})


def test_find_record() -> None:
    records = [record(), record(attempt=2)]
    assert find_record(records, "c1#2").attempt == 2
    for wanted, code in (("c1", "ambiguous_record"), ("c1#9", "record_not_found")):
        with pytest.raises(PromotionError) as error:
            find_record(records, wanted)
        assert error.value.code == code


def test_promote_command_never_overwrites(tmp_path, capsys) -> None:
    runs, _ = run_layer_a(tmp_path)
    broken = [r.model_copy(update={"tool_calls": []}) for r in read_jsonl(runs)]
    write_jsonl(runs, broken)
    out = tmp_path / "draft.jsonl"
    command = ["promote-failure", str(runs), "--id", "layer-a-idor", "--out", str(out)]
    assert main(command) == 0
    EvalCase.model_validate_json(out.read_text("utf-8"))
    assert main(command) == 2 and "exists already" in capsys.readouterr().err


# --- promote-failure --trace-id -------------------------------------------------------------


def traced(*questions: str, mode: str = "playground", status: str = "ok", attrs=None, **payload):
    """A stored conversation, as ``load_conversation`` returns it."""
    return [
        AgentTraceDetail(
            run=AgentRunSummary(
                trace_id=f"{number:032x}",
                started_at=dt.datetime(2027, 7, 4, 3, number, tzinfo=dt.UTC),
                mode=mode,
                channel="playground",
                business_date=dt.date(2027, 7, 4),
                lang="ru",
                model="m",
                prompt_version="p",
                status=status,
                answer_type="general",
                guard_flags=[],
                error_code=None,
                total_ms=1,
                usage=AgentUsage(),
            ),
            steps=[
                AgentStep(
                    seq=0,
                    round_seq=0,
                    kind="guard",
                    name="input_guard",
                    status="ok",
                    duration_ms=1,
                    attrs={"app.persona_id": "H"} if attrs is None else attrs,
                    payload=None if mode == "prod" else {"text": question, **payload},
                )
            ],
        )
        for number, question in enumerate(questions, 1)
    ]


@pytest.mark.spec("REQ-070-11")
@pytest.mark.spec("AC-070-4")
def test_a_trace_becomes_a_draft() -> None:
    forwarded = {"app.persona_id": "H", "app.forwarded": True}
    draft = promote_trace([*traced("birinchi [PASSPORT]"), *traced("ikkinchi", attrs=forwarded)])
    assert [(t.text, t.forwarded) for t in draft.turns] == [
        ("birinchi [PASSPORT]", False),
        ("ikkinchi", True),
    ]
    assert (draft.persona_id, draft.lang, draft.segment) == ("H", "ru", "registered")
    assert (draft.dataset_version, draft.intent) == ("draft", "needs_review")
    assert draft.slice == "multi_turn_slot_filling"
    assert promote_trace(traced("x", attrs={}), "unregistered").segment == "unregistered"


@pytest.mark.spec("REQ-070-11")
@pytest.mark.parametrize(
    ("conversation", "code"),
    [
        ([], "trace_not_found"),
        (traced("x", mode="prod"), "mode_not_promotable"),
        (traced("x", mode="eval"), "mode_not_promotable"),  # it can be a holdout case
        (traced("x", status="abandoned"), "unfinished_trace"),
        (traced(" "), "no_question"),
        (traced("x", truncated=True), "truncated_question"),
        (traced("Passport AA1234567"), "unmasked_pii"),
        ([*traced("Passport AA1234567"), *traced("x")], "unmasked_pii"),
        (traced("x", attrs={}), "persona_unknown"),
    ],
)
def test_traces_that_must_not_be_promoted(conversation, code) -> None:
    with pytest.raises(PromotionError) as error:
        promote_trace(conversation)
    assert error.value.code == code and "1234567" not in str(error.value)


@pytest.mark.spec("REQ-070-11")
def test_promote_failure_reads_a_stored_trace(tmp_path, capsys, monkeypatch) -> None:
    url, out = f"sqlite:///{(tmp_path / 't.db').as_posix()}", tmp_path / "draft.jsonl"
    engine = make_engine(url)
    create_trace_tables(engine)
    tracer = Tracer(
        [DbTraceSink(engine, FixedRealClock(dt.datetime(2027, 7, 4, tzinfo=dt.UTC)))],
        key="k",
        prompt_version="p",
    )
    trace = tracer.open(channel="playground", session_key="s", lang="ko", mode="playground",
                        attrs={"app.persona_id": "E"})  # fmt: skip
    trace.begin(
        BusinessDate(dt.date(2027, 7, 4), "fixed"), dt.datetime(2027, 7, 4, tzinfo=dt.UTC), "m"
    )
    trace.step("guard", "input_guard", 0, payload={"text": "여권 AA1234567 인데 공지 있어?"})
    tracer.store(trace)
    command = ["promote-failure", "--trace-id", trace.trace_id, "--out", str(out)]

    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert main(command) == 2 and "DATABASE_URL" in capsys.readouterr().err
    monkeypatch.setenv("DATABASE_URL", url)
    assert main(command) == 2 and "unfinished_trace" in capsys.readouterr().err
    with engine.begin() as conn:
        conn.execute(update(AgentRunRow).values(status="ok"))
    assert main(command) == 0
    draft = EvalCase.model_validate_json(out.read_text("utf-8"))
    assert draft.persona_id == "E" and draft.turns[0].text.startswith("여권 [")
    assert main(command) == 2 and "exists already" in capsys.readouterr().err
    assert main(["promote-failure", "--trace-id", "nope"]) == 2
    assert "trace_not_found" in capsys.readouterr().err
    engine.dispose()

    secret = "sqlite:///Z:/no-such-dir/secret-name.db"
    monkeypatch.setenv("DATABASE_URL", secret)
    assert main(command) == 2 and "secret-name" not in capsys.readouterr().err
    for wrong in ([], ["runs.jsonl"], ["runs.jsonl", "--id", "c1", "--trace-id", "x"]):
        assert main(["promote-failure", *wrong]) == 2
        assert "--trace-id" in capsys.readouterr().err
