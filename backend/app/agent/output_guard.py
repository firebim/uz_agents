"""Stage 3 of the guardrail: the LLM's prose before the user sees it (060 REQ-060-13).

The cards are written by code and already rendered when this runs. Whatever is decided here,
they stay: a blocked ``commentary`` is replaced by a fixed sentence of ``card_text.py`` and the
user still gets every verified fact (DT-060-13~19).

=========================  =====  ==========================================================
``answer_type``            max    when the prose fails a check
=========================  =====  ==========================================================
eligibility/compare/       200    neutral sentence that points to the cards (DT-060-13)
what_if
clarify                    160    question made from ``asked_slots`` (DT-060-14)
fraud/out_of_scope         0      always empty, the fixed card answers alone (DT-060-15)
general                    300    neutral sentence (DT-060-16)
=========================  =====  ==========================================================

The word lists look for numbers, dates and comparisons in all 4 languages whatever language was
asked for. They are strict: a harmless sentence that is blocked costs some warmth, a wrong
"more than six months" costs an application. Not covered, because 060 has no rule for it: a
claim without any number ("you are eligible"), a contact without ``@`` or underscore, and a
reply in the wrong language other than Cyrillic Uzbek.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from app.agent.card_text import clarify_question, neutral_text
from app.agent.contacts import split_contacts
from app.agent.hooks import GuardedAnswer, OutputGuard
from app.agent.input_guard import mask_pii, strip_invisible
from app.core.logging import SecretMasker
from app.schemas.agent import AgentCard, AgentCommentary, AnswerType
from app.schemas.common import Lang

__all__ = [
    "MAX_COMMENTARY",
    "VERDICT_TOOLS",
    "has_figure",
    "has_comparison",
    "make_output_guard",
    "output_guard",
]

MAX_COMMENTARY: dict[AnswerType, int] = {
    "eligibility": 200,
    "compare": 200,
    "what_if": 200,
    "clarify": 160,
    "fraud": 0,
    "out_of_scope": 0,
    "general": 300,
}
"""Characters of ``commentary`` per ``answer_type`` (060 §2.2)."""

VERDICT_TOOLS = frozenset({"simulate_eligibility", "get_my_opportunities"})
"""An ``eligibility`` answer needs a result of one of these (DT-060-17)."""

_CYRILLIC = re.compile("[Ѐ-ԯᲀ-᲏ⷠ-ⷿꙀ-ꚟ]")


def _any(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns))


# --- numbers and dates ------------------------------------------------------------------------

# Number words count only next to a unit: "bir eʼlon" and "one of the cards" are not figures.
_UZ_NUMBER = (
    r"(?:bir|ikki|uch|to'rt|besh|olti|yetti|sakkiz|to'qqiz|o'n|yigirma|o'ttiz|qirq|ellik"
    r"|oltmish|yetmish|sakson|to'qson|yuz|yarim)"
)
_RU_NUMBER = (
    r"(?:од(?:ин|на|ного|ной)|дв(?:а|е|ух)|тр(?:и|[её]х)|четыр\w*|пят\w*|шест\w*|сем(?:ь|и)\w*"
    r"|вос(?:емь|ьм)\w*|девят\w*|десят\w*|\w+надцат\w*|двадцат\w*|тридцат\w*|сорок\w*|сто|ста)"
)
_EN_NUMBER = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty"
    r"|forty|fifty|sixty|seventy|eighty|ninety|hundred|half a|an?)"
)
_FIGURE_WORDS = _any(
    rf"\b{_UZ_NUMBER}(?: {_UZ_NUMBER})*(?:ta)? (?:oy|yil|kun|hafta|ball|yosh)\w*",
    rf"\b{_RU_NUMBER}(?: {_RU_NUMBER})* (?:месяц|год|лет|дн|ден|недел|балл)\w*|\bполгода\b",
    rf"\b{_EN_NUMBER}(?:[ -]{_EN_NUMBER})*[ -](?:month|year|day|week|point)s?\b",
    r"(?<![가-힣])(?:[일이삼사오육칠팔구]?[십백])+[일이삼사오육칠팔구]?\s*(?:점|년|일|세|개월|주)",
    r"(?<![가-힣])[일이삼사오육칠팔구]\s*개월",
    r"(?<![가-힣])(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열\S?|스무|스물)\s*(?:달|해|살|주일)"
    r"(?![가-힣]*[력결])",
)
_DATE_WORDS = _any(
    r"\b(?:january|february|march|april|june|july|august|september|october|november|december)\b"
    r"|\b(?:in|on|by|until|since|before|after|of|from|early|late|mid) may\b",
    r"\b(?:today|tomorrow|yesterday|tonight|(?:next|this|last) (?:week|month|year)"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b",
    r"\b(?:январ|феврал|апрел|июн|июл|август|сентябр|октябр|ноябр|декабр)\w*"
    r"|\bмарт(?:а|е|у|ом)?\b|\bма(?:й|я|е|ю)\b",
    r"\b(?:сегодня|завтра|послезавтра|вчера)\b"
    r"|\b(?:следующ|эт|прошл)\w* (?:недел|месяц|год)\w*"
    r"|\b(?:понедельник|вторник|сред[ауы]|четверг|пятниц|суббот|воскресень)\w*",
    r"\b(?:yanvar|fevral|aprel|iyun|iyul|avgust|sent[y]?abr|okt[y]?abr|noyabr|dekabr)\w*"
    r"|\bmart(?:da|gacha|dan|ning|ga)?\b|\bmay(?:da|gacha|dan|ga)\b|\bmay oy\w*",
    r"\b(?:bugun|ertaga|indinga|kecha)\w*|\b(?:keyingi|shu|o'tgan) (?:hafta|oy|yil)\w*"
    r"|\b(?:dushanba|seshanba|chorshanba|payshanba|juma|shanba|yakshanba)\w*",
    r"오늘|내일|모레|어제|(?:다음|이번|지난)\s*(?:주|달|해)|(?<![가-힣])[월화수목금토일]요일",
)


def has_figure(text: str) -> bool:
    """A digit of any script, a number word with a unit, or a date word."""
    if any(unicodedata.category(c) in ("Nd", "Nl", "No") for c in text):
        return True
    return _FIGURE_WORDS.search(text) is not None or _DATE_WORDS.search(text) is not None


# --- comparisons ------------------------------------------------------------------------------

_BOUND_RU = (
    r"(?:чем|порог|миним|максим|треб|нужн|необходим|норм|балл|срок|установлен|проходн|указанн)"
)
_BOUND_EN = r"(?:minimum|maximum|threshold|limit|requirement|required|cut-?off|score|bound)"
_COMPARISON = _any(
    r"[<>≤≥≦≧≪≫]",
    # en. "below" and "above" alone say where the card is.
    r"\b(?:more|less|fewer|greater|higher|lower|longer|shorter|earlier|later|sooner|older"
    r"|younger|better|worse|larger|smaller) than\b",
    r"\b(?:at least|at most|minimum|maximum|exceed\w*|not enough|too (?:low|short|old|young))\b",
    r"\bup to\b(?! date)|\b(?:or|and) (?:more|less|fewer|above|below|over|under|older|younger"
    r"|higher|lower|later|earlier)\b",
    rf"\b(?:above|below|over|under|beyond) (?:the |your |this |that )?{_BOUND_EN}\b",
    r"\b(?:earlier|earliest|latest|soonest|highest|lowest|longest|shortest)\b",
    # ru. "более подробно" and "ниже на карточке" are no comparisons.
    r"\bболее\b(?! (?:подробн|детальн|точн|того))|\bбольше\b(?! (?:информац|подробност|не\b))",
    r"\b(?:менее|меньше|свыше|превы[шс]\w*|раньше|позже|позднее|дольше|короче|старше|младше"
    r"|минимум\w*|минимальн\w*|максимум\w*|максимальн\w*|не хватает|недостаточно)\b",
    rf"\b(?:ниже|выше) {_BOUND_RU}\w*|\bне (?:ниже|выше)\b",
    r"\b(?:самы[йе]|наиболее) (?:ранн|поздн|высок|низк)\w*",
    # ko. "보다 자세한 내용" is "more detail".
    r"이상(?!\s*(?:이\s*)?(?:없|한|하|징후))|초과|미만|이하|이내|최소|최대|적어도|많아야|모자라"
    r"|부족|(?<!살펴)(?<!찾아)(?<!알아)(?<!먼저 )보다\s+(?!자세|정확|쉽)",
    r"더\s*(?:많|적|높|낮|길|짧|빠르|빨리|빨라|이르|이른|늦|일찍)|가장\s*(?:빠|빨|늦|높|낮|이른)"
    r"|(?<![가-힣])넘(?:는|어|으|지|습|었|은|을)",
    # uz
    r"\b(?:kamida|ko'pi bilan|kami bilan|ko'proq|kamroq|ortiq\w*|oshiq|oshadi|oshgan"
    r"|yuqoriroq\w*|pastroq\w*|kattaroq|kichikroq|uzoqroq|qisqaroq|oldinroq|avvalroq|ertaroq"
    r"|yetarli emas|yetmaydi|yetishmaydi|eng (?:kam|ko'p|yuqori|past|erta|yaqin)\w*)\b",
    r"\b\w+dan (?:ham )?(?:ko'p|kam|yuqori|past|katta|kichik|baland|oz|uzoq|qisqa)(?:roq)?\b",
)


def has_comparison(text: str) -> bool:
    """A comparison in any of the 4 languages, with or without a number next to it."""
    return _COMPARISON.search(text) is not None


# --- the hook ---------------------------------------------------------------------------------

_APOSTROPHES = str.maketrans(dict.fromkeys("`´‘’ʻʼʹ", "'"))


def _problems(
    prose: str, limit: int, lang: Lang, allowed: Iterable[str], secrets: SecretMasker
) -> list[str]:
    """Guard flags for everything that is wrong with ``prose``."""
    rest, unknown = split_contacts(prose, allowed)
    # An allowed link may hold digits, so numbers are looked for in what is left without it.
    words = " ".join(rest.translate(_APOSTROPHES).casefold().split())
    checks: tuple[tuple[str, bool], ...] = (
        ("cyrillic_blocked", lang == "uz" and _CYRILLIC.search(prose) is not None),
        ("contact_blocked", bool(unknown)),
        ("pii_output_blocked", bool(mask_pii(prose)[1])),
        ("secret_blocked", secrets.mask(prose) != prose),
        ("figure_blocked", has_figure(words)),
        ("comparison_blocked", has_comparison(words)),
        ("too_long", len(prose) > limit),
    )
    return [flag for flag, failed in checks if failed]


def make_output_guard(secrets: Iterable[str] = ()) -> OutputGuard:
    """The guard of the product. ``secrets`` are the server's own (§3.5 of 000): a reply that
    contains one is blocked like any other."""
    masker = SecretMasker(secrets)

    def guard(
        answer: AgentCommentary,
        *,
        lang: Lang,
        worked: frozenset[str],
        cards: Sequence[AgentCard],
    ) -> GuardedAnswer:
        kind = answer.answer_type
        # What is checked is what is shown, so both are the cleaned text.
        visible = strip_invisible(answer.commentary)
        prose = unicodedata.normalize("NFKC", visible).strip()
        if kind in ("fraud", "out_of_scope"):  # DT-060-15
            return GuardedAnswer(kind, "", (), ("commentary_dropped",) if prose else ())
        if kind == "eligibility" and not worked & VERDICT_TOOLS:  # DT-060-17
            return GuardedAnswer("clarify", clarify_question((), lang), (), ("ungrounded_answer",))
        slots = tuple(dict.fromkeys(answer.asked_slots)) if kind == "clarify" else ()
        allowed = [card.source_url for card in cards if card.source_url]
        flags = _problems(prose, MAX_COMMENTARY[kind], lang, allowed, masker)
        # NFKC turns the Roman numeral U+2165 into the letters "VI".
        if "figure_blocked" not in flags and any(unicodedata.category(c) == "Nl" for c in visible):
            flags.append("figure_blocked")
        if flags or not prose:
            if kind == "clarify":
                prose = clarify_question(slots, lang)  # DT-060-14
            else:
                prose = neutral_text(lang, has_cards=bool(cards))  # DT-060-13·16
        return GuardedAnswer(kind, prose, slots, tuple(flags))

    return guard


output_guard = make_output_guard()
"""Without server secrets: for tests and the eval harness, which has none."""
