"""Notice phase (020 DT-020-45~47)."""

from __future__ import annotations

import pytest

from app.rules.phase import days_left, notice_phase
from tests.rules.factories import D

TODAY = D("2026-10-08")


def p(id_: str, open_on: str | None, deadline: str | None, phase: str, variant: str = ""):
    return pytest.param(open_on, deadline, phase, id=f"{id_}{variant}", marks=pytest.mark.spec(id_))


@pytest.mark.parametrize(
    ("open_on", "deadline", "phase"),
    [
        p("DT-020-45", "2026-10-01", "2026-10-07", "closed"),
        p("DT-020-45", None, "2026-10-07", "closed", "-no-open"),
        p("DT-020-45", "2026-10-20", "2026-10-07", "closed", "-deadline-before-open"),
        p("DT-020-46", "2026-10-09", "2026-10-20", "upcoming"),
        p("DT-020-46", "2026-10-09", None, "upcoming", "-no-deadline"),
        p("DT-020-46", "2026-10-09", "2026-10-08", "upcoming", "-deadline-today"),
        p("DT-020-47", "2026-10-08", "2026-10-08", "open"),
        p("DT-020-47", None, "2026-10-18", "open", "-no-open"),
        p("DT-020-47", None, None, "open", "-no-dates"),
        p("DT-020-47", "2026-10-06", None, "open", "-no-deadline"),
    ],
)
def test_phase(open_on: str | None, deadline: str | None, phase: str) -> None:
    assert notice_phase(open_on and D(open_on), deadline and D(deadline), TODAY) == phase


@pytest.mark.spec("DT-020-55")
def test_days_left() -> None:
    assert days_left(D("2026-10-23"), TODAY) == 15
    assert days_left(D("2026-10-08"), TODAY) == 0
    assert days_left(D("2026-10-07"), TODAY) == -1
    assert days_left(None, TODAY) is None
