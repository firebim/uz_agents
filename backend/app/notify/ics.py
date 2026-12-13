"""Deadline calendar file (spec 030 REQ-030-19~21, DT-030-40~42, RFC 5545).

One all-day ``VEVENT`` on the deadline with two display alarms (D-7 and D-2 at 09:00).
The file is shared by everyone who opens the notice, so it holds no user id, status or
expiry month (§4). Lines end with CRLF, are folded at 75 octets, and text values escape
``\\``, ``;``, ``,`` and newlines.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Literal

from app.core.source_label import source_label
from app.notify.render import NoticeInfo
from app.notify.templates import translate
from app.schemas.common import Lang

__all__ = [
    "PRODID",
    "ALARM_TRIGGERS",
    "CalendarCheck",
    "check_calendar",
    "ics_filename",
    "escape_text",
    "fold_line",
    "build_ics",
]

PRODID = "-//uz_agents//030//EN"
ALARM_TRIGGERS = ("-P6DT15H", "-P1DT15H")
"""From the all-day start (00:00 of the deadline): D-7 and D-2 at 09:00 (030 Q9)."""

CalendarCheck = Literal["ok", "notice_not_found", "calendar_unavailable"]


def check_calendar(notice: NoticeInfo | None) -> CalendarCheck:
    """DT-030-40~42. ``closed`` notices still get a file (DT-030-42)."""
    if notice is None or notice.kind != "opportunity" or notice.verification != "passed":
        return "notice_not_found"  # DT-030-40
    if notice.deadline is None:
        return "calendar_unavailable"  # DT-030-41
    return "ok"  # DT-030-42


def ics_filename(notice_id: str) -> str:
    """``{notice_id with only [A-Za-z0-9-]}.ics`` (DT-030-42)."""
    stem = re.sub(r"[^A-Za-z0-9-]", "", notice_id) or "notice"
    return f"{stem}.ics"


def escape_text(value: str) -> str:
    """RFC 5545 §3.3.11 TEXT escaping."""
    return (
        value.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def fold_line(line: str) -> list[str]:
    """RFC 5545 §3.1: at most 75 octets a line, never splitting a UTF-8 character."""
    out: list[str] = []
    current = ""
    size = 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out.append(current)
            current, size = " ", 1  # continuation lines start with a space
        current += ch
        size += n
    out.append(current)
    return out


def _stamp(value: dt.datetime) -> str:
    return value.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")


def build_ics(notice: NoticeInfo, lang: Lang, *, dtstamp: dt.datetime) -> bytes:
    """The ``.ics`` for ``notice`` in ``lang``. ``dtstamp`` is ``RealClock`` now."""
    if notice.deadline is None:
        raise ValueError("calendar needs a deadline (DT-030-41)")
    label = source_label(
        notice.source_kind, source_url=notice.source_url or "", snapshot_at=notice.snapshot_at
    )
    title = notice.title(lang)
    summary = f"{label.mark} {title}" if label.mark else title
    description = "\n".join(
        (translate(lang, "line.source", url=label.link), translate(lang, "footer.no_brokerage"))
    )
    start = notice.deadline
    end = start + dt.timedelta(days=1)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{escape_text(notice.id)}@uz-agents",
        f"SEQUENCE:{notice.version}",
        f"DTSTAMP:{_stamp(dtstamp)}",
        f"DTSTART;VALUE=DATE:{start.strftime('%Y%m%d')}",
        f"DTEND;VALUE=DATE:{end.strftime('%Y%m%d')}",
        f"SUMMARY:{escape_text(summary)}",
        f"DESCRIPTION:{escape_text(description)}",
        f"URL:{label.link}",
        "TRANSP:TRANSPARENT",
    ]
    for trigger in ALARM_TRIGGERS:
        lines += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{escape_text(title)}",
            f"TRIGGER:{trigger}",
            "END:VALARM",
        ]
    lines += ["END:VEVENT", "END:VCALENDAR"]
    folded = [part for line in lines for part in fold_line(line)]
    return ("\r\n".join(folded) + "\r\n").encode("utf-8")
