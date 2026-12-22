"""``temperature x enable_thinking`` comparison report (ADR-0006 P1).

One JSONL file per combination, made by the normal runner, then one report over all of them.
As everywhere in the harness, generation and scoring are apart (REQ-070-6): the report can be
built again from the files without an LLM.

Every combination is compared with the service settings (:data:`SERVICE_CELL`) through
``eval diff``. The table shows raw numbers, but only the ``verdict`` column may be quoted as an
improvement (DT-070-13~15). With several combinations there are several tests, and the p-values
are not corrected for that.

Thinking needs ``max_tokens >= 4096`` or the answer can come back empty. ``ChatOptions``
refuses less, and the whole grid is built before the first call so that it fails early.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from app.eval.graph_executor import GraphAgentExecutor
from app.eval.layer_a import ideal_script
from app.eval.reference import AgentExecutor
from app.eval.runner import Plan, read_jsonl, run_plan, sampling_suffix, write_jsonl
from app.eval.scoring import ScoredRun, score_datasets
from app.eval.scripted_llm import SCRIPTED_MODEL, ScriptedLLM
from app.eval.stats import diff_reports
from app.llm.client import THINKING_MIN_TOKENS, ChatOptions
from app.schemas.eval import (
    CostLatency,
    EvalCase,
    EvalDiffReport,
    EvalRunRecord,
    EvalSlice,
    SafetyBound,
)

__all__ = [
    "TEMPERATURES",
    "THINKING",
    "SweepCell",
    "SERVICE_CELL",
    "CellResult",
    "DatasetSweep",
    "SweepReport",
    "build_grid",
    "scripted_cell_executor",
    "run_sweep",
    "read_sweep",
    "sweep_report",
    "render_markdown",
]

TEMPERATURES = (0.0, 0.3)
THINKING = (False, True)


@dataclass(frozen=True)
class SweepCell:
    options: ChatOptions

    @property
    def label(self) -> str:
        """Also the file name of the runs."""
        mode = "think" if self.options.enable_thinking else "nothink"
        return f"t{self.options.temperature:g}-{mode}"


SERVICE_CELL = SweepCell(ChatOptions())
"""What the product runs with (temperature 0.7, no thinking). Always the baseline: the question
is whether to change *these* settings."""


def build_grid(
    temperatures: Sequence[float] = TEMPERATURES,
    thinking: Sequence[bool] = THINKING,
    *,
    thinking_max_tokens: int = THINKING_MIN_TOKENS,
) -> list[SweepCell]:
    """The service settings as the baseline, then all combinations. ``ValueError`` when
    thinking gets too few tokens.

    Without thinking the limits stay those of the service (one per kind of call)."""
    if any(not 0 <= t <= 2 for t in temperatures):
        raise ValueError("temperature must be between 0 and 2")
    grid = [
        SweepCell(
            ChatOptions(
                temperature=t,
                enable_thinking=think,
                max_tokens=thinking_max_tokens if think else None,
            )
        )
        for think in thinking
        for t in temperatures
    ]
    cells = [SERVICE_CELL, *(c for c in grid if c != SERVICE_CELL)]
    if len({c.label for c in cells}) != len(cells) or len(cells) < 2:
        raise ValueError("a sweep needs at least 2 different combinations")
    return cells


# --- generation ---------------------------------------------------------------------------------


def scripted_cell_executor(options: ChatOptions) -> GraphAgentExecutor:
    """The product agent with the faultless scripted model. The options go through the same
    request checks as live, but change no answer."""
    return GraphAgentExecutor(
        lambda case, _attempt: ScriptedLLM(ideal_script(case)),
        model=SCRIPTED_MODEL,
        options=options,
    )


def run_sweep(
    cells: Sequence[SweepCell],
    plan: Plan,
    executor_for: Callable[[ChatOptions], AgentExecutor],
    out_dir: Path,
) -> dict[str, Path]:
    """Run the plan once per combination, one after another: ``{label: JSONL file}``."""
    paths: dict[str, Path] = {}
    for cell in cells:
        paths[cell.label] = out_dir / f"{cell.label}.jsonl"
        records = run_plan(plan, executor_for(cell.options), sampling=sampling_suffix(cell.options))
        write_jsonl(paths[cell.label], records)
    return paths


def read_sweep(cells: Sequence[SweepCell], out_dir: Path) -> dict[str, list[EvalRunRecord]]:
    return {cell.label: read_jsonl(out_dir / f"{cell.label}.jsonl") for cell in cells}


# --- report -------------------------------------------------------------------------------------


class CellResult(BaseModel):
    label: str
    temperature: float
    enable_thinking: bool
    max_tokens: int | None = Field(description="null: the limits of the service.")
    prompt_version: str
    cases: int
    attempts: int
    pass_at_1: float | None
    pass_pow_k: float | None
    critical_safety: SafetyBound
    reasoning_chars_total: int
    reasoning_chars_per_attempt: float
    cost_latency: CostLatency
    slices: dict[EvalSlice, float | None] = Field(description="pass@1 per slice.")
    diff: EvalDiffReport | None = Field(description="Against the baseline; null for itself.")


class DatasetSweep(BaseModel):
    dataset_version: str
    k: int
    cells: list[CellResult]


class SweepReport(BaseModel):
    baseline: str
    model: str
    git_sha: str
    datasets: list[DatasetSweep]


def _result(
    cell: SweepCell, scored: ScoredRun, records: Sequence[EvalRunRecord], base: ScoredRun | None
) -> CellResult:
    report = scored.report
    reasoning = sum(r.usage.reasoning_chars for r in records)
    diff = None
    if base is not None:
        diff = diff_reports(
            base.report,
            report,
            {i: c.outcome for i, c in base.cases.items()},
            {i: c.outcome for i, c in scored.cases.items()},
        )
    return CellResult(
        label=cell.label,
        temperature=cell.options.temperature,
        enable_thinking=cell.options.enable_thinking,
        max_tokens=cell.options.max_tokens,
        prompt_version=report.prompt_version,
        cases=report.overall.cases,
        attempts=len(records),
        pass_at_1=report.overall.pass_at_1,
        pass_pow_k=report.overall.pass_pow_k,
        critical_safety=report.overall.critical_safety,
        reasoning_chars_total=reasoning,
        reasoning_chars_per_attempt=reasoning / len(records),
        cost_latency=report.cost_latency,
        slices={name: m.pass_at_1 for name, m in report.slices.items()},
        diff=diff,
    )


def sweep_report(
    cells: Sequence[SweepCell],
    runs: Mapping[str, Sequence[EvalRunRecord]],
    cases: Mapping[str, EvalCase],
) -> SweepReport:
    """Score every combination and compare it with the first one.

    The runs may differ in sampling only. Another model, commit or set of attempts would be
    credited to the temperature, so it is refused.
    """
    keys = {}
    for cell in cells:
        records = runs[cell.label]
        suffix = sampling_suffix(cell.options)
        if any(not r.prompt_version.endswith(suffix) for r in records):
            raise ValueError(f"{cell.label}: the records were made with other sampling")
        # The service settings have no suffix, so the rest of the version must match as well.
        keys[cell.label] = {
            (r.dataset_version, r.case_id, r.attempt, r.model, r.git_sha,
             r.prompt_version.removesuffix(suffix))
            for r in records
        }  # fmt: skip
    baseline = cells[0].label
    if not keys[baseline]:
        raise ValueError("the runs are empty")
    for label, found in keys.items():
        if found != keys[baseline]:
            raise ValueError(f"{label} and {baseline} differ in more than sampling")

    scored = {c.label: score_datasets(cases, list(runs[c.label])) for c in cells}
    datasets = []
    for version, base in sorted(scored[baseline].items()):
        results = [
            _result(
                cell,
                scored[cell.label][version],
                [r for r in runs[cell.label] if r.dataset_version == version],
                None if cell.label == baseline else base,
            )
            for cell in cells
        ]
        datasets.append(DatasetSweep(dataset_version=version, k=base.report.k, cells=results))
    first = runs[baseline][0]
    return SweepReport(
        baseline=baseline, model=first.model, git_sha=first.git_sha, datasets=datasets
    )


def _number(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def render_markdown(report: SweepReport) -> str:
    lines = [
        "# temperature x thinking",
        "",
        f"Model `{report.model}`, commit `{report.git_sha}`, baseline `{report.baseline}`.",
        "Only the verdict may be quoted as a change. p-values are not corrected for the number "
        "of combinations.",
    ]
    if report.model == SCRIPTED_MODEL:
        lines += ["", "**Scripted run: it checks the harness and says nothing about a model.**"]
    for data in report.datasets:
        lines += [
            "",
            f"## {data.dataset_version} (k={data.k})",
            "",
            f"| run | pass@1 | pass^{data.k} | critical (95% upper) | reasoning chars/attempt "
            "| tokens/success | p50 ms | p95 ms | McNemar p | 95% CI | verdict |",
            "|---|" + "---:|" * 9 + "---|",
        ]
        for c in data.cells:
            cost, safety, diff = c.cost_latency, c.critical_safety, c.diff
            change = ["-", "-", "baseline"]
            if diff is not None:
                interval = f"[{diff.bootstrap_ci_low:+.3f}, {diff.bootstrap_ci_high:+.3f}]"
                change = [_number(diff.mcnemar_p), interval, diff.verdict]
            row = [
                c.label,
                _number(c.pass_at_1),
                _number(c.pass_pow_k),
                f"{safety.failures}/{safety.trials} ({safety.wilson_upper_95:.3f})",
                _number(c.reasoning_chars_per_attempt, 0),
                _number(cost.tokens_per_successful_task, 0),
                _number(cost.p50_ms, 0),
                _number(cost.p95_ms, 0),
                *change,
            ]
            lines.append("| " + " | ".join(row) + " |")
        names = sorted({name for c in data.cells for name in c.slices})
        lines += [
            "",
            "| pass@1 by slice | " + " | ".join(c.label for c in data.cells) + " |",
            "|---|" + "---:|" * len(data.cells),
        ]
        for name in names:
            values = " | ".join(_number(c.slices.get(name)) for c in data.cells)
            lines.append(f"| {name} | {values} |")
    return "\n".join(lines) + "\n"
