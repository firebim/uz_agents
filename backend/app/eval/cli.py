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
from app.eval.matrix import build_matrix
from app.eval.promote_failure import PromotionError, find_record, promote, promote_trace
from app.eval.runner import (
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
from app.eval.stats import CaseOutcome, diff_reports
from app.llm.client import ChatOptions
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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a Windows console may not be UTF-8
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except (DatasetError, PromotionError, ScoringError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
