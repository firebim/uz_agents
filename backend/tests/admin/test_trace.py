"""``GET /admin/notices/{id}/trace`` (050 REQ-050-1~5, DT-050-1~4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.api.admin_store import quote_check_result, quote_checks
from app.schemas.extraction import LlmExtraction, VerificationIssue
from tests.admin.fixture_dirs import demo_fixtures
from tests.admin.world import World

DEMO_ID = "demo:welding-2027"


def issue(code: str, severity: str, target: str = "window") -> VerificationIssue:
    return VerificationIssue(target=target, code=code, severity=severity)  # type: ignore[arg-type]


def _case(id_: str, issues: list[VerificationIssue], quote: str | None, expected: tuple):
    return pytest.param(issues, quote, expected, id=id_, marks=pytest.mark.spec(id_))


@pytest.mark.parametrize(
    ("issues", "quote", "expected"),
    [
        _case(
            "DT-050-1",
            [issue("date_unparsed", "warn"), issue("quote_not_found", "error")],
            "Document submission — July 4–31",
            ("failed", "quote_not_found"),
        ),
        _case(
            "DT-050-2",
            [issue("quote_not_found", "warn")],
            "copy of passport",
            ("dropped", "quote_not_found"),
        ),
        _case("DT-050-3", [], None, ("absent", None)),
        _case("DT-050-4", [], "Application form", ("passed", None)),
    ],
)
def test_quote_check_result(issues, quote, expected) -> None:
    assert quote_check_result(issues, quote) == expected


@pytest.mark.spec("DT-050-1")
@pytest.mark.spec("DT-050-2")
@pytest.mark.spec("DT-050-3")
@pytest.mark.spec("DT-050-4")
@pytest.mark.spec("REQ-050-2")
def test_quote_checks_cover_every_slot_from_stored_issues_only() -> None:
    extraction = LlmExtraction.model_validate(
        {
            "is_opportunity": True,
            "window_quote": "W",
            "deadline_may_change_quote": None,
            "submit_where_quote": "S",
            "conditions": [
                {
                    "type": "min_score",
                    "evidence_quote": "C0",
                    "alt_group": None,
                    "months": None,
                    "min_score": 80,
                    "industries": None,
                }
            ],
            "documents": [{"quote": "D0"}, {"quote": "D1"}],
        }
    )
    stored = [
        issue("quote_not_found", "error", "conditions[0]"),
        issue("quote_not_found", "warn", "documents[1]"),
    ]
    checks = [(c.target, c.result, c.code) for c in quote_checks(extraction, stored)]
    assert checks == [
        ("window", "passed", None),
        ("conditions[0]", "failed", "quote_not_found"),
        ("documents[0]", "passed", None),
        ("documents[1]", "dropped", "quote_not_found"),
        ("deadline_may_change", "absent", None),
        ("submit_where", "passed", None),
    ]
    assert quote_checks(None, stored) == []  # no LLM output: no checks


@pytest.fixture
def world(tmp_path: Path):
    w = World(tmp_path, fixtures_dir=demo_fixtures(tmp_path / "fixtures"))
    w.set_clock("2027-07-04")
    yield w
    w.close()


@pytest.mark.spec("REQ-050-1")
@pytest.mark.spec("REQ-050-5")
@pytest.mark.spec("REQ-050-4")
@pytest.mark.spec("REQ-050-13")
def test_trace_lists_every_version_newest_first(world: World) -> None:
    v1 = world.run_job("pipeline", {"mode": "demo_fixture", "path": "v1", "llm": "recorded"})
    broken = world.run_job(
        "pipeline", {"mode": "demo_fixture", "path": "broken", "llm": "recorded"}
    )
    trace = world.trace(DEMO_ID)
    assert [v["version"] for v in trace["versions"]] == [2, 1]
    failed, first = trace["versions"]
    assert failed["verification"] == "extract_failed" and not failed["is_current"]
    assert failed["checks"] == [] and failed["extraction"] is None
    assert failed["reason_codes"] == ["llm_failed"]
    assert failed["rules_input"] is None
    assert first["is_current"] and first["run"]["extraction_source"] == "recorded"
    # REQ-050-13: each version's extraction run names the job run that made it.
    assert first["run"]["run_id"] == v1["run_id"]
    assert failed["run"]["run_id"] == broken["run_id"]
    assert [e["kind"] for e in first["events"]] == ["notice_verified"]
    assert "Document submission — July 4–14" in first["snapshot"]["body_text"]
    assert trace["notice"]["source_kind"] == "demo_fixture"
    assert (trace["notice"]["current_version"], trace["notice"]["latest_version"]) == (1, 2)
    assert trace["eligibility"]["counts"] == {"eligible": 0, "needs_check": 0, "not_eligible": 0}

    missing = world.client.get("/admin/notices/demo:nope/trace", headers=world.admin())
    assert (missing.status_code, missing.json()["code"]) == (404, "notice_not_found")


@pytest.mark.spec("REQ-050-3")
def test_trace_reads_stored_records_only(world: World, monkeypatch) -> None:
    world.run_job("pipeline", {"mode": "demo_fixture", "path": "v1", "llm": "recorded"})
    world.put_profile(9001)

    def forbidden(*_a, **_k):
        raise AssertionError("trace must not call the rules engine or verification")

    import app.ingest.quote_verify as qv
    import app.ingest.verify as verify
    import app.rules.evaluate as rules

    monkeypatch.setattr(rules, "evaluate", forbidden)
    monkeypatch.setattr(verify, "verify_version", forbidden)
    monkeypatch.setattr(qv, "verify_quote", forbidden)
    calls_before = len(world.fake.calls)
    trace = world.trace(DEMO_ID)
    assert trace["eligibility"]["counts"]["eligible"] == 1
    assert len(world.fake.calls) == calls_before  # no Telegram; LLM/HTTP factories raise


def test_trace_needs_admin(world: World) -> None:
    resp = world.client.get(f"/admin/notices/{DEMO_ID}/trace", headers=world.user(9001))
    assert (resp.status_code, resp.json()["code"]) == (403, "admin_forbidden")
