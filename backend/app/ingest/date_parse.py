"""Dates and bounds parsed by code from verified quotes (010 REQ-010-14·20, DT-010-7~19).

Only the published date ``P`` and the quote are inputs: no clock is read here, so the same
input always gives the same dates whatever the business date is (REQ-010-20).

A *complete date* has a day and a month (the year is optional). Recognized forms, on the
normalized (casefolded) quote: ``Month D, YYYY``, ``D Month YYYY``, ``Month D``, ``D Month``,
``YYYY-MM-DD``, ``DD.MM.YYYY``. Month names are English, full or three-letter. ``August 2027``
(month-year) is not a complete date and is only used by DT-010-14.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Literal

from app.ingest.quote_verify import normalize
from app.rules.expiry import add_months

__all__ = [
    "YEAR_LOOKBACK_DAYS",
    "DateParseError",
    "DateMention",
    "ParsedDate",
    "find_mentions",
    "parse_quote_date",
    "Bound",
    "find_bound",
    "parse_window",
    "parse_birth_bound",
    "parse_anchor",
]

YEAR_LOOKBACK_DAYS = 30
"""DT-010-8·9: a yearless date at most this many days before ``P`` stays in ``P``'s year."""

_MONTHS: dict[str, int] = {}
for _i, _name in enumerate(
    (
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    ),
    start=1,
):
    _MONTHS[_name] = _i
    _MONTHS[_name[:3]] = _i

_MONTH = r"(?<![a-z])(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")(?![a-z])"
# After a month name: an abbreviation dot (``Oct.23``) or whitespace, never nothing, so
# identifiers such as ``May2`` are not dates.
_AFTER_MONTH = r"(?:\.\s*|\s+)"
_YEAR_SEP = r"(?:,\s*|\s+)"
_DAY = r"(?<![0-9])([0-9]{1,2})(?:st|nd|rd|th)?(?![0-9a-z])"
_DAY2 = r"([0-9]{1,2})(?:st|nd|rd|th)?(?![0-9a-z])"
_YEAR = r"([0-9]{4})(?![0-9])"

# (kind, regex). Groups are documented per kind in ``_mention``.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("iso", re.compile(r"(?<![0-9])([0-9]{4})-([0-9]{2})-([0-9]{2})(?![0-9])")),
    ("dmy", re.compile(r"(?<![0-9.])([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{4})(?![0-9])")),
    (
        "month_day",
        re.compile(
            _MONTH
            + _AFTER_MONTH
            + _DAY
            + r"(?:\s*-\s*"
            + _DAY2
            + r")?(?:"
            + _YEAR_SEP
            + _YEAR
            + r")?"
        ),
    ),
    (
        "day_month",
        re.compile(
            _DAY + r"(?:\s*-\s*" + _DAY2 + r")?\s+" + _MONTH + r"\.?(?:" + _YEAR_SEP + _YEAR + r")?"
        ),
    ),
    ("month_year", re.compile(_MONTH + r"(?:\.\s*|,?\s+)" + _YEAR)),
)

_RANGE_JOINERS = frozenset({"-", "to", "until", "till"})


