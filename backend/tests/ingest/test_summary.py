"""Short summaries (010 REQ-010-21)."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from app.core.db import make_engine
from app.ingest.store import NoticeStore, create_notice_tables
from app.ingest.summary import (
    SUMMARY_MAX_CHARS,
    display_title,
    ensure_summaries,
    summary_rejection,
)
from tests.ingest.factories import FakeLlm

TITLE = "ATTENTION: CANDIDATES IN KOREA’S SPAS DATABASE!"


@pytest.mark.spec("REQ-010-21")
@pytest.mark.parametrize(
    ("text", "lang", "reason"),
    [
        ("Ishchi sohani almashtirish imkoniyati", "uz", None),
        ("Смена отрасли для кандидатов SPAS", "ru", None),
        ("x" * SUMMARY_MAX_CHARS, "en", None),
        ("x" * (SUMMARY_MAX_CHARS + 1), "en", "too_long"),
        ("Apply by 18 October", "en", "has_digits"),
        ("마감 18일", "ko", "has_digits"),
        ("Смена отрасли", "uz", "cyrillic_uz"),
        ("  ", "ko", "empty"),
    ],
)
def test_summary_rejects_long_digits_and_cyrillic(text, lang, reason):
    assert summary_rejection(text, lang) == reason
    shown = display_title(text, lang, TITLE)
    assert shown == (TITLE if reason else text.strip())


@pytest.mark.spec("REQ-010-21")
def test_ensure_summaries_caches_accepted_only():
    engine = make_engine("sqlite://")
    create_notice_tables(engine)
    llm = FakeLlm(
        summaries={
            "uz": "Смена отрасли",  # Cyrillic in uz -> dropped
            "ru": "Смена отрасли для кандидатов",
            "ko": "마감 18일",  # digits -> dropped
            # en: call fails -> nothing cached
        }
    )
    with Session(engine) as session:
        store = NoticeStore(session)
        out = ensure_summaries(store, content_hash="h1", body_text="BODY", llm=llm)
        assert out == {"uz": None, "ru": "Смена отрасли для кандидатов", "ko": None, "en": None}
        assert store.get_summary("h1", "ru") == "Смена отрасли для кандидатов"
        assert store.get_summary("h1", "uz") is None
        # Only the body is sent.
        assert {body for body, _ in llm.summary_inputs} == {"BODY"}
        calls = len(llm.summary_inputs)
        ensure_summaries(store, content_hash="h1", body_text="BODY", llm=llm)
        assert len(llm.summary_inputs) == calls + 3  # ru is cached, the rest are retried
