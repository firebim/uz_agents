"""Traces, the Playground and its budget (060 REQ-060-15~19, DT-060-27~30, AC-060-6).

The app runs on SQLite with a scripted LLM. No test opens a connection to anywhere.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError

from app.agent import trace_metrics
from app.agent.budget import (
    DailyBudget,
    PlaygroundBudgetRow,
    PlaygroundIpRow,
    client_ip,
    create_budget_tables,
    ip_limit,
)
from app.agent.fallback import find_preset
from app.agent.memory import trim_turns
from app.agent.production import PRODUCT_VERSION
from app.agent.trace_metrics import (
    FREE_DB_BYTES,
    WindowStats,
    agent_metrics,
    database_size,
    drift_codes,
    storage_warning,
)
from app.agent.tracing import (
    PAYLOAD_MAX_CHARS,
    PAYLOAD_MAX_DEPTH,
    AgentRunRow,
    AgentStepRow,
    DbTraceSink,
    JsonLogTraceSink,
    Tracer,
    TurnTrace,
    create_trace_tables,
    daily_hmac,
    load_conversation,
    load_trace,
    machine_code,
    safe_payload,
)
from app.api.playground import SESSION_PREFIX
from app.core.clock import BusinessDate, FixedRealClock
from app.core.db import make_engine
from app.core.logging import SecretMasker
from app.eval.scripted_llm import fail, synth, tools
from app.eval.scripted_llm import text as ready
from app.schemas.agent import AgentChatResponse, AgentTraceDetail, PlaygroundChatResponse
from tests.admin.world import REAL_NOW
from tests.agent.telegram_world import OTHER, ChatWorld, D, TurnLlm
from tests.conftest import REPO_ROOT

RUNS, STEPS = AgentRunRow.__table__, AgentStepRow.__table__  # type: ignore[attr-defined]
DAYS, IPS = PlaygroundBudgetRow.__table__, PlaygroundIpRow.__table__  # type: ignore[attr-defined]

TODAY = dt.date(2027, 7, 4)
KEY = "trace-key-for-tests"
PASSPORT, PINFL, SECRET = "AA1234567", 31234567890123, "qwen-secret-value-1"
SESSION = "session-0001"
PRESET = "나에게 맞는 공지가 있어?"

DONE = (ready(), synth("general", "Natija kartada."))
PROFILE = (tools(("get_my_profile", {})), ready(), synth("general", "Natija kartada."))


# --- helpers ----------------------------------------------------------------------------------


@pytest.fixture
def engine(tmp_path: Path) -> Any:
    db = make_engine(f"sqlite:///{(tmp_path / 'trace.db').as_posix()}")
    create_trace_tables(db)
    create_budget_tables(db)
    yield db
    db.dispose()


def rows(engine: Any, table: Any, *where: Any) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(select(table).where(*where)))


def count(engine: Any, table: Any, *where: Any) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(table).where(*where)).scalar_one()


def run_row(trace_id: str, **over: Any) -> dict[str, Any]:
    return {
        "trace_id": trace_id,
        "started_at": REAL_NOW,
        "mode": "playground",
        "channel": "playground",
        "session_ref": "ref",
        "business_date": TODAY,
        "lang": "uz",
        "model": "m",
        "prompt_version": "p",
        "status": "ok",
        "guard_flags": [],
        "total_ms": 100,
        "usage": {"gen_ai.usage.input_tokens": 90, "gen_ai.usage.output_tokens": 10},
        **over,
    }


def step_row(trace_id: str, **over: Any) -> dict[str, Any]:
    return {
        "trace_id": trace_id,
        "mode": "playground",
        "seq": 0,
        "round_seq": 0,
        "kind": "guard",
        "name": "input_guard",
        "status": "ok",
        "duration_ms": 1,
        "attrs": {},
        "payload": None,
        **over,
    }


def add(engine: Any, table: Any, *values: dict[str, Any]) -> None:
    with engine.begin() as conn:
        for value in values:
            conn.execute(insert(table).values(value))


def make_tracer(*sinks: Any) -> Tracer:
    return Tracer(sinks, key=KEY, prompt_version="v", secret_values=[SECRET])


def db_tracer(engine: Any) -> Tracer:
    return make_tracer(DbTraceSink(engine, FixedRealClock(REAL_NOW)))


def open_trace(tracer: Tracer, mode: Any = "playground") -> TurnTrace:
    trace = tracer.open(channel="playground", session_key="s", lang="uz", mode=mode)
    trace.begin(BusinessDate(TODAY, "fixed"), REAL_NOW, "m")
    return trace


def chat(client: TestClient, message: str, *, ip: str = "203.0.113.7", **over: Any) -> Any:
    """A question as Render passes it on: the last entry of the header is Render's own."""
    body = {"persona_id": "D", "message": message, "lang": "uz", "session_id": SESSION, **over}
    return client.post("/playground/chat", json=body, headers={"X-Forwarded-For": ip})


def ask(world: ChatWorld, message: str, **over: Any) -> PlaygroundChatResponse:
    resp = chat(world.client, message, **over)
    assert resp.status_code == 200, resp.text
    return PlaygroundChatResponse.model_validate(resp.json())


# --- DT-060-27·28: what a step may hold -------------------------------------------------------


@pytest.mark.spec("DT-060-27")
@pytest.mark.spec("AC-060-6")
@pytest.mark.spec("REQ-060-17")
@pytest.mark.parametrize("payload", [{"text": "salom"}, {}])
def test_the_database_refuses_a_prod_payload(engine: Any, payload: Any) -> None:
    add(engine, RUNS, run_row("t", mode="prod"))
    with pytest.raises(IntegrityError, match="ck_agent_steps_prod_payload"):
        add(engine, STEPS, step_row("t", mode="prod", payload=payload))
    assert count(engine, STEPS) == 0
    add(engine, STEPS, step_row("t", mode="prod", payload=None))
    with engine.connect() as conn:  # really NULL, not the JSON text "null"
        assert conn.execute(text("SELECT payload IS NULL FROM agent_steps")).scalar_one() == 1
    with pytest.raises(IntegrityError, match="ck_agent_steps_prod_payload"):
        with engine.begin() as conn:
            conn.execute(update(STEPS).values(payload=payload))
    add(engine, STEPS, step_row("t", mode="playground", payload=payload))


