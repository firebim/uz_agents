"""Business date sources and the Tashkent date (spec 000 REQ-000-1~4·7, DT-000-8~11)."""

from __future__ import annotations

import datetime as dt
import re

import pytest
from sqlmodel import Session

from app.core.clock import (
    BusinessClock,
    FixedRealClock,
    parse_clock_today,
    tashkent_date,
)
from app.core.db import create_core_tables, db_clock_reader, make_engine, write_clock_date
from app.core.settings import ConfigError, load_settings
from tests.conftest import REPO_ROOT

# 2026-12-13 20:30 UTC is already 2026-12-14 01:30 in Tashkent (UTC+5).
REAL_NOW = dt.datetime(2026, 12, 13, 20, 30, tzinfo=dt.UTC)

CLI_ENV = {
    "DATABASE_URL": "sqlite://",
    "TELEGRAM_BOT_TOKEN": "1234567890:TEST-bot-token-not-a-real-one",
    "LLM_BASE_URL": "http://llm.test",
    "LLM_API_KEY": "test-llm-key-value",
    "LLM_MODEL": "qwen-test",
    "APP_ENV": "development",
    "MINIAPP_URL": "https://app.example.pages.dev",
}


def _engine_with(clock_date: dt.date | None):
    engine = make_engine("sqlite://")
    create_core_tables(engine)
    with Session(engine) as session:
        write_clock_date(session, clock_date)
        session.commit()
    return engine


@pytest.mark.parametrize(
    ("db_value", "env_value", "expected_date", "expected_source"),
    [
        pytest.param(
            dt.date(2027, 7, 4), None, dt.date(2027, 7, 4), "admin",
            marks=pytest.mark.spec("DT-000-8"), id="8-db-no-env",
        ),
        pytest.param(
            dt.date(2027, 7, 4), "2026-10-08", dt.date(2027, 7, 4), "admin",
            marks=pytest.mark.spec("DT-000-8"), id="8-db-over-env",
        ),
        pytest.param(
            None, "2026-10-08", dt.date(2026, 10, 8), "env",
            marks=pytest.mark.spec("DT-000-9"), id="9-env",
        ),
        pytest.param(
            None, None, dt.date(2026, 12, 14), "system",
            marks=pytest.mark.spec("DT-000-10"), id="10-system-tashkent",
        ),
        pytest.param(
            None, "", dt.date(2026, 12, 14), "system",
            marks=pytest.mark.spec("DT-000-10"), id="10-empty-env",
        ),
        pytest.param(
            None, "   ", dt.date(2026, 12, 14), "system",
            marks=pytest.mark.spec("DT-000-10"), id="10-blank-env",
        ),
        # DT-000-11: a malformed CLOCK_TODAY stops the start, whatever the DB holds.
        pytest.param(
            dt.date(2027, 7, 4), "2027-7-4", None, None,
            marks=pytest.mark.spec("DT-000-11"), id="11-unpadded",
        ),
        pytest.param(
            None, "2027-02-30", None, None,
            marks=pytest.mark.spec("DT-000-11"), id="11-no-such-day",
        ),
    ],
)  # fmt: skip
def test_clock_source(
    db_value: dt.date | None,
    env_value: str | None,
    expected_date: dt.date | None,
    expected_source: str | None,
) -> None:
    engine = _engine_with(db_value)
    if expected_source is None:
        with pytest.raises(ConfigError) as err:
            load_settings("cli", {**CLI_ENV, "CLOCK_TODAY": env_value or ""})
        assert err.value.names == ["CLOCK_TODAY"]
        return
    clock = BusinessClock(
        FixedRealClock(REAL_NOW),
        env_today=parse_clock_today(env_value),
        db_clock_date=db_clock_reader(engine),
    )
    business = clock.resolve()
    assert business.today == expected_date
    assert business.clock_source == expected_source
    assert business.demo_mode == (expected_source != "system")
    assert clock.today() == expected_date


@pytest.mark.spec("DT-000-11")
@pytest.mark.parametrize("bad", ["2027-7-4", "2027-02-30", "07/04/2027", "2027-07-04T00:00", "x"])
def test_clock_today_bad_format_stops_start(bad: str, caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(ValueError):
        parse_clock_today(bad)
    env = {**CLI_ENV, "CLOCK_TODAY": bad}
    with caplog.at_level("ERROR", logger="app.config"), pytest.raises(ConfigError) as err:
        load_settings("cli", env)
    assert err.value.names == ["CLOCK_TODAY"]
    assert "config_error" in caplog.text
    assert bad not in caplog.text  # names only, never values


@pytest.mark.spec("DT-000-8")
def test_db_value_is_read_on_every_resolve() -> None:
    """REQ-000-4: a value written after the clock was built applies on the next resolve."""
    engine = _engine_with(None)
    clock = BusinessClock(FixedRealClock(REAL_NOW), db_clock_date=db_clock_reader(engine))
    assert clock.resolve().clock_source == "system"
    with Session(engine) as session:
        write_clock_date(session, dt.date(2027, 7, 4))
        session.commit()
    assert clock.resolve().today == dt.date(2027, 7, 4)
    with Session(engine) as session:
        write_clock_date(session, None)
        session.commit()
    assert clock.resolve().clock_source == "system"


@pytest.mark.spec("REQ-000-2")
@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (dt.datetime(2026, 12, 13, 18, 59, 59, tzinfo=dt.UTC), dt.date(2026, 12, 13)),
        (dt.datetime(2026, 12, 13, 19, 0, 0, tzinfo=dt.UTC), dt.date(2026, 12, 14)),
        (dt.datetime(2027, 7, 3, 19, 0, 0, tzinfo=dt.UTC), dt.date(2027, 7, 4)),
    ],
)
def test_tashkent_date(utc: dt.datetime, expected: dt.date) -> None:
    assert tashkent_date(utc) == expected


def test_fixed_real_clock_needs_aware_time() -> None:
    with pytest.raises(ValueError):
        FixedRealClock(dt.datetime(2026, 12, 14, 9, 0))


_FORBIDDEN = re.compile(
    r"\b(?:date\.today|datetime\.today|datetime\.now|datetime\.utcnow|time\.time)\s*\("
)


@pytest.mark.spec("REQ-000-7")
def test_no_direct_now_outside_clock() -> None:
    """Only ``app/core/clock.py`` may read the system clock (constitution 6)."""
    app_dir = REPO_ROOT / "backend" / "app"
    allowed = app_dir / "core" / "clock.py"
    offenders = [
        f"{path.relative_to(REPO_ROOT).as_posix()}:{n}"
        for path in sorted(app_dir.rglob("*.py"))
        if path != allowed
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if _FORBIDDEN.search(line)
    ]
    assert offenders == []
