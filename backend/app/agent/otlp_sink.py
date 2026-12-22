"""Traces to any OTLP/HTTP receiver, Langfuse included (T-28, ADR-0006 D7, REQ-060-16~18).

:class:`OtlpTraceSink` turns a finished :class:`~app.agent.tracing.TraceRecord` into one OTLP JSON
request (``resourceSpans -> scopeSpans -> spans``): a root span for the turn and a child for each
step, with the OTel GenAI attribute names. There is no OTel or Langfuse SDK behind it, the format
is a stable public contract and ``httpx`` is already here.

* **Privacy.** A ``prod`` trace has no text. Its attributes come from an allow list
  (:data:`PROD_STEP_ATTRS`) and their values must look like codes or counts; the payload is not
  even read, whatever the record holds. Other modes send the payload masked and cut by
  :func:`~app.agent.tracing.safe_payload`. ``session_ref`` is the daily HMAC, never a user id.
* **A turn never waits or fails.** ``finish`` puts the record in a bounded queue and returns. A
  daemon thread sends it. A full queue, a timeout, an error status or a record that cannot be
  serialized is counted in ``failures`` and logged with a class name or a status code only: URLs,
  headers and bodies stay out of the logs. Nothing is retried, ``agent_runs`` is the record that
  counts.

Steps store durations, not start times. They run one after another, so a child starts where the
one before it ended. Gaps between steps therefore show up at the end of the root span.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import queue
import re
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import httpx

from app.agent.tracing import TraceRecord, TraceSink, safe_payload
from app.core.logging import SecretMasker
from app.schemas.agent import AgentStep

__all__ = [
    "LANGFUSE_OTLP_PATH",
    "PROD_STEP_ATTRS",
    "CompositeTraceSink",
    "OtlpTraceSink",
    "basic_auth",
    "bearer_auth",
    "langfuse_endpoint",
    "otlp_request",
]

logger = logging.getLogger("app.agent.otlp")

LANGFUSE_OTLP_PATH = "/api/public/otel/v1/traces"
OTLP_TIMEOUT_SECONDS = 5.0
QUEUE_MAX = 200

SERVICE_NAME = "uz-agents"
GEN_AI_SYSTEM = "qwen"
"""``gen_ai.system``: who made the model. There is no well-known value for Qwen."""

PROD_STEP_ATTRS = frozenset(
    {
        "gen_ai.operation.name",
        "gen_ai.request.model",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        "gen_ai.output.type",
        "gen_ai.tool.name",
        "error.type",
        "app.cached_tokens",
        "app.reasoning_chars",
        "app.tool_calls",
        "app.guard_flags",
        "app.status",
    }
)
"""All that a ``prod`` step may send besides its name, status and duration."""

_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,119}")
_SPAN_KIND_INTERNAL, _SPAN_KIND_CLIENT = 1, 3
_STATUS_OK, _STATUS_ERROR = 1, 2
_FAILED_RUNS = frozenset({"error", "abandoned"})
_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)


# --- headers ----------------------------------------------------------------------------------


def basic_auth(public_key: str, secret_key: str) -> dict[str, str]:
    """Langfuse: the project's public key is the user, its secret key the password."""
    token = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def bearer_auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def langfuse_endpoint(host: str) -> str:
    """``https://cloud.langfuse.com`` -> its OTLP traces URL."""
    return host.rstrip("/") + LANGFUSE_OTLP_PATH


# --- OTLP JSON --------------------------------------------------------------------------------


def _any_value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):  # before int: True is an int
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}  # int64 is a string in OTLP JSON
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, list | tuple):
        return {"arrayValue": {"values": [_any_value(v) for v in value]}}
    return {"stringValue": str(value)}


