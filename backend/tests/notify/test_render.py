"""Message blocks and text rules (030 DT-030-30~34, REQ-030-14~17)."""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.clock import BusinessDate
from app.core.source_label import MIGRATION_NEWS_LIST_URL
from app.notify.notifier import build_notifier
from app.notify.render import (
    MAX_MESSAGE_LENGTH,
    miniapp_notice_url,
    render_plain,
    startapp_param,
    telegram_length,
)
from app.notify.templates import resolve_lang, translate
from tests.notify.fakes import (
    MINIAPP_URL,
    D,
    World,
    bot_api,
    intent,
    notice_info,
    profile,
)

USER = 7001
NO_BROKERAGE = "이 봇은 선발·접수를 대신하지 않습니다. 서류는 본인이 이주청 지부에 직접 냅니다."


def _plan(w: World, intents, business: BusinessDate):
    notifier = build_notifier(w.config(), api=bot_api(w.fake, w.clock), real_clock=w.clock)
    return notifier.plan(intents, w.ctx(business))


def block(spec_id: str, kind: str, today: str, expected: list[str], absent=(), **kw):
    return pytest.param(
        kind,
        today,
        expected,
        list(absent),
        kw,
        id=f"{spec_id}-{kw.pop('name', kind)}",
        marks=pytest.mark.spec(spec_id),
    )


CASES = [
    block(
        "DT-030-30",
        "new_notice",
        "2027-07-04",
        ["확인해 볼 새 이주청 공지가 있습니다.", "마감: 2027-07-14 (D-10)"],
        absent=["접수 시작"],
    ),
    block(
        "DT-030-30",
        "new_notice",
        "2027-07-01",
        ["접수 시작: 2027-07-04", "마감: 2027-07-14 (D-13)"],
        name="upcoming",
    ),
    block(
        "DT-030-30",
        "new_notice",
        "2027-07-04",
        ["마감: 공지에 없음"],
        deadline=None,
        name="no-deadline",
    ),
    block(
        "DT-030-31",
        "deadline_d7",
        "2027-07-07",
        ["접수 마감이 다가옵니다.", "마감: 2027-07-14 (D-7)"],
    ),
    block(
        "DT-030-32",
        "deadline_d2",
        "2027-07-12",
        ["접수 마감이 곧입니다.", "마감: 2027-07-14 (D-2)"],
    ),
    block("DT-030-32", "deadline_d2", "2027-07-14", ["마감: 2027-07-14 (D-day)"], name="d-day"),
    block(
        "DT-030-33",
        "deadline_changed",
        "2027-07-08",
        ["공지의 접수 마감일이 바뀌었습니다.", "마감: 2027-07-14 → 2027-07-20"],
        deadline=D("2027-07-20"),
        previous_deadline=D("2027-07-14"),
    ),
    block(
        "DT-030-33",
        "deadline_changed",
        "2027-07-08",
        ["마감: 공지에 없음 → 2027-07-20"],
        deadline=D("2027-07-20"),
        previous_deadline=None,
        name="from-none",
    ),
    block(
        "DT-030-33",
        "deadline_changed",
        "2027-07-08",
        ["마감: 2027-07-14 → 공지에 없음"],
        deadline=None,
        previous_deadline=D("2027-07-14"),
        name="to-none",
    ),
]


@pytest.mark.parametrize(("kind", "today", "expected", "absent", "kw"), CASES)
def test_blocks_by_kind(kind, today, expected, absent, kw) -> None:
    w = World()
    w.profiles[USER] = profile("ko")
    n = w.add(notice_info(deadline=kw.get("deadline", D("2027-07-14"))))
    business = BusinessDate(D(today), "system")
    i = intent(
        USER,
        kind=kind,
        notice=n,
        deadline=kw.get("deadline", "notice"),
        previous_deadline=kw.get("previous_deadline"),
        today=D(today),
    )
    (delivery,) = _plan(w, [i], business)
    text = delivery.message.text
    for line in expected:
        assert line in text
    for line in absent:
        assert line not in text
    lines = text.split("\n")
    # REQ-030-15 order: mark, headline, title, status, dates, link, footer.
    assert lines[0] == "[DEMO]"
    assert lines[1] == translate("ko", f"alert.{kind}")
    assert lines[2] == f"<b>{n.html_title}</b>"
    assert lines[3] == translate("ko", "status.eligible")
    assert lines[-2] == f"이주청 원문: {MIGRATION_NEWS_LIST_URL}"
    assert lines[-1] == NO_BROKERAGE  # clock_source=system: no demo footer
    button = delivery.message.button
    assert (button.kind, button.text) == ("web_app", "공지 보기")
    assert button.url == miniapp_notice_url(MINIAPP_URL, n.id)


