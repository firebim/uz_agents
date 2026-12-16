"""``Notifier`` interface, Bot API client and notifier settings (spec 030 §3.2, REQ-030-9·10·13·22).

* :class:`Notifier` is the only way alerts leave the system (REQ-000-29, constitution 8).
  Claiming and recording (DT-030-10~26) are done outside it by ``app.notify.dispatch`` the
  same way for every mode.
* :class:`TelegramBotApi` is the only code that uses the bot token. It never logs the
  request URL (``/bot<token>/…``) and turns ``httpx`` request logs off (REQ-000-26, §4).
* :func:`send_with_policy` maps a Telegram response onto DT-030-20~26, including the single
  429 retry of DT-030-22.
* :func:`load_notifier_config` checks ``NOTIFIER_MODE`` and the channel settings (REQ-030-22)
  and :func:`build_notifier` picks the implementation from it alone (REQ-030-10).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx

from app.core.clock import RealClock
from app.core.settings import ConfigError, Settings
from app.notify.render import OutgoingMessage, RenderContext
from app.schemas.common import Lang
from app.schemas.eligibility import AlertIntent
from app.schemas.notify import NotifierMode

__all__ = [
    "REQUEST_TIMEOUT_SECONDS",
    "MAX_RETRY_AFTER_SECONDS",
    "GLOBAL_PER_SECOND",
    "PER_CHAT_PER_SECOND",
    "CALLBACK_ANSWER_MAX_CHARS",
    "Delivery",
    "DeliveryResult",
    "Notifier",
    "ApiResponse",
    "TelegramBotApi",
    "RateLimiter",
    "send_with_policy",
    "NotifierConfig",
    "load_notifier_config",
    "build_notifier",
]

logger = logging.getLogger("app.notify")

REQUEST_TIMEOUT_SECONDS = 10.0
"""030 §2.2 '텔레그램 응답': request time limit."""

MAX_RETRY_AFTER_SECONDS = 30
"""DT-030-22: wait and retry once only when ``retry_after`` is at most this."""

GLOBAL_PER_SECOND = 25
PER_CHAT_PER_SECOND = 1
"""REQ-030-13: send rate limits within one run."""

CALLBACK_ANSWER_MAX_CHARS = 200
"""Telegram's limit for the text of ``answerCallbackQuery``."""

TELEGRAM_API_BASE = "https://api.telegram.org"


# --- Interface ------------------------------------------------------------------------


@dataclass(frozen=True)
class Delivery:
    """One message and the alert intents it settles (030 §1.1 '발송 묶음').

    ``recipient`` is ``dm:{user_id}``, ``channel:{chat_id}`` or ``log``. ``post_key`` is set
    for channel posts (§3.3). ``skip`` marks intents a channel notifier cannot place
    (``channel_unmapped``); such a delivery is never claimed or sent.
    """

    recipient: str
    chat_id: int | None
    intents: tuple[AlertIntent, ...]
    lang: Lang
    message: OutgoingMessage | None
    post_key: str | None = None
    skip: Literal["channel_unmapped"] | None = None


Outcome = Literal["sent", "blocked", "failed", "failed_permanent", "unknown"]


@dataclass(frozen=True)
class DeliveryResult:
    """A send mapped onto DT-030-20~26. ``sent_at`` is the request time for sent/unknown."""

    outcome: Outcome
    sent_at: dt.datetime | None = None
    telegram_message_id: int | None = None
    error_code: str | None = None


class Notifier(Protocol):
    """030 §3.2. ``plan`` groups intents into deliveries, ``deliver`` sends one."""

    mode: NotifierMode

    def plan(self, intents: list[AlertIntent], ctx: RenderContext) -> list[Delivery]: ...

    def deliver(self, delivery: Delivery) -> DeliveryResult: ...


# --- Bot API client ---------------------------------------------------------------------

ResponseKind = Literal["ok", "http_error", "not_sent", "maybe_sent"]


@dataclass(frozen=True)
class ApiResponse:
    """One Bot API call.

    ``not_sent``: the request never left (connect failure, DT-030-23). ``maybe_sent``: it
    left and then timed out or the connection dropped (DT-030-24).
    """

    kind: ResponseKind
    request_at: dt.datetime
    status: int | None = None
    result: Any = None
    description: str | None = None
    retry_after: Any = None

    @property
    def ok(self) -> bool:
        return self.kind == "ok"


def _quiet_http_logs() -> None:
    # httpx logs every request URL at INFO; the URL holds the bot token (REQ-000-26, §4).
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


