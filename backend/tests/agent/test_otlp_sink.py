"""OTLP trace export (T-28; 060 REQ-060-16·17, DT-060-27·28). ``httpx.MockTransport`` only."""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.agent.otlp_sink import (
    CompositeTraceSink,
    OtlpTraceSink,
    basic_auth,
    bearer_auth,
    langfuse_endpoint,
    otlp_request,
)
from app.agent.tracing import (
    AgentRunRow,
    DbTraceSink,
    Tracer,
    TraceRecord,
    TurnTrace,
    create_trace_tables,
)
from app.core.clock import BusinessDate, FixedRealClock
from app.core.db import make_engine
from app.schemas.agent import AgentStep

NOW = dt.datetime(2027, 7, 4, 5, 0, 0, 123456, tzinfo=dt.UTC)
TODAY = dt.date(2027, 7, 4)
URL = langfuse_endpoint("https://langfuse.test/")
USER_TEXT = "Mening ismim Aziza, 80 ball oldim"
SECRET = "qwen-secret-value-1"
PASSPORT = "AA1234567"


class Receiver:
    """An OTLP receiver. ``answer`` is a response or an exception class of httpx."""

    def __init__(self, answer: Any = None) -> None:
        self.answer = answer or httpx.Response(200, json={})
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.answer, type):
            raise self.answer(f"failed with {SECRET}", request=request)
        return self.answer

    def sink(self, **kw: Any) -> OtlpTraceSink:
        client = httpx.Client(transport=httpx.MockTransport(self))
        return OtlpTraceSink(URL, http_client=client, **kw)


def tracer(*sinks: Any) -> Tracer:
    return Tracer(sinks, key="k", prompt_version="v1", secret_values=[SECRET])


def turn(trc: Tracer, mode: str) -> TurnTrace:
    trace = trc.open(channel="api", session_key="user-7001", lang="uz", mode=mode)  # type: ignore[arg-type]
    trace.begin(BusinessDate(TODAY, "system"), NOW, "qwen-test")
    trace.step("guard", "input_guard", 0, duration_ms=2, payload={"text": USER_TEXT})
    trace.step(
        "llm",
        "agent",
        1,
        duration_ms=300,
        attrs={
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": "qwen-test",
            "gen_ai.usage.input_tokens": 90,
            "gen_ai.usage.output_tokens": 10,
        },
        payload={"tool_calls": [{"name": "simulate_eligibility", "arguments": {"note": PASSPORT}}]},
    )
    trace.step(
        "tool",
        "simulate_eligibility",
        1,
        duration_ms=5,
        status="error",
        attrs={"gen_ai.tool.name": "simulate_eligibility", "error.type": "tool_failed"},
        payload={"arguments": {"note": f"{PASSPORT} {SECRET}"}, "result": {"big": "x" * 5000}},
    )
    trace.close(None)
    return trace


def record(mode: str) -> TraceRecord:
    return turn(tracer(), mode).record()


def spans(body: dict[str, Any]) -> list[dict[str, Any]]:
    (resource,) = body["resourceSpans"]
    (scope,) = resource["scopeSpans"]
    return scope["spans"]


def attrs(span: dict[str, Any]) -> dict[str, Any]:
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


