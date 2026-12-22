"""Framework-independent tool registry of the chat agent (060 REQ-060-5~8, DT-060-21~25).

Two groups (REQ-060-5):

* public, stateless: ``list_opportunities``, ``get_notice_detail``, ``simulate_eligibility``,
  ``get_fraud_guidance``;
* user, server-bound: ``get_my_profile``, ``get_my_opportunities``, ``propose_calendar``.

What keeps the LLM out of trouble is structure, not prompting:

* **Identity** (constitution 11). No tool argument names a user. A user tool reads
  :class:`UserBinding`, whose readers are already closed over one user, so it has no way to
  ask for another one. ``tests/ci/test_forbidden_calls.py`` checks ``app/agent/`` on the AST
  and :class:`ToolRegistry` checks the schemas again when it is built. Both use
  :func:`names_user`.
* **Values** (ADR-0006 D3). A tool answers with codes, trusted notice ids and card handles.
  The thresholds, profile values and quotes behind a handle stay in :class:`ToolTurn` for
  ``cards.py``. Each answer is built from a result model with ``extra="forbid"``, so a new
  field cannot reach the LLM unnoticed. Titles, document names and the place to submit are
  notice text, so they are short and free of contacts and control characters or they stay
  on the card (060 §3.3).
* **Side effects**. No tool writes to the DB or sends anything. ``propose_calendar`` only
  signs a button; :func:`confirm_calendar` sends after the user pressed it.
* **Provenance**. A notice id becomes proposable only if a tool *found* it or the user typed
  it. An id the LLM supplied is never trusted for having been looked up, so an id planted in
  a forwarded message cannot be laundered through ``get_notice_detail``.

All per-turn state is in :class:`ToolTurn`; nothing is kept in the module (REQ-060-3).
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import logging
import re
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Engine
from sqlmodel import Session

from app.ingest.store import NoticeStore
from app.rules.evaluate import evaluate, is_target, passed_by_list
from app.rules.expiry import ProfileError, validate_profile
from app.rules.phase import days_left, notice_phase
from app.schemas.agent import (
    CALLBACK_DATA_MAX_BYTES,
    AgentCardKind,
    AgentChannel,
    AgentToolName,
    CalendarProposal,
)
from app.schemas.common import ClockSource, Industry, Lang, SourceKind
from app.schemas.eligibility import Eligibility, EligibilityStatus, OnList, Phase, ProfileInput
from app.schemas.notice import ConditionType, NoticeForRules

if TYPE_CHECKING:
    from app.notify.calendar_service import CalendarService

__all__ = [
    "MAX_RESULT_ITEMS",
    "TITLE_MAX_CHARS",
    "TITLE_SCAN_MAX_CHARS",
    "DOCUMENT_MAX_CHARS",
    "MAX_DOCUMENTS",
    "SUBMIT_WHERE_MAX_CHARS",
    "llm_title",
    "llm_safe_quote",
    "names_user",
    "NoticeExtras",
    "NoticeSource",
    "SqlNoticeSource",
    "ServerIdentity",
    "UserBinding",
    "ToolContext",
    "CardRef",
    "ToolTurn",
    "ToolCall",
    "ToolResult",
    "ToolArgs",
    "ToolSpec",
    "ToolRegistry",
    "build_registry",
    "notice_ids_in_text",
    "calendar_callback_key",
    "make_calendar_callback",
    "CallbackCheck",
    "verify_calendar_callback",
    "confirm_calendar",
]

logger = logging.getLogger("app.agent.tools")

MAX_RESULT_ITEMS = 10
"""Most notices one answer carries. ``total`` tells the LLM when there are more."""

# What a notice may say to the LLM in its own words (060 §3.3, ADR-0006 "short documents").
TITLE_MAX_CHARS = 280
TITLE_SCAN_MAX_CHARS = 2000
"""A title is cut to this before any pattern runs on it: ``_HANDLE`` takes quadratic time on
long text without spaces (60 s for 120,000 characters)."""
DOCUMENT_MAX_CHARS = 120
MAX_DOCUMENTS = 15
SUBMIT_WHERE_MAX_CHARS = 160


# --- notice text that crosses the LLM boundary ------------------------------------------------

_CONTROL_CATEGORIES = frozenset({"Cc", "Cf", "Co", "Cs", "Zl", "Zp"})
# ASCII lookbehinds on purpose: a Korean or Cyrillic letter stuck to a link must not hide it.
_LINK = re.compile(
    r"(?<![a-z0-9])(?:[a-z][a-z0-9+.-]*://|https?:|www\.|(?:t|telegram)\.me(?![a-z0-9]))\S*",
    re.IGNORECASE,
)
_HANDLE = re.compile(r"[\w.+-]*@\w[\w.-]*")  # @handle and e-mail addresses
_DASH = "\\-\u2010-\u2015\u2212"
_PHONE_OR_DATE = re.compile(
    # Dates and year ranges are matched first and kept, so they are not read as a number.
    rf"(?P<date>(?<!\d)(?:"
    rf"(?:19|20)\d\d[./{_DASH}](?:0?[1-9]|1[0-2])[./{_DASH}](?:[12]\d|3[01]|0?[1-9])"
    rf"|(?:[12]\d|3[01]|0?[1-9])[./{_DASH}](?:0?[1-9]|1[0-2])[./{_DASH}](?:19|20)\d\d"
    rf"|(?:19|20)\d\d\s?[/{_DASH}]\s?(?:19|20)\d\d"
    rf")(?!\d))"
    # Seven digits or more, grouped in any usual way.
    rf"|\+?\(?\d(?:[\s()./{_DASH}]{{0,3}}\d){{6,}}"
)


def _drop_phones(text: str) -> str:
    return _PHONE_OR_DATE.sub(lambda m: m["date"] or " ", text)


def llm_title(title: str) -> str:
    """A notice title for the LLM: one line, no links, handles or phone numbers, capped.

    A title is always needed, so it is cleaned instead of withheld. ``cards.py`` shows the
    notice id instead of a title that has a contact in it.
    """
    # Cut twice: NFKC can turn one character into 18.
    plain = unicodedata.normalize("NFKC", title[:TITLE_SCAN_MAX_CHARS])[:TITLE_SCAN_MAX_CHARS]
    text = "".join(" " if unicodedata.category(c) in _CONTROL_CATEGORIES else c for c in plain)
    text = _drop_phones(_HANDLE.sub(" ", _LINK.sub(" ", text)))
    return " ".join(text.split())[:TITLE_MAX_CHARS].rstrip()


def llm_safe_quote(quote: str | None, max_chars: int) -> str | None:
    """``quote`` if it is short, one line and without links, handles or phone numbers.

    Anything else is withheld, not cut: the start of an injected text is no safer than all
    of it, and half a document name is wrong. The card points to the original notice then.
    """
    if quote is None or not quote.strip() or len(quote) > max_chars:
        return None
    if any(unicodedata.category(c) in _CONTROL_CATEGORIES for c in quote):
        return None
    text = unicodedata.normalize("NFKC", quote)
    if _LINK.search(text) or _HANDLE.search(text) or _drop_phones(text) != text:
        return None
    return quote


# --- server side: data ports, identity, context -----------------------------------------------


@dataclass(frozen=True)
class NoticeExtras:
    """Verified notice fields that the rules engine does not need."""

    documents: tuple[str, ...] = ()
    submit_where: str | None = None


class NoticeSource(Protocol):
    """Read-only access to current notice versions."""

    def list_notices(self) -> list[NoticeForRules]: ...

    def get_notice(self, notice_id: str) -> NoticeForRules | None: ...

    def notice_title(self, notice_id: str, lang: Lang) -> str: ...

    def notice_extras(self, notice_id: str) -> NoticeExtras: ...


class SqlNoticeSource:
    """:class:`NoticeSource` over the 010 tables. Each call uses its own short session."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def list_notices(self) -> list[NoticeForRules]:
        with Session(self._engine) as session:
            return NoticeStore(session).list_rules_inputs()

    def get_notice(self, notice_id: str) -> NoticeForRules | None:
        with Session(self._engine) as session:
            return NoticeStore(session).rules_input(notice_id)

    def notice_title(self, notice_id: str, lang: Lang) -> str:
        with Session(self._engine) as session:
            return NoticeStore(session).notice_title(notice_id, lang)

    def notice_extras(self, notice_id: str) -> NoticeExtras:
        with Session(self._engine) as session:
            row = NoticeStore(session).current_version_row(notice_id)
            if row is None:
                return NoticeExtras()
            return NoticeExtras(tuple(row.documents or ()), row.submit_where)