@pytest.mark.spec("DT-060-27")
def test_postgres_gets_the_same_constraints() -> None:
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateTable

    ddl = str(CreateTable(STEPS).compile(dialect=postgresql.dialect()))
    assert "CHECK (mode <> 'prod' OR payload IS NULL)" in ddl
    # A step cannot say "demo" about a prod run.
    assert "FOREIGN KEY(trace_id, mode) REFERENCES agent_runs (trace_id, mode)" in ddl


@pytest.mark.spec("DT-060-27")
def test_a_prod_turn_stores_codes_and_counts_only(engine: Any) -> None:
    tracer = db_tracer(engine)
    trace = open_trace(tracer, "prod")
    trace.step("guard", "input_guard", 0, attrs={"app.guard_flags": []}, payload={"text": "salom"})
    trace.close(None)
    tracer.store(trace)
    assert tracer.failures == 0
    (step,) = rows(engine, STEPS)
    assert (step.mode, step.payload, step.attrs) == ("prod", None, {"app.guard_flags": []})
    stored = load_trace(engine, trace.trace_id)
    assert stored is not None and "salom" not in stored.model_dump_json()


@pytest.mark.spec("DT-060-28")
@pytest.mark.parametrize("mode", ["demo", "playground", "eval"])
def test_other_modes_store_a_masked_and_cut_payload(engine: Any, mode: str) -> None:
    tracer = db_tracer(engine)
    trace = open_trace(tracer, mode)
    payload = {
        "text": f"pasport {PASSPORT}, kalit {SECRET} " + "x" * 5000,
        "args": [{"pinfl": PINFL, "score": 85, PASSPORT: 1.5}],
    }
    trace.step("tool", "t", 1, payload=payload)
    trace.close(None)
    tracer.store(trace)
    (step,) = rows(engine, STEPS)
    stored = json.dumps(step.payload, ensure_ascii=False)
    assert len(stored) <= PAYLOAD_MAX_CHARS and step.payload["truncated"] is True
    for hidden in (PASSPORT, str(PINFL), SECRET):
        assert hidden not in stored
    assert step.payload["text"].startswith("pasport [")
    assert step.payload["args"][0]["score"] == 85


@pytest.mark.spec("DT-060-28")
def test_a_payload_is_masked_before_it_is_cut() -> None:
    """Half a passport number would be something that no pattern recognises."""
    masker = SecretMasker([])
    for pad in range(1185, 1205):
        value = "x" * (pad - 1) + " " + PASSPORT + " y" * 900
        assert "AA1" not in json.dumps(safe_payload({"text": value}, masker)), pad
    wide = {f"key-{i}" * 60: "v" * 50 for i in range(500)}
    deep = {"many": [{"k" * 300: "v" * 300}] * 500}
    for huge in (wide, deep):
        out = safe_payload(huge, masker)
        assert out["truncated"] is True
        assert len(json.dumps(out, ensure_ascii=False)) <= PAYLOAD_MAX_CHARS
    short = {"a": [1, 2.5, True, None, "b"]}
    assert safe_payload(short, masker) == short


def nested(levels: int) -> str:
    return "[" * levels + "]" * levels


@pytest.mark.spec("REQ-060-16")
def test_a_payload_is_always_json_that_every_database_takes() -> None:
    masker = SecretMasker([])
    odd = json.loads('{"a": NaN, "b": [1e999, -1e999], "c": 1.5}')
    assert safe_payload(odd, masker) == {"a": "NaN", "b": ["Infinity", "-Infinity"], "c": 1.5}

    deep = safe_payload({"arguments": json.loads(nested(400)), "n": 1}, masker)
    text_of_it = json.dumps(deep, ensure_ascii=False, allow_nan=False)
    assert deep["n"] == 1 and "…" in text_of_it
    assert text_of_it.count("[") == PAYLOAD_MAX_DEPTH - 1  # the payload itself is the first level
    assert safe_payload({"text": "]" * 50, "list": [[["a"]]]}, masker)["list"] == [[["a"]]]


@pytest.mark.spec("REQ-060-16")
def test_a_span_that_cannot_be_recorded_does_not_stop_the_turn(engine: Any, caplog: Any) -> None:
    class Bad:
        def __str__(self) -> str:
            raise RuntimeError("PRIVATE")

    caplog.set_level(logging.ERROR)
    tracer = db_tracer(engine)
    trace = open_trace(tracer)
    trace.step("guard", "first", 0)
    trace.step("tool", "lost", 1, payload={Bad(): 1})  # type: ignore[dict-item]
    trace.step("tool", "lost", 1, duration_ms=-1)
    trace.set_payload("nobody", {"a": 1})
    trace.step("respond", "last", 1)
    trace.close(None)
    tracer.store(trace)
    assert [(s.seq, s.name) for s in rows(engine, STEPS)] == [(0, "first"), (1, "last")]
    assert tracer.failures == 3  # and so the metrics say that something is missing
    assert "RuntimeError" in caplog.text and "PRIVATE" not in caplog.text


def test_the_contract_refuses_a_prod_payload_too(engine: Any) -> None:
    add(engine, RUNS, run_row("t", mode="prod"))
    add(engine, STEPS, step_row("t", mode="prod"))
    trace = load_trace(engine, "t")
    assert trace is not None
    body = trace.model_dump(mode="json")
    body["steps"][0]["payload"] = {"text": "x"}
    with pytest.raises(ValidationError):
        AgentTraceDetail.model_validate(body)


# --- REQ-060-16·17: the sinks -----------------------------------------------------------------


@pytest.mark.spec("REQ-060-17")
def test_the_session_reference_changes_every_day_and_names_nobody() -> None:
    ref = daily_hmac(KEY, "session", TODAY, f"telegram:{D}")
    assert ref == daily_hmac(KEY, "session", TODAY, f"telegram:{D}")
    others = {
        daily_hmac(KEY, "session", TODAY + dt.timedelta(days=1), f"telegram:{D}"),
        daily_hmac(KEY, "session", TODAY, f"telegram:{OTHER}"),
        daily_hmac("other key", "session", TODAY, f"telegram:{D}"),
        daily_hmac(KEY, "playground-ip", TODAY, f"telegram:{D}"),
        hashlib.sha256(f"telegram:{D}".encode()).hexdigest()[:32],  # no key needed: guessable
    }
    assert len(others | {ref}) == 6 and str(D) not in ref
    with pytest.raises(ValueError, match="TRACE_HMAC_KEY"):
        daily_hmac("", "session", TODAY, "x")


