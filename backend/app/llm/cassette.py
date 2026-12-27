"""Record and replay of chat calls, for tests, offline runs and Playground presets.

A cassette keeps the hash of each request and its answer. Request text is never written, so
a cassette cannot leak a prompt, a message, a key or a URL. Requests are matched by hash
(model, messages, tools or schema, sampling), and the same request recorded twice is played
back in recording order.

A request that is not in the cassette raises :class:`CassetteMiss`. That is not an
:class:`~app.llm.client.LlmError` on purpose: an agent turns an ``LlmError`` into an
``[OFFLINE]`` answer, and a stale cassette must fail loudly instead (070 REQ-070-5).

Not for prompt regression tests: there a prompt edit changes every hash. Those use the
scripted LLM of ``app.eval.scripted_llm``, which answers by call order.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from app.llm.client import (
    ChatLlm,
    ChatOptions,
    ChatRequest,
    LlmError,
    LlmToolCall,
    LlmUsage,
    StructuredResult,
    ToolChatResult,
    structured_request,
    tools_request,
)

__all__ = ["CassetteMiss", "Cassette", "RecordingLlm", "ReplayLlm"]

_VERSION = 1


class CassetteMiss(RuntimeError):
    """The cassette has no (more) answers for this request. There is no live fallback."""


def _key(model: str, request: ChatRequest) -> str:
    text = json.dumps(
        {"model": model, **request.payload()}, ensure_ascii=False, sort_keys=True, default=str
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Cassette:
    """Answers by request hash. Safe to share between the threads of one run."""

    def __init__(self, model: str, entries: Sequence[Mapping[str, Any]] = ()) -> None:
        self.model = model
        self._entries: list[dict[str, Any]] = [dict(e) for e in entries]
        self._queues: dict[str, deque[dict[str, Any]]] = defaultdict(deque)
        for entry in self._entries:
            self._queues[entry["key"]].append(entry)
        self._lock = threading.Lock()

    def add(self, key: str, answer: Mapping[str, Any]) -> None:
        with self._lock:
            self._entries.append({"key": key, **answer})

    def take(self, key: str) -> dict[str, Any]:
        with self._lock:
            queue = self._queues.get(key)
            if not queue:
                raise CassetteMiss(f"no recorded answer for request {key[:12]}")
            return queue.popleft()

    def save(self, path: Path) -> None:
        data = {"version": _VERSION, "model": self.model, "entries": self._entries}
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
        path.write_text(text, encoding="utf-8", newline="\n")

    @classmethod
    def load(cls, path: Path) -> Cassette:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != _VERSION:
            raise ValueError("unknown cassette version")
        return cls(data["model"], data["entries"])


class RecordingLlm:
    """Passes calls to ``inner`` and keeps the answers, failures included."""

    def __init__(self, inner: ChatLlm) -> None:
        self.model = inner.model
        self.cassette = Cassette(inner.model)
        self._inner = inner

    def chat_with_tools(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        response_format: Mapping[str, Any] | None = None,
    ) -> ToolChatResult:
        key = _key(self.model, tools_request(messages, tools, options, response_format))
        try:
            result = self._inner.chat_with_tools(messages, tools, options=options)
        except LlmError as exc:
            self.cassette.add(key, {"error": exc.reason})
            raise
        self.cassette.add(
            key,
            {
                "content": result.content,
                "tool_calls": [
                    {k: v for k, v in asdict(c).items() if k != "extra_content" or v is not None}
                    for c in result.tool_calls
                ],
                "usage": asdict(result.usage),
            },
        )
        return result

    def chat_structured[T: BaseModel](
        self,
        messages: Sequence[Mapping[str, Any]],
        schema: type[T],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> StructuredResult[T]:
        key = _key(self.model, structured_request(messages, schema, options, tools))
        try:
            result = self._inner.chat_structured(messages, schema, options=options)
        except LlmError as exc:
            self.cassette.add(key, {"error": exc.reason})
            raise
        self.cassette.add(
            key, {"value": result.value.model_dump(mode="json"), "usage": asdict(result.usage)}
        )
        return result


class ReplayLlm:
    """Answers from a cassette only. It holds no client, so it cannot go live."""

    def __init__(self, cassette: Cassette) -> None:
        self.model = cassette.model
        self._cassette = cassette

    def _take(self, request: ChatRequest) -> dict[str, Any]:
        entry = self._cassette.take(_key(self.model, request))
        if "error" in entry:
            raise LlmError(entry["error"])
        return entry

    def chat_with_tools(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        response_format: Mapping[str, Any] | None = None,
    ) -> ToolChatResult:
        entry = self._take(tools_request(messages, tools, options, response_format))
        return ToolChatResult(
            entry["content"],
            tuple(LlmToolCall(**c) for c in entry["tool_calls"]),
            LlmUsage(**entry["usage"]),
        )

    def chat_structured[T: BaseModel](
        self,
        messages: Sequence[Mapping[str, Any]],
        schema: type[T],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> StructuredResult[T]:
        entry = self._take(structured_request(messages, schema, options, tools))
        try:
            return StructuredResult(
                schema.model_validate(entry["value"]), LlmUsage(**entry["usage"])
            )
        except ValidationError:
            raise LlmError("schema_mismatch") from None
