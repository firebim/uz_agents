"""``GET /notices/{id}`` (010 §3.5)."""

from __future__ import annotations

import datetime as dt
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import notices as notices_api
from app.api.profile_store import CurrentUser, get_current_user
from app.core.clock import FixedRealClock
from app.core.db import make_engine
from app.ingest.store import NoticeStore
from app.jobs.pipeline import PipelineDeps, run_pipeline
from app.schemas.notice import NoticeDetail, NoticeForRules, PipelineRunRequest
from tests.conftest import FIXTURES, load_json
from tests.ingest.factories import FakeLlm, MockWeb, copy_real_fixture

NOW = dt.datetime(2026, 12, 14, 3, 0, tzinfo=dt.UTC)


@pytest.fixture
def engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    fixtures = tmp_path / "fixtures"
    copy_real_fixture(fixtures, "229236")
    copy_real_fixture(fixtures, "231352")
    deps = PipelineDeps(
        real_clock=FixedRealClock(NOW),
        llm_factory=FakeLlm,
        http_client_factory=MockWeb().client,
        fixtures_dir=fixtures,
    )
    for number in ("229236", "231352"):
        request = PipelineRunRequest(mode="snapshot", path=number, llm="recorded")
        run_pipeline(engine, request, deps, run_id="seed")
    return engine


def client(engine, *, lang="en", calendar=None) -> TestClient:
    app = FastAPI()
    app.include_router(notices_api.router)
    app.dependency_overrides[notices_api.get_notice_reader] = lambda: notices_api.SqlNoticeReader(
        engine
    )
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(7, lang)
    if calendar is not None:
        app.dependency_overrides[notices_api.get_calendar_url_builder] = lambda: calendar
    return TestClient(app)


@pytest.mark.spec("AC-010-1")
def test_notice_detail_from_current_version(engine):
    seen: list[tuple[str, str]] = []

    def calendar(notice: NoticeForRules, lang: str) -> str | None:
        seen.append((notice.id, lang))
        return (
            f"https://api.example.test/notices/{quote(notice.id, safe='')}/calendar.ics?lang={lang}"
        )

    response = client(engine, lang="ko", calendar=calendar).get("/notices/govuz:229236")
    assert response.status_code == 200
    detail = NoticeDetail.model_validate(response.json())
    expected = load_json(FIXTURES / "expected" / "229236.extraction.json")
    rules = NoticeForRules.model_validate(expected["rules_input"])
    assert detail.title == detail.html_title == expected["html_title"]  # no summary cached
    assert detail.source_kind == "snapshot" and detail.snapshot_at == rules.snapshot_at
    assert (detail.open_on, detail.deadline) == (rules.open_on, rules.deadline)
    assert detail.conditions == rules.conditions
    assert detail.documents == expected["documents"]
    assert detail.submit_where == expected["submit_where"]
    assert detail.deadline_may_change is True
    assert detail.calendar_url.endswith("/notices/govuz%3A229236/calendar.ics?lang=ko")
    assert seen == [("govuz:229236", "ko")]


def test_calendar_url_null_until_wired(engine):
    body = client(engine).get("/notices/govuz:231352").json()
    assert body["calendar_url"] is None
    assert body["open_on"] is None and body["deadline"] == "2026-10-18"


@pytest.mark.spec("REQ-010-21")
def test_title_uses_summary_in_user_lang(engine):
    with NoticeStore.scope(engine) as store:
        row = store.current_version_row("govuz:231352")
        store.put_summary(row.content_hash, "ru", "Смена отрасли для кандидатов")
    assert client(engine, lang="ru").get("/notices/govuz:231352").json()["title"] == (
        "Смена отрасли для кандидатов"
    )
    assert client(engine, lang="en").get("/notices/govuz:231352").json()["title"] == (
        "ATTENTION: CANDIDATES IN KOREA’S SPAS DATABASE!"
    )


@pytest.mark.spec("REQ-010-16")
def test_not_found_cases(engine):
    api = client(engine)

    def not_found(notice_id: str) -> None:
        response = api.get(f"/notices/{quote(notice_id, safe=':')}")
        assert response.status_code == 404
        assert response.json() == {"code": "notice_not_found", "message_key": "error.generic"}

    not_found("govuz:999")
    # Only a held version: no current version.
    with NoticeStore.scope(engine) as store:
        store.upsert_notice(
            "govuz:1",
            source_url="https://gov.uz/en/migration/news/view/1",
            source_kind="live",
            snapshot_at=None,
            last_seen_at=NOW,
        )
    not_found("govuz:1")
    # Current version of kind info.
    with NoticeStore.scope(engine) as store:
        notice = store.get_notice("govuz:229236")
        row = store.current_version_row("govuz:229236")
        info = dict(row.rules_input)
        info.update(kind="info", open_on=None, deadline=None, conditions=[])
        row.rules_input = info
        row.kind = "info"
        store.session.add(row)
        assert notice is not None
    not_found("govuz:229236")


def test_reader_not_wired_is_500():
    app = FastAPI()
    app.include_router(notices_api.router)
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(7, "en")
    assert TestClient(app).get("/notices/govuz:1").status_code == 500


def test_build_detail_skips_info():
    rules = NoticeForRules(
        id="govuz:5",
        version=1,
        kind="info",
        verification="passed",
        published_on=dt.date(2026, 10, 8),
        open_on=None,
        deadline=None,
        deadline_may_change=False,
        source_kind="live",
        source_url="https://gov.uz/en/migration/news/view/5",
        snapshot_at=None,
        conditions=[],
    )
    view = notices_api.NoticeView(rules, "T", None, [], None)
    assert notices_api.build_notice_detail(view, "en", lambda n, lang: None) is None


def test_auth_kept_when_lang_dependency_is_replaced(engine):
    """r1 [S4]: the route itself depends on the user, not only through ``get_notice_lang``."""
    from fastapi import HTTPException

    def no_user():
        raise HTTPException(status_code=401)

    app = FastAPI()
    app.include_router(notices_api.router)
    app.dependency_overrides[notices_api.get_notice_reader] = lambda: notices_api.SqlNoticeReader(
        engine
    )
    app.dependency_overrides[notices_api.get_notice_lang] = lambda: "en"
    app.dependency_overrides[get_current_user] = no_user
    assert TestClient(app).get("/notices/govuz:229236").status_code == 401
