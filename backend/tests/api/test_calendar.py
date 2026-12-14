"""Calendar file and ``sendDocument`` fallback (030 DT-030-40~46, AC-030-4, REQ-030-19~21)."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.api.calendar import build_calendar_url
from app.core.logging import uninstall_log_masking
from app.notify.store import apply_dm_event, get_dm_status, list_sent_alerts
from app.notify.templates import translate
from tests.notify.fakes import REAL_NOW, D, World, error, notice_info, profile

NOTICE_ID = "demo:welding-2027"
USER_D, USER_E = 7001, 7002


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


def _auth(user: int) -> dict[str, str]:
    return {"Authorization": f"mock {user}"}


def _client(w: World) -> TestClient:
    return TestClient(w.app())


def _set(w: World, user: int, status: str) -> None:
    if status == "not_allowed":
        return
    with Session(w.engine) as session:
        apply_dm_event(session, user, "start" if status == "allowed" else "kicked", REAL_NOW)
        session.commit()


ICS_CASES = [
    pytest.param(None, 404, "notice_not_found", id="missing", marks=pytest.mark.spec("DT-030-40")),
    pytest.param(
        notice_info(NOTICE_ID, kind="info"),
        404,
        "notice_not_found",
        id="info",
        marks=pytest.mark.spec("DT-030-40"),
    ),
    pytest.param(
        notice_info(NOTICE_ID, verification="held"),
        404,
        "notice_not_found",
        id="held",
        marks=pytest.mark.spec("DT-030-40"),
    ),
    pytest.param(
        notice_info(NOTICE_ID, deadline=None),
        404,
        "calendar_unavailable",
        id="no-deadline",
        marks=pytest.mark.spec("DT-030-41"),
    ),
    pytest.param(notice_info(NOTICE_ID), 200, None, id="open", marks=pytest.mark.spec("DT-030-42")),
    pytest.param(
        notice_info(NOTICE_ID, deadline=D("2026-01-31"), open_on=None),
        200,
        None,
        id="closed",
        marks=pytest.mark.spec("DT-030-42"),
    ),
]


@pytest.mark.parametrize(("notice", "status", "code"), ICS_CASES)
def test_calendar_ics(notice, status, code) -> None:
    w = World()
    if notice is not None:
        w.add(notice)
    resp = _client(w).get(f"/notices/{NOTICE_ID}/calendar.ics")  # no auth (REQ-030-19)
    assert resp.status_code == status
    if code is not None:
        assert resp.json()["code"] == code
        return
    assert resp.headers["content-type"] == "text/calendar; charset=utf-8"
    assert resp.headers["content-disposition"] == 'attachment; filename="demowelding-2027.ics"'
    deadline = notice.deadline
    assert f"DTSTART;VALUE=DATE:{deadline.strftime('%Y%m%d')}" in resp.text


SEND_CASES = [
    pytest.param(
        None,
        "allowed",
        [],
        404,
        "notice_not_found",
        id="no-notice",
        marks=pytest.mark.spec("DT-030-43"),
    ),
    pytest.param(
        notice_info(NOTICE_ID, deadline=None),
        "allowed",
        [],
        404,
        "calendar_unavailable",
        id="no-deadline",
        marks=pytest.mark.spec("DT-030-43"),
    ),
    pytest.param(
        notice_info(NOTICE_ID),
        "not_allowed",
        [],
        409,
        "write_access_required",
        id="not_allowed",
        marks=pytest.mark.spec("DT-030-44"),
    ),
    pytest.param(
        notice_info(NOTICE_ID),
        "blocked",
        [],
        409,
        "write_access_required",
        id="blocked",
        marks=pytest.mark.spec("DT-030-44"),
    ),
    pytest.param(
        notice_info(NOTICE_ID),
        "allowed",
        ["ok"],
        429,
        "calendar_send_too_often",
        id="recent",
        marks=pytest.mark.spec("DT-030-45"),
    ),
    pytest.param(
        notice_info(NOTICE_ID),
        "allowed",
        [],
        200,
        None,
        id="sent",
        marks=pytest.mark.spec("DT-030-46"),
    ),
    pytest.param(
        notice_info(NOTICE_ID),
        "allowed",
        [error(403)],
        409,
        "write_access_required",
        id="forbidden",
        marks=pytest.mark.spec("DT-030-46"),
    ),
    pytest.param(
        notice_info(NOTICE_ID),
        "allowed",
        [error(500)],
        502,
        "telegram_send_failed",
        id="5xx",
        marks=pytest.mark.spec("DT-030-46"),
    ),
    pytest.param(
        notice_info(NOTICE_ID),
        "allowed",
        [error(400)],
        502,
        "telegram_send_failed",
        id="4xx",
        marks=pytest.mark.spec("DT-030-46"),
    ),
]


@pytest.mark.parametrize(("notice", "dm", "before", "status", "code"), SEND_CASES)
def test_calendar_send(notice, dm, before, status, code) -> None:
    w = World()
    if notice is not None:
        w.add(notice)
    _set(w, USER_D, dm)
    client = _client(w)
    url = f"/me/notices/{NOTICE_ID}/calendar/send"
    if before == ["ok"]:
        assert client.post(url, headers=_auth(USER_D)).status_code == 200
        w.clock.set(REAL_NOW + dt.timedelta(seconds=59))
    else:
        w.fake.queue("sendDocument", *before)
    calls = len(w.fake.calls)
    resp = client.post(url, headers=_auth(USER_D))
    assert resp.status_code == status
    if code is not None:
        assert resp.json()["code"] == code
    else:
        assert resp.json() == {"sent": True}
    sent = len(w.fake.calls) - calls
    assert sent == (1 if status in (200, 502) or before and before != ["ok"] else 0)
    with Session(w.engine) as session:
        dm_after = get_dm_status(session, USER_D)
    if before and before != ["ok"] and before[0][0] == 403:
        assert dm_after == "blocked"  # DT-030-7
    assert list_sent_alerts(Session(w.engine)) == []  # not an alert (REQ-030-21)


@pytest.mark.spec("DT-030-45")
def test_calendar_send_window_is_per_notice_and_60s() -> None:
    w = World()
    w.add(notice_info(NOTICE_ID))
    w.add(notice_info("demo:other"))
    _set(w, USER_D, "allowed")
    client = _client(w)
    assert (
        client.post(f"/me/notices/{NOTICE_ID}/calendar/send", headers=_auth(USER_D)).status_code
        == 200
    )
    assert (
        client.post("/me/notices/demo:other/calendar/send", headers=_auth(USER_D)).status_code
        == 200
    )
    w.clock.set(REAL_NOW + dt.timedelta(seconds=60))
    assert (
        client.post(f"/me/notices/{NOTICE_ID}/calendar/send", headers=_auth(USER_D)).status_code
        == 200
    )


@pytest.mark.spec("AC-030-4")
@pytest.mark.spec("REQ-030-20")
@pytest.mark.spec("REQ-030-21")
def test_ics_and_send_document_fallback() -> None:
    w = World()
    w.add(notice_info(NOTICE_ID, title="Payvand ishchilari tanlovi", titles={"ko": "용접공 모집"}))
    w.profiles[USER_D] = profile("ko")
    _set(w, USER_D, "allowed")
    client = _client(w)

    resp = client.get(f"/notices/{NOTICE_ID}/calendar.ics?lang=ko")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/calendar")
    body = resp.content
    text = body.decode("utf-8")
    for line in (
        "DTSTART;VALUE=DATE:20270714",
        "DTEND;VALUE=DATE:20270715",
        f"UID:{NOTICE_ID}@uz-agents",
        "SEQUENCE:1",
        "TRIGGER:-P6DT15H",
        "TRIGGER:-P1DT15H",
        "SUMMARY:[DEMO] 용접공 모집",
    ):
        assert line in text.split("\r\n")
    assert body.count(b"\n") == body.count(b"\r\n")  # every line ends with CRLF
    assert str(USER_D) not in text and str(USER_E) not in text

    url = f"/me/notices/{NOTICE_ID}/calendar/send"
    first = client.post(url, headers=_auth(USER_D))
    second = client.post(url, headers=_auth(USER_D))
    third = client.post(url, headers=_auth(USER_E))  # E is not_allowed
    assert (first.status_code, first.json()) == (200, {"sent": True})
    assert (second.status_code, second.json()["code"]) == (429, "calendar_send_too_often")
    assert (third.status_code, third.json()["code"]) == (409, "write_access_required")
    (doc,) = w.fake.sent("sendDocument")
    assert b'filename="demowelding-2027.ics"' in doc.raw
    assert body in doc.raw  # the same file (lang=ko)
    assert translate("ko", "calendar.caption").encode("utf-8") in doc.raw
    assert f"{USER_D}".encode() in doc.raw  # chat_id of D only


@pytest.mark.spec("REQ-030-19")
def test_calendar_lang_query() -> None:
    w = World()
    w.add(notice_info(NOTICE_ID, title="Html title", titles={"ru": "Заголовок"}))
    client = _client(w)
    assert "SUMMARY:[DEMO] Html title" in client.get(f"/notices/{NOTICE_ID}/calendar.ics").text
    assert (
        "SUMMARY:[DEMO] Html title" in client.get(f"/notices/{NOTICE_ID}/calendar.ics?lang=xx").text
    )
    assert (
        "SUMMARY:[DEMO] Заголовок" in client.get(f"/notices/{NOTICE_ID}/calendar.ics?lang=ru").text
    )


def test_build_calendar_url() -> None:
    base = "https://api.example.test/"
    assert (
        build_calendar_url(base, "govuz:231352", lang="ko", deadline=D("2026-10-20"), phase="open")
        == "https://api.example.test/notices/govuz%3A231352/calendar.ics?lang=ko"
    )
    assert build_calendar_url(base, "x", lang="uz", deadline=None, phase="open") is None
    assert (
        build_calendar_url(base, "x", lang="uz", deadline=D("2026-10-20"), phase="closed") is None
    )
