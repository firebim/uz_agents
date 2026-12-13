"""DM status transitions (030 §2.2 'DM 허용 상태', DT-030-1~7)."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlmodel import Session

from app.notify.store import apply_dm_event, get_contact, get_dm_status
from tests.notify.fakes import REAL_NOW, engine

USER = 7001
LATER = REAL_NOW + dt.timedelta(minutes=5)

ANY = ("not_allowed", "allowed", "blocked")


def _cases():
    rows = [
        ("DT-030-1", "start", {s: "allowed" for s in ANY}),
        ("DT-030-2", "kicked", {s: "blocked" for s in ANY}),
        ("DT-030-3", "member", {s: "allowed" for s in ANY}),
        ("DT-030-4", "write_access_allowed", {s: "allowed" for s in ANY}),
        ("DT-030-5", "init_data_allows_write", {"not_allowed": "allowed"}),
        ("DT-030-6", "init_data_allows_write", {"blocked": "blocked", "allowed": "allowed"}),
        ("DT-030-7", "send_forbidden", {s: "blocked" for s in ANY}),
    ]
    for spec_id, event, table in rows:
        for current, expected in table.items():
            yield pytest.param(
                event, current, expected, id=f"{spec_id}-{current}", marks=pytest.mark.spec(spec_id)
            )


def _seed(session: Session, current: str) -> None:
    if current == "not_allowed":
        return  # no row = not_allowed (030 §1.1)
    event = "start" if current == "allowed" else "kicked"
    apply_dm_event(session, USER, event, REAL_NOW)  # type: ignore[arg-type]
    session.commit()


@pytest.mark.parametrize(("event", "current", "expected"), list(_cases()))
def test_dm_status_transitions(event: str, current: str, expected: str) -> None:
    eng = engine()
    with Session(eng) as session:
        _seed(session, current)
        assert get_dm_status(session, USER) == current
        got = apply_dm_event(session, USER, event, LATER)  # type: ignore[arg-type]
        session.commit()
        assert got == expected
        assert get_dm_status(session, USER) == expected
        contact = get_contact(session, USER)
        if expected == "not_allowed":
            assert contact is None or contact.dm_status == "not_allowed"
        else:
            assert contact is not None
            # dm_status_at moves only when the status changes (030 §2.2).
            changed = expected != current
            assert contact.dm_status_at == (LATER if changed else REAL_NOW)


@pytest.mark.spec("DT-030-1")
def test_start_stores_lang_hint() -> None:
    eng = engine()
    with Session(eng) as session:
        apply_dm_event(session, USER, "start", REAL_NOW, lang_hint="ru")
        session.commit()
        contact = get_contact(session, USER)
    assert contact is not None
    assert (contact.dm_status, contact.lang_hint) == ("allowed", "ru")
    assert contact.dm_status_at == REAL_NOW  # aware UTC read back from SQLite