class DateParseError(Exception):
    """A quote's date cannot be used. ``code`` is the 010 §2.2 reason code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class DateMention:
    """A date found in a normalized quote.

    ``kind``: ``date`` (one complete date), ``day_range`` (``October 6-23``) or
    ``month_year`` (``August 2027``). Values are raw: the day may not exist in the month.
    """

    kind: Literal["date", "day_range", "month_year"]
    start: int
    end: int
    month: int
    day: int | None = None
    day_end: int | None = None
    year: int | None = None


def _mention(kind: str, m: re.Match[str]) -> DateMention | None:
    g = m.groups()
    if kind == "iso":
        return DateMention("date", m.start(), m.end(), int(g[1]), int(g[2]), year=int(g[0]))
    if kind == "dmy":
        return DateMention("date", m.start(), m.end(), int(g[1]), int(g[0]), year=int(g[2]))
    if kind == "month_day":
        month, day, day_end, year = _MONTHS[g[0]], int(g[1]), g[2], g[3]
    elif kind == "day_month":
        day, day_end, month, year = int(g[0]), g[1], _MONTHS[g[2]], g[3]
    else:  # month_year
        return DateMention("month_year", m.start(), m.end(), _MONTHS[g[0]], year=int(g[1]))
    return DateMention(
        "day_range" if day_end is not None else "date",
        m.start(),
        m.end(),
        month,
        day,
        int(day_end) if day_end is not None else None,
        int(year) if year is not None else None,
    )


def find_mentions(normalized: str) -> list[DateMention]:
    """Non-overlapping date mentions in position order (earliest, then longest, wins)."""
    found: list[DateMention] = []
    for kind, pattern in _PATTERNS:
        for m in pattern.finditer(normalized):
            mention = _mention(kind, m)
            if mention is not None:
                found.append(mention)
    found.sort(key=lambda x: (x.start, -(x.end - x.start)))
    picked: list[DateMention] = []
    last_end = -1
    for mention in found:
        if mention.start >= last_end:
            picked.append(mention)
            last_end = mention.end
    return picked


@dataclass(frozen=True)
class ParsedDate:
    """A resolved single date (``end is None``) or inclusive range, and where it starts."""

    start: dt.date
    end: dt.date | None
    position: int

    @property
    def is_range(self) -> bool:
        return self.end is not None


def _make(year: int, month: int, day: int) -> dt.date:
    try:
        return dt.date(year, month, day)
    except ValueError:
        raise DateParseError("date_unparseable") from None  # DT-010-11


def _need_published(published_on: dt.date | None) -> dt.date:
    if published_on is None:
        raise DateParseError("published_on_missing")  # DT-010-12
    return published_on


def _check_month_day(month: int, day: int) -> None:
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise DateParseError("date_unparseable")  # DT-010-11


def _yearless_year(month: int, day: int, published_on: dt.date | None) -> int:
    """DT-010-8·9: the year for a yearless (month, day), chosen *before* building the date.

    ``P``'s year when that date would not be earlier than ``P - 30 days``, else the next
    year. Comparing (month, day) pairs means ``February 29`` can land in a leap year chosen
    by the rule; a day that does not exist in the chosen year then fails (DT-010-11).
    """
    p = _need_published(published_on)
    _check_month_day(month, day)
    cutoff = p - dt.timedelta(days=YEAR_LOOKBACK_DAYS)
    if cutoff.year < p.year:  # every day of P's year is after the cutoff
        return p.year
    return p.year if (month, day) >= (cutoff.month, cutoff.day) else p.year + 1


def _resolve_yearless(month: int, day: int, published_on: dt.date | None) -> dt.date:
    return _make(_yearless_year(month, day, published_on), month, day)


def _single(m: DateMention, published_on: dt.date | None) -> dt.date:
    assert m.day is not None
    if m.year is not None:
        return _make(m.year, m.month, m.day)  # DT-010-7
    return _resolve_yearless(m.month, m.day, published_on)


def _range(
    first: tuple[int, int, int | None],
    last: tuple[int, int, int | None],
    published_on: dt.date | None,
) -> tuple[dt.date, dt.date]:
    """DT-010-10 year rules for a range given as (month, day, year|None) pairs.

    Years are decided from the (month, day) order first and the dates are built once, so a
    side without a year can land on ``February 29`` of a leap year.
    """
    (m1, d1, y1), (m2, d2, y2) = first, last
    _check_month_day(m1, d1)
    _check_month_day(m2, d2)
    end_not_before_start = (m2, d2) >= (m1, d1)
    if y1 is not None and y2 is not None:
        year1, year2 = y1, y2
    elif y1 is None and y2 is not None:
        # The end's year applies to the start; one year earlier if the start would follow
        # the end.
        year2 = y2
        year1 = y2 if end_not_before_start else y2 - 1
    elif y1 is not None and y2 is None:
        # The start's year is kept as written; the end (no year) moves to the next year
        # when it would come before the start.
        year1 = y1
        year2 = y1 if end_not_before_start else y1 + 1
    else:
        year1 = _yearless_year(m1, d1, published_on)
        year2 = year1 if end_not_before_start else year1 + 1
    start, end = _make(year1, m1, d1), _make(year2, m2, d2)
    if end < start:
        raise DateParseError("date_unparseable")  # DT-010-11
    return start, end


def _group(normalized: str, mentions: list[DateMention]) -> list[tuple[str, list[DateMention]]]:
    """Join complete dates into ranges: day ranges, or two dates joined by ``-``/to/until/till."""
    items: list[tuple[str, list[DateMention]]] = []
    for m in mentions:
        if m.kind == "month_year":
            continue
        if m.kind == "day_range":
            items.append(("range", [m]))
            continue
        if items and items[-1][0] == "date":
            prev = items[-1][1][0]
            between = normalized[prev.end : m.start].strip()
            if between in _RANGE_JOINERS:
                items[-1] = ("range", [prev, m])
                continue
        items.append(("date", [m]))
    return items


def parse_quote_date(
    quote: str,
    published_on: dt.date | None,
    *,
    allow_range: bool = False,
    required: bool = True,
    validity_months: int | None = None,
) -> ParsedDate | None:
    """Parse the one date (or, with ``allow_range``, one range) of a quote (DT-010-7~14).

    ``required=False`` returns ``None`` when the quote has no complete date.
    ``validity_months`` turns on the ``validity_after`` month-year check (DT-010-14).
    """
    normalized = normalize(quote)
    mentions = find_mentions(normalized)
    items = _group(normalized, mentions)
    month_years = [m for m in mentions if m.kind == "month_year"]
    if not items:
        if required:
            raise DateParseError("date_unparseable")  # DT-010-11
        return None
    if len(items) > 1:
        raise DateParseError("date_ambiguous")  # DT-010-13
    kind, parts = items[0]
    if kind == "range":
        if not allow_range:
            raise DateParseError("date_ambiguous")  # DT-010-13: range outside the window
        if len(parts) == 1:  # same-month day range: one year for both days
            m = parts[0]
            assert m.day is not None and m.day_end is not None
            if m.day_end < m.day:
                raise DateParseError("date_unparseable")  # DT-010-11: end before start
            start = _single(m, published_on)
            end = _make(start.year, m.month, m.day_end)
        else:
            a, b = parts
            assert a.day is not None and b.day is not None
            start, end = _range((a.month, a.day, a.year), (b.month, b.day, b.year), published_on)
        return ParsedDate(start, end, parts[0].start)

    mention = parts[0]
    value = _single(mention, published_on)
    if validity_months is not None and month_years:
        if len(month_years) > 1:
            raise DateParseError("date_ambiguous")
        try:
            expected = add_months(value, validity_months)
        except (ValueError, OverflowError):
            raise DateParseError("date_unparseable") from None
        my = month_years[0]
        if (expected.year, expected.month) != (my.year, my.month):
            raise DateParseError("date_inconsistent")  # DT-010-14
    return ParsedDate(value, None, mention.start)


# --- Bound words (DT-010-15~19) -----------------------------------------------------------

Bound = Literal["lower_exclusive", "lower_inclusive", "upper_inclusive", "upper_exclusive"]

_BOUND_WORDS: dict[str, Bound] = {
    "after": "lower_exclusive",  # DT-010-15
    "from": "lower_inclusive",  # DT-010-16
    "since": "lower_inclusive",
    "starting": "lower_inclusive",
    "on or after": "lower_inclusive",
    "by": "upper_inclusive",  # DT-010-17
    "until": "upper_inclusive",
    "till": "upper_inclusive",
    "no later than": "upper_inclusive",
    "on or before": "upper_inclusive",
    "deadline": "upper_inclusive",
    "before": "upper_exclusive",  # DT-010-18
}
_BOUND_PATTERN = re.compile(
    r"(?<![a-z])("
    + "|".join(re.escape(w) for w in sorted(_BOUND_WORDS, key=len, reverse=True))
    + r")(?![a-z])"
)


def find_bound(text_before_date: str) -> Bound:
    """The bound named before the date, longest word first (``on or after`` beats ``after``).

    No word, or words naming different bounds, is ``bound_unknown`` (DT-010-19).
    """
    bounds = {_BOUND_WORDS[m.group(1)] for m in _BOUND_PATTERN.finditer(text_before_date)}
    if len(bounds) != 1:
        raise DateParseError("bound_unknown")
    return bounds.pop()


def _bounded(quote: str, published_on: dt.date | None) -> tuple[Bound, dt.date]:
    parsed = parse_quote_date(quote, published_on)
    assert parsed is not None
    bound = find_bound(normalize(quote)[: parsed.position])
    return bound, parsed.start


def parse_window(quote: str, published_on: dt.date | None) -> tuple[dt.date | None, dt.date | None]:
    """``(open_on, deadline)`` from the window quote (DT-010-10, DT-010-15~19)."""
    parsed = parse_quote_date(quote, published_on, allow_range=True)
    assert parsed is not None
    if parsed.end is not None:
        return parsed.start, parsed.end
    bound = find_bound(normalize(quote)[: parsed.position])
    day = dt.timedelta(days=1)
    if bound == "lower_exclusive":
        return parsed.start + day, None
    if bound == "lower_inclusive":
        return parsed.start, None
    if bound == "upper_inclusive":
        return None, parsed.start
    return None, parsed.start - day


def parse_birth_bound(
    quote: str, published_on: dt.date | None
) -> tuple[dt.date | None, dt.date | None]:
    """``(born_from, born_to)`` inclusive, one side only (DT-010-15~19)."""
    bound, value = _bounded(quote, published_on)
    day = dt.timedelta(days=1)
    if bound == "lower_exclusive":
        return value + day, None
    if bound == "lower_inclusive":
        return value, None
    if bound == "upper_inclusive":
        return None, value
    return None, value - day


def parse_anchor(
    quote: str,
    published_on: dt.date | None,
    *,
    required: bool,
    validity_months: int | None = None,
) -> dt.date | None:
    """``anchor_date`` for ``validity_after`` (required) or ``expiring_within_months``."""
    parsed = parse_quote_date(
        quote, published_on, required=required, validity_months=validity_months
    )
    return parsed.start if parsed is not None else None
