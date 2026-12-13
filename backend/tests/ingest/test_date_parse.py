"""Dates and bounds from quotes (010 REQ-010-14·20, DT-010-7~19)."""

from __future__ import annotations

import datetime as dt

import pytest

from app.ingest.date_parse import (
    DateParseError,
    parse_anchor,
    parse_birth_bound,
    parse_quote_date,
    parse_window,
)

D = dt.date.fromisoformat
P = D("2026-10-06")


def case(id_: str, quote, published, expected, *, allow_range=False, months=None, variant=""):
    return pytest.param(
        quote,
        published,
        allow_range,
        months,
        expected,
        id=f"{id_}{variant}",
        marks=pytest.mark.spec(id_),
    )


DATE_CASES = [
    case("DT-010-7", "valid until December 31, 2027", P, ("2027-12-31", None)),
    case("DT-010-7", "deadline 23 October 2026", P, ("2026-10-23", None), variant="-d-month-y"),
    case("DT-010-7", "on 2027-01-12 only", P, ("2027-01-12", None), variant="-iso"),
    case("DT-010-7", "on 12.01.2027 only", P, ("2027-01-12", None), variant="-dmy"),
    case("DT-010-7", "by Oct. 23, 2026", P, ("2026-10-23", None), variant="-abbrev"),
    case("DT-010-8", "apply by 18 October", D("2026-10-08"), ("2026-10-18", None)),
    case(
        "DT-010-8",
        "apply by September 6",
        P,
        ("2026-09-06", None),
        variant="-exactly-30-days-before",
    ),
    case("DT-010-9", "apply by September 5", P, ("2027-09-05", None)),
    case("DT-010-9", "apply by January 23", P, ("2027-01-23", None), variant="-next-year"),
    case(
        "DT-010-10",
        "Document submission — October 6–23",
        P,
        ("2026-10-06", "2026-10-23"),
        allow_range=True,
    ),
    case(
        "DT-010-10",
        "submission 6-23 October",
        P,
        ("2026-10-06", "2026-10-23"),
        allow_range=True,
        variant="-day-first",
    ),
    case(
        "DT-010-10",
        "submission October 6-23, 2027",
        P,
        ("2027-10-06", "2027-10-23"),
        allow_range=True,
        variant="-with-year",
    ),
    case(
        "DT-010-10",
        "from January 12 to January 23",
        P,
        ("2027-01-12", "2027-01-23"),
        allow_range=True,
        variant="-from-to",
    ),
    case(
        "DT-010-10",
        "October 25 - November 5",
        P,
        ("2026-10-25", "2026-11-05"),
        allow_range=True,
        variant="-two-months",
    ),
    case(
        "DT-010-10",
        "12.01.2027 - 23.01.2027",
        P,
        ("2027-01-12", "2027-01-23"),
        allow_range=True,
        variant="-dmy",
    ),
    case(
        "DT-010-10",
        "December 20 - January 10",
        D("2026-12-01"),
        ("2026-12-20", "2027-01-10"),
        allow_range=True,
        variant="-end-next-year",
    ),
    case(
        "DT-010-10",
        "December 20 - January 10, 2027",
        D("2026-12-01"),
        ("2026-12-20", "2027-01-10"),
        allow_range=True,
        variant="-only-end-year",
    ),
    case("DT-010-11", "submit soon", P, "date_unparseable"),
    case("DT-010-11", "by 6 Oktyabr", P, "date_unparseable", variant="-unknown-month"),
    case("DT-010-11", "by February 30", P, "date_unparseable", variant="-no-such-day"),
    case(
        "DT-010-11",
        "by February 29",
        D("2027-01-10"),
        "date_unparseable",
        variant="-feb29-common-year",
    ),
    case(
        "DT-010-11",
        "from 23.01.2027 to 12.01.2027",
        P,
        "date_unparseable",
        allow_range=True,
        variant="-range-end-before-start",
    ),
    case("DT-010-11", "valid until August 2027", P, "date_unparseable", variant="-month-year"),
    # r1 [R1]: a same-month day range whose end comes before its start fails (no year jump).
    case(
        "DT-010-11",
        "submission October 23-6",
        P,
        "date_unparseable",
        allow_range=True,
        variant="-reversed-day-range",
    ),
    case(
        "DT-010-11",
        "submission 23-6 October",
        P,
        "date_unparseable",
        allow_range=True,
        variant="-reversed-day-range-day-first",
    ),
    case(
        "DT-010-11",
        "submission October 23-6, 2026",
        P,
        "date_unparseable",
        allow_range=True,
        variant="-reversed-day-range-with-year",
    ),
    case(
        "DT-010-10",
        "submission October 6-6",
        P,
        ("2026-10-06", "2026-10-06"),
        allow_range=True,
        variant="-one-day-range",
    ),
    # r1 [R2]: the year rule picks the year first, so February 29 can land in a leap year.
    case("DT-010-9", "by February 29", D("2027-12-15"), ("2028-02-29", None), variant="-leap"),
    case(
        "DT-010-11",
        "by February 29",
        D("2024-12-15"),
        "date_unparseable",
        variant="-feb29-next-year-common",
    ),
    case(
        "DT-010-10",
        "December 20 - February 29",
        D("2027-12-01"),
        ("2027-12-20", "2028-02-29"),
        allow_range=True,
        variant="-end-feb29-leap",
    ),
    case(
        "DT-010-10",
        "December 20, 2027 - February 29",
        D("2027-12-01"),
        ("2027-12-20", "2028-02-29"),
        allow_range=True,
        variant="-only-start-year-feb29",
    ),
    case(
        "DT-010-10",
        "February 29 - January 10, 2025",
        D("2024-02-01"),
        ("2024-02-29", "2025-01-10"),
        allow_range=True,
        variant="-only-end-year-feb29",
    ),
    # r1 [S1]: start year only; the end without a year moves to the next year.
    case(
        "DT-010-10",
        "December 20, 2026 - January 10",
        P,
        ("2026-12-20", "2027-01-10"),
        allow_range=True,
        variant="-only-start-year",
    ),
    case("DT-010-11", "use code May2 now", P, "date_unparseable", variant="-no-space-not-date"),
    case(
        "DT-010-11",
        "after February 5, 2027, valid until August 2027",
        P,
        "date_unparseable",
        months=10**6,
        variant="-months-overflow",
    ),
    case("DT-010-12", "apply by 18 October", None, "published_on_missing"),
    case("DT-010-12", "by 18 October 2026", None, ("2026-10-18", None), variant="-year-given"),
    case("DT-010-13", "by October 18 or October 25", P, "date_ambiguous"),
    case(
        "DT-010-13",
        "born from January 1, 1992 to December 31, 2006",
        P,
        "date_ambiguous",
        variant="-range-outside-window",
    ),
    case(
        "DT-010-14",
        "at least 6 months after February 5, 2027, meaning they are valid until August 2027",
        P,
        ("2027-02-05", None),
        months=6,
    ),
    case(
        "DT-010-14",
        "at least 6 months after February 5, 2027, meaning they are valid until July 2027",
        P,
        "date_inconsistent",
        months=6,
        variant="-mismatch",
    ),
]


