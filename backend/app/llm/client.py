"""The only LLM caller (000 REQ-000-28, 010 REQ-010-7·9·11).

* :class:`QwenClient` calls the lab Qwen server through its OpenAI-compatible API. The input
  is the system prompt and the notice body only: no user data, no attachment content.
  Structured output is requested with the ``LlmExtraction`` JSON Schema, ``temperature=0``
  and a 60 second limit.
* :class:`RecordedLlm` answers with a fixture's ``llm.json`` and never touches the network
  (``--llm recorded``, REQ-010-11).
* :func:`extract_with_retry` makes one more call after a failure (REQ-010-9).
* ``QwenClient.reextract`` asks again with the code's verification errors (T-28, the bounded
  evaluator-optimizer loop of ``app.ingest.collect.verify_with_feedback``). A client without it
  (``RecordedLlm``, test fakes) is simply never asked again.

The chat agent (060 REQ-060-2) uses the same client through :class:`ChatLlm`:

* ``chat_with_tools`` (``tools``, no ``response_format``) and ``chat_structured``
  (``response_format``, no ``tools``) are separate calls because the server answers HTTP 400
  to both at once (T-20 probe 6). :class:`ChatRequest` refuses the mix before it is sent.
* ``enable_thinking`` is off by default: reasoning used up the whole ``max_tokens`` and left
  an empty answer (T-20 probe 2).
* ``app.llm.cassette`` records and replays these two calls.

Keys, base URLs and request headers are never logged or stored (REQ-010-22, REQ-000-26).
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

import httpx
from openai import OpenAI
from pydantic import BaseModel, ValidationError

from app.llm.prompts import (
    EXTRACTION_SYSTEM_PROMPT,
    extraction_feedback,
    summary_system_prompt,
)
from app.schemas.common import Lang
from app.schemas.extraction import LlmExtraction

__all__ = [
    "LLM_TIMEOUT_SECONDS",
    "LLM_ATTEMPTS",
    "RECORDED_MODEL",
    "LlmError",
    "LlmClient",
    "ReextractingLlm",
    "can_reextract",
    "QwenClient",
    "RecordedLlm",
    "extraction_json_schema",
    "parse_extraction",
    "extract_with_retry",
    "USER_AGENT",
    "CHAT_TIMEOUT_SECONDS",
    "AGENT_MAX_TOKENS",
    "SYNTHESIZE_MAX_TOKENS",
    "THINKING_MIN_TOKENS",
    "ALWAYS_THINKING_MIN_TOKENS",
    "ALWAYS_THINKING_TIMEOUT_SECONDS",
    "ReasoningEffort",
    "ChatOptions",
    "ChatRequest",
    "LlmUsage",
    "LlmToolCall",
    "ToolChatResult",
    "StructuredResult",
    "ChatLlm",
    "structured_format",
    "tools_request",
    "structured_request",
]

logger = logging.getLogger("app.llm")

LLM_TIMEOUT_SECONDS = 60.0
"""REQ-010-7."""

LLM_ATTEMPTS = 2
"""REQ-010-9: the first call and one retry."""

RECORDED_MODEL = "recorded"
"""``ExtractionRun.model`` when the answer came from ``llm.json`` (never a real model name)."""

USER_AGENT = "uz-agents/0.1"
"""Sent with the chat calls (ADR-0006 probe 5). No contact or personal data in it."""

CHAT_TIMEOUT_SECONDS = 15.0
"""One chat call without thinking (REQ-060-2)."""

THINKING_TIMEOUT_SECONDS = 90.0
"""One chat call with thinking. 512 tokens took 7.96 s (T-20 probe 2), so
``THINKING_MIN_TOKENS`` take about 64 s."""

AGENT_MAX_TOKENS = 1024
SYNTHESIZE_MAX_TOKENS = 512
"""``max_tokens`` of the two chat calls without thinking (REQ-060-2)."""

THINKING_MIN_TOKENS = 4096
"""Least ``max_tokens`` with thinking on: less can end in an empty answer (ADR-0006, T-20)."""

ALWAYS_THINKING_MIN_TOKENS = 3072
"""Minimum ``max_tokens`` for always-thinking models (e.g. ``muse-glimmer-1.5-30b``) where
``chat_template_kwargs.enable_thinking=False`` is ignored and reasoning still consumes tokens.
Live Golden ``dev`` runs hit ``reason=truncated`` at 1536 on multi-turn Uzbek turns; 3072 gives
headroom for reasoning plus structured JSON."""

ALWAYS_THINKING_TIMEOUT_SECONDS = 25.0
"""Default per-call timeout for always-thinking models at ``reasoning_effort='low'``."""

ReasoningEffort = Literal["low", "medium", "high", "xhigh"]

_STANDARD_OPENAI_HOSTS = frozenset(
    {
        "generativelanguage.googleapis.com",
        "api.openai.com",
    }
)


def _is_standard_openai(base_url: str) -> bool:
    """Managed OpenAI/Gemini endpoints that reject vLLM-only ``extra_body`` fields."""
    host = (urlsplit(base_url).hostname or "").casefold()
    return host in _STANDARD_OPENAI_HOSTS


def _always_thinks(model: str) -> bool:
    """Models that think by default and take OpenAI ``reasoning_effort``."""
    lowered = model.casefold()
    return (
        "glimmer" in lowered or "muse" in lowered or lowered.startswith(("gemini-2.5", "gemini-3"))
    )


class LlmError(Exception):
    """An LLM call failed, timed out or gave an answer outside its schema."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class LlmClient(Protocol):
    """What the pipeline needs from an LLM."""

    model: str

    def extract(self, body_text: str) -> LlmExtraction:
        """One extraction call. Raises :class:`LlmError`."""
        ...

    def summarize(self, body_text: str, lang: Lang) -> str:
        """One summary call. Raises :class:`LlmError`."""
        ...


