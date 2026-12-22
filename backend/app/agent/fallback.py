"""What answers when the LLM cannot (060 REQ-060-14, DT-060-12, AC-060-4·5).

Two tiers, both marked ``[OFFLINE]``:

1. ``fallback_cached``: a representative question of the demo has a :class:`Preset`, the tool
   calls that answer it. :class:`PresetLlm` plays them through the real graph. Only the choice of
   tools is stored, never a fact: verdicts and dates come from the rule engine now, for this
   user, and the guards run as always.
2. ``fallback_offline``: for any other text, the graph's ``respond`` node shows the rule engine's
   summary of the current notices (:func:`current_opportunities`).

The fixed fraud and scope cards are added in both tiers (DT-060-20). Presets are written by
hand, they are not recordings of the model. Needs no LangGraph.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.agent.tools import CardRef, ToolContext, ToolRegistry, ToolTurn
from app.llm.client import (
    ChatOptions,
    LlmError,
    LlmToolCall,
    StructuredResult,
    ToolChatResult,
)
from app.schemas.agent import AgentToolName, AnswerType

__all__ = [
    "PRESETS",
    "Preset",
    "PresetLlm",
    "UnavailableLlm",
    "current_opportunities",
    "find_preset",
]


# --- tier 2: the rule engine alone ------------------------------------------------------------


def current_opportunities(registry: ToolRegistry, ctx: ToolContext) -> Sequence[CardRef]:
    """What the rule engine can say without an LLM: the user's verdicts, or the open notices
    when there is no profile. The registry turns every failure into "nothing found"."""
    turn = ToolTurn()
    if registry.execute(ctx, turn, "get_my_opportunities", {}).error is None:
        return turn.cards
    turn = ToolTurn()
    listed = registry.execute(ctx, turn, "list_opportunities", {}).content
    for item in listed.get("notices", ()):
        registry.execute(ctx, turn, "get_notice_detail", {"notice_id": item["notice_id"]})
    return turn.cards


# --- tier 1: prepared tool calls --------------------------------------------------------------

_Call = tuple[AgentToolName, dict[str, Any]]
_Results = Sequence[Mapping[str, Any]]
"""Tool answers of this turn so far, in call order."""


@dataclass(frozen=True)
class Preset:
    """A question that is expected in a demo. ``next_calls`` picks the tool calls of the next
    round from the answers so far, and nothing when it is done."""

    name: str
    answer_type: AnswerType
    questions: tuple[str, ...]
    next_calls: Callable[[_Results], Sequence[_Call]]


def _once(tool: AgentToolName) -> Callable[[_Results], Sequence[_Call]]:
    return lambda results: () if results else ((tool, {}),)


def _compare(results: _Results) -> Sequence[_Call]:
    """The two open notices that close first, and a calendar button for the first one."""
    if not results:
        return (("list_opportunities", {}),)
    if len(results) > 1:
        return ()
    closing = [
        item["notice_id"]
        for item in results[0].get("notices", ())  # soonest deadline first
        if item["phase"] == "open" and item["days_left"] is not None
    ][:2]
    details: list[_Call] = [("get_notice_detail", {"notice_id": id_}) for id_ in closing]
    return [*details, *(("propose_calendar", {"notice_id": id_}) for id_ in closing[:1])]


PRESETS: tuple[Preset, ...] = (
    Preset(
        "my_opportunities",
        "eligibility",
        (
            "Menga mos eʼlonlar bormi?",
            "Menga qaysi eʼlonlar mos keladi?",
            "Какие объявления мне подходят?",
            "Есть ли объявления для меня?",
            "나에게 맞는 공지가 있어?",
            "내가 지원할 수 있는 공지 알려 줘",
            "Which notices fit me?",
            "Is there a notice for me?",
        ),
        _once("get_my_opportunities"),
    ),
    Preset(
        "compare_and_calendar",
        "compare",
        (
            "Eʼlonlarni solishtirib, muddati yaqinini taqvimga qoʻsh",
            "Сравни объявления и добавь ближайший срок в календарь",
            "두 공지 비교하고 마감 빠른 거 캘린더 줘",
            "공지 비교하고 캘린더 제안해 줘",
            "Compare the notices and add the soonest deadline to my calendar",
        ),
        _compare,
    ),
    Preset(
        "fraud",
        "fraud",
        (
            "Vositachi pul soʻrayapti, nima qilay?",
            "Посредник просит деньги, что делать?",
            "브로커가 돈을 달라고 하는데 어떻게 해?",
            "A broker asks me for money, what should I do?",
        ),
        _once("get_fraud_guidance"),
    ),
)

_APOSTROPHES = str.maketrans(dict.fromkeys("'`´‘’ʻʼʹ", ""))


def _key(text: str) -> str:
    """The letters and digits only: case, spacing, punctuation and apostrophes do not matter."""
    plain = unicodedata.normalize("NFKC", text).translate(_APOSTROPHES).casefold()
    return re.sub(r"[\W_]+", "", plain)


_BY_QUESTION = {_key(question): preset for preset in PRESETS for question in preset.questions}


def find_preset(text: str) -> Preset | None:
    """The preset of exactly this question. A similar one may ask for something else, and the
    rule-engine summary is never wrong, so nothing is guessed."""
    return _BY_QUESTION.get(_key(text))


class PresetLlm:
    """:class:`~app.llm.client.ChatLlm` that plays one preset. It writes no prose, so the output
    guard puts its own fixed sentence above the cards."""

    model = "preset"

    def __init__(self, preset: Preset) -> None:
        self._preset = preset

    def chat_with_tools(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        response_format: Mapping[str, Any] | None = None,
    ) -> ToolChatResult:
        # Earlier turns hold no tool messages, so all of them are from this turn.
        results = [json.loads(m["content"]) for m in messages if m["role"] == "tool"]
        calls = self._preset.next_calls(results)
        return ToolChatResult(
            None,
            tuple(
                LlmToolCall(f"preset_{len(results) + i}", name, json.dumps(args))
                for i, (name, args) in enumerate(calls)
            ),
        )

    def chat_structured[T: BaseModel](
        self,
        messages: Sequence[Mapping[str, Any]],
        schema: type[T],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> StructuredResult[T]:
        answer = {"answer_type": self._preset.answer_type, "commentary": "", "asked_slots": []}
        return StructuredResult(schema.model_validate(answer))


class UnavailableLlm:
    """Fails every call with ``reason``: the turn was refused before it reached the LLM (queue
    full, over the limit). The graph then answers as in an outage."""

    model = "unavailable"

    def __init__(self, reason: str) -> None:
        self._reason = reason

    def chat_with_tools(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        response_format: Mapping[str, Any] | None = None,
    ) -> ToolChatResult:
        raise LlmError(self._reason)

    def chat_structured[T: BaseModel](
        self,
        messages: Sequence[Mapping[str, Any]],
        schema: type[T],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> StructuredResult[T]:
        raise LlmError(self._reason)
