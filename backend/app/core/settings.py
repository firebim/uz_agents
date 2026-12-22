"""Environment settings and startup checks (spec 000 §3.5, REQ-000-11·25·27).

Each component (API, CLI) checks its own required variables when it starts. A problem stops
the start and only the offending variable *names* are logged, never values (REQ-000-27).
Secrets are held as :class:`pydantic.SecretStr` so they do not show up in ``repr``.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr

from app.core.clock import parse_clock_today

__all__ = [
    "Component",
    "AppEnv",
    "REQUIRED",
    "SECRET_NAMES",
    "ConfigError",
    "Settings",
    "load_settings",
]

logger = logging.getLogger("app.config")

Component = Literal["api", "cli"]
AppEnv = Literal["development", "production"]

# 000 §3.5: ● per component.
REQUIRED: dict[Component, tuple[str, ...]] = {
    "api": (
        "DATABASE_URL",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_WEBHOOK_SECRET",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "ADMIN_TOKEN",
        "APP_ENV",
        "CORS_ORIGINS",
        "MINIAPP_URL",
        "API_BASE_URL",
    ),
    "cli": (
        "DATABASE_URL",
        "TELEGRAM_BOT_TOKEN",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "APP_ENV",
        "MINIAPP_URL",
    ),
}

# 000 §3.5: '비밀' = 예 (REQ-000-25·26).
SECRET_NAMES: tuple[str, ...] = (
    "DATABASE_URL",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_WEBHOOK_SECRET",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "ADMIN_TOKEN",
    "ADMIN_TELEGRAM_IDS",
    "DEMO_TELEGRAM_IDS",
    "TRACE_HMAC_KEY",
    "OTLP_AUTH_HEADER",
)

PLAYGROUND_DAILY_LIMIT_DEFAULT = 300
"""060 §3.5: live Playground turns a day for everyone together."""

TRUSTED_PROXY_HOPS_DEFAULT = 1
"""060 §3.5: Render puts one proxy in front of the service (060 Q1)."""

_TRACE_KEY_LABEL = b"uz-agents/trace-hmac/v1"

_POSITIVE_INT = re.compile(r"^[1-9][0-9]*$")
_COUNT = re.compile(r"^[0-9]{1,9}$")
_HEADER_VALUE = re.compile(r"^[\x20-\x7e]+$")


class ConfigError(Exception):
    """Startup configuration error. Carries variable names only, never values."""

    def __init__(self, names: list[str]) -> None:
        self.names = sorted(set(names))
        super().__init__("config_error: " + ", ".join(self.names))


def _empty_secret() -> SecretStr:
    return SecretStr("")


@dataclass(frozen=True)
class Settings:
    """Checked settings for one component. Optional secrets are empty when unset."""

    component: Component
    app_env: AppEnv
    database_url: SecretStr = field(default_factory=_empty_secret)
    telegram_bot_token: SecretStr = field(default_factory=_empty_secret)
    telegram_webhook_secret: SecretStr = field(default_factory=_empty_secret)
    llm_base_url: SecretStr = field(default_factory=_empty_secret)
    llm_api_key: SecretStr = field(default_factory=_empty_secret)
    llm_model: str = ""
    admin_token: SecretStr = field(default_factory=_empty_secret)
    admin_telegram_ids: frozenset[int] = frozenset()
    demo_telegram_ids: frozenset[int] = frozenset()
    clock_today: dt.date | None = None
    allow_mock_auth: bool = False
    cors_origins: tuple[str, ...] = ()
    miniapp_url: str = ""
    api_base_url: str = ""
    notifier_mode: str = "dm"
    telegram_channel_map: str = ""
    telegram_miniapp_link: str = ""
    agent_enabled: bool = False
    playground_daily_limit: int = PLAYGROUND_DAILY_LIMIT_DEFAULT
    trace_hmac_key: SecretStr = field(default_factory=_empty_secret)
    trusted_proxy_hops: int = TRUSTED_PROXY_HOPS_DEFAULT
    otlp_endpoint: str = ""
    """Full OTLP/HTTP traces URL. Empty: no trace leaves the service."""
    otlp_auth_header: SecretStr = field(default_factory=_empty_secret)
    """The whole ``Authorization`` value, e.g. ``Basic <base64>``."""
    version: str = "dev"

    def secret_values(self) -> list[str]:
        """Every set secret value, for log masking (REQ-000-26)."""
        values = [
            s.get_secret_value()
            for s in (
                self.database_url,
                self.telegram_bot_token,
                self.telegram_webhook_secret,
                self.llm_base_url,
                self.llm_api_key,
                self.admin_token,
                self.trace_hmac_key,
                self.otlp_auth_header,
            )
        ]
        # ``Basic <token>``: the token is as secret on its own.
        values += self.otlp_auth_header.get_secret_value().split()[1:]
        values += [str(i) for i in self.admin_telegram_ids | self.demo_telegram_ids]
        return [v for v in values if v]


def _get(env: Mapping[str, str], name: str) -> str | None:
    """Value with surrounding whitespace removed; empty or blank means unset (§3.5)."""
    value = env.get(name)
    if value is None or not value.strip():
        return None
    return value.strip()


def _parse_ids(value: str | None) -> frozenset[int] | None:
    """Comma-separated positive integers, ``None`` on a format error."""
    if value is None:
        return frozenset()
    parts = [p.strip() for p in value.split(",")]
    if not all(_POSITIVE_INT.match(p) for p in parts):
        return None
    return frozenset(int(p) for p in parts)


def _parse_bool(value: str | None) -> bool | None:
    """``true`` / ``false`` in any case, unset = ``false``; ``None`` on a format error."""
    if value is None:
        return False
    return {"true": True, "false": False}.get(value.lower())


def _parse_count(value: str | None, *, default: int, minimum: int) -> int | None:
    """Plain ASCII digits, at least ``minimum``; ``None`` on a format error."""
    if value is None:
        return default
    if not _COUNT.match(value) or int(value) < minimum:
        return None
    return int(value)


def _derive_trace_key(admin_token: str | None) -> str:
    """060 §3.5: ``TRACE_HMAC_KEY`` falls back to a key made from ``ADMIN_TOKEN``.

    The label keeps the two apart: the derived key does not reveal or equal the token.
    Empty without ``ADMIN_TOKEN`` (the CLI, which writes no agent trace).
    """
    if not admin_token:
        return ""
    return hmac.new(admin_token.encode("utf-8"), _TRACE_KEY_LABEL, hashlib.sha256).hexdigest()


def _parse_origins(value: str | None) -> tuple[str, ...] | None:
    """Comma-separated origins. ``*`` and empty items are rejected (REQ-000-16)."""
    if value is None:
        return ()
    parts = [p.strip().rstrip("/") for p in value.split(",")]
    for p in parts:
        if not p or p == "*" or "*" in p or not re.match(r"^https?://[^/\s]+$", p):
            return None
    return tuple(parts)


def _parse_http_url(value: str | None) -> str | None:
    """An absolute ``http(s)`` URL, unset = ``""``; ``None`` on a format error.

    A user, password, query or fragment in it is refused: this value is not masked in logs,
    and ``OTLP_AUTH_HEADER`` is the place for a key.
    """
    if value is None:
        return ""
    try:
        parts = urlsplit(value)
        _ = parts.port  # raises for a port that is no number
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or re.search(r"\s", value):
        return None
    return None if "@" in parts.netloc or "?" in value or "#" in value else value


def _commit_version(env: Mapping[str, str]) -> str:
    """First 7 characters of the deployed commit (``HealthResponse.version``)."""
    commit = _get(env, "RENDER_GIT_COMMIT") or _get(env, "GIT_COMMIT")
    return commit[:7] if commit else "dev"


def load_settings(component: Component, environ: Mapping[str, str] | None = None) -> Settings:
    """Read and check the environment for ``component`` (REQ-000-11·27).

    Raises :class:`ConfigError` listing every bad variable name and logs ``config_error``
    with those names only.
    """
    env: Mapping[str, str] = os.environ if environ is None else environ
    bad: list[str] = [name for name in REQUIRED[component] if _get(env, name) is None]

    app_env = _get(env, "APP_ENV")
    if app_env is not None and app_env not in ("development", "production"):
        bad.append("APP_ENV")

    try:
        clock_today = parse_clock_today(env.get("CLOCK_TODAY"))
    except ValueError:
        bad.append("CLOCK_TODAY")
        clock_today = None

    admin_ids = _parse_ids(_get(env, "ADMIN_TELEGRAM_IDS"))
    if admin_ids is None:
        bad.append("ADMIN_TELEGRAM_IDS")
    demo_ids = _parse_ids(_get(env, "DEMO_TELEGRAM_IDS"))
    if demo_ids is None:
        bad.append("DEMO_TELEGRAM_IDS")

    mock_raw = _get(env, "ALLOW_MOCK_AUTH")
    allow_mock_auth = False
    if mock_raw is not None:
        if mock_raw.lower() not in ("true", "false"):
            bad.append("ALLOW_MOCK_AUTH")
        allow_mock_auth = mock_raw.lower() == "true"
    if app_env == "production" and allow_mock_auth:  # REQ-000-11
        bad.append("ALLOW_MOCK_AUTH")

    origins = _parse_origins(_get(env, "CORS_ORIGINS"))
    if origins is None:
        bad.append("CORS_ORIGINS")

    agent_enabled = _parse_bool(_get(env, "AGENT_ENABLED"))
    if agent_enabled is None:
        bad.append("AGENT_ENABLED")
    playground_limit = _parse_count(
        _get(env, "PLAYGROUND_DAILY_LIMIT"), default=PLAYGROUND_DAILY_LIMIT_DEFAULT, minimum=1
    )
    if playground_limit is None:
        bad.append("PLAYGROUND_DAILY_LIMIT")
    proxy_hops = _parse_count(
        _get(env, "TRUSTED_PROXY_HOPS"), default=TRUSTED_PROXY_HOPS_DEFAULT, minimum=0
    )
    if proxy_hops is None:
        bad.append("TRUSTED_PROXY_HOPS")
    otlp_endpoint = _parse_http_url(_get(env, "OTLP_ENDPOINT"))
    if otlp_endpoint is None:
        bad.append("OTLP_ENDPOINT")
    otlp_auth = _get(env, "OTLP_AUTH_HEADER")
    if otlp_auth is not None and not _HEADER_VALUE.match(otlp_auth):
        bad.append("OTLP_AUTH_HEADER")

    if bad:
        error = ConfigError(bad)
        logger.error("config_error component=%s variables=%s", component, ",".join(error.names))
        raise error

    def secret(name: str) -> SecretStr:
        return SecretStr(_get(env, name) or "")

    return Settings(
        component=component,
        app_env=app_env,  # type: ignore[arg-type]  # checked above
        database_url=secret("DATABASE_URL"),
        telegram_bot_token=secret("TELEGRAM_BOT_TOKEN"),
        telegram_webhook_secret=secret("TELEGRAM_WEBHOOK_SECRET"),
        llm_base_url=secret("LLM_BASE_URL"),
        llm_api_key=secret("LLM_API_KEY"),
        llm_model=_get(env, "LLM_MODEL") or "",
        admin_token=secret("ADMIN_TOKEN"),
        admin_telegram_ids=admin_ids or frozenset(),
        demo_telegram_ids=demo_ids or frozenset(),
        clock_today=clock_today,
        allow_mock_auth=allow_mock_auth,
        cors_origins=origins or (),
        miniapp_url=_get(env, "MINIAPP_URL") or "",
        api_base_url=_get(env, "API_BASE_URL") or "",
        notifier_mode=_get(env, "NOTIFIER_MODE") or "dm",
        telegram_channel_map=_get(env, "TELEGRAM_CHANNEL_MAP") or "",
        telegram_miniapp_link=_get(env, "TELEGRAM_MINIAPP_LINK") or "",
        agent_enabled=bool(agent_enabled),
        playground_daily_limit=playground_limit or PLAYGROUND_DAILY_LIMIT_DEFAULT,
        trace_hmac_key=SecretStr(
            _get(env, "TRACE_HMAC_KEY") or _derive_trace_key(_get(env, "ADMIN_TOKEN"))
        ),
        trusted_proxy_hops=TRUSTED_PROXY_HOPS_DEFAULT if proxy_hops is None else proxy_hops,
        otlp_endpoint=otlp_endpoint or "",
        otlp_auth_header=secret("OTLP_AUTH_HEADER"),
        version=_commit_version(env),
    )