class ReextractingLlm(LlmClient, Protocol):
    """An :class:`LlmClient` that can answer again with verification feedback (T-28)."""

    def reextract(
        self, body_text: str, previous: LlmExtraction, issues: Sequence[tuple[str, str]]
    ) -> LlmExtraction:
        """One more extraction call. ``issues`` are ``(target, code)`` pairs of the failed
        checks, nothing else. Raises :class:`LlmError`."""
        ...


def can_reextract(client: object) -> bool:
    """Whether ``client`` has a callable ``reextract`` (``RecordedLlm`` has not)."""
    return callable(getattr(client, "reextract", None))


# --- chat contracts (060 REQ-060-1·2) ---------------------------------------------------------


@dataclass(frozen=True)
class ChatOptions:
    """Sampling of a chat call. The defaults are the service settings (T-20 probes)."""

    temperature: float = 0.7
    top_p: float = 0.95
    top_k: int = 20
    min_p: float = 0.0
    enable_thinking: bool = False
    max_tokens: int | None = None
    """``None``: the limit of the call, or ``THINKING_MIN_TOKENS`` with thinking on."""
    timeout: float | None = None
    """``None``: ``CHAT_TIMEOUT_SECONDS``, or ``THINKING_TIMEOUT_SECONDS`` with thinking on."""
    reasoning_effort: ReasoningEffort | None = None
    """Optional OpenAI ``reasoning_effort`` for always-thinking models (e.g. muse-glimmer)."""

    def __post_init__(self) -> None:
        if self.max_tokens is not None:
            least = THINKING_MIN_TOKENS if self.enable_thinking else 1
            if self.max_tokens < least:
                raise ValueError(f"max_tokens must be at least {least}")

    def token_limit(self, default: int) -> int:
        if self.max_tokens is not None:
            return self.max_tokens
        return THINKING_MIN_TOKENS if self.enable_thinking else default

    @property
    def time_limit(self) -> float:
        if self.timeout is not None:
            return self.timeout
        return THINKING_TIMEOUT_SECONDS if self.enable_thinking else CHAT_TIMEOUT_SECONDS


@dataclass(frozen=True)
class ChatRequest:
    """One chat completion request, independent of who answers it."""

    messages: Sequence[Mapping[str, Any]]
    max_tokens: int
    options: ChatOptions = ChatOptions()
    tools: Sequence[Mapping[str, Any]] | None = None
    response_format: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.tools and self.response_format:
            # The lab server: "Cannot use response_format or json_schema with tools."
            raise ValueError("tools and response_format cannot be sent in one LLM request")
        if self.options.enable_thinking and self.max_tokens < THINKING_MIN_TOKENS:
            raise ValueError(f"max_tokens must be at least {THINKING_MIN_TOKENS} with thinking")

    def payload(self) -> dict[str, Any]:
        """Request fields without the model. ``extra_body`` is merged into the JSON body."""
        fields: dict[str, Any] = {
            "messages": [dict(m) for m in self.messages],
            "temperature": self.options.temperature,
            "top_p": self.options.top_p,
            "max_tokens": self.max_tokens,
            "extra_body": {
                "top_k": self.options.top_k,
                "min_p": self.options.min_p,
                "chat_template_kwargs": {"enable_thinking": self.options.enable_thinking},
            },
        }
        if self.tools:
            fields["tools"] = [dict(t) for t in self.tools]
            fields["tool_choice"] = "auto"
            fields["parallel_tool_calls"] = True
        if self.response_format:
            fields["response_format"] = dict(self.response_format)
        if self.options.reasoning_effort is not None:
            fields["reasoning_effort"] = self.options.reasoning_effort
        return fields