@pytest.mark.spec("REQ-060-17")
def test_a_demo_clock_that_stands_still_does_not_stop_the_rotation() -> None:
    refs = []
    for days in range(2):
        trace = make_tracer().open(channel="telegram", session_key="k", lang="uz")
        trace.begin(BusinessDate(TODAY, "fixed"), REAL_NOW + dt.timedelta(days=days), "m")
        refs.append(trace.session_ref)
    assert refs[0] != refs[1]


@pytest.mark.spec("REQ-060-16")
def test_a_turn_is_one_running_row_and_then_one_transaction(engine: Any) -> None:
    sent: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda *a: sent.append(f"{a[2]} many={a[5]}"))
    event.listen(engine, "commit", lambda _conn: sent.append("COMMIT"))
    tracer = db_tracer(engine)
    trace = open_trace(tracer)
    assert [s.split(" (")[0] for s in sent] == ["INSERT INTO agent_runs", "COMMIT"]
    assert rows(engine, RUNS)[0].status == "running"
    sent.clear()
    for number in range(5):
        trace.step("guard", f"g{number}", 0)
    trace.close(None)
    assert sent == []  # nothing is written while the user waits
    tracer.store(trace)
    first = sent[: sent.index("COMMIT")]
    assert [s.split()[0] for s in first] == ["UPDATE", "INSERT"]
    assert first[1].startswith("INSERT INTO agent_steps") and first[1].endswith("many=True")
    (run,) = rows(engine, RUNS)
    assert (run.status, run.error_code) == ("error", "agent_error")
    assert [s.seq for s in rows(engine, STEPS)] == [0, 1, 2, 3, 4]


@pytest.mark.spec("REQ-060-16")
def test_a_failing_sink_is_counted_and_never_raises(engine: Any, caplog: Any) -> None:
    class Broken:
        def start(self, record: Any) -> None:
            raise OperationalError("INSERT", {"user": "SECRET-ROW"}, Exception("down"))

        finish = start

    caplog.set_level(logging.ERROR)
    tracer = make_tracer(Broken(), DbTraceSink(engine, FixedRealClock(REAL_NOW)))
    trace = open_trace(tracer)
    trace.close(None)
    tracer.store(trace)
    assert tracer.failures == 2
    assert rows(engine, RUNS)[0].status == "error"  # the other sink went on
    assert "OperationalError" in caplog.text and "SECRET-ROW" not in caplog.text


def test_run_and_steps_are_stored_together_or_not_at_all(engine: Any) -> None:
    tracer = db_tracer(engine)
    trace = open_trace(tracer)
    trace.step("guard", "g", 0)
    trace.close(None)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE agent_steps"))
    tracer.store(trace)
    assert tracer.failures == 1 and rows(engine, RUNS)[0].status == "running"


def test_a_run_that_a_reset_deleted_does_not_come_back(engine: Any) -> None:
    tracer = db_tracer(engine)
    trace = open_trace(tracer)
    trace.step("guard", "g", 0)
    with engine.begin() as conn:
        conn.execute(RUNS.delete())
    trace.close(None)
    tracer.store(trace)
    assert (count(engine, RUNS), count(engine, STEPS), tracer.failures) == (0, 0, 0)


@pytest.mark.spec("REQ-060-16")
@pytest.mark.spec("AC-060-5")
def test_a_restart_closes_running_rows(tmp_path: Path) -> None:
    with ChatWorld(tmp_path) as w:
        add(w.engine, RUNS, run_row("lost", status="running", total_ms=None), run_row("done"))
    with ChatWorld(tmp_path) as again:
        stored = {r.trace_id: (r.status, r.error_code) for r in rows(again.engine, RUNS)}
    assert stored == {"lost": ("abandoned", "abandoned"), "done": ("ok", None)}


def test_the_log_line_has_no_text_and_no_reference(caplog: Any) -> None:
    caplog.set_level(logging.INFO, logger="app.agent.trace_log")
    tracer = make_tracer(JsonLogTraceSink())
    trace = open_trace(tracer)
    trace.step("guard", "input_guard", 0, payload={"text": "salom"})
    trace.close(None)
    tracer.store(trace)
    (record,) = [r for r in caplog.records if r.name == "app.agent.trace_log"]
    line = json.loads(record.getMessage().removeprefix("agent_trace "))
    assert line["trace_id"] == trace.trace_id and line["steps"][0]["name"] == "input_guard"
    assert "salom" not in record.getMessage() and trace.session_ref not in record.getMessage()


def test_machine_codes() -> None:
    names = {
        "APITimeoutError": "api_timeout_error",
        "rate_limited": "rate_limited",
        "": "error",
        "9 <b>": "b",
        "Ошибка": "error",
        "a" * 39 + "_bcd": "a" * 39,
    }
    assert {name: machine_code(name) for name in names} == names


# --- REQ-060-18: retention and metrics --------------------------------------------------------


@pytest.mark.spec("REQ-060-18")
def test_the_newest_runs_of_a_mode_are_kept(engine: Any) -> None:
    old, minute = REAL_NOW - dt.timedelta(days=400), dt.timedelta(minutes=1)
    add(engine, RUNS, run_row("demo", mode="demo", started_at=old))
    # Two at the same time: the id decides, so that exactly three stay.
    for number, at in enumerate((0, 1, 1, 2, 3)):
        add(engine, RUNS, run_row(f"p{number}", started_at=REAL_NOW + at * minute))
        add(engine, STEPS, step_row(f"p{number}"))
    DbTraceSink(engine, FixedRealClock(REAL_NOW), keep_runs=3).prune("playground")
    assert {r.trace_id for r in rows(engine, RUNS)} == {"demo", "p2", "p3", "p4"}
    assert {s.trace_id for s in rows(engine, STEPS)} == {"p2", "p3", "p4"}