@pytest.mark.spec("DT-030-34")
@pytest.mark.parametrize(
    ("exact", "expected"),
    [
        (None, "효력 만료: 2027-10 (약 89일 남음)"),
        (D("2027-10-20"), "효력 만료: 2027-10-20 (약 89일"),
    ],
)
def test_expiry_block(exact, expected) -> None:
    w = World()
    w.profiles[USER] = profile("ko", expiry_date_exact=exact)
    business = BusinessDate(D("2027-07-04"), "admin")
    i = intent(USER, kind="expiry_90d", expiry_earliest=D("2027-10-01"))
    (delivery,) = _plan(w, [i], business)
    text = delivery.message.text
    assert text.split("\n") == [
        "명부 효력 만료가 가까워졌습니다.",
        text.split("\n")[1],
        NO_BROKERAGE,
        "시연 기준일: 2027-07-04",
    ]
    assert expected in text
    assert "http" not in text  # no source link for expiry (030 §2.2)
    button = delivery.message.button
    assert (button.kind, button.text, button.url) == ("web_app", "미니앱 열기", MINIAPP_URL)


@pytest.mark.spec("REQ-030-17")
def test_html_escape_and_length() -> None:
    w = World()
    w.profiles[USER] = profile("ko")
    n = w.add(
        notice_info(
            title="<b>A & B</b> " + "가" * 5000,
            source_url="https://x.test/?a=1&b=<2>",
            source_kind="live",
        )
    )
    (delivery,) = _plan(w, [intent(USER, notice=n)], BusinessDate(D("2027-07-04"), "system"))
    text = delivery.message.text
    assert "<b>&lt;b&gt;A &amp; B&lt;/b&gt; 가" in text  # title escaped, wrapped in <b>
    assert "https://x.test/?a=1&amp;b=&lt;2&gt;" in text  # URL escaped
    assert telegram_length(text) <= MAX_MESSAGE_LENGTH
    title_line = text.split("\n")[1]
    assert title_line.endswith("…</b>")  # only the title was shortened
    assert text.split("\n")[-1] == NO_BROKERAGE
    payload = delivery.message.payload(USER)
    assert payload["parse_mode"] == "HTML"
    assert payload["link_preview_options"] == {"is_disabled": True}


@pytest.mark.spec("REQ-030-17")
def test_short_text_is_untouched() -> None:
    w = World()
    w.profiles[USER] = profile("ko")
    n = w.add(notice_info(title="짧은 제목"))
    (delivery,) = _plan(w, [intent(USER, notice=n)], BusinessDate(D("2027-07-04"), "system"))
    assert "<b>짧은 제목</b>" in delivery.message.text


@pytest.mark.spec("REQ-030-14")
def test_language_choice_and_fallback() -> None:
    assert resolve_lang("ko", "ru") == "ko"
    assert resolve_lang(None, "en") == "en"
    assert resolve_lang(None, None) == "uz"
    # ru/en hold keys only: an empty value falls back to uz (then ko).
    assert translate("ru", "button.open_app") == translate("uz", "button.open_app")
    assert translate("en", "alert.new_notice") == translate("uz", "alert.new_notice")
    assert translate("ko", "no.such.key") == "no.such.key"
    w = World()
    w.profiles[USER] = profile(None)  # no profile lang: lang_hint decides
    n = w.add(notice_info(titles={"uz": "Sarlavha", "ko": "제목"}))
    (delivery,) = _plan(w, [intent(USER, notice=n)], BusinessDate(D("2027-07-04"), "system"))
    assert delivery.lang == "uz"
    assert "<b>Sarlavha</b>" in delivery.message.text  # 010 summary title in that language


@pytest.mark.spec("REQ-030-16")
@pytest.mark.parametrize(
    ("source_kind", "snapshot_at", "first_line"),
    [
        ("live", None, None),
        ("snapshot", dt.datetime(2026, 10, 8, 3, 5, tzinfo=dt.UTC), "[CACHED] 2026-10-08 08:05"),
        ("demo_fixture", None, "[DEMO]"),
    ],
)
def test_source_mark_and_demo_footer(source_kind, snapshot_at, first_line) -> None:
    w = World()
    w.profiles[USER] = profile("uz")
    n = w.add(notice_info(source_kind=source_kind, snapshot_at=snapshot_at))
    business = BusinessDate(D("2027-07-04"), "env")
    (delivery,) = _plan(w, [intent(USER, notice=n)], business)
    lines = delivery.message.text.split("\n")
    if first_line is None:
        assert lines[0] == translate("uz", "alert.new_notice")
    else:
        assert lines[0] == first_line  # not translated
    assert lines[-1] == "Namoyish sanasi: 2027-07-04"
    assert render_plain("help.only_alerts", "ko", business).endswith("시연 기준일: 2027-07-04")
    assert "시연" not in render_plain(
        "help.only_alerts", "ko", BusinessDate(D("2027-07-04"), "system")
    )


def test_startapp_param_is_url_safe() -> None:
    value = startapp_param("govuz:231352")
    assert value.startswith("n-")
    assert all(c.isalnum() or c in "-_" for c in value)
    assert "=" not in value
    assert miniapp_notice_url("https://a.test/app", "govuz:231352") == (
        "https://a.test/app?notice=govuz%3A231352"
    )