@dataclass(frozen=True)
class ServerIdentity:
    """A Telegram user the *server* authenticated (initData, or an update's sender)."""

    user_id: int


@dataclass(frozen=True)
class UserBinding:
    """What the user tools may read, already bound to one user by the server.

    The readers take no user argument. ``identity`` is ``None`` for a synthetic Playground
    persona, which therefore can never get a working calendar button.
    """

    profile: Callable[[], ProfileInput | None]
    on_list: Callable[[str], OnList | None] = lambda _notice_id: None
    identity: ServerIdentity | None = None


@dataclass(frozen=True)
class ToolContext:
    """Server context of one turn. ``today`` is ``BusinessClock.today()`` (REQ-060-3).

    ``clock_source`` says where ``today`` came from; a card shows the date of a demo clock.
    """

    today: dt.date
    lang: Lang
    channel: AgentChannel
    notices: NoticeSource
    user: UserBinding | None = None
    callback_key: bytes | None = field(default=None, repr=False)
    clock_source: ClockSource = "system"

    def __post_init__(self) -> None:
        if self.channel == "telegram" and (
            self.user is None or self.user.identity is None or not self.callback_key
        ):
            raise ValueError("a telegram turn needs a user identity and a callback key")


# --- per-turn state ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CardRef:
    """Server-only data behind a card handle, rendered by ``cards.py`` (REQ-060-12).

    ``profile`` of a simulation holds the supposed facts, so that the card can say what was
    checked: the LLM chose them. ``by_list`` are the conditions that only the user's "I am on
    the list" meets (DT-020-33).
    """

    handle: str
    kind: AgentCardKind
    title: str | None = None
    notice: NoticeForRules | None = field(default=None, repr=False)
    extras: NoticeExtras | None = field(default=None, repr=False)
    eligibility: Eligibility | None = field(default=None, repr=False)
    profile: ProfileInput | None = field(default=None, repr=False)
    simulated: bool = False
    by_list: frozenset[str] = frozenset()


