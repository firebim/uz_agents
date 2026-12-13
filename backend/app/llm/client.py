"""The only LLM caller (000 REQ-000-28, 010 REQ-010-7·9·11).

* :class:`QwenClient` calls the lab Qwen server through its OpenAI-compatible API. The input
  is the system prompt and the notice body only: no user data, no attachment content.
  Structured output is requested with the ``LlmExtraction`` JSON Schema, ``temperature=0``
  and a 60 second limit.
* :class:`RecordedLlm` answers with a fixture's ``llm.json`` and never touches the network
  (``--llm recorded``, REQ-010-11).
* :func:`extract_with_retry` makes one more call after a failure (REQ-010-9).

Keys, base URLs and request headers are never logged or stored (REQ-010-22, REQ-000-26).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Protocol

import httpx
from openai import OpenAI
from pydantic import ValidationError

from app.llm.prompts import EXTRACTION_SYSTEM_PROMPT, summary_system_prompt
from app.schemas.common import Lang
from app.schemas.extraction import LlmExtraction

__all__ = [
    "LLM_TIMEOUT_SECONDS",
    "LLM_ATTEMPTS",
    "RECORDED_MODEL",
    "LlmError",
    "LlmClient",
    "QwenClient",
    "RecordedLlm",
    "extraction_json_schema",
    "parse_extraction",
    "extract_with_retry",
]

logger = logging.getLogger("app.llm")

LLM_TIMEOUT_SECONDS = 60.0
"""REQ-010-7."""

LLM_ATTEMPTS = 2
"""REQ-010-9: the first call and one retry."""

RECORDED_MODEL = "recorded"
"""``ExtractionRun.model`` when the answer came from ``llm.json`` (never a real model name)."""


class LlmError(Exception):
    """An LLM call failed, timed out or gave an answer outside ``LlmExtraction``."""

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


def extraction_json_schema() -> dict[str, Any]:
    """JSON Schema of ``LlmExtraction`` sent as structured output (no date fields)."""
    return LlmExtraction.model_json_schema()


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
    ) -> None:
        self.model = model
        self._client = OpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
            max_retries=0,  # retries are counted by extract_with_retry (REQ-010-9)
            http_client=http_client,
        )

    def __repr__(self) -> str:  # never show the key or the URL
        return f"QwenClient(model={self.model!r})"

    def _complete(self, system: str, body_text: str, **extra: Any) -> str:
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": body_text},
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
            EXTRACTION_SYSTEM_PROMPT,
            body_text,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "LlmExtraction",
                    "schema": extraction_json_schema(),
                    "strict": True,
                },
            },
        )
        return parse_extraction(content)

    def summarize(self, body_text: str, lang: Lang) -> str:
        return self._complete(summary_system_prompt(lang), body_text).strip()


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
