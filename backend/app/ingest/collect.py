"""Collection inputs (010 REQ-010-1·4·5·6, §3.1, §4).

* ``live``: the gov.uz Migration Agency English news list and ``https://t.me/s/uzmigration``
  (20 most recent items each), then each gov.uz page under ``/en/``. Requests go one by one,
  1 second apart, 15 second limit, with a generic User-Agent and nothing about users.
  Attachment links are never requested.
* ``snapshot`` / ``demo_fixture``: one fixture directory (``page.html``, ``meta.json``,
  optional ``llm.json``) under ``fixtures/notices/real/`` or ``fixtures/notices/demo/``. No
  network. ``source_url``, ``fetched_at`` and ``published_on`` come from ``meta.json``.

:func:`verify_with_feedback` checks the first extraction of a body and lets the LLM repair it a
bounded number of times (T-28).

How a fetched page becomes snapshots and versions (DT-010-28~32) is in
``app.jobs.pipeline``.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from bs4 import BeautifulSoup, Tag

from app.core.clock import tashkent_date
from app.core.source_label import MIGRATION_NEWS_LIST_URL
from app.ingest.body_text import (
    BodyNotFound,
    ParsedPage,
    element_text,
    is_attachment_link,
    parse_govuz_page,
)
from app.ingest.verify import (
    ExtractOutcome,
    VersionResult,
    recoverable_issues,
    verify_version,
)
from app.llm.client import LlmError, ReextractingLlm
from app.schemas.common import SourceKind
from app.schemas.extraction import LlmExtraction, VerificationIssue

__all__ = [
    "GOVUZ_LIST_URL",
    "TME_CHANNEL_URL",
    "LIST_LIMIT",
    "REQUEST_INTERVAL_SECONDS",
    "REQUEST_TIMEOUT_SECONDS",
    "USER_AGENT",
    "FetchError",
    "Fetcher",
    "govuz_view_url",
    "govuz_number",
    "parse_govuz_list",
    "TmePost",
    "parse_tme_page",
    "LiveItem",
    "LiveListing",
    "list_live",
    "fetch_govuz_page",
    "REEXTRACT_MAX_RETRIES",
    "VerifiedExtraction",
    "verify_with_feedback",
    "FixtureError",
    "FixtureInput",
    "fixture_root",
    "resolve_fixture_dir",
    "load_fixture",
]

logger = logging.getLogger("app.ingest")

GOVUZ_LIST_URL = MIGRATION_NEWS_LIST_URL
"""English news list of the agency (010 Q1: confirm the page at deployment)."""

TME_CHANNEL_URL = "https://t.me/s/uzmigration"
TME_POST_URL = "https://t.me/uzmigration/{number}"
GOVUZ_VIEW_URL = "https://gov.uz/en/migration/news/view/{number}"

LIST_LIMIT = 20
REQUEST_INTERVAL_SECONDS = 1.0
REQUEST_TIMEOUT_SECONDS = 15.0
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
"""A generic browser User-Agent with no user or team information (REQ-010-1, §4)."""

_GOVUZ_VIEW = re.compile(
    r"^(?:https?://(?:www\.)?gov\.uz)?/[a-z]{2}(?:-[a-z]+)?/migration/news/view/(\d+)/?(?:[?#].*)?$",
    re.IGNORECASE,
)


class FetchError(Exception):
    """A failed fetch: connection error, timeout, non-2xx or no body (DT-010-28~31)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


MAX_REDIRECTS = 5


