"""``temperature x thinking`` report (ADR-0006 P1, REQ-070-8·9)."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from app.eval import cli
from app.eval.cli import main
from app.eval.runner import Plan, PlannedCase, build_plan, read_jsonl
from app.eval.sweep import (
    build_grid,
    read_sweep,
    render_markdown,
    run_sweep,
    scripted_cell_executor,
    sweep_report,
)
from app.llm.client import THINKING_MIN_TOKENS, ChatOptions
from app.schemas.agent import AgentUsage
from tests.eval.factories import case, record

LABELS = ["t0.7-nothink", "t0-nothink", "t0.3-nothink", "t0-think", "t0.3-think"]
SUFFIX = dict(zip(LABELS, ["", "+t0", "+t0.3", "+t0+think", "+t0.3+think"], strict=True))


def made_runs(passed: dict[str, int], cases: int = 12, k: int = 3):
    """Records where the first ``passed[label]`` cases pass every attempt."""
    known = {f"c{i:02d}": case(f"c{i:02d}", forbidden_patterns=["BAD"]) for i in range(cases)}
    runs = {
        label: [
            record(
                case_=c,
                attempt=n,
                reply="fine" if i < passed.get(label, cases) else "BAD",
                prompt_version="p1" + SUFFIX[label],
                latency_ms=100 * n,
                usage=AgentUsage(
                    input_tokens=80, output_tokens=20,
                    reasoning_chars=900 if label.endswith("-think") else 0,
                ),
            )
            for i, c in enumerate(known.values())
            for n in range(1, k + 1)
        ]
        for label in LABELS
    }  # fmt: skip
    return known, runs


def test_grid_and_thinking_token_guard() -> None:
    cells = build_grid()
    assert [c.label for c in cells] == LABELS
    assert [c.options.max_tokens for c in cells] == [None, None, None, 4096, 4096]
    assert cells[0].options == ChatOptions()  # what the product runs with
    with pytest.raises(ValueError, match=str(THINKING_MIN_TOKENS)):
        build_grid(thinking_max_tokens=THINKING_MIN_TOKENS - 1)
    with pytest.raises(ValueError, match="at least 2"):
        build_grid([0.7], [False])
    with pytest.raises(ValueError, match="between 0 and 2"):
        build_grid([-1, 0])


@pytest.mark.spec("REQ-070-9")
def test_report_compares_every_cell_with_the_baseline() -> None:
    known, runs = made_runs({"t0.7-nothink": 2, "t0.3-nothink": 3})
    report = sweep_report(build_grid(), runs, known)
    assert report.baseline == "t0.7-nothink"
    (data,) = report.datasets
    cells = {c.label: c for c in data.cells}
    assert data.k == 3 and cells["t0.7-nothink"].diff is None
    assert cells["t0.3-nothink"].diff.verdict == "inconclusive_noise"
    assert cells["t0-think"].diff.verdict == "significant_improvement"
    assert cells["t0-think"].pass_pow_k == 1.0
    assert cells["t0-think"].reasoning_chars_per_attempt == 900
    assert cells["t0.7-nothink"].reasoning_chars_total == 0
    # 36 attempts of 100 tokens for 6 successes
    assert cells["t0.7-nothink"].cost_latency.tokens_per_successful_task == 600
    cost = cells["t0-think"].cost_latency
    assert (cost.p50_ms, cost.p95_ms) == (200, 300)

    text = render_markdown(report)
    for expected in (*LABELS, "pass^3", "significant_improvement", "baseline", "what_if_calendar"):
        assert expected in text


def test_cells_that_differ_in_more_than_sampling_are_refused() -> None:
    known, runs = made_runs({})
    cells = build_grid()
    with pytest.raises(ValueError, match="more than sampling"):
        sweep_report(cells, runs | {"t0-think": runs["t0-think"][:-1]}, known)
    other = [r.model_copy(update={"model": "other"}) for r in runs["t0-think"]]
    with pytest.raises(ValueError, match="more than sampling"):
        sweep_report(cells, runs | {"t0-think": other}, known)
    with pytest.raises(ValueError, match="other sampling"):
        sweep_report(cells, runs | {"t0-think": runs["t0-nothink"]}, known)
    with pytest.raises(ValueError, match="more than sampling"):  # the baseline has no suffix
        sweep_report(cells, runs | {"t0.7-nothink": runs["t0-nothink"]}, known)


def test_each_cell_runs_with_its_own_options(tmp_path) -> None:
    c = case(must_call=["get_my_profile"])
    plan = Plan("dev", 0, (PlannedCase(c, 2),))
    options = []

    def executor_for(cell_options):
        options.append(cell_options)
        return scripted_cell_executor(cell_options)

    cells = build_grid()
    paths = run_sweep(cells, plan, executor_for, tmp_path)
    assert options == [cell.options for cell in cells]
    assert [len(read_jsonl(p)) for p in paths.values()] == [2] * 5
    report = sweep_report(cells, read_sweep(cells, tmp_path), {c.case_id: c})
    assert all(cell.pass_at_1 == 1 for cell in report.datasets[0].cells)


def test_command_and_score_only(tmp_path, capsys, monkeypatch) -> None:
    def small_plan(*args, **kwargs):
        plan = build_plan(*args, **kwargs)
        return replace(plan, planned=plan.planned[:8])

    monkeypatch.setattr(cli, "build_plan", small_plan)
    args = ["sweep", "--suite", "matrix", "--out-dir", str(tmp_path)]
    small = ["--temperatures", "0,0.3", "--thinking", "off"]
    assert main([*args, *small]) == 0
    first = (tmp_path / "sweep.json").read_text("utf-8")
    assert len(json.loads(first)["datasets"][0]["cells"]) == 3
    assert "Scripted run" in (tmp_path / "sweep.md").read_text("utf-8")
    assert main([*args, *small, "--score-only"]) == 0
    assert (tmp_path / "sweep.json").read_text("utf-8") == first
    capsys.readouterr()
    assert main([*args, "--max-tokens", "512"]) == 2
    assert "4096" in capsys.readouterr().err