def _attributes(values: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [{"key": k, "value": _any_value(v)} for k, v in values.items() if v is not None]


def _is_code(value: Any) -> bool:
    """Counts, flags and machine codes. A sentence has a space and does not pass."""
    if isinstance(value, str):
        return _CODE.fullmatch(value) is not None
    if isinstance(value, list | tuple):
        return all(_is_code(v) for v in value)
    return isinstance(value, bool | int | float)


def _unix_nano(at: dt.datetime) -> int:
    return (at - _EPOCH) // dt.timedelta(microseconds=1) * 1000


def _span_id(trace_id: str, part: str) -> str:
    """8 bytes, the same for the same step."""
    return hashlib.sha256(f"{trace_id}|{part}".encode()).hexdigest()[:16]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _payload_attrs(step: AgentStep, masker: SecretMasker) -> dict[str, str]:
    """Langfuse shows these two as the input and output of an observation."""
    if step.payload is None:
        return {}
    payload = safe_payload(step.payload, masker)  # again: this copy leaves our database
    asked = {k: v for k, v in payload.items() if k in ("arguments", "text")}
    answered = {k: v for k, v in payload.items() if k not in asked}
    attrs = {}
    if asked:
        attrs["langfuse.observation.input"] = _json(asked)
    if answered:
        attrs["langfuse.observation.output"] = _json(answered)
    return attrs


def _step_attrs(step: AgentStep, *, prod: bool, system: str, masker: SecretMasker) -> dict:
    values: dict[str, Any] = {"app.step.kind": step.kind, "app.round_seq": step.round_seq}
    if step.kind == "llm":
        values["gen_ai.system"] = system
    if prod:
        kept = {k: v for k, v in step.attrs.items() if k in PROD_STEP_ATTRS and _is_code(v)}
        return values | kept
    return values | safe_payload(step.attrs, masker) | _payload_attrs(step, masker)


def otlp_request(
    record: TraceRecord,
    *,
    service_name: str = SERVICE_NAME,
    system: str = GEN_AI_SYSTEM,
    masker: SecretMasker | None = None,
) -> dict[str, Any]:
    """The ``ExportTraceServiceRequest`` of one finished turn, as JSON data."""
    run, masker = record.run, masker or SecretMasker()
    prod = run.mode == "prod"
    root_id = _span_id(run.trace_id, "root")
    started = _unix_nano(run.started_at)

    children, at = [], started
    for step in record.steps:
        end = at + step.duration_ms * 1_000_000
        children.append(
            {
                "traceId": run.trace_id,
                "spanId": _span_id(run.trace_id, str(step.seq)),
                "parentSpanId": root_id,
                "name": step.name,
                "kind": _SPAN_KIND_CLIENT if step.kind == "llm" else _SPAN_KIND_INTERNAL,
                "startTimeUnixNano": str(at),
                "endTimeUnixNano": str(end),
                "attributes": _attributes(
                    _step_attrs(step, prod=prod, system=system, masker=masker)
                    | {"app.step.status": step.status}
                ),
                # ``blocked`` is a guard doing its job, not a failure.
                "status": {"code": _STATUS_ERROR if step.status == "error" else _STATUS_OK},
            }
        )
        at = end

    usage = run.usage
    root_attrs: dict[str, Any] = {
        "session.id": record.session_ref,
        "langfuse.environment": run.mode,
        "app.mode": run.mode,
        "app.status": run.status,
        "app.guard_flags": list(run.guard_flags),
        "app.prompt_version": run.prompt_version,
        "error.type": run.error_code,
        # Not ``gen_ai.usage.*``: a receiver would add the turn to its own LLM calls.
        "app.usage.input_tokens": usage.input_tokens,
        "app.usage.output_tokens": usage.output_tokens,
        "app.usage.cached_tokens": usage.cached_tokens,
        "app.usage.reasoning_chars": usage.reasoning_chars,
        "app.llm_ms": usage.llm_ms,
        "app.tool_ms": usage.tool_ms,
        "app.guard_ms": usage.guard_ms,
    }
    if not prod:
        root_attrs |= {
            "app.channel": run.channel,
            "app.lang": run.lang,
            "app.business_date": run.business_date.isoformat(),
            "app.answer_type": run.answer_type,
        }
    root = {
        "traceId": run.trace_id,
        "spanId": root_id,
        "name": "agent_turn",
        "kind": _SPAN_KIND_INTERNAL,
        "startTimeUnixNano": str(started),
        "endTimeUnixNano": str(max(at, started + (run.total_ms or 0) * 1_000_000)),
        "attributes": _attributes(root_attrs),
        "status": {"code": _STATUS_ERROR if run.status in _FAILED_RUNS else _STATUS_OK},
    }
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": _attributes({"service.name": service_name})},
                "scopeSpans": [{"scope": {"name": "app.agent"}, "spans": [root, *children]}],
            }
        ]
    }