@pytest.mark.spec("REQ-060-18")
def test_prod_steps_stay_14_days_and_runs_90(engine: Any) -> None:
    for days in (1, 13, 15, 89, 91):
        started = REAL_NOW - dt.timedelta(days=days)
        add(engine, RUNS, run_row(f"d{days}", mode="prod", started_at=started))
        add(engine, STEPS, step_row(f"d{days}", mode="prod"))
    DbTraceSink(engine, FixedRealClock(REAL_NOW)).prune("prod")
    assert {r.trace_id for r in rows(engine, RUNS)} == {"d1", "d13", "d15", "d89"}
    assert {s.trace_id for s in rows(engine, STEPS)} == {"d1", "d13"}


@pytest.mark.spec("REQ-060-18")
def test_metrics_of_a_window(engine: Any) -> None:
    hour = dt.timedelta(hours=1)
    for number in range(1, 21):
        add(engine, RUNS, run_row(f"t{number}", total_ms=number * 100, started_at=REAL_NOW - hour))
    blocked = {"guard_flags": ["duplicate_tool", "figure_blocked"], "total_ms": 5000}
    offline = {"status": "fallback_offline", "guard_flags": ["rate_limited"], "total_ms": 10}
    add(
        engine,
        RUNS,
        run_row("g", **blocked),
        run_row("f", **offline),
        run_row("running", status="running", total_ms=None),
        run_row("lost", status="abandoned", total_ms=None),
        run_row("yesterday", started_at=REAL_NOW - 24 * hour, total_ms=999_999),
    )
    budget = DailyBudget(engine, FixedRealClock(REAL_NOW), daily_limit=4, key=KEY)
    assert budget.take("1.1.1.1") == "live"
    out = agent_metrics(engine, REAL_NOW, window_hours=24, budget=budget.today())
    assert (out.turns, out.p50_ms, out.p95_ms) == (22, 1000, 2000)
    assert out.guard_triggered_rate == pytest.approx(1 / 22)  # flags about the load do not count
    assert out.offline_fallback_rate == pytest.approx(1 / 22)
    assert out.tokens_per_successful_task == pytest.approx(22 * 100 / 21)
    assert (out.playground_budget.live_count, out.playground_budget.used_ratio) == (1, 0.25)
    assert (out.db_size_bytes, out.storage_warning, out.drift_warnings) == (None, False, [])


@pytest.mark.spec("REQ-060-18")
def test_the_playground_raises_no_alarm_about_the_service(engine: Any) -> None:
    """Over the budget its visitors get ``[OFFLINE]`` on purpose."""
    offline = {"status": "fallback_offline", "guard_flags": ["rate_limited", "figure_blocked"]}
    slow = {**offline, "total_ms": 60_000}
    budget = DailyBudget(engine, FixedRealClock(REAL_NOW), daily_limit=300, key=KEY).today()

    def warnings() -> list[str]:
        out = agent_metrics(engine, REAL_NOW, window_hours=24, budget=budget)
        assert out.turns == count(engine, RUNS, RUNS.c.started_at == REAL_NOW)
        return out.drift_warnings

    add(engine, RUNS, *(run_row(f"play{n}", **slow) for n in range(50)))
    add(engine, RUNS, *(run_row(f"demo{n}", mode="demo", **slow) for n in range(20)))
    assert warnings() == []
    # Healthy real turns stay healthy next to them, few or many.
    add(engine, RUNS, *(run_row(f"ok{n}", mode="prod") for n in range(20)))
    assert warnings() == []
    # A real outage is seen. A week in which the Playground was always offline does not hide it.
    week = REAL_NOW - dt.timedelta(days=3)
    add(engine, RUNS, *(run_row(f"old-play{n}", started_at=week, **slow) for n in range(90)))
    add(engine, RUNS, *(run_row(f"old{n}", mode="prod", started_at=week) for n in range(20)))
    down = {"mode": "prod", "status": "fallback_offline", "guard_flags": ["llm_failed"]}
    add(engine, RUNS, *(run_row(f"down{n}", **down) for n in range(5)))
    assert warnings() == ["fallback_rate_high"]


@pytest.mark.spec("REQ-060-18")
def test_drift_needs_enough_turns_and_a_clear_change() -> None:
    usual = WindowStats(100, 1000, 4000, 0.05, 0.02, 1000.0)
    worse = WindowStats(50, 1000, 6100, 0.3, 0.2, 1600.0)
    assert drift_codes(usual, usual) == []
    assert drift_codes(worse, usual) == [
        "fallback_rate_high",
        "guard_rate_high",
        "p95_ms_high",
        "tokens_per_task_high",
    ]
    assert drift_codes(WindowStats(9, 1, 99_999, 1.0, 1.0, 9e9), usual) == []
    # The first days have no baseline: only what is bad in itself.
    assert drift_codes(worse, WindowStats()) == []
    down = WindowStats(50, 1000, 31_000, 0.9, 0.4, None)
    assert drift_codes(down, WindowStats()) == ["fallback_rate_high", "p95_ms_high"]


@pytest.mark.spec("REQ-060-18")
def test_storage_warning(engine: Any, monkeypatch: Any) -> None:
    assert database_size(engine) is None and storage_warning(None) is False
    assert storage_warning(int(FREE_DB_BYTES * 0.7) + 1) is True
    assert storage_warning(int(FREE_DB_BYTES * 0.7) - 1) is False
    monkeypatch.setattr(trace_metrics, "database_size", lambda _engine: FREE_DB_BYTES)
    budget = DailyBudget(engine, FixedRealClock(REAL_NOW), daily_limit=300, key=KEY).today()
    out = agent_metrics(engine, REAL_NOW, window_hours=24, budget=budget, write_failures=1)
    assert (out.storage_warning, out.drift_warnings) == (True, ["trace_write_failed"])


# --- V8: whose request it is ------------------------------------------------------------------


@pytest.mark.spec("REQ-060-15")
@pytest.mark.parametrize(
    ("headers", "hops", "expected"),
    [
        (["1.2.3.4"], 0, "9.9.9.9"),  # no proxy: the header is the caller's own invention
        (["1.2.3.4"], 1, "1.2.3.4"),
        (["6.6.6.6, 1.2.3.4"], 1, "1.2.3.4"),  # everything to the left can be made up
        (["6.6.6.6", "1.2.3.4"], 1, "1.2.3.4"),
        (["6.6.6.6, 1.2.3.4, 10.0.0.1"], 2, "1.2.3.4"),
        (["1.2.3.4"], 2, "9.9.9.9"),
        ([], 1, "9.9.9.9"),
        (["6.6.6.6, unknown"], 1, "9.9.9.9"),
        (["1.2.3.4, "], 1, "9.9.9.9"),
        ([" ::ffff:1.2.3.4 "], 1, "1.2.3.4"),
        (["2001:db8:1:2:3:4:5:6"], 1, "2001:db8:1:2::/64"),
        (["2001:DB8:1:2:ffff::9"], 1, "2001:db8:1:2::/64"),
    ],
)
def test_client_ip(headers: list[str], hops: int, expected: str) -> None:
    assert client_ip(headers, "9.9.9.9", hops) == expected


