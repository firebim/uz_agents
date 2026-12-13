"""``GET /config`` and ``PUT /admin/clock`` (spec 000 REQ-000-4·6·10·17, AC-000-1)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.clock import BusinessClock, FixedRealClock
from app.core.db import create_core_tables, db_clock_reader, make_engine
from app.core.locks import JobContext, run_job_cli
from app.core.logging import uninstall_log_masking
from app.core.settings import load_settings
from app.main import create_app

ADMIN_TOKEN = "test-admin-token-value"
ADMIN = {"X-Admin-Token": ADMIN_TOKEN}
ENV = {
    "DATABASE_URL": "sqlite://",
    "TELEGRAM_BOT_TOKEN": "1234567890:TEST-bot-token-not-a-real-one",
    "TELEGRAM_WEBHOOK_SECRET": "test-webhook-secret-value",
    "LLM_BASE_URL": "http://llm.test",
    "LLM_API_KEY": "test-llm-key-value",
    "LLM_MODEL": "qwen-test",
    "ADMIN_TOKEN": ADMIN_TOKEN,
    "APP_ENV": "development",
    "CORS_ORIGINS": "https://app.example.pages.dev",
    "MINIAPP_URL": "https://app.example.pages.dev",
    "API_BASE_URL": "https://api.example.test",
}
REAL_NOW = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


def _client(engine, **env: str) -> TestClient:
    settings = load_settings("api", {**ENV, **env})
    return TestClient(
        create_app(settings, engine=engine, real_clock=FixedRealClock(REAL_NOW), jobs={})
    )


@pytest.mark.spec("AC-000-1")
@pytest.mark.spec("REQ-000-4")
@pytest.mark.spec("REQ-000-17")
def test_admin_clock_shared_with_jobs(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'shared.db').as_posix()}"
    api = _client(make_engine(url))  # CLOCK_TODAY is not set
    assert api.get("/config").json()["clock_source"] == "system"

    resp = api.put("/admin/clock", json={"date": "2027-07-04"}, headers=ADMIN)
    assert resp.status_code == 200
    expected = {
        "today": "2027-07-04",
        "clock_source": "admin",
        "demo_mode": True,
        "languages": ["uz", "ru", "ko", "en"],
    }
    assert resp.json() == expected
    assert api.get("/config").json() == expected

    # The job CLI is another process: its own engine on the same DB, no CLOCK_TODAY.
    cli_engine = make_engine(url)
    create_core_tables(cli_engine)
    cli_clock = BusinessClock(FixedRealClock(REAL_NOW), db_clock_date=db_clock_reader(cli_engine))
    runs: list[JobContext] = []

    # Without --allow-demo the cron CLI skips while demo_mode is on (REQ-000-17).
    code = run_job_cli(
        "pipeline", runs.append, engine=cli_engine, business_clock=cli_clock,
        real_clock=FixedRealClock(REAL_NOW),
    )  # fmt: skip
    assert (code, runs) == (0, [])

    code = run_job_cli(
        "pipeline", runs.append, engine=cli_engine, business_clock=cli_clock,
        real_clock=FixedRealClock(REAL_NOW), allow_demo=True,
    )  # fmt: skip
    assert code == 0 and len(runs) == 1
    assert runs[0].business.today == dt.date(2027, 7, 4)
    assert runs[0].business.clock_source == "admin"
    assert runs[0].trigger == "cli"

    # Clearing the DB value returns both sides to the system date.
    resp = api.put("/admin/clock", json={"date": None}, headers=ADMIN)
    assert resp.json()["clock_source"] == "system" and resp.json()["demo_mode"] is False
    assert resp.json()["today"] == "2026-12-14"
    assert cli_clock.resolve().clock_source == "system"


@pytest.mark.spec("DT-000-9")
@pytest.mark.spec("REQ-000-6")
def test_config_from_env_and_back_after_clear() -> None:
    api = _client(make_engine("sqlite://"), CLOCK_TODAY="2026-10-08")
    assert api.get("/config").json() == {
        "today": "2026-10-08",
        "clock_source": "env",
        "demo_mode": True,
        "languages": ["uz", "ru", "ko", "en"],
    }
    api.put("/admin/clock", json={"date": "2027-07-04"}, headers=ADMIN)
    assert api.get("/config").json()["clock_source"] == "admin"
    api.put("/admin/clock", json={"date": None}, headers=ADMIN)
    assert api.get("/config").json()["today"] == "2026-10-08"


@pytest.mark.spec("REQ-000-4")
@pytest.mark.parametrize(
    "body",
    [
        {"date": "2027-7-4"},
        {"date": "2027-02-30"},
        {"date": "2027-07-04T00:00:00"},
        {"date": 1783123200},
        {"date": ""},
        {},
        {"date": "2027-07-04", "extra": 1},
        ["2027-07-04"],
    ],
)
def test_admin_clock_rejects_bad_dates(body: object) -> None:
    api = _client(make_engine("sqlite://"))
    resp = api.put("/admin/clock", json=body, headers=ADMIN)
    assert resp.status_code == 422
    assert resp.json() == {"code": "invalid_request", "message_key": "error.invalid_input"}
    assert api.get("/config").json()["clock_source"] == "system"


@pytest.mark.spec("REQ-000-10")
def test_admin_clock_requires_admin() -> None:
    api = _client(make_engine("sqlite://"), ADMIN_TELEGRAM_IDS="777001", ALLOW_MOCK_AUTH="true")
    body = {"date": "2027-07-04"}
    for headers in (
        {},
        {"X-Admin-Token": "wrong"},
        {"Authorization": "mock 777002"},  # authenticated, not an admin
        {"Authorization": "Bearer test-admin-token-value"},
    ):
        resp = api.put("/admin/clock", json=body, headers=headers)
        assert resp.status_code == 403
        assert resp.json() == {"code": "admin_forbidden", "message_key": "error.generic"}
    # A non-admin also gets 403 (not 422) for a bad body: auth is checked first.
    assert api.put("/admin/clock", json={"date": "x"}).status_code == 403
    assert api.get("/config").json()["clock_source"] == "system"

    resp = api.put("/admin/clock", json=body, headers={"Authorization": "mock 777001"})
    assert resp.status_code == 200 and resp.json()["clock_source"] == "admin"


def test_unknown_route_uses_error_response() -> None:
    api = _client(make_engine("sqlite://"))
    resp = api.get("/no-such-route")
    assert resp.status_code == 404
    assert resp.json() == {"code": "not_found", "message_key": "error.generic"}
    resp = api.post("/config")
    assert resp.status_code == 405
    assert resp.json()["code"] == "method_not_allowed"
