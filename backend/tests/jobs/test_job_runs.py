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
