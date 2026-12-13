"""What goes to the LLM (010 REQ-010-7·9·10·11, 000 REQ-000-28).

The Qwen client talks to ``httpx.MockTransport``; nothing leaves the machine.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.ingest.body_text import parse_govuz_page
from app.llm.client import (
    LLM_TIMEOUT_SECONDS,
    LlmError,
    QwenClient,
    RecordedLlm,
    extract_with_retry,
)
from app.llm.prompts import EXTRACTION_SYSTEM_PROMPT
from tests.ingest.factories import REAL, page_html, recorded

BASE_URL = "http://qwen.test/v1"
API_KEY = "test-key-not-real"


def _chat_response(content: str) -> dict:
    return {
        "id": "x",
        "object": "chat.completion",
        "created": 0,
        "model": "qwen-test",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }


class Server:
    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, int):
            return httpx.Response(answer, json={"error": "x"})
        if answer == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)
        return httpx.Response(200, json=_chat_response(answer))

    def client(self) -> QwenClient:
        return QwenClient(
            base_url=BASE_URL,
            api_key=API_KEY,
            model="qwen-test",
            http_client=httpx.Client(transport=httpx.MockTransport(self)),
        )


@pytest.mark.spec("REQ-010-7")
@pytest.mark.spec("REQ-000-28")
def test_only_body_sent():
    body = parse_govuz_page(page_html("231352")).body_text
    server = Server(json.dumps(recorded("231352")))
    extraction = server.client().extract(body)
    assert extraction.is_opportunity is True
    (request,) = server.requests
    payload = json.loads(request.content)
    assert payload["messages"] == [
        {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
        {"role": "user", "content": body},
    ]
    assert payload["temperature"] == 0
    assert payload["model"] == "qwen-test"
    schema = payload["response_format"]["json_schema"]["schema"]
    assert payload["response_format"]["type"] == "json_schema"
    assert schema["additionalProperties"] is False
    assert '"format": "date' not in json.dumps(schema)  # no date fields (REQ-010-14)
    # Nothing else is sent: no user data, no attachment links, no extra keys.
    assert set(payload) == {"messages", "model", "temperature", "response_format"}
    assert "api-portal.gov.uz" not in request.content.decode()
    assert request.extensions["timeout"]["read"] == LLM_TIMEOUT_SECONDS


@pytest.mark.spec("REQ-010-9")
@pytest.mark.parametrize(
    "first",
    [
        500,
        "timeout",
        '{"is_opportunity": true}',  # missing fields
        json.dumps({**recorded("231352"), "deadline": "2026-10-18"}),  # field outside schema
        json.dumps(  # param that does not belong to the type
            {
                **recorded("231352"),
                "conditions": [
                    {
                        "type": "on_list",
                        "evidence_quote": "If your name is on the list",
                        "alt_group": None,
                        "months": 6,
                        "min_score": None,
                        "industries": None,
                    }
                ],
            }
        ),
        json.dumps(  # out of range
            {
                **recorded("231352"),
                "conditions": [
                    {
                        "type": "min_score",
                        "evidence_quote": "scored 80 points",
                        "alt_group": None,
                        "months": None,
                        "min_score": 900,
                        "industries": None,
                    }
                ],
            }
        ),
    ],
)
def test_retry_once_then_succeed(first):
    server = Server(first, json.dumps(recorded("231352")))
    extraction = extract_with_retry(server.client(), "BODY")
    assert extraction.window_quote is not None
    assert len(server.requests) == 2


@pytest.mark.spec("REQ-010-9")
def test_two_failures_raise():
    server = Server(500, "not json")
    with pytest.raises(LlmError):
        extract_with_retry(server.client(), "BODY")
    assert len(server.requests) == 2  # exactly one retry


@pytest.mark.spec("REQ-010-11")
def test_recorded_reads_llm_json_without_network(tmp_path):
    llm = RecordedLlm(REAL / "229236" / "llm.json")
    assert llm.extract("ignored").conditions[0].type == "validity_after"
    with pytest.raises(LlmError):
        RecordedLlm(tmp_path / "missing.json").extract("x")
    with pytest.raises(LlmError):
        llm.summarize("x", "en")


def test_client_repr_hides_secrets():
    client = Server().client()
    assert API_KEY not in repr(client) and BASE_URL not in repr(client)
