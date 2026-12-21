"""What happened inside a turn: ``agent_runs`` and ``agent_steps`` (060 REQ-060-16~18,
DT-060-27·28).

A turn writes to the database twice. :meth:`TurnTrace.begin` stores one ``running`` row, so that
a crash leaves something behind. The spans stay in memory until the answer is out, and
:meth:`Tracer.store` then writes them all in one transaction. A write that fails is counted and
logged; it never costs the user an answer.

What must not be in a trace is kept out in layers:

* **The user.** ``session_ref`` is an HMAC with a key that changes every day (:func:`daily_hmac`).
  Neither a user id nor an IP address is stored, and nobody can link two days.
* **Text of real users.** In ``prod`` a span has no ``payload``: :class:`TurnTrace` drops it, and
  the database refuses it (``CHECK (mode <> 'prod' OR payload IS NULL)``). ``agent_steps`` repeats
  ``mode`` because a CHECK sees one table only. The foreign key covers ``(trace_id, mode)``, so a
  step cannot claim another mode than its run.
* **Who is synthetic.** A user of the bot or the mini app is ``demo`` only if the channel says that
  they are one of ``DEMO_TELEGRAM_IDS``. With a demo clock everybody else stays ``prod``: a name in
  a message is nothing that the masking below would find (REQ-050-11).
* **Personal numbers and secrets.** In the other modes a payload is masked first and then cut to
  2,000 characters, as a cut could leave half a number that no pattern recognises.

``attrs`` follow the OTel GenAI names where there is one, else they start with ``app.``. They hold
codes and counts, never text of a user or of the LLM, because ``prod`` keeps them.

Importing this module does not import LangGraph.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import logging
import math
import re
import secrets
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, get_args

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    Date,
    Engine,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    and_,
    delete,
    insert,
    or_,
    select,
    update,
)
from sqlmodel import Field, SQLModel

from app.agent.input_guard import mask_pii, strip_invisible
from app.core.clock import BusinessDate, RealClock, tashkent_date
from app.core.logging import SecretMasker
from app.notify.store import UtcDateTime
from app.schemas.agent import (
    AgentChannel,
    AgentMode,
    AgentRunSummary,
    AgentStep,
    AgentStepKind,
    AgentStepStatus,
    AgentTraceDetail,
    AgentUsage,
)
from app.schemas.common import Lang

if TYPE_CHECKING:
    from app.agent.chat import TurnResult

__all__ = [
    "KEEP_RUNS",
    "KEEP_PROD_RUNS",
    "KEEP_PROD_STEPS",
    "PAYLOAD_MAX_CHARS",
    "PAYLOAD_MAX_DEPTH",
    "AgentRunRow",
    "AgentStepRow",
    "create_trace_tables",
    "daily_hmac",
    "machine_code",
    "safe_payload",
    "usage_to_row",
    "usage_from_row",
    "NO_TRACE",
    "StepRecorder",
    "TurnTrace",
    "TraceRecord",
    "TraceSink",
    "DbTraceSink",
    "JsonLogTraceSink",
    "Tracer",
    "list_runs",
    "load_trace",
    "load_conversation",
]

logger = logging.getLogger("app.agent.tracing")

KEEP_RUNS = 1000
"""Newest runs kept of each mode but ``prod`` (REQ-060-18). A count and not an age: the public
Playground decides how many there are, the 500 MB of the free database do not grow with it."""

KEEP_PROD_STEPS = dt.timedelta(days=14)
KEEP_PROD_RUNS = dt.timedelta(days=90)

PAYLOAD_MAX_CHARS = 2000
"""Of the payload's JSON text (DT-060-28)."""

PAYLOAD_MAX_DEPTH = 8
"""Objects and lists inside each other. An LLM can nest its arguments as deep as it likes, and a
JSON encoder gives up at some depth. Our own payloads need 5."""

_MODES: tuple[AgentMode, ...] = get_args(AgentMode)


# --- tables -----------------------------------------------------------------------------------