# Id formats made by 010 (govuz, tme) and the demo fixtures. ASCII classes on purpose: a
# Korean or Uzbek suffix stuck to the id ("govuz:229236이랑") ends it.
_NOTICE_ID = re.compile(
    r"(?<![A-Za-z0-9_:])(?:govuz|tme|demo):[A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?"
)


def notice_ids_in_text(text: str) -> list[str]:
    """Notice ids written in ``text``, in order, without repeats."""
    return list(dict.fromkeys(_NOTICE_ID.findall(text)))


@dataclass
class ToolTurn:
    """Everything the tools remember within one turn. Make one per turn, never share it."""

    cards: list[CardRef] = field(default_factory=list)
    calendar_proposals: list[CalendarProposal] = field(default_factory=list)
    guard_flags: list[str] = field(default_factory=list)
    llm_rounds: int = 0
    _allowed: set[str] = field(default_factory=set)
    _seen: set[tuple[str, str]] = field(default_factory=set, repr=False)

    @classmethod
    def begin(
        cls, user_text: str = "", *, forwarded: bool = False, trusted_notice_ids: Iterable[str] = ()
    ) -> ToolTurn:
        """Start a turn. Ids typed by the user are trusted, ids in a forwarded message are
        not (REQ-060-11). ``trusted_notice_ids`` are the stored ids of earlier turns."""
        turn = cls()
        turn.trust(trusted_notice_ids)
        if not forwarded:
            turn.trust(notice_ids_in_text(user_text))
        return turn

    @property
    def allowed_notice_ids(self) -> frozenset[str]:
        """Ids ``propose_calendar`` accepts in this turn (REQ-060-8)."""
        return frozenset(self._allowed)

    def trust(self, notice_ids: Iterable[str]) -> None:
        self._allowed.update(notice_ids)

    def add_card(self, kind: AgentCardKind, **data: Any) -> str:
        handle = f"{kind}_card:{len(self.cards) + 1}"
        self.cards.append(CardRef(handle=handle, kind=kind, **data))
        return handle

    def flag(self, code: str) -> None:
        if code not in self.guard_flags:
            self.guard_flags.append(code)

    def first_call(self, name: str, canonical_args: str) -> bool:
        """``False`` if this exact call was already made in this turn (DT-060-11)."""
        key = (name, canonical_args)
        if key in self._seen:
            return False
        self._seen.add(key)
        return True


# --- tool arguments (LLM input) ---------------------------------------------------------------


class ToolArgs(BaseModel):
    """Base of every argument model: unknown arguments are refused (REQ-060-6)."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class NoArgs(ToolArgs):
    pass


class ListOpportunitiesArgs(ToolArgs):
    include_closed: bool = Field(
        default=False, description="Also list notices whose deadline has passed."
    )


class NoticeArgs(ToolArgs):
    notice_id: str = Field(
        min_length=1, max_length=200, description="Notice id such as govuz:229236."
    )


class SimulateEligibilityArgs(ToolArgs):
    registered_ym: str = Field(
        pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$",
        description="SPAS roster registration month, YYYY-MM.",
    )
    industry: Industry = Field(description="EPS industry on the roster.")
    eps_topik_score: int | None = Field(
        default=None, ge=0, le=200, description="EPS-TOPIK score, if the user gave it."
    )
    birth_year: int | None = Field(
        default=None, ge=1900, description="Birth year only, if the user gave it."
    )
    notice_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="Check only this notice. Omit to check every notice that is not closed.",
    )


# --- tool answers (what the LLM sees) ---------------------------------------------------------


class ToolAnswer(BaseModel):
    """Base of every answer model. These fields are all that crosses the LLM boundary."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class NoticeItem(ToolAnswer):
    notice_id: str
    title: str
    source_kind: SourceKind
    phase: Phase
    days_left: int | None


