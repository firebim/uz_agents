"""Notice phase and days left (020 DT-020-45~47). ``null`` dates skip their comparison."""

from __future__ import annotations

import datetime as dt
import logging

from app.schemas.eligibility import Phase

__all__ = ["notice_phase", "days_left"]

logger = logging.getLogger(__name__)


def notice_phase(open_on: dt.date | None, deadline: dt.date | None, today: dt.date) -> Phase:
    """``closed`` after the deadline, ``upcoming`` before ``open_on``, otherwise ``open``.

    ``deadline < open_on`` (a 010 error) is still computed by this table and only logged
    as a warning (020 §4).
    """
    if open_on is not None and deadline is not None and deadline < open_on:
        logger.warning(
            "notice deadline is before open_on (010 error): open_on=%s deadline=%s",
            open_on.isoformat(),
            deadline.isoformat(),
        )
    if deadline is not None and deadline < today:
        return "closed"
    if open_on is not None and open_on > today:
        return "upcoming"
    return "open"


def days_left(deadline: dt.date | None, today: dt.date) -> int | None:
    """``deadline - today`` in days, ``None`` without a deadline (020 §1.1)."""
    return None if deadline is None else (deadline - today).days
