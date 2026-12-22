"""A running app with the chat agent on: webhook in, fake Bot API calls out.

``create_app`` on a SQLite file with the eval notices in the 010 tables, a fixed clock and a
scripted LLM. No network. Use it as a context manager: the lifespan has to run, and the tasks
need an event loop that outlives a request.
"""

from __future__ import annotations

import itertools
import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from sqlmodel import Session, select

from app.agent.inflight import InflightRow
from app.agent.memory import AgentTurnRow
from app.agent.tools import ServerIdentity, calendar_callback_key, make_calendar_callback
from app.eval.scripted_llm import ScriptedLLM, Step
from app.eval.world import WELDING, EvalWorld
from app.ingest.store import NoticeRow, NoticeSnapshotRow, NoticeVersionRow
from tests.admin.world import OTHER, REAL_NOW, D, E
from tests.admin.world import World as AppWorld
from tests.notify.fakes import BOT_TOKEN, WEBHOOK_SECRET

__all__ = ["D", "E", "OTHER", "KEY", "TurnLlm", "ChatWorld", "button", "buttons", "wait_for"]

KEY = calendar_callback_key(BOT_TOKEN)
_UPDATE_IDS = itertools.count(5000, 1000)


def button(user_id: int, notice_id: str) -> str:
    """``callback_data`` as the server signs it for ``user_id``."""
    return make_calendar_callback(ServerIdentity(user_id), notice_id, key=KEY)


def wait_for(condition: Callable[[], Any], seconds: float = 10) -> None:
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


class TurnLlm:
    """One script per user message, so that turns may run in any order. ``gates`` hold back the
    first call of a turn until the test opens them."""

    model = "scripted"

    def __init__(self, scripts: Mapping[str, Sequence[Step]] | None = None) -> None:
        self.turns = {question: ScriptedLLM(steps) for question, steps in (scripts or {}).items()}
        self.gates: dict[str, threading.Event] = {}
        self.entered: list[str] = []

    def _turn(self, messages: Sequence[Mapping[str, Any]]) -> ScriptedLLM:
        # The last question is the newest user message that has a script.
        for message in reversed(messages):
            if message["role"] != "user":
                continue
            for question, script in self.turns.items():
                if question in message["content"]:
                    self.entered.append(question)
                    if question in self.gates:
                        assert self.gates[question].wait(10)
                    return script
        raise AssertionError("a turn without a script")

    def chat_with_tools(self, messages: Any, tools: Any, **options: Any) -> Any:
        return self._turn(messages).chat_with_tools(messages, tools, **options)

    def chat_structured(self, messages: Any, schema: Any, **options: Any) -> Any:
        return self._turn(messages).chat_structured(messages, schema, **options)

    def sent(self) -> str:
        """Everything that went to the LLM."""
        return json.dumps([s.requests for s in self.turns.values()], ensure_ascii=False)


def seed_notices(engine: Any) -> None:
    """The eval notices as the pipeline would have stored them."""
    world = EvalWorld()
    with Session(engine) as session:
        for number, notice in enumerate(world.list_notices(), 1):
            extras = world.notice_extras(notice.id)
            session.add(
                NoticeRow(
                    id=notice.id,
                    source_url=notice.source_url,
                    source_kind=notice.source_kind,
                    current_version=1,
                    latest_version=1,
                )
            )
            session.add(
                NoticeSnapshotRow(
                    id=number,
                    notice_id=notice.id,
                    content_hash=f"hash-{number}",
                    raw_html="",
                    body_text="",
                    html_title=world.notice_title(notice.id, "uz"),
                    published_on=notice.published_on,
                    source_kind=notice.source_kind,
                    source_url=notice.source_url,
                    fetched_at=REAL_NOW,
                )
            )
            session.add(
                NoticeVersionRow(
                    notice_id=notice.id,
                    version=1,
                    snapshot_id=number,
                    content_hash=f"hash-{number}",
                    kind=notice.kind,
                    verification=notice.verification,
                    rules_input=notice.model_dump(mode="json"),
                    documents=list(extras.documents),
                    submit_where=extras.submit_where,
                    created_at=REAL_NOW,
                )
            )
        session.commit()


class ChatWorld(AppWorld):
    """``with ChatWorld(tmp_path, llm) as w: w.say(D, "...")``."""

    def __init__(self, tmp_path: Path, llm: Any = None, **env: str) -> None:
        self.llm = llm if llm is not None else TurnLlm()
        super().__init__(tmp_path, agent_llm=lambda: self.llm, **{"AGENT_ENABLED": "true", **env})
        with Session(self.engine) as session:
            restarted = session.get(NoticeRow, WELDING) is not None
        if not restarted:  # else a second world on the same database is a restarted process
            seed_notices(self.engine)
            self.allow_dm(D, E)
        self._update_id = next(_UPDATE_IDS)

    def __enter__(self) -> ChatWorld:
        self.client.__enter__()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.client.__exit__(*exc)
        self.close()

    @property
    def agent(self) -> Any:
        return self.app.state.notify.agent

    # --- updates ---

    def post(self, body: dict[str, Any], update_id: int | None = None) -> int:
        if update_id is None:
            self._update_id += 1
            update_id = self._update_id
        resp = self.client.post(
            "/telegram/webhook",
            json={"update_id": update_id, **body},
            headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET},
        )
        assert (resp.status_code, resp.json()) == (200, {})
        return update_id

    def send(self, user_id: int, text: str | None, *, kind: str = "message", **extra: Any) -> int:
        message = {
            "message_id": 1,
            "date": 0,
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "is_bot": False, "first_name": "X"},
            **({"text": text} if text is not None else {}),
            **extra,
        }
        return self.post({kind: message})

    def press(self, user_id: int, data: Any, *, chat_type: str = "private") -> int:
        return self.post(
            {
                "callback_query": {
                    "id": f"q{self._update_id + 1}",
                    "from": {"id": user_id, "is_bot": False, "first_name": "X"},
                    "message": {
                        "message_id": 2,
                        "date": 0,
                        "chat": {"id": user_id, "type": chat_type},
                    },
                    "data": data,
                }
            }
        )

    def settle(self) -> None:
        """Wait until no turn and no press is running."""
        self.client.portal.call(self.agent.drain, 20)  # type: ignore[union-attr]

    def say(self, user_id: int, text: str, **extra: Any) -> list[dict[str, Any]]:
        """Send a message and return the messages it was answered with."""
        before = len(self.messages_to(user_id))
        self.send(user_id, text, **extra)
        self.settle()
        return self.messages_to(user_id)[before:]

    # --- what was stored and sent ---

    def inflight(self) -> list[InflightRow]:
        with Session(self.engine) as session:
            return list(session.exec(select(InflightRow).order_by(InflightRow.update_id)))  # type: ignore[arg-type]

    def turns(self) -> list[AgentTurnRow]:
        with Session(self.engine) as session:
            return list(session.exec(select(AgentTurnRow).order_by(AgentTurnRow.id)))  # type: ignore[arg-type]

    def toasts(self) -> list[dict[str, Any]]:
        return [c.payload for c in self.fake.sent("answerCallbackQuery")]


def buttons(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Inline buttons of ``sendMessage`` payloads."""
    keyboards = [m.get("reply_markup", {}).get("inline_keyboard", ()) for m in messages]
    return [button for keyboard in keyboards for row in keyboard for button in row]