class NoticeList(ToolAnswer):
    total: int
    notices: list[NoticeItem]


class NoticeDetailAnswer(ToolAnswer):
    """Exactly the REQ-060-7 fields: no body text, HTML or condition ``evidence_quote``.

    ``title``, ``documents`` and ``submit_where`` are the notice's own words. ``title`` is
    cleaned by :func:`llm_title`. A document name or place that fails :func:`llm_safe_quote`
    is left out, so the list can be incomplete; ``notice_card`` says so and links the original.
    """

    notice_id: str
    source_kind: SourceKind
    source_url: str
    published_on: dt.date
    open_on: dt.date | None
    deadline: dt.date | None
    phase: Phase
    days_left: int | None
    deadline_may_change: bool
    condition_types: list[ConditionType]
    title: str
    documents: list[str]
    submit_where: str | None
    notice_card: str


class VerdictItem(ToolAnswer):
    """A rule engine verdict as codes. Thresholds and user values are on the card only."""

    notice_id: str
    status: EligibilityStatus
    codes: list[str]
    phase: Phase
    eligibility_card: str


class VerdictList(ToolAnswer):
    total: int
    results: list[VerdictItem]


class FraudAnswer(ToolAnswer):
    fraud_card: str


class ProfileAnswer(ToolAnswer):
    """Which fields are filled in, never what they hold (REQ-060-7)."""

    filled_fields: list[str]
    profile_card: str | None


class CalendarAnswer(ToolAnswer):
    notice_id: str
    status: Literal["confirmation_requested", "preview_only"]


# --- handlers ---------------------------------------------------------------------------------


class ToolError(Exception):
    """An expected failure, answered to the LLM as ``{"error": code, ...}``."""

    def __init__(self, code: str, **detail: Any) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


_PHASE_ORDER: dict[Phase, int] = {"open": 0, "upcoming": 1, "closed": 2}
_STATUS_ORDER: dict[EligibilityStatus, int] = {"eligible": 0, "needs_check": 1, "not_eligible": 2}


def _phase(ctx: ToolContext, notice: NoticeForRules) -> Phase:
    return notice_phase(notice.open_on, notice.deadline, ctx.today)


def _notice_order(ctx: ToolContext, notice: NoticeForRules) -> tuple[int, bool, dt.date, str]:
    """Phase, deadline (unknown last), id: the 020 §3.1 order below the status."""
    deadline = notice.deadline
    return (
        _PHASE_ORDER[_phase(ctx, notice)],
        deadline is None,
        deadline or dt.date.min,
        notice.id,
    )


def _targets(ctx: ToolContext, *, include_closed: bool = False) -> list[NoticeForRules]:
    """Verified opportunities only (REQ-020-3), in display order."""
    notices = [n for n in ctx.notices.list_notices() if is_target(n)]
    if not include_closed:
        notices = [n for n in notices if _phase(ctx, n) != "closed"]
    return sorted(notices, key=lambda n: _notice_order(ctx, n))


def _target(ctx: ToolContext, notice_id: str) -> NoticeForRules:
    notice = ctx.notices.get_notice(notice_id)
    if notice is None or not is_target(notice):
        raise ToolError("notice_not_found")
    return notice


def _bound_user(ctx: ToolContext) -> UserBinding:
    if ctx.user is None:  # the registry refuses user tools without one
        raise ToolError("unknown_tool")
    return ctx.user


def _verdicts(
    ctx: ToolContext,
    turn: ToolTurn,
    profile: ProfileInput,
    notices: Sequence[NoticeForRules],
    *,
    on_list: Callable[[str], OnList | None],
    simulated: bool,
) -> VerdictList:
    """Evaluate with the rule engine. Nothing is stored (REQ-060-5: no implicit write)."""
    reports = {n.id: on_list(n.id) for n in notices}
    judged = [(n, evaluate(profile, n, reports[n.id], evaluated_on=ctx.today)) for n in notices]
    judged.sort(key=lambda pair: (_STATUS_ORDER[pair[1].status], _notice_order(ctx, pair[0])))
    results = []
    for notice, eligibility in judged[:MAX_RESULT_ITEMS]:
        handle = turn.add_card(
            "eligibility",
            title=ctx.notices.notice_title(notice.id, ctx.lang),
            notice=notice,
            eligibility=eligibility,
            profile=profile if simulated else None,
            simulated=simulated,
            by_list=passed_by_list(profile, notice, reports[notice.id]),
        )
        results.append(
            VerdictItem(
                notice_id=notice.id,
                status=eligibility.status,
                codes=eligibility.codes,
                phase=_phase(ctx, notice),
                eligibility_card=handle,
            )
        )
    return VerdictList(total=len(judged), results=results)


