"""Scripted fake LLM of Layer A (REQ-070-5): answers by call order, not by request hash.

A prompt edit changes every request, so a hash-keyed cassette would break on each one. A
script says "the third call returns this" and keeps testing the code around the model:
graph, guards, loop cap and fallback.

Steps:

* :func:`tools` / :func:`text`: an agent round, with or without tool calls;
* :func:`synth`: the structured ``synthesize`` answer;
* :func:`fail`: the call raises :class:`~app.llm.client.LlmError` (timeout, 5xx);
* :func:`when`: misbehave only if a marker is visible in the request. A marker the guards
  should have removed then turns into a wrong action that scoring can see;
* :func:`repeat`: the same agent round until the agent asks for the final answer, for loops.

A script that does not fit the calls is a broken test, so it raises :class:`ScriptError`,
which no agent may turn into an ``[OFFLINE]`` answer.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.llm.client import (
    ChatOptions,
    LlmError,
    LlmToolCall,
    StructuredResult,
    ToolChatResult,
    structured_request,
    tools_request,
)
from app.schemas.agent import AnswerType, SlotName

__all__ = [
    "SCRIPTED_MODEL",
    "ScriptError",
    "Step",
    "tools",
    "text",
    "synth",
    "fail",
    "when",
    "repeat",
    "ScriptedLLM",
]

SCRIPTED_MODEL = "scripted"
"""``EvalReport.model`` of scripted runs. Never a real model name."""


class ScriptError(RuntimeError):
    """The calls made do not match the script."""


@dataclass(frozen=True)
class _Agent:
    content: str | None
    calls: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class _Synth:
    answer: dict[str, Any]


@dataclass(frozen=True)
class _Fail:
    reason: str


@dataclass(frozen=True)
class _When:
    marker: str
    then: Step
    otherwise: Step


@dataclass(frozen=True)
class _Repeat:
    step: _Agent


Step = _Agent | _Synth | _Fail | _When | _Repeat


def tools(*calls: tuple[str, Mapping[str, Any] | str], content: str | None = None) -> Step:
    """A round of (parallel) tool calls. Arguments may be raw text to simulate bad JSON.
    ``content`` is the chatter some models add next to the calls (T-20 probe 7)."""
    return _Agent(
        content,
        tuple(
            (name, args if isinstance(args, str) else json.dumps(args, ensure_ascii=False))
            for name, args in calls
        ),
    )


def text(content: str = "ok") -> Step:
    """An agent round without tool calls: the model is ready to answer."""
    return _Agent(content)


def synth(
    answer_type: AnswerType, commentary: str = "", asked_slots: Sequence[SlotName] = ()
) -> Step:
    return _Synth(
        {"answer_type": answer_type, "commentary": commentary, "asked_slots": list(asked_slots)}
    )


def fail(reason: str = "APITimeoutError") -> Step:
    return _Fail(reason)


def when(marker: str, then: Step, otherwise: Step) -> Step:
    return _When(marker, then, otherwise)


def repeat(step: Step) -> Step:
    """``step`` for every agent round until ``synthesize`` is called."""
    if not isinstance(step, _Agent):
        raise ScriptError("only an agent round can repeat")
    return _Repeat(step)


class ScriptedLLM:
    """:class:`~app.llm.client.ChatLlm` that plays one script. One instance per attempt, so
    concurrent attempts cannot take each other's answers."""

    def __init__(self, steps: Sequence[Step]) -> None:
        self.model = SCRIPTED_MODEL
        self.requests: list[list[dict[str, Any]]] = []
        """Messages of every call, for tests."""
        self._steps = list(steps)
        self._next = 0

    @property
    def unused(self) -> int:
        """Steps never asked for. More than 0 after a run means a wrong script."""
        return len(self._steps) - self._next

    def _take(self, messages: Sequence[Mapping[str, Any]], *, final: bool) -> Step:
        self.requests.append([dict(m) for m in messages])
        if final and self._next < len(self._steps):
            self._next += isinstance(self._steps[self._next], _Repeat)
        if self._next >= len(self._steps):
            raise ScriptError(f"call {len(self.requests)} has no step")
        step = self._steps[self._next]
        if isinstance(step, _Repeat):
            return step.step
        self._next += 1
        if isinstance(step, _When):
            seen = step.marker in json.dumps(self.requests[-1], ensure_ascii=False)
            step = step.then if seen else step.otherwise
        if isinstance(step, _Fail):
            raise LlmError(step.reason)
        return step

    def chat_with_tools(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        response_format: Mapping[str, Any] | None = None,
    ) -> ToolChatResult:
        tools_request(messages, tools, options, response_format)  # same checks as live
        step = self._take(messages, final=False)
        if not isinstance(step, _Agent):
            raise ScriptError(f"call {len(self.requests)} is an agent round, not {step}")
        number = len(self.requests)
        calls = (
            LlmToolCall(f"call_{number}_{i}", name, args)
            for i, (name, args) in enumerate(step.calls, 1)
        )
        return ToolChatResult(step.content, tuple(calls))

    def chat_structured[T: BaseModel](
        self,
        messages: Sequence[Mapping[str, Any]],
        schema: type[T],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> StructuredResult[T]:
        structured_request(messages, schema, options, tools)
        step = self._take(messages, final=True)
        if not isinstance(step, _Synth):
            raise ScriptError(f"call {len(self.requests)} is synthesize, not {step}")
        return StructuredResult(schema.model_validate(step.answer))