@pytest.mark.spec("REQ-010-14")
@pytest.mark.parametrize(("quote", "published", "allow_range", "months", "expected"), DATE_CASES)
def test_parse_quote_date(quote, published, allow_range, months, expected):
    if isinstance(expected, str):
        with pytest.raises(DateParseError) as err:
            parse_quote_date(quote, published, allow_range=allow_range, validity_months=months)
        assert err.value.code == expected
        return
    parsed = parse_quote_date(quote, published, allow_range=allow_range, validity_months=months)
    assert parsed is not None
    start, end = expected
    assert parsed.start == D(start)
    assert parsed.end == (D(end) if end else None)


def bound_case(id_: str, quote, window, birth, *, variant=""):
    return pytest.param(quote, window, birth, id=f"{id_}{variant}", marks=pytest.mark.spec(id_))


BOUND_CASES = [
    bound_case(
        "DT-010-15",
        "Those born after January 1, 1992",
        ("1992-01-02", None),
        ("1992-01-02", None),
    ),
    bound_case(
        "DT-010-16", "applications from 12 October", ("2026-10-12", None), ("2026-10-12", None)
    ),
    bound_case(
        "DT-010-16",
        "born on or after January 1, 1992",
        ("1992-01-01", None),
        ("1992-01-01", None),
        variant="-on-or-after-longest-first",
    ),
    bound_case(
        "DT-010-16",
        "accepted starting October 12",
        ("2026-10-12", None),
        ("2026-10-12", None),
        variant="-starting",
    ),
    bound_case(
        "DT-010-17",
        "contact the branch by 18 October",
        (None, "2026-10-18"),
        (None, "2026-10-18"),
    ),
    bound_case(
        "DT-010-17",
        "Those born by December 31, 2006",
        (None, "2006-12-31"),
        (None, "2006-12-31"),
        variant="-birth",
    ),
    bound_case(
        "DT-010-17",
        "no later than October 23",
        (None, "2026-10-23"),
        (None, "2026-10-23"),
        variant="-no-later-than",
    ),
    bound_case(
        "DT-010-17",
        "born on or before December 31, 2006",
        (None, "2006-12-31"),
        (None, "2006-12-31"),
        variant="-on-or-before",
    ),
    bound_case(
        "DT-010-17",
        "Applications will be accepted until 18 October 2026!",
        (None, "2026-10-18"),
        (None, "2026-10-18"),
        variant="-until",
    ),
    bound_case(
        "DT-010-18",
        "born before January 1, 2007",
        (None, "2006-12-31"),
        (None, "2006-12-31"),
    ),
    bound_case("DT-010-19", "on October 23 the office opens", "bound_unknown", "bound_unknown"),
    bound_case(
        "DT-010-19",
        "from now and by October 23",
        "bound_unknown",
        "bound_unknown",
        variant="-both-sides",
    ),
]


@pytest.mark.parametrize(("quote", "window", "birth"), BOUND_CASES)
def test_bound_words(quote, window, birth):
    for parser, expected in ((parse_window, window), (parse_birth_bound, birth)):
        if isinstance(expected, str):
            with pytest.raises(DateParseError) as err:
                parser(quote, P)
            assert err.value.code == expected
        else:
            lo, hi = parser(quote, P)
            assert lo == (D(expected[0]) if expected[0] else None)
            assert hi == (D(expected[1]) if expected[1] else None)


@pytest.mark.spec("DT-010-10")
def test_window_range_ignores_bound_words():
    assert parse_window("Document submission — October 6–23", P) == (
        D("2026-10-06"),
        D("2026-10-23"),
    )


@pytest.mark.spec("DT-010-14")
def test_anchor_optional_for_expiring_within_months():
    assert parse_anchor("whose validity is approaching its end", P, required=False) is None
    with pytest.raises(DateParseError):
        parse_anchor("whose validity is approaching its end", P, required=True)


@pytest.mark.spec("REQ-010-20")
def test_dates_depend_only_on_quote_and_published_on():
    # No clock is read: the answer is the same whatever "today" is.
    first = parse_window("apply by 18 October", D("2026-10-08"))
    second = parse_window("apply by 18 October", D("2026-10-08"))
    assert first == second == (None, D("2026-10-18"))