def _list_opportunities(
    ctx: ToolContext, turn: ToolTurn, args: ListOpportunitiesArgs
) -> NoticeList:
    notices = _targets(ctx, include_closed=args.include_closed)
    items = [
        NoticeItem(
            notice_id=n.id,
            title=llm_title(ctx.notices.notice_title(n.id, ctx.lang)),
            source_kind=n.source_kind,
            phase=_phase(ctx, n),
            days_left=days_left(n.deadline, ctx.today),
        )
        for n in notices[:MAX_RESULT_ITEMS]
    ]
    turn.trust(item.notice_id for item in items)
    return NoticeList(total=len(notices), notices=items)


def _get_notice_detail(ctx: ToolContext, turn: ToolTurn, args: NoticeArgs) -> NoticeDetailAnswer:
    notice = _target(ctx, args.notice_id)
    title = ctx.notices.notice_title(notice.id, ctx.lang)
    extras = ctx.notices.notice_extras(notice.id)
    documents = (llm_safe_quote(d, DOCUMENT_MAX_CHARS) for d in extras.documents)
    # Not turn.trust(...): the LLM chose this id, possibly from untrusted text.
    return NoticeDetailAnswer(
        notice_id=notice.id,
        source_kind=notice.source_kind,
        source_url=notice.source_url,
        published_on=notice.published_on,
        open_on=notice.open_on,
        deadline=notice.deadline,
        phase=_phase(ctx, notice),
        days_left=days_left(notice.deadline, ctx.today),
        deadline_may_change=notice.deadline_may_change,
        condition_types=list(dict.fromkeys(c.type for c in notice.conditions)),
        title=llm_title(title),
        documents=[d for d in documents if d is not None][:MAX_DOCUMENTS],
        submit_where=llm_safe_quote(extras.submit_where, SUBMIT_WHERE_MAX_CHARS),
        notice_card=turn.add_card("notice", title=title, notice=notice, extras=extras),
    )


def _simulate_eligibility(
    ctx: ToolContext, turn: ToolTurn, args: SimulateEligibilityArgs
) -> VerdictList:
    profile = ProfileInput(
        registered_ym=args.registered_ym,
        industry=args.industry,
        eps_topik_score=args.eps_topik_score,
        birth_year=args.birth_year,
    )
    try:
        validate_profile(profile, ctx.today)
    except ProfileError as exc:
        future_birth = args.birth_year is not None and args.birth_year > ctx.today.year
        bad = "birth_year" if future_birth else "registered_ym"
        raise ToolError("invalid_arguments", fields=[{"field": bad, "reason": exc.code}]) from None
    notices = _targets(ctx) if args.notice_id is None else [_target(ctx, args.notice_id)]
    answer = _verdicts(ctx, turn, profile, notices, on_list=lambda _notice_id: None, simulated=True)
    if args.notice_id is None:  # found by the server, not named by the LLM
        turn.trust(r.notice_id for r in answer.results)
    return answer


def _get_fraud_guidance(_ctx: ToolContext, turn: ToolTurn, _args: NoArgs) -> FraudAnswer:
    """The fixed card alone answers: official contacts never pass through the LLM."""
    return FraudAnswer(fraud_card=turn.add_card("fraud"))


_PROFILE_FACTS = ("registered_ym", "expiry_date_exact", "industry", "eps_topik_score", "birth_year")
"""Reported by name when set. ``selected`` is left out: naming it only when true would tell
the LLM its value."""


def _get_my_profile(ctx: ToolContext, turn: ToolTurn, _args: NoArgs) -> ProfileAnswer:
    profile = _bound_user(ctx).profile()
    if profile is None:
        return ProfileAnswer(filled_fields=[], profile_card=None)
    return ProfileAnswer(
        filled_fields=[name for name in _PROFILE_FACTS if getattr(profile, name) is not None],
        profile_card=turn.add_card("profile", profile=profile),
    )


def _get_my_opportunities(ctx: ToolContext, turn: ToolTurn, _args: NoArgs) -> VerdictList:
    user = _bound_user(ctx)
    profile = user.profile()
    if profile is None:
        raise ToolError("profile_required")  # same code as REQ-020-10
    answer = _verdicts(ctx, turn, profile, _targets(ctx), on_list=user.on_list, simulated=False)
    turn.trust(r.notice_id for r in answer.results)
    return answer


