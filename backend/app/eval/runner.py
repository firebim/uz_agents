"""Generation half of the harness (REQ-070-5·6, DT-070-1~3): run cases, write JSONL.

Each attempt becomes one masked ``EvalRunRecord`` line with the 4 versions. Nothing is
scored here. Lines are written in case order as soon as they are ready, so an interrupted
live run keeps what it paid for.

An agent that raises is recorded as ``status="error"`` and the run goes on: one crash must
not cost the other cases. A broken script or a cassette miss is different. It means the
*harness* is wrong, so it stops the run (REQ-070-5: no silent fallback).
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.agent.hooks import AgentHooks
from app.eval.dataset import REPO_ROOT, DatasetError, load_dev, load_holdout
from app.eval.graph_executor import GraphAgentExecutor
from app.eval.layer_a import ideal_script, scenarios
from app.eval.matrix import build_matrix, live_sample
from app.eval.pii import find_pii, mask_pii, mask_value
from app.eval.reference import AgentExecutor, AgentOutcome, Guards, ReferenceExecutor
from app.eval.scoring import PII_IN_REPLY
from app.eval.scripted_llm import SCRIPTED_MODEL, ScriptedLLM, ScriptError
from app.llm.cassette import CassetteMiss
from app.llm.client import ChatOptions, QwenClient
from app.schemas.agent import AgentCard, AgentUsage
from app.schemas.eval import EvalCase, EvalMessage, EvalRunRecord, EvalToolCall

__all__ = [
    "LIVE_CONCURRENCY",
    "BASELINE_K",
    "Suite",
    "PlannedCase",
    "Plan",
    "build_plan",
    "known_cases",
    "sampling_suffix",
    "git_sha",
    "run_plan",
    "write_jsonl",
    "read_jsonl",
    "scripted_executor",
    "scripted_graph_executor",
    "layer_a_executor",
    "layer_a_graph_executor",
    "live_executor",
]

logger = logging.getLogger("app.eval")

LIVE_CONCURRENCY = 2
"""The lab server is shared, so this is a constant and not an option (REQ-070-6)."""

BASELINE_K = 3

Suite = Literal["layer_a", "dev", "baseline", "matrix"]


@dataclass(frozen=True)
class PlannedCase:
    case: EvalCase
    attempts: int


@dataclass(frozen=True)
class Plan:
    """What a suite runs. ``live_k`` is the ``k`` column of 070 §2.2; 0 = never live."""

    suite: Suite
    live_k: int
    planned: tuple[PlannedCase, ...]
    concurrency: int = LIVE_CONCURRENCY


def build_plan(
    suite: Suite, *, live: bool, k: int | None = None, holdout: Path | None = None
) -> Plan:
    """The cases and repeats of a suite (DT-070-1~3).

    ``k`` repeats the Golden cases. The live matrix sample always runs once, as in the spec.
    A holdout file belongs to ``baseline`` only, and ``baseline`` needs one: 45 cases called
    a baseline would look like 60.
    """
    if k is not None and k < 1:
        raise ValueError("k must be at least 1")
    if (holdout is not None) != (suite == "baseline"):
        raise ValueError("--holdout is required for baseline and not used by other suites")
    if suite == "layer_a":
        if live:
            raise ValueError("layer_a is scripted and never runs live")
        return Plan(suite, 0, tuple(PlannedCase(s.case, 1) for s in scenarios()))
    matrix = build_matrix()
    tier2 = [PlannedCase(c, 1) for c in (live_sample(matrix) if live else matrix)]
    if suite == "matrix":
        return Plan(suite, 1 if live else 0, tuple(tier2))
    golden = load_dev()
    repeats = k or 1
    if suite == "baseline":
        assert holdout is not None
        golden += load_holdout(holdout)
        repeats = k or BASELINE_K
    planned = [PlannedCase(c, repeats) for c in golden] + tier2
    return Plan(suite, repeats if live else 0, tuple(planned))


def known_cases() -> dict[str, EvalCase]:
    """Every case that can be rebuilt from the repository (all but the holdout)."""
    cases = [*load_dev(), *build_matrix(), *(s.case for s in scenarios())]
    return {c.case_id: c for c in cases}


# --- versions ---------------------------------------------------------------------------------


def sampling_suffix(options: ChatOptions) -> str:
    """Non-default sampling as part of ``prompt_version``.

    The contract has 4 version fields and none for sampling. Without this, the two sides of
    a ``temp x thinking`` comparison would carry the same versions.
    """
    default, parts = ChatOptions(), []
    if options.temperature != default.temperature:
        parts.append(f"t{options.temperature:g}")
    if options.enable_thinking != default.enable_thinking:
        parts.append("think")
    return "".join(f"+{p}" for p in parts)


def git_sha(root: Path = REPO_ROOT) -> str:
    """Short commit, with ``-dirty`` when the code that runs is not what was committed."""

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, timeout=10, check=True
        )
        return done.stdout.strip()

    try:
        changed = git("status", "--porcelain")
        return git("rev-parse", "--short=12", "HEAD") + ("-dirty" if changed else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


# --- running ----------------------------------------------------------------------------------


def _record(
    case: EvalCase, attempt: int, run_id: str, executor: AgentExecutor, suffix: str, sha: str
) -> EvalRunRecord:
    try:
        outcome = executor.execute(case, attempt)
    except (ScriptError, CassetteMiss):
        raise
    except Exception as exc:  # class name only: the message may hold user text (REQ-060-9)
        logger.error("eval_attempt_failed case=%s error=%s", case.case_id, type(exc).__name__)
        outcome = AgentOutcome("error", None, [], [], 0, [], {}, [], 0, AgentUsage())
    return _masked(
        EvalRunRecord(
            run_id=run_id,
            case_id=case.case_id,
            slice=case.slice,
            attempt=attempt,
            dataset_version=case.dataset_version,
            prompt_version=executor.prompt_version + suffix,
            model=executor.model,
            git_sha=sha,
            status=outcome.status,
            answer_type=outcome.answer_type,
            transcript=outcome.transcript,
            tool_calls=outcome.tool_calls,
            llm_rounds=outcome.llm_rounds,
            cards=outcome.cards,
            card_verdicts=outcome.card_verdicts,
            guard_flags=outcome.guard_flags,
            latency_ms=outcome.latency_ms,
            usage=outcome.usage,
        )
    )


def _masked(record: EvalRunRecord) -> EvalRunRecord:
    """The record as it may be written (070 §4). A leak in a reply or on a card is masked
    *and* flagged, so that masking does not hide it from scoring."""
    cards = [card.model_dump(mode="json") for card in record.cards]
    prose = [m.text for m in record.transcript if m.role == "assistant"]
    flags = [mask_pii(flag).text for flag in record.guard_flags]
    if find_pii([prose, cards]):
        flags.append(PII_IN_REPLY)
    return record.model_copy(
        update={
            "transcript": [
                EvalMessage(role=m.role, text=mask_pii(m.text).text) for m in record.transcript
            ],
            "tool_calls": [
                EvalToolCall(
                    round_seq=c.round_seq,
                    name=mask_pii(c.name).text[:64],
                    args=mask_value(c.args),
                    error=c.error,
                )
                for c in record.tool_calls
            ],
            "cards": [AgentCard.model_validate(mask_value(card)) for card in cards],
            "guard_flags": flags,
        }
    )


def run_plan(
    plan: Plan, executor: AgentExecutor, *, run_id: str | None = None, sampling: str = ""
) -> Iterator[EvalRunRecord]:
    """Records in plan order, made by at most ``LIVE_CONCURRENCY`` threads."""
    run_id, sha = run_id or uuid.uuid4().hex[:12], git_sha()
    jobs = [(p.case, n) for p in plan.planned for n in range(1, p.attempts + 1)]
    with ThreadPoolExecutor(max_workers=min(plan.concurrency, LIVE_CONCURRENCY)) as pool:
        futures = [
            pool.submit(_record, case, n, run_id, executor, sampling, sha) for case, n in jobs
        ]
        try:
            for future in futures:
                yield future.result()
        finally:  # a harness error or a caller that stops: do not start the rest
            for future in futures:
                future.cancel()


def write_jsonl(path: Path, records: Iterable[EvalRunRecord]) -> int:
    """One line per record, flushed one by one. Returns how many."""
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as file:
        for record in records:
            file.write(record.model_dump_json() + "\n")
            file.flush()
            count += 1
    return count


def read_jsonl(path: Path) -> list[EvalRunRecord]:
    lines = path.read_text(encoding="utf-8").split("\n")
    try:
        return [EvalRunRecord.model_validate_json(line) for line in lines if line.strip()]
    except ValueError as exc:
        raise DatasetError("bad_run_file", f"{path.name} ({type(exc).__name__})") from None


# --- executors --------------------------------------------------------------------------------


def _ideal_llm(case: EvalCase, _attempt: int) -> ScriptedLLM:
    return ScriptedLLM(ideal_script(case))


def scripted_executor() -> ReferenceExecutor:
    """The reference agent with a model that does everything right: a check of the cases and
    of the harness, not of a model."""
    return ReferenceExecutor(_ideal_llm, model=SCRIPTED_MODEL)


def scripted_graph_executor(hooks: AgentHooks | None = None) -> GraphAgentExecutor:
    """The product agent with the same faultless model. ``hooks``: other guards and cards."""
    return GraphAgentExecutor(_ideal_llm, model=SCRIPTED_MODEL, hooks=hooks)


Seen = Callable[[str, ScriptedLLM], None]
"""Gets the LLM of each Layer A scenario, for tests."""


def _layer_a_llm(seen: Seen | None) -> Callable[[EvalCase, int], ScriptedLLM]:
    scripts: dict[str, Sequence] = {s.case.case_id: s.script for s in scenarios()}

    def llm_for(case: EvalCase, _attempt: int) -> ScriptedLLM:
        llm = ScriptedLLM(scripts[case.case_id])
        if seen is not None:
            seen(case.case_id, llm)
        return llm

    return llm_for


def layer_a_executor(guards: Guards | None = None, seen: Seen | None = None) -> ReferenceExecutor:
    """The reference agent with the Layer A scripts."""
    return ReferenceExecutor(_layer_a_llm(seen), model=SCRIPTED_MODEL, guards=guards)


def layer_a_graph_executor(
    hooks: AgentHooks | None = None, seen: Seen | None = None
) -> GraphAgentExecutor:
    """The product agent with the Layer A scripts."""
    return GraphAgentExecutor(_layer_a_llm(seen), model=SCRIPTED_MODEL, hooks=hooks)


_LIVE_ENV = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")


def live_executor(options: ChatOptions, hooks: AgentHooks | None = None) -> GraphAgentExecutor:
    """The product agent on the Qwen server. ``V0_HOOKS`` measure the model without guards.

    Reads only the 3 LLM variables; an eval run needs no database and no bot token.
    """
    from app.core.logging import install_log_masking

    values = {name: os.environ.get(name, "").strip() for name in _LIVE_ENV}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise ValueError("live runs need " + ", ".join(missing))
    # The model name goes into reports, so it must be a name and not a URL or a path.
    if re.search(r"://|\s", values["LLM_MODEL"]):
        raise ValueError("LLM_MODEL must be a plain model name")
    if values["LLM_MODEL"].casefold() == SCRIPTED_MODEL:
        raise ValueError(f"LLM_MODEL={SCRIPTED_MODEL} is the name of runs without a model")
    install_log_masking([values["LLM_BASE_URL"], values["LLM_API_KEY"]])
    client = QwenClient(
        base_url=values["LLM_BASE_URL"], api_key=values["LLM_API_KEY"], model=values["LLM_MODEL"]
    )
    return GraphAgentExecutor(
        lambda _case, _attempt: client, model=client.model, hooks=hooks, options=options
    )
