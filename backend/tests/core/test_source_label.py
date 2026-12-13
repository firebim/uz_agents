"""Notice source labels (spec 000 REQ-000-30, DT-000-12~15)."""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.source_label import (
    MIGRATION_NEWS_LIST_URL,
    SourceLabel,
    format_snapshot_time,
    source_label,
)

URL = "https://gov.uz/en/migration/news/view/229236"


@pytest.mark.parametrize(
    ("kind", "source_url", "snapshot_at", "expected"),
    [
        pytest.param(
            "live", URL, None, SourceLabel(None, URL),
            marks=pytest.mark.spec("DT-000-12"), id="12-live",
        ),
        pytest.param(  # fetch failed, fell back to the stored snapshot (030 AC example)
            "snapshot", URL, dt.datetime(2026, 10, 8, 3, 5, tzinfo=dt.UTC),
            SourceLabel("[CACHED] 2026-10-08 08:05", URL),
            marks=pytest.mark.spec("DT-000-13"), id="13-fallback",
        ),
        pytest.param(  # replay: snapshot not re-fetched (050 AC example)
            "snapshot", URL, dt.datetime(2026, 12, 13, 7, 44, tzinfo=dt.UTC),
            SourceLabel("[CACHED] 2026-12-13 12:44", URL),
            marks=pytest.mark.spec("DT-000-14"), id="14-replay",
        ),
        pytest.param(
            "demo_fixture", "https://gov.uz/en/migration/news", None,
            SourceLabel("[DEMO]", MIGRATION_NEWS_LIST_URL),
            marks=pytest.mark.spec("DT-000-15"), id="15-demo",
        ),
    ],
)  # fmt: skip
def test_source_label(
    kind: str, source_url: str, snapshot_at: dt.datetime | None, expected: SourceLabel
) -> None:
    assert source_label(kind, source_url=source_url, snapshot_at=snapshot_at) == expected


@pytest.mark.spec("DT-000-13")
def test_snapshot_time_is_tashkent_and_crosses_midnight() -> None:
    assert format_snapshot_time(dt.datetime(2026, 10, 7, 21, 30, tzinfo=dt.UTC)) == (
        "2026-10-08 02:30"
    )
    # A naive timestamp is read as UTC.
    assert format_snapshot_time(dt.datetime(2026, 10, 8, 3, 5)) == "2026-10-08 08:05"


@pytest.mark.spec("DT-000-14")
def test_snapshot_needs_time_and_url() -> None:
    with pytest.raises(ValueError):
        source_label("snapshot", source_url=URL, snapshot_at=None)
    with pytest.raises(ValueError):
        source_label("live", source_url="")
