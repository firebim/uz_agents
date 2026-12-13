"""Expiry window and profile checks (020 DT-020-1~5·61·62)."""

from __future__ import annotations

import pytest

from app.rules.expiry import (
    ProfileError,
    add_months,
    expiry_info,
    expiry_window,
    validate_profile,
)
from tests.rules.factories import D, profile

TODAY = D("2026-10-08")


def _case(id_: str, reg: str, exact: str | None, expected: tuple | str):
    return pytest.param(reg, exact, expected, id=id_, marks=pytest.mark.spec(id_))


@pytest.mark.parametrize(
    ("registered_ym", "exact", "expected"),
    [
        _case("DT-020-1", "2025-02", None, ("2027-02", "2027-02-01", "2027-02-28", False)),
        _case("DT-020-2", "2026-02", None, ("2028-02", "2028-02-01", "2028-02-29", False)),
        _case("DT-020-3", "2025-02", "2027-02-14", ("2027-02", "2027-02-14", "2027-02-14", True)),
        _case("DT-020-61", "2024-11", "2026-12-01", ("2026-12", "2026-12-01", "2026-12-01", True)),
        _case("DT-020-4", "2026-11", None, "registration_in_future"),
        _case("DT-020-5", "2025-02", "2025-01-31", "expiry_before_registration"),
        _case("DT-020-62", "2026-11", "2026-10-15", "registration_in_future"),
    ],
)
def test_expiry_window(registered_ym: str, exact: str | None, expected: tuple | str) -> None:
    p = profile(registered_ym=registered_ym, expiry_date_exact=exact)
    if isinstance(expected, str):
        with pytest.raises(ProfileError) as err:
            validate_profile(p, TODAY)
        assert err.value.code == expected
        return
    validate_profile(p, TODAY)
    month, earliest, latest, exact_flag = expected
    info = expiry_info(p, TODAY)
    assert info.expiry_month == month
    assert info.expiry_earliest == D(earliest)
    assert info.expiry_latest == D(latest)
    assert info.exact is exact_flag
    assert info.days_to_expiry == (D(earliest) - TODAY).days


@pytest.mark.spec("DT-020-4")
def test_registration_in_this_month_is_allowed() -> None:
    validate_profile(profile(registered_ym="2026-10"), TODAY)
    with pytest.raises(ProfileError):
        validate_profile(profile(registered_ym="2026-11"), TODAY)


@pytest.mark.spec("DT-020-5")
def test_exact_date_on_registration_month_start_is_allowed() -> None:
    validate_profile(profile(registered_ym="2025-02", expiry_date_exact="2025-02-01"), TODAY)


@pytest.mark.spec("REQ-020-4")
def test_birth_year_after_today_is_invalid_request() -> None:
    validate_profile(profile(birth_year=2026), TODAY)
    with pytest.raises(ProfileError) as err:
        validate_profile(profile(birth_year=2027), TODAY)
    assert err.value.code == "invalid_request"


@pytest.mark.spec("DT-020-15")
@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        ("2026-08-31", 6, "2027-02-28"),
        ("2027-08-31", 6, "2028-02-29"),
        ("2027-02-05", 6, "2027-08-05"),
        ("2026-10-08", 6, "2027-04-08"),
        ("2025-01-31", 1, "2025-02-28"),
        ("2025-12-15", 1, "2026-01-15"),
        ("2025-02-01", 24, "2027-02-01"),
        ("2026-05-31", 0, "2026-05-31"),
    ],
)
def test_add_months_clamps_to_month_end(start: str, months: int, expected: str) -> None:
    assert add_months(D(start), months) == D(expected)


@pytest.mark.spec("REQ-020-2")
def test_window_does_not_depend_on_today() -> None:
    p = profile(registered_ym="2025-02")
    assert expiry_window(p) == expiry_window(p)
    a, b = expiry_info(p, D("2026-01-01")), expiry_info(p, D("2027-01-01"))
    assert (a.expiry_earliest, a.expiry_latest) == (b.expiry_earliest, b.expiry_latest)


@pytest.mark.spec("REQ-020-4")
@pytest.mark.parametrize(
    ("registered_ym", "exact", "today"),
    [
        ("0000-01", None, TODAY),  # passes the schema pattern, but year 0 is not a date
        ("0000-12", "2026-12-01", TODAY),
        ("9998-01", None, D("9999-12-31")),  # expiry month would overflow year 9999
    ],
)
def test_out_of_range_registration_year_is_invalid_request(
    registered_ym: str, exact: str | None, today
) -> None:
    """r1 R1: such profiles are rejected before saving, never a 500 later."""
    p = profile(registered_ym=registered_ym, expiry_date_exact=exact)
    with pytest.raises(ProfileError) as err:
        validate_profile(p, today)
    assert err.value.code == "invalid_request"


@pytest.mark.spec("REQ-020-4")
def test_extreme_but_valid_registration_years() -> None:
    for reg, today in (("0001-01", TODAY), ("9997-12", D("9999-12-31"))):
        p = profile(registered_ym=reg)
        validate_profile(p, today)
        expiry_info(p, today)
