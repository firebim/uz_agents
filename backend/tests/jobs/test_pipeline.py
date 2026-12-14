"""``pipeline`` job end to end (010 AC-010-3·4·5, REQ-010-8·10·11·12·18·19·22).

Network is ``httpx.MockTransport`` and the LLM is a scripted fake: nothing leaves the
machine.
"""

from __future__ import annotations

import datetime as dt
import json
import logging

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from app.api import notices as notices_api
from app.api.profile_store import CurrentUser, get_current_user
from app.core.clock import FixedBusinessClock, FixedRealClock
from app.core.db import make_engine
from app.core.locks import run_job_cli
from app.core.logging import uninstall_log_masking
from app.ingest.store import NoticeStore
from app.jobs.pipeline import (
    PipelineDeps,
    PipelineInputError,
    main,
    make_pipeline_job,
    run_pipeline,
)
from app.llm.client import QwenClient
from app.schemas.notice import NoticeForRules, PipelineRunRequest
from tests.ingest.factories import (
    GOVUZ_LIST,
    TME_LIST,
    FakeLlm,
    MockWeb,
    copy_real_fixture,
    govuz_list_html,
    page_html,
    recorded,
    tme_html,
)

ID = "govuz:231352"
VIEW = "https://gov.uz/en/migration/news/view/231352"
T0 = dt.datetime(2026, 10, 9, 3, 0, tzinfo=dt.UTC)
D = dt.date.fromisoformat
WINDOW_18 = "contact the Migration Agency branch in your area of residence by 18 October"
WINDOW_25 = "contact the Migration Agency branch in your area of residence by 25 October"


def answer(window: str = WINDOW_18) -> dict:
    return {**recorded("231352"), "window_quote": window}


def changed_page(old: str, new: str) -> str:
    html = page_html("231352")
    assert old in html
    return html.replace(old, new)


class World:
    def __init__(self, tmp_path) -> None:
        self.engine = make_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
        self.web = MockWeb(
            {GOVUZ_LIST: govuz_list_html("231352"), TME_LIST: tme_html(), VIEW: page_html("231352")}
        )
        self.clock = FixedRealClock(T0)
        self.llm = FakeLlm()
        self.fixtures = tmp_path / "fixtures"

    def deps(self, **kw) -> PipelineDeps:
        return PipelineDeps(
            real_clock=self.clock,
            llm_factory=lambda: self.llm,
            http_client_factory=self.web.client,
            fixtures_dir=self.fixtures,
            sleep=lambda _: None,
            **kw,
        )

    def run(self, request: PipelineRunRequest | None = None, **kw):
        self.clock.set(self.clock.now() + dt.timedelta(hours=4))
        return run_pipeline(
            self.engine, request or PipelineRunRequest(), self.deps(**kw), run_id="run"
        )

    def cli(self) -> int:
        self.clock.set(self.clock.now() + dt.timedelta(hours=4))
        return run_job_cli(
            "pipeline",
            make_pipeline_job(self.deps()),
            engine=self.engine,
            business_clock=FixedBusinessClock(D("2026-10-09"), "system"),
            real_clock=self.clock,
        )

    def store(self):
        return NoticeStore.scope(self.engine)

    def api(self) -> TestClient:
        app = FastAPI()
        app.include_router(notices_api.router)
        app.dependency_overrides[notices_api.get_notice_reader] = lambda: (
            notices_api.SqlNoticeReader(self.engine)
        )
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(1, "en")
        return TestClient(app)

    def first_version(self) -> None:
        self.llm.answers = [answer()]
        report = self.run()
        assert report.outcomes[0].verification == "passed"