class AgentRunRow(SQLModel, table=True):
    """``agent_runs`` (060 §3.2): one turn."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        UniqueConstraint("trace_id", "mode", name="uq_agent_runs_trace_mode"),
        CheckConstraint(f"mode IN {_MODES!r}", name="ck_agent_runs_mode"),
        Index("ix_agent_runs_mode_started", "mode", "started_at"),
        Index("ix_agent_runs_started", "started_at"),
    )

    trace_id: str = Field(sa_column=Column(String(32), primary_key=True))
    started_at: dt.datetime = Field(sa_column=Column(UtcDateTime(), nullable=False))
    mode: str = Field(sa_column=Column(String(10), nullable=False))
    channel: str = Field(sa_column=Column(String(10), nullable=False))
    session_ref: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    business_date: dt.date = Field(sa_column=Column(Date, nullable=False))
    lang: str = Field(sa_column=Column(String(2), nullable=False))
    model: str = Field(sa_column=Column(String(120), nullable=False))
    prompt_version: str = Field(sa_column=Column(String(60), nullable=False))
    status: str = Field(sa_column=Column(String(20), nullable=False, index=True))
    answer_type: str | None = Field(default=None, sa_column=Column(String(16), nullable=True))
    guard_flags: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    error_code: str | None = Field(default=None, sa_column=Column(String(40), nullable=True))
    total_ms: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    usage: dict[str, int] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))


class AgentStepRow(SQLModel, table=True):
    """``agent_steps`` (060 §3.2): one span of a turn."""

    __tablename__ = "agent_steps"
    __table_args__ = (
        ForeignKeyConstraint(
            ["trace_id", "mode"],
            ["agent_runs.trace_id", "agent_runs.mode"],
            name="fk_agent_steps_run",
            ondelete="CASCADE",
        ),
        CheckConstraint("mode <> 'prod' OR payload IS NULL", name="ck_agent_steps_prod_payload"),
        Index("ix_agent_steps_trace", "trace_id", "seq"),
    )

    id: int | None = Field(default=None, primary_key=True)
    trace_id: str = Field(sa_column=Column(String(32), nullable=False))
    mode: str = Field(sa_column=Column(String(10), nullable=False))
    seq: int = Field(sa_column=Column(Integer, nullable=False))
    round_seq: int = Field(sa_column=Column(Integer, nullable=False))
    kind: str = Field(sa_column=Column(String(8), nullable=False))
    name: str = Field(sa_column=Column(String(64), nullable=False))
    status: str = Field(sa_column=Column(String(8), nullable=False))
    duration_ms: int = Field(sa_column=Column(Integer, nullable=False))
    attrs: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    payload: dict[str, Any] | None = Field(
        # Without ``none_as_null`` a missing payload is stored as JSON ``null``, which IS NOT NULL.
        default=None,
        sa_column=Column(JSON(none_as_null=True), nullable=True),
    )


_RUNS = AgentRunRow.__table__  # type: ignore[attr-defined]
_STEPS = AgentStepRow.__table__  # type: ignore[attr-defined]


def create_trace_tables(engine: Engine) -> None:
    SQLModel.metadata.create_all(engine, tables=[_RUNS, _STEPS])


# --- what may be stored -----------------------------------------------------------------------


def daily_hmac(key: str, purpose: str, day: dt.date, value: str) -> str:
    """A reference to ``value`` that cannot be turned back or compared with another day's."""
    if not key:
        raise ValueError("a trace needs TRACE_HMAC_KEY or ADMIN_TOKEN")
    day_key = hmac.new(key.encode(), f"{purpose}|{day.isoformat()}".encode(), hashlib.sha256)
    return hmac.new(day_key.digest(), value.encode(), hashlib.sha256).hexdigest()[:32]


def machine_code(name: str) -> str:
    """``APITimeoutError`` as ``api_timeout_error``. Nothing but a code can come out of this."""
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name).lower()
    return re.sub(r"[^a-z0-9]+", "_", snake).lstrip("_0123456789")[:40].rstrip("_") or "error"


def _mask(value: Any, masker: SecretMasker, depth: int = 0) -> Any:
    """``value`` with every string, number and key masked. An LLM can send a PINFL as a number.

    What comes out is always JSON: ``NaN`` and the infinities, which PostgreSQL refuses, become
    text, and what is deeper than :data:`PAYLOAD_MAX_DEPTH` becomes ``"…"``."""
    if isinstance(value, str):
        return mask_pii(masker.mask(strip_invisible(value)))[0]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float) and not math.isfinite(value):
        return "NaN" if math.isnan(value) else "Infinity" if value > 0 else "-Infinity"
    if isinstance(value, int | float):
        plain = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
        masked = mask_pii(masker.mask(plain))[0]
        return value if masked == plain else masked
    if isinstance(value, Mapping | Iterable) and depth >= PAYLOAD_MAX_DEPTH:
        return "…"
    if isinstance(value, Mapping):
        return {_mask(str(k), masker): _mask(v, masker, depth + 1) for k, v in value.items()}
    if isinstance(value, Iterable):
        return [_mask(v, masker, depth + 1) for v in value]
    return type(value).__name__


