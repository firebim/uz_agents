"""Telegram side of the chat agent (030 REQ-030-4·5, 060 REQ-060-8·11·14).

The webhook reads an update with :func:`read_update`, answers 200 and hands the work to
:meth:`TelegramAgent.accept`. Everything slow happens in a task of this process:

* a **turn**: ``typing``, the answer of :class:`~app.agent.service.AgentService`, its messages;
* a **button press**: the signature check, one calendar file, ``answerCallbackQuery``. It works
  with ``AGENT_ENABLED=false`` too, as no LLM takes part and old buttons stay in the chat.

One user's messages are handled in the order in which they arrived, each from ``typing`` to the
last message of its answer before the next one starts. Other users do not wait for them.

A turn is in ``agent_inflight`` from before the 200 until its answer is out. ``stop`` (shutdown)
waits for the tasks; what it has to cut off stays ``running`` there, and what Telegram did not
take after some retries becomes ``undelivered``. ``start`` of the next process asks those users
to send their question again.

Who the user is comes from the update's sender only (constitution 11). Logs have ids of updates
and class names of errors, never text.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine
from sqlmodel import Session

from app.agent import inflight
from app.agent.card_text import text
from app.agent.chat import TurnRequest, TurnResult
from app.agent.memory import user_session_keys
from app.agent.service import AgentService, KeyedLocks
from app.agent.telegram_html import render_answer, render_note
from app.agent.tools import ServerIdentity, UserBinding, confirm_calendar
from app.agent.tracing import Tracer, TurnTrace
from app.api.deps import AppServices
from app.notify.calendar_service import CalendarError, CalendarErrorCode, CalendarService
from app.notify.dm import send_dm_message
from app.notify.notifier import DeliveryResult, Outcome, TelegramBotApi
from app.notify.render import OutgoingMessage
from app.notify.store import apply_dm_event
from app.schemas.common import Lang

__all__ = [
    "DRAIN_SECONDS",
    "SEND_RETRY_SECONDS",
    "TYPING_SECONDS",
    "IncomingTurn",
    "ButtonPress",
    "read_update",
    "send_and_track",
    "TelegramAgent",
]

logger = logging.getLogger("app.api.telegram_agent")

DRAIN_SECONDS = 25.0
"""Render kills the process 30 s after it asked it to stop."""

TYPING_SECONDS = 4.0
"""Telegram shows ``typing`` for 5 s after each call."""

SEND_RETRY_SECONDS = (1.0, 2.0, 4.0)
"""Waits before a message is sent again that Telegram certainly did not take (no connection,
5xx). Short enough to end before ``DRAIN_SECONDS``."""


# --- reading an update ------------------------------------------------------------------------


@dataclass(frozen=True)
class IncomingTurn:
    """A free-text message. ``text`` is raw, so no ``repr`` shows it."""

    update_id: int
    user_id: int
    text: str = field(repr=False)
    forwarded: bool = False


@dataclass(frozen=True)
class ButtonPress:
    update_id: int
    user_id: int
    query_id: str
    data: str = field(repr=False)


_FORWARD_FIELDS = (
    "forward_origin",
    "forward_from",  # before Bot API 7.0
    "forward_from_chat",
    "forward_sender_name",
    "forward_date",
)


def _sender(obj: dict[str, Any]) -> int | None:
    sender = obj.get("from")
    uid = sender.get("id") if isinstance(sender, dict) else None
    return uid if isinstance(uid, int) and not isinstance(uid, bool) and uid > 0 else None


def _is_private(message: Any) -> bool:
    chat = message.get("chat") if isinstance(message, dict) else None
    return isinstance(chat, dict) and chat.get("type") == "private"


def read_update(
    update: dict[str, Any], *, agent_enabled: bool
) -> IncomingTurn | ButtonPress | None:
    """What the agent has to do, or ``None`` if the update is for 030 or for nobody.

    Commands stay with 030. ``edited_message`` is never read, so an edit starts no turn and
    changes no record (REQ-060-11).
    """
    update_id = update["update_id"]
    query = update.get("callback_query")
    if isinstance(query, dict):
        uid, query_id, data = _sender(query), query.get("id"), query.get("data")
        if uid is None or not isinstance(query_id, str) or not _is_private(query.get("message")):
            return None
        return ButtonPress(update_id, uid, query_id, data if isinstance(data, str) else "")
    message = update.get("message")
    if not agent_enabled or not isinstance(message, dict) or not _is_private(message):
        return None
    uid, body = _sender(message), message.get("text")
    if uid is None or not isinstance(body, str) or not body.strip():
        return None
    if "write_access_allowed" in message or body.lstrip().startswith("/"):
        return None
    forwarded = any(message.get(name) is not None for name in _FORWARD_FIELDS)
    return IncomingTurn(update_id, uid, body, forwarded)


# --- sending ----------------------------------------------------------------------------------


def send_and_track(
    services: AppServices,
    bot_api: TelegramBotApi,
    user_id: int,
    message: OutgoingMessage,
    **options: Any,
) -> DeliveryResult:
    """One message to the private chat. A 403 is remembered as a block (DT-030-7)."""
    result = send_dm_message(bot_api, user_id, message, **options)
    if result.outcome == "blocked":
        with Session(services.engine) as session:
            apply_dm_event(session, user_id, "send_forbidden", services.real_clock.now())
            session.commit()
    return result


_REFUSED_PRESS: dict[CalendarErrorCode, str] = {
    "notice_not_found": "calendar_unavailable",
    "calendar_unavailable": "calendar_unavailable",
    "write_access_required": "write_access_required",
    "calendar_send_too_often": "calendar_send_too_often",
    "telegram_send_failed": "telegram_send_failed",
}


class TelegramAgent:
    """One instance per process, used from its event loop. Blocking work runs in threads."""

    def __init__(
        self,
        *,
        services: AppServices,
        agent: AgentService,
        tracer: Tracer,
        bot_api: TelegramBotApi,
        calendar: CalendarService,
        callback_key: bytes,
        bind: Callable[[ServerIdentity], UserBinding],
        lang_of: Callable[[int], Lang],
        notice_ids: Callable[[], Iterator[str]],
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._services = services
        self._agent = agent
        self._tracer = tracer
        self._bot_api = bot_api
        self._calendar = calendar
        self._key = callback_key
        self._bind = bind
        self._lang_of = lang_of
        self._notice_ids = notice_ids
        self._sleep = sleep
        self._arrivals = KeyedLocks()
        self._turns = KeyedLocks()
        self._presses = KeyedLocks()
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def _engine(self) -> Engine:
        return self._services.engine

    # --- life of the process ---

    async def start(self) -> None:
        """Before the first update: close the turns that the last process lost."""
        try:
            users = await asyncio.to_thread(
                inflight.reclaim, self._engine, self._services.real_clock.now()
            )
        except Exception as exc:  # DB asleep: start anyway, like ``create_app``
            logger.error("agent_reclaim_failed error=%s", type(exc).__name__)
            return
        if users and self._services.settings.agent_enabled:
            logger.warning("agent_turns_abandoned users=%d", len(users))
            self._spawn(self._ask_lost_users(users))

    async def drain(self, timeout: float | None = None) -> None:
        """Wait until no task is left, or for ``timeout`` seconds."""
        async with asyncio.timeout(timeout):
            while self._tasks:
                await asyncio.wait(set(self._tasks))

    async def stop(self, timeout: float = DRAIN_SECONDS) -> None:
        try:
            await self.drain(timeout)
        except TimeoutError:
            logger.warning("agent_drain_timeout tasks=%d", len(self._tasks))
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)  # the event loop itself keeps only a weak reference
        task.add_done_callback(self._tasks.discard)

    async def _ask_lost_users(self, users: dict[int, list[int]]) -> None:
        for user_id, update_ids in users.items():
            async with self._turns.hold(user_id):
                if not await self._ask_again(user_id):
                    await asyncio.to_thread(inflight.mark_undelivered, self._engine, update_ids)

    # --- work ---

    @asynccontextmanager
    async def arrival(self, update: Any) -> AsyncIterator[None]:
        """Held by the webhook from the arrival of ``update`` to :meth:`accept`. The database
        work in between runs in threads, where a later message could overtake an earlier one of
        the same user. Only messages for the agent wait here."""
        try:
            work = read_update(update, agent_enabled=self._services.settings.agent_enabled)
        except Exception:  # malformed: ``handle_update`` deals with it
            work = None
        if isinstance(work, IncomingTurn):
            async with self._arrivals.hold(work.user_id):
                yield
        else:
            yield

    def accept(self, work: IncomingTurn | ButtonPress) -> None:
        """Start the work and return. For a turn, ``open_turn`` is already committed.

        Tasks start in the order in which they are made, and a turn first of all queues for its
        user. So the order of these calls is the order of the turns.
        """
        self._spawn(self._turn(work) if isinstance(work, IncomingTurn) else self._press(work))

    async def _turn(self, turn: IncomingTurn) -> None:
        async with self._turns.hold(turn.user_id):  # before anything else, see ``accept``
            flags: tuple[str, ...] = ()
            trace: TurnTrace | None = None
            try:
                async with self._typing(turn.user_id):
                    request = await asyncio.to_thread(self._request, turn)
                    trace = request.trace
                    result = await self._agent.answer(request)
                flags = result.guard_flags
                settled = await self._deliver(turn.user_id, request.lang, result)
            except Exception as exc:
                logger.error(
                    "agent_turn_lost update_id=%s error=%s", turn.update_id, type(exc).__name__
                )
                settled = await self._ask_again(turn.user_id)
            # Not in ``finally``: a turn that shutdown cancels has to stay ``running``, here and in
            # its trace.
            await asyncio.to_thread(self._finish, turn.update_id, flags, settled)
            await asyncio.to_thread(self._tracer.store, trace)

    def _request(self, turn: IncomingTurn) -> TurnRequest:
        session_key, lang = user_session_keys(turn.user_id)["telegram"], self._lang_of(turn.user_id)
        trace = self._tracer.open(
            channel="telegram",
            session_key=session_key,
            lang=lang,
            synthetic_user=turn.user_id in self._services.settings.demo_telegram_ids,
        )
        return TurnRequest(
            session_key=session_key,
            text=turn.text,
            lang=lang,
            channel="telegram",
            forwarded=turn.forwarded,
            user=self._bind(ServerIdentity(turn.user_id)),
            callback_key=self._key,
            trace=trace,
            limit_key=f"user:{turn.user_id}",
        )

    async def _deliver(self, user_id: int, lang: Lang, result: TurnResult) -> bool:
        """Send the answer. ``False`` if the user is still owed an answer or a note."""
        business = await asyncio.to_thread(self._services.business_clock().resolve)
        for message in render_answer(result, lang, business):
            outcome = await self._send(user_id, message)
            if outcome in ("sent", "unknown"):  # "unknown" may have arrived: never send it twice
                continue
            # The rest would make no sense without this part.
            if outcome == "failed_permanent":  # the same text would be refused again
                return await self._ask_again(user_id)
            return outcome == "blocked"
        return True

    async def _send(self, user_id: int, message: OutgoingMessage) -> Outcome:
        """One message, sent again after a short wait if it certainly did not arrive."""
        waits = iter(SEND_RETRY_SECONDS)
        while True:
            sent = await asyncio.to_thread(
                send_and_track,
                self._services,
                self._bot_api,
                user_id,
                message,
                sleep=self._sleep,
            )
            # A 429 has had its own wait and retry. More requests would prolong the limit.
            retry = sent.outcome == "failed" and sent.error_code != "rate_limited"
            wait = next(waits, None) if retry else None
            if wait is None:
                if sent.outcome != "sent":
                    logger.warning("agent_message_not_sent outcome=%s", sent.outcome)
                return sent.outcome
            await asyncio.sleep(wait)

    async def _ask_again(self, user_id: int) -> bool:
        """Ask for the question once more. ``False`` if the note certainly did not arrive."""
        try:
            note = await asyncio.to_thread(self._ask_again_note, user_id)
            return await self._send(user_id, note) in ("sent", "unknown", "blocked")
        except Exception as exc:
            logger.error("agent_ask_again_failed error=%s", type(exc).__name__)
            return False

    def _ask_again_note(self, user_id: int) -> OutgoingMessage:
        business = self._services.business_clock().resolve()
        return render_note("ask_again", self._lang_of(user_id), business)

    def _finish(self, update_id: int, flags: tuple[str, ...], settled: bool) -> None:
        if flags:
            logger.info("agent_guard update_id=%s flags=%s", update_id, ",".join(flags))
        try:
            if settled:
                now = self._services.real_clock.now()
                inflight.finish_turn(self._engine, update_id, now, flags)
            else:
                logger.error("agent_answer_undelivered update_id=%s", update_id)
                inflight.mark_undelivered(self._engine, [update_id], flags)
        except Exception as exc:  # stays ``running``: the next start may ask once too often
            logger.error("agent_finish_failed error=%s", type(exc).__name__)

    @asynccontextmanager
    async def _typing(self, user_id: int) -> AsyncIterator[None]:
        """Show ``typing`` now, and again while the block runs."""
        await asyncio.to_thread(self._bot_api.send_chat_action, user_id)

        async def repeat() -> None:
            while True:
                await asyncio.sleep(TYPING_SECONDS)
                await asyncio.to_thread(self._bot_api.send_chat_action, user_id)

        task = asyncio.create_task(repeat())
        try:
            yield
        finally:
            task.cancel()

    async def _press(self, press: ButtonPress) -> None:
        # Apart from the turn's lock: a press must not wait for an answer that takes 30 s.
        async with self._presses.hold(press.user_id):
            key = await asyncio.to_thread(self._confirm, press)
        try:
            lang = await asyncio.to_thread(self._lang_of, press.user_id)
        except Exception:  # an answer in the wrong language ends the spinner too
            lang = "uz"
        await asyncio.to_thread(
            self._bot_api.answer_callback_query,
            press.query_id,
            text(key, lang),
            show_alert=key != "calendar_sent",
        )

    def _confirm(self, press: ButtonPress) -> str:
        """Check the button and send the file. Returns the ``card_text`` key to answer with."""
        presser = ServerIdentity(press.user_id)
        try:
            check = confirm_calendar(
                press.data,
                presser,
                key=self._key,
                service=self._calendar,
                notice_ids=self._notice_ids(),
            )
            if check.guard_flag is None:  # DT-060-25
                return "calendar_sent"
            # DT-060-24
            logger.warning("agent_guard update_id=%s flags=%s", press.update_id, check.guard_flag)
            inflight.record_refusal(
                self._engine,
                press.update_id,
                press.user_id,
                self._services.real_clock.now(),
                [check.guard_flag],
            )
            return "calendar_rejected"
        except CalendarError as exc:
            return _REFUSED_PRESS[exc.code]
        except Exception as exc:
            logger.error(
                "agent_press_failed update_id=%s error=%s", press.update_id, type(exc).__name__
            )
            return "telegram_send_failed"
