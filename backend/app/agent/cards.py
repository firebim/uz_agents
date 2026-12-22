"""Deterministic cards in 4 languages (060 REQ-060-12, constitution 1·2·4·6).

Every verdict, threshold, date, link and contact that the user reads is written here, from
:class:`~app.agent.tools.CardRef` and the rule engine, with the wording of ``card_text.py``.
No LLM text is used.

Titles, quotes, document names and places come from a web page, so a contact planted there
would look official on a card. Each of them is shown unchanged or not at all (constitution 2):
without its contact, "pay @x to be selected" would still say "pay to be selected". The card says
that something is missing and links the original. Instead of a title it has the notice id.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.agent.card_text import FIELD, INDUSTRY, STATUS, date_bound, number_bound, text
from app.agent.contacts import (
    ANTICORRUPTION_EMAIL,
    ANTICORRUPTION_HANDLE,
    ANTICORRUPTION_URL,
    CALL_CENTRE,
    CALL_CENTRE_HOURS,
    CONTACTS_URL,
    FRAUD_NOTICE_URL,
    FRAUD_QUOTES,
    LICENSED_AGENCIES_URL,
    split_contacts,
)
from app.agent.hooks import RiskHint
from app.agent.tools import (
    TITLE_SCAN_MAX_CHARS,
    CardRef,
    NoticeExtras,
    ToolContext,
    ToolTurn,
    llm_safe_quote,
    llm_title,
)
from app.core.source_label import SourceLabel, source_label
from app.rules.conditions import NEAR_EXPIRY_DEFAULT_MONTHS, parse_params
from app.rules.expiry import add_months, expiry_window
from app.rules.phase import days_left, notice_phase
from app.schemas.agent import AgentCard, AgentCardKind, AnswerType, CalendarProposal, SlotName
from app.schemas.common import Lang
from app.schemas.eligibility import ConditionResult, Eligibility, ProfileInput
from app.schemas.notice import Condition, NoticeForRules

__all__ = ["OFFLINE_MARK", "QUOTE_MAX_CHARS", "ProductCards"]

OFFLINE_MARK = "[OFFLINE]"
QUOTE_MAX_CHARS = 400


# --- notice text on a card --------------------------------------------------------------------

_CYRILLIC = re.compile("[Ѐ-ԯ]")


def _title(notice: NoticeForRules, title: str | None, lang: Lang) -> tuple[str, bool]:
    """The title in one line and the id, which the user can type to ask about the notice. And
    whether the title was withheld."""
    original = (title or "")[:TITLE_SCAN_MAX_CHARS]
    plain = llm_title(original)
    if (
        not plain
        or split_contacts(original, [notice.source_url])[1]
        or (lang == "uz" and _CYRILLIC.search(plain))
    ):
        return notice.id, True
    return f"{plain} ({notice.id})", False


def _quote(original: str | None, notice: NoticeForRules, lang: Lang) -> str | None:
    """``original`` unchanged, or ``None`` if it must not be on the card."""
    quote = llm_safe_quote(original, QUOTE_MAX_CHARS)
    if quote is None or split_contacts(quote, [notice.source_url])[1]:
        return None
    return None if lang == "uz" and _CYRILLIC.search(quote) else quote


def _date_lines(notice: NoticeForRules, today: dt.date, lang: Lang) -> list[str]:
    phase = notice_phase(notice.open_on, notice.deadline, today)
    lines = []
    if phase == "upcoming":
        lines.append(text("opens", lang, date=notice.open_on))
    if notice.deadline is None:
        return [*lines, text("deadline_unknown", lang)]
    left = days_left(notice.deadline, today)
    key = "deadline_closed" if phase == "closed" else "deadline" if left else "deadline_today"
    return [*lines, text(key, lang, date=notice.deadline, days=left)]


def _label(notice: NoticeForRules) -> SourceLabel:
    return source_label(
        notice.source_kind, source_url=notice.source_url, snapshot_at=notice.snapshot_at
    )


# --- conditions -------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Requirement:
    """What a condition asks for, and the limits that a value was compared with."""

    line: str
    low: dt.date | None = None
    high: dt.date | None = None
    score: int | None = None


def _between(low: dt.date | None, high: dt.date | None, lang: Lang) -> str:
    if low is not None and high is not None:
        return text("range", lang, a=low, b=high)
    if low is not None:
        return date_bound(">=", low, lang)
    assert high is not None  # BirthYearRangeParams needs at least one
    return date_bound("<=", high, lang)


def _requirement(condition: Condition, published_on: dt.date, lang: Lang) -> _Requirement:
    """The same thresholds as ``rules.conditions``, which reports them only for a failure."""
    params, kind = parse_params(condition), condition.type
    if params is None or kind == "other":
        return _Requirement(text("other", lang))
    if kind in ("on_list", "registration_pending"):
        return _Requirement(text(kind, lang))
    if kind == "min_score":
        bound = number_bound(">=", params.min_score, lang)
        line = f"{FIELD['eps_topik_score'][lang]}: {bound}"
        return _Requirement(line, score=params.min_score)
    if kind == "industry":
        names = " / ".join(INDUSTRY[i][lang] for i in params.industries)
        return _Requirement(f"{FIELD['industry'][lang]}: {names}")
    low: dt.date | None
    high: dt.date | None
    if kind == "birth_year_range":
        label, low, high = "label_birth", params.born_from, params.born_to
    else:
        anchor = params.anchor_date or published_on
        months = NEAR_EXPIRY_DEFAULT_MONTHS if params.months is None else params.months
        try:
            limit = add_months(anchor, months)
        except (ValueError, OverflowError):  # as the rule engine: unsupported
            return _Requirement(text("other", lang))
        label = "label_expiry"
        low, high = (limit, None) if kind == "validity_after" else (anchor, limit)
    return _Requirement(f"{text(label, lang)}: {_between(low, high, lang)}", low, high)


def _inferred(condition: Condition) -> bool:
    """Whether the rule engine fills in a value that the notice does not give."""
    return condition.type in ("validity_after", "expiring_within_months") and (
        condition.params.get("anchor_date") is None or condition.params.get("months") is None
    )


def _reason(result: ConditionResult, need: _Requirement, lang: Lang) -> str:
    """Why a condition failed or is open. ``""`` for a pass."""
    code, value = result.code, result.user_value or ""
    mine = text("yours", lang, v=value.replace("~", " ~ "))
    if code is None:
        return ""
    if code == "score_below_min" and need.score is not None:
        return f"{mine}, {number_bound('<', need.score, lang)}"
    if code == "birth_out_of_range":
        if need.low is not None and int(value) < need.low.year:
            return f"{mine}, {date_bound('<', need.low, lang)}"
        if need.high is not None:
            return f"{mine}, {date_bound('>', need.high, lang)}"
    if code in ("validity_too_short", "already_expired") and need.low is not None:
        return f"{mine}, {date_bound('<', need.low, lang)}"
    if code == "expiry_not_near" and need.high is not None:
        return f"{mine}, {date_bound('>', need.high, lang)}"
    if code in ("validity_boundary_month", "expiry_window_boundary_month"):
        return f"{mine}, {text('boundary_expiry', lang)}"
    if code == "birth_boundary_year":
        return f"{mine}, {text('boundary_birth', lang)}"
    if code in ("birth_year_missing", "score_missing"):
        return text("missing", lang)
    if code == "industry_mismatch":
        return text("yours", lang, v=INDUSTRY[value][lang])  # type: ignore[index]
    if code == "on_list_no":
        return text("not_on_list", lang)
    if code == "on_list_unknown":
        return text("list_unknown", lang)
    if code == "already_registered":
        return text("already_registered", lang, v=value)
    return text("read_original", lang)  # unsupported_condition


_MARK = {"pass": "✅", "fail": "❌", "unknown": "❓"}


def _condition_lines(
    notice: NoticeForRules,
    eligibility: Eligibility | None,
    lang: Lang,
    by_list: frozenset[str] = frozenset(),
) -> tuple[list[str], bool]:
    """The conditions with their quotes, and whether a quote was withheld."""
    results = {r.condition_id: r for r in eligibility.conditions} if eligibility else {}
    sizes = Counter(c.group for c in notice.conditions)
    lines: list[str] = []
    withheld, group = False, None
    for condition in sorted(notice.conditions, key=lambda c: (c.group, c.id)):
        if sizes[condition.group] > 1 and condition.group != group:
            lines.append(text("any_of", lang))
        group = condition.group
        need, result = _requirement(condition, notice.published_on, lang), results.get(condition.id)
        line = f"{_MARK[result.result] if result else '•'} {need.line}"
        if result is not None and (reason := _reason(result, need, lang)):
            line += f" — {reason}"
        if condition.id in by_list:  # DT-020-33: the mark alone would look like a date that fits
            line += f" — {text('passed_by_list', lang)}"
        if _inferred(condition):
            line += f" ({text('inferred', lang)})"
        lines.append(line)
        quote = _quote(condition.evidence_quote, notice, lang)
        if quote is None:
            withheld = True
        else:
            lines.append(text("quote", lang, quote=quote))
    return lines, withheld


# --- cards ------------------------------------------------------------------------------------


def _facts(profile: ProfileInput, lang: Lang, *, missing: bool) -> list[str]:
    """The facts of ``profile`` as ``label: value``, also the missing ones if asked."""
    values: dict[SlotName, object] = {
        "registered_ym": profile.registered_ym,
        "industry": INDUSTRY[profile.industry][lang],
        "eps_topik_score": profile.eps_topik_score,
        "birth_year": profile.birth_year,
    }
    return [
        f"{FIELD[name][lang]}: {text('missing', lang) if value is None else value}"
        for name, value in values.items()
        if missing or value is not None
    ]


def _card(
    ctx: ToolContext,
    kind: AgentCardKind,
    lines: list[str],
    *,
    mark: str | None = None,
    url: str | None = None,
) -> AgentCard:
    demo = ctx.clock_source != "system"
    return AgentCard(
        kind=kind,
        lang=ctx.lang,
        source_label=mark,
        source_url=url,
        lines=lines,
        no_brokerage=text("no_brokerage", ctx.lang),
        demo_clock=text("demo_clock", ctx.lang, date=ctx.today) if demo else None,
    )


def _notice_card(ctx: ToolContext, ref: CardRef) -> AgentCard:
    """``eligibility`` and ``notice`` cards."""
    notice, lang, eligibility = ref.notice, ctx.lang, ref.eligibility
    assert notice is not None
    title, title_withheld = _title(notice, ref.title, lang)
    lines = [title]
    if eligibility is None:
        lines.append(text("published", lang, date=notice.published_on))
    else:
        lines.append(STATUS[eligibility.status][lang])
        notes = ("already_selected", "no_conditions")
        lines += [text(code, lang) for code in notes if code in eligibility.codes]
        if ref.simulated and ref.profile is not None:
            facts = " · ".join(_facts(ref.profile, lang, missing=False))
            lines.append(text("simulated", lang, facts=facts))
    lines += _date_lines(notice, ctx.today, lang)
    if notice.deadline_may_change:
        lines.append(text("may_change", lang))
    conditions, withheld = _condition_lines(notice, eligibility, lang, ref.by_list)
    if conditions:
        lines += [text("conditions", lang), *conditions]
    if eligibility is None:
        extras = ref.extras or NoticeExtras()
        documents = [_quote(d, notice, lang) for d in extras.documents]
        if any(documents):
            lines += [text("documents", lang), *(f"• {d}" for d in documents if d)]
        place = _quote(extras.submit_where, notice, lang)
        if place is not None:
            lines.append(text("submit_where", lang, quote=place))
        withheld |= None in documents or (bool(extras.submit_where) and place is None)
    if withheld or title_withheld:
        lines.append(text("withheld", lang))
    label = _label(notice)
    return _card(ctx, ref.kind, lines, mark=label.mark, url=label.link)


def _profile_card(ctx: ToolContext, profile: ProfileInput) -> AgentCard:
    lang, window = ctx.lang, expiry_window(profile)
    if window.exact:
        expiry = f"{text('expiry_exact', lang)}: {window.earliest}"
    else:
        expiry = f"{text('expiry_month', lang)}: {window.expiry_month}"
    lines = [text("profile", lang), *_facts(profile, lang, missing=True), expiry]
    if profile.selected:
        lines.append(text("already_selected", lang))
    return _card(ctx, "profile", lines)


def _safety_card(ctx: ToolContext, kind: RiskHint) -> AgentCard:
    """The two fixed cards. They hold constants only, whatever the user or the LLM wrote."""
    lang = ctx.lang
    agency = [
        text("call_centre", lang, v=CALL_CENTRE, hours=CALL_CENTRE_HOURS),
        text("contacts", lang, v=CONTACTS_URL),
    ]
    if kind == "out_of_scope":
        # No Korean office here: none of their numbers is verified yet (060 Q2).
        lines = [text("out_of_scope", lang), text("out_of_scope_next", lang), *agency]
        return _card(ctx, kind, lines, url=CONTACTS_URL)
    report = f"{ANTICORRUPTION_HANDLE} ({ANTICORRUPTION_URL}), {ANTICORRUPTION_EMAIL}"
    lines = [
        text("fraud", lang),
        *(text("quote", lang, quote=quote) for quote in FRAUD_QUOTES),
        text("fraud_report", lang, v=report),
        *agency,
        text("licensed", lang, v=LICENSED_AGENCIES_URL),
    ]
    return _card(ctx, kind, lines, url=FRAUD_NOTICE_URL)


_SAFETY: tuple[RiskHint, ...] = ("fraud", "out_of_scope")


def _safety_cards(ctx: ToolContext, asked: Iterable[str]) -> list[AgentCard]:
    """Each fixed card that anything asks for, once, in a fixed order."""
    kinds = set(asked)
    return [_safety_card(ctx, kind) for kind in _SAFETY if kind in kinds]


def _render(ctx: ToolContext, ref: CardRef) -> AgentCard:
    if ref.kind != "profile":
        return _notice_card(ctx, ref)
    assert ref.profile is not None
    return _profile_card(ctx, ref.profile)


def _offer(
    ctx: ToolContext, refs: list[CardRef], cards: list[AgentCard], proposal: CalendarProposal
) -> None:
    """Put a calendar button on the last card of its notice, or on a new notice card."""
    shown = [i for i, ref in enumerate(refs) if ref.notice and ref.notice.id == proposal.notice_id]
    if not shown:
        notice = ctx.notices.get_notice(proposal.notice_id)
        if notice is None:  # gone since the tool ran: no button without its notice
            return
        title = ctx.notices.notice_title(notice.id, ctx.lang)
        extras = ctx.notices.notice_extras(notice.id)
        refs.append(CardRef("", "notice", title=title, notice=notice, extras=extras))
        cards.append(_render(ctx, refs[-1]))
        shown = [len(cards) - 1]
    cards[shown[-1]] = cards[shown[-1]].model_copy(update={"calendar_proposal": proposal})


def _summary(ctx: ToolContext, ref: CardRef) -> str:
    """One notice in one line, with its own mark and link: the card has room for one only."""
    notice, lang = ref.notice, ctx.lang
    assert notice is not None
    parts = [_title(notice, ref.title, lang)[0]]
    if ref.eligibility is not None:
        parts.append(STATUS[ref.eligibility.status][lang])
    label = _label(notice)
    link = f"{label.mark} {label.link}" if label.mark else label.link
    return " · ".join([*parts, *_date_lines(notice, ctx.today, lang), link])


class ProductCards:
    """:class:`~app.agent.hooks.CardRenderer` of the product."""

    def render(
        self,
        ctx: ToolContext,
        turn: ToolTurn,
        answer_type: AnswerType,
        risk_hints: Sequence[RiskHint],
    ) -> list[AgentCard]:
        """Tool results in call order, then the fixed safety cards (DT-060-15·20)."""
        refs = [ref for ref in turn.cards if ref.kind not in _SAFETY]
        cards = [_render(ctx, ref) for ref in refs]
        for proposal in turn.calendar_proposals:
            _offer(ctx, refs, cards, proposal)
        asked = [answer_type, *risk_hints, *(ref.kind for ref in turn.cards)]
        return [*cards, *_safety_cards(ctx, asked)]

    def offline(
        self,
        ctx: ToolContext,
        refs: Sequence[CardRef],
        risk_hints: Sequence[RiskHint],
        kept: Sequence[CardRef],
    ) -> list[AgentCard]:
        lines = [_summary(ctx, ref) for ref in refs if ref.notice is not None]
        head = text("offline" if lines else "offline_empty", ctx.lang)
        card = _card(ctx, "offline", [head, *lines], mark=OFFLINE_MARK)
        return [card, *_safety_cards(ctx, [*risk_hints, *(ref.kind for ref in kept)])]