@pytest.mark.spec("REQ-060-16")
def test_otlp_json_and_gen_ai_attributes() -> None:
    body = otlp_request(record("playground"))
    assert body["resourceSpans"][0]["resource"]["attributes"] == [
        {"key": "service.name", "value": {"stringValue": "uz-agents"}}
    ]
    root, guard, llm, tool = spans(body)
    for span in (root, guard, llm, tool):
        assert re.fullmatch(r"[0-9a-f]{32}", span["traceId"])
        assert re.fullmatch(r"[0-9a-f]{16}", span["spanId"])
        assert isinstance(span["startTimeUnixNano"], str)
        assert int(span["endTimeUnixNano"]) >= int(span["startTimeUnixNano"])
    assert len({s["traceId"] for s in (root, guard, llm, tool)}) == 1
    assert len({s["spanId"] for s in (root, guard, llm, tool)}) == 4
    assert "parentSpanId" not in root
    assert {s["parentSpanId"] for s in (guard, llm, tool)} == {root["spanId"]}

    assert int(root["startTimeUnixNano"]) == 1814677200_123456000
    assert int(llm["startTimeUnixNano"]) - int(root["startTimeUnixNano"]) == 2_000_000
    assert int(llm["endTimeUnixNano"]) - int(llm["startTimeUnixNano"]) == 300_000_000
    assert int(root["endTimeUnixNano"]) >= int(tool["endTimeUnixNano"])

    assert llm["kind"] == 3 and tool["kind"] == 1
    assert (llm["status"], tool["status"]) == ({"code": 1}, {"code": 2})
    assert {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "90"}} in llm["attributes"]
    values = attrs(llm)
    assert values["gen_ai.system"] == "qwen"
    assert values["gen_ai.operation.name"] == "chat"
    assert values["gen_ai.request.model"] == "qwen-test"
    assert values["gen_ai.usage.output_tokens"] == "10"
    assert not [k for k in attrs(root) if k.startswith("gen_ai.usage")]  # no double counting


@pytest.mark.spec("REQ-060-17")
@pytest.mark.spec("DT-060-27")
def test_prod_sends_no_text_even_if_the_record_has_some() -> None:
    clean = record("prod")
    assert all(s.payload is None for s in clean.steps)
    leaky = AgentStep(  # what TurnTrace would never make
        seq=9,
        round_seq=1,
        kind="llm",
        name="synthesize",
        status="ok",
        duration_ms=1,
        attrs={
            "gen_ai.request.model": USER_TEXT,  # allowed name, but not a code
            "app.guard_flags": ["pii_phone"],
            "app.note": "Aziza",
            "gen_ai.prompt": USER_TEXT,
        },
        payload={"text": USER_TEXT, "commentary": "LLM-DRAFT"},
    )
    receiver = Receiver()
    sink = receiver.sink()
    sink.finish(TraceRecord(clean.run, clean.session_ref, (*clean.steps, leaky)))
    assert sink.flush(5) and sink.failures == 0
    (request,) = receiver.requests
    raw = request.content.decode()
    for text in ("Aziza", "ball", "LLM-DRAFT", "user-7001", PASSPORT, "langfuse.observation"):
        assert text not in raw
    root, *steps = spans(json.loads(raw))
    assert attrs(root)["session.id"] == clean.session_ref and len(clean.session_ref) == 32
    assert "app.lang" not in attrs(root) and "app.answer_type" not in attrs(root)
    assert "gen_ai.request.model" not in attrs(steps[-1])
    assert attrs(steps[-1])["app.guard_flags"] == {"values": [{"stringValue": "pii_phone"}]}
    assert attrs(steps[1])["gen_ai.usage.input_tokens"] == "90"  # counts are kept


@pytest.mark.spec("DT-060-28")
@pytest.mark.parametrize("mode", ["demo", "playground", "eval"])
def test_other_modes_send_masked_and_cut_payloads(mode: str) -> None:
    source = record(mode)
    # Unmasked on purpose: the sink must not rely on who made the record.
    raw_tool = source.steps[2].model_copy(
        update={"payload": {"arguments": f"{PASSPORT} {SECRET}", "result": "x" * 5000}}
    )
    receiver = Receiver()
    sink = receiver.sink(secret_values=[SECRET])
    sink.finish(TraceRecord(source.run, source.session_ref, (*source.steps[:2], raw_tool)))
    assert sink.flush(5)
    raw = receiver.requests[0].content.decode()
    assert PASSPORT not in raw and SECRET not in raw and "x" * 2001 not in raw
    _, guard, _, tool = spans(json.loads(raw))
    assert json.loads(attrs(guard)["langfuse.observation.input"])["text"] == USER_TEXT
    assert "[PASSPORT]" in attrs(tool)["langfuse.observation.input"]
    assert json.loads(attrs(tool)["langfuse.observation.output"])["truncated"] is True


