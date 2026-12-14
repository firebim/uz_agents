"""Log masking (spec 000 REQ-000-26).

Logs never carry a secret value (§3.5 '비밀' = 예) or the raw ``Authorization``,
``X-Admin-Token`` or ``X-Telegram-Bot-Api-Secret-Token`` header. :func:`install_log_masking`
masks every log record when it is created, so it works for any logger and handler,
including third-party ones (uvicorn, httpx).
"""

from __future__ import annotations

import logging
import re
import threading
import traceback
from collections.abc import Callable, Iterable

__all__ = ["MASK", "SecretMasker", "install_log_masking", "uninstall_log_masking"]

MASK = "***"

_SENSITIVE_HEADERS = (
    "authorization",
    "x-admin-token",
    "x-telegram-bot-api-secret-token",
)

# ``Authorization: tma ...``, ``'x-admin-token': '...'``, ``(b'authorization', b'...')``
_HEADER_VALUE = re.compile(
    r"(?P<name>\b(?:" + "|".join(re.escape(h) for h in _SENSITIVE_HEADERS) + r"))"
    r"(?P<sep>['\"]?\s*(?:[:=]|,)\s*b?['\"]?)"
    r"(?P<value>[^'\"\r\n]+)",
    re.IGNORECASE,
)
# Raw initData / mock credentials wherever they appear.
_AUTH_SCHEME = re.compile(r"\b(?P<scheme>tma|mock)\s+(?P<value>[^\s'\",]+)", re.IGNORECASE)


class SecretMasker:
    """Replaces secret values and sensitive header values with :data:`MASK`."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        values = sorted({s for s in secrets if s}, key=len, reverse=True)
        patterns = []
        for value in values:
            escaped = re.escape(value)
            # Numeric secrets (telegram ids) only match as whole numbers.
            patterns.append(rf"(?<!\d){escaped}(?!\d)" if value.isdigit() else escaped)
        self._secrets = re.compile("|".join(patterns)) if patterns else None

    def mask(self, text: str) -> str:
        if self._secrets is not None:
            text = self._secrets.sub(MASK, text)
        text = _HEADER_VALUE.sub(lambda m: f"{m['name']}{m['sep']}{MASK}", text)
        text = _AUTH_SCHEME.sub(lambda m: f"{m['scheme']} {MASK}", text)
        return text


_lock = threading.Lock()
_original_factory: Callable[..., logging.LogRecord] | None = None


def install_log_masking(secrets: Iterable[str] = ()) -> SecretMasker:
    """Mask every log record created from now on. Calling again replaces the secret list."""
    global _original_factory
    masker = SecretMasker(secrets)
    with _lock:
        if _original_factory is None:
            _original_factory = logging.getLogRecordFactory()
        base = _original_factory

        def factory(*args: object, **kwargs: object) -> logging.LogRecord:
            record = base(*args, **kwargs)
            try:
                message = record.getMessage()
            except Exception:  # noqa: BLE001 - a bad format string must not break logging
                message = str(record.msg)
            record.msg = masker.mask(message)
            record.args = None
            if record.exc_info and record.exc_info[0] is not None:
                text = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
                record.exc_text = masker.mask(text)
            if record.stack_info:
                record.stack_info = masker.mask(record.stack_info)
            return record

        logging.setLogRecordFactory(factory)
    return masker


def uninstall_log_masking() -> None:
    """Restore the record factory that was active before :func:`install_log_masking`."""
    global _original_factory
    with _lock:
        if _original_factory is not None:
            logging.setLogRecordFactory(_original_factory)
            _original_factory = None
