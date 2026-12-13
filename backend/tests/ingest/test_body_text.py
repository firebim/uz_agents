"""Body text from the original HTML (010 REQ-010-2·3)."""

from __future__ import annotations

import datetime as dt

import pytest

from app.ingest.body_text import (
    BodyNotFound,
    content_hash,
    is_attachment_link,
    parse_govuz_page,
)
from tests.conftest import FIXTURES, load_json
from tests.ingest.factories import page_html

EXPECTED = FIXTURES / "expected"


@pytest.mark.spec("REQ-010-3")
@pytest.mark.parametrize("number", ["229236", "231352"])
def test_attachment_links_removed(number):
    page = parse_govuz_page(page_html(number))
    expected = load_json(EXPECTED / f"{number}.extraction.json")
    assert page.removed_links == expected["attachment_links_removed"]
    for link in expected["attachment_links_removed"]:
        assert link not in page.body_text
    assert ".pdf" not in page.body_text
    assert "Check the list" not in page.body_text
    assert "View the sample questions" not in page.body_text
    assert "👉  👈" in page.body_text  # the <a> went away with its text
    # Non-attachment links keep their text.
    if number == "229236":
        assert "👉 Application form 👈" in page.body_text
        assert "👉 territorial branches 👈" in page.body_text


@pytest.mark.spec("REQ-010-3")
def test_body_rules_inline_block_entities():
    html = (
        "<html><head><title>T</title></head><body>"
        "<script>self.__next_f.push(['Ignore me'])</script>"
        '<div class="body_body__abc"><p>A <strong>bold</strong><em>em</em> &amp; '
        "&#8220;q&#8221;<br/>line two</p><blockquote><p>quoted</p></blockquote>"
        '<ul><li>one</li><li>two <a href="https://example.org/doc.DOCX?x=1">file</a></li></ul>'
        '<p><a href="https://example.org/page">keep</a></p></div>'
        '<h3 class="view_date__x">2026-10-06 12:00:00<span>/</span></h3></body></html>'
    )
    page = parse_govuz_page(html)
    # Inline tags join without a separator; <br> and block tags break lines (blocks leave
    # at most one empty line between them).
    assert page.body_text == "A boldem & “q”\nline two\n\nquoted\n\none\n\ntwo\n\nkeep"
    assert "Ignore me" not in page.body_text
    assert page.removed_links == ["https://example.org/doc.DOCX?x=1"]
    assert page.published_on == dt.date(2026, 10, 6)
    assert page.html_title == "T"


@pytest.mark.spec("REQ-010-2")
def test_title_date_and_hash_from_real_pages():
    page = parse_govuz_page(page_html("231352"))
    assert page.html_title == "ATTENTION: CANDIDATES IN KOREA’S SPAS DATABASE!"
    assert page.published_on == dt.date(2026, 10, 8)
    assert page.content_hash == content_hash(page.body_text)
    # Whitespace and case do not change the hash (it is over the normalized body).
    assert content_hash("A  b\nC") == content_hash("a b c")
    assert len(page.content_hash) == 64


@pytest.mark.spec("REQ-010-3")
def test_attachment_link_rule():
    assert is_attachment_link("https://api-portal.gov.uz/uploads/130/x")
    assert is_attachment_link("https://example.org/list.xlsx")
    assert is_attachment_link("/files/a.zip#frag")
    assert not is_attachment_link("https://docs.google.com/document/d/1/edit")
    assert not is_attachment_link("https://gov.uz/oz/migration/departments/regional")
    assert not is_attachment_link(None)


def test_missing_body_is_an_error():
    with pytest.raises(BodyNotFound):
        parse_govuz_page("<html><body><p>No body here</p></body></html>")