def test_langfuse_endpoint_and_auth_headers() -> None:
    receiver = Receiver()
    sink = receiver.sink(headers=basic_auth("pk-lf-1", "sk-lf-2"))
    sink.finish(record("demo"))
    assert sink.flush(5)
    (request,) = receiver.requests
    assert request.method == "POST"
    assert str(request.url) == "https://langfuse.test/api/public/otel/v1/traces"
    assert request.headers["content-type"] == "application/json"
    scheme, token = request.headers["authorization"].split()
    assert scheme == "Basic" and base64.b64decode(token) == b"pk-lf-1:sk-lf-2"
    assert bearer_auth("t") == {"Authorization": "Bearer t"}
    assert "sk-lf-2" not in repr(sink) and token not in repr(sink)


@pytest.mark.spec("REQ-060-16")
@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (httpx.ReadTimeout, "ReadTimeout"),
        (httpx.ConnectError, "ConnectError"),
        (httpx.Response(401, text=SECRET), "http_401"),
        (httpx.Response(307, headers={"location": "https://evil.test/"}), "http_307"),
        (httpx.Response(200, json={"partialSuccess": {"rejectedSpans": "2"}}), "partial_success"),
    ],
)
def test_a_failed_export_is_only_counted(
    answer: Any, reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    receiver = Receiver(answer)
    sink = receiver.sink(headers=bearer_auth(SECRET))
    trc = tracer(sink)
    with caplog.at_level(logging.ERROR):
        trc.store(turn(trc, "demo"))
        trc.store(turn(trc, "demo"))  # the worker survived the first one
        assert sink.flush(5)
    assert sink.failures == 2 and len(receiver.requests) == 2 and trc.failures == 0
    assert f"error={reason}" in caplog.text
    assert SECRET not in caplog.text and "Aziza" not in caplog.text


@pytest.mark.spec("REQ-060-16")
def test_a_slow_receiver_does_not_hold_the_turn() -> None:
    gate, entered = threading.Event(), threading.Event()

    def slow(_request: httpx.Request) -> httpx.Response:
        entered.set()
        gate.wait(10)
        return httpx.Response(200)

    client = httpx.Client(transport=httpx.MockTransport(slow))
    sink = OtlpTraceSink(URL, http_client=client, queue_max=1)
    one = record("prod")
    try:
        started = time.monotonic()
        sink.finish(one)
        assert entered.wait(5)
        sink.finish(one)  # waits in the queue
        sink.finish(one)  # full: dropped and counted
        assert time.monotonic() - started < 5
        assert sink.failures == 1
        assert sink.flush(0.01) is False
    finally:
        gate.set()
    assert sink.flush(5) and sink.failures == 1


def test_composite_keeps_the_database_when_another_sink_breaks(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    class Broken:
        def start(self, record: TraceRecord) -> None:
            raise RuntimeError(USER_TEXT)

        finish = start

    engine = make_engine(f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    create_trace_tables(engine)
    receiver = Receiver()
    otlp = receiver.sink()
    both = CompositeTraceSink([Broken(), DbTraceSink(engine, FixedRealClock(NOW)), otlp])
    trc = tracer(both)
    trc.store(turn(trc, "prod"))
    assert otlp.flush(5)
    with engine.connect() as conn:
        stored = conn.execute(select(AgentRunRow.__table__)).all()  # type: ignore[attr-defined]
    engine.dispose()
    assert [row.status for row in stored] == ["error"]
    assert len(receiver.requests) == 1
    assert both.failures == 2 and trc.failures == 0
    assert "error=RuntimeError" in caplog.text and "Aziza" not in caplog.text