class Fetcher:
    """Sequential GETs with a pause between requests. Never requests attachment links.

    Redirects are followed by hand so every target is checked before it is requested: a
    redirect to an attachment link is refused (REQ-010-3).
    """

    def __init__(
        self,
        client: httpx.Client | None = None,
        *,
        interval: float = REQUEST_INTERVAL_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.Client()
        self._interval = interval
        self._sleep = sleep
        self._first = True
        self.requested: list[str] = []

    def get(self, url: str) -> str:
        if is_attachment_link(url):  # REQ-010-3: never follow attachments
            raise FetchError("attachment_refused")
        if not self._first and self._interval > 0:
            self._sleep(self._interval)
        self._first = False
        for _ in range(MAX_REDIRECTS + 1):
            self.requested.append(url)
            try:
                response = self._client.get(
                    url,
                    headers={"User-Agent": USER_AGENT},
                    timeout=REQUEST_TIMEOUT_SECONDS,
                    follow_redirects=False,
                )
            except httpx.TimeoutException:
                raise FetchError("timeout") from None
            except httpx.HTTPError:
                raise FetchError("connection_error") from None
            if response.is_redirect:
                location = response.headers.get("location", "")
                url = str(response.url.join(location))
                if not location or is_attachment_link(url):
                    raise FetchError("attachment_refused" if location else "bad_redirect")
                continue
            if not 200 <= response.status_code < 300:
                raise FetchError(f"http_{response.status_code}")
            return response.text
        raise FetchError("too_many_redirects")

    def close(self) -> None:
        """Close the HTTP client if this fetcher created it."""
        if self._owns_client:
            self._client.close()


def govuz_view_url(number: str | int) -> str:
    return GOVUZ_VIEW_URL.format(number=number)


def govuz_number(href: str | None) -> str | None:
    """News number of a gov.uz Migration Agency news page link, any language path."""
    if not href:
        return None
    m = _GOVUZ_VIEW.match(href.strip())
    return m.group(1) if m else None


def parse_govuz_list(html: str, limit: int = LIST_LIMIT) -> list[str]:
    """News numbers on the list page, in page order, unique, at most ``limit``."""
    soup = BeautifulSoup(html, "html.parser")
    numbers: list[str] = []
    for a in soup.find_all("a", href=True):
        number = govuz_number(a.get("href"))
        if number and number not in numbers:
            numbers.append(number)
    return numbers[:limit]


@dataclass(frozen=True)
class TmePost:
    """One channel post. ``govuz`` is the linked gov.uz news number, if any (REQ-010-4)."""

    number: str
    govuz: str | None
    page: ParsedPage
    raw_html: str


def _tme_post(message: Tag) -> TmePost | None:
    post = message.get("data-post")
    if not isinstance(post, str) or "/" not in post:
        return None
    number = post.rsplit("/", 1)[1]
    if not number.isdigit():
        return None
    text_div = message.find("div", class_="tgme_widget_message_text")
    govuz: str | None = None
    if isinstance(text_div, Tag):
        for a in text_div.find_all("a", href=True):
            govuz = govuz or govuz_number(a.get("href"))
    if govuz is None:
        for a in message.find_all("a", href=True):
            govuz = govuz or govuz_number(a.get("href"))
    removed: list[str] = []
    body = element_text(text_div, removed) if isinstance(text_div, Tag) else ""
    published: dt.date | None = None
    time_tag = message.find("time", attrs={"datetime": True})
    if isinstance(time_tag, Tag):
        try:
            stamp = dt.datetime.fromisoformat(str(time_tag["datetime"]))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=dt.UTC)
            published = tashkent_date(stamp)
        except ValueError:
            published = None
    title = next((line.strip() for line in body.split("\n") if line.strip()), "")[:200]
    page = ParsedPage(body, title, published, removed)
    return TmePost(number, govuz, page, str(message))


def parse_tme_page(html: str, limit: int = LIST_LIMIT) -> list[TmePost]:
    """The ``limit`` most recent posts of a ``t.me/s`` page (oldest first on the page)."""
    soup = BeautifulSoup(html, "html.parser")
    posts: list[TmePost] = []
    for message in soup.find_all("div", class_="tgme_widget_message"):
        if isinstance(message, Tag):
            post = _tme_post(message)
            if post is not None:
                posts.append(post)
    return posts[-limit:] if limit else posts


@dataclass(frozen=True)
class LiveItem:
    """A notice to process in a live run.

    ``govuz:<n>`` items still need their ``/en/`` page; ``tme:<n>`` items carry the post.
    """

    notice_id: str
    source_url: str
    tme_post: TmePost | None = None


@dataclass
class LiveListing:
    items: list[LiveItem] = field(default_factory=list)
    list_failures: list[str] = field(default_factory=list)