def test_without_any_address_everybody_is_one_visitor() -> None:
    assert client_ip([], None, 1) == client_ip([], "testclient", 0) == "unknown"


# --- DT-060-29·30: the budget -----------------------------------------------------------------


@pytest.mark.spec("AC-060-6")
@pytest.mark.parametrize(
    ("everybody", "mine", "decision"),
    [
        pytest.param(0, 0, "live", marks=pytest.mark.spec("DT-060-29"), id="DT-060-29-first"),
        pytest.param(299, 14, "live", marks=pytest.mark.spec("DT-060-29"), id="DT-060-29-last"),
        pytest.param(
            300, 0, "rate_limited", marks=pytest.mark.spec("DT-060-30"), id="DT-060-30-everybody"
        ),
        pytest.param(
            299, 15, "rate_limited", marks=pytest.mark.spec("DT-060-30"), id="DT-060-30-address"
        ),
        pytest.param(
            300, 15, "rate_limited", marks=pytest.mark.spec("DT-060-30"), id="DT-060-30-both"
        ),
    ],
)
def test_memory_trace_and_budget(engine: Any, everybody: int, mine: int, decision: str) -> None:
    ref = daily_hmac(KEY, "playground-ip", TODAY, "1.2.3.4")
    seen = {"business_date": TODAY, "updated_at": REAL_NOW}
    add(engine, DAYS, {**seen, "live_count": everybody})
    add(engine, IPS, {**seen, "ip_hmac": ref, "live_count": mine})
    budget = DailyBudget(engine, FixedRealClock(REAL_NOW), daily_limit=300, key=KEY)
    assert budget.take("1.2.3.4") == decision
    more = int(decision == "live")  # refused: neither counter moves
    assert rows(engine, DAYS)[0].live_count == everybody + more
    assert rows(engine, IPS)[0].live_count == mine + more


@pytest.mark.spec("DT-060-30")
def test_a_restart_keeps_the_budget_and_a_new_day_resets_it(tmp_path: Path) -> None:
    url = f"sqlite:///{(tmp_path / 'b.db').as_posix()}"

    def take(now: dt.datetime, ip: str = "1.2.3.4") -> str:
        """Each call is a process of its own (V9)."""
        db = make_engine(url)
        create_budget_tables(db)
        try:
            return DailyBudget(db, FixedRealClock(now), daily_limit=40, key=KEY).take(ip)
        finally:
            db.dispose()

    assert [take(REAL_NOW) for _ in range(3)] == ["live", "live", "rate_limited"]
    assert take(REAL_NOW, "5.6.7.8") == "live"
    before_midnight = dt.datetime(2027, 7, 4, 18, 59, tzinfo=dt.UTC)  # 23:59 in Tashkent
    assert take(before_midnight) == "rate_limited"
    assert take(before_midnight + dt.timedelta(minutes=1)) == "live"
    db = make_engine(url)
    assert [r.live_count for r in rows(db, DAYS)] == [3, 1]
    (left,) = rows(db, IPS)  # yesterday's addresses are gone, even as a HMAC
    assert left.business_date == dt.date(2027, 7, 5) and "1.2.3.4" not in str(left)
    db.dispose()


@pytest.mark.spec("DT-060-29")
def test_requests_at_once_do_not_exceed_the_budget(engine: Any) -> None:
    budget = DailyBudget(engine, FixedRealClock(REAL_NOW), daily_limit=20, key=KEY)
    start = threading.Barrier(8)

    def worker(number: int) -> list[str]:
        start.wait()
        return [budget.take(f"10.0.{number}.{n}") for n in range(5)]

    with ThreadPoolExecutor(8) as pool:
        decisions = [d for batch in pool.map(worker, range(8)) for d in batch]
    assert decisions.count("live") == rows(engine, DAYS)[0].live_count == 20
    assert set(decisions) == {"live", "rate_limited"}


def test_small_budgets_leave_one_turn_for_an_address() -> None:
    assert [ip_limit(n) for n in (1, 19, 20, 40, 300)] == [1, 1, 1, 2, 15]


def test_without_a_database_nobody_gets_a_live_turn(engine: Any) -> None:
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE playground_daily_budgets"))
    budget = DailyBudget(engine, FixedRealClock(REAL_NOW), daily_limit=20, key=KEY)
    assert budget.take("1.2.3.4") == "budget_unavailable"


# --- POST /playground/chat --------------------------------------------------------------------


@pytest.mark.spec("REQ-060-15")
@pytest.mark.spec("AC-060-6")
def test_playground_answers_with_its_own_trace(tmp_path: Path) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": PROFILE}), AGENT_ENABLED="false") as w:
        out = ask(w, f"savol, pasportim {PASSPORT}")
        stored = load_trace(w.engine, out.reply.trace_id)
        (run,) = rows(w.engine, RUNS)
        (turn,) = w.turns()
    assert (out.reply.status, out.reply.answer_type) == ("ok", "general")
    assert [c.kind for c in out.reply.cards] == ["profile"]
    assert any("2026-09" in line for line in out.reply.cards[0].lines)  # persona D
    assert stored == out.trace
    meta = out.trace.run
    assert (meta.mode, meta.channel, meta.model) == ("playground", "playground", "scripted")
    assert (meta.prompt_version, meta.business_date) == (PRODUCT_VERSION, TODAY)
    assert [(s.kind, s.name, s.round_seq) for s in out.trace.steps] == [
        ("guard", "input_guard", 0),
        ("llm", "agent", 1),
        ("tool", "get_my_profile", 1),
        ("llm", "agent", 2),
        ("llm", "synthesize", 2),
        ("guard", "output_guard", 2),
        ("respond", "respond", 2),
    ]
    first, agent = out.trace.steps[:2]
    assert first.attrs["app.persona_id"] == "D"
    assert first.payload is not None and first.payload["text"].startswith("savol, pasportim [")
    assert agent.attrs["gen_ai.operation.name"] == "chat"
    assert agent.attrs["gen_ai.request.model"] == "scripted"
    assert {"gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens"} <= set(agent.attrs)
    assert set(run.usage) == {
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        "cached_tokens",
        "reasoning_chars",
        "llm_ms",
        "tool_ms",
        "guard_ms",
    }
    assert PASSPORT not in out.model_dump_json() and PASSPORT not in turn.user_text_masked
    for raw in ("203.0.113.7", SESSION):
        assert raw not in str(run)


