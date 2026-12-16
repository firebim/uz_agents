"""Bot setup CLI (spec 030 REQ-030-6): ``python -m app.jobs.bot_setup``.

Calls, in order, ``setWebhook`` (``{API_BASE_URL}/telegram/webhook``, the webhook secret,
``allowed_updates`` = message, my_chat_member, callback_query), ``setChatMenuButton`` (default
menu button opening ``MINIAPP_URL``) and ``setMyCommands`` (``/start``). Exit code 1 if any
call fails. Running it again with the same settings gives the same result.

This is a one-off admin command, not a ``JobName`` job, so it takes no job lock and does not
look at ``demo_mode``. It needs only its own four variables (030 §3.3).
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Mapping
from typing import Any

import httpx

from app.core.clock import RealClock, SystemClock
from app.core.logging import install_log_masking
from app.notify.notifier import TelegramBotApi
from app.notify.templates import translate

__all__ = ["REQUIRED", "ALLOWED_UPDATES", "setup_calls", "run_bot_setup", "main"]

logger = logging.getLogger("app.jobs.bot_setup")

REQUIRED = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_WEBHOOK_SECRET", "MINIAPP_URL", "API_BASE_URL")
ALLOWED_UPDATES = ["message", "my_chat_member", "callback_query"]
MENU_LANG = "uz"


def setup_calls(
    *, api_base_url: str, webhook_secret: str, miniapp_url: str
) -> list[tuple[str, dict[str, Any]]]:
    """The three Bot API calls of REQ-030-6, in order."""
    label = translate(MENU_LANG, "button.open_app")
    return [
        (
            "setWebhook",
            {
                "url": f"{api_base_url.rstrip('/')}/telegram/webhook",
                "secret_token": webhook_secret,
                "allowed_updates": ALLOWED_UPDATES,
            },
        ),
        (
            "setChatMenuButton",
            {"menu_button": {"type": "web_app", "text": label, "web_app": {"url": miniapp_url}}},
        ),
        ("setMyCommands", {"commands": [{"command": "start", "description": label}]}),
    ]


def run_bot_setup(
    api: TelegramBotApi, *, api_base_url: str, webhook_secret: str, miniapp_url: str
) -> bool:
    """Make every call; ``True`` only if all succeeded. Errors log the method name only."""
    ok = True
    for method, payload in setup_calls(
        api_base_url=api_base_url, webhook_secret=webhook_secret, miniapp_url=miniapp_url
    ):
        resp = api.call(method, payload)
        if resp.ok:
            logger.info("bot_setup_ok method=%s", method)
        else:
            logger.error("bot_setup_failed method=%s status=%s", method, resp.status)
            ok = False
    return ok


def main(
    argv: list[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
    real_clock: RealClock | None = None,
) -> int:
    """CLI entry point. Missing variables are logged by name only (REQ-000-27)."""
    env = os.environ if environ is None else environ
    values = {name: (env.get(name) or "").strip() for name in REQUIRED}
    missing = [name for name, value in values.items() if not value]
    if missing:
        logger.error("config_error component=bot_setup variables=%s", ",".join(missing))
        return 1
    install_log_masking([values["TELEGRAM_BOT_TOKEN"], values["TELEGRAM_WEBHOOK_SECRET"]])
    api = TelegramBotApi(
        values["TELEGRAM_BOT_TOKEN"], real_clock=real_clock or SystemClock(), transport=transport
    )
    try:
        ok = run_bot_setup(
            api,
            api_base_url=values["API_BASE_URL"],
            webhook_secret=values["TELEGRAM_WEBHOOK_SECRET"],
            miniapp_url=values["MINIAPP_URL"],
        )
    finally:
        api.close()
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO)
    sys.exit(main(sys.argv[1:]))
