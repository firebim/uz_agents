"""``create_app`` wires every router to the database (T-16 integration, 000 §3.3)."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlencode

import pytest
from sqlalchemy import inspect
from sqlmodel import Session

from app.core.auth import sign_init_data
from app.notify.store import get_dm_status
from tests.admin.world import REAL_NOW, D, E, World
from tests.notify.fakes import BOT_TOKEN

DEMO_ID = "demo:welding-2027"


def _tma(user: dict) -> str:
    fields = {"auth_date": str(int(REAL_NOW.timestamp())), "user": json.dumps(user)}
    fields["hash"] = sign_init_data(fields, BOT_TOKEN)
    return "tma " + urlencode(fields)


@pytest.fixture
def world(tmp_path: Path):
    w = World(tmp_path)
    yield w
    w.close()


def test_every_router_and_table(world: World) -> None:
    paths = set(world.app.openapi()["paths"])
    for path in (
        "/health",
        "/config",
        "/admin/clock",
        "/admin/jobs/{job}",
        "/admin/dashboard",
        "/admin/notices/{notice_id}/trace",
        "/admin/demo/reset",
        "/me",
        "/me/profile",
        "/opportunities",
        "/me/notices/{notice_id}/self-report",
        "/notices/{notice_id}",
        "/notices/{notice_id}/calendar.ics",
        "/me/notices/{notice_id}/calendar/send",
        "/me/notify",
        "/telegram/webhook",
    ):
        assert path in paths, path
    tables = set(inspect(world.engine).get_table_names())
    assert {
        "app_settings",
        "notices",
        "notice_versions",
        "bot_contacts",
        "sent_alerts",
        "profiles",
        "eligibilities",
        "self_reports",
        "job_runs",
    } <= tables


@pytest.mark.spec("REQ-030-8")
def test_user_routes_use_db_and_init_data(world: World) -> None:
    world.set_clock("2027-07-04")
    world.run_job(
        "pipeline", {"mode": "demo_fixture", "path": "welding-2027-v1", "llm": "recorded"}
    )
    # A first request with allows_write_to_pm=true lifts not_allowed (DT-030-5), on 020 routes.
    auth = {"Authorization": _tma({"id": D, "language_code": "ko", "allows_write_to_pm": True})}
    assert world.client.get("/me", headers=auth).json() == {"profile": None, "expiry": None}
    with Session(world.engine) as session:
        assert get_dm_status(session, D) == "allowed"

    world.put_profile(D)  # lang=uz
    [opportunity] = world.opportunities(D)
    assert opportunity["notice"]["id"] == DEMO_ID
    assert opportunity["eligibility"]["status"] == "eligible"

    detail = world.client.get(f"/notices/{DEMO_ID}", headers=world.user(D)).json()
    assert detail["deadline"] == "2027-07-14" and detail["source_kind"] == "demo_fixture"
    base = world.settings.api_base_url.rstrip("/")
    assert detail["calendar_url"] == f"{base}/notices/demo%3Awelding-2027/calendar.ics?lang=uz"

    ics = world.client.get(f"/notices/{DEMO_ID}/calendar.ics?lang=uz")
    assert ics.status_code == 200 and "DTSTART" in ics.text

    # No profile: the first-visit language from language_code (000 REQ-000-21).
    other = world.client.get(f"/notices/{DEMO_ID}", headers=world.user(E)).json()
    assert other["calendar_url"].endswith("lang=uz")