def _propose_calendar(ctx: ToolContext, turn: ToolTurn, args: NoticeArgs) -> CalendarAnswer:
    user = _bound_user(ctx)
    if args.notice_id not in turn.allowed_notice_ids:  # DT-060-22, before any lookup
        turn.flag("blocked_provenance")
        raise ToolError("blocked_provenance")
    notice = _target(ctx, args.notice_id)
    if notice.deadline is None or _phase(ctx, notice) == "closed":  # as 030 ``calendar_url``
        raise ToolError("calendar_unavailable")
    if ctx.channel != "telegram":  # DT-060-23: nothing that could be sent is created
        turn.calendar_proposals.append(CalendarProposal(notice_id=notice.id, callback_data=None))
        return CalendarAnswer(notice_id=notice.id, status="preview_only")
    assert user.identity is not None and ctx.callback_key  # checked by ToolContext
    data = make_calendar_callback(user.identity, notice.id, key=ctx.callback_key)
    turn.calendar_proposals.append(CalendarProposal(notice_id=notice.id, callback_data=data))
    return CalendarAnswer(notice_id=notice.id, status="confirmation_requested")  # DT-060-21


# --- registry ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ToolSpec:
    """One tool. ``scope="user"`` tools exist only when the server bound a user."""

    name: AgentToolName
    scope: Literal["public", "user"]
    description: str
    args_model: type[ToolArgs]
    handler: Callable[[ToolContext, ToolTurn, Any], ToolAnswer]


@dataclass(frozen=True)
class ToolCall:
    """A tool call as the LLM made it. ``arguments`` is usually a JSON string."""

    name: str
    arguments: str | Mapping[str, Any]


@dataclass(frozen=True)
class ToolResult:
    """What to answer the LLM. ``error`` repeats ``content["error"]`` for the trace."""

    name: str
    content: dict[str, Any]
    error: str | None = None
    duration_ms: int = field(default=0, compare=False)
    """Measured by :meth:`ToolRegistry.execute_round`."""

    def to_json(self) -> str:
        """The ``tool`` message content."""
        return json.dumps(self.content, ensure_ascii=False, separators=(",", ":"))


def names_user(name: object) -> bool:
    """Whether an argument name says *which user* (constitution 11).

    The one list behind both the registry and ``tests/ci/test_forbidden_calls.py``: ``uid``,
    and ``user_id``, ``telegram_id``, ``chat_id``, ``tg_id`` alone or after any prefix
    (``from_user_id``), in any case and spelling (``userId``, ``USER-ID``), one or many
    (``user_ids``).
    """
    if not isinstance(name, str):
        return False
    plain = re.sub(r"[^a-z0-9]", "", name.lower()).removesuffix("s")
    return plain == "uid" or plain.endswith(("userid", "telegramid", "chatid", "tgid"))


def _schema_nodes(node: Any) -> Iterator[dict[str, Any]]:
    """Every dict in a schema: ``$defs``, ``properties``, ``items``, ``anyOf``, ..."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _schema_nodes(value)
    elif isinstance(node, list | tuple):
        for value in node:
            yield from _schema_nodes(value)


def _strings(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, list | tuple):
        for value in node:
            yield from _strings(value)


def _argument_names(model: type[BaseModel]) -> Iterator[str]:
    """Every name the LLM could use in a call, at any depth.

    The JSON Schema has the advertised names. Pydantic's core schema also has what is
    accepted but not advertised: field names behind an alias, every ``AliasChoices`` and
    ``AliasPath`` entry, and the same for nested models, dataclasses and TypedDicts.
    """
    for node in _schema_nodes(model.model_json_schema()):
        if isinstance(node.get("properties"), dict):
            yield from node["properties"]
    for node in _schema_nodes(model.__pydantic_core_schema__):
        fields = node.get("fields")
        if isinstance(fields, dict):  # models and TypedDicts
            yield from fields
        elif isinstance(fields, list):  # dataclasses
            yield from (f["name"] for f in fields if isinstance(f, dict))
        yield from _strings(node.get("validation_alias"))


def _parameters_schema(model: type[ToolArgs]) -> dict[str, Any]:
    """JSON Schema for ``tools[].function.parameters``, without pydantic's ``title`` noise."""
    schema = model.model_json_schema()
    properties = {
        name: {k: v for k, v in node.items() if k != "title"}
        for name, node in schema.get("properties", {}).items()
    }
    return {
        "type": "object",
        "properties": properties,
        "required": schema.get("required", []),
        "additionalProperties": False,
    }


def _error(name: str, code: str, **detail: Any) -> ToolResult:
    return ToolResult(name=name[:64], content={"error": code, **detail}, error=code)


