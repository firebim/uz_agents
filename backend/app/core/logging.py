"""Log masking (spec 000 REQ-000-26, spec 060 REQ-060-20).

Logs never carry a secret value (§3.5 '비밀' = 예) or the raw ``Authorization``,
``X-Admin-Token`` or ``X-Telegram-Bot-Api-Secret-Token`` header. :func:`install_log_masking`
masks the text *after* a handler's own formatter produced it, so ``record.msg`` and
``record.args`` stay intact. Formatters that read ``record.args`` themselves, such as
``uvicorn.logging.AccessFormatter``, keep working (ADR-0006 D7).

Only formatted output is masked. A handler that exports raw record attributes without calling
``format()`` must mask them itself.
"""

from __future__ import annotations

import copy
import logging
import re
import threading
from collections.abc import Callable, Iterable, Iterator
from weakref import WeakKeyDictionary

__all__ = [
    "MASK",
    "MaskingFormatter",
    "SecretMasker",
    "install_log_masking",
    "uninstall_log_masking",
]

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


_default_formatter = logging.Formatter()


def _with_plain_message(record: logging.LogRecord) -> logging.LogRecord:
    """A copy of ``record`` whose message needs no ``%`` formatting. The original is untouched."""
    try:
        message = record.getMessage()
    except Exception:  # noqa: BLE001 - a bad format string must not break logging
        try:
            message = f"{record.msg!s} args={record.args!r}"
        except Exception:  # noqa: BLE001 - nor must an argument with a broken repr
            message = "<unprintable log record>"
    plain = copy.copy(record)
    plain.msg = message
    plain.args = None
    return plain


class MaskingFormatter(logging.Formatter):
    """Masks the output of ``inner`` (``None``: the default formatter, as in ``Handler``)."""

    def __init__(self, inner: logging.Formatter | None, masker: SecretMasker) -> None:
        super().__init__()
        self.inner = inner
        self.masker = masker

    def format(self, record: logging.LogRecord) -> str:
        try:
            text = (self.inner or _default_formatter).format(record)
        except Exception:  # noqa: BLE001 - otherwise Handler.handleError prints the raw args
            text = _default_formatter.format(_with_plain_message(record))
        if record.exc_text:
            # Formatter.format caches the raw traceback here for the next handler.
            record.exc_text = self.masker.mask(record.exc_text)
        return self.masker.mask(text)


_lock = threading.Lock()
_wrapped: WeakKeyDictionary[logging.Handler, MaskingFormatter] = WeakKeyDictionary()
_original_hooks: tuple[Callable[..., str], Callable[..., None]] | None = None


def _registered_handlers() -> Iterator[logging.Handler]:
    root = logging.getLogger()
    yield from list(root.handlers)
    for logger in list(root.manager.loggerDict.values()):
        if isinstance(logger, logging.Logger):  # not a PlaceHolder
            yield from list(logger.handlers)


def install_log_masking(secrets: Iterable[str] = ()) -> SecretMasker:
    """Mask everything handlers write from now on. Calling again replaces the secret list.

    Handlers already attached to a logger get their formatter wrapped. ``Handler.format`` is
    hooked too, which covers handlers attached later, formatters replaced later and
    ``logging.lastResort``.
    """
    global _original_hooks
    masker = SecretMasker(secrets)
    with _lock:
        if _original_hooks is None:
            _original_hooks = (logging.Handler.format, logging.Handler.handleError)
        original_format, original_handle_error = _original_hooks

        def masked_format(self: logging.Handler, record: logging.LogRecord) -> str:
            if isinstance(self.formatter, MaskingFormatter):
                return original_format(self, record)
            return MaskingFormatter(self.formatter, masker).format(record)

        def masked_handle_error(self: logging.Handler, record: logging.LogRecord) -> None:
            # The stdlib prints record.msg and record.args to stderr when a write fails.
            plain = _with_plain_message(record)
            plain.msg = masker.mask(plain.msg)
            original_handle_error(self, plain)

        logging.Handler.format = masked_format  # type: ignore[method-assign]
        logging.Handler.handleError = masked_handle_error  # type: ignore[method-assign]

        for formatter in _wrapped.values():
            formatter.masker = masker
        for handler in _registered_handlers():
            if not isinstance(handler.formatter, MaskingFormatter):
                handler.formatter = _wrapped[handler] = MaskingFormatter(handler.formatter, masker)
    return masker


def uninstall_log_masking() -> None:
    """Restore the handler hooks and formatters from before :func:`install_log_masking`."""
    global _original_hooks
    with _lock:
        if _original_hooks is not None:
            logging.Handler.format, logging.Handler.handleError = (  # type: ignore[method-assign]
                _original_hooks
            )
            _original_hooks = None
        for handler, formatter in list(_wrapped.items()):
            if handler.formatter is formatter:  # keep a formatter set after the install
                handler.formatter = formatter.inner
        _wrapped.clear()