def list_live(fetcher: Fetcher) -> LiveListing:
    """Read both lists. A failed list only means no new items from it (010 §4)."""
    listing = LiveListing()
    seen: set[str] = set()

    def add(item: LiveItem) -> None:
        if item.notice_id not in seen:
            seen.add(item.notice_id)
            listing.items.append(item)

    try:
        numbers = parse_govuz_list(fetcher.get(GOVUZ_LIST_URL))
    except FetchError as exc:
        logger.warning("list_fetch_failed source=govuz reason=%s", exc.reason)
        listing.list_failures.append("govuz")
        numbers = []
    for number in numbers:
        add(LiveItem(f"govuz:{number}", govuz_view_url(number)))

    try:
        posts = parse_tme_page(fetcher.get(TME_CHANNEL_URL))
    except FetchError as exc:
        logger.warning("list_fetch_failed source=tme reason=%s", exc.reason)
        listing.list_failures.append("tme")
        posts = []
    for post in posts:
        if post.govuz is not None:  # REQ-010-4: merge into the gov.uz notice
            add(LiveItem(f"govuz:{post.govuz}", govuz_view_url(post.govuz)))
        elif post.page.body_text.strip():
            add(LiveItem(f"tme:{post.number}", TME_POST_URL.format(number=post.number), post))
    return listing


def fetch_govuz_page(fetcher: Fetcher, url: str) -> tuple[str, ParsedPage]:
    """Fetch and parse one gov.uz page. A page without a body is a failed fetch."""
    html = fetcher.get(url)
    try:
        return html, parse_govuz_page(html)
    except BodyNotFound as exc:
        raise FetchError(str(exc)) from None


# --- Verification feedback (T-28, ADR-0006 D1: evaluator-optimizer) -------------------------

REEXTRACT_MAX_RETRIES = 2
"""Most LLM calls after the first extraction. It is the default and the hard limit."""


@dataclass(frozen=True)
class VerifiedExtraction:
    """What to store. Unless a repair passed, it is the first answer with its own result."""

    extraction: LlmExtraction | None
    result: VersionResult
    retries: int = 0
    """Re-extraction calls made, failed ones included."""
    repaired: bool = False
    """A re-extraction passed: ``extraction`` replaces the cached answer."""


def _repair(
    base: LlmExtraction, answer: LlmExtraction, issues: list[VerificationIssue]
) -> LlmExtraction:
    """``base`` with only its failed items taken from ``answer``.

    Whatever else the LLM changed is ignored. Otherwise it could pass by leaving the failed
    condition out, by calling it another type or by making it an alternative (``alt_group``),
    and people who do not qualify would be told that they do.
    """
    failed = {issue.target for issue in issues}
    window = base.window_quote
    if "window" in failed and answer.window_quote is not None:
        window = answer.window_quote
    conditions = list(base.conditions)
    if len(answer.conditions) == len(conditions):  # else the positions mean nothing
        for i, (old, new) in enumerate(zip(base.conditions, answer.conditions, strict=True)):
            if f"conditions[{i}]" in failed and new.type == old.type:
                conditions[i] = new.model_copy(update={"alt_group": old.alt_group})
    return base.model_copy(update={"window_quote": window, "conditions": conditions})


def verify_with_feedback(
    llm: ReextractingLlm | None,
    *,
    notice_id: str,
    body_text: str,
    published_on: dt.date | None,
    extraction: LlmExtraction | None,
    outcome: ExtractOutcome = "ok",
    max_retries: int = REEXTRACT_MAX_RETRIES,
) -> VerifiedExtraction:
    """Verify ``extraction``; on repairable errors ask ``llm`` again, at most ``max_retries`` times.

    The LLM gets the error list and never decides: every repair goes through the same
    :func:`verify_version`. The first one that passes is taken. If none does, the first answer is
    held exactly as without this loop (DT-010-23·25). A failed call ends the loop, since
    REQ-010-9 covers the first extraction only. ``llm=None`` (recorded or cached answers) only
    verifies.
    """
    if not 0 <= max_retries <= REEXTRACT_MAX_RETRIES:
        raise ValueError(f"max_retries must be 0 to {REEXTRACT_MAX_RETRIES}")

    def check(candidate: LlmExtraction | None) -> VersionResult:
        return verify_version(
            notice_id=notice_id,
            body_text=body_text,
            published_on=published_on,
            extraction=candidate,
            outcome=outcome,
        )

    first = check(extraction)
    issues = recoverable_issues(first)
    retries = 0
    if llm is not None and extraction is not None:
        base = extraction
        while issues and retries < max_retries:
            retries += 1
            try:
                answer = llm.reextract(body_text, base, [(i.target, i.code) for i in issues])
            except LlmError as exc:
                logger.warning("reextract_failed retry=%d reason=%s", retries, exc.reason)
                break
            if not answer.is_opportunity:  # it would pass as ``info`` without any check
                logger.warning("reextract_refused retry=%d reason=kind_changed", retries)
                break
            base = _repair(base, answer, issues)
            result = check(base)
            logger.info("reextracted retry=%d verification=%s", retries, result.verification)
            if result.passed:
                if len(result.conditions) < len(base.conditions):
                    # Repaired into a copy of another condition: one requirement got lost.
                    logger.warning("reextract_refused retry=%d reason=condition_lost", retries)
                    break
                return VerifiedExtraction(base, result, retries, repaired=True)
            issues = recoverable_issues(result)
    return VerifiedExtraction(extraction, first, retries)


