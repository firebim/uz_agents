"""``job_runs`` lifecycle (050 REQ-050-12, DT-050-16~19) through the API and the CLI."""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import pytest
from sqlmodel import Session, select

from app.core.clock import BusinessDate, FixedRealClock
from app.core.db import write_clock_date
from app.core.locks import JobContext, try_acquire_job_lock
from app.core.logging import uninstall_log_masking
from app.jobs import __main__ as jobs_cli
from app.jobs.job_runs import (
    ABANDONED_CODE,
    JobRunRow,
    JobSummary,
    create_job_run_tables,
    tracked,
)
from tests.admin.fixture_dirs import demo_fixtures
from tests.admin.world import REAL_NOW, D, World
from tests.notify.fakes import ENV, bot_api

DEMO_BODY = {"mode": "demo_fixture", "path": "v1", "llm": "recorded"}


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


def _rows(engine, job: str | None = None) -> list[JobRunRow]:
    with Session(engine) as session:
        stmt = select(JobRunRow).order_by(JobRunRow.started_at, JobRunRow.run_id)
        if job is not None:
            stmt = stmt.where(JobRunRow.job == job)
        return list(session.exec(stmt))


@pytest.fixture
def world(tmp_path: Path):
    w = World(tmp_path, fixtures_dir=demo_fixtures(tmp_path / "fixtures"))
    w.allow_dm(D)
    w.set_clock("2027-07-04")
    yield w
    w.close()


@pytest.mark.spec("REQ-050-12")
def test_run_row_lifecycle(world: World) -> None:
    world.put_profile(D)
    # 1. A run that holds the lock leaves one finished row with its summary.
    run = world.run_job("pipeline", DEMO_BODY)
    [row] = _rows(world.engine)
    assert (row.run_id, row.job, row.trigger, row.status) == (
        run["run_id"],
        "pipeline",
        "api",
        "succeeded",
    )
    assert (row.business_date, row.clock_source) == (dt.date(2027, 7, 4), "admin")
    assert row.started_at == row.finished_at == REAL_NOW
    assert row.request == {"mode": "demo_fixture", "path": "v1", "llm": "recorded"}
    assert row.notices == [
        {
            "notice_id": "demo:welding-2027",
            "version": 1,
            "verification": "passed",
            "new_version": True,
        }
    ]
    assert row.notify_report["sent"] == 1 and row.error_code is None

    # 2. Same input again: no new version (REQ-000-18), the notice is still listed.
    again = world.run_job("pipeline", DEMO_BODY)
    assert again["notices"] == [
        {
            "notice_id": "demo:welding-2027",
            "version": 1,
            "verification": "passed",
            "new_version": False,
        }
    ]
    assert again["notify_report"]["sent"] == 0

    # 3. A crashed run left a ``running`` row: shown as abandoned, closed by the next run.
    with Session(world.engine) as session:
        session.add(
            JobRunRow(
                run_id="dead",
                job="pipeline",
                trigger="cli",
                business_date=dt.date(2027, 7, 4),
                clock_source="admin",
                started_at=REAL_NOW - dt.timedelta(hours=1),
                status="running",
            )
        )
        session.add(
            JobRunRow(
                run_id="dead-remind",
                job="remind",
                trigger="cli",
                business_date=dt.date(2027, 7, 4),
                clock_source="admin",
                started_at=REAL_NOW - dt.timedelta(minutes=5),
                status="running",
            )
        )
        session.commit()
    assert world.run("dead")["display_status"] == "abandoned"  # DT-050-17
    assert world.run("dead-remind")["display_status"] == "running"  # DT-050-16
    world.run_job("pipeline", DEMO_BODY)
    dead = world.run("dead")
    assert (dead["status"], dead["error_code"], dead["finished_at"]) == (
        "failed",
        ABANDONED_CODE,
        REAL_NOW.isoformat().replace("+00:00", "Z"),
    )
    assert world.run("dead-remind")["status"] == "running"  # another job: not touched
    world.run_job("remind")
    assert world.run("dead-remind")["error_code"] == ABANDONED_CODE
    for job in ("pipeline", "remind"):
        assert [r.status for r in _rows(world.engine, job)].count("running") == 0

    # 4. A lock that is taken: 409 and no row.
    count = len(_rows(world.engine))
    lock = try_acquire_job_lock(world.engine, "pipeline")
    try:
        resp = world.client.post("/admin/jobs/pipeline", json=DEMO_BODY, headers=world.admin())
    finally:
        assert lock is not None
        lock.release()
    assert resp.status_code == 409 and len(_rows(world.engine)) == count


