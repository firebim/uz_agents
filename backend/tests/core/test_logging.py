"""Masking of formatted log output (spec 000 REQ-000-26, ADR-0006 D7)."""

from __future__ import annotations

import io
import logging
from collections.abc import Iterator

import pytest
from uvicorn.logging import AccessFormatter

from app.core.logging import (
    MASK,
    MaskingFormatter,
    SecretMasker,
    install_log_masking,
    uninstall_log_masking,
)

pytestmark = pytest.mark.spec("REQ-000-26")

SECRET = "test-llm-key-value"
ACCESS_MSG = '%s - "%s %s HTTP/%s" %d'
ACCESS_FMT = '%(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s'


@pytest.fixture(autouse=True)
def _clean_masking() -> Iterator[None]:
    uninstall_log_masking()
    yield
    uninstall_log_masking()


@pytest.fixture
def logger() -> Iterator[logging.Logger]:
    log = logging.getLogger("tests.core.logging")
    log.setLevel(logging.INFO)
    log.propagate = False
    yield log
    log.handlers.clear()
    log.propagate = True
    log.setLevel(logging.NOTSET)


def _stream_handler(formatter: logging.Formatter | None = None) -> logging.StreamHandler:
    handler = logging.StreamHandler(io.StringIO())
    handler.setFormatter(formatter)
    return handler


def _access_args(path: str) -> tuple[object, ...]:
    return ("127.0.0.1:5000", "GET", path, "1.1", 200)


@pytest.mark.parametrize("attach_first", [True, False], ids=["existing", "added-later"])
@pytest.mark.parametrize(
    "path",
    [f"/api/x?key={SECRET}", "/api/x?x-admin-token=raw-header-value", "/api/x?a=tma raw-init-data"],
)
def test_uvicorn_access_log_is_formatted_and_masked(
    logger: logging.Logger, path: str, attach_first: bool
) -> None:
    handler = _stream_handler(AccessFormatter(ACCESS_FMT, use_colors=False))
    if attach_first:
        logger.addHandler(handler)
    install_log_masking([SECRET])
    if not attach_first:
        logger.addHandler(handler)
    args = _access_args(path)
    record = logger.makeRecord(logger.name, logging.INFO, __file__, 1, ACCESS_MSG, args, None)

    AccessFormatter().format(record)  # raised TypeError while record.args was cleared
    logger.handle(record)

    text = handler.stream.getvalue()
    assert text.startswith('INFO:     127.0.0.1:5000 - "GET /api/x?')
    assert MASK in text
    for raw in (SECRET, "raw-header-value", "raw-init-data"):
        assert raw not in text
    assert "log record" not in text and "args=" not in text  # not the fallback format
    assert record.args == args


def test_masking_formatter_wraps_access_formatter() -> None:
    formatter = MaskingFormatter(AccessFormatter(use_colors=False), SecretMasker([SECRET]))
    args = _access_args(f"/{SECRET}")
    record = logging.LogRecord("uvicorn.access", 20, __file__, 1, ACCESS_MSG, args, None)
    assert formatter.format(record) == f'127.0.0.1:5000 - "GET /{MASK} HTTP/1.1" 200'
    assert record.args == args


@pytest.mark.parametrize("name", ["uvicorn", "uvicorn.access", "uvicorn.error", "httpx"])
def test_handlers_of_registered_loggers_are_wrapped(name: str) -> None:
    log = logging.getLogger(name)
    inner = logging.Formatter("%(message)s")
    handler = _stream_handler(inner)
    log.addHandler(handler)
    try:
        install_log_masking([SECRET])
        assert isinstance(handler.formatter, MaskingFormatter)
        assert handler.formatter.inner is inner
    finally:
        log.removeHandler(handler)


@pytest.mark.parametrize(
    ("msg", "args", "raw"),
    [
        ("key %s", (SECRET,), SECRET),
        ("key %(key)s", ({"key": SECRET},), SECRET),
        ("headers=%s", ({"Authorization": "Bearer raw-value"},), "raw-value"),
        ("headers=%s", ({"X-Admin-Token": "raw-value"},), "raw-value"),
        ("X-Telegram-Bot-Api-Secret-Token: %s", ("raw-value",), "raw-value"),
        ("asgi %s", ([(b"x-telegram-bot-api-secret-token", b"raw-value")],), "raw-value"),
        ("got tma %s", ("query_id=A&hash=abc",), "hash=abc"),
        ("got mock %s", ("424242",), "424242"),
    ],
)
def test_args_headers_and_tokens_are_masked(
    logger: logging.Logger, msg: str, args: tuple[object, ...], raw: str
) -> None:
    handler = _stream_handler()
    logger.addHandler(handler)
    install_log_masking([SECRET])
    logger.info(msg, *args)
    text = handler.stream.getvalue()
    assert raw not in text
    assert MASK in text


