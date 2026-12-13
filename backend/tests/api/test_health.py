"""``GET /health`` (spec 000 REQ-000-12·13, AC-000-3)."""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session

from app.api import health as health_api
from app.core.clock import FixedRealClock
from app.core.db import create_core_tables, make_engine, write_clock_date
from app.core.logging import uninstall_log_masking
from app.core.settings import load_settings
from app.main import create_app

ENV = {
    "DATABASE_URL": "sqlite://",
    "TELEGRAM_BOT_TOKEN": "1234567890:TEST-bot-token-not-a-real-one",
    "TELEGRAM_WEBHOOK_SECRET": "test-webhook-secret-value",
    "LLM_BASE_URL": "http://llm.test",
    "LLM_API_KEY": "test-llm-key-value",
    "LLM_MODEL": "qwen-test",
    "ADMIN_TOKEN": "test-admin-token-value",
    "APP_ENV": "development",
    "CORS_ORIGINS": "https://app.example.pages.dev",
    "MINIAPP_URL": "https://app.example.pages.dev",
    "API_BASE_URL": "https://api.example.test",
    "RENDER_GIT_COMMIT": "abcdef0123456789",
}
REAL_NOW = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


def _client(engine, **env: str) -> TestClient:
    settings = load_settings("api", {**ENV, **env})
    app = create_app(settings, engine=engine, real_clock=FixedRealClock(REAL_NOW), jobs={})
    return TestClient(app)


@pytest.mark.spec("AC-000-3")
@pytest.mark.spec("REQ-000-12")
@pytest.mark.spec("REQ-000-13")
def test_health_db_ok_and_down(tmp_path: Path) -> None:
    # --- DB up: 200 ok, and the DB really gets queried -------------------------------
    engine = make_engine(f"sqlite:///{(tmp_path / 'health.db').as_posix()}")
    create_core_tables(engine)
    with Session(engine) as session:
        write_clock_date(session, dt.date(2027, 7, 4))
        session.commit()
    statements: list[str] = []
    event.listen(
        engine, "before_cursor_execute", lambda *a: statements.append(a[2].lower()), named=False
    )

    resp = _client(engine).get("/health")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "db": "ok",
        "business_date": "2027-07-04",
        "clock_source": "admin",
        "version": "abcdef0",
    }
    assert any(s.strip() == "select 1" for s in statements)
    assert any("app_settings" in s for s in statements)

    # --- DB unreachable: 503 degraded within 5 seconds --------------------------------
    missing = tmp_path / "no-such-dir" / "db.sqlite"
    down = _client(make_engine(f"sqlite:///{missing.as_posix()}"))
    started = time.monotonic()
    resp = down.get("/health")
    assert time.monotonic() - started < 5
    assert resp.status_code == 503
    assert resp.json() == {
        "status": "degraded",
        "db": "error",
        "business_date": None,
        "clock_source": None,
        "version": "abcdef0",
    }


@pytest.mark.spec("REQ-000-13")
def test_health_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """A DB that hangs is cut off at the limit (5 s in production, shortened here)."""
    engine = make_engine("sqlite://")
    client = _client(engine)
    client.app.state.services.health_timeout_seconds = 0.2

    def hang(_engine):
        time.sleep(1.0)
        return None

    monkeypatch.setattr(health_api, "check_db", hang)
    started = time.monotonic()
    resp = client.get("/health")
    assert time.monotonic() - started < 1.0
    assert resp.status_code == 503
    assert resp.json()["db"] == "error"


@pytest.mark.spec("REQ-000-12")
def test_health_without_settings_row_uses_env_then_system() -> None:
    engine = make_engine("sqlite://")
    create_core_tables(engine)
    assert _client(engine, CLOCK_TODAY="2026-10-08").get("/health").json()["clock_source"] == "env"
    body = _client(engine).get("/health").json()
    assert (body["business_date"], body["clock_source"]) == ("2026-12-14", "system")


@pytest.mark.spec("REQ-000-12")
def test_health_missing_table_is_degraded() -> None:
    """``app_settings`` read is part of the probe: no table means the DB is not usable."""
    resp = _client(make_engine("sqlite://")).get("/health")
    # create_app creates the table on start; drop it to simulate an unmigrated DB.
    assert resp.status_code == 200
    engine = make_engine("sqlite://")
    app = create_app(
        load_settings("api", ENV), engine=engine, real_clock=FixedRealClock(REAL_NOW), init_db=False
    )
    resp = TestClient(app).get("/health")
    assert resp.status_code == 503
    assert resp.json()["status"] == "degraded"
