"""Notice body, title and published date from the original HTML (010 REQ-010-2·3).

The body is read from the DOM (``div.body_body__*``), never by string search: gov.uz pages
carry the same text a second time inside ``self.__next_f.push(...)`` scripts
(``fixtures/README.md`` §1.3). Attachment links are removed with their text and are never
followed or downloaded (constitution 3).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.element import Comment, Doctype, ProcessingInstruction

from app.ingest.quote_verify import normalize

__all__ = [
    "ATTACHMENT_EXTENSIONS",
    "BodyNotFound",
    "ParsedPage",
    "is_attachment_link",
    "content_hash",
    "element_text",
    "parse_govuz_page",
]

ATTACHMENT_EXTENSIONS = (".pdf", ".xls", ".xlsx", ".doc", ".docx", ".zip")
_ATTACHMENT_HOST_PATH = "api-portal.gov.uz/uploads/"

_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "blockquote",
        "li",
        "ul",
        "ol",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "table",
        "tr",
        "section",
        "article",
        "header",
        "footer",
        "pre",
        "hr",
    }
)
_SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})
_HTML_SPACE = re.compile(r"[ \t\r\n\f]+")
_BODY_CLASS = re.compile(r"^body_body__")
_DATE_CLASS = re.compile(r"^view_date__")
_TITLE_CLASS = re.compile(r"^content_title__")
_PUBLISHED = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


class BodyNotFound(Exception):
    """The page has no notice body. Counts as a failed fetch (DT-010-28~31)."""


def is_attachment_link(href: str | None) -> bool:
    """REQ-010-3: file extensions or anything under ``api-portal.gov.uz/uploads/``."""
    if not href:
        return False
    if _ATTACHMENT_HOST_PATH in href.lower():
        return True
    path = urlsplit(href.strip()).path.lower()
    return path.endswith(ATTACHMENT_EXTENSIONS)


def content_hash(body_text: str) -> str:
    """SHA-256 (hex) of the normalized body (REQ-010-2)."""
    return hashlib.sha256(normalize(body_text).encode("utf-8")).hexdigest()


def _clean_lines(raw: str) -> str:
    lines = [line.strip() for line in raw.split("\n")]
    out: list[str] = []
    for line in lines:
        if not line and (not out or not out[-1]):
            continue  # at most one empty line in a row, none at the start
        out.append(line)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def element_text(root: Tag, removed_links: list[str] | None = None) -> str:
    """Text of ``root``: inline tags joined as-is, ``<br>`` and block tags as line breaks.

    Attachment ``<a>`` elements are dropped with their text; their ``href`` is appended to
    ``removed_links`` (for audit only; nothing is ever requested).
    """
    parts: list[str] = []

    def walk(node: Tag) -> None:
        for child in node.children:
            if isinstance(child, (Comment, Doctype, ProcessingInstruction)):
                continue
            if isinstance(child, NavigableString):
                parts.append(_HTML_SPACE.sub(" ", str(child)))
                continue
            if not isinstance(child, Tag):
                continue
            name = (child.name or "").lower()
            if name in _SKIP_TAGS:
                continue
            if name == "br":
                parts.append("\n")
                continue
            if name == "a":
                href = child.get("href")
                href_text = href if isinstance(href, str) else None
                if is_attachment_link(href_text):
                    if removed_links is not None and href_text:
                        removed_links.append(href_text)
                    continue
            block = name in _BLOCK_TAGS
            if block:
                parts.append("\n")
            walk(child)
            if block:
                parts.append("\n")

    walk(root)
    return _clean_lines("".join(parts))


@dataclass(frozen=True)
class ParsedPage:
    """What code reads from one gov.uz news page."""

    body_text: str
    html_title: str
    published_on: dt.date | None
    removed_links: list[str] = field(default_factory=list)

    @property
    def content_hash(self) -> str:
        return content_hash(self.body_text)


def _published_on(soup: BeautifulSoup) -> dt.date | None:
    tag = soup.find(["h3", "div", "span", "p"], class_=_DATE_CLASS)
    if not isinstance(tag, Tag):
        return None
    first = next((s for s in tag.stripped_strings), "")
    m = _PUBLISHED.search(first)
    if m is None:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _title(soup: BeautifulSoup) -> str:
    heading = soup.find(class_=_TITLE_CLASS)
    if isinstance(heading, Tag):
        text = _HTML_SPACE.sub(" ", heading.get_text()).strip()
        if text:
            return text
    if soup.title is not None and soup.title.string:
        return _HTML_SPACE.sub(" ", soup.title.string).strip()
    return ""


def parse_govuz_page(html: str) -> ParsedPage:
    """Body, title and published date of a gov.uz news page. Raises :class:`BodyNotFound`."""
    soup = BeautifulSoup(html, "html.parser")
    root = soup.find("div", class_=_BODY_CLASS)
    if not isinstance(root, Tag):
        raise BodyNotFound("body_not_found")
    removed: list[str] = []
    body = element_text(root, removed)
    if not body.strip():
        raise BodyNotFound("body_empty")
    return ParsedPage(body, _title(soup), _published_on(soup), removed)
