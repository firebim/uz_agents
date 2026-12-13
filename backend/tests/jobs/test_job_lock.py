"""Job locks and ``POST /admin/jobs/{job}`` (spec 000 REQ-000-17·19)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.clock import BusinessClock, BusinessDate, FixedRealClock
from app.core.db import create_core_tables, db_clock_reader, make_engine
from app.core.locks import (
    JobContext,
    advisory_key,
    cli_should_skip,
    job_lock,
    run_job_cli,
    try_acquire_job_lock,
)
from app.core.logging import uninstall_log_masking
from app.core.settings import load_settings
from app.main import create_app

ADMIN = {"X-Admin-Token": "test-admin-token-value"}
ENV = {
    "DATABASE_URL": "sqlite://",
    "TELEGRAM_BOT_TOKEN": "1234567890:TEST-bot-token-not-a-real-one",
    "TELEGRAM_WEBHOOK_SECRET": "test-webhook-secret-value",
    "LLM_BASE_URL": "http://llm.test",
    "LLM_API_KEY": "test-llm-key-value",
    "LLM_MODEL": "qwen-test",
    "ADMIN_TOKEN": "test-admin-token-value",
    "APP_ENV": "development",
    "CORS_ORIGINS": "https://app.example.pages.dev",
    "MINIAPP_URL": "https://app.example.pages.dev",
    "API_BASE_URL": "https://api.example.test",
}
REAL_NOW = dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}"


def _cli(engine, func, *, allow_demo: bool = False) -> int:
    create_core_tables(engine)
    clock = BusinessClock(FixedRealClock(REAL_NOW), db_clock_date=db_clock_reader(engine))
    return run_job_cli(
        "pipeline",
        func,
        engine=engine,
        business_clock=clock,
        real_clock=FixedRealClock(REAL_NOW),
        allow_demo=allow_demo,
    )


def _api(engine, jobs: dict[str, Any]) -> TestClient:
    app = create_app(
        load_settings("api", ENV), engine=engine, real_clock=FixedRealClock(REAL_NOW), jobs=jobs
    )
    return TestClient(app)


@pytest.mark.spec("REQ-000-19")
def test_lock_shared_and_released(db_url: str) -> None:
    api_engine, cli_engine = make_engine(db_url), make_engine(db_url)  # two "processes"
    ran: list[JobContext] = []
    client = _api(api_engine, {"pipeline": ran.append, "remind": ran.append})

    # 1. The CLI holds the pipeline lock: the API answers 409, a second CLI skips with 0.
    held = try_acquire_job_lock(cli_engine, "pipeline")
    assert held is not None
    resp = client.post("/admin/jobs/pipeline", headers=ADMIN)
    assert resp.status_code == 409
    assert resp.json() == {"code": "job_running", "message_key": "error.generic"}
    assert _cli(make_engine(db_url), ran.append) == 0
    assert ran == []

    # Locks are per job name: remind is free.
    resp = client.post("/admin/jobs/remind", headers=ADMIN)
    assert resp.status_code == 202 and resp.json()["job"] == "remind"
    assert [c.job for c in ran] == ["remind"]

    # 2. The holder dies without unlocking (its connection drops): the lock is freed.
    held.connection.invalidate()
    resp = client.post("/admin/jobs/pipeline", headers=ADMIN)
    assert resp.status_code == 202
    body = resp.json()
    assert body["job"] == "pipeline" and body["run_id"]
    assert ran[-1].run_id == body["run_id"]
    assert ran[-1].trigger == "api"
    assert ran[-1].business == BusinessDate(dt.date(2026, 12, 14), "system")

    # 3. The background run released the lock: the CLI can run now.
    assert _cli(cli_engine, ran.append) == 0
    assert ran[-1].trigger == "cli"

    # 4. A failing job still releases the lock; the CLI exits 1 and the next run proceeds.
    def boom(_ctx: JobContext) -> None:
        raise RuntimeError("job failed")

    assert _cli(cli_engine, boom) == 1
    assert _cli(cli_engine, ran.append) == 0

    # 5. The API path releases on failure too.
    failing = _api(api_engine, {"pipeline": boom})
    assert failing.post("/admin/jobs/pipeline", headers=ADMIN).status_code == 202
    with job_lock(cli_engine, "pipeline") as lock:
        assert lock is not None


@pytest.mark.spec("REQ-000-19")
def test_lock_is_held_during_the_run(db_url: str) -> None:
    engine = make_engine(db_url)
    seen: list[object] = []

    def job(ctx: JobContext) -> None:
        # While running, any other attempt (API or CLI) finds the lock taken.
        seen.append(try_acquire_job_lock(make_engine(db_url), "pipeline"))
        assert not ctx.lock.released

    assert _cli(engine, job) == 0
    assert seen == [None]


@pytest.mark.spec("REQ-000-17")
def test_cli_demo_mode_skip(db_url: str) -> None:
    engine = make_engine(db_url)
    client = _api(engine, {})
    client.put("/admin/clock", json={"date": "2027-07-04"}, headers=ADMIN)
    ran: list[JobContext] = []
    assert _cli(engine, ran.append) == 0 and ran == []  # skipped, exit 0
    assert _cli(engine, ran.append, allow_demo=True) == 0 and len(ran) == 1
    assert ran[0].business == BusinessDate(dt.date(2027, 7, 4), "admin")

    assert cli_should_skip(BusinessDate(dt.date(2027, 7, 4), "env"), allow_demo=False)
    assert not cli_should_skip(BusinessDate(dt.date(2027, 7, 4), "env"), allow_demo=True)
    assert not cli_should_skip(BusinessDate(dt.date(2026, 12, 14), "system"), allow_demo=False)


@pytest.mark.spec("REQ-000-17")
def test_jobs_endpoint_errors(db_url: str) -> None:
    ran: list[JobContext] = []
    client = _api(make_engine(db_url), {"pipeline": ran.append, "remind": ran.append})

    assert client.post("/admin/jobs/pipeline").status_code == 403
    assert client.post("/admin/jobs/pipeline", headers={"X-Admin-Token": "no"}).json() == {
        "code": "admin_forbidden",
        "message_key": "error.generic",
    }
    resp = client.post("/admin/jobs/collect", headers=ADMIN)
    assert resp.status_code == 404
    assert resp.json() == {"code": "job_unknown", "message_key": "error.generic"}

    # Optional pipeline body (010 §3.1) is validated and passed to the job.
    bad = client.post("/admin/jobs/pipeline", headers=ADMIN, json={"mode": "snapshot"})
    assert bad.status_code == 422 and bad.json()["code"] == "invalid_request"
    assert (
        client.post("/admin/jobs/remind", headers=ADMIN, json={"mode": "live"}).status_code == 422
    )
    ok = client.post(
        "/admin/jobs/pipeline",
        headers=ADMIN,
        json={"mode": "snapshot", "path": "229236", "llm": "recorded"},
    )
    assert ok.status_code == 202
    assert ran[-1].request.mode == "snapshot" and ran[-1].request.path == "229236"
    assert client.post("/admin/jobs/pipeline", headers=ADMIN).status_code == 202
    assert ran[-1].request is None
    assert ran[0].run_id != ran[1].run_id


def test_advisory_keys_are_stable_and_distinct() -> None:
    assert advisory_key("pipeline") == advisory_key("pipeline")
    assert advisory_key("pipeline") != advisory_key("remind")
    assert -(2**63) <= advisory_key("remind") < 2**63


class _FakeResult:
    def __init__(self, value: bool) -> None:
        self.value = value

    def scalar(self) -> bool:
        return self.value


class _FakePgConnection:
    """Records SQL to check the Postgres statements without a server."""

    class dialect:  # noqa: N801 - mimics SQLAlchemy's attribute
        name = "postgresql"

    def __init__(self, log: list[str], granted: bool) -> None:
        self.log, self.granted, self.closed = log, granted, False

    def execute(self, statement, params=None):
        self.log.append(f"{statement} {params}")
        return _FakeResult(self.granted)

    def commit(self) -> None:
        self.log.append("COMMIT")

    def close(self) -> None:
        self.closed = True


class _FakePgEngine:
    def __init__(self, granted: bool) -> None:
        self.log: list[str] = []
        self.granted = granted
        self.connections: list[_FakePgConnection] = []

    def connect(self) -> _FakePgConnection:
        conn = _FakePgConnection(self.log, self.granted)
        self.connections.append(conn)
        return conn


@pytest.mark.spec("REQ-000-19")
def test_postgres_uses_session_advisory_lock() -> None:
    key = advisory_key("pipeline")
    engine = _FakePgEngine(granted=True)
    lock = try_acquire_job_lock(engine, "pipeline")  # type: ignore[arg-type]
    assert lock is not None
    assert engine.log[0] == f"SELECT pg_try_advisory_lock(:k) {{'k': {key}}}"
    assert not engine.connections[0].closed  # the connection stays open for the whole run
    lock.release()
    assert f"SELECT pg_advisory_unlock(:k) {{'k': {key}}}" in engine.log
    assert engine.connections[0].closed

    busy = _FakePgEngine(granted=False)
    assert try_acquire_job_lock(busy, "pipeline") is None  # type: ignore[arg-type]
    assert busy.connections[0].closed
