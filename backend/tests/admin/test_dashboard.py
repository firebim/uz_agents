"""``GET /admin/dashboard`` (050 REQ-050-7~11·14, DT-050-5~19)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from app.api.admin_store import ReachInput, reach_stat
from app.jobs.job_runs import ABANDONED_AFTER, display_status
from tests.admin.fixture_dirs import demo_fixtures
from tests.admin.world import ADMIN_TOKEN, D, E, H, World
from tests.notify.fakes import BOT_TOKEN

DEMO_ID = "demo:welding-2027"

# --- DT-050-5~9 ------------------------------------------------------------------------------

FILLED_ACTIVE = {"open_on", "deadline", "phase", "days_left", "counts", "reach", "published_on"}


def _state_case(id_: str, paths: list[str], state: str, codes, filled: set[str]):
    return pytest.param(paths, state, codes, filled, id=id_, marks=pytest.mark.spec(id_))


@pytest.mark.spec("REQ-050-8")
@pytest.mark.parametrize(
    ("paths", "state", "codes", "filled"),
    [
        _state_case(
            "DT-050-5",
            ["v1"],
            "active",
            None,
            FILLED_ACTIVE | {"first_sent_on", "lag_days"},
        ),
        _state_case(
            "DT-050-6",
            ["v1", "v3"],
            "active_with_held",
            ["quote_not_found"],
            FILLED_ACTIVE | {"first_sent_on", "lag_days", "latest_reason_codes"},
        ),
        _state_case("DT-050-7", ["info"], "info", None, {"published_on"}),
        _state_case("DT-050-8", ["v3"], "held", ["quote_not_found"], {"latest_reason_codes"}),
        _state_case(
            "DT-050-9", ["broken"], "extract_failed", ["llm_failed"], {"latest_reason_codes"}
        ),
    ],
)
def test_notice_state(tmp_path: Path, paths, state, codes, filled) -> None:
    world = World(tmp_path, fixtures_dir=demo_fixtures(tmp_path / "fixtures"))
    try:
        world.allow_dm(D)
        world.set_clock("2027-07-04")
        world.put_profile(D)
        for path in paths:
            run = world.run_job(
                "pipeline", {"mode": "demo_fixture", "path": path, "llm": "recorded"}
            )
            assert run["display_status"] == "succeeded"
        row = world.row(DEMO_ID)
        assert row["state"] == state
        assert row["latest_reason_codes"] == codes
        optional = {
            "latest_reason_codes",
            "published_on",
            "open_on",
            "deadline",
            "phase",
            "days_left",
            "counts",
            "reach",
            "first_sent_on",
            "lag_days",
        }
        assert {k for k in optional if row[k] is not None} == filled
        if state.startswith("active"):
            assert (row["days_left"], row["phase"], row["lag_days"]) == (10, "open", 0)
            assert row["counts"] == {"eligible": 1, "needs_check": 0, "not_eligible": 0}
    finally:
        world.close()


# --- DT-050-10~15 ----------------------------------------------------------------------------


def _reach_case(id_: str, alerts, targets, dm, mode, expected: dict[str, int]):
    return pytest.param(alerts, targets, dm, mode, expected, id=id_, marks=pytest.mark.spec(id_))


@pytest.mark.spec("REQ-050-9")
@pytest.mark.parametrize(
    ("alerts", "targets", "dm", "mode", "expected"),
    [
        _reach_case(
            "DT-050-10",
            [(1, "failed"), (1, "sent"), (1, "unknown")],
            {1},
            {},
            "dm",
            {"targets": 1, "reached": 1},
        ),
        _reach_case("DT-050-11", [(1, "pending"), (1, "unknown")], set(), {}, "dm", {"unknown": 1}),
        _reach_case(
            "DT-050-12",
            [(1, "blocked"), (1, "pending")],
            {1},
            {},
            "dm",
            {"targets": 1, "in_progress": 1},
        ),
        _reach_case(
            "DT-050-13",
            [(1, "blocked"), (1, "failed"), (2, "failed_permanent"), (3, "failed")],
            {1, 2},
            {},
            "dm",
            {"targets": 2, "blocked": 1, "failed": 2},
        ),
        _reach_case(
            "DT-050-14",
            [],
            {1, 2},
            {1: "allowed"},
            "channel",
            {"targets": 2, "not_sent": 2},
        ),
        _reach_case(
            "DT-050-15",
            [],
            {1, 2, 3},
            {1: "allowed", 2: "blocked"},
            "dm",
            {"targets": 3, "not_sent": 3, "not_sent_no_dm": 2},
        ),
    ],
)
def test_reach_counts(alerts, targets, dm, mode, expected) -> None:
    stat = reach_stat(ReachInput(alerts=alerts, targets=targets, dm_status=dm), mode)
    data = stat.model_dump()
    assert {k: v for k, v in data.items() if v} == expected
    with_alerts = len({u for u, _ in alerts})
    assert stat.reached + stat.unknown + stat.in_progress + stat.blocked + stat.failed == (
        with_alerts
    )
    assert stat.not_sent_no_dm <= stat.not_sent <= stat.targets


# --- DT-050-16~19 ----------------------------------------------------------------------------

STARTED = dt.datetime(2027, 7, 4, 3, 0, tzinfo=dt.UTC)


@pytest.mark.spec("REQ-050-14")
@pytest.mark.parametrize(
    ("status", "age", "expected"),
    [
        pytest.param(
            "running",
            ABANDONED_AFTER,
            "running",
            id="DT-050-16",
            marks=pytest.mark.spec("DT-050-16"),
        ),
        pytest.param(
            "running",
            ABANDONED_AFTER + dt.timedelta(seconds=1),
            "abandoned",
            id="DT-050-17",
            marks=pytest.mark.spec("DT-050-17"),
        ),
        pytest.param(
            "succeeded",
            dt.timedelta(days=3),
            "succeeded",
            id="DT-050-18",
            marks=pytest.mark.spec("DT-050-18"),
        ),
        pytest.param(
            "failed", dt.timedelta(0), "failed", id="DT-050-19", marks=pytest.mark.spec("DT-050-19")
        ),
    ],
)
def test_run_display_status(status: str, age: dt.timedelta, expected: str) -> None:
    assert display_status(status, STARTED, STARTED + age) == expected


# --- REQ-050-7·11 ----------------------------------------------------------------------------


@pytest.mark.spec("REQ-050-7")
@pytest.mark.spec("REQ-050-11")
@pytest.mark.spec("REQ-050-4")
@pytest.mark.spec("REQ-050-10")
def test_no_personal_values(tmp_path: Path) -> None:
    world = World(tmp_path, fixtures_dir=demo_fixtures(tmp_path / "fixtures"))
    try:
        world.allow_dm(D, E, H)
        world.set_clock("2026-10-08")
        world.run_job("pipeline", {"mode": "snapshot", "path": "229236", "llm": "recorded"})
        world.set_clock("2027-07-04")
        for user in (D, E, H):
            world.put_profile(user, selected=user == E)
        world.clock.set(world.clock.now() + dt.timedelta(minutes=1))  # the later run
        world.run_job("pipeline", {"mode": "demo_fixture", "path": "v1", "llm": "recorded"})
        assert len(world.fake.sent()) == 2

        dash = world.client.get("/admin/dashboard", headers=world.admin())
        trace = world.client.get(f"/admin/notices/{DEMO_ID}/trace", headers=world.admin())
        data = dash.json()
        assert data["users"] == {"profiles": 3, "dm_allowed": 3, "selected": 1}
        assert data["notifier_mode"] == "dm" and data["config"]["demo_mode"] is True
        assert [n["id"] for n in data["notices"]] == [DEMO_ID, "govuz:229236"]  # newest first
        assert len(data["runs"]) == 2 and data["runs"][0]["business_date"] == "2027-07-04"
        # REQ-050-10: first new_notice alert on the day of publication.
        demo = data["notices"][0]
        assert (demo["published_on"], demo["first_sent_on"], demo["lag_days"]) == (
            "2027-07-04",
            "2027-07-04",
            0,
        )
        # REQ-050-4: counts only, no person or profile value.
        summary = trace.json()["eligibility"]
        assert summary["counts"]["eligible"] + summary["counts"]["needs_check"] >= 1
        assert {"pass_count", "fail_count", "unknown_count", "codes"} <= set(
            summary["conditions"][0]
        )

        texts = [m["text"] for m in (c.payload for c in world.fake.sent())]
        for body in (dash.text, trace.text):
            for user in (D, E, H):
                assert str(user) not in body
            for value in ("2026-09", "2026-02", "2026-07", "threshold", "user_value"):
                assert value not in body
            assert "recipient" not in body
            for secret in (ADMIN_TOKEN, BOT_TOKEN):
                assert secret not in body
            for text in texts:
                assert text not in body
    finally:
        world.close()


def test_dashboard_needs_admin(tmp_path: Path) -> None:
    world = World(tmp_path)
    try:
        resp = world.client.get("/admin/dashboard", headers=world.user(D))
        assert (resp.status_code, resp.json()["code"]) == (403, "admin_forbidden")
        assert world.client.get("/admin/dashboard", headers=world.user(E)).status_code == 200
    finally:
        world.close()