# --- sinks ------------------------------------------------------------------------------------


class OtlpTraceSink:
    """A :class:`~app.agent.tracing.TraceSink` that posts finished turns to ``endpoint``.

    ``endpoint`` is the full URL (:func:`langfuse_endpoint`), ``headers`` come from
    :func:`basic_auth` or :func:`bearer_auth`. ``http_client`` replaces the client in tests.
    """

    def __init__(
        self,
        endpoint: str,
        *,
        headers: Mapping[str, str] | None = None,
        secret_values: Iterable[str] = (),
        service_name: str = SERVICE_NAME,
        system: str = GEN_AI_SYSTEM,
        timeout: float = OTLP_TIMEOUT_SECONDS,
        queue_max: int = QUEUE_MAX,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._endpoint = endpoint
        self._headers = {**(headers or {}), "Content-Type": "application/json"}
        self._masker = SecretMasker(secret_values)
        self._service_name = service_name
        self._system = system
        self._timeout = timeout
        self._client = http_client
        self._queue: queue.Queue[TraceRecord] = queue.Queue(maxsize=queue_max)
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self.failures = 0
        """Traces that did not arrive since the start of the process."""

    def __repr__(self) -> str:  # neither the URL nor the key
        return f"OtlpTraceSink(failures={self.failures})"

    def start(self, record: TraceRecord) -> None:
        """Nothing: OTLP has no unfinished spans."""

    def finish(self, record: TraceRecord) -> None:
        """Queue the trace. Never blocks and never raises."""
        try:
            self._ensure_worker()
            self._queue.put_nowait(record)
        except Exception as exc:  # queue.Full, or no thread could be started
            self._failed(type(exc).__name__)

    def flush(self, timeout: float) -> bool:
        """Wait until everything queued was sent or has failed. For shutdown and tests."""
        deadline = time.monotonic() + timeout
        with self._queue.all_tasks_done:
            while self._queue.unfinished_tasks:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._queue.all_tasks_done.wait(left)
        return True

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="otlp-traces", daemon=True)
                self._worker.start()

    def _run(self) -> None:
        while True:
            record = self._queue.get()
            try:
                self._send(record)
            except Exception as exc:  # class name only: it can repeat the URL or a payload
                self._failed(type(exc).__name__)
            finally:
                self._queue.task_done()

    def _send(self, record: TraceRecord) -> None:
        body = otlp_request(
            record, service_name=self._service_name, system=self._system, masker=self._masker
        )
        content = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        if self._client is None:
            self._client = httpx.Client()
        response = self._client.post(
            self._endpoint,
            content=content,
            headers=self._headers,
            timeout=self._timeout,
            follow_redirects=False,  # the key goes to the configured host only
        )
        if not response.is_success:
            self._failed(f"http_{response.status_code}")
        elif _rejected(response):
            self._failed("partial_success")

    def _failed(self, reason: str) -> None:
        with self._lock:
            self.failures += 1
        logger.error("agent_trace_export_failed error=%s", reason)


def _rejected(response: httpx.Response) -> bool:
    """A 200 can still say that spans were refused (OTLP ``partialSuccess``)."""
    try:
        return int(response.json()["partialSuccess"]["rejectedSpans"]) > 0
    except (ValueError, KeyError, TypeError):  # empty, protobuf or ``{}``: all accepted
        return False


class CompositeTraceSink:
    """Several sinks as one, e.g. ``CompositeTraceSink([DbTraceSink(...), OtlpTraceSink(...)])``.

    Each sink gets every event even if one before it raised. Errors are counted and logged with
    their class name, as :class:`~app.agent.tracing.Tracer` does for its own sinks.
    """

    def __init__(self, sinks: Sequence[TraceSink]) -> None:
        self._sinks = tuple(sinks)
        self.failures = 0

    def start(self, record: TraceRecord) -> None:
        self._each("start", record)

    def finish(self, record: TraceRecord) -> None:
        self._each("finish", record)

    def _each(self, event: str, record: TraceRecord) -> None:
        for sink in self._sinks:
            try:
                getattr(sink, event)(record)
            except Exception as exc:
                self.failures += 1
                logger.error(
                    "agent_trace_write_failed sink=%s event=%s error=%s",
                    type(sink).__name__,
                    event,
                    type(exc).__name__,
                )
