"""Injected clocks (spec 000 REQ-000-1~7, DT-000-8~11, constitution 6).

Two clocks with different jobs:

* :class:`RealClock` is the real time. Use it only for auth expiry, log times and
  send/snapshot timestamps (REQ-000-3).
* :class:`BusinessClock` is the business date ("today") in ``Asia/Tashkent``. Every date
  calculation (open/deadline, D-day, expiry, alert timing) uses it (REQ-000-1·2).

This module is the only place in ``backend/app/`` allowed to read the system clock
(``datetime.now()`` and friends, REQ-000-7).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.schemas.common import ClockSource

__all__ = [
    "TASHKENT",
    "RealClock",
    "SystemClock",
    "FixedRealClock",
    "BusinessDate",
    "BusinessClock",
    "FixedBusinessClock",
    "parse_clock_today",
    "tashkent_date",
]


def _tashkent_zone() -> dt.tzinfo:
    try:
        return ZoneInfo("Asia/Tashkent")
    except ZoneInfoNotFoundError:
        # No IANA database (e.g. Windows without ``tzdata``). Tashkent is UTC+5 with no DST
        # since 1992, so a fixed offset gives the same answer for every date we handle.
        return dt.timezone(dt.timedelta(hours=5), "Asia/Tashkent")


TASHKENT: dt.tzinfo = _tashkent_zone()
"""Time zone of the business date (REQ-000-2)."""


class RealClock:
    """Real time source (REQ-000-3). Subclass to fix the time in tests."""

    def now(self) -> dt.datetime:
        """Current time, timezone-aware UTC."""
        raise NotImplementedError


class SystemClock(RealClock):
    """The real system clock. The only caller of ``datetime.now`` in the backend."""

    def now(self) -> dt.datetime:
        return dt.datetime.now(dt.UTC)


class FixedRealClock(RealClock):
    """A real clock frozen at ``at`` (tests, replays). ``at`` must be timezone-aware."""

    def __init__(self, at: dt.datetime) -> None:
        if at.tzinfo is None:
            raise ValueError("FixedRealClock needs a timezone-aware datetime")
        self._at = at.astimezone(dt.UTC)

    def now(self) -> dt.datetime:
        return self._at

    def set(self, at: dt.datetime) -> None:
        if at.tzinfo is None:
            raise ValueError("FixedRealClock needs a timezone-aware datetime")
        self._at = at.astimezone(dt.UTC)


def tashkent_date(at: dt.datetime) -> dt.date:
    """Date of an aware instant in ``Asia/Tashkent`` (REQ-000-2)."""
    if at.tzinfo is None:
        raise ValueError("tashkent_date needs a timezone-aware datetime")
    return at.astimezone(TASHKENT).date()


_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_clock_today(value: str | None) -> dt.date | None:
    """Parse ``CLOCK_TODAY`` (000 §3.5, DT-000-11).

    ``None``, empty or whitespace-only means "not set" and gives ``None``. Anything else must
    be a real ``YYYY-MM-DD`` date (``2027-7-4`` and ``2027-02-30`` raise ``ValueError``).
    """
    if value is None or not value.strip():
        return None
    text = value.strip()
    if not _ISO_DATE.match(text):
        raise ValueError("CLOCK_TODAY must be YYYY-MM-DD")
    return dt.date.fromisoformat(text)  # raises ValueError for 2027-02-30


@dataclass(frozen=True)
class BusinessDate:
    """A resolved business date and where it came from (DT-000-8~10)."""

    today: dt.date
    clock_source: ClockSource

    @property
    def demo_mode(self) -> bool:
        """``demo_mode == (clock_source != "system")`` (000 §3.4)."""
        return self.clock_source != "system"


class BusinessClock:
    """Business date resolver (REQ-000-1·4, DT-000-8~10).

    ``db_clock_date`` reads ``app_settings.clock_date`` (``DATE NULL``). It is called on
    every :meth:`resolve`, so a value written by ``PUT /admin/clock`` applies from the next
    request or job run. ``env_today`` is ``CLOCK_TODAY`` already checked at startup
    (DT-000-11, see :func:`parse_clock_today`).
    """

    def __init__(
        self,
        real: RealClock,
        *,
        env_today: dt.date | None = None,
        db_clock_date: Callable[[], dt.date | None] | None = None,
    ) -> None:
        self._real = real
        self._env_today = env_today
        self._db_clock_date = db_clock_date

    def resolve(self) -> BusinessDate:
        """Read the sources once and return the business date with its source."""
        db_value = self._db_clock_date() if self._db_clock_date is not None else None
        if db_value is not None:
            if isinstance(db_value, dt.datetime):  # some drivers return datetime for DATE
                db_value = db_value.date()
            return BusinessDate(db_value, "admin")  # DT-000-8
        if self._env_today is not None:
            return BusinessDate(self._env_today, "env")  # DT-000-9
        return BusinessDate(tashkent_date(self._real.now()), "system")  # DT-000-10

    def today(self) -> dt.date:
        """The business date (REQ-000-1)."""
        return self.resolve().today


class FixedBusinessClock(BusinessClock):
    """A business clock pinned to one date (tests, replays)."""

    def __init__(self, today: dt.date, clock_source: ClockSource = "env") -> None:
        self._fixed = BusinessDate(today, clock_source)

    def resolve(self) -> BusinessDate:
        return self._fixed
