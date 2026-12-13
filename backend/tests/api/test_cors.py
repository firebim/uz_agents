"""CORS allow-list (spec 000 REQ-000-16, AC-000-4)."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app.core.clock import FixedRealClock
from app.core.db import make_engine
from app.core.logging import uninstall_log_masking
from app.core.settings import load_settings
from app.main import create_app

ALLOWED = "https://app.example.pages.dev"
EVIL = "https://evil.example"
ENV = {
    "DATABASE_URL": "sqlite://",
    "TELEGRAM_BOT_TOKEN": "1234567890:TEST-bot-token-not-a-real-one",
    "TELEGRAM_WEBHOOK_SECRET": "test-webhook-secret-value",
    "LLM_BASE_URL": "http://llm.test",
    "LLM_API_KEY": "test-llm-key-value",
    "LLM_MODEL": "qwen-test",
    "ADMIN_TOKEN": "test-admin-token-value",
    "APP_ENV": "development",
    "CORS_ORIGINS": ALLOWED,
    "MINIAPP_URL": ALLOWED,
    "API_BASE_URL": "https://api.example.test",
}


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


@pytest.fixture
def client() -> TestClient:
    settings = load_settings("api", ENV)
    app = create_app(
        settings,
        engine=make_engine("sqlite://"),
        real_clock=FixedRealClock(dt.datetime(2026, 12, 14, tzinfo=dt.UTC)),
        jobs={},
    )
    return TestClient(app)


def _preflight(client: TestClient, origin: str, headers: str = "authorization", method="GET"):
    return client.options(
        "/config",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": headers,
        },
    )


def _allowed_headers(resp) -> set[str]:
    raw = resp.headers.get("access-control-allow-headers", "")
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


@pytest.mark.spec("AC-000-4")
@pytest.mark.spec("REQ-000-16")
def test_cors_allowlist(client: TestClient) -> None:
    evil = _preflight(client, EVIL)
    assert "access-control-allow-origin" not in evil.headers

    good = _preflight(client, ALLOWED)
    assert good.status_code == 200
    assert good.headers["access-control-allow-origin"] == ALLOWED
    assert "authorization" in _allowed_headers(good)

    # Simple requests: only the allowed origin is echoed, never "*".
    assert (
        client.get("/config", headers={"Origin": ALLOWED}).headers["access-control-allow-origin"]
        == ALLOWED
    )
    assert (
        "access-control-allow-origin" not in client.get("/config", headers={"Origin": EVIL}).headers
    )


@pytest.mark.spec("REQ-000-16")
def test_cors_methods_and_headers(client: TestClient) -> None:
    good = _preflight(client, ALLOWED, headers="authorization, content-type", method="PUT")
    methods = {m.strip() for m in good.headers["access-control-allow-methods"].split(",")}
    assert methods == {"GET", "PUT", "POST", "OPTIONS"}
    assert {"authorization", "content-type"} <= _allowed_headers(good)
    assert "x-admin-token" not in _allowed_headers(good)
    assert good.headers["access-control-allow-origin"] != "*"

    # X-Admin-Token is server-to-server only: a browser preflight for it is refused.
    admin = _preflight(client, ALLOWED, headers="x-admin-token", method="PUT")
    assert admin.status_code == 400
    assert "x-admin-token" not in _allowed_headers(admin)

    # DELETE / PATCH are not allowed.
    for method in ("DELETE", "PATCH"):
        assert _preflight(client, ALLOWED, method=method).status_code == 400