class TelegramBotApi:
    """Minimal Telegram Bot API client. Tests pass an ``httpx.MockTransport``."""

    def __init__(
        self,
        token: str,
        *,
        real_clock: RealClock,
        transport: httpx.BaseTransport | None = None,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        base_url: str = TELEGRAM_API_BASE,
    ) -> None:
        _quiet_http_logs()
        self._token = token
        self._real_clock = real_clock
        self._base_url = base_url.rstrip("/")
        self._client = httpx.Client(transport=transport, timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def call(
        self,
        method: str,
        payload: Mapping[str, Any] | None = None,
        *,
        files: Mapping[str, tuple[str, bytes, str]] | None = None,
    ) -> ApiResponse:
        """POST ``method``. JSON body, or multipart form when ``files`` is given."""
        url = f"{self._base_url}/bot{self._token}/{method}"
        request_at = self._real_clock.now()
        try:
            if files:
                data = {
                    k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                    for k, v in (payload or {}).items()
                }
                resp = self._client.post(url, data=data, files=dict(files))
            else:
                resp = self._client.post(url, json=dict(payload or {}))
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            logger.warning("telegram_not_sent method=%s error=%s", method, type(exc).__name__)
            return ApiResponse("not_sent", request_at, description=type(exc).__name__)
        except httpx.HTTPError as exc:  # read/write timeout, dropped connection
            logger.warning("telegram_maybe_sent method=%s error=%s", method, type(exc).__name__)
            return ApiResponse("maybe_sent", request_at, description=type(exc).__name__)
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if resp.status_code == 200 and body.get("ok") is True:
            return ApiResponse("ok", request_at, status=200, result=body.get("result"))
        params = body.get("parameters") if isinstance(body.get("parameters"), dict) else {}
        status = resp.status_code
        if status == 200:  # ok=false with HTTP 200: treat as the error code it carries
            code = body.get("error_code")
            status = code if isinstance(code, int) else 400
        description = body.get("description")
        logger.warning("telegram_error method=%s status=%s", method, status)
        return ApiResponse(
            "http_error",
            request_at,
            status=status,
            description=description if isinstance(description, str) else None,
            retry_after=params.get("retry_after"),
        )

    def send_chat_action(self, chat_id: int, action: str = "typing") -> ApiResponse:
        """Show ``action`` in the chat for about 5 seconds (REQ-030-4)."""
        return self.call("sendChatAction", {"chat_id": chat_id, "action": action})

    def answer_callback_query(
        self, callback_query_id: str, text: str | None = None, *, show_alert: bool = False
    ) -> ApiResponse:
        """End the button's loading state, with a short note for the user if ``text`` is given."""
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:CALLBACK_ANSWER_MAX_CHARS]
            payload["show_alert"] = show_alert
        return self.call("answerCallbackQuery", payload)