@pytest.mark.spec("REQ-060-15")
def test_playground_never_reads_a_real_user(tmp_path: Path) -> None:
    """Every statement of the request is checked, not only the answer."""
    with ChatWorld(tmp_path, TurnLlm({"savol": PROFILE})) as w:
        w.put_profile(D)
        sent: list[str] = []
        event.listen(w.engine, "before_cursor_execute", lambda *a: sent.append(a[2]))
        ask(w, "savol")
    used = " ".join(" ".join(sent).split())
    for table in ("profiles", "eligibilities", "self_reports", "bot_contacts", "notices"):
        assert f" {table}" not in used, table
    for table in ("agent_runs", "agent_steps", "agent_turns", "playground_daily_budgets"):
        assert f" {table}" in used, table


def test_each_persona_has_its_own_conversation(tmp_path: Path) -> None:
    llm = TurnLlm({"birinchi": DONE, "ikkinchi": DONE, "uchinchi": DONE})
    with ChatWorld(tmp_path, llm) as w:
        ask(w, "birinchi")
        ask(w, "ikkinchi")
        ask(w, "uchinchi", persona_id="E")
        assert "birinchi" in str(llm.turns["ikkinchi"].requests[0])
        assert "birinchi" not in str(llm.turns["uchinchi"].requests[0])
        assert {t.session_key for t in w.turns()} == {
            f"{SESSION_PREFIX}D:{SESSION}",
            f"{SESSION_PREFIX}E:{SESSION}",
        }


@pytest.mark.spec("DT-060-29")
@pytest.mark.spec("DT-060-30")
@pytest.mark.spec("AC-060-6")
def test_over_the_budget_the_answer_is_offline_and_200(tmp_path: Path) -> None:
    llm = TurnLlm({"savol": DONE * 16})
    with ChatWorld(tmp_path, llm) as w:
        for number in range(15):  # in one minute: the turn limits are not for this channel
            out = ask(w, "savol", session_id=f"session-{number:04}", ip=f"6.6.6.{number}, 1.2.3.4")
            assert (out.reply.status, out.trace.run.guard_flags) == ("ok", [])
        calls = len(llm.entered)
        out = ask(w, "savol", session_id="session-9999", ip="7.7.7.7, 1.2.3.4")
        assert (out.reply.status, out.reply.answer_type) == ("fallback_offline", "general")
        assert out.reply.cards[0].source_label == "[OFFLINE]"
        assert "rate_limited" in out.trace.run.guard_flags
        assert out.trace.run.error_code == "rate_limited"
        assert out.trace.steps[-1].name == "respond"
        cached = ask(w, PRESET, lang="ko", ip="1.2.3.4")  # a question prepared for the demo
        assert cached.reply.status == "fallback_cached" and cached.reply.cards
        assert "rate_limited" in cached.trace.run.guard_flags
        assert len(llm.entered) == calls
        assert rows(w.engine, DAYS)[0].live_count == 15
        assert ask(w, "savol", session_id="session-8888", ip="8.8.8.8").reply.status == "ok"


def test_a_busy_playground_costs_no_budget(tmp_path: Path) -> None:
    with ChatWorld(tmp_path) as w:
        w.app.state.agent.playground._gate._most = 0
        out = ask(w, "savol")
        assert (out.reply.status, out.trace.run.error_code) == ("fallback_offline", "saturated")
        assert rows(w.engine, DAYS) == []


def test_an_llm_failure_is_in_the_trace(tmp_path: Path) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": [fail("APITimeoutError")]})) as w:
        out = ask(w, "savol")
    assert (out.reply.status, out.trace.run.error_code) == ("fallback_offline", "api_timeout_error")
    failed = next(s for s in out.trace.steps if s.kind == "llm")
    assert (failed.status, failed.attrs["error.type"]) == ("error", "api_timeout_error")


@pytest.mark.spec("REQ-060-16")
@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(f'{{"notice_id": {nested(400)}}}', id="400-levels"),
        pytest.param(f'{{"notice_id": {nested(100_000)}}}', id="too-deep-for-the-parser"),
        pytest.param('{"notice_id": NaN}', id="nan"),
        pytest.param('{"notice_id": [1e999, -1e999]}', id="infinity"),
    ],
)
def test_strange_tool_arguments_cost_neither_the_answer_nor_the_trace(
    tmp_path: Path, arguments: str
) -> None:
    script = (tools(("get_notice_detail", arguments)), *DONE)
    with ChatWorld(tmp_path, TurnLlm({"savol": script})) as w:
        out = ask(w, "savol")
        with w.engine.connect() as conn:  # as text: Python would read NaN back without a word
            stored = conn.execute(text("SELECT payload FROM agent_steps")).scalars().all()
        assert w.app.state.agent.tracer.failures == 0
        assert load_trace(w.engine, out.reply.trace_id) == out.trace
    assert (out.reply.status, out.trace.run.status) == ("ok", "ok")
    call = next(s for s in out.trace.steps if s.kind == "tool")
    assert (call.name, call.status) == ("get_notice_detail", "error")

    def refuse(name: str) -> None:  # what PostgreSQL does with NaN and Infinity
        raise AssertionError(name)

    assert len(stored) == 7
    for payload in filter(None, stored):
        json.loads(payload, parse_constant=refuse)