def _shorten(value: Any, chars: int, items: int) -> Any:
    if isinstance(value, str):
        return value if len(value) <= chars else value[:chars] + "…"
    if isinstance(value, dict):
        return {
            _shorten(k, chars, items): _shorten(v, chars, items)
            for k, v in list(value.items())[:items]
        }
    if isinstance(value, list):
        return [_shorten(v, chars, items) for v in value[:items]]
    return value


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False))


def safe_payload(payload: Mapping[str, Any], masker: SecretMasker) -> dict[str, Any]:
    """``payload`` masked, then cut to :data:`PAYLOAD_MAX_CHARS`. A cut one keeps its shape, with
    shorter texts and lists, and says ``"truncated": true``."""
    masked = _mask(payload, masker)
    if _size(masked) <= PAYLOAD_MAX_CHARS:
        return masked
    for chars, items in ((1200, 20), (400, 20), (150, 12), (60, 8), (30, 4)):
        short = {**_shorten(masked, chars, items), "truncated": True}
        if _size(short) <= PAYLOAD_MAX_CHARS:
            return short
    return {"truncated": True}


# --- one turn ---------------------------------------------------------------------------------


class StepRecorder:
    """Where the graph reports its spans. This one forgets them: a turn without a trace."""

    def clock(self) -> float:
        """Read it before the work of a span, and give the value to :meth:`step`."""
        return 0.0

    def step(
        self,
        kind: AgentStepKind,
        name: str,
        round_seq: int,
        *,
        started: float | None = None,
        duration_ms: int | None = None,
        status: AgentStepStatus = "ok",
        attrs: Mapping[str, Any] | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> None:
        """Report a finished span, with ``started`` or with its measured ``duration_ms``. It never
        raises."""

    def set_payload(self, name: str, payload: Mapping[str, Any]) -> None:
        """Give the last span called ``name`` its payload, if only a later span can tell whether
        it may be shown. It never raises."""


NO_TRACE = StepRecorder()


@dataclass(frozen=True)
class TraceRecord:
    """What a sink gets. ``steps`` is empty while the turn runs."""

    run: AgentRunSummary
    session_ref: str
    steps: tuple[AgentStep, ...] = ()


class TurnTrace(StepRecorder):
    """The trace of one turn. Made by :meth:`Tracer.open`, used by one turn at a time.

    The channel opens it, :class:`~app.agent.chat.ChatAgent` begins it with the turn's own date,
    the graph adds spans, :class:`~app.agent.service.AgentService` closes it with the result, and
    the channel stores it when the answer is out.
    """

    def __init__(
        self,
        tracer: Tracer,
        *,
        channel: AgentChannel,
        session_key: str,
        lang: Lang,
        mode: AgentMode | None,
        synthetic_user: bool,
        attrs: Mapping[str, Any],
    ) -> None:
        self.trace_id = secrets.token_hex(16)  # the size of an OTel trace id
        self._tracer = tracer
        self._channel = channel
        self._session_key = session_key
        self._lang = lang
        self._mode = mode
        self._synthetic_user = synthetic_user
        self._attrs = dict(attrs)
        self._opened = tracer.timer()
        self._first_round = 0
        self.run: AgentRunSummary | None = None
        self.session_ref = ""
        self.steps: list[AgentStep] = []

    def clock(self) -> float:
        return self._tracer.timer()

    def _since(self, started: float) -> int:
        return max(0, round((self.clock() - started) * 1000))

    def begin(self, date: BusinessDate, now: dt.datetime, model: str) -> None:
        """The turn starts, on the date that its tools will use. Called again when the turn is
        run a second time (another LLM, or none): the new rounds are counted on."""
        if self.run is not None:
            if self.steps:
                self._first_round = max(step.round_seq for step in self.steps) + 1
            return
        demo = date.demo_mode and self._synthetic_user  # REQ-050-11
        mode = self._mode or ("demo" if demo else "prod")
        # The real day is part of it too: a demo clock can stand on one date for weeks.
        purpose = f"session|{tashkent_date(now).isoformat()}"
        self.session_ref = daily_hmac(
            self._tracer.key, purpose, date.today, f"{self._channel}|{self._session_key}"
        )
        self.run = AgentRunSummary(
            trace_id=self.trace_id,
            started_at=now,
            mode=mode,
            channel=self._channel,
            business_date=date.today,
            lang=self._lang,
            model=model[:120],
            prompt_version=self._tracer.prompt_version,
            status="running",
            answer_type=None,
            guard_flags=[],
            error_code=None,
            total_ms=None,
            usage=AgentUsage(),
        )
        self._tracer.started(self.record())

    def step(
        self,
        kind: AgentStepKind,
        name: str,
        round_seq: int,
        *,
        started: float | None = None,
        duration_ms: int | None = None,
        status: AgentStepStatus = "ok",
        attrs: Mapping[str, Any] | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> None:
        try:
            if duration_ms is None:
                duration_ms = self._since(started) if started is not None else 0
            self.steps.append(
                AgentStep(
                    seq=len(self.steps),
                    round_seq=self._first_round + round_seq,
                    kind=kind,
                    name=name,
                    status=status,
                    duration_ms=duration_ms,
                    attrs={**(self._attrs if not self.steps else {}), **(attrs or {})},
                    payload=self._payload(payload),
                )
            )
        except Exception as exc:  # a trace without this span, but the user gets the answer
            self._tracer.lost_span(exc)

    def set_payload(self, name: str, payload: Mapping[str, Any]) -> None:
        try:
            step = next(step for step in reversed(self.steps) if step.name == name)
            self.steps[step.seq] = step.model_copy(update={"payload": self._payload(payload)})
        except Exception as exc:
            self._tracer.lost_span(exc)

    def _payload(self, payload: Mapping[str, Any] | None) -> dict[str, Any] | None:
        if self.run is None:
            raise RuntimeError("a trace has to begin before its first step")
        if payload is None or self.run.mode == "prod":  # DT-060-27·28
            return None
        return safe_payload(payload, self._tracer.masker)

    def close(self, result: TurnResult | None) -> None:
        """The answer is ready. ``None``: there is none, the turn failed with a bug."""
        if self.run is None:
            return

        def spent(kind: AgentStepKind) -> int:
            return sum(step.duration_ms for step in self.steps if step.kind == kind)

        values: dict[str, Any] = {"status": "error", "error_code": "agent_error"}
        usage = AgentUsage()
        if result is not None:
            values = {
                "status": result.status,
                "answer_type": result.answer_type,
                "guard_flags": [machine_code(flag) for flag in result.guard_flags],
                "error_code": machine_code(result.error) if result.error else None,
            }
            usage = AgentUsage(
                input_tokens=result.usage.prompt_tokens,
                output_tokens=result.usage.completion_tokens,
                cached_tokens=result.usage.cached_tokens,
                reasoning_chars=result.usage.reasoning_chars,
            )
        usage = usage.model_copy(
            update={"llm_ms": spent("llm"), "tool_ms": spent("tool"), "guard_ms": spent("guard")}
        )
        values |= {"usage": usage, "total_ms": self._since(self._opened)}
        self.run = AgentRunSummary.model_validate({**dict(self.run), **values})

    def record(self) -> TraceRecord:
        assert self.run is not None
        return TraceRecord(self.run, self.session_ref, tuple(self.steps))

    def detail(self) -> AgentTraceDetail:
        """The same as ``GET /admin/agent/traces/{trace_id}`` will show."""
        assert self.run is not None
        return AgentTraceDetail(run=self.run, steps=self.steps)


# --- sinks ------------------------------------------------------------------------------------


class TraceSink(Protocol):
    """Where traces go. A sink may raise: the :class:`Tracer` counts it and goes on."""

    def start(self, record: TraceRecord) -> None:
        """A turn began."""
        ...

    def finish(self, record: TraceRecord) -> None:
        """The answer of the turn is out."""
        ...


_USAGE_KEYS = {
    "input_tokens": "gen_ai.usage.input_tokens",
    "output_tokens": "gen_ai.usage.output_tokens",
}
"""Contract name to stored name. The other fields of ``AgentUsage`` have no OTel name."""


def usage_to_row(usage: AgentUsage) -> dict[str, int]:
    return {_USAGE_KEYS.get(name, name): value for name, value in usage.model_dump().items()}


def usage_from_row(stored: Mapping[str, int]) -> AgentUsage:
    names = AgentUsage.model_fields
    return AgentUsage(**{n: stored.get(_USAGE_KEYS.get(n, n), 0) for n in names})


def _run_values(record: TraceRecord) -> dict[str, Any]:
    values = dict(record.run)
    values["usage"] = usage_to_row(record.run.usage)
    return {**values, "session_ref": record.session_ref}


class DbTraceSink:
    """``agent_runs`` and ``agent_steps``, with their retention (REQ-060-16·18)."""

    def __init__(self, engine: Engine, clock: RealClock, *, keep_runs: int = KEEP_RUNS) -> None:
        self._engine = engine
        self._clock = clock
        self._keep_runs = keep_runs
        self._open: set[str] = set()
        self._prod_pruned: dt.datetime | None = None

    def start(self, record: TraceRecord) -> None:
        with self._engine.begin() as conn:
            conn.execute(insert(_RUNS).values(_run_values(record)))
        self._open.add(record.run.trace_id)

    def finish(self, record: TraceRecord) -> None:
        trace_id, mode = record.run.trace_id, record.run.mode
        was_stored = trace_id in self._open
        self._open.discard(trace_id)
        values = _run_values(record)
        with self._engine.begin() as conn:
            # The run first: its row lock keeps a demo reset from deleting it in between.
            changed = conn.execute(update(_RUNS).where(_RUNS.c.trace_id == trace_id).values(values))
            if changed.rowcount == 0:
                if was_stored:
                    return  # a demo reset or the retention deleted it: do not bring it back
                conn.execute(insert(_RUNS).values(values))
            if record.steps:
                rows = [{**dict(s), "trace_id": trace_id, "mode": mode} for s in record.steps]
                conn.execute(insert(_STEPS), rows)
        try:
            self.prune(mode)
        except Exception as exc:  # the trace is stored, the next turn tries again
            logger.error("agent_trace_prune_failed error=%s", type(exc).__name__)

    def prune(self, mode: AgentMode) -> None:
        """Apply the retention of ``mode`` (REQ-060-18)."""
        if mode == "prod":
            self._prune_prod()
            return
        newest = (
            select(_RUNS.c.started_at, _RUNS.c.trace_id)
            .where(_RUNS.c.mode == mode)
            .order_by(_RUNS.c.started_at.desc(), _RUNS.c.trace_id.desc())
        )
        with self._engine.begin() as conn:
            edge = conn.execute(newest.offset(self._keep_runs).limit(1)).first()
            if edge is None:
                return
            same_time = and_(
                _RUNS.c.started_at == edge.started_at, _RUNS.c.trace_id <= edge.trace_id
            )
            old = and_(_RUNS.c.mode == mode, or_(_RUNS.c.started_at < edge.started_at, same_time))
            _delete_runs(conn, old)

    def _prune_prod(self) -> None:
        now = self._clock.now()
        if self._prod_pruned is not None and now - self._prod_pruned < dt.timedelta(hours=1):
            return
        prod = _RUNS.c.mode == "prod"
        stale = select(_RUNS.c.trace_id).where(prod, _RUNS.c.started_at < now - KEEP_PROD_STEPS)
        with self._engine.begin() as conn:
            conn.execute(delete(_STEPS).where(_STEPS.c.trace_id.in_(stale)))
            _delete_runs(conn, and_(prod, _RUNS.c.started_at < now - KEEP_PROD_RUNS))
        self._prod_pruned = now

    def reclaim(self) -> int:
        """Close the runs that a dead process left ``running``. Call it before the first turn.

        If the old process is still alive (a deploy without a gap), it overwrites this when its
        turn ends."""
        running = update(_RUNS).where(_RUNS.c.status == "running")
        with self._engine.begin() as conn:
            closed = conn.execute(running.values(status="abandoned", error_code="abandoned"))
        return closed.rowcount


def _delete_runs(conn: Any, where: Any) -> None:
    """Steps first: SQLite does not enforce the foreign key, so it does not cascade either."""
    conn.execute(delete(_STEPS).where(_STEPS.c.trace_id.in_(select(_RUNS.c.trace_id).where(where))))
    conn.execute(delete(_RUNS).where(where))


class JsonLogTraceSink:
    """One log line per finished turn. Payloads and ``session_ref`` stay out in every mode: logs
    are kept somewhere else and a demo reset does not reach them."""

    def __init__(self, log: logging.Logger | None = None) -> None:
        self._log = log or logging.getLogger("app.agent.trace_log")

    def start(self, record: TraceRecord) -> None:
        pass

    def finish(self, record: TraceRecord) -> None:
        line = {
            **record.run.model_dump(mode="json"),
            "steps": [s.model_dump(mode="json", exclude={"payload"}) for s in record.steps],
        }
        self._log.info("agent_trace %s", json.dumps(line, separators=(",", ":")))


class Tracer:
    """Opens traces and passes them to the sinks. One per process."""

    def __init__(
        self,
        sinks: Sequence[TraceSink],
        *,
        key: str,
        prompt_version: str,
        secret_values: Iterable[str] = (),
        timer: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._sinks = tuple(sinks)
        self.key = key
        self.prompt_version = prompt_version
        self.masker = SecretMasker(secret_values)
        self.timer = timer
        self.failures = 0
        """Writes that failed and spans that were lost since the start of the process."""

    def open(
        self,
        *,
        channel: AgentChannel,
        session_key: str,
        lang: Lang,
        mode: AgentMode | None = None,
        synthetic_user: bool = False,
        attrs: Mapping[str, Any] | None = None,
    ) -> TurnTrace:
        """A trace for the turn that came in now. ``attrs`` go on the first span.

        ``mode=None``: ``demo`` if the demo clock is on and ``synthetic_user`` says that nobody
        real is writing (``DEMO_TELEGRAM_IDS``), else ``prod``. A caller that forgets to say it
        gets ``prod``, the mode without texts."""
        return TurnTrace(
            self,
            channel=channel,
            session_key=session_key,
            lang=lang,
            mode=mode,
            synthetic_user=synthetic_user,
            attrs=attrs or {},
        )

    def lost_span(self, exc: Exception) -> None:
        """Count a span that could not be recorded. Class name only: it may repeat a payload."""
        self.failures += 1
        logger.error("agent_trace_span_lost error=%s", type(exc).__name__)

    def started(self, record: TraceRecord) -> None:
        self._each("start", record)

    def store(self, trace: TurnTrace | None) -> None:
        """Write a closed trace. Call it after the answer went out; it never raises."""
        if trace is not None and trace.run is not None:
            self._each("finish", trace.record())

    def _each(self, event: str, record: TraceRecord) -> None:
        for sink in self._sinks:
            try:
                getattr(sink, event)(record)
            except Exception as exc:  # class name only: a DB error repeats the row
                self.failures += 1
                logger.error(
                    "agent_trace_write_failed sink=%s event=%s error=%s",
                    type(sink).__name__,
                    event,
                    type(exc).__name__,
                )


# --- reading ----------------------------------------------------------------------------------


def _summary(row: Any) -> AgentRunSummary:
    data = {name: getattr(row, name) for name in AgentRunSummary.model_fields if name != "usage"}
    return AgentRunSummary(**data, usage=usage_from_row(row.usage))


def _details(conn: Any, rows: Sequence[Any]) -> list[AgentTraceDetail]:
    ids = [row.trace_id for row in rows]
    steps: dict[str, list[AgentStep]] = {trace_id: [] for trace_id in ids}
    query = select(_STEPS).where(_STEPS.c.trace_id.in_(ids)).order_by(_STEPS.c.seq)
    for step in conn.execute(query):
        data = {name: getattr(step, name) for name in AgentStep.model_fields}
        steps[step.trace_id].append(AgentStep(**data))
    return [AgentTraceDetail(run=_summary(row), steps=steps[row.trace_id]) for row in rows]


def list_runs(engine: Engine, *, mode: AgentMode | None, limit: int) -> list[AgentRunSummary]:
    """Newest first."""
    query = select(_RUNS).order_by(_RUNS.c.started_at.desc(), _RUNS.c.trace_id.desc()).limit(limit)
    if mode is not None:
        query = query.where(_RUNS.c.mode == mode)
    with engine.connect() as conn:
        return [_summary(row) for row in conn.execute(query)]


def load_trace(engine: Engine, trace_id: str) -> AgentTraceDetail | None:
    with engine.connect() as conn:
        rows = conn.execute(select(_RUNS).where(_RUNS.c.trace_id == trace_id)).all()
        return _details(conn, rows)[0] if rows else None


def load_conversation(engine: Engine, trace_id: str, *, turns: int) -> list[AgentTraceDetail]:
    """The turn and up to ``turns - 1`` turns before it in the same conversation, oldest first.
    Empty if there is no such trace."""
    with engine.connect() as conn:
        last = conn.execute(select(_RUNS).where(_RUNS.c.trace_id == trace_id)).first()
        if last is None:
            return []
        earlier = conn.execute(
            select(_RUNS)
            .where(
                _RUNS.c.session_ref == last.session_ref,
                _RUNS.c.mode == last.mode,
                _RUNS.c.started_at < last.started_at,
            )
            .order_by(_RUNS.c.started_at.desc())
            .limit(turns - 1)
        ).all()
        return _details(conn, [*reversed(earlier), last])
