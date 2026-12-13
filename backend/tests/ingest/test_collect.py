"""Collection and fallback (010 REQ-010-1·2·4·5·6, DT-010-28~32).

All network traffic goes to ``httpx.MockTransport``: no real connection is made.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
from pathlib import Path

import pytest
from sqlmodel import Session, select

from app.core.clock import FixedRealClock
from app.core.db import make_engine
from app.ingest.body_text import parse_govuz_page
from app.ingest.collect import (
    LIST_LIMIT,
    REQUEST_INTERVAL_SECONDS,
    REQUEST_TIMEOUT_SECONDS,
    USER_AGENT,
    Fetcher,
    FetchError,
    FixtureError,
    list_live,
    load_fixture,
    parse_govuz_list,
    parse_tme_page,
    resolve_fixture_dir,
)
from app.ingest.store import NoticeSnapshotRow, NoticeStore, create_notice_tables
from app.jobs.pipeline import PipelineDeps, run_pipeline
from app.llm.client import LlmError
from app.schemas.notice import PipelineRunRequest
from tests.ingest.factories import (
    GOVUZ_LIST,
    REAL,
    TME_LIST,
    FakeLlm,
    MockWeb,
    copy_real_fixture,
    govuz_list_html,
    page_html,
    recorded,
    tme_html,
)

T0 = dt.datetime(2026, 12, 14, 3, 0, tzinfo=dt.UTC)
VIEW = "https://gov.uz/en/migration/news/view/231352"
FIXTURE_FETCHED_AT = dt.datetime(2026, 12, 13, 7, 44, 55, tzinfo=dt.UTC)


# --- request rules -------------------------------------------------------------------------


@pytest.mark.spec("REQ-010-1")
def test_requests_sequential_with_interval_timeout_and_generic_agent():
    web = MockWeb({GOVUZ_LIST: govuz_list_html("1", "2"), TME_LIST: tme_html()})
    pauses: list[float] = []
    seen: list[tuple[str, object]] = []

    def handler(request):
        seen.append((request.headers["User-Agent"], request.extensions.get("timeout")))
        return web(request)

    import httpx

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), sleep=pauses.append)
    listing = list_live(fetcher)
    assert [i.notice_id for i in listing.items] == ["govuz:1", "govuz:2"]
    assert pauses == [REQUEST_INTERVAL_SECONDS]  # two list requests, one pause between
    assert all(agent == USER_AGENT for agent, _ in seen)
    assert all(t["read"] == REQUEST_TIMEOUT_SECONDS for _, t in seen)  # type: ignore[index]
    assert "uz_agents" not in USER_AGENT.lower()


@pytest.mark.spec("REQ-010-1")
def test_lists_keep_the_most_recent_twenty():
    numbers = [str(n) for n in range(100, 130)]
    assert parse_govuz_list(govuz_list_html(*numbers)) == numbers[:LIST_LIMIT]
    posts = parse_tme_page(tme_html(*[(str(n), f"post {n}", None) for n in range(1, 31)]))
    assert [p.number for p in posts] == [str(n) for n in range(11, 31)]  # newest at the bottom


@pytest.mark.spec("REQ-010-4")
@pytest.mark.parametrize("lang", ["en", "uz", "ru"])
def test_tme_post_merges_into_govuz_notice(lang):
    link = f"https://gov.uz/{lang}/migration/news/view/231352"
    web = MockWeb(
        {
            GOVUZ_LIST: govuz_list_html("229236"),
            TME_LIST: tme_html(("900", "Read more", link), ("901", "Only on Telegram", None)),
        }
    )
    listing = list_live(Fetcher(web.client(), sleep=lambda _: None))
    ids = [(i.notice_id, i.source_url) for i in listing.items]
    assert ids == [
        ("govuz:229236", "https://gov.uz/en/migration/news/view/229236"),
        ("govuz:231352", VIEW),  # body from the /en/ page
        ("tme:901", "https://t.me/uzmigration/901"),
    ]
    tme_item = listing.items[2]
    assert tme_item.tme_post is not None
    assert tme_item.tme_post.page.body_text == "Only on Telegram"
    assert tme_item.tme_post.page.published_on == dt.date(2026, 10, 8)


def test_list_failure_is_recorded_and_run_continues():
    web = MockWeb({GOVUZ_LIST: 503, TME_LIST: "timeout"})
    listing = list_live(Fetcher(web.client(), sleep=lambda _: None))
    assert listing.items == []
    assert listing.list_failures == ["govuz", "tme"]


@pytest.mark.spec("REQ-010-3")
def test_fetcher_refuses_attachment_links():
    web = MockWeb()
    fetcher = Fetcher(web.client(), sleep=lambda _: None)
    with pytest.raises(FetchError):
        fetcher.get("https://api-portal.gov.uz/uploads/130/2026/10/08/x_media_.pdf")
    assert web.requests == []


# --- fixtures ------------------------------------------------------------------------------


@pytest.mark.spec("REQ-010-5")
def test_fixture_values_come_from_meta(tmp_path):
    fixture = load_fixture(REAL / "231352", "snapshot")
    assert fixture.notice_id == "govuz:231352"
    assert fixture.source_url == VIEW
    assert fixture.fetched_at == FIXTURE_FETCHED_AT
    assert fixture.published_on == dt.date(2026, 10, 8)


@pytest.mark.spec("REQ-010-6")
def test_fixture_kind_mismatch(tmp_path):
    with pytest.raises(FixtureError) as err:
        load_fixture(REAL / "231352", "demo_fixture")
    assert err.value.code == "fixture_kind_mismatch"
    demo = tmp_path / "notices" / "demo" / "fake"
    shutil.copytree(REAL / "231352", demo)
    (demo / "meta.json").write_text(json.dumps({**_meta(), "id": "demo:fake"}), encoding="utf-8")
    assert load_fixture(demo, "demo_fixture").notice_id == "demo:fake"
    with pytest.raises(FixtureError) as err:
        load_fixture(demo, "snapshot")
    assert err.value.code == "fixture_kind_mismatch"


def _meta():
    return json.loads((REAL / "231352" / "meta.json").read_text(encoding="utf-8"))


@pytest.mark.spec("REQ-010-5")
def test_fixture_path_must_stay_inside_root(tmp_path):
    copy_real_fixture(tmp_path, "231352")
    root = tmp_path / "notices" / "real"
    assert resolve_fixture_dir(tmp_path, "snapshot", "231352") == (root / "231352").resolve()
    outside = tmp_path / "outside"
    outside.mkdir()
    bad = ["../outside", "..", str(outside), "missing", "231352/../../outside", "."]
    for path in bad:
        with pytest.raises(FixtureError):
            resolve_fixture_dir(tmp_path, "snapshot", path)
    # demo mode only reads under notices/demo
    with pytest.raises(FixtureError):
        resolve_fixture_dir(tmp_path, "demo_fixture", "231352")
    link = root / "escape"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    with pytest.raises(FixtureError):
        resolve_fixture_dir(tmp_path, "snapshot", "escape")


# --- DT-010-28~32 --------------------------------------------------------------------------


class World:
    """One SQLite DB, a mock web and a fake LLM answering 231352 correctly."""

    def __init__(self, tmp_path: Path) -> None:
        self.engine = make_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
        self.web = MockWeb({GOVUZ_LIST: govuz_list_html("231352"), TME_LIST: tme_html()})
        self.clock = FixedRealClock(T0)
        self.llm = FakeLlm(*[recorded("231352")] * 10)
        self.fixtures = tmp_path / "fixtures"
        copy_real_fixture(self.fixtures, "231352")

    def deps(self) -> PipelineDeps:
        return PipelineDeps(
            real_clock=self.clock,
            llm_factory=lambda: self.llm,
            http_client_factory=self.web.client,
            fixtures_dir=self.fixtures,
            sleep=lambda _: None,
        )

    def run(self, mode="live", path=None, llm="live"):
        request = PipelineRunRequest(mode=mode, path=path, llm=llm)
        return run_pipeline(self.engine, request, self.deps(), run_id=f"run-{mode}")

    def notice(self):
        with Session(self.engine) as session:
            return NoticeStore(session).get_notice("govuz:231352")

    def versions(self):
        with Session(self.engine) as session:
            return NoticeStore(session).versions("govuz:231352")

    def snapshots(self):
        with Session(self.engine) as session:
            return list(session.exec(select(NoticeSnapshotRow)))


def _as_utc(value):
    return value.replace(tzinfo=dt.UTC) if value and value.tzinfo is None else value


def _setup(world: World, case: str) -> None:
    if case in ("DT-010-29", "DT-010-30"):
        world.web.pages[VIEW] = page_html("231352")
        world.run()  # first live run stores snapshot + version 1
        if case == "DT-010-29":
            world.web.pages[VIEW] = "timeout"
            world.run()  # previous run fell back to the snapshot
        world.clock.set(T0 + dt.timedelta(hours=4))
    if case == "DT-010-29":
        world.web.pages[VIEW] = page_html("231352")
    if case == "DT-010-28":
        world.web.pages[VIEW] = page_html("231352")
    if case in ("DT-010-30", "DT-010-31"):
        world.web.pages[VIEW] = "timeout"


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(c, id=c, marks=pytest.mark.spec(c))
        for c in ("DT-010-28", "DT-010-29", "DT-010-30", "DT-010-31")
    ],
)
def test_collect_fallback(tmp_path, case):
    world = World(tmp_path)
    _setup(world, case)
    calls_before = len(world.llm.extract_inputs)
    report = world.run()
    outcome = next(o for o in report.outcomes if o.notice_id == "govuz:231352")
    notice = world.notice()
    llm_calls = len(world.llm.extract_inputs) - calls_before

    if case == "DT-010-28":
        assert outcome.status == "new_version" and outcome.version == 1
        assert (notice.source_kind, notice.snapshot_at) == ("live", None)
        assert len(world.snapshots()) == 1
        assert _as_utc(world.snapshots()[0].fetched_at) == T0  # RealClock
        assert llm_calls == 1
    elif case == "DT-010-29":
        assert outcome.status == "unchanged"
        assert (notice.source_kind, notice.snapshot_at) == ("live", None)  # back to live
        assert _as_utc(notice.last_seen_at) == T0 + dt.timedelta(hours=4)
        assert len(world.versions()) == 1 and len(world.snapshots()) == 1
        assert llm_calls == 0
    elif case == "DT-010-30":
        assert outcome.status == "fallback_snapshot"
        assert notice.source_kind == "snapshot"
        assert _as_utc(notice.snapshot_at) == T0  # the snapshot's fetched_at
        assert notice.current_version == 1 and len(world.versions()) == 1
        assert llm_calls == 0
    else:  # DT-010-31
        assert outcome.status == "fetch_failed"
        assert outcome.reason_codes == ["fetch_failed"]
        assert notice is None
        assert llm_calls == 0


@pytest.mark.spec("DT-010-30")
def test_fallback_extracts_only_when_hash_has_no_version(tmp_path):
    world = World(tmp_path)
    page = parse_govuz_page(page_html("231352"))
    with NoticeStore.scope(world.engine) as store:  # a snapshot left without a version
        create_notice_tables(world.engine)
        store.upsert_notice(
            "govuz:231352",
            source_url=VIEW,
            source_kind="live",
            snapshot_at=None,
            last_seen_at=T0,
        )
        store.add_snapshot(
            NoticeSnapshotRow(
                notice_id="govuz:231352",
                content_hash=page.content_hash,
                raw_html="<html/>",
                body_text=page.body_text,
                html_title=page.html_title,
                published_on=page.published_on,
                source_kind="live",
                source_url=VIEW,
                fetched_at=T0,
            )
        )
    world.web.pages[VIEW] = "timeout"
    report = world.run()
    assert report.outcomes[0].status == "fallback_snapshot"
    assert report.outcomes[0].verification == "passed"
    assert len(world.llm.extract_inputs) == 1
    assert world.notice().current_version == 1
    report = world.run()  # now the hash has a version: no second extraction
    assert len(world.llm.extract_inputs) == 1 and len(world.versions()) == 1


@pytest.mark.spec("DT-010-21")
def test_llm_failure_twice_is_extract_failed(tmp_path):
    world = World(tmp_path)
    world.web.pages[VIEW] = page_html("231352")
    world.llm.answers = [LlmError("down"), LlmError("down")]
    report = world.run()
    assert report.outcomes[0].verification == "extract_failed"
    assert len(world.llm.extract_inputs) == 2  # one retry (REQ-010-9)
    assert world.notice().current_version is None


@pytest.mark.spec("DT-010-32")
@pytest.mark.parametrize("mode", ["snapshot", "demo_fixture"])
def test_fixture_modes_store_snapshot(tmp_path, mode):
    world = World(tmp_path)
    path = "231352"
    if mode == "demo_fixture":
        demo = world.fixtures / "notices" / "demo" / "switch"
        shutil.copytree(world.fixtures / "notices" / "real" / "231352", demo)
        (demo / "meta.json").write_text(
            json.dumps({**_meta(), "id": "demo:switch"}), encoding="utf-8"
        )
        path = "switch"
    notice_id = "govuz:231352" if mode == "snapshot" else "demo:switch"
    first = world.run(mode=mode, path=path, llm="recorded")
    second = world.run(mode=mode, path=path, llm="recorded")
    assert [o.status for o in first.outcomes] == ["new_version"]
    assert [o.status for o in second.outcomes] == ["unchanged"]  # same hash rule
    assert world.web.requests == [] and world.llm.extract_inputs == []  # no network, no LLM
    with Session(world.engine) as session:
        store = NoticeStore(session)
        notice = store.get_notice(notice_id)
        snapshot = store.latest_snapshot(notice_id)
        assert notice.source_kind == mode
        if mode == "snapshot":
            assert _as_utc(notice.snapshot_at) == FIXTURE_FETCHED_AT
        else:
            assert notice.snapshot_at is None
        assert _as_utc(snapshot.fetched_at) == FIXTURE_FETCHED_AT  # meta.json, unchanged
        assert snapshot.published_on == dt.date(2026, 10, 8)
        rules = store.rules_input(notice_id)
        assert rules is not None and rules.source_kind == mode


@pytest.mark.spec("REQ-010-6")
def test_pipeline_rejects_kind_mismatch_and_continues(tmp_path):
    world = World(tmp_path)
    demo = world.fixtures / "notices" / "demo" / "realid"
    shutil.copytree(world.fixtures / "notices" / "real" / "231352", demo)  # id govuz:...
    report = world.run(mode="demo_fixture", path="realid", llm="recorded")
    assert [(o.status, o.reason_codes) for o in report.outcomes] == [
        ("fixture_kind_mismatch", ["fixture_kind_mismatch"])
    ]
    assert world.notice() is None


# --- r1 review regressions -------------------------------------------------------------------


@pytest.mark.spec("REQ-010-5")
@pytest.mark.parametrize(
    "change",
    [
        {"source_url": None},
        {"source_url": ""},
        {"source_url": "   "},
        {"fetched_at": None},
        {"fetched_at": ""},
        {"fetched_at": 20261213},
        {"published_on": ""},
        {"published_on": 5},
    ],
)
def test_fixture_meta_must_have_text_values(tmp_path, change):
    """r1 [S3]: null or blank meta values are refused, not turned into "None"."""
    directory = copy_real_fixture(tmp_path, "231352", **change)
    with pytest.raises(FixtureError) as err:
        load_fixture(directory, "snapshot")
    assert err.value.code == "fixture_invalid"


@pytest.mark.spec("REQ-010-3")
def test_redirect_to_attachment_is_refused():
    """r1 [S3]: redirects are checked before they are followed."""
    import httpx

    pdf = "https://api-portal.gov.uz/uploads/130/2026/10/08/list_media_.pdf"
    requested: list[str] = []

    def handler(request):
        requested.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": pdf})
        return httpx.Response(200, text="pdf bytes")

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda _: None)
    with pytest.raises(FetchError) as err:
        fetcher.get("https://gov.uz/start")
    assert err.value.reason == "attachment_refused"
    assert requested == ["https://gov.uz/start"]


def test_redirects_are_followed_and_limited():
    import httpx

    def handler(request):
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "/en/migration/news/view/1"})
        if request.url.path == "/loop":
            return httpx.Response(302, headers={"location": "/loop"})
        return httpx.Response(200, text="ok")

    fetcher = Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), sleep=lambda _: None)
    assert fetcher.get("https://gov.uz/old") == "ok"
    assert fetcher.requested[-1] == "https://gov.uz/en/migration/news/view/1"
    with pytest.raises(FetchError) as err:
        fetcher.get("https://gov.uz/loop")
    assert err.value.reason == "too_many_redirects"


def test_fetcher_closes_only_its_own_client():
    """r1 [S2]: a client created by the fetcher is closed; an injected one is left open."""
    import httpx

    own = Fetcher(sleep=lambda _: None)
    own.close()
    assert own._client.is_closed
    injected = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    Fetcher(injected).close()
    assert not injected.is_closed
    injected.close()
