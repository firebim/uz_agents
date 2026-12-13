"""Source labels for notices (spec 000 REQ-000-30, DT-000-12~15, constitution 4·5).

Every screen and alert that shows a notice carries a link to the original and, unless the
text was fetched live in this run, a marker: ``[CACHED] YYYY-MM-DD HH:mm`` (snapshot time
in ``Asia/Tashkent``, recorded with ``RealClock``) or ``[DEMO]`` (fictional fixture).
When to fall back to a snapshot is decided by 010; this module only formats.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from app.core.clock import TASHKENT
from app.schemas.common import SourceKind

__all__ = [
    "CACHED_MARK",
    "DEMO_MARK",
    "MIGRATION_NEWS_LIST_URL",
    "SourceLabel",
    "format_snapshot_time",
    "source_label",
]

CACHED_MARK = "[CACHED]"
DEMO_MARK = "[DEMO]"

MIGRATION_NEWS_LIST_URL = "https://gov.uz/en/migration/news"
"""Agency English news list, the link for ``demo_fixture`` notices (DT-000-15).

To be confirmed at deployment (000 Q5, 050 Q3).
"""


@dataclass(frozen=True)
class SourceLabel:
    """What to show next to a notice: an optional marker and the original link."""

    mark: str | None
    link: str


def format_snapshot_time(snapshot_at: dt.datetime) -> str:
    """``YYYY-MM-DD HH:mm`` in ``Asia/Tashkent``. Naive values are taken as UTC."""
    if snapshot_at.tzinfo is None:
        snapshot_at = snapshot_at.replace(tzinfo=dt.UTC)
    return snapshot_at.astimezone(TASHKENT).strftime("%Y-%m-%d %H:%M")


def source_label(
    source_kind: SourceKind,
    *,
    source_url: str,
    snapshot_at: dt.datetime | None = None,
) -> SourceLabel:
    """Marker and link for a notice (DT-000-12~15).

    ``live`` (DT-000-12) has no marker. ``snapshot`` (DT-000-13·14, fallback or replay)
    shows ``[CACHED]`` and the snapshot time; ``snapshot_at`` is then required.
    ``demo_fixture`` (DT-000-15) shows ``[DEMO]`` and links to the news list, since a
    fictional notice has no page of its own.
    """
    if source_kind == "live":
        if not source_url:
            raise ValueError("source_url is required")
        return SourceLabel(None, source_url)
    if source_kind == "snapshot":
        if not source_url:
            raise ValueError("source_url is required")
        if snapshot_at is None:
            raise ValueError("snapshot_at is required for snapshot notices")
        return SourceLabel(f"{CACHED_MARK} {format_snapshot_time(snapshot_at)}", source_url)
    if source_kind == "demo_fixture":
        return SourceLabel(DEMO_MARK, MIGRATION_NEWS_LIST_URL)
    raise ValueError(f"unknown source_kind: {source_kind!r}")
