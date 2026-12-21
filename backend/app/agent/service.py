"""Runs agent turns for every channel (060 REQ-060-14, AC-060-5).

One process serves everybody (one Render instance), so order and load are kept in memory:

* **One turn per conversation, in the order of the calls.** A second message waits for the
  first, else it would miss what the first one stored (:class:`KeyedLocks`). That includes
  turns that are refused below: they are stored too.
* **Three turns at once**, and at most ten more waiting (:class:`TurnGate`). The next one is
  answered without waiting for the LLM: an ``[OFFLINE]`` card now is better than an answer in
  two minutes.
* **A limit per conversation** by minute and day, so that one person cannot use up the LLM
  (:class:`TurnLimits`). A turn counts when it starts. A restart forgets the counts.

:meth:`AgentService.answer` returns an answer in all of these cases and when the LLM or the
graph fails; only a failure of the rule-engine fallback itself raises. Nothing here knows
Telegram, and importing it does not import LangGraph (it takes tens of MB): the first turn does.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import threading
from collections import deque
from collections.abc import AsyncIterator, Callable, Collection, Hashable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace

from app.agent.card_text import text
from app.agent.chat import ChatAgent, TurnRequest, TurnResult
from app.agent.fallback import PresetLlm, UnavailableLlm, find_preset
from app.agent.memory import TurnMemory
from app.agent.production import production_hooks
from app.agent.tools import NoticeSource
from app.core.clock import BusinessClock, RealClock
from app.llm.client import ChatLlm

__all__ = [
    "MAX_RUNNING",
    "MAX_WAITING",
    "TURNS_PER_MINUTE",
    "TURNS_PER_DAY",
    "KeyedLocks",
    "Saturated",
    "TurnGate",
    "TurnLimits",
    "TurnLimited",
    "AgentService",
]

logger = logging.getLogger("app.agent.service")

MAX_RUNNING = 3
MAX_WAITING = 10
"""REQ-060-14."""

TURNS_PER_MINUTE = 6
TURNS_PER_DAY = 100
"""Per conversation. 060 asks for the limits and gives no numbers."""


@dataclass
class _Entry:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: int = 0


class KeyedLocks:
    """An ``asyncio.Lock`` per key, so whoever asks first is served first. A lock that nobody
    holds or waits for is dropped."""

    def __init__(self) -> None:
        self._entries: dict[Hashable, _Entry] = {}

    def __len__(self) -> int:
        return len(self._entries)

    @asynccontextmanager
    async def hold(self, key: Hashable) -> AsyncIterator[None]:
        entry = self._entries.setdefault(key, _Entry())
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            entry.users -= 1
            if entry.users == 0:
                del self._entries[key]


class Saturated(Exception):
    """Too many turns are running and waiting."""


class TurnGate:
    """Who may use the LLM now. Enter it only when the conversation's own turn has come:
    somebody who waits for their own first answer must not keep a place from others."""

    def __init__(self, running: int = MAX_RUNNING, waiting: int = MAX_WAITING) -> None:
        self._slots = asyncio.Semaphore(running)
        self._most = running + waiting
        self._inside = 0

    @asynccontextmanager
    async def turn(self) -> AsyncIterator[None]:
        """Raises :class:`Saturated` at once instead of joining a full queue."""
        if self._inside >= self._most:
            raise Saturated
        self._inside += 1
        try:
            async with self._slots:
                yield
        finally:
            self._inside -= 1


class TurnLimits:
    """Turns per key in the last minute and the last 24 hours."""

    _MINUTE, _DAY = dt.timedelta(minutes=1), dt.timedelta(days=1)

    def __init__(self, per_minute: int = TURNS_PER_MINUTE, per_day: int = TURNS_PER_DAY) -> None:
        self._per_minute = per_minute
        self._per_day = per_day
        self._turns: dict[Hashable, deque[dt.datetime]] = {}
        self._swept: dt.datetime | None = None

    def take(self, key: Hashable, now: dt.datetime) -> bool:
        """Count a turn. ``False``, and nothing counted, if it is over a limit."""
        self._sweep(now)
        turns = self._turns.setdefault(key, deque())
        while turns and now - turns[0] >= self._DAY:
            turns.popleft()
        recent = sum(now - at < self._MINUTE for at in turns)
        if len(turns) >= self._per_day or recent >= self._per_minute:
            return False
        turns.append(now)
        return True

    def _sweep(self, now: dt.datetime) -> None:
        """Forget, once an hour, whoever has not written for a day."""
        if self._swept is not None and now - self._swept < dt.timedelta(hours=1):
            return
        self._swept = now
        for key in [k for k, t in self._turns.items() if not t or now - t[-1] >= self._DAY]:
            del self._turns[key]


class TurnLimited(Exception):
    """The user is over a turn limit, and the channel says so itself (``strict``)."""


class _Refused(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class AgentService:
    """Answers one message. One instance per process, used from one event loop."""

    def __init__(
        self,
        *,
        llm: Callable[[], ChatLlm],
        secrets: Collection[str],
        clock: BusinessClock,
        real_clock: RealClock,
        memory: TurnMemory,
        notices: NoticeSource,
        gate: TurnGate | None = None,
        limits: TurnLimits | None = None,
    ) -> None:
        """``llm`` is called once, on the first turn. ``secrets`` are the server's own secret
        values: an answer that contains one is blocked (REQ-060-13)."""
        self._make_llm = llm
        self._hooks = production_hooks(secrets)
        self._clock = clock
        self._real_clock = real_clock
        self._memory = memory
        self._notices = notices
        self._gate = gate or TurnGate()
        self._limits = limits or TurnLimits()
        self._conversations = KeyedLocks()
        self._loading = threading.Lock()
        self._agent: ChatAgent | None = None
        self._llm: ChatLlm | None = None

    async def answer(
        self,
        request: TurnRequest,
        *,
        admit: Callable[[], str] | None = None,
        strict: bool = False,
    ) -> TurnResult:
        """``admit`` is asked last, when a place is free: ``"live"`` lets the turn use the LLM,
        anything else is the reason why it is answered without. So a budget counts only turns
        that reach the LLM. ``strict``: raise :class:`TurnLimited` over a turn limit instead of
        answering without the LLM.

        ``request.trace`` is closed here, whatever happens. The caller stores it."""
        result: TurnResult | None = None
        try:
            async with self._conversations.hold(request.session_key):
                result = await self._in_turn(request, admit, strict)
            return result
        finally:
            if request.trace is not None:
                request.trace.close(result)

    async def _in_turn(
        self, request: TurnRequest, admit: Callable[[], str] | None, strict: bool
    ) -> TurnResult:
        limited = request.limit_key or request.session_key
        if not self._limits.take(limited, self._real_clock.now()):
            if strict:
                raise TurnLimited
            return await asyncio.to_thread(self._refused, request, "rate_limited")
        try:
            async with self._gate.turn():
                if admit is not None:
                    decision = await asyncio.to_thread(admit)
                    if decision != "live":
                        raise _Refused(decision)
                return await asyncio.to_thread(self._answer, request)
        except Saturated:
            reason = "saturated"
        except _Refused as exc:
            reason = exc.reason
        return await asyncio.to_thread(self._refused, request, reason)

    def _answer(self, request: TurnRequest) -> TurnResult:
        try:
            agent, llm = self._load()
            return self._run(agent, request, llm)
        except Exception as exc:  # class name only: the message may hold user text
            logger.error("agent_turn_failed error=%s", type(exc).__name__)
            return self._refused(request, "agent_error")

    def _refused(self, request: TurnRequest, reason: str) -> TurnResult:
        """The same turn without the LLM: guards, cards and memory work as always."""
        result = self._run(self._load_agent(), request, UnavailableLlm(reason))
        if reason == "rate_limited":  # DT-060-30
            result = replace(result, guard_flags=(*result.guard_flags, reason))
        return result

    def _run(self, agent: ChatAgent, request: TurnRequest, llm: ChatLlm) -> TurnResult:
        # A forwarded text is somebody else's question.
        preset = None if request.forwarded else find_preset(request.text)
        result = agent.run_turn(request, llm, PresetLlm(preset) if preset else None)
        return _mark_cached(result) if result.status == "fallback_cached" else result

    def _load(self) -> tuple[ChatAgent, ChatLlm]:
        agent = self._load_agent()
        with self._loading:
            if self._llm is None:
                self._llm = self._make_llm()
            return agent, self._llm

    def _load_agent(self) -> ChatAgent:
        with self._loading:
            if self._agent is None:
                from app.agent.graph import build_agent_graph  # LangGraph, see above

                self._agent = ChatAgent(
                    build_agent_graph(self._hooks),
                    clock=self._clock,
                    real_clock=self._real_clock,
                    memory=self._memory,
                    notices=self._notices,
                )
            return self._agent


def _mark_cached(result: TurnResult) -> TurnResult:
    """Say first that this is a prepared answer in an outage (constitution 5)."""
    some = result.cards[0]  # a cached answer always has a card
    head = some.model_copy(
        update={
            "kind": "offline",
            "source_label": "[OFFLINE] [CACHED]",
            "source_url": None,
            "lines": [text("cached", some.lang)],
            "calendar_proposal": None,
        }
    )
    return replace(result, cards=(head, *result.cards))
