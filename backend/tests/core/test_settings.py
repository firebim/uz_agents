"""Startup configuration checks and log masking (spec 000 §3.5, REQ-000-11·26·27)."""

from __future__ import annotations

import logging

import pytest

from app.core.logging import MASK, install_log_masking, uninstall_log_masking
from app.core.settings import REQUIRED, ConfigError, load_settings
from app.main import create_app

API_ENV = {
    "DATABASE_URL": "postgresql://user:pw-very-secret@db.example.test:5432/app",
    "TELEGRAM_BOT_TOKEN": "1234567890:TEST-bot-token-not-a-real-one",
    "TELEGRAM_WEBHOOK_SECRET": "test-webhook-secret-value",
    "LLM_BASE_URL": "https://qwen.lab.example.test/v1",
    "LLM_API_KEY": "test-llm-key-value",
    "LLM_MODEL": "qwen-test",
    "ADMIN_TOKEN": "test-admin-token-value",
    "APP_ENV": "development",
    "CORS_ORIGINS": "https://app.example.pages.dev",
    "MINIAPP_URL": "https://app.example.pages.dev",
    "API_BASE_URL": "https://api.example.test",
}

CLI_ENV = {name: API_ENV[name] for name in REQUIRED["cli"]}


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


def _without(env: dict[str, str], name: str) -> dict[str, str]:
    return {k: v for k, v in env.items() if k != name}


R27 = pytest.mark.spec("REQ-000-27")
R11 = pytest.mark.spec("REQ-000-11")

CASES = [
    *[
        pytest.param("api", _without(API_ENV, n), [n], marks=R27, id=f"api-missing-{n}")
        for n in REQUIRED["api"]
    ],
    *[
        pytest.param("cli", _without(CLI_ENV, n), [n], marks=R27, id=f"cli-missing-{n}")
        for n in REQUIRED["cli"]
    ],
    pytest.param("api", {**API_ENV, "ADMIN_TOKEN": ""}, ["ADMIN_TOKEN"], marks=R27, id="empty"),
    pytest.param(
        "api", {**API_ENV, "LLM_API_KEY": "  \t "}, ["LLM_API_KEY"], marks=R27, id="blank"
    ),
    pytest.param("api", {**API_ENV, "APP_ENV": "staging"}, ["APP_ENV"], marks=R27, id="app-env"),
    pytest.param("api", {**API_ENV, "APP_ENV": "Production"}, ["APP_ENV"], marks=R27, id="case"),
    pytest.param(
        "api", {**API_ENV, "CLOCK_TODAY": "2027-7-4"}, ["CLOCK_TODAY"], marks=R27, id="clock"
    ),
    pytest.param(
        "cli", {**CLI_ENV, "CLOCK_TODAY": "2027-02-30"}, ["CLOCK_TODAY"], marks=R27, id="clock2"
    ),
    *[
        pytest.param(
            "api",
            {**API_ENV, name: value},
            [name],
            marks=R27,
            id=f"{name}-{value}",
        )
        for name in ("ADMIN_TELEGRAM_IDS", "DEMO_TELEGRAM_IDS")
        for value in ("1,a", "0", "1,,2", "-5", "1;2", "12 34", "1.0", "+7")
    ],
    pytest.param(
        "api", {**API_ENV, "CORS_ORIGINS": "*"}, ["CORS_ORIGINS"], marks=R27, id="cors-star"
    ),
    pytest.param(
        "api",
        {**API_ENV, "CORS_ORIGINS": "https://a.example,https://*.example"},
        ["CORS_ORIGINS"],
        marks=R27,
        id="cors-wild",
    ),
    pytest.param(
        "api", {**API_ENV, "ALLOW_MOCK_AUTH": "yes"}, ["ALLOW_MOCK_AUTH"], marks=R27, id="mock-v"
    ),
    pytest.param(
        "api",
        {**API_ENV, "APP_ENV": "production", "ALLOW_MOCK_AUTH": "true"},
        ["ALLOW_MOCK_AUTH"],
        marks=R11,
        id="prod-mock",
    ),
    pytest.param(
        "api",
        {**API_ENV, "APP_ENV": "production", "ALLOW_MOCK_AUTH": "TRUE"},
        ["ALLOW_MOCK_AUTH"],
        marks=R11,
        id="prod-mock-upper",
    ),
    pytest.param(
        "api",
        {k: "" for k in API_ENV},
        list(REQUIRED["api"]),
        marks=R27,
        id="all-empty",
    ),
]


