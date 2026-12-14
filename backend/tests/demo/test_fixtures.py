"""``[DEMO]`` fixtures follow 050 REQ-050-20·21 and scenario-2027-07-04 §3."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.core.source_label import MIGRATION_NEWS_LIST_URL
from app.ingest.collect import fixture_root, load_fixture
from app.schemas.extraction import LlmExtraction
from tests.conftest import FIXTURES

DEMO_ROOT = fixture_root(FIXTURES, "demo_fixture")
NAMES = ("welding-2027-v1", "welding-2027-v2", "welding-2027-v3-fabricated")
TITLE = "WELDING TRAINING SELECTION FOR CANDIDATES IN THE SPAS DATABASE (FICTIONAL NOTICE)"
FICTION = (
    "This page is a fictional notice made for the uz_agents demonstration. "
    "It is not a publication of any government agency."
)
EXTRA_LINE = "Updates on the selection schedule will be announced separately."
REAL_IDS = ("229236", "231352")
"""Real notice numbers (T-07); their dates must not be copied either."""
REAL_DATE_TEXT = ("October", "February 5, 2027", "August 2027", "1992", "2006", "HD HYUNDAI")


def _quotes(extraction: LlmExtraction) -> dict[str, str]:
    quotes = {"window": extraction.window_quote}
    quotes |= {f"conditions[{i}]": c.evidence_quote for i, c in enumerate(extraction.conditions)}
    quotes |= {f"documents[{i}]": d.quote for i, d in enumerate(extraction.documents)}
    quotes["deadline_may_change"] = extraction.deadline_may_change_quote
    quotes["submit_where"] = extraction.submit_where_quote
    return {k: v for k, v in quotes.items() if v is not None}


def _load(name: str):
    directory = DEMO_ROOT / name
    fixture = load_fixture(directory, "demo_fixture")  # the same collect code as gov.uz
    llm = LlmExtraction.model_validate_json((directory / "llm.json").read_text("utf-8"))
    return directory, fixture, llm


@pytest.mark.spec("REQ-050-20")
@pytest.mark.spec("REQ-050-21")
@pytest.mark.parametrize("name", NAMES)
def test_demo_fixtures_parse_and_quotes(name: str) -> None:
    directory, fixture, llm = _load(name)
    meta = json.loads((directory / "meta.json").read_text("utf-8"))
    raw = (directory / "page.html").read_text("utf-8")
    body = fixture.page.body_text

    # REQ-050-20: demo id and kind; gov.uz elements read by the same parser.
    assert set(meta) == {"id", "source_url", "source_kind", "fetched_at", "published_on"}
    assert meta["id"] == "demo:welding-2027" and meta["source_kind"] == "demo_fixture"
    assert meta["source_url"] == MIGRATION_NEWS_LIST_URL
    assert fixture.page.html_title == TITLE
    assert str(fixture.page.published_on) == meta["published_on"] == "2027-07-04"
    for prefix in ("content_title__", "view_date__", "body_body__"):
        assert f'class="{prefix}' in raw

    # REQ-050-21: English, no real numbers or dates, no attachments, fiction note outside body.
    assert not re.search(r"[Ѐ-ӿ가-힣]", raw)
    for text in REAL_IDS + REAL_DATE_TEXT:
        assert text not in raw
    assert "<a" not in raw.lower() and fixture.page.removed_links == []
    assert FICTION in raw and FICTION not in body

    # Every quote is in the body verbatim, except the window of the -fabricated fixture.
    assert llm.is_opportunity
    for target, quote in _quotes(llm).items():
        if name.endswith("-fabricated") and target == "window":
            assert quote not in body
        else:
            assert quote in body, target


@pytest.mark.spec("REQ-050-20")
def test_demo_versions_differ_as_scenario_says() -> None:
    _, v1, l1 = _load("welding-2027-v1")
    _, v2, l2 = _load("welding-2027-v2")
    _, v3, l3 = _load("welding-2027-v3-fabricated")
    assert v2.page.body_text == v1.page.body_text.replace("July 4–14", "July 4–20")
    assert v3.page.body_text == v2.page.body_text + "\n\n" + EXTRA_LINE
    assert l1.window_quote == "Document submission — July 4–14"
    assert l2.window_quote == "Document submission — July 4–20"
    assert l3.window_quote == "Document submission — July 4–31"
    strip = {"window_quote"}
    assert l1.model_dump(exclude=strip) == l2.model_dump(exclude=strip)
    assert l2.model_dump(exclude=strip) == l3.model_dump(exclude=strip)
    assert all(c.alt_group is None for c in l1.conditions)
