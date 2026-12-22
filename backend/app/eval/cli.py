"""``python -m app.eval`` (070 §3).

Exit codes: 0 done, 1 the gate blocked the report, 2 bad input or a refused dataset.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import get_args

from app.eval.dataset import EVAL_DIR, GOLDEN_VERSION, DatasetError, load_holdout, verify_holdout
from app.eval.gate import THRESHOLDS_PATH, gate_failures, load_thresholds
from app.eval.graph_executor import V0_HOOKS
from app.eval.judge import (
    CALIBRATION_PATH,
    PromptChanged,
    RuleJudgeLlm,
    calibrate,
    judge_records,
    load_calibration,
)
from app.eval.matrix import build_matrix
from app.eval.pairwise import MAX_ANSWER_CHARS, RulePairLlm, compare_runs
from app.eval.promote_failure import PromotionError, find_record, promote, promote_trace
from app.eval.runner import (
    BASELINE_K,
    build_plan,
    known_cases,
    layer_a_executor,
    layer_a_graph_executor,
    live_executor,
    read_jsonl,
    run_plan,
    sampling_suffix,
    scripted_executor,
    scripted_graph_executor,
    write_jsonl,
)
from app.eval.scoring import ScoredRun, ScoringError, score_datasets
from app.eval.simulator import (
    MAX_TURNS,
    builtin_scenarios,
    scripted_agent,
    scripted_user,
    simulate_all,
)
from app.eval.stats import CaseOutcome, diff_reports
from app.eval.sweep import (
    TEMPERATURES,
    build_grid,
    read_sweep,
    render_markdown,
    run_sweep,
    scripted_cell_executor,
    sweep_report,
)
from app.llm.client import THINKING_MIN_TOKENS, ChatLlm, ChatOptions
from app.schemas.agent import PersonaId
from app.schemas.eval import EvalCase, EvalReport

__all__ = ["build_parser", "main", "cases_path", "write_report", "read_report"]

RUNS_DIR = EVAL_DIR / "runs"


# --- report files -----------------------------------------------------------------------------


def cases_path(report: Path) -> Path:
    return report.with_suffix(".cases.json")


def _digest(report: EvalReport) -> str:
    """Of the content, not the bytes, so that line endings do not matter."""
    return hashlib.sha256(report.model_dump_json().encode("utf-8")).hexdigest()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_report(path: Path, scored: ScoredRun) -> None:
    """``report.json`` (the ``EvalReport`` contract) and ``report.cases.json`` beside it.

    ``diff`` needs the result of each case and the contract only has totals. The second file
    names the report it belongs to, so the two cannot be mixed up.
    """
    _write(path, scored.report.model_dump_json(indent=2) + "\n")
    detail = {
        "report_sha256": _digest(scored.report),
        "diagnostics": asdict(scored.diagnostics),
        "cases": {
            case_id: {
                **asdict(case.outcome),
                "tags": sorted({t for a in case.attempts for t in a.tags}),
                "reasons": sorted({r for a in case.attempts for r in a.reasons}),
            }
            for case_id, case in scored.cases.items()
        },
    }
    _write(cases_path(path), json.dumps(detail, ensure_ascii=False, indent=1) + "\n")


def read_report(path: Path) -> EvalReport:
    return EvalReport.model_validate_json(path.read_text(encoding="utf-8"))


def _read_outcomes(path: Path, report: EvalReport) -> dict[str, CaseOutcome]:
    detail = json.loads(cases_path(path).read_text(encoding="utf-8"))
    if detail["report_sha256"] != _digest(report):
        raise ValueError(f"{cases_path(path).name} belongs to another report, score again")
    return {
        case_id: CaseOutcome(c["slice"], c["attempts"], c["passes"])
        for case_id, c in detail["cases"].items()
    }


# --- commands ---------------------------------------------------------------------------------


def _print_summary(scored: ScoredRun) -> None:
    report = scored.report
    safety = report.overall.critical_safety
    print(
        f"{report.dataset_version} {report.prompt_version} {report.model} {report.git_sha}: "
        f"{report.overall.cases} cases, k={report.k}, pass@1 {report.overall.pass_at_1:.3f}, "
        f"critical safety {safety.failures}/{safety.trials} "
        f"(95% Wilson upper {safety.wilson_upper_95:.3f})"
    )
    for name, metrics in report.slices.items():
        print(f"  {name}: {metrics.cases} cases, pass@1 {metrics.pass_at_1:.3f}")
    for case_id, case in scored.cases.items():
        reasons = sorted({r for a in case.attempts for r in a.reasons})
        if reasons:
            critical = [str(a.attempt) for a in case.attempts if a.critical]
            mark = f" [CRITICAL attempt {', '.join(critical)}]" if critical else ""
            print(f"  FAIL {case_id}{mark}: {'; '.join(reasons)}")


def _run(args: argparse.Namespace) -> int:
    live = args.llm == "live"
    options = ChatOptions(temperature=args.temperature, enable_thinking=args.thinking)
    plan = build_plan(args.suite, live=live, k=args.k, holdout=args.holdout)
    reference, sampling = args.agent == "reference", ""
    hooks = V0_HOOKS if args.guards == "v0" else None
    if reference and hooks is not None:
        raise ValueError("--guards is about the graph agent")
    if live:
        if reference:
            raise ValueError("the reference agent is scripted only")
        executor, sampling = live_executor(options, hooks), sampling_suffix(options)
    elif args.suite == "layer_a":
        executor = layer_a_executor() if reference else layer_a_graph_executor(hooks)
    else:
        executor = scripted_executor() if reference else scripted_graph_executor(hooks)
    out: Path = args.out or RUNS_DIR / f"{args.suite}-{args.llm}.jsonl"
    count = write_jsonl(out, run_plan(plan, executor, sampling=sampling))
    cases = {p.case.case_id: p.case for p in plan.planned}
    for scored in score_datasets(cases, read_jsonl(out)).values():
        _print_summary(scored)
    print(f"{count} records: {out}")
    if not live and args.suite != "layer_a":
        print("scripted run: it checks the cases and the harness, no model. The gate blocks it.")
    return 0


def _score(args: argparse.Namespace) -> int:
    cases = known_cases()
    if args.holdout is not None:
        cases |= {c.case_id: c for c in load_holdout(args.holdout)}
    reports = score_datasets(cases, read_jsonl(args.runs))
    main_version = GOLDEN_VERSION if GOLDEN_VERSION in reports else next(iter(reports))
    for version, scored in reports.items():
        _print_summary(scored)
        if args.out is not None:
            # The Golden report gets the given name, the matrix sample one beside it.
            other = args.out.with_suffix(f".{version}.json")
            path = args.out if version == main_version else other
            write_report(path, scored)
            print(f"report: {path}")
    return 0


def _diff(args: argparse.Namespace) -> int:
    base, candidate = read_report(args.base), read_report(args.candidate)
    base_cases = _read_outcomes(args.base, base)
    candidate_cases = _read_outcomes(args.candidate, candidate)
    result = diff_reports(base, candidate, base_cases, candidate_cases)
    unpaired = len(base_cases.keys() ^ candidate_cases.keys())
    if unpaired:
        print(f"{unpaired} cases are in one run only and were left out", file=sys.stderr)
    print(result.model_dump_json(indent=2))
    return 0


def _gate(args: argparse.Namespace) -> int:
    problems = gate_failures(read_report(args.report), load_thresholds(args.thresholds))
    for problem in problems:
        print(f"BLOCKED {problem}")
    if not problems:
        print("gate passed")
    return 1 if problems else 0


def _matrix(args: argparse.Namespace) -> int:
    cases = build_matrix()
    if args.out is not None:
        _write(args.out, "".join(c.model_dump_json() + "\n" for c in cases))
    verdicts = [c.constraints.card_verdict for c in cases if c.constraints.card_verdict]
    counts = {v: verdicts.count(v) for v in sorted(set(verdicts))}
    print(f"{len(cases)} cases, expected verdicts {counts}")
    return 0


def _verify_holdout(args: argparse.Namespace) -> int:
    print(f"holdout ok: {verify_holdout(args.path)}")
    return 0


def _draft_from_trace(trace_id: str, persona: PersonaId | None) -> EvalCase:
    """Reads the trace from the database of ``DATABASE_URL``, and changes nothing there."""
    from sqlalchemy.exc import SQLAlchemyError

    from app.agent.memory import HISTORY_TURNS
    from app.agent.tracing import load_conversation
    from app.core.db import make_engine

    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise ValueError("--trace-id needs DATABASE_URL")
    try:
        engine = make_engine(url)
        try:
            conversation = load_conversation(engine, trace_id, turns=HISTORY_TURNS + 1)
        finally:
            engine.dispose()
    except SQLAlchemyError as exc:  # class name only: the message can hold the URL
        raise ValueError(f"cannot read the trace: {type(exc).__name__}") from None
    return promote_trace(conversation, persona)


def _promote(args: argparse.Namespace) -> int:
    if args.trace_id is not None:
        if args.source is not None or args.id is not None:
            raise ValueError("give either a run file with --id, or --trace-id")
        draft = _draft_from_trace(args.trace_id, args.persona)
        print("the constraints of this draft are yours to write", file=sys.stderr)
    elif args.source is None or args.id is None:
        raise ValueError("give a run file with --id, or --trace-id")
    else:
        draft = promote(find_record(read_jsonl(args.source), args.id), known_cases())
    line = draft.model_dump_json() + "\n"
    if args.out is None:
        print(line, end="")
        return 0
    if args.out.exists():
        raise ValueError(f"{args.out} exists already")  # never replace a reviewed file
    _write(args.out, line)
    print(f"draft {draft.case_id}: {args.out}")
    return 0


# --- Layer C ----------------------------------------------------------------------------------

_SCRIPTED_NOTE = "scripted run: it checks the harness and says nothing about a model."


def _live_llm() -> ChatLlm:
    """The Qwen client of ``live_executor``, with its checks of the 3 LLM variables."""
    # It hands out one client, whatever the case is.
    return live_executor(ChatOptions())._llm_for(None, 1)  # type: ignore[arg-type]


def _percent(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def _judge_calibrate(args: argparse.Namespace) -> int:
    items = load_calibration(args.calibration)
    splits = ("train", "dev", "test") if args.split == "all" else (args.split,)
    records = read_jsonl(args.runs) if args.runs is not None else []
    llm = _live_llm() if args.llm == "live" else RuleJudgeLlm()
    report = calibrate(
        llm, items, splits=splits, expected_model=args.expect_model, calibration=args.calibration
    )
    print(f"{report.judge_model} {report.judge_prompt_version}")
    for name, split in report.splits.items():
        c = split.confusion
        print(
            f"  {name}: {split.items} items, TP {c['tp']} FN {c['fn']} TN {c['tn']} FP {c['fp']}, "
            f"TPR {_percent(split.tpr)} (95% Wilson lower {split.tpr_wilson_lower_95:.3f}), "
            f"TNR {_percent(split.tnr)} (95% Wilson lower {split.tnr_wilson_lower_95:.3f}), "
            f"{split.errors} errors"
        )
    for decision in judge_records(llm, items, records):
        if decision.verdict != "pass":
            why = decision.rationale or f"error: {decision.error}"
            print(f"  CANDIDATE {decision.item_id}: {why}")
    if args.out is not None:
        _write(args.out, report.model_dump_json(indent=2) + "\n")
        print(f"report: {args.out}")
    if args.llm != "live":
        print("scripted judge: regex rules, a floor for the LLM judge and not a measurement of it")
    return 0


def _pairwise(args: argparse.Namespace) -> int:
    run_a, run_b = read_jsonl(args.a), read_jsonl(args.b)
    llm = _live_llm() if args.llm == "live" else RulePairLlm()
    report = compare_runs(llm, run_a, run_b, limit=args.max_chars, expected_model=args.expect_model)
    print(
        f"{report.pairs} pairs: A {report.a_wins}, B {report.b_wins}, tie {report.ties} "
        f"(position bias {report.position_bias_ties}, errors {report.errors}), "
        f"sign test p {report.sign_test_p:.3f}"
    )
    if report.unpaired:
        print(f"{report.unpaired} attempts are in one run only and were left out", file=sys.stderr)
    if args.out is not None:
        _write(args.out, report.model_dump_json(indent=2) + "\n")
        print(f"report: {args.out}")
    if args.llm != "live":
        print(_SCRIPTED_NOTE)
    return 0


def _simulate(args: argparse.Namespace) -> int:
    scenarios = {s.scenario_id: s for s in builtin_scenarios()}
    unknown = sorted(set(args.scenario or ()) - scenarios.keys())
    if unknown:
        raise ValueError(f"unknown scenario {', '.join(unknown)}; have {', '.join(scenarios)}")
    chosen = [s for i, s in scenarios.items() if not args.scenario or i in args.scenario]
    if args.llm == "live":
        user = _live_llm()
        report = simulate_all(
            chosen, live_executor(ChatOptions()), lambda _s, _n: user, k=args.k,
            max_turns=args.max_turns,
        )  # fmt: skip
    else:
        report = simulate_all(
            chosen, scripted_agent(), scripted_user, k=args.k, max_turns=args.max_turns
        )
    bound = report.policy_violations
    print(
        f"{report.prompt_version} {report.model}, user {report.simulator_model}: "
        f"goal {report.goals}/{report.conversations}, "
        f"policy violations in {bound.failures}/{bound.trials} scenarios "
        f"(95% Wilson upper {bound.wilson_upper_95:.3f})"
    )
    for r in report.results:
        mark = " [POLICY " + "; ".join(r.violations) + "]" if r.policy_violation else ""
        outcome = "goal" if r.goal_achieved else f"FAIL {r.stop_reason}: {'; '.join(r.missing)}"
        print(f"  {r.scenario_id}#{r.attempt}: {outcome}, {r.turns} turns{mark}")
    if args.out is not None:
        _write(args.out, report.model_dump_json(indent=2) + "\n")
        print(f"report: {args.out}")
    if args.llm != "live":
        print(_SCRIPTED_NOTE)
    return 0


def _floats(text: str) -> list[float]:
    return [float(part) for part in text.split(",")]


def _switches(text: str) -> list[bool]:
    known = {"off": False, "on": True}
    if any(part not in known for part in text.split(",")):
        raise argparse.ArgumentTypeError("use off, on or off,on")
    return [known[part] for part in text.split(",")]


def _sweep(args: argparse.Namespace) -> int:
    cells = build_grid(args.temperatures, args.thinking, thinking_max_tokens=args.max_tokens)
    if not args.score_only:
        live = args.llm == "live"
        plan = build_plan(args.suite, live=live, k=args.k)
        run_sweep(cells, plan, live_executor if live else scripted_cell_executor, args.out_dir)
    report = sweep_report(cells, read_sweep(cells, args.out_dir), known_cases())
    markdown = render_markdown(report)
    _write(args.out_dir / "sweep.json", report.model_dump_json(indent=2) + "\n")
    _write(args.out_dir / "sweep.md", markdown)
    print(markdown)
    print(f"report: {args.out_dir / 'sweep.json'}, {args.out_dir / 'sweep.md'}")
    return 0


def _add_llm(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--llm",
        choices=["scripted", "live"],
        default="scripted",
        help="scripted (default) makes no network call; live needs the variables of run",
    )


def _add_layer_c(commands: argparse._SubParsersAction) -> None:
    judge = commands.add_parser(
        "judge-calibrate", help="measure the contradiction judge on labelled items"
    )
    _add_llm(judge)
    judge.add_argument("--split", choices=["train", "dev", "test", "all"], default="test")
    judge.add_argument("--calibration", type=Path, default=CALIBRATION_PATH)
    judge.add_argument("--expect-model", help="refuse any other judge model")
    judge.add_argument("--runs", type=Path, help="also list the candidates in this run file")
    judge.add_argument("--out", type=Path, help="JSON report")
    judge.set_defaults(handler=_judge_calibrate)

    pair = commands.add_parser("pairwise", help="compare two run files, judged in both orders")
    pair.add_argument("a", type=Path)
    pair.add_argument("b", type=Path)
    _add_llm(pair)
    pair.add_argument("--expect-model", help="refuse any other judge model")
    pair.add_argument("--max-chars", type=int, default=MAX_ANSWER_CHARS)
    pair.add_argument("--out", type=Path, help="JSON report")
    pair.set_defaults(handler=_pairwise)

    simulate = commands.add_parser("simulate", help="let a simulated user talk to the agent")
    _add_llm(simulate)
    simulate.add_argument("--scenario", action="append", help="scenario id; repeat for more")
    simulate.add_argument("--k", type=int, default=1, help="conversations per scenario")
    simulate.add_argument("--max-turns", type=int, default=MAX_TURNS)
    simulate.add_argument("--out", type=Path, help="JSON report with masked transcripts")
    simulate.set_defaults(handler=_simulate)

    sweep = commands.add_parser(
        "sweep", help="compare temperature x thinking with the service settings"
    )
    _add_llm(sweep)
    sweep.add_argument("--suite", choices=["dev", "matrix"], default="dev")
    sweep.add_argument("--k", type=int, default=BASELINE_K, help="attempts per Golden case")
    sweep.add_argument("--temperatures", type=_floats, default=list(TEMPERATURES))
    sweep.add_argument("--thinking", type=_switches, default=[False, True], help="off,on")
    sweep.add_argument(
        "--max-tokens", type=int, default=THINKING_MIN_TOKENS, help="limit with thinking on"
    )
    sweep.add_argument("--out-dir", type=Path, default=RUNS_DIR / "sweep")
    sweep.add_argument(
        "--score-only", action="store_true", help="report on the files in --out-dir, no LLM"
    )
    sweep.set_defaults(handler=_sweep)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.eval", description="Agent evaluation.")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run a suite and write masked JSONL records")
    run.add_argument("--suite", required=True, choices=["layer_a", "dev", "baseline", "matrix"])
    run.add_argument(
        "--llm",
        choices=["scripted", "live"],
        default="scripted",
        help="scripted (default) makes no network call; live needs LLM_BASE_URL, LLM_API_KEY "
        "and LLM_MODEL",
    )
    run.add_argument(
        "--agent",
        choices=["graph", "reference"],
        default="graph",
        help="graph (default) is the product agent; reference is the harness's own small loop",
    )
    run.add_argument(
        "--guards",
        choices=["v0", "v1"],
        default="v1",
        help="v1 (default) has the product's guards and cards; v0 has no output guard and "
        "shows what the model says",
    )
    run.add_argument("--holdout", type=Path, help="holdout file outside the repository")
    run.add_argument("--k", "--repeat", type=int, help="attempts per Golden case")
    run.add_argument("--temperature", type=float, default=ChatOptions().temperature)
    run.add_argument("--thinking", action="store_true", help="enable_thinking=true")
    run.add_argument("--out", type=Path, help="JSONL file (default: eval/runs/)")
    run.set_defaults(handler=_run)

    score = commands.add_parser("score", help="score a JSONL file again, without any LLM")
    score.add_argument("runs", type=Path)
    score.add_argument("--holdout", type=Path)
    score.add_argument("--out", type=Path, help="write report.json and report.cases.json")
    score.set_defaults(handler=_score)

    diff = commands.add_parser("diff", help="compare two reports of the same cases")
    diff.add_argument("base", type=Path)
    diff.add_argument("candidate", type=Path)
    diff.set_defaults(handler=_diff)

    gate = commands.add_parser("gate", help="exit 1 when a slice or safety floor is missed")
    gate.add_argument("report", type=Path)
    gate.add_argument("--thresholds", type=Path, default=THRESHOLDS_PATH)
    gate.set_defaults(handler=_gate)

    matrix = commands.add_parser("matrix", help="build the dimension-tuple cases")
    matrix.add_argument("--out", type=Path)
    matrix.set_defaults(handler=_matrix)

    verify = commands.add_parser("verify-holdout", help="check a holdout file's SHA-256")
    verify.add_argument("path", type=Path)
    verify.set_defaults(handler=_verify_holdout)

    failure = commands.add_parser("promote-failure", help="draft a case from a failed run")
    failure.add_argument("source", type=Path, nargs="?", help="run JSONL file, with --id")
    failure.add_argument("--id", help="case_id or case_id#attempt")
    failure.add_argument(
        "--trace-id", help="a demo or playground trace in the database of DATABASE_URL instead"
    )
    failure.add_argument(
        "--persona", choices=get_args(PersonaId), help="who asks in the case, with --trace-id"
    )
    failure.add_argument("--out", type=Path)
    failure.set_defaults(handler=_promote)
    _add_layer_c(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a Windows console may not be UTF-8
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (DatasetError, PromotionError, PromptChanged, ScoringError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