@pytest.mark.spec("AC-010-3")
@pytest.mark.spec("REQ-010-19")
def test_fabricated_date_held(tmp_path):
    world = World(tmp_path)
    world.first_version()
    world.web.pages[VIEW] = changed_page("Share this with your friends", "Tell your friends")
    world.llm.answers = [answer(WINDOW_25)]  # not in the body
    report = world.run()
    assert [(o.version, o.verification) for o in report.outcomes] == [(2, "held")]
    with world.store() as store:
        v2 = store.get_version(ID, 2)
        assert v2.verification == "held" and v2.rules_input is None
        assert [(i["target"], i["code"]) for i in v2.issues] == [("window", "quote_not_found")]
        notice = store.get_notice(ID)
        assert (notice.current_version, notice.latest_version) == (1, 2)
        assert [e.kind for e in store.events(ID)] == ["notice_verified"]  # none for v2
        rules = store.rules_input(ID)
        assert rules.version == 1 and rules.deadline == D("2026-10-18")
    assert [n.version for n in report.rules_inputs] == [1]
    body = world.api().get(f"/notices/{ID}").json()
    assert body["deadline"] == "2026-10-18"


@pytest.mark.spec("AC-010-4")
def test_fetch_fail_uses_snapshot_then_recovers(tmp_path):
    world = World(tmp_path)
    world.first_version()
    with world.store() as store:
        fetched_at = store.latest_snapshot(ID).fetched_at
    world.web.pages[VIEW] = "timeout"
    calls = len(world.llm.extract_inputs)
    assert world.cli() == 0
    with world.store() as store:
        notice = store.get_notice(ID)
        assert notice.source_kind == "snapshot"
        assert notice.snapshot_at == fetched_at
        rules = store.rules_input(ID)
        assert rules.source_kind == "snapshot"
        assert rules.snapshot_at == fetched_at.replace(tzinfo=dt.UTC)
    assert len(world.llm.extract_inputs) == calls  # no LLM
    detail = world.api().get(f"/notices/{ID}").json()
    assert detail["source_kind"] == "snapshot" and detail["snapshot_at"] is not None

    world.web.pages[VIEW] = page_html("231352")  # recovered, same body
    assert world.cli() == 0
    with world.store() as store:
        notice = store.get_notice(ID)
        assert (notice.source_kind, notice.snapshot_at) == ("live", None)
        assert len(store.versions(ID)) == 1
    assert len(world.llm.extract_inputs) == calls


@pytest.mark.spec("AC-010-5")
@pytest.mark.spec("REQ-010-18")
def test_deadline_changed_once(tmp_path):
    world = World(tmp_path)
    world.first_version()
    world.web.pages[VIEW] = changed_page("by 18 October", "by 25 October")
    world.llm.answers = [answer(WINDOW_25)]
    first = world.run()
    second = world.run()
    assert [(o.version, o.verification, o.became_current) for o in first.outcomes] == [
        (2, "passed", True)
    ]
    assert [o.status for o in second.outcomes] == ["unchanged"]
    assert len(world.llm.extract_inputs) == 2  # v1 and v2 only
    with world.store() as store:
        assert store.rules_input(ID).deadline == D("2026-10-25")
        assert store.get_notice(ID).current_version == 2
        events = [(e.version, e.kind, e.old_deadline, e.new_deadline) for e in store.events(ID)]
        assert events == [
            (1, "notice_verified", None, D("2026-10-18")),
            (2, "deadline_changed", D("2026-10-18"), D("2026-10-25")),
        ]


@pytest.mark.spec("REQ-010-8")
@pytest.mark.spec("REQ-010-10")
def test_same_hash_and_cache_skip_llm(tmp_path):
    world = World(tmp_path)
    world.first_version()
    world.run()  # same hash: no LLM, no version
    assert len(world.llm.extract_inputs) == 1
    world.web.pages[VIEW] = changed_page("Share this with your friends", "Tell your friends")
    world.llm.answers = [answer()]
    world.run()  # v2, LLM
    world.web.pages[VIEW] = page_html("231352")
    report = world.run()  # back to v1's text: v3 from the cache
    assert len(world.llm.extract_inputs) == 2
    assert [(o.version, o.extraction_source) for o in report.outcomes] == [(3, "cache")]
    with world.store() as store:
        sources = [r.extraction_source for r in store.runs(ID)]
        assert sources == ["llm", "llm", "cache"]


