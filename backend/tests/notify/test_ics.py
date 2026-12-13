"""RFC 5545 details of the calendar file (030 REQ-030-20)."""

from __future__ import annotations

import datetime as dt

import pytest

from app.notify.ics import build_ics, escape_text, fold_line, ics_filename
from tests.notify.fakes import REAL_NOW, notice_info


def _unfold(text: str) -> list[str]:
    return text.replace("\r\n ", "").split("\r\n")


@pytest.mark.spec("REQ-030-20")
def test_ics_structure() -> None:
    n = notice_info(
        "govuz:231352",
        source_kind="snapshot",
        snapshot_at=dt.datetime(2026, 10, 8, 3, 5, tzinfo=dt.UTC),
        deadline=dt.date(2026, 10, 20),
        title="Ishga yollash; muddat, 2026\\10 " + "uzun sarlavha " * 10,
        version=3,
    )
    raw = build_ics(n, "ko", dtstamp=REAL_NOW)
    text = raw.decode("utf-8")
    assert text.endswith("\r\n")
    for physical in text.split("\r\n"):
        assert len(physical.encode("utf-8")) <= 75  # folded at 75 octets
    lines = _unfold(text)
    assert lines[:3] == ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//uz_agents//030//EN"]
    assert lines.count("BEGIN:VEVENT") == 1
    assert "UID:govuz:231352@uz-agents" in lines
    assert "SEQUENCE:3" in lines
    assert "DTSTAMP:20270704T030000Z" in lines
    assert "DTSTART;VALUE=DATE:20261020" in lines
    assert "DTEND;VALUE=DATE:20261021" in lines
    assert "URL:https://gov.uz/news/govuz:231352" in lines
    summary = next(line for line in lines if line.startswith("SUMMARY:"))
    expected = "SUMMARY:[CACHED] 2026-10-08 08:05 Ishga yollash\\; muddat\\, 2026\\\\10"
    assert summary.startswith(expected)
    description = next(line for line in lines if line.startswith("DESCRIPTION:"))
    assert "https://gov.uz/news/govuz:231352\\n" in description  # original URL + newline
    assert "이 봇은 선발·접수를 대신하지 않습니다" in description  # no-brokerage footer
    assert lines.count("BEGIN:VALARM") == 2
    assert [line for line in lines if line.startswith("TRIGGER:")] == [
        "TRIGGER:-P6DT15H",
        "TRIGGER:-P1DT15H",
    ]
    assert lines.count("ACTION:DISPLAY") == 2


@pytest.mark.spec("REQ-030-20")
def test_text_escaping_and_folding() -> None:
    assert escape_text("a\\b;c,d\ne") == "a\\\\b\\;c\\,d\\ne"
    long = "SUMMARY:" + "가" * 40  # 3 octets each: must not split a character
    parts = fold_line(long)
    assert all(len(p.encode("utf-8")) <= 75 for p in parts)
    assert all(p.startswith(" ") for p in parts[1:])
    assert "".join(p[1:] if i else p for i, p in enumerate(parts)) == long
    assert ics_filename("govuz:231352") == "govuz231352.ics"
    assert ics_filename("демо") == "notice.ics"