@dataclass(frozen=True)
class LlmUsage:
    """Cost of one call. ``reasoning_chars`` is counted here: the server reports no
    reasoning tokens (T-20 probe 4)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    reasoning_chars: int = 0
    latency_ms: int = 0

    def __add__(self, other: LlmUsage) -> LlmUsage:
        return LlmUsage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
            self.cached_tokens + other.cached_tokens,
            self.reasoning_chars + other.reasoning_chars,
            self.latency_ms + other.latency_ms,
        )


@dataclass(frozen=True)
class LlmToolCall:
    """A tool call as the model wrote it. ``arguments`` is unchecked JSON text.

    ``extra_content`` carries provider-opaque metadata (such as Gemini 3's
    ``{"google": {"thought_signature": ...}}``) that must be echoed back on the next
    tool-call round.
    """

    id: str
    name: str
    arguments: str
    extra_content: dict[str, Any] | None = field(default=None, hash=False)


@dataclass(frozen=True)
class ToolChatResult:
    """Answer of ``chat_with_tools``."""

    content: str | None
    tool_calls: tuple[LlmToolCall, ...] = ()
    usage: LlmUsage = LlmUsage()

    def to_message(self) -> dict[str, Any]:
        """The assistant message for the next request.

        ``content`` next to tool calls is dropped: the model talks to itself there and
        nothing has been checked yet (REQ-060-1).
        """
        if not self.tool_calls:
            return {"role": "assistant", "content": self.content or ""}
        items: list[dict[str, Any]] = []
        for call in self.tool_calls:
            item: dict[str, Any] = {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            if call.extra_content is not None:
                item["extra_content"] = call.extra_content
            items.append(item)
        return {"role": "assistant", "content": None, "tool_calls": items}


@dataclass(frozen=True)
class StructuredResult[T: BaseModel]:
    """Answer of ``chat_structured``, already validated."""

    value: T
    usage: LlmUsage = LlmUsage()


class ChatLlm(Protocol):
    """What the agent needs from an LLM: the Qwen client, a cassette or a script.

    Both calls raise :class:`LlmError` when there is no usable answer, and ``ValueError``
    when ``tools`` and ``response_format`` are given together.
    """

    model: str

    def chat_with_tools(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        *,
        options: ChatOptions = ...,
        response_format: Mapping[str, Any] | None = None,
    ) -> ToolChatResult: ...

    def chat_structured[T: BaseModel](
        self,
        messages: Sequence[Mapping[str, Any]],
        schema: type[T],
        *,
        options: ChatOptions = ...,
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> StructuredResult[T]: ...


def structured_format(schema: type[BaseModel]) -> dict[str, Any]:
    """``response_format`` for a pydantic model, as ``extract`` sends it."""
    return {
        "type": "json_schema",
        "json_schema": {
            "name": schema.__name__,
            "schema": schema.model_json_schema(),
            "strict": True,
        },
    }


def tools_request(
    messages: Sequence[Mapping[str, Any]],
    tools: Sequence[Mapping[str, Any]],
    options: ChatOptions,
    response_format: Mapping[str, Any] | None = None,
) -> ChatRequest:
    """The request of ``chat_with_tools``. Raises ``ValueError`` with ``response_format``."""
    return ChatRequest(
        messages,
        options.token_limit(AGENT_MAX_TOKENS),
        options,
        tools=tools,
        response_format=response_format,
    )


def structured_request(
    messages: Sequence[Mapping[str, Any]],
    schema: type[BaseModel],
    options: ChatOptions,
    tools: Sequence[Mapping[str, Any]] | None = None,
) -> ChatRequest:
    """The request of ``chat_structured``. Raises ``ValueError`` with ``tools``."""
    return ChatRequest(
        messages,
        options.token_limit(SYNTHESIZE_MAX_TOKENS),
        options,
        tools=tools,
        response_format=structured_format(schema),
    )


def _count(value: Any) -> int:
    return value if isinstance(value, int) and value > 0 else 0


def _read_usage(response: Any, message: Any, latency_ms: int) -> LlmUsage:
    """Token counts of a response. A missing field counts as 0, it is never an error."""
    usage = getattr(response, "usage", None)
    details = getattr(usage, "prompt_tokens_details", None)
    reasoning = getattr(message, "reasoning_content", None) or getattr(message, "reasoning", None)
    return LlmUsage(
        prompt_tokens=_count(getattr(usage, "prompt_tokens", None)),
        completion_tokens=_count(getattr(usage, "completion_tokens", None)),
        cached_tokens=_count(getattr(details, "cached_tokens", None)),
        reasoning_chars=len(reasoning) if isinstance(reasoning, str) else 0,
        latency_ms=latency_ms,
    )


def _read_tool_call(call: Any) -> LlmToolCall:
    """One tool call. Without an id or a name it can neither run nor be answered, and
    leaving it out would hide that the model asked for something."""
    function = getattr(call, "function", None)
    call_id, name = getattr(call, "id", None), getattr(function, "name", None)
    arguments = getattr(function, "arguments", None) or ""
    if not all(isinstance(v, str) for v in (call_id, name, arguments)) or not (call_id and name):
        raise LlmError("invalid_tool_call")
    extra = getattr(call, "extra_content", None)
    if extra is None and isinstance(getattr(call, "model_extra", None), Mapping):
        extra = call.model_extra.get("extra_content")
    extra_dict = dict(extra) if isinstance(extra, Mapping) else None
    return LlmToolCall(call_id, name, arguments, extra_dict)


def extraction_json_schema() -> dict[str, Any]:
    """JSON Schema of ``LlmExtraction`` sent as structured output (no date fields)."""
    return LlmExtraction.model_json_schema()


def _extraction_format() -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "LlmExtraction",
            "schema": extraction_json_schema(),
            "strict": True,
        },
    }


def parse_extraction(content: str | bytes) -> LlmExtraction:
    """Validate an answer (unknown fields, wrong-type params, ranges: REQ-010-9)."""
    try:
        return LlmExtraction.model_validate_json(content)
    except ValidationError:
        raise LlmError("schema_mismatch") from None


class QwenClient:
    """OpenAI-compatible chat client for the lab Qwen server."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = LLM_TIMEOUT_SECONDS,
        http_client: httpx.Client | None = None,
        timer: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.model = model
        self._timer = timer
        self._standard_openai = _is_standard_openai(base_url)
        self._client = OpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
            max_retries=0,  # retries are counted by extract_with_retry (REQ-010-9)
            http_client=http_client,
        )

    def __repr__(self) -> str:  # never show the key or the URL
        return f"QwenClient(model={self.model!r})"

    def _complete(
        self,
        system: str,
        body_text: str,
        *,
        follow_up: Sequence[Mapping[str, Any]] = (),
        **extra: Any,
    ) -> str:
        if _always_thinks(self.model) and "reasoning_effort" not in extra:
            extra = {**extra, "reasoning_effort": "low"}
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": body_text},
                    *(dict(m) for m in follow_up),
                ],
                temperature=0,
                **extra,
            )
        except Exception as exc:  # network, timeout, HTTP status
            raise LlmError(type(exc).__name__) from None
        try:
            content = response.choices[0].message.content
        except (AttributeError, IndexError, TypeError):
            raise LlmError("empty_response") from None
        if not content:
            raise LlmError("empty_response")
        return content

    def extract(self, body_text: str) -> LlmExtraction:
        content = self._complete(
            EXTRACTION_SYSTEM_PROMPT, body_text, response_format=_extraction_format()
        )
        return parse_extraction(content)

    def reextract(
        self, body_text: str, previous: LlmExtraction, issues: Sequence[tuple[str, str]]
    ) -> LlmExtraction:
        """The same question once more, with the previous answer and only the failed checks.

        The previous answer goes back as the assistant turn: it is schema-checked JSON that the
        model wrote from the same body, so it carries nothing the body did not.
        """
        content = self._complete(
            EXTRACTION_SYSTEM_PROMPT,
            body_text,
            follow_up=(
                {"role": "assistant", "content": previous.model_dump_json()},
                {"role": "user", "content": extraction_feedback(issues)},
            ),
            response_format=_extraction_format(),
        )
        return parse_extraction(content)

    def summarize(self, body_text: str, lang: Lang) -> str:
        return self._complete(summary_system_prompt(lang), body_text).strip()

    # --- chat (060 REQ-060-2) ---

    def _chat(self, request: ChatRequest) -> tuple[Any, LlmUsage]:
        """Send one request. Returns the first choice and the usage."""
        started = self._timer()
        payload = request.payload()
        if self._standard_openai:
            payload.pop("extra_body", None)
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                timeout=request.options.time_limit,
                extra_headers={"User-Agent": USER_AGENT},
                **payload,
            )
        except Exception as exc:  # network, timeout, HTTP status
            raise LlmError(type(exc).__name__) from None
        latency_ms = max(0, round((self._timer() - started) * 1000))
        try:
            choice = response.choices[0]
            message = choice.message
        except (AttributeError, IndexError, TypeError):
            raise LlmError("empty_response") from None
        if message is None:
            raise LlmError("empty_response")
        usage = _read_usage(response, message, latency_ms)
        return choice, usage

    def _adapt_options(self, options: ChatOptions, default_max: int) -> ChatOptions:
        """Apply model-specific reasoning controls without changing Qwen defaults."""
        if not _always_thinks(self.model):
            return options
        effort: ReasoningEffort = options.reasoning_effort or (
            "high" if options.enable_thinking else "low"
        )
        if options.enable_thinking:
            max_tokens = options.max_tokens
            timeout = options.timeout
        else:
            base_tokens = options.max_tokens if options.max_tokens is not None else default_max
            max_tokens = max(base_tokens, ALWAYS_THINKING_MIN_TOKENS)
            timeout = (
                options.timeout if options.timeout is not None else ALWAYS_THINKING_TIMEOUT_SECONDS
            )
        return replace(
            options,
            reasoning_effort=effort,
            max_tokens=max_tokens,
            timeout=timeout,
        )

    def chat_with_tools(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        response_format: Mapping[str, Any] | None = None,
    ) -> ToolChatResult:
        """One agent round. ``response_format`` exists only to be refused with ``tools``."""
        adapted = self._adapt_options(options, AGENT_MAX_TOKENS)
        choice, usage = self._chat(tools_request(messages, tools, adapted, response_format))
        sent = choice.message.tool_calls or ()
        if sent and choice.finish_reason == "length":  # the last arguments may be cut
            raise LlmError("truncated")
        calls = tuple(_read_tool_call(call) for call in sent)
        content = choice.message.content
        if not calls and not content:
            raise LlmError("truncated" if choice.finish_reason == "length" else "empty_response")
        return ToolChatResult(content, calls, usage)

    def chat_structured[T: BaseModel](
        self,
        messages: Sequence[Mapping[str, Any]],
        schema: type[T],
        *,
        options: ChatOptions = ChatOptions(),  # noqa: B008 - frozen
        tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> StructuredResult[T]:
        """One answer that fits ``schema``. ``tools`` exists only to be refused."""
        adapted = self._adapt_options(options, SYNTHESIZE_MAX_TOKENS)
        choice, usage = self._chat(structured_request(messages, schema, adapted, tools))
        content = choice.message.content
        if not content:
            raise LlmError("truncated" if choice.finish_reason == "length" else "empty_response")
        try:
            return StructuredResult(schema.model_validate_json(content), usage)
        except ValidationError:
            raise LlmError(
                "truncated" if choice.finish_reason == "length" else "schema_mismatch"
            ) from None


class RecordedLlm:
    """``--llm recorded``: the fixture's ``llm.json`` is the answer (REQ-010-11)."""

    model = RECORDED_MODEL

    def __init__(self, llm_json: Path) -> None:
        self._path = llm_json

    def extract(self, body_text: str) -> LlmExtraction:
        try:
            raw = self._path.read_bytes()
        except OSError:
            raise LlmError("recorded_missing") from None
        try:
            json.loads(raw)
        except ValueError:
            raise LlmError("recorded_invalid") from None
        return parse_extraction(raw)

    def summarize(self, body_text: str, lang: Lang) -> str:
        raise LlmError("recorded_has_no_summary")


def extract_with_retry(client: LlmClient, body_text: str) -> LlmExtraction:
    """Call once, retry once on failure, then raise (REQ-010-9, DT-010-21)."""
    last: LlmError | None = None
    for attempt in range(1, LLM_ATTEMPTS + 1):
        try:
            return client.extract(body_text)
        except LlmError as exc:
            last = exc
            logger.warning("llm_extract_failed attempt=%d reason=%s", attempt, exc.reason)
    assert last is not None
    raise last