@pytest.mark.spec("REQ-050-12")
def test_failed_run_keeps_class_name_only(tmp_path: Path) -> None:
    from app.core.db import make_engine

    engine = make_engine(f"sqlite:///{(tmp_path / 'f.db').as_posix()}")
    create_job_run_tables(engine)

    def body(_ctx: JobContext, summary: JobSummary) -> None:
        summary.issues = ["fetch_failed"]
        raise ValueError("secret detail 1234567890:TOKEN")

    lock = try_acquire_job_lock(engine, "remind")
    assert lock is not None
    ctx = JobContext(
        run_id="r1",
        job="remind",
        trigger="api",
        business=BusinessDate(dt.date(2027, 7, 7), "admin"),
        real_clock=FixedRealClock(REAL_NOW),
        engine=engine,
        lock=lock,
    )
    try:
        with pytest.raises(ValueError):
            tracked(body)(ctx)
    finally:
        lock.release()
    [row] = _rows(engine)
    assert (row.status, row.error_code, row.issues) == ("failed", "ValueError", ["fetch_failed"])
    assert "secret" not in str(row.model_dump())


@pytest.mark.spec("REQ-050-12")
def test_cli_rows_and_demo_skip(tmp_path: Path) -> None:
    from app.core.db import make_engine

    fixtures = demo_fixtures(tmp_path / "fixtures")
    db = f"sqlite:///{(tmp_path / 'cli.db').as_posix()}"
    engine = make_engine(db)
    env = {**ENV, "DATABASE_URL": db}
    clock = FixedRealClock(REAL_NOW)
    overrides = {"fixtures_dir": fixtures, "bot_api": bot_api_for(clock)}
    argv = ["--mode", "demo_fixture", "--path", "v1", "--llm", "recorded"]

    def cli(*extra: str) -> int:
        return jobs_cli.run_job(
            "pipeline",
            [*argv, *extra],
            environ=env,
            engine=engine,
            real_clock=clock,
            wiring_overrides=overrides,
        )

    assert cli() == 0  # system clock: runs
    [row] = _rows(engine)
    assert (row.trigger, row.status, row.clock_source) == ("cli", "succeeded", "system")
    assert row.request == {"mode": "demo_fixture", "path": "v1", "llm": "recorded"}

    with Session(engine) as session:  # demo_mode on
        write_clock_date(session, dt.date(2027, 7, 4))
        session.commit()
    assert cli() == 0 and len(_rows(engine)) == 1  # skipped (REQ-000-17): no row
    lock = try_acquire_job_lock(engine, "pipeline")
    try:
        assert cli("--allow-demo") == 0 and len(_rows(engine)) == 1  # lock taken: no row
    finally:
        assert lock is not None
        lock.release()
    assert cli("--allow-demo") == 0 and len(_rows(engine)) == 2
    assert jobs_cli.run_job("pipeline", ["--mode", "snapshot"], environ=env, engine=engine) == 2
    assert jobs_cli.main(["nope"]) == 2


def bot_api_for(clock: FixedRealClock):
    from tests.notify.fakes import FakeTelegram

    return bot_api(FakeTelegram(), clock)


def test_pipeline_path_checked_before_accept(world: World, tmp_path: Path) -> None:
    """010 §3.1: a fixture path that does not resolve is 422 before any run starts."""
    bad = [
        {"mode": "demo_fixture", "path": "missing", "llm": "recorded"},
        {"mode": "snapshot", "path": "v1", "llm": "recorded"},  # demo dir under real/
        {"mode": "demo_fixture", "path": "v1/llm.json", "llm": "recorded"},
    ]
    outside = tmp_path / "outside"
    outside.mkdir()
    link = world.app.state.services.fixtures_dir / "notices" / "demo" / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
        bad.append({"mode": "demo_fixture", "path": "link", "llm": "recorded"})
    except OSError:  # no symlink right on this machine (Windows without developer mode)
        pass
    for body in bad:
        resp = world.client.post("/admin/jobs/pipeline", json=body, headers=world.admin())
        assert (resp.status_code, resp.json()["code"]) == (422, "invalid_request"), body
    assert _rows(world.engine) == []


# --- r1 [R1]: the cron entry points of the T-17 workflows ------------------------------------

WELDING_V1 = ["--mode", "demo_fixture", "--path", "welding-2027-v1", "--llm", "recorded"]


@pytest.fixture
def cron(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """``python -m app.jobs.pipeline|remind`` as cron runs them: no injected deps, the
    repository fixtures, the system clock (fixed here) and Telegram (faked at the client)."""
    from app.notify import notifier

    w = World(tmp_path)
    env = {
        **ENV,
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'app.db').as_posix()}",
        "DEMO_TELEGRAM_IDS": f"{D}",
        "NOTIFIER_MODE": "dm",
    }
    real_api = notifier.TelegramBotApi
    monkeypatch.setattr(jobs_cli, "SystemClock", lambda: w.clock)
    monkeypatch.setattr(notifier, "TelegramBotApi", lambda *_a, **_k: bot_api_with(real_api, w))
    w.put_profile(D)
    w.allow_dm(D)
    yield w, env
    w.close()