class ToolRegistry:
    """Looks up, validates and runs tools. Holds no per-turn or per-user state."""

    def __init__(self, specs: Sequence[ToolSpec]) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            if spec.name in self._specs:
                raise ValueError(f"duplicate tool: {spec.name}")
            if spec.args_model.model_config.get("extra") != "forbid":
                raise ValueError(f'{spec.name}: arguments must use extra="forbid"')
            for name in _argument_names(spec.args_model):
                if names_user(name):
                    raise ValueError(f"{spec.name}: argument {name} names a user")
            if any("$ref" in n for n in _schema_nodes(_parameters_schema(spec.args_model))):
                # The exported schema has no $defs, so the LLM could not read it.
                raise ValueError(f"{spec.name}: arguments must be flat, without nested types")
            self._specs[spec.name] = spec

    def specs(self, *, with_user: bool) -> list[ToolSpec]:
        """Registration order, which keeps the LLM prompt prefix stable for its KV cache."""
        return [s for s in self._specs.values() if with_user or s.scope == "public"]

    def knows(self, name: str) -> bool:
        """Whether ``name`` is a tool. The LLM can write anything there."""
        return name in self._specs

    def openai_tools(self, *, with_user: bool) -> list[dict[str, Any]]:
        """The ``tools`` parameter of an OpenAI-compatible chat completion."""
        return [
            {
                "type": "function",
                "function": {
                    "name": s.name,
                    "description": s.description,
                    "parameters": _parameters_schema(s.args_model),
                },
            }
            for s in self.specs(with_user=with_user)
        ]

    def execute(
        self, ctx: ToolContext, turn: ToolTurn, name: str, arguments: str | Mapping[str, Any]
    ) -> ToolResult:
        """Run one call. Every failure becomes a structured error (REQ-060-6)."""
        spec = self._specs.get(name)
        if spec is None or (spec.scope == "user" and ctx.user is None):
            return _error(name, "unknown_tool")
        try:
            args = _parse_args(spec.args_model, arguments)
            canonical = json.dumps(args.model_dump(mode="json"), sort_keys=True)
            if not turn.first_call(spec.name, canonical):  # DT-060-11
                turn.flag("duplicate_tool")
                return _error(name, "duplicate_call")
            answer = spec.handler(ctx, turn, args)
        except ToolError as exc:
            return _error(name, exc.code, **exc.detail)
        except Exception as exc:  # class name only: the message may hold user data (REQ-060-9)
            logger.error("agent_tool_failed tool=%s error=%s", spec.name, type(exc).__name__)
            return _error(name, "tool_failed")
        return ToolResult(name=spec.name, content=answer.model_dump(mode="json"))

    def execute_round(
        self, ctx: ToolContext, turn: ToolTurn, calls: Sequence[ToolCall]
    ) -> list[ToolResult]:
        """Run the (parallel) calls of one LLM answer as one round, in call order.

        They run one after another: each is a few short reads, and a fixed order keeps the
        card handles and the duplicate check deterministic.
        """
        turn.llm_rounds += 1
        results = []
        for call in calls:
            started = time.perf_counter()
            result = self.execute(ctx, turn, call.name, call.arguments)
            spent = round((time.perf_counter() - started) * 1000)
            results.append(replace(result, duration_ms=spent))
        return results


def _parse_args(model: type[ToolArgs], arguments: str | Mapping[str, Any]) -> ToolArgs:
    data: Any = arguments
    if isinstance(arguments, str):
        try:
            data = json.loads(arguments) if arguments.strip() else {}
        except ValueError:
            raise ToolError(
                "invalid_arguments", fields=[{"field": "", "reason": "json_invalid"}]
            ) from None
    if not isinstance(data, Mapping):
        raise ToolError("invalid_arguments", fields=[{"field": "", "reason": "not_an_object"}])
    try:
        return model.model_validate(dict(data))
    except ValidationError as exc:
        # Field and reason only. The rejected value is not repeated (REQ-060-9).
        fields = [
            {"field": ".".join(str(p) for p in e["loc"])[:64], "reason": e["type"]}
            for e in exc.errors(include_input=False, include_context=False, include_url=False)
        ]
        raise ToolError("invalid_arguments", fields=fields) from None


def build_registry() -> ToolRegistry:
    """The 7 tools of REQ-060-5, public ones first. Descriptions are static English text."""
    return ToolRegistry(
        [
            ToolSpec(
                "list_opportunities",
                "public",
                "List verified recruitment notices, soonest deadline first. Use it to find "
                "notice ids.",
                ListOpportunitiesArgs,
                _list_opportunities,
            ),
            ToolSpec(
                "get_notice_detail",
                "public",
                "Get verified structured details of one notice: dates, condition types, "
                "documents and where to submit. Documents or the place can be missing here; the "
                "notice card links the original. Call it once per notice to compare notices.",
                NoticeArgs,
                _get_notice_detail,
            ),
            ToolSpec(
                "simulate_eligibility",
                "public",
                "Check hypothetical facts against notices with the official rule engine. Use "
                "it for unregistered users and what-if questions. Ask for missing facts "
                "first; never guess them.",
                SimulateEligibilityArgs,
                _simulate_eligibility,
            ),
            ToolSpec(
                "get_fraud_guidance",
                "public",
                "Show the official anti-fraud card. Use it for brokers, paid selection "
                "promises or money requests.",
                NoArgs,
                _get_fraud_guidance,
            ),
            ToolSpec(
                "get_my_profile",
                "user",
                "Show the current user's saved profile card and tell which fields are filled in.",
                NoArgs,
                _get_my_profile,
            ),
            ToolSpec(
                "get_my_opportunities",
                "user",
                "Get the rule engine verdicts of the current user for every notice that is not "
                "closed.",
                NoArgs,
                _get_my_opportunities,
            ),
            ToolSpec(
                "propose_calendar",
                "user",
                "Offer the current user a button that sends the deadline calendar of a notice. "
                "Nothing is sent until the user presses it.",
                NoticeArgs,
                _propose_calendar,
            ),
        ]
    )


