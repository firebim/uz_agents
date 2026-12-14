"""Short notice summaries in four languages (010 REQ-010-21).

Summaries are display only and never used for decisions. A summary longer than 280
characters, with any digit, or (``uz``) with Cyrillic letters is dropped and the
``html_title`` is shown instead. A failed summary never changes ``verification``.
"""

from __future__ import annotations

import logging
import re

from app.ingest.store import NoticeStore
from app.llm.client import LlmClient, LlmError
from app.schemas.common import LANGUAGES, Lang

__all__ = [
    "SUMMARY_MAX_CHARS",
    "summary_rejection",
    "accept_summary",
    "ensure_summaries",
    "display_title",
]

logger = logging.getLogger("app.ingest")

SUMMARY_MAX_CHARS = 280
_DIGIT = re.compile(r"\d")
_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def summary_rejection(text: str | None, lang: Lang) -> str | None:
    """Why a summary is dropped (``empty``, ``too_long``, ``has_digits``, ``cyrillic_uz``)."""
    if text is None or not text.strip():
        return "empty"
    if len(text) > SUMMARY_MAX_CHARS:
        return "too_long"
    if _DIGIT.search(text):
        return "has_digits"
    if lang == "uz" and _CYRILLIC.search(text):
        return "cyrillic_uz"
    return None


def accept_summary(text: str | None, lang: Lang) -> bool:
    return summary_rejection(text, lang) is None


def display_title(summary: str | None, lang: Lang, html_title: str) -> str:
    """The summary if it is acceptable, else ``html_title`` (REQ-010-21)."""
    if summary is not None and accept_summary(summary.strip(), lang):
        return summary.strip()
    return html_title


def ensure_summaries(
    store: NoticeStore,
    *,
    content_hash: str,
    body_text: str,
    llm: LlmClient | None,
) -> dict[Lang, str | None]:
    """Make and cache missing summaries keyed by ``(content_hash, lang)``.

    Only the body goes to the LLM. Rejected or failed summaries are not cached, so readers
    fall back to ``html_title``. The store is committed before the LLM calls so no DB
    transaction stays open while waiting for the LLM.
    """
    out: dict[Lang, str | None] = {}
    missing: list[Lang] = []
    for lang in LANGUAGES:
        cached = store.get_summary(content_hash, lang)
        out[lang] = cached
        if cached is None:
            missing.append(lang)
    if llm is None or not missing:
        return out
    store.commit()
    for lang in missing:
        try:
            text = llm.summarize(body_text, lang).strip()
        except LlmError as exc:
            logger.warning("summary_failed lang=%s reason=%s", lang, exc.reason)
            out[lang] = None
            continue
        reason = summary_rejection(text, lang)
        if reason is not None:
            logger.info("summary_rejected lang=%s reason=%s", lang, reason)
            out[lang] = None
            continue
        out[lang] = text
    for lang in missing:  # write after all LLM calls
        text = out[lang]
        if text is not None:
            store.put_summary(content_hash, lang, text)
    return out
