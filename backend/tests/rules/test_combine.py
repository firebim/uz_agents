"""Combining results (020 DT-020-35~41), invariants and purity (REQ-020-1·2·8)."""

from __future__ import annotations

import ast
import datetime as dt
from pathlib import Path

import pytest

from app.rules.combine import combine, group_outcomes
from app.rules.evaluate import evaluate
from app.schemas.eligibility import ConditionResult
from tests.rules.factories import D, cond, notice, profile, replay_expected, replay_notices

RULES_DIR = Path(__file__).resolve().parents[2] / "app" / "rules"


def r(group: int, result: str, code: str | None = None, cid: str | None = None):
    return ConditionResult(
        condition_id=cid or f"c{group}{result}{code or ''}",
        type="other",
        group=group,
        result=result,  # type: ignore[arg-type]
        code=None if result == "pass" else code,
        threshold=None,
        user_value=None,
        inferred=False,
        evidence_quote="q",
    )


def c(id_: str, selected: bool, results: list, status: str, codes: list[str], variant: str = ""):
    return pytest.param(
        selected, results, status, codes, id=f"{id_}{variant}", marks=pytest.mark.spec(id_)
    )


@pytest.mark.parametrize(
    ("selected", "results", "status", "codes"),
    [
        c("DT-020-35", True, [r(1, "pass")], "not_eligible", ["already_selected"]),
        c("DT-020-35", True, [], "not_eligible", ["already_selected"], "-no-conditions"),
        c("DT-020-35", True, [r(1, "fail", "x")], "not_eligible", ["already_selected"], "-fail"),
        c("DT-020-36", False, [], "eligible", ["no_conditions"]),
        c("DT-020-37", False, [r(1, "pass"), r(2, "pass")], "eligible", []),
        c(
            "DT-020-38",
            False,
            [r(1, "fail", "a"), r(2, "unknown", "b"), r(3, "pass")],
            "not_eligible",
            ["a"],
        ),
        c(
            "DT-020-38",
            False,
            [r(1, "fail", "a", "c1"), r(1, "fail", "a", "c2"), r(2, "fail", "b")],
            "not_eligible",
            ["a", "b"],
            "-dedupe",
        ),
        c("DT-020-39", False, [r(1, "pass"), r(2, "unknown", "u")], "needs_check", ["u"]),
        c("DT-020-40", False, [r(1, "fail", "a"), r(1, "pass"), r(2, "pass")], "eligible", []),
        c(
            "DT-020-41",
            False,
            [r(1, "fail", "a", "c1"), r(1, "unknown", "u", "c2"), r(2, "pass")],
            "needs_check",
            ["a", "u"],
        ),
    ],
)
def test_combine(selected: bool, results: list, status: str, codes: list[str]) -> None:
    assert combine(results, selected=selected) == (status, codes)


@pytest.mark.spec("REQ-020-8")
def test_codes_follow_group_then_condition_id() -> None:
    results = [r(2, "unknown", "z", "ca"), r(1, "unknown", "y", "cb"), r(1, "fail", "x", "ca")]
    assert combine(results, selected=False) == ("needs_check", ["x", "y", "z"])
    assert group_outcomes(results) == {1: "unknown", 2: "unknown"}


@pytest.mark.spec("DT-020-35")
@pytest.mark.spec("REQ-020-8")
def test_selected_still_fills_every_condition() -> None:
    n = notice([cond("min_score", {"min_score": 90}), cond("other", group=2)])
    e = evaluate(profile(selected=True), n, None, evaluated_on=D("2026-10-08"))
    assert (e.status, e.codes) == ("not_eligible", ["already_selected"])
    assert [(x.result, x.code) for x in e.conditions] == [
        ("fail", "score_below_min"),
        ("unknown", "unsupported_condition"),
    ]


