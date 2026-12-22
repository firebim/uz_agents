"""``POST /admin/demo/reset`` (050 REQ-050-18·19, DT-050-20~22, AC-050-1 = scene 0)."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlmodel import Session

from app.agent.inflight import InflightRow
from app.agent.memory import AgentTurnRow, user_session_keys
from app.agent.tracing import AgentRunRow, AgentStepRow
from app.api.profile_store import EligibilityRow, ProfileRow, SelfReportRow
from app.core.locks import try_acquire_job_lock
from app.ingest.store import (
    ExtractionCacheRow,
    NoticeRow,
    NoticeSummaryRow,
    NoticeVersionRow,
)
from app.jobs.job_runs import JobRunRow
from app.notify.store import BotContactRow, ChannelPostRow, SentAlertRow
from tests.admin.world import OTHER, REAL_NOW, D, E, H, World

DEMO_ID = "demo:welding-2027"
REAL_ID = "govuz:229236"


def _count(world: World, model, *where) -> int:
    with Session(world.engine) as session:
        stmt = select(func.count()).select_from(model)
        for cond in where:
            stmt = stmt.where(cond)
        return int(session.execute(stmt).scalar_one())


def _snapshot(world: World) -> dict[str, int]:
    return {
        "demo_versions": _count(world, NoticeVersionRow, NoticeVersionRow.notice_id == DEMO_ID),
        "real_versions": _count(world, NoticeVersionRow, NoticeVersionRow.notice_id == REAL_ID),
        "profiles": _count(world, ProfileRow),
        "eligibilities": _count(world, EligibilityRow),
        "alerts": _count(world, SentAlertRow),
        "contacts": _count(world, BotContactRow),
        "runs": _count(world, JobRunRow),
        "posts": _count(world, ChannelPostRow),
        "cache": _count(world, ExtractionCacheRow),
        "summaries": _count(world, NoticeSummaryRow),
        "self_reports": _count(world, SelfReportRow),
    }


def _add_extra_rows(world: World) -> None:
    """Rows that only a careless reset would touch (REQ-050-19) plus demo channel posts."""
    with Session(world.engine) as session:
        for key in ("c:-1001:demo:welding-2027:x", "c:-1001:govuz:229236:x", "c:7:demo:y"):
            session.add(
                ChannelPostRow(
                    post_key=key,
                    chat_id=-1001,
                    business_date=dt.date(2027, 7, 4),
                    status="sent",
                    claimed_at=REAL_NOW,
                )
            )
        session.add(
            ExtractionCacheRow(content_hash="h", prompt_version="p", model="m", extraction={})
        )
        session.add(NoticeSummaryRow(content_hash="h", lang="uz", text="t"))
        session.add(SelfReportRow(user_id=OTHER, notice_id=REAL_ID, on_list="yes"))
        session.add(SelfReportRow(user_id=D, notice_id=REAL_ID, on_list="no"))
        session.commit()


def _world_with_data(tmp_path: Path) -> World:
    """``govuz:229236`` and ``demo:welding-2027`` with alerts, D·E·H and one other user."""
    world = World(tmp_path)
    world.allow_dm(D, E, H, OTHER)
    world.set_clock("2026-10-08")
    world.put_profile(OTHER)  # a real user: gets the real notice alert
    world.run_job("pipeline", {"mode": "snapshot", "path": "229236", "llm": "recorded"})
    world.set_clock("2027-07-04")
    for user in (D, E, H):
        world.put_profile(user)
    run = world.run_job(
        "pipeline", {"mode": "demo_fixture", "path": "welding-2027-v1", "llm": "recorded"}
    )
    assert run["notify_report"]["sent"] >= 2
    _add_extra_rows(world)
    return world


@pytest.fixture
def world(tmp_path: Path):
    w = _world_with_data(tmp_path)
    yield w
    w.close()


def _reset(world: World):
    return world.client.post("/admin/demo/reset", headers=world.admin())


@pytest.mark.spec("REQ-050-18")
@pytest.mark.parametrize(
    ("clock", "held", "status", "code"),
    [
        pytest.param(
            None,
            None,
            409,
            "demo_mode_required",
            id="DT-050-20",
            marks=pytest.mark.spec("DT-050-20"),
        ),
        pytest.param(
            "2027-07-04",
            "pipeline",
            409,
            "job_running",
            id="DT-050-21-pipeline",
            marks=pytest.mark.spec("DT-050-21"),
        ),
        pytest.param(
            "2027-07-04",
            "remind",
            409,
            "job_running",
            id="DT-050-21-remind",
            marks=pytest.mark.spec("DT-050-21"),
        ),
        pytest.param(
            "2027-07-04", None, 200, None, id="DT-050-22", marks=pytest.mark.spec("DT-050-22")
        ),
    ],
)
def test_reset_guard(world: World, clock, held, status, code) -> None:
    world.set_clock(clock)
    before = _snapshot(world)
    lock = try_acquire_job_lock(world.engine, held) if held else None
    try:
        resp = _reset(world)
    finally:
        if lock is not None:
            lock.release()
    assert resp.status_code == status
    if code is not None:
        assert resp.json()["code"] == code
        assert _snapshot(world) == before  # nothing deleted
    else:
        assert _snapshot(world)["demo_versions"] == 0
    # The reset never leaves the job locks taken.
    for job in ("pipeline", "remind"):
        again = try_acquire_job_lock(world.engine, job)
        assert again is not None
        again.release()


@pytest.mark.spec("AC-050-1")
def test_reset_scope_and_repeat(world: World) -> None:
    before = _snapshot(world)
    assert before["demo_versions"] == 1 and before["real_versions"] == 1

    world.set_clock(None)  # clock_source=system
    first = _reset(world)
    assert (first.status_code, first.json()["code"]) == (409, "demo_mode_required")

    world.set_clock("2027-07-04")
    lock = try_acquire_job_lock(world.engine, "pipeline")  # a pipeline run is going on
    assert lock is not None
    try:
        third = _reset(world)
    finally:
        lock.release()
    assert (third.status_code, third.json()["code"]) == (409, "job_running")
    assert _snapshot(world) == before

    second = _reset(world)
    assert second.status_code == 200
    result = second.json()
    assert result["notices_deleted"] == 1 and result["users_reset"] == 3
    assert result["rows_deleted"]["notices"] == 1
    assert result["rows_deleted"]["channel_posts"] == 2

    after = _snapshot(world)
    assert _count(world, NoticeRow, NoticeRow.id == DEMO_ID) == 0
    assert after["demo_versions"] == 0
    for user in (D, E, H):
        assert _count(world, ProfileRow, ProfileRow.user_id == user) == 0
        assert _count(world, EligibilityRow, EligibilityRow.user_id == user) == 0
        assert _count(world, SentAlertRow, SentAlertRow.user_id == user) == 0
    assert after["real_versions"] == 1
    assert after["contacts"] == before["contacts"] == 4
    assert after["runs"] == before["runs"] == 2

    [run] = world.preset("demo_open")
    assert run["display_status"] == "succeeded"
    trace = world.trace(DEMO_ID)
    assert [v["version"] for v in trace["versions"]] == [1]


@pytest.mark.spec("REQ-050-19")
def test_keeps_real_notices(world: World) -> None:
    before = _snapshot(world)
    other_alerts = _count(world, SentAlertRow, SentAlertRow.user_id == OTHER)
    other_real = _count(
        world,
        EligibilityRow,
        EligibilityRow.user_id == OTHER,
        EligibilityRow.notice_id == REAL_ID,
    )
    assert other_alerts >= 1 and other_real == 1

    assert _reset(world).status_code == 200
    after = _snapshot(world)
    assert after["real_versions"] == before["real_versions"]
    assert _count(world, NoticeRow, NoticeRow.id == REAL_ID) == 1
    assert _count(world, ProfileRow, ProfileRow.user_id == OTHER) == 1
    assert (
        _count(
            world,
            EligibilityRow,
            EligibilityRow.user_id == OTHER,
            EligibilityRow.notice_id == REAL_ID,
        )
        == 1
    )
    # OTHER's alert for the real notice stays; its row for the demo notice is demo data.
    assert _count(world, SentAlertRow, SentAlertRow.notice_id == REAL_ID) == other_alerts
    assert _count(world, SelfReportRow, SelfReportRow.user_id == OTHER) == 1
    assert _count(world, SelfReportRow, SelfReportRow.user_id == D) == 0
    assert (after["cache"], after["summaries"]) == (before["cache"], before["summaries"])
    assert after["contacts"] == before["contacts"] and after["runs"] == before["runs"]
    with Session(world.engine) as session:
        keys = sorted(session.execute(select(ChannelPostRow.post_key)).scalars())
    assert keys == ["c:-1001:govuz:229236:x"]


def _add_agent_rows(world: World) -> None:
    """Chat turns of a demo user and of a real one, and a trace with a step of every mode."""
    with Session(world.engine) as session:
        for number, user in enumerate((D, OTHER, 900)):  # 900 is a prefix of D's id
            for key in user_session_keys(user).values():
                session.add(
                    AgentTurnRow(
                        session_key=key,
                        business_date=dt.date(2027, 7, 4),
                        clock_source="demo",
                        turn_index=0,
                        user_text_masked="savol",
                        answer_type="general",
                        created_at=REAL_NOW,
                        expires_at=REAL_NOW + dt.timedelta(days=7),
                    )
                )
            session.add(
                InflightRow(update_id=number, user_id=user, status="done", started_at=REAL_NOW)
            )
        for mode in ("prod", "demo", "playground", "eval"):
            session.add(
                AgentRunRow(
                    trace_id=mode,
                    started_at=REAL_NOW,
                    mode=mode,
                    channel="telegram",
                    session_ref="r",
                    business_date=dt.date(2027, 7, 4),
                    lang="uz",
                    model="m",
                    prompt_version="p",
                    status="ok",
                )
            )
        session.commit()
        for mode in ("prod", "demo", "playground", "eval"):
            session.add(
                AgentStepRow(
                    trace_id=mode,
                    mode=mode,
                    seq=0,
                    round_seq=0,
                    kind="guard",
                    name="input_guard",
                    status="ok",
                    duration_ms=1,
                )
            )
        session.commit()


@pytest.mark.spec("REQ-050-18")
@pytest.mark.spec("REQ-050-19")
def test_reset_deletes_demo_chats_and_keeps_prod_traces(world: World) -> None:
    _add_agent_rows(world)
    tables = (AgentTurnRow, InflightRow, AgentRunRow, AgentStepRow)
    lock = try_acquire_job_lock(world.engine, "pipeline")
    assert lock is not None
    try:
        assert _reset(world).status_code == 409
    finally:
        lock.release()
    assert [_count(world, t) for t in tables] == [6, 3, 4, 4]  # refused: nothing deleted

    resp = _reset(world)
    assert resp.status_code == 200
    deleted = resp.json()["rows_deleted"]
    assert [deleted[t.__tablename__] for t in tables] == [2, 1, 3, 3]
    assert str(D) not in resp.text
    with Session(world.engine) as session:
        turns = {t.session_key for t in session.execute(select(AgentTurnRow)).scalars()}
        users = {i.user_id for i in session.execute(select(InflightRow)).scalars()}
        runs = [r.mode for r in session.execute(select(AgentRunRow)).scalars()]
        steps = [s.mode for s in session.execute(select(AgentStepRow)).scalars()]
    assert turns == {*user_session_keys(OTHER).values(), *user_session_keys(900).values()}
    assert (users, runs, steps) == ({OTHER, 900}, ["prod"], ["prod"])