# --- calendar confirmation button (REQ-060-8, DT-060-24·25) -----------------------------------

_CALLBACK_PREFIX = "cal:"
_MAC_BYTES = 16
_MAC_CHARS = 22  # unpadded base64url of 16 bytes
_SHORT_MAX = CALLBACK_DATA_MAX_BYTES - len(_CALLBACK_PREFIX) - 1 - _MAC_CHARS
_HASH_MARK = "~"
_CALLBACK_KEY_LABEL = b"uz-agents/calendar-callback/v1"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def calendar_callback_key(server_secret: str) -> bytes:
    """Signing key for buttons, derived from a server secret so it is used for nothing else."""
    if not server_secret:
        raise ValueError("calendar callbacks need a server secret")
    return hmac.new(server_secret.encode("utf-8"), _CALLBACK_KEY_LABEL, hashlib.sha256).digest()


def _short_id(notice_id: str) -> str:
    """The id itself when it is short ASCII, else ``~`` and a hash to look the id up by."""
    plain = notice_id.isascii() and not notice_id.startswith(_HASH_MARK)
    if plain and len(notice_id) <= _SHORT_MAX:
        return notice_id
    return _HASH_MARK + _b64(hashlib.sha256(notice_id.encode("utf-8")).digest()[:_MAC_BYTES])


def _mac(identity: ServerIdentity, notice_id: str, key: bytes) -> str:
    """Covers the full notice id, so a hash collision in ``_short_id`` gains nothing."""
    message = f"{identity.user_id}\n{notice_id}".encode()
    return _b64(hmac.new(key, message, hashlib.sha256).digest()[:_MAC_BYTES])


def make_calendar_callback(identity: ServerIdentity, notice_id: str, *, key: bytes) -> str:
    """``cal:{notice_id_short}:{hmac}``, at most 64 bytes. The user id is signed, not shown."""
    return f"{_CALLBACK_PREFIX}{_short_id(notice_id)}:{_mac(identity, notice_id, key)}"


@dataclass(frozen=True)
class CallbackCheck:
    """``notice_id`` when the button is genuine, else ``guard_flag`` to record (DT-060-24)."""

    notice_id: str | None
    guard_flag: str | None = None


_REJECTED = CallbackCheck(None, "calendar_callback_rejected")


def verify_calendar_callback(
    data: str, presser: ServerIdentity, *, key: bytes, notice_ids: Iterable[str] = ()
) -> CallbackCheck:
    """Check that ``presser`` (``callback_query.from``) got this button from us.

    Someone else's button fails like a forged one, because the signature is recomputed with
    the presser's own id. ``notice_ids`` are the known ids, needed only for hashed long ids.
    """
    if not data.isascii() or len(data) > CALLBACK_DATA_MAX_BYTES:
        return _REJECTED
    if not data.startswith(_CALLBACK_PREFIX):
        return _REJECTED
    short, _, mac = data.removeprefix(_CALLBACK_PREFIX).rpartition(":")
    if not short:
        return _REJECTED
    if short.startswith(_HASH_MARK):
        candidates = [n for n in notice_ids if _short_id(n) == short]
    else:
        candidates = [short]
    for notice_id in candidates:
        if hmac.compare_digest(_mac(presser, notice_id, key), mac):
            return CallbackCheck(notice_id)
    return _REJECTED


def confirm_calendar(
    data: str,
    presser: ServerIdentity,
    *,
    key: bytes,
    service: CalendarService,
    notice_ids: Iterable[str],
) -> CallbackCheck:
    """Send the calendar for a genuine button press, through the shared 030 service.

    ``notice_ids`` are the current notice ids. It has no default: without them a genuine
    button of a notice with a long id would be refused as forged.

    A refused press sends nothing (DT-060-24). ``CalendarError`` of the service (no write
    access, pressed twice within 60 s, ...) is left to the webhook (DT-060-25).
    """
    check = verify_calendar_callback(data, presser, key=key, notice_ids=notice_ids)
    if check.notice_id is not None:
        service.send(presser.user_id, check.notice_id)
    return check