@pytest.mark.spec("REQ-020-8")
def test_status_invariants_on_replay() -> None:
    """020 §3.3 invariants hold for every replay persona and self report."""
    notices = replay_notices()
    expected = replay_expected()
    for persona in expected["personas"].values():
        for n in notices.values():
            for on_list in (None, "yes", "no"):
                e = evaluate(profile(**persona), n, on_list, evaluated_on=D("2026-10-08"))
                groups = group_outcomes(e.conditions)
                for x in e.conditions:
                    if x.result == "pass":
                        assert (x.code, x.threshold, x.user_value) == (None, None, None)
                    else:
                        assert x.code
                if e.status == "eligible":
                    assert set(groups.values()) <= {"pass"}
                elif e.status == "not_eligible":
                    assert "fail" in groups.values()
                    assert e.codes
                else:
                    assert "fail" not in groups.values()
                    assert e.codes
                assert len(e.codes) == len(set(e.codes))


@pytest.mark.spec("REQ-020-2")
def test_today_independent() -> None:
    """Same inputs give the same Eligibility (except ``evaluated_on``) on any date."""
    notices = replay_notices()
    for persona in replay_expected()["personas"].values():
        p = profile(**persona)
        for n in notices.values():
            for on_list in (None, "yes", "no"):
                days = [D("2020-01-01"), D("2026-10-08"), D("2027-07-21"), D("2099-12-31")]
                outs = [
                    evaluate(p, n, on_list, evaluated_on=d).model_dump(exclude={"evaluated_on"})
                    for d in days
                ]
                assert all(o == outs[0] for o in outs)


FORBIDDEN_MODULES = (
    "app.core",
    "app.llm",
    "app.api",
    "app.ingest",
    "app.jobs",
    "app.notify",
    "sqlmodel",
    "sqlalchemy",
    "httpx",
    "openai",
    "requests",
    "urllib",
    "socket",
    "fastapi",
    "time",
)
FORBIDDEN_CALLS = {
    ("date", "today"),
    ("datetime", "now"),
    ("datetime", "utcnow"),
    ("datetime", "today"),
    ("time", "time"),
}


@pytest.mark.spec("REQ-020-1")
def test_rules_pure() -> None:
    """``app/rules`` imports no Clock/DB/network/LLM and never reads the wall clock."""
    files = sorted(RULES_DIR.glob("*.py"))
    assert {f.name for f in files} >= {
        "expiry.py",
        "conditions.py",
        "combine.py",
        "phase.py",
        "alerts.py",
        "evaluate.py",
        "input_hash.py",
    }
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for name in names:
                for bad in FORBIDDEN_MODULES:
                    assert not (name == bad or name.startswith(bad + ".")), (path.name, name)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                owner = node.func.value
                owner_name = (
                    owner.id
                    if isinstance(owner, ast.Name)
                    else owner.attr
                    if isinstance(owner, ast.Attribute)
                    else ""
                )
                assert (owner_name, node.func.attr) not in FORBIDDEN_CALLS, (
                    path.name,
                    node.lineno,
                )


@pytest.mark.spec("REQ-020-7")
def test_input_hash_tracks_inputs_only() -> None:
    n = replay_notices()["govuz:231352"]
    p = profile()
    base = evaluate(p, n, None, evaluated_on=D("2026-10-08")).input_hash
    assert evaluate(p, n, None, evaluated_on=dt.date(2030, 1, 1)).input_hash == base
    assert (
        evaluate(
            p.model_copy(update={"lang": "ko"}), n, None, evaluated_on=D("2026-10-08")
        ).input_hash
        == base
    )
    changed = [
        evaluate(p, n, "yes", evaluated_on=D("2026-10-08")),
        evaluate(
            p.model_copy(update={"eps_topik_score": 70}), n, None, evaluated_on=D("2026-10-08")
        ),
        evaluate(
            p,
            n.model_copy(update={"published_on": D("2026-10-09")}),
            None,
            evaluated_on=D("2026-10-08"),
        ),
    ]
    quote = n.conditions[0].model_copy(update={"evidence_quote": "other words"})
    changed.append(
        evaluate(
            p,
            n.model_copy(update={"conditions": [quote, *n.conditions[1:]]}),
            None,
            evaluated_on=D("2026-10-08"),
        )
    )
    hashes = {e.input_hash for e in changed}
    assert base not in hashes and len(hashes) == len(changed)