@pytest.mark.spec("REQ-010-12")
@pytest.mark.spec("DT-010-20")
def test_too_long_body_not_sent(tmp_path):
    world = World(tmp_path)
    world.web.pages[VIEW] = changed_page("Share this with your friends", "x " * 12_000)
    report = world.run()
    assert [(o.verification, o.reason_codes) for o in report.outcomes] == [("held", ["too_long"])]
    assert world.llm.extract_inputs == []


@pytest.mark.spec("REQ-010-22")
def test_run_record_has_no_key(tmp_path, caplog):
    secret = "sk-test-secret-value-123"
    base_url = "http://qwen.internal.test/v1"

    def server(request: httpx.Request) -> httpx.Response:
        content = json.dumps(answer())
        return httpx.Response(
            200,
            json={
                "id": "x",
                "object": "chat.completion",
                "created": 0,
                "model": "qwen-test",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    world = World(tmp_path)
    world.llm = QwenClient(  # type: ignore[assignment]
        base_url=base_url,
        api_key=secret,
        model="qwen-test",
        http_client=httpx.Client(transport=httpx.MockTransport(server)),
    )
    caplog.set_level(logging.DEBUG)
    world.run()
    with world.store() as store:
        (run,) = store.runs(ID)
        assert (run.model, run.prompt_version, run.extraction_source) == (
            "qwen-test",
            "extract-v1",
            "llm",
        )
        assert run.run_id == "run"
    with world.engine.connect() as conn:
        tables = [
            "notices",
            "notice_snapshots",
            "notice_versions",
            "extraction_runs",
            "extraction_cache",
            "notice_events",
            "notice_summaries",
        ]
        dump = " ".join(
            str(row) for t in tables for row in conn.execute(text(f"SELECT * FROM {t}"))
        )
    assert secret not in dump and base_url not in dump and "Authorization" not in dump
    assert secret not in caplog.text


@pytest.mark.spec("REQ-010-21")
def test_summaries_made_when_version_becomes_current(tmp_path):
    world = World(tmp_path)
    world.llm.summaries = {"en": "Switch to the service sector", "uz": "Сектор"}
    world.first_version()
    with world.store() as store:
        assert store.notice_title(ID, "en") == "Switch to the service sector"
        assert store.notice_title(ID, "uz") == "ATTENTION: CANDIDATES IN KOREA’S SPAS DATABASE!"
    assert world.api().get(f"/notices/{ID}").json()["title"] == "Switch to the service sector"


def test_hooks_get_current_notices(tmp_path):
    """evaluate (020) then notify (030) run after store, with the run's business date."""
    world = World(tmp_path)
    world.llm.answers = [answer()]
    seen: list = []

    def evaluate(notices, business):
        assert all(isinstance(n, NoticeForRules) for n in notices)
        seen.append(("evaluate", [n.id for n in notices], business.today))

    def notify(report, business):
        seen.append(("notify", report.run_id == "", business.today))

    code = run_job_cli(
        "pipeline",
        make_pipeline_job(world.deps(evaluate=evaluate, notify=notify)),
        engine=world.engine,
        business_clock=FixedBusinessClock(D("2026-10-09"), "system"),
        real_clock=world.clock,
    )
    assert code == 0
    assert seen == [("evaluate", [ID], D("2026-10-09")), ("notify", False, D("2026-10-09"))]


# --- CLI ---------------------------------------------------------------------------------

ENV = {
    "DATABASE_URL": "sqlite://",
    "TELEGRAM_BOT_TOKEN": "1234567890:TEST-bot-token-not-a-real-one",
    "LLM_BASE_URL": "http://llm.test",
    "LLM_API_KEY": "test-llm-key-value",
    "LLM_MODEL": "qwen-test",
    "APP_ENV": "development",
    "MINIAPP_URL": "https://app.example.pages.dev",
}


@pytest.fixture
def cli_world(tmp_path):
    world = World(tmp_path)
    copy_real_fixture(world.fixtures, "231352")
    yield world
    uninstall_log_masking()


@pytest.mark.spec("REQ-010-11")
@pytest.mark.parametrize(
    "argv",
    [
        ["--mode", "live", "--llm", "recorded"],
        ["--llm", "recorded"],
        ["--mode", "snapshot", "--llm", "recorded"],  # --path missing
        ["--mode", "snapshot", "--path", "../../backend"],
        ["--mode", "snapshot", "--path", "missing"],
        ["--mode", "demo_fixture", "--path", "231352"],  # not under notices/demo
        ["--mode", "bogus"],
    ],
)
def test_cli_rejects_bad_arguments(cli_world, argv):
    code = main(argv, environ=ENV, engine=cli_world.engine, deps=cli_world.deps())
    assert code == 2
    assert cli_world.web.requests == []


@pytest.mark.spec("REQ-010-11")
def test_cli_snapshot_recorded(cli_world):
    argv = ["--mode", "snapshot", "--path", "231352", "--llm", "recorded"]
    assert main(argv, environ=ENV, engine=cli_world.engine, deps=cli_world.deps()) == 0
    with cli_world.store() as store:
        assert store.rules_input(ID).deadline == D("2026-10-18")
    assert cli_world.web.requests == [] and cli_world.llm.extract_inputs == []


@pytest.mark.spec("REQ-000-17")
def test_cli_skips_in_demo_mode_without_allow_demo(cli_world):
    env = {**ENV, "CLOCK_TODAY": "2027-07-04"}
    argv = ["--mode", "snapshot", "--path", "231352", "--llm", "recorded"]
    assert main(argv, environ=env, engine=cli_world.engine, deps=cli_world.deps()) == 0
    with Session(cli_world.engine) as session:
        assert not cli_world.engine.dialect.has_table(session.connection(), "notices")
    assert (
        main([*argv, "--allow-demo"], environ=env, engine=cli_world.engine, deps=cli_world.deps())
        == 0
    )
    with cli_world.store() as store:
        assert store.get_notice(ID) is not None


def test_run_pipeline_rejects_bad_request(tmp_path):
    world = World(tmp_path)
    with pytest.raises(PipelineInputError):
        world.run(PipelineRunRequest(mode="snapshot", path="nope", llm="recorded"))


# --- r1 review regressions -------------------------------------------------------------------


def info_answer() -> dict:
    return {
        "is_opportunity": False,
        "window_quote": None,
        "deadline_may_change_quote": None,
        "submit_where_quote": None,
        "conditions": [],
        "documents": [],
    }


def page_without_date() -> str:
    html = page_html("231352").replace("2026-10-08 21:25:00", "")  # no published date
    return html.replace("Share this with your friends", "Tell your friends")


@pytest.mark.spec("DT-010-22")
@pytest.mark.spec("REQ-010-18")
def test_info_without_published_on_becomes_current(tmp_path):
    """r1 [R3]: a passed ``info`` version is current even when it is not handed to 020."""
    world = World(tmp_path)
    world.first_version()  # v1 opportunity, deadline 2026-10-18
    world.web.pages[VIEW] = page_without_date()
    world.llm.answers = [info_answer()]
    world.llm.summaries = {"en": "Notice about the service sector"}
    report = world.run()
    assert [(o.version, o.kind, o.verification, o.became_current) for o in report.outcomes] == [
        (2, "info", "passed", True)
    ]
    with world.store() as store:
        assert store.get_notice(ID).current_version == 2
        assert store.latest_snapshot(ID).published_on is None
        assert store.get_version(ID, 2).rules_input is None
        assert store.rules_input(ID) is None  # not handed to 020 (010 §3.3)
        events = [(e.version, e.kind, e.old_deadline, e.new_deadline) for e in store.events(ID)]
        assert events[-1] == (2, "deadline_changed", D("2026-10-18"), None)
        assert store.notice_title(ID, "en") == "Notice about the service sector"
    assert report.rules_inputs == []  # the old opportunity is no longer current
    assert world.api().get(f"/notices/{ID}").status_code == 404


@pytest.mark.spec("DT-010-22")
def test_new_info_notice_without_published_on(tmp_path):
    world = World(tmp_path)
    world.web.pages[VIEW] = page_without_date()
    world.llm.answers = [info_answer()]
    world.run()
    with world.store() as store:
        notice = store.get_notice(ID)
        assert (notice.current_version, notice.latest_version) == (1, 1)
        assert [(e.kind, e.new_deadline) for e in store.events(ID)] == [("notice_verified", None)]
        assert store.list_rules_inputs() == []


def test_one_failing_notice_does_not_undo_the_others(tmp_path, monkeypatch):
    """r1 [S2]: notices are committed one by one; an unexpected error fails the job."""
    from app.jobs import pipeline as pipeline_module

    world = World(tmp_path)
    other = "https://gov.uz/en/migration/news/view/229236"
    world.web.pages[GOVUZ_LIST] = govuz_list_html("229236", "231352")
    world.web.pages[other] = page_html("229236")
    world.llm.answers = [recorded("229236"), answer()]
    original = pipeline_module.verify_version

    def broken(**kw):
        if kw["notice_id"] == ID:
            raise RuntimeError("boom")
        return original(**kw)

    monkeypatch.setattr(pipeline_module, "verify_version", broken)
    with pytest.raises(pipeline_module.PipelineNoticeError) as err:
        world.run()
    assert err.value.notice_ids == [ID]
    with world.store() as store:
        assert store.get_notice("govuz:229236").current_version == 1
        notice = store.get_notice(ID)
        # The snapshot was committed before the LLM call; the version was rolled back and is
        # made on the next run (DT-010-30 recovery).
        assert notice is not None and notice.current_version is None
        assert store.versions(ID) == []
    monkeypatch.setattr(pipeline_module, "verify_version", original)
    world.llm.answers = [answer()]
    world.run()
    with world.store() as store:
        assert store.get_notice(ID).current_version == 1


def test_no_transaction_open_during_llm_calls(tmp_path, monkeypatch):
    """r1 [S2]: the session is committed before extraction and summary calls."""
    sessions: list[Session] = []
    original_init = NoticeStore.__init__

    def init(self, session):
        sessions.append(session)
        original_init(self, session)

    monkeypatch.setattr(NoticeStore, "__init__", init)
    seen: list[bool] = []

    class Spy(FakeLlm):
        def extract(self, body_text):
            seen.append(any(s.in_transaction() for s in sessions))
            return super().extract(body_text)

        def summarize(self, body_text, lang):
            seen.append(any(s.in_transaction() for s in sessions))
            return super().summarize(body_text, lang)

    world = World(tmp_path)
    world.llm = Spy(answer(), summaries={"en": "Switch to the service sector"})
    world.run()
    assert seen == [False] * 5  # one extraction, four summaries


@pytest.mark.spec("REQ-010-11")
def test_cli_live_with_path_is_rejected(cli_world):
    code = main(
        ["--mode", "live", "--path", "231352"],
        environ=ENV,
        engine=cli_world.engine,
        deps=cli_world.deps(),
    )
    assert code == 2


@pytest.mark.spec("REQ-010-10")
def test_broken_cache_entry_is_replaced(tmp_path):
    """r1 [S4]: a cache row that no longer validates is overwritten by the new answer."""
    from app.ingest.body_text import parse_govuz_page

    world = World(tmp_path)
    chash = parse_govuz_page(page_html("231352")).content_hash
    from app.ingest.store import create_notice_tables
    from app.llm.prompts import PROMPT_VERSION

    create_notice_tables(world.engine)
    with world.store() as store:
        store.put_cached_extraction(chash, PROMPT_VERSION, "qwen-test", {"broken": True})
    world.llm.answers = [answer()]
    report = world.run()
    assert report.outcomes[0].extraction_source == "llm"
    with world.store() as store:
        cached = store.get_cached_extraction(chash, PROMPT_VERSION, "qwen-test")
        assert cached is not None and cached["window_quote"] == WINDOW_18