def test_traceback_and_stack_are_masked_for_every_handler(logger: logging.Logger) -> None:
    first, second = _stream_handler(), _stream_handler()
    logger.addHandler(first)
    install_log_masking([SECRET])
    logger.addHandler(second)
    seen: list[logging.LogRecord] = []
    logger.addFilter(lambda record: seen.append(record) or True)
    try:
        try:
            raise RuntimeError(f"failed with {SECRET}")
        except RuntimeError:
            logger.exception("boom", stack_info=True)
    finally:
        logger.filters.clear()
    for handler in (first, second):
        text = handler.stream.getvalue()
        assert SECRET not in text
        assert f"RuntimeError: failed with {MASK}" in text
        assert "Stack (most recent call last)" in text
    assert SECRET not in (seen[0].exc_text or "")  # the cached traceback is masked too


def test_caplog_handler_is_masked(caplog: pytest.LogCaptureFixture) -> None:
    install_log_masking([SECRET])
    with caplog.at_level(logging.INFO, logger="tests.core.caplog"):
        logging.getLogger("tests.core.caplog").info("key %s", SECRET)
    assert f"key {MASK}" in caplog.text
    assert SECRET not in caplog.text
    assert caplog.records[-1].args == (SECRET,)


def test_formatter_replaced_after_install_is_masked(logger: logging.Logger) -> None:
    handler = _stream_handler()
    logger.addHandler(handler)
    install_log_masking([SECRET])
    handler.setFormatter(logging.Formatter("new %(message)s"))
    logger.info("key %s", SECRET)
    assert handler.stream.getvalue() == f"new key {MASK}\n"


def test_bad_format_string_does_not_leak_args(
    logger: logging.Logger, capsys: pytest.CaptureFixture[str]
) -> None:
    handler = _stream_handler()
    logger.addHandler(handler)
    install_log_masking([SECRET])
    logger.info("no placeholder", SECRET)
    assert "no placeholder" in handler.stream.getvalue()
    assert SECRET not in handler.stream.getvalue()
    assert capsys.readouterr().err == ""


def test_failed_write_does_not_leak_args(
    logger: logging.Logger, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    class BrokenStream(io.StringIO):
        def write(self, text: str) -> int:
            raise OSError("disk full")

    monkeypatch.setattr(logging, "raiseExceptions", True)
    logger.addHandler(logging.StreamHandler(BrokenStream()))
    install_log_masking([SECRET])
    logger.info("key %s", SECRET)
    err = capsys.readouterr().err
    assert "disk full" in err and f"key {MASK}" in err
    assert SECRET not in err


def test_reinstall_replaces_secrets_without_nesting(logger: logging.Logger) -> None:
    inner = logging.Formatter("%(message)s")
    handler = _stream_handler(inner)
    logger.addHandler(handler)
    install_log_masking(["old-secret"])
    install_log_masking([SECRET])
    assert isinstance(handler.formatter, MaskingFormatter)
    assert handler.formatter.inner is inner
    logger.info("%s %s", "old-secret", SECRET)
    assert handler.stream.getvalue() == f"old-secret {MASK}\n"


def test_uninstall_restores_everything(logger: logging.Logger) -> None:
    inner = logging.Formatter("%(message)s")
    with_formatter, without, replaced = _stream_handler(inner), _stream_handler(), _stream_handler()
    for handler in (with_formatter, without, replaced):
        logger.addHandler(handler)
    before = (
        logging.Handler.format,
        logging.Handler.handleError,
        logging.getLogRecordFactory(),
        [h.formatter for h in logging.getLogger().handlers],
    )

    install_log_masking([SECRET])
    install_log_masking([SECRET])
    newer = logging.Formatter("newer %(message)s")
    replaced.setFormatter(newer)
    uninstall_log_masking()
    uninstall_log_masking()  # idempotent

    assert before == (
        logging.Handler.format,
        logging.Handler.handleError,
        logging.getLogRecordFactory(),
        [h.formatter for h in logging.getLogger().handlers],
    )
    assert with_formatter.formatter is inner
    assert without.formatter is None
    assert replaced.formatter is newer
    logger.info("key %s", SECRET)
    assert with_formatter.stream.getvalue() == f"key {SECRET}\n"
