"""Helpers for 010 tests: LLM outputs, fake LLM clients, fixture directories."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from app.llm.client import LlmError
from app.schemas.common import Lang
from app.schemas.extraction import LlmExtraction
from tests.conftest import FIXTURES

REAL = FIXTURES / "notices" / "real"


def llm_condition(type_: str, quote: str, **kw: Any) -> dict[str, Any]:
    return {
        "type": type_,
        "evidence_quote": quote,
        "alt_group": kw.get("alt_group"),
        "months": kw.get("months"),
        "min_score": kw.get("min_score"),
        "industries": kw.get("industries"),
    }


def llm_output(**kw: Any) -> LlmExtraction:
    data: dict[str, Any] = {
        "is_opportunity": True,
        "window_quote": None,
        "deadline_may_change_quote": None,
        "submit_where_quote": None,
        "conditions": [],
        "documents": [],
    }
    data.update(kw)
    return LlmExtraction.model_validate(data)


def recorded(number: str) -> dict[str, Any]:
    return json.loads((REAL / number / "llm.json").read_text(encoding="utf-8"))


def page_html(number: str) -> str:
    return (REAL / number / "page.html").read_bytes().decode("utf-8")


class FakeLlm:
    """Scripted LLM: each ``extract`` pops the next answer (dict, ``LlmError`` or raw str)."""

    model = "qwen-test"

    def __init__(self, *answers: Any, summaries: dict[str, str] | None = None) -> None:
        self.answers = list(answers)
        self.summaries = summaries or {}
        self.extract_inputs: list[str] = []
        self.summary_inputs: list[tuple[str, str]] = []

    def extract(self, body_text: str) -> LlmExtraction:
        self.extract_inputs.append(body_text)
        if not self.answers:
            raise LlmError("no_answer")
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, LlmExtraction):
            return answer
        from app.llm.client import parse_extraction

        return parse_extraction(answer if isinstance(answer, str) else json.dumps(answer))

    def summarize(self, body_text: str, lang: Lang) -> str:
        self.summary_inputs.append((body_text, lang))
        if lang not in self.summaries:
            raise LlmError("no_summary")
        return self.summaries[lang]


def copy_real_fixture(fixtures_dir: Path, number: str, **meta_changes: Any) -> Path:
    """Copy ``fixtures/notices/real/<number>`` into ``fixtures_dir`` (a test tree)."""
    target = fixtures_dir / "notices" / "real" / number
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REAL / number, target)
    if meta_changes:
        meta_path = target / "meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta.update(meta_changes)
        meta_path.write_text(json.dumps(meta), encoding="utf-8")
    return target


# --- Mock network (no real connections in tests) -----------------------------------------

GOVUZ_LIST = "https://gov.uz/en/migration/news"
TME_LIST = "https://t.me/s/uzmigration"


def govuz_list_html(*numbers: str, lang: str = "en") -> str:
    links = "".join(f'<a href="/{lang}/migration/news/view/{n}">news {n}</a>' for n in numbers)
    return f"<html><body><div>{links}</div></body></html>"


def tme_html(*posts: tuple[str, str, str | None]) -> str:
    """Posts as (number, text, linked gov.uz url or None)."""
    items = []
    for number, text, link in posts:
        anchor = f' <a href="{link}">{link}</a>' if link else ""
        items.append(
            f'<div class="tgme_widget_message" data-post="uzmigration/{number}">'
            f'<div class="tgme_widget_message_text">{text}{anchor}</div>'
            f'<a class="tgme_widget_message_date"><time datetime="2026-10-08T16:25:00+00:00">'
            f"</time></a></div>"
        )
    return "<html><body>" + "".join(items) + "</body></html>"


class MockWeb:
    """``httpx.MockTransport`` handler. ``pages[url]`` is HTML, an int status or ``"timeout"``."""

    def __init__(self, pages: dict[str, Any] | None = None) -> None:
        self.pages: dict[str, Any] = dict(pages or {})
        self.requests: list[Any] = []

    def __call__(self, request: Any) -> Any:
        import httpx

        self.requests.append(request)
        url = str(request.url)
        answer = self.pages.get(url, 404)
        if answer == "timeout":
            raise httpx.ReadTimeout("timeout", request=request)
        if isinstance(answer, int):
            return httpx.Response(answer, text="")
        return httpx.Response(200, text=answer)

    def client(self) -> Any:
        import httpx

        return httpx.Client(transport=httpx.MockTransport(self))

    @property
    def urls(self) -> list[str]:
        return [str(r.url) for r in self.requests]