@pytest.mark.spec("REQ-060-19")
@pytest.mark.spec("DT-060-19")
@pytest.mark.parametrize(
    ("draft", "hidden", "flag"),
    [
        ("Yozing: @fast_eps_broker", "fast_eps_broker", "contact_blocked"),
        (f"Pasport {PASSPORT}", "Pasport", "pii_output_blocked"),
        ("Siz tayyorsiz: 85 ball", "tayyorsiz", "figure_blocked"),
    ],
)
def test_a_blocked_draft_is_not_in_the_public_trace(
    tmp_path: Path, draft: str, hidden: str, flag: str
) -> None:
    # Some models write the same answer next to their tool calls first.
    script = (tools(("get_my_profile", {}), content=draft), ready(draft), synth("general", draft))
    with ChatWorld(tmp_path, TurnLlm({"savol": script})) as w:
        out = ask(w, "savol")
        assert hidden not in str(rows(w.engine, STEPS))
    assert hidden not in out.model_dump_json()
    assert flag in out.trace.run.guard_flags
    step = {s.name: s for s in out.trace.steps}
    assert step["synthesize"].payload is not None and step["output_guard"].status == "blocked"
    assert step["synthesize"].payload["blocked"] is True
    assert flag in step["synthesize"].payload["flags"]
    first_round = next(s for s in out.trace.steps if s.name == "agent")
    assert first_round.payload is not None
    assert first_round.payload["content_dropped_chars"] == len(draft)


def test_a_good_draft_is_in_the_trace(tmp_path: Path) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": DONE})) as w:
        out = ask(w, "savol")
    draft = next(s.payload for s in out.trace.steps if s.name == "synthesize")
    assert draft == {"answer_type": "general", "commentary": "Natija kartada.", "asked_slots": []}


def test_the_answer_survives_a_broken_trace_table(tmp_path: Path) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": DONE})) as w:
        with w.engine.begin() as conn:
            conn.execute(text("DROP TABLE agent_steps"))
            conn.execute(text("DROP TABLE agent_runs"))
        out = ask(w, "savol")
        assert out.reply.status == "ok" and len(out.trace.steps) == 5
        assert w.app.state.agent.tracer.failures == 2


@pytest.mark.spec("REQ-060-15")
def test_playground_input_is_checked(tmp_path: Path) -> None:
    changes: tuple[dict[str, Any], ...] = (
        {"persona_id": "A"},
        {"persona_id": str(D)},
        {"message": ""},
        {"message": " \n"},
        {"message": "x" * 4097},
        {"lang": "kk"},
        {"session_id": "short"},
        {"session_id": "a b c d e f g"},
        {"user_id": D},
    )
    with ChatWorld(tmp_path) as w:
        for change in changes:
            resp = chat(w.client, **{"message": "x", **change})
            assert (resp.status_code, resp.json()["code"]) == (422, "invalid_request"), change
        assert count(w.engine, RUNS) == 0


def test_the_sample_questions_of_the_page_are_presets() -> None:
    """Over the budget they still get a full answer, but only if they match word for word."""
    source = (REPO_ROOT / "web/src/pages/playground/strings.ts").read_text("utf-8")
    samples = source.split("export const SAMPLES", 1)[1]
    for lang in ("ko", "uz", "ru", "en"):
        block = re.search(rf"\n  {lang}: \[(.*?)\]", samples, re.S)
        assert block is not None, lang
        names = [p and p.name for p in map(find_preset, re.findall(r'"([^"]+)"', block[1]))]
        assert names == ["my_opportunities", "compare_and_calendar", "fraud", None], lang


def test_remembered_playground_turns_are_limited_by_count(tmp_path: Path) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": DONE * 4})) as w:
        w.say(D, "savol")
        for number in range(3):
            ask(w, "savol", session_id=f"session-{number:04}")
        trim_turns(w.engine, SESSION_PREFIX, 2)
        keys = [t.session_key for t in w.turns()]
    assert keys == [f"telegram:{D}", *(f"{SESSION_PREFIX}D:session-000{n}" for n in (1, 2))]


# --- POST /agent/chat -------------------------------------------------------------------------


def post_agent(w: ChatWorld, body: dict[str, Any], user: int | None = D) -> Any:
    headers = {} if user is None else w.user(user)
    return w.client.post("/agent/chat", json=body, headers=headers)


@pytest.mark.spec("REQ-060-16")
def test_agent_chat_answers_the_user_of_the_init_data(tmp_path: Path) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": PROFILE})) as w:
        w.put_profile(D)
        resp = post_agent(w, {"message": "savol"})
        assert resp.status_code == 200
        out = AgentChatResponse.model_validate(resp.json())
        (run,) = rows(w.engine, RUNS)
        steps = rows(w.engine, STEPS)
    assert (out.status, out.lang) == ("ok", "uz")  # the language of the profile
    assert any("2026-09" in line for line in out.cards[0].lines)
    assert (run.trace_id, run.mode, run.channel) == (out.trace_id, "prod", "api")
    assert steps and all(s.payload is None and s.mode == "prod" for s in steps)
    assert str(D) not in str(run)


def test_agent_chat_errors(tmp_path: Path) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": DONE * 6})) as w:
        assert post_agent(w, {"message": "savol"}, user=None).status_code == 401
        for body in ({"message": " "}, {"message": "x", "lang": "kk"}, {"message": "x", "id": 1}):
            resp = post_agent(w, body)
            assert (resp.status_code, resp.json()["code"]) == (422, "invalid_request")
        for _ in range(6):
            assert post_agent(w, {"message": "savol", "lang": "ko"}).json()["lang"] == "ko"
        over = post_agent(w, {"message": "savol"})
        assert (over.status_code, over.json()["code"]) == (429, "rate_limited")
        # The same person is over the limit in the Telegram chat too.
        assert "[OFFLINE]" in str(w.say(D, "savol"))
        assert count(w.engine, RUNS, RUNS.c.channel == "api") == 6


@pytest.mark.parametrize("path", ["/agent/chat", "/playground/chat"])
def test_a_crashed_turn_leaves_an_error_trace(tmp_path: Path, path: str, monkeypatch: Any) -> None:
    with ChatWorld(tmp_path) as w:
        for service in (w.app.state.agent.users, w.app.state.agent.playground):

            def crash(request: Any) -> Any:
                request.trace.begin(BusinessDate(TODAY, "fixed"), REAL_NOW, "m")
                raise RuntimeError("bug")

            monkeypatch.setattr(service, "_answer", crash)
        client = TestClient(w.app, raise_server_exceptions=False)
        body = {"message": "savol"}
        if path == "/playground/chat":
            body |= {"persona_id": "D", "lang": "uz", "session_id": SESSION}
        assert client.post(path, json=body, headers=w.user(D)).status_code == 500
        (run,) = rows(w.engine, RUNS)
        assert (run.status, run.error_code) == ("error", "agent_error")


