"""Profile checks and expiry window (020 DT-020-1~5·61·62).

Pure functions: the business date is always the ``today`` argument (REQ-020-1).
"""

from __future__ import annotations

import calendar
import datetime as dt
from dataclasses import dataclass

from app.schemas.eligibility import ExpiryInfo, ProfileInput

__all__ = [
    "VALIDITY_MONTHS",
    "ProfileError",
    "ExpiryWindow",
    "add_months",
    "parse_ym",
    "format_ym",
    "month_bounds",
    "validate_profile",
    "expiry_window",
    "expiry_info",
]

VALIDITY_MONTHS = 24
"""Roster validity: expiry month = ``registered_ym`` + 24 months (020 §2.2, Q1)."""


class ProfileError(ValueError):
    """A profile that fails DT-020-4·5 (or a range check that needs ``today``)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ExpiryWindow:
    """``[earliest, latest]`` in which the user's expiry date lies (020 §1.1)."""

    expiry_month: str
    earliest: dt.date
    latest: dt.date
    exact: bool


def add_months(d: dt.date, n: int) -> dt.date:
    """``d`` + ``n`` months, clamped to the last day of the target month (020 §1.1)."""
    index = d.year * 12 + (d.month - 1) + n
    year, month0 = divmod(index, 12)
    month = month0 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return dt.date(year, month, day)


def parse_ym(value: str) -> tuple[int, int]:
    year, month = value.split("-")
    return int(year), int(month)


def format_ym(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def month_bounds(year: int, month: int) -> tuple[dt.date, dt.date]:
    last = calendar.monthrange(year, month)[1]
    return dt.date(year, month, 1), dt.date(year, month, last)


def validate_profile(profile: ProfileInput, today: dt.date) -> None:
    """Raise ``ProfileError`` with the first failing check.

    ``birth_year <= today's year`` and a ``registered_ym`` year the date type can hold
    (``0000-01`` passes the schema pattern) are field range checks (``invalid_request``,
    020 §3.2); then DT-020-4 before DT-020-5 (DT-020-62). A profile that passes can always
    be turned into an expiry window without a date overflow.
    """
    if profile.birth_year is not None and profile.birth_year > today.year:
        raise ProfileError("invalid_request")
    reg_year, reg_month = parse_ym(profile.registered_ym)
    if reg_year < dt.MINYEAR:
        raise ProfileError("invalid_request")
    if (reg_year, reg_month) > (today.year, today.month):
        raise ProfileError("registration_in_future")
    if reg_year + VALIDITY_MONTHS // 12 > dt.MAXYEAR:
        raise ProfileError("invalid_request")
    if profile.expiry_date_exact is not None:
        if profile.expiry_date_exact < dt.date(reg_year, reg_month, 1):
            raise ProfileError("expiry_before_registration")


def expiry_window(profile: ProfileInput) -> ExpiryWindow:
    """Expiry window of a profile. Does not depend on the business date."""
    exact = profile.expiry_date_exact
    if exact is not None:
        return ExpiryWindow(format_ym(exact.year, exact.month), exact, exact, True)
    reg_year, reg_month = parse_ym(profile.registered_ym)
    first = add_months(dt.date(reg_year, reg_month, 1), VALIDITY_MONTHS)
    earliest, latest = month_bounds(first.year, first.month)
    return ExpiryWindow(format_ym(first.year, first.month), earliest, latest, False)


def expiry_info(profile: ProfileInput, today: dt.date) -> ExpiryInfo:
    """``ExpiryInfo`` for ``MeResponse``. ``days_to_expiry = expiry_earliest - today``."""
    window = expiry_window(profile)
    return ExpiryInfo(
        expiry_month=window.expiry_month,
        expiry_earliest=window.earliest,
        expiry_latest=window.latest,
        exact=window.exact,
        days_to_expiry=(window.earliest - today).days,
    )