@pytest.mark.parametrize(("component", "env", "names"), CASES)
def test_startup_config_errors(
    component: str, env: dict[str, str], names: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="app.config"), pytest.raises(ConfigError) as err:
        load_settings(component, env)  # type: ignore[arg-type]
    assert err.value.names == sorted(names)
    messages = [r.getMessage() for r in caplog.records if r.name == "app.config"]
    assert len(messages) == 1 and messages[0].startswith("config_error")
    for name in names:
        assert name in messages[0]
    # Only names: no value from the environment shows up in the log or the exception.
    for value in env.values():
        if value.strip() and len(value.strip()) > 3:
            assert value.strip() not in messages[0]
            assert value.strip() not in str(err.value)


@R27
def test_valid_settings_per_component() -> None:
    api = load_settings(
        "api",
        {
            **API_ENV,
            "ADMIN_TELEGRAM_IDS": " 11, 22 ",
            "DEMO_TELEGRAM_IDS": "",
            "CLOCK_TODAY": " 2027-07-04 ",
            "ALLOW_MOCK_AUTH": "true",
            "CORS_ORIGINS": "https://a.example, https://b.example/",
            "RENDER_GIT_COMMIT": "8bd07a7c1e2f",
        },
    )
    assert api.admin_telegram_ids == frozenset({11, 22})
    assert api.demo_telegram_ids == frozenset()
    assert str(api.clock_today) == "2027-07-04"
    assert api.allow_mock_auth is True
    assert api.cors_origins == ("https://a.example", "https://b.example")
    assert api.version == "8bd07a7"
    assert "test-admin-token-value" not in repr(api)  # secrets do not leak via repr

    # The CLI does not need the API-only variables (§3.5).
    cli = load_settings("cli", CLI_ENV)
    assert cli.component == "cli"
    assert cli.admin_token.get_secret_value() == ""
    assert cli.version == "dev"


@R11
def test_production_without_mock_starts() -> None:
    settings = load_settings(
        "api", {**API_ENV, "APP_ENV": "production", "ALLOW_MOCK_AUTH": "false"}
    )
    assert settings.app_env == "production" and settings.allow_mock_auth is False


@R27
def test_create_app_refuses_bad_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in API_ENV:
        monkeypatch.delenv(name, raising=False)
    for name, value in API_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("ADMIN_TOKEN", " ")
    with pytest.raises(ConfigError) as err:
        create_app()
    assert err.value.names == ["ADMIN_TOKEN"]


@pytest.mark.spec("REQ-000-26")
def test_logs_mask_secrets_and_auth_headers(caplog: pytest.LogCaptureFixture) -> None:
    settings = load_settings("api", {**API_ENV, "ADMIN_TELEGRAM_IDS": "555000111"})
    install_log_masking(settings.secret_values())
    log = logging.getLogger("tests.masking")
    init_data = "query_id=AAH&user=%7B%22id%22%3A7%7D&auth_date=1&hash=abcdef0123"
    with caplog.at_level(logging.INFO, logger="tests.masking"):
        log.info("connecting to %s", API_ENV["DATABASE_URL"])
        log.info("bot token %s and key %s", API_ENV["TELEGRAM_BOT_TOKEN"], API_ENV["LLM_API_KEY"])
        log.info("headers=%s", {"Authorization": f"tma {init_data}", "X-Admin-Token": "anything"})
        log.info("raw header x-telegram-bot-api-secret-token: some-webhook-value")
        log.info("asgi headers %s", [(b"authorization", b"mock 42")])
        log.info("admin 555000111 asked, 1555000111 is someone else")
        try:
            raise RuntimeError(f"failed with {API_ENV['ADMIN_TOKEN']}")
        except RuntimeError:
            log.exception("boom")
    text = caplog.text + "".join(r.exc_text or "" for r in caplog.records)
    for secret in (
        API_ENV["DATABASE_URL"],
        "pw-very-secret",
        API_ENV["TELEGRAM_BOT_TOKEN"],
        API_ENV["LLM_API_KEY"],
        API_ENV["ADMIN_TOKEN"],
        init_data,
        "abcdef0123",
        "anything",
        "some-webhook-value",
        "mock 42",
        "admin 555000111",
    ):
        assert secret not in text, secret
    assert MASK in text
    assert "1555000111" in text  # numeric secrets match whole numbers only
    assert "boom" in text and "RuntimeError" in text


@pytest.mark.spec("REQ-000-26")
def test_masking_can_be_removed() -> None:
    install_log_masking(["plain-secret-value"])
    uninstall_log_masking()
    record = logging.getLogger("tests.masking").makeRecord(
        "tests.masking", logging.INFO, __file__, 1, "plain-secret-value", (), None
    )
    assert record.getMessage() == "plain-secret-value"