# --- Telegram ---------------------------------------------------------------------------------


@pytest.mark.spec("REQ-060-16")
@pytest.mark.parametrize(
    ("clock", "mode"),
    [
        pytest.param(None, "prod", marks=pytest.mark.spec("DT-060-27")),
        pytest.param("2027-07-04", "demo", marks=pytest.mark.spec("DT-060-28")),
    ],
)
def test_a_telegram_turn_is_traced(tmp_path: Path, clock: str | None, mode: str) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": DONE})) as w:
        w.set_clock(clock)
        w.say(D, f"savol {PASSPORT}")
        (run,) = rows(w.engine, RUNS)
        steps = rows(w.engine, STEPS)
    assert (run.mode, run.channel, run.status) == (mode, "telegram", "ok")
    assert str(D) not in str(run) and PASSPORT not in str(steps)
    payloads = [s.payload for s in steps if s.payload is not None]
    assert bool(payloads) == (mode == "demo")
    if mode == "demo":
        assert payloads[0]["text"].startswith("savol [")


NAME = "mening ismim Alisher Karimov"


@pytest.mark.spec("REQ-050-11")
@pytest.mark.spec("REQ-060-17")
@pytest.mark.spec("DT-060-27")
@pytest.mark.parametrize("channel", ["telegram", "api"])
@pytest.mark.parametrize(
    ("clock", "user", "mode"),
    [
        ("2027-07-04", OTHER, "prod"),  # a real person who writes during the demo
        ("2027-07-04", D, "demo"),
        (None, OTHER, "prod"),
        (None, D, "prod"),
    ],
)
def test_only_a_demo_account_with_a_demo_clock_is_demo(
    tmp_path: Path, clock: str | None, user: int, mode: str, channel: str
) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": PROFILE})) as w:
        w.allow_dm(OTHER)
        w.set_clock(clock)
        if channel == "telegram":
            assert w.say(user, f"savol: {NAME}")
        else:
            assert post_agent(w, {"message": f"savol: {NAME}"}, user).status_code == 200
        (run,) = rows(w.engine, RUNS)
        steps = rows(w.engine, STEPS)
        shown = w.client.get(f"/admin/agent/traces/{run.trace_id}", headers=w.admin()).text
    assert (run.mode, run.channel, run.status) == (mode, channel, "ok")
    assert run.business_date == TODAY
    assert len(steps) == 7 and {s.mode for s in steps} == {mode}
    if mode == "prod":
        assert [s.payload for s in steps] == [None] * 7
    assert (NAME in shown) == (mode == "demo")


@pytest.mark.spec("REQ-050-11")
def test_a_channel_that_says_nothing_about_the_user_gets_prod() -> None:
    trace = make_tracer().open(channel="telegram", session_key="k", lang="uz")
    trace.begin(BusinessDate(TODAY, "fixed"), REAL_NOW, "m")
    trace.step("guard", "input_guard", 0, payload={"text": NAME})
    trace.set_payload("input_guard", {"text": NAME})
    assert trace.detail().run.mode == "prod" and trace.steps[0].payload is None


# --- /admin/agent/* ---------------------------------------------------------------------------


@pytest.mark.spec("REQ-060-18")
@pytest.mark.spec("REQ-000-10")
@pytest.mark.parametrize("path", ["traces", "traces/abc", "metrics"])
def test_admin_agent_routes_need_the_admin_token(tmp_path: Path, path: str) -> None:
    with ChatWorld(tmp_path) as w:
        for headers in ({}, {"X-Admin-Token": "nope"}, w.user(D)):
            assert w.client.get(f"/admin/agent/{path}", headers=headers).status_code == 403


@pytest.mark.spec("REQ-060-18")
def test_admin_reads_traces_and_metrics(tmp_path: Path) -> None:
    with ChatWorld(tmp_path, TurnLlm({"savol": DONE * 2})) as w:
        w.say(D, "savol")
        mine = ask(w, "savol").trace

        def get(path: str) -> Any:
            return w.client.get(f"/admin/agent/{path}", headers=w.admin())

        runs = get("traces").json()
        assert {r["mode"] for r in runs} == {"prod", "playground"}
        assert [r["trace_id"] for r in get("traces?mode=playground").json()] == [mine.run.trace_id]
        assert len(get("traces?limit=1").json()) == 1
        for bad in (
            "traces?limit=0",
            "traces?limit=201",
            "traces?mode=x",
            "metrics?window_hours=0",
        ):
            assert get(bad).status_code == 422, bad
        shown = get(f"traces/{mine.run.trace_id}")
        assert AgentTraceDetail.model_validate(shown.json()) == mine
        real = next(r["trace_id"] for r in runs if r["mode"] == "prod")
        body = get(f"traces/{real}").json()
        assert all(s["payload"] is None for s in body["steps"])
        assert str(D) not in json.dumps(body) and "session_ref" not in json.dumps(body)
        missing = get("traces/none")
        assert (missing.status_code, missing.json()["code"]) == (404, "trace_not_found")
        metrics = get("metrics").json()
        assert (metrics["window_hours"], metrics["turns"]) == (24, 2)
        assert metrics["playground_budget"] == {
            "business_date": "2027-07-04",
            "live_count": 1,
            "daily_limit": 300,
            "used_ratio": 1 / 300,
        }


@pytest.mark.spec("REQ-070-11")
def test_a_conversation_is_loaded_up_to_its_trace(tmp_path: Path) -> None:
    llm = TurnLlm({f"savol-{n}": DONE * 2 for n in range(3)})
    with ChatWorld(tmp_path, llm) as w:
        ids = []
        for number in range(3):
            w.clock.set(REAL_NOW + dt.timedelta(minutes=number))
            ids.append(ask(w, f"savol-{number}").trace.run.trace_id)
        ask(w, "savol-0", session_id="session-other")
        found = load_conversation(w.engine, ids[1], turns=5)
        assert [t.run.trace_id for t in found] == ids[:2]
        assert [t.run.trace_id for t in load_conversation(w.engine, ids[2], turns=2)] == ids[1:]
        assert load_conversation(w.engine, "none", turns=2) == []
