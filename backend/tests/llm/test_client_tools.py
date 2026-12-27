"""Chat calls of the LLM client and the cassette (060 REQ-060-1·2, 070 REQ-070-5).

The Qwen client talks to ``httpx.MockTransport``; nothing leaves the machine.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.llm.cassette import Cassette, CassetteMiss, RecordingLlm, ReplayLlm
from app.llm.client import (
    ALWAYS_THINKING_MIN_TOKENS,
    ALWAYS_THINKING_TIMEOUT_SECONDS,
    CHAT_TIMEOUT_SECONDS,
    THINKING_MIN_TOKENS,
    THINKING_TIMEOUT_SECONDS,
    USER_AGENT,
    ChatOptions,
    ChatRequest,
    LlmError,
    LlmToolCall,
    LlmUsage,
    QwenClient,
    ToolChatResult,
    structured_format,
)
from app.schemas.agent import AgentCommentary

BASE_URL = "http://qwen.test/v1"
API_KEY = "test-key-not-real"
MESSAGES = [{"role": "user", "content": "SECRET-QUESTION"}]
TOOLS = [{"type": "function", "function": {"name": "t", "description": "d", "parameters": {}}}]
ANSWER = {"answer_type": "general", "commentary": "ok", "asked_slots": []}
USAGE = {
    "prompt_tokens": 424,
    "completion_tokens": 36,
    "total_tokens": 460,
    "prompt_tokens_details": {"cached_tokens": 404},
}


def message(content: str | None = None, *calls: tuple[str, str], **extra: Any) -> dict[str, Any]:
    tool_calls = [
        {"id": f"id{i}", "type": "function", "function": {"name": n, "arguments": a}}
        for i, (n, a) in enumerate(calls)
    ]
    return {"role": "assistant", "content": content, "tool_calls": tool_calls or None, **extra}


class Server:
    """Answers with the given messages, HTTP statuses or exceptions, in order."""

    def __init__(self, *answers: Any, finish: str = "stop", usage: Any = USAGE) -> None:
        self.answers, self.finish, self.usage = list(answers), finish, usage
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, int):
            return httpx.Response(answer, json={"error": {"message": "SECRET-QUESTION"}})
        if answer == "timeout":
            raise httpx.ReadTimeout("SECRET-QUESTION", request=request)
        choice = {"index": 0, "message": answer, "finish_reason": self.finish}
        body = {"id": "x", "object": "chat.completion", "created": 0, "model": "m"}
        return httpx.Response(200, json=body | {"choices": [choice], "usage": self.usage})

    def client(self, model: str = "qwen-test") -> QwenClient:
        ticks = iter(range(0, 1000, 2))  # every call takes "2 seconds"
        return QwenClient(
            base_url=BASE_URL,
            api_key=API_KEY,
            model=model,
            http_client=httpx.Client(transport=httpx.MockTransport(self)),
            timer=lambda: float(next(ticks)),
        )

    def payload(self, index: int = 0) -> dict[str, Any]:
        return json.loads(self.requests[index].content)


@pytest.mark.spec("REQ-060-2")
def test_chat_with_tools_request() -> None:
    server = Server(message(None, ("t", '{"a": 1}'), ("t", '{"a": 2}')), finish="tool_calls")
    result = server.client().chat_with_tools(MESSAGES, TOOLS)
    payload = server.payload()
    assert payload["tools"] == TOOLS and payload["parallel_tool_calls"] is True
    assert "response_format" not in payload
    assert payload["chat_template_kwargs"] == {"enable_thinking": False}
    assert payload["max_tokens"] == 1024 and "extra_body" not in payload
    (request,) = server.requests
    assert request.headers["User-Agent"] == USER_AGENT == "uz-agents/0.1"
    assert request.extensions["timeout"]["read"] == CHAT_TIMEOUT_SECONDS == 15
    assert [(c.name, c.arguments) for c in result.tool_calls] == [
        ("t", '{"a": 1}'),
        ("t", '{"a": 2}'),
    ]


@pytest.mark.spec("REQ-060-2")
def test_chat_structured_request() -> None:
    server = Server(message(json.dumps(ANSWER)))
    result = server.client().chat_structured(MESSAGES, AgentCommentary)
    payload = server.payload()
    assert payload["response_format"] == structured_format(AgentCommentary)
    assert "tools" not in payload and "tool_choice" not in payload
    assert payload["max_tokens"] == 512
    assert result.value == AgentCommentary(**ANSWER)


@pytest.mark.spec("REQ-060-1")
def test_tools_and_response_format_never_leave_together() -> None:
    """T-20 probe 6: the server answers HTTP 400 to both, so nothing is sent."""
    server = Server()
    client, schema = server.client(), structured_format(AgentCommentary)
    with pytest.raises(ValueError, match="tools and response_format"):
        client.chat_with_tools(MESSAGES, TOOLS, response_format=schema)
    with pytest.raises(ValueError, match="tools and response_format"):
        client.chat_structured(MESSAGES, AgentCommentary, tools=TOOLS)
    with pytest.raises(ValueError, match="tools and response_format"):
        ChatRequest(MESSAGES, 10, tools=TOOLS, response_format=schema)
    assert server.requests == []


@pytest.mark.spec("REQ-060-2")
def test_usage_is_collected() -> None:
    server = Server(message("hi", reasoning_content="abcde"), message("hi"))
    result = server.client().chat_with_tools(MESSAGES, TOOLS)
    assert result.usage == LlmUsage(424, 36, 404, 5, 2000)
    bare = Server(message("hi"), usage=None)
    assert bare.client().chat_with_tools(MESSAGES, TOOLS).usage == LlmUsage(latency_ms=2000)
    assert LlmUsage(1, 2, 3, 4, 5) + LlmUsage(1, 1, 1, 1, 1) == LlmUsage(2, 3, 4, 5, 6)


def test_thinking_gets_enough_tokens() -> None:
    """T-20 probe 2: with thinking on, 512 tokens gave an empty answer."""
    server = Server(message("hi"))
    server.client().chat_with_tools(MESSAGES, TOOLS, options=ChatOptions(enable_thinking=True))
    assert server.payload()["max_tokens"] == THINKING_MIN_TOKENS
    assert server.payload()["chat_template_kwargs"] == {"enable_thinking": True}
    with pytest.raises(ValueError, match="4096"):
        ChatOptions(enable_thinking=True, max_tokens=512)
    with pytest.raises(ValueError, match="4096"):  # built without the client's helpers
        ChatRequest([], 128, ChatOptions(enable_thinking=True))
    assert ChatRequest([], 128).max_tokens == 128


def test_thinking_gets_enough_time() -> None:
    """4096 tokens take about 64 s at the measured speed. 15 s would time out."""
    server = Server(message("hi"), message("hi"))
    for options in (ChatOptions(enable_thinking=True), ChatOptions(timeout=3)):
        server.client().chat_with_tools(MESSAGES, TOOLS, options=options)
    limits = [r.extensions["timeout"]["read"] for r in server.requests]
    assert limits == [THINKING_TIMEOUT_SECONDS, 3] and THINKING_TIMEOUT_SECONDS >= 64


@pytest.mark.parametrize(
    ("answer", "finish", "reason"),
    [
        (500, "stop", "InternalServerError"),
        ("timeout", "stop", "APITimeoutError"),
        (message(""), "stop", "empty_response"),
        (message(""), "length", "truncated"),
        (message(None, ("t", '{"a": ')), "length", "truncated"),
    ],
)
def test_failures_are_llm_errors_without_user_text(answer, finish, reason) -> None:
    server = Server(answer, finish=finish)
    with pytest.raises(LlmError) as error:
        server.client().chat_with_tools(MESSAGES, TOOLS)
    assert error.value.reason == reason and "SECRET" not in str(error.value)
    assert len(server.requests) == 1  # the SDK does not retry on its own


def test_missing_message_is_an_llm_error() -> None:
    client = Server(None, None).client()
    with pytest.raises(LlmError, match="empty_response"):
        client.chat_with_tools(MESSAGES, TOOLS)
    with pytest.raises(LlmError, match="empty_response"):
        client.chat_structured(MESSAGES, AgentCommentary)


@pytest.mark.parametrize(
    "broken",
    [
        {"id": "a", "type": "function", "function": {"name": None, "arguments": "{}"}},
        {"id": "a", "type": "function", "function": {"name": "", "arguments": "{}"}},
        {"id": "a", "type": "function", "function": {"arguments": "{}"}},
        {"id": "a", "type": "function", "function": None},
        {"id": "a", "type": "function"},
        {"id": None, "type": "function", "function": {"name": "t", "arguments": "{}"}},
        {"id": "a", "type": "function", "function": {"name": "t", "arguments": {"a": 1}}},
    ],
)
def test_unusable_tool_call_is_an_llm_error(broken) -> None:
    good = message("text", ("t", "{}"))
    good["tool_calls"].append(broken)  # one good call beside it does not hide it
    with pytest.raises(LlmError, match="invalid_tool_call"):
        Server(good).client().chat_with_tools(MESSAGES, TOOLS)


@pytest.mark.parametrize(
    ("content", "finish", "reason"),
    [("{}", "stop", "schema_mismatch"), ('{"answer', "length", "truncated")],
)
def test_structured_answer_must_fit_the_schema(content, finish, reason) -> None:
    with pytest.raises(LlmError) as error:
        Server(message(content), finish=finish).client().chat_structured(MESSAGES, AgentCommentary)
    assert error.value.reason == reason


@pytest.mark.spec("REQ-060-1")
def test_chatter_next_to_tool_calls_is_dropped() -> None:
    with_calls = ToolChatResult("I will check", (LlmToolCall("id", "t", "{}"),)).to_message()
    assert with_calls["content"] is None and with_calls["tool_calls"][0]["id"] == "id"
    assert ToolChatResult("done").to_message() == {"role": "assistant", "content": "done"}


# --- cassette ---------------------------------------------------------------------------------


@pytest.mark.spec("REQ-070-5")
def test_record_then_replay(tmp_path) -> None:
    server = Server(
        message(None, ("t", "{}")), message("second"), message(json.dumps(ANSWER)), "timeout"
    )
    recorder = RecordingLlm(server.client())
    other = [{"role": "user", "content": "other"}]

    def play(llm) -> list[Any]:
        first = llm.chat_with_tools(MESSAGES, TOOLS)
        second = llm.chat_with_tools(MESSAGES, TOOLS)  # same request, next answer
        final = llm.chat_structured(MESSAGES, AgentCommentary)
        with pytest.raises(LlmError) as error:
            llm.chat_with_tools(other, TOOLS)
        return [first, second, final, error.value.reason]

    live = play(recorder)
    path = tmp_path / "cassettes" / "demo.json"
    recorder.cassette.save(path)
    assert play(ReplayLlm(Cassette.load(path))) == live
    text = path.read_text(encoding="utf-8")
    for secret in ("SECRET-QUESTION", API_KEY, BASE_URL):
        assert secret not in text


@pytest.mark.spec("REQ-070-5")
def test_cassette_miss_is_loud() -> None:
    """Not an ``LlmError``: an agent would hide that behind an offline answer."""
    llm = ReplayLlm(Cassette("m"))
    with pytest.raises(CassetteMiss):
        llm.chat_with_tools(MESSAGES, TOOLS)
    assert not issubclass(CassetteMiss, LlmError)
    with pytest.raises(ValueError, match="tools and response_format"):
        llm.chat_structured(MESSAGES, AgentCommentary, tools=TOOLS)


def test_changed_sampling_is_another_request() -> None:
    recorder = RecordingLlm(Server(message("hi")).client())
    recorder.chat_with_tools(MESSAGES, TOOLS)
    entries = json.loads(json.dumps(recorder.cassette._entries))
    with pytest.raises(CassetteMiss):
        ReplayLlm(Cassette("qwen-test", entries)).chat_with_tools(
            MESSAGES, TOOLS, options=ChatOptions(temperature=0)
        )


@pytest.mark.spec("REQ-060-2")
def test_always_thinking_model_sets_low_reasoning_effort_and_headroom() -> None:
    """muse-glimmer-1.5-30b ignores enable_thinking=False and requires reasoning_effort."""
    server = Server(
        message(None, ("t", "{}")),
        message(json.dumps(ANSWER)),
        message(json.dumps(ANSWER)),
    )
    client = server.client(model="muse-glimmer-1.5-30b")

    client.chat_with_tools(MESSAGES, TOOLS)
    tool_payload = server.payload(0)
    assert tool_payload["reasoning_effort"] == "low"
    assert tool_payload["max_tokens"] == ALWAYS_THINKING_MIN_TOKENS
    assert server.requests[0].extensions["timeout"]["read"] == ALWAYS_THINKING_TIMEOUT_SECONDS

    client.chat_structured(MESSAGES, AgentCommentary, options=ChatOptions(max_tokens=512))
    synth_payload = server.payload(1)
    assert synth_payload["reasoning_effort"] == "low"
    assert synth_payload["max_tokens"] == ALWAYS_THINKING_MIN_TOKENS

    client.chat_structured(MESSAGES, AgentCommentary, options=ChatOptions(enable_thinking=True))
    think_payload = server.payload(2)
    assert think_payload["reasoning_effort"] == "high"
    assert think_payload["max_tokens"] == THINKING_MIN_TOKENS
    assert server.requests[2].extensions["timeout"]["read"] == THINKING_TIMEOUT_SECONDS


@pytest.mark.spec("REQ-060-2")
def test_gemini_openai_endpoint_strips_vllm_extra_body_and_controls_thinking() -> None:
    """Managed Gemini/OpenAI endpoints reject vLLM extra_body (top_k, chat_template_kwargs)."""
    server = Server(
        message(None, ("t", "{}")),
        message(json.dumps(ANSWER)),
        message("ok"),
    )
    ticks = iter(range(0, 1000, 2))
    gemini_flash = QwenClient(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        api_key=API_KEY,
        model="gemini-2.5-flash",
        http_client=httpx.Client(transport=httpx.MockTransport(server)),
        timer=lambda: float(next(ticks)),
    )
    gemini_flash.chat_with_tools(MESSAGES, TOOLS)
    tool_payload = server.payload(0)
    assert "top_k" not in tool_payload and "min_p" not in tool_payload
    assert "chat_template_kwargs" not in tool_payload
    assert tool_payload["reasoning_effort"] == "low"
    assert tool_payload["max_tokens"] == ALWAYS_THINKING_MIN_TOKENS

    gemini_flash.chat_structured(MESSAGES, AgentCommentary)
    synth_payload = server.payload(1)
    assert "chat_template_kwargs" not in synth_payload
    assert synth_payload["reasoning_effort"] == "low"
    assert synth_payload["max_tokens"] == ALWAYS_THINKING_MIN_TOKENS

    # Non-thinking Gemini model omits both vLLM extra_body and reasoning_effort.
    gemini_20 = QwenClient(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        api_key=API_KEY,
        model="gemini-2.0-flash",
        http_client=httpx.Client(transport=httpx.MockTransport(server)),
        timer=lambda: float(next(ticks)),
    )
    gemini_20.chat_with_tools(MESSAGES, TOOLS)
    payload_20 = server.payload(2)
    assert "chat_template_kwargs" not in payload_20
    assert "reasoning_effort" not in payload_20
    assert payload_20["max_tokens"] == 1024


@pytest.mark.spec("REQ-060-2")
def test_tool_call_extra_content_thought_signature_roundtrip() -> None:
    """Gemini 3.x requires echoing extra_content.google.thought_signature on tool rounds."""
    sig = {"google": {"thought_signature": "sig-token-123"}}
    msg_with_sig = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_1",
                "type": "function",
                "function": {"name": "t", "arguments": "{}"},
                "extra_content": sig,
            }
        ],
    }
    server = Server(msg_with_sig, finish="tool_calls")
    result = server.client(model="gemini-3.5-flash-lite").chat_with_tools(MESSAGES, TOOLS)
    assert result.tool_calls[0].extra_content == sig
    echoed = result.to_message()
    assert echoed["tool_calls"][0]["extra_content"] == sig