# --- Fixtures (snapshot / demo_fixture) -----------------------------------------------------


class FixtureError(Exception):
    """A fixture input that cannot be used. ``code`` is ``invalid_path``,
    ``fixture_kind_mismatch`` or ``fixture_invalid``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def fixture_root(fixtures_dir: Path, mode: SourceKind) -> Path:
    """``fixtures/notices/real`` (``snapshot``) or ``fixtures/notices/demo``."""
    if mode == "snapshot":
        return fixtures_dir / "notices" / "real"
    if mode == "demo_fixture":
        return fixtures_dir / "notices" / "demo"
    raise FixtureError("invalid_path")


def resolve_fixture_dir(fixtures_dir: Path, mode: SourceKind, path: str | Path) -> Path:
    """Resolve ``path`` to one notice directory inside the mode's fixture root (§3.1).

    Relative paths are taken from the root; an absolute path is accepted only when it is
    inside the root. ``..`` and symlinks that lead outside are refused (``invalid_path``).
    """
    root = fixture_root(fixtures_dir, mode).resolve()
    raw = Path(path)
    candidate = raw if raw.is_absolute() else root / raw
    if ".." in raw.parts:
        raise FixtureError("invalid_path")
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        raise FixtureError("invalid_path") from None
    if resolved == root or not resolved.is_relative_to(root) or not resolved.is_dir():
        raise FixtureError("invalid_path")
    if resolved.parent != root:  # one notice directory, directly under the root
        raise FixtureError("invalid_path")
    return resolved


@dataclass(frozen=True)
class FixtureInput:
    """One fixture notice, values exactly as in ``meta.json`` (REQ-010-5)."""

    directory: Path
    notice_id: str
    source_url: str
    fetched_at: dt.datetime
    published_on: dt.date | None
    raw_html: str
    page: ParsedPage
    llm_json: Path


def _parse_datetime(value: str) -> dt.datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    stamp = dt.datetime.fromisoformat(text)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.UTC)
    return stamp.astimezone(dt.UTC)


def _text(value: object) -> bool:
    """A non-blank JSON string (``null``, numbers and ``""`` are not)."""
    return isinstance(value, str) and bool(value.strip())


def load_fixture(directory: Path, mode: SourceKind) -> FixtureInput:
    """Read one fixture directory and check its id against the mode (REQ-010-6)."""
    try:
        meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
        raw_html = (directory / "page.html").read_bytes().decode("utf-8")
    except (OSError, ValueError):
        raise FixtureError("fixture_invalid") from None
    notice_id = meta.get("id") if isinstance(meta, dict) else None
    if not isinstance(notice_id, str) or not notice_id:
        raise FixtureError("fixture_invalid")
    is_demo = notice_id.startswith("demo:")
    if (mode == "demo_fixture") != is_demo:
        raise FixtureError("fixture_kind_mismatch")  # REQ-010-6
    source_url = meta.get("source_url")
    fetched_raw = meta.get("fetched_at")
    published_raw = meta.get("published_on")
    if not _text(source_url) or not _text(fetched_raw):
        raise FixtureError("fixture_invalid")
    if published_raw is not None and not _text(published_raw):
        raise FixtureError("fixture_invalid")
    try:
        fetched_at = _parse_datetime(fetched_raw)
        published_on = dt.date.fromisoformat(published_raw) if published_raw else None
    except (ValueError, TypeError):
        raise FixtureError("fixture_invalid") from None
    try:
        page = parse_govuz_page(raw_html)
    except BodyNotFound:
        raise FixtureError("fixture_invalid") from None
    return FixtureInput(
        directory=directory,
        notice_id=notice_id,
        source_url=source_url,
        fetched_at=fetched_at,
        published_on=published_on,
        raw_html=raw_html,
        page=page,
        llm_json=directory / "llm.json",
    )