class RateLimiter:
    """REQ-030-13: at most 25 sends a second overall and 1 a second per chat (one run)."""

    def __init__(
        self,
        *,
        global_per_second: int = GLOBAL_PER_SECOND,
        per_chat_per_second: int = PER_CHAT_PER_SECOND,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._global = global_per_second
        self._chat_gap = 1.0 / per_chat_per_second
        self._monotonic = monotonic
        self._sleep = sleep
        self._recent: deque[float] = deque()
        self._last_by_chat: dict[int, float] = {}

    def wait(self, chat_id: int) -> None:
        """Block until a send to ``chat_id`` keeps both limits, then count it."""
        now = self._monotonic()
        delay = 0.0
        last = self._last_by_chat.get(chat_id)
        if last is not None:
            delay = max(delay, last + self._chat_gap - now)
        while self._recent and self._recent[0] <= now - 1.0:
            self._recent.popleft()
        if len(self._recent) >= self._global:
            delay = max(delay, self._recent[-self._global] + 1.0 - now)
        if delay > 0:
            self._sleep(delay)
            now = self._monotonic()
        self._recent.append(now)
        self._last_by_chat[chat_id] = now


def _retry_after(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _message_id(result: Any) -> int | None:
    if isinstance(result, dict) and isinstance(result.get("message_id"), int):
        return result["message_id"]
    return None


def send_with_policy(
    api: TelegramBotApi,
    method: str,
    payload: Mapping[str, Any],
    *,
    to_channel: bool,
    sleep: Callable[[float], None] = time.sleep,
    files: Mapping[str, tuple[str, bytes, str]] | None = None,
) -> DeliveryResult:
    """Call ``method`` and map the response onto DT-030-20~26 (one 429 retry, DT-030-22)."""
    first_429 = True
    while True:
        resp = api.call(method, payload, files=files)
        if resp.ok:  # DT-030-20
            return DeliveryResult("sent", resp.request_at, _message_id(resp.result))
        if resp.kind == "not_sent":  # DT-030-23 (connect failure)
            return DeliveryResult("failed", error_code="connect_error")
        if resp.kind == "maybe_sent":  # DT-030-24
            return DeliveryResult("unknown", resp.request_at, error_code="timeout")
        status = resp.status or 0
        if status == 403:
            if to_channel:  # DT-030-26
                return DeliveryResult("failed_permanent", error_code="channel_forbidden")
            return DeliveryResult("blocked")  # DT-030-21
        if status == 429:
            wait = _retry_after(resp.retry_after)
            if first_429 and wait is not None and wait <= MAX_RETRY_AFTER_SECONDS:
                first_429 = False  # DT-030-22
                sleep(wait)
                continue
            return DeliveryResult("failed", error_code="rate_limited")  # DT-030-23
        if status >= 500:  # DT-030-23
            return DeliveryResult("failed", error_code=f"http_{status}")
        # DT-030-25: 400 and other 4xx
        return DeliveryResult(
            "failed_permanent", error_code=(resp.description or f"http_{status}")[:200]
        )


# --- Settings (REQ-030-22) ---------------------------------------------------------------

_YEAR_MONTH = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")
_CHAT_ID = re.compile(r"^-?[1-9][0-9]*$")


@dataclass(frozen=True)
class NotifierConfig:
    """Checked notifier settings."""

    mode: NotifierMode
    miniapp_url: str
    channel_map: Mapping[str, int] = field(default_factory=dict)
    miniapp_link: str = ""


def _parse_channel_map(raw: str) -> dict[str, int] | None:
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or not data:
        return None
    out: dict[str, int] = {}
    for month, chat in data.items():
        if not isinstance(month, str) or not _YEAR_MONTH.match(month):
            return None
        if isinstance(chat, bool):
            return None
        if isinstance(chat, int) and chat != 0:
            out[month] = chat
        elif isinstance(chat, str) and _CHAT_ID.match(chat.strip()):
            out[month] = int(chat.strip())
        else:
            return None
    return out


def load_notifier_config(settings: Settings) -> NotifierConfig:
    """REQ-030-22: check the notifier variables; raise ``ConfigError`` with names only."""
    bad: list[str] = []
    mode = settings.notifier_mode or "dm"
    if mode not in ("dm", "channel", "log"):
        bad.append("NOTIFIER_MODE")
    if mode == "log" and settings.app_env == "production":
        bad.append("NOTIFIER_MODE")
    channel_map: dict[str, int] = {}
    if mode == "channel":
        parsed = _parse_channel_map(settings.telegram_channel_map)
        if parsed is None:
            bad.append("TELEGRAM_CHANNEL_MAP")
        else:
            channel_map = parsed
        link = settings.telegram_miniapp_link
        if not re.match(r"^https://\S+$", link or ""):
            bad.append("TELEGRAM_MINIAPP_LINK")
    if not settings.miniapp_url:
        bad.append("MINIAPP_URL")
    if bad:
        error = ConfigError(bad)
        logger.error("config_error component=notifier variables=%s", ",".join(error.names))
        raise error
    return NotifierConfig(
        mode=mode,  # type: ignore[arg-type]  # checked above
        miniapp_url=settings.miniapp_url,
        channel_map=channel_map,
        miniapp_link=settings.telegram_miniapp_link,
    )


def build_notifier(
    config: NotifierConfig,
    *,
    api: TelegramBotApi | None,
    real_clock: RealClock,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> Notifier:
    """The ``Notifier`` for ``config.mode`` (REQ-030-10). One instance per run."""
    if config.mode == "log":
        from app.notify.log_notifier import LogNotifier

        return LogNotifier(config, real_clock=real_clock)
    if api is None:
        raise ValueError("a TelegramBotApi is required for dm and channel modes")
    limiter = RateLimiter(monotonic=monotonic, sleep=sleep)
    if config.mode == "channel":
        from app.notify.channel import TelegramChannel

        return TelegramChannel(config, api=api, limiter=limiter, sleep=sleep)
    from app.notify.dm import TelegramDM

    return TelegramDM(config, api=api, limiter=limiter, sleep=sleep)
