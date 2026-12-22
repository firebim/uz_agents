"""``.env.example`` lists every 000 §3.5 variable by name and holds no secret value."""

from __future__ import annotations

import pytest

from tests.conftest import REPO_ROOT

# 000 §3.5: name -> secret?
ENV_000 = {
    "DATABASE_URL": True,
    "TELEGRAM_BOT_TOKEN": True,
    "TELEGRAM_WEBHOOK_SECRET": True,
    "LLM_BASE_URL": True,
    "LLM_API_KEY": True,
    "LLM_MODEL": False,
    "ADMIN_TOKEN": True,
    "ADMIN_TELEGRAM_IDS": True,
    "DEMO_TELEGRAM_IDS": True,
    "APP_ENV": False,
    "CLOCK_TODAY": False,
    "ALLOW_MOCK_AUTH": False,
    "CORS_ORIGINS": False,
    "MINIAPP_URL": False,
    "API_BASE_URL": False,
    "NOTIFIER_MODE": False,
    "TELEGRAM_CHANNEL_MAP": False,
    "TELEGRAM_MINIAPP_LINK": False,
    "AGENT_ENABLED": False,
    "PLAYGROUND_DAILY_LIMIT": False,
    "TRACE_HMAC_KEY": True,
    "TRUSTED_PROXY_HOPS": False,
    "OTLP_ENDPOINT": False,
    "OTLP_AUTH_HEADER": True,
    "VITE_API_BASE_URL": False,
    "VITE_ALLOW_MOCK_WEBAPP": False,
}


def _entries() -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, value = line.partition("=")
        assert name not in entries, f"duplicate {name}"
        entries[name] = value
    return entries


@pytest.mark.spec("REQ-000-25")
def test_env_example_names_only() -> None:
    entries = _entries()
    assert set(entries) == set(ENV_000)
    for name, secret in ENV_000.items():
        if secret:
            assert entries[name] == "", f"{name} must have no value in .env.example"
    # Non-secret defaults only (000 §3.5).
    assert entries["ALLOW_MOCK_AUTH"] in ("", "false")
    assert entries["NOTIFIER_MODE"] in ("", "dm")
    assert entries["VITE_ALLOW_MOCK_WEBAPP"] in ("", "false")
