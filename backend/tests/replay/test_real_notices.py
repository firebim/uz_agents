"""Replay of the two real notices (010 AC-010-1·2, intent '판정이 맞다').

``pipeline --mode snapshot --llm recorded`` over ``fixtures/notices/real/<n>`` must give
exactly ``fixtures/expected/<n>.extraction.json``, with no network and no LLM call.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pytest
from sqlmodel import Session

from app.core.clock import FixedBusinessClock, FixedRealClock
from app.core.db import make_engine
from app.core.locks import run_job_cli
from app.ingest.store import NoticeStore
from app.jobs.pipeline import PipelineDeps, make_pipeline_job
from app.schemas.notice import NoticeForRules, PipelineRunRequest
from tests.conftest import FIXTURES, load_json
from tests.ingest.factories import FakeLlm, MockWeb

NOW = dt.datetime(2026, 12, 14, 3, 0, tzinfo=dt.UTC)
BUSINESS = dt.date(2026, 10, 8)


def replay(tmp_path, number: str) -> dict[str, Any]:
    engine = make_engine(f"sqlite:///{tmp_path / 'replay.sqlite'}")
    web = MockWeb()
    llm = FakeLlm()
    captured: list[Any] = []
    deps = PipelineDeps(
        real_clock=FixedRealClock(NOW),
        llm_factory=lambda: llm,
        http_client_factory=web.client,
        evaluate=lambda notices, business: captured.append((list(notices), business)),
    )
    job = make_pipeline_job(deps, PipelineRunRequest(mode="snapshot", path=number, llm="recorded"))
    code = run_job_cli(
        "pipeline",
        job,
        engine=engine,
        business_clock=FixedBusinessClock(BUSINESS, "system"),
        real_clock=FixedRealClock(NOW),
    )
    assert code == 0
    notice_id = f"govuz:{number}"
    with Session(engine) as session:
        store = NoticeStore(session)
        (version,) = store.versions(notice_id)
        snapshot = store.get_snapshot(version.snapshot_id)
        (run,) = store.runs(notice_id)
        rules = store.rules_input(notice_id)
        notice = store.get_notice(notice_id)
        events = store.events(notice_id)
    return {
        "web": web,
        "llm": llm,
        "version": version,
        "snapshot": snapshot,
        "run": run,
        "rules": rules,
        "notice": notice,
        "events": events,
        "evaluated": captured,
    }


def check_expected(out: dict[str, Any], number: str) -> dict[str, Any]:
    expected = load_json(FIXTURES / "expected" / f"{number}.extraction.json")
    version, snapshot, rules = out["version"], out["snapshot"], out["rules"]
    actual = {
        "notice_id": version.notice_id,
        "version": version.version,
        "kind": version.kind,
        "verification": version.verification,
        "issues": version.issues,
        "html_title": snapshot.html_title,
        "published_on": snapshot.published_on.isoformat(),
        "documents": version.documents,
        "submit_where": version.submit_where,
    }
    for key, value in actual.items():
        assert value == expected[key], key
    # 100% match of the 020 input, both as a model and as JSON.
    assert rules == NoticeForRules.model_validate(expected["rules_input"])
    assert json.loads(rules.model_dump_json()) == expected["rules_input"]
    assert version.rules_input is not None
    # Attachment links: not in the body, never requested.
    for link in expected["attachment_links_removed"]:
        assert link not in snapshot.body_text
    # No network, no LLM (REQ-010-11).
    assert out["web"].requests == []
    assert out["llm"].extract_inputs == [] and out["llm"].summary_inputs == []
    assert out["run"].extraction_source == "recorded"
    assert out["run"].verification == "passed"
    return expected


@pytest.mark.spec("AC-010-1")
def test_shipbuilding_229236(tmp_path):
    out = replay(tmp_path, "229236")
    check_expected(out, "229236")
    rules = out["rules"]
    assert (rules.kind, rules.verification) == ("opportunity", "passed")
    assert (rules.open_on, rules.deadline) == (dt.date(2026, 10, 6), dt.date(2026, 10, 23))
    by_type = {c.type: c for c in rules.conditions if c.type != "birth_year_range"}
    assert by_type["validity_after"].params == {"anchor_date": "2027-02-05", "months": 6}
    assert by_type["registration_pending"].group == by_type["validity_after"].group
    assert by_type["min_score"].params == {"min_score": 80}
    assert by_type["other"].group == by_type["min_score"].group
    births = [c.params for c in rules.conditions if c.type == "birth_year_range"]
    assert births == [
        {"born_from": "1992-01-02", "born_to": None},
        {"born_from": None, "born_to": "2006-12-31"},
    ]
    assert rules.deadline_may_change is True
    assert rules.source_kind == "snapshot"
    assert rules.snapshot_at == dt.datetime(2026, 12, 13, 7, 44, 53, tzinfo=dt.UTC)
    # First current version: one notice_verified event.
    assert [(e.kind, e.new_deadline) for e in out["events"]] == [
        ("notice_verified", dt.date(2026, 10, 23))
    ]
    # The evaluate hook got the current NoticeForRules and the run's business date.
    ((notices, business),) = out["evaluated"]
    assert [n.id for n in notices] == ["govuz:229236"] and business.today == BUSINESS


@pytest.mark.spec("AC-010-2")
def test_sector_switch_231352(tmp_path):
    out = replay(tmp_path, "231352")
    expected = check_expected(out, "231352")
    rules = out["rules"]
    assert rules.verification == "passed"
    assert (rules.open_on, rules.deadline) == (None, dt.date(2026, 10, 18))
    assert rules.published_on == dt.date(2026, 10, 8)
    assert [c.type for c in rules.conditions] == ["on_list", "expiring_within_months", "industry"]
    assert rules.conditions[1].params == {"anchor_date": None, "months": None}
    assert rules.conditions[2].params == {"industries": ["manufacturing"]}
    pdf = expected["attachment_links_removed"][0]
    assert pdf not in out["snapshot"].body_text and ".pdf" not in out["snapshot"].body_text
    assert pdf in out["snapshot"].raw_html  # the original HTML is kept as it was
    assert out["web"].urls == []
