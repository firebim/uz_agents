"""Demo scenario 2027-07-04, scenes 1~4 end to end (050 §5 AC-050-2~5).

One app per test (``tests.admin.world.World``): temp SQLite file, fake Telegram HTTP server,
fixed ``RealClock``, no LLM and no outside network. Each test replays the scenes before its
own scene through the same admin API the presets use (050 §3.4), then checks its scene.
Scene 0 (AC-050-1) is in ``tests/admin/test_demo_reset.py``.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from sqlmodel import Session

from app.core.source_label import source_label
from app.notify.render import demo_footer
from app.notify.store import list_sent_alerts
from app.schemas.notice import NoticeForRules
from tests.admin.world import D, E, H, World
from tests.conftest import FIXTURES, load_json

DEMO_ID = "demo:welding-2027"
EXPECTED = FIXTURES / "expected"


@pytest.fixture
def world(tmp_path: Path):
    w = World(tmp_path)
    yield w
    w.close()


def scene0(w: World) -> None:
    """Accounts allowed DMs, ``clock_demo``, reset (scenario §1.3)."""
    w.allow_dm(D, E, H)
    w.preset("clock_demo")
    resp = w.client.post("/admin/demo/reset", headers=w.admin())
    assert resp.status_code == 200, resp.text


def scene1(w: World) -> list[dict]:
    return w.preset("replay_2026")


def scene2(w: World) -> list[dict]:
    w.preset("clock_demo")
    for user in (D, E, H):
        w.put_profile(user)
    return w.preset("demo_open")


def scene3(w: World) -> None:
    for user in (D, E, H):
        w.opportunities(user)
    w.put_profile(H, expiry_date_exact="2028-07-20")


def kinds_sent(w: World, user: int) -> list[str]:
    with Session(w.engine) as session:
        return [
            a.kind
            for a in list_sent_alerts(session)
            if a.user_id == user and a.status == "sent" and a.notice_id == DEMO_ID
        ]


def _demo_opportunity(w: World, user: int) -> dict:
    return next(o for o in w.opportunities(user) if o["notice"]["id"] == DEMO_ID)


@pytest.mark.spec("AC-050-2")
def test_scene1_replay(world: World) -> None:
    scene0(world)
    runs = scene1(world)

    assert [r["display_status"] for r in runs] == ["succeeded", "succeeded"]
    for run in runs:
        assert run["business_date"] == "2026-10-08"
        assert run["request"]["mode"] == "snapshot" and run["request"]["llm"] == "recorded"
        assert run["notify_report"]["sent"] == 0
    assert world.fake.calls == []  # no Telegram call; LLM/HTTP factories would have raised

    for notice_id in ("229236", "231352"):
        trace = world.trace(f"govuz:{notice_id}")
        current = next(v for v in trace["versions"] if v["is_current"])
        assert current["verification"] == "passed"
        assert current["run"]["extraction_source"] == "recorded"
        assert not [c for c in current["checks"] if c["result"] in ("failed", "dropped")]
        expected = load_json(EXPECTED / f"{notice_id}.extraction.json")["rules_input"]
        assert NoticeForRules.model_validate(current["rules_input"]) == (
            NoticeForRules.model_validate(expected)
        )

    first = world.trace("govuz:229236")["versions"][0]["rules_input"]
    assert (first["open_on"], first["deadline"]) == ("2026-10-06", "2026-10-23")

    days = {}
    for notice_id in ("govuz:229236", "govuz:231352"):
        row = world.row(notice_id)
        assert row["state"] == "active" and row["phase"] == "open"
        label = source_label(
            row["source_kind"], source_url=row["source_url"], snapshot_at=_dt(row["snapshot_at"])
        )
        assert label.mark == "[CACHED] 2026-12-13 12:44"
        days[notice_id] = row["days_left"]
    assert days == {"govuz:229236": 15, "govuz:231352": 10}


@pytest.mark.spec("AC-050-3")
def test_scene2_demo_open(world: World) -> None:
    scene0(world)
    scene1(world)
    world.fake.calls.clear()
    [run] = scene2(world)

    assert run["display_status"] == "succeeded"
    assert run["notify_report"]["sent"] == 2
    trace = world.trace(DEMO_ID)
    v1 = trace["versions"][0]
    assert (v1["version"], v1["verification"]) == (1, "passed")
    assert (v1["rules_input"]["open_on"], v1["rules_input"]["deadline"]) == (
        "2027-07-04",
        "2027-07-14",
    )

    assert len(world.messages_to(E)) == 0
    for user, lang in ((D, "uz"), (H, "ru")):
        [message] = world.messages_to(user)
        lines = message["text"].split("\n")
        assert lines[0] == "[DEMO]"
        footer = demo_footer("admin", _date("2027-07-04"), lang)
        assert footer is not None and lines[-1] == footer
        assert "2027-07-14 (D-10)" in message["text"]
        assert kinds_sent(world, user) == ["new_notice"]
    assert len(world.fake.sent()) == 2

    row = world.row(DEMO_ID)
    assert row["state"] == "active"
    assert row["counts"] == {"eligible": 1, "needs_check": 1, "not_eligible": 1}
    reach = row["reach"]
    assert (reach["targets"], reach["reached"], reach["not_sent"]) == (2, 2, 0)
    assert (row["first_sent_on"], row["lag_days"], row["days_left"]) == ("2027-07-04", 0, 10)
    assert row["source_kind"] == "demo_fixture"


@pytest.mark.spec("AC-050-4")
def test_scene3_reasons_match_trace(world: World) -> None:
    scene0(world)
    scene1(world)
    scene2(world)

    d, e, h = (_demo_opportunity(world, u)["eligibility"] for u in (D, E, H))
    assert d["status"] == "eligible"
    assert (e["status"], e["codes"]) == ("not_eligible", ["validity_too_short"])
    assert (h["status"], h["codes"]) == ("needs_check", ["validity_boundary_month"])
    h_validity = next(c for c in h["conditions"] if c["type"] == "validity_after")
    assert h_validity["threshold"] == "2028-07-15"

    world.put_profile(H, expiry_date_exact="2028-07-20")
    assert _demo_opportunity(world, H)["eligibility"]["status"] == "eligible"

    trace_resp = world.client.get(f"/admin/notices/{DEMO_ID}/trace", headers=world.admin())
    dash_resp = world.client.get("/admin/dashboard", headers=world.admin())
    trace = trace_resp.json()
    targets = {c["target"]: c["result"] for c in trace["versions"][0]["checks"]}
    assert targets == {
        "window": "passed",
        **{f"conditions[{i}]": "passed" for i in range(4)},
        **{f"documents[{i}]": "passed" for i in range(3)},
        "deadline_may_change": "passed",
        "submit_where": "passed",
    }
    summary = trace["eligibility"]
    assert summary["counts"] == {"eligible": 2, "needs_check": 0, "not_eligible": 1}
    validity = next(c for c in summary["conditions"] if c["type"] == "validity_after")
    assert (validity["pass_count"], validity["fail_count"]) == (2, 1)
    assert validity["codes"] == {"validity_too_short": 1}

    for body in (trace_resp.text, dash_resp.text):  # REQ-050-11
        for user in (D, E, H):
            assert str(user) not in body
        for ym in ("2026-09", "2026-02", "2026-07"):
            assert ym not in body

    denied = world.client.get("/admin/dashboard", headers=world.user(D))
    assert denied.status_code == 403
    assert denied.json()["code"] == "admin_forbidden"


@pytest.mark.spec("AC-050-5")
def test_scene4_d7_change_and_fabricated(world: World) -> None:
    scene0(world)
    scene1(world)
    scene2(world)
    scene3(world)
    world.fake.calls.clear()

    [d7] = world.preset("demo_d7")
    assert d7["job"] == "remind"
    assert (d7["display_status"], d7["business_date"]) == ("succeeded", "2027-07-07")
    for user in (D, H):
        assert kinds_sent(world, user) == ["new_notice", "deadline_d7"]
    assert world.messages_to(E) == []

    [change] = world.preset("demo_change")
    assert change["display_status"] == "succeeded"
    trace = world.trace(DEMO_ID)
    v2 = next(v for v in trace["versions"] if v["version"] == 2)
    assert v2["verification"] == "passed" and v2["is_current"]
    assert [(e["kind"], e["old_deadline"], e["new_deadline"]) for e in v2["events"]] == [
        ("deadline_changed", "2027-07-14", "2027-07-20")
    ]
    for user in (D, H):
        assert kinds_sent(world, user) == ["new_notice", "deadline_d7", "deadline_changed"]
    assert world.messages_to(E) == []

    sent_before = len(world.fake.sent())
    [fabricated] = world.preset("demo_fabricated")
    assert fabricated["display_status"] == "succeeded"
    trace = world.trace(DEMO_ID)
    assert [v["version"] for v in trace["versions"]] == [3, 2, 1]
    v3 = trace["versions"][0]
    assert v3["verification"] == "held" and not v3["is_current"]
    window = next(c for c in v3["checks"] if c["target"] == "window")
    assert (window["result"], window["code"]) == ("failed", "quote_not_found")
    assert v3["events"] == []
    assert (trace["notice"]["current_version"], trace["notice"]["latest_version"]) == (2, 3)
    row = world.row(DEMO_ID)
    assert row["state"] == "active_with_held"
    assert row["latest_reason_codes"] == ["quote_not_found"]
    assert len(world.fake.sent()) == sent_before


# --- helpers ---------------------------------------------------------------------------------


def _date(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def _dt(value: str | None) -> dt.datetime | None:
    return dt.datetime.fromisoformat(value) if value else None