def bot_api_with(api_class, w: World):
    import httpx

    from tests.notify.fakes import BOT_TOKEN

    return api_class(BOT_TOKEN, real_clock=w.clock, transport=httpx.MockTransport(w.fake.handler))


@pytest.mark.spec("REQ-050-12")
@pytest.mark.spec("REQ-000-17")
def test_module_entry_points_run_the_wired_jobs(cron) -> None:
    from app.jobs import pipeline, remind

    w, env = cron
    # pipeline: 010 + 020 evaluate + 030 notify, one ``cli`` row (system clock, 2027-07-04).
    assert pipeline.main(WELDING_V1, environ=env, engine=w.engine) == 0
    [row] = _rows(w.engine)
    assert (row.job, row.trigger, row.status, row.clock_source) == (
        "pipeline",
        "cli",
        "succeeded",
        "system",
    )
    assert row.request == {"mode": "demo_fixture", "path": "welding-2027-v1", "llm": "recorded"}
    assert row.notices[0]["notice_id"] == "demo:welding-2027"
    assert row.notify_report["sent"] == 1
    [opportunity] = w.opportunities(D)
    assert opportunity["eligibility"]["status"] == "eligible"
    assert len(w.messages_to(D)) == 1

    # remind over the database (SqlRemindSource), with a stale run closed first.
    with Session(w.engine) as session:
        session.add(
            JobRunRow(
                run_id="dead-remind",
                job="remind",
                trigger="cli",
                business_date=dt.date(2027, 7, 4),
                clock_source="system",
                started_at=REAL_NOW - dt.timedelta(hours=1),
                status="running",
            )
        )
        session.commit()
    assert remind.main([], environ=env, engine=w.engine) == 0
    dead, done = _rows(w.engine, "remind")
    assert (dead.status, dead.error_code) == ("failed", ABANDONED_CODE)
    assert (done.trigger, done.status) == ("cli", "succeeded")
    assert done.notify_report["sent"] == 0  # new_notice already sent today
    count = len(_rows(w.engine))

    # demo_mode on: both skip without --allow-demo and leave no row (REQ-000-17).
    with Session(w.engine) as session:
        write_clock_date(session, dt.date(2027, 7, 7))
        session.commit()
    assert pipeline.main(WELDING_V1, environ=env, engine=w.engine) == 0
    assert remind.main([], environ=env, engine=w.engine) == 0
    assert len(_rows(w.engine)) == count
    before = {r.run_id for r in _rows(w.engine)}
    assert remind.main(["--allow-demo"], environ=env, engine=w.engine) == 0
    [last] = [r for r in _rows(w.engine) if r.run_id not in before]
    assert (last.clock_source, last.business_date) == ("admin", dt.date(2027, 7, 7))


@pytest.mark.spec("REQ-030-22")
def test_module_entry_points_check_notifier_settings_first(cron) -> None:
    """r1 [S1]: a bad NOTIFIER_MODE fails both jobs before the lock: exit 1, no row."""
    from app.jobs import pipeline, remind

    w, env = cron
    bad = {**env, "NOTIFIER_MODE": "fax"}
    assert pipeline.main(WELDING_V1, environ=bad, engine=w.engine) == 1
    assert remind.main([], environ=bad, engine=w.engine) == 1
    assert _rows(w.engine) == []
    assert pipeline.main(["--mode", "snapshot"], environ=env, engine=w.engine) == 2


@pytest.mark.spec("REQ-050-12")
def test_failed_notice_keeps_the_rest_of_the_summary(tmp_path: Path, monkeypatch) -> None:
    """r1 [S3]: one notice failing still records the committed notices and every issue."""
    from app.jobs import pipeline as pipeline_module

    def run_pipeline(_engine, request, _deps, *, run_id, business):
        report = pipeline_module.PipelineReport(
            run_id=run_id,
            mode=request.mode,
            llm=request.llm,
            outcomes=[
                pipeline_module.NoticeOutcome("demo:a", "new_version", 1, verification="passed"),
                pipeline_module.NoticeOutcome("demo:b", "failed"),
            ],
            list_failures=["list"],
        )
        raise pipeline_module.PipelineNoticeError(["demo:b"], report)

    monkeypatch.setattr(pipeline_module, "run_pipeline", run_pipeline)
    w = World(tmp_path, fixtures_dir=demo_fixtures(tmp_path / "fixtures"))
    try:
        w.set_clock("2027-07-04")
        run = w.run_job("pipeline", DEMO_BODY)
    finally:
        w.close()
    assert (run["display_status"], run["error_code"]) == ("failed", "PipelineNoticeError")
    assert [n["notice_id"] for n in run["notices"]] == ["demo:a"]
    assert run["issues"] == ["list_fetch_failed", "notice_failed"]
