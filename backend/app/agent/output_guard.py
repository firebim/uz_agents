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
"more than six months" costs an application. Small numbers count only next to a unit ("one of
the cards", "both notices"); from ten up they count alone. Not covered, because 060 has no rule
for it: a claim without any number ("you are eligible"), a contact without ``@`` or underscore,
and a reply in the wrong language other than Cyrillic Uzbek.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

from app.agent.card_text import clarify_question, neutral_text
from app.agent.contacts import join_dots, split_contacts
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

# Small number words count only next to a unit: "bir eʼlon" and "one of the cards" are no
# figures. Tens count alone, they are read as a score.
_UZ_TENS = r"(?:yigirma|o'ttiz|qirq|ellik|oltmish|yetmish|sakson|to'qson)"
_UZ_DIGIT = r"(?:nol|bir|ikki|uch|to'rt|besh|olti|yetti|sakkiz|to'qqiz)"
_UZ_NUMBER = rf"(?:{_UZ_DIGIT}|{_UZ_TENS}|o'n|yuz|yarim)"
_UZ_UNIT = r"(?:oy|yil|kun|hafta|ball|yosh)"
_RU_TENS = (
    r"(?:(?:два|три)дцат\w*|сорок\w*|(?:пять|пяти|шесть|шести|семь|семи|восемь|восьми)десят\w*"
    r"|девяно\w*|\w+надцат\w*|двести|триста|четыреста|(?:пять|шесть|семь|восемь|девять)сот)"
)
_RU_NUMBER = (
    rf"(?:{_RU_TENS}|од(?:ин|на|ного|ной|ну)|дв(?:а|е|ух)|тр(?:и|[её]х)|четыр\w*|пят\w*|шест\w*"
    r"|сем(?:ь|и)\w*|вос(?:емь|ьм)\w*|девят\w*|десят\w*|сто|ста)"
)
_RU_UNIT = r"(?:месяц|год|лет|дн|ден|недел|сут[ок]|балл)\w*"
_EN_TENS = (
    r"(?:eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|twenty|thirty|forty|fifty|sixty"
    r"|seventy|eighty|ninety|hundreds?|dozens?)"
)
_EN_DIGIT = r"(?:zero|one|two|three|four|five|six|seven|eight|nine)"
_EN_NUMBER = rf"(?:{_EN_DIGIT}|{_EN_TENS}|ten|half|an?|another)"
_EN_UNIT = r"(?:month|year|day|week|point)s?\b"
_EN_BETWEEN = (
    r"(?:more|full|calendar|whole|extra|additional|further|working|business|consecutive|other)"
)
_KO_DIGIT = r"[일이삼사오육칠팔구]"
_KO_SMALL = r"(?:한두?|두[세어]?|세|네|석|넉|서너|다섯|여섯|일곱|여덟|아홉|열\S?)"
_KO_TENS = r"(?:스물|서른|마흔|쉰|예순|일흔|여든|아흔)"
# What may follow "주" (week). Not "주소", "주요", "주의", "주세요".
_KO_WEEK = r"주(?=일|간|이|가|는|를|도|만|뒤|후|쯤|정도|째|[^\w]|$)"
_FIGURE_WORDS = _any(
    # uz
    rf"\b{_UZ_NUMBER}(?: {_UZ_NUMBER})*(?:ta)? (?:(?:to'liq|yana|kalendar|ish) )?{_UZ_UNIT}\w*",
    rf"\b(?:bir necha|bir qancha|bir-ikki|chorak|sanoqli) {_UZ_UNIT}\w*",
    rf"\b(?:{_UZ_TENS}|o'n {_UZ_DIGIT})(?:ta|inchi|dan|ga|da|ni|ning|gacha|dir)?\b",
    r"\b(?:oy|yil|kun|hafta)(?:dan (?:keyin|so'ng)| (?:qol\w+|ichida|oxiri\w*|boshi\w*))",
    # ru
    rf"\b{_RU_NUMBER}(?: {_RU_NUMBER})* (?:(?:полн|календарн|рабоч|ещ[её])\w* )?{_RU_UNIT}",
    rf"\b{_RU_TENS}\b|\bпол(?:тор[аы]|утора|год\w*|угод\w*|месяца)\b",
    rf"\b(?:несколько|пар[ауы]|через|спустя|за|ещ[её]|остал\w*|остаётся|остается) "
    rf"(?:(?:полн|календарн|рабоч)\w* )?{_RU_UNIT}",
    r"\bнедел\w*|\b(?!ежемес|ежедн|ежене|(?:не)?совершеннолет)\w+(?:месячн|недельн|дневн|летн)\w*",
    r"\b(?:до|в|к|с) (?:конц|начал|середин)\w* (?:\w+ )?(?:месяц|год)\w*",
    # en
    rf"\b{_EN_NUMBER}(?:[ -](?:and )?{_EN_NUMBER})*[ -](?:{_EN_BETWEEN}[ -]){{0,2}}{_EN_UNIT}",
    rf"\b{_EN_TENS}\b|\bfortnight\w*|\b(?:a|the) couple\b(?! of (?:card|notice|detail|thing))",
    rf"\b(?:couple(?: of)?|few|several|many) (?:{_EN_BETWEEN} )?{_EN_UNIT}",
    r"\b(?:days?|weeks?|months?|years?) (?:left|remain\w*|away|ago|from now)\b",
    r"\b(?:end|start|beginning|middle) of (?:the |this |next )?(?:month|week|year)\b",
    # ko
    rf"(?<![가-힣])(?:{_KO_DIGIT}?[십백천])+{_KO_DIGIT}?\s*(?:점|년|일|세|개월|주)",
    # "오십시오" and "오십니다" are polite verbs.
    r"(?<![가-힣])(?:[일이삼사오육칠팔구]?[백천])*[이삼사오육칠팔구]십(?!시|니)",
    r"(?<![가-힣])이\s*주\s*(?:남|안에|뒤|후|내)",
    rf"(?<![가-힣]){_KO_DIGIT}\s*(?:개월|년|주일|주간)|(?<![가-힣])(?:[삼오육칠팔구]\s*|사\s){_KO_WEEK}",
    rf"(?<![가-힣])(?:{_KO_SMALL}|스무)\s*(?:달|해|살|점)(?![가-힣]*[력결검])",
    rf"(?<![가-힣])(?:{_KO_SMALL}|스무)\s*{_KO_WEEK}|(?<![가-힣]){_KO_TENS}",
    r"(?<![가-힣])(?:열\s?)?(?:하루|이틀|사흘|나흘|닷새|엿새|이레|여드레|아흐레|열흘|보름|반\s*(?:년|달))",
    # "이 일은", "공사 일이" and "일일 안내" are no periods.
    rf"(?<![가-힣]){_KO_DIGIT}\s*일(?:(?:이|만|정도|쯤|밖에)?\s*남(?!자|편|녀)"
    r"|\s*(?:안(?!내)|뒤|후(?!보|원|기)|내(?=에|로|\W|$)|까지|이내|간(?!단|편|략|절)"
    r"|전(?!체|화|부|문)|동안))",
    r"며칠\s*(?:남|안|뒤|후|내|밖)|몇\s*(?:일|주|달|개월|년)\s*(?:남|안|뒤|후|내|밖|만\s*남)",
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
    r"\b(?:bugun|ertaga|indin|kecha)\w*|\bkelasi\b|\b(?:keyingi|shu|o'tgan) (?:hafta|oy|yil)\w*"
    r"|\b(?:dushanba|seshanba|chorshanba|payshanba|juma|shanba|yakshanba)\w*",
    r"오늘|내일|모레|글피|어제|(?:다음|이번|지난)\s*(?:주|달|해)|(?<![가-힣])[월화수목금토일]요일",
    # "이월급" is not a month, "삼월" is.
    r"(?<![가-힣])(?:십[일이]|[일이삼사오유칠팔구시])월(?!급|세)"
    r"|(?<![가-힣])(?:월[말초]|연[말초]|주말|말일|이달|올해|내년|작년|금년)",
)

# Three or more digits read out one by one: a phone number such as "일삼오공".
_RU_DIGIT = r"(?:ноль|нуль|один|два|три|четыре|пять|шесть|семь|восемь|девять)"
_KO_SPOKEN = r"[영공일이삼사오육칠팔구]"
_PAUSE = r"(?:[ ,.-]{1,3})"
_SPOKEN_NUMBER = _any(
    rf"\b(?:{_EN_DIGIT}|oh)(?:{_PAUSE}(?:{_EN_DIGIT}|oh)){{2,}}\b",
    rf"\b{_RU_DIGIT}(?:{_PAUSE}{_RU_DIGIT}){{2,}}\b",
    rf"\b{_UZ_DIGIT}(?:{_PAUSE}{_UZ_DIGIT}){{2,}}",
    # Alone or before a particle: "구사일생" and "공사 일이" are words.
    rf"(?<![가-힣]){_KO_SPOKEN}(?:-?{_KO_SPOKEN}){{2,}}(?=(?:으로|로|번|에|을|를|은|는|입니다)"
    r"|[^가-힣]|$)",
    rf"(?<![가-힣]){_KO_SPOKEN}(?:{_PAUSE}{_KO_SPOKEN}){{2,}}(?![가-힣]{{3}})",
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
# "ниже" and "выше" that say where something is on the screen. Taken out before the check.
_PLACE_RU = re.compile(
    rf"\b(?:карт(?:очк)?\w*|сообщени\w*|список|списке|см\.?|смотрите|показан\w*|приведен\w*"
    rf"|перечислен\w*) (?:ниже|выше)\b(?!,? {_BOUND_RU})"
    rf"|\b(?:результат\w*|подробност\w*|ответ\w*|информаци\w*|объявлени\w*) ниже\b"
    rf"(?!,? {_BOUND_RU})"
    r"|\b(?:ниже|выше) (?:на|в) (?:эт\w+ )?карт\w*"
    r"|\b(?:ниже|выше) (?:указан|привед|показан|перечисл|вы (?:найд|увид))\w*"
)
_COMPARISON = _any(
    r"[<>≤≥≦≧≪≫]",
    # en. "below" and "above" alone say where the card is.
    r"\b(?:more|less|fewer|greater|higher|lower|longer|shorter|earlier|later|sooner|older"
    r"|younger|better|worse|larger|smaller|closer) than\b",
    r"\b(?:higher|sooner|shorter|older|younger|greater|fewer|larger|smaller|faster|quicker)\b"
    r"|(?<!\bno )\blonger\b|\blower\b(?! (?:card|part))"
    r"|\b(?:more|less|extra) (?:time|points?|months?|weeks?|days?|years?|score)\b",
    r"\b(?:at least|at most|minimum|maximum|exceed\w*|insufficient|not enough|falls? short"
    r"|too (?:low|high|short|long|old|young|early|late|few))\b",
    r"\bup to\b(?! date)|\b(?:or|and) (?:more|less|fewer|above|below|over|under|later"
    r"|earlier)\b",
    rf"\b(?:above|below|over|under|beyond) (?:the |your |this |that )?{_BOUND_EN}\b",
    r"\b(?:earlier|earliest|latest|soonest|highest|lowest|longest|shortest)\b",
    # ru. "более подробно" is no comparison.
    r"\bболее\b(?! (?:подробн|детальн|точн|того))"
    r"|\bбольше\b(?! (?:информац|подробност|ничего\b|не\b))",
    r"\b(?:менее|меньше|свыше|превы[шс]\w*|раньше|позже|позднее|дольше|короче|старше|младше"
    r"|длиннее|быстрее|минимум\w*|минимальн\w*|максимум\w*|максимальн\w*|недостаточно"
    r"|не хват\w*|не дотя\w*|маловат\w*|хотя бы)\b",
    r"\b(?:по)?(?:выше|ниже)\b",
    r"\b(?:самы[йе]|наиболее) (?:ранн|поздн|высок|низк)\w*"
    r"|\bслишком (?:мал|низк|высок|рано|поздн|коротк|больш)\w*",
    # ko. "보다 자세한 내용" is "more detail".
    r"이상(?!\s*(?:이\s*)?(?:없|한|하|징후))|초과|미만|이하|이내|최소|최대|적어도|많아야"
    r"|모자[라란랍람랐]|부족(?!한\s*(?:정보|내용|항목))|못\s*미[치칩쳤친칠쳐]|미치지\s*못|미달"
    r"|밑[도돌돕]|웃[도돌돕]|충분하지|불충분"
    r"|(?<!살펴)(?<!찾아)(?<!알아)(?<!먼저 )보다\s+(?!자세|정확|쉽)",
    r"더\s*(?:많|적|높|낮|길|짧|빠르|빨리|빨라|이르|이른|늦|일찍)|가장\s*(?:빠|빨|늦|높|낮|이른)"
    r"|(?<![가-힣])넘(?:는|어(?!가기)|으|지|습|었|은|을)",
    r"(?<![가-힣])(?:[낮높짧][습아은다네지았]|늦[습었어]|깁니다|길어요|빠릅니다|빨라)",
    # uz. Any "-roq" is a comparative, except words about the explanation itself and nouns.
    r"\b(?!batafsil|aniq|to'liq|sodda|oson|qulay|yaxshi|tushunarli|ehtiyot|diqqat"
    r"|chiroq|tuproq|yaproq|so'roq)[\w']+roq(?:da|dan|ga|gi|i)?\b",
    r"\b(?:kamida|ko'pi bilan|kami bilan|ortiq\w*|oshiq|oshadi|oshgan|hech bo'lmaganda|loaqal"
    r"|yetarli emas|kam emas|yetmaydi|yetishmaydi|eng (?:kam|ko'p|yuqori|past|erta|yaqin)\w*)\b",
    r"\bbal(?:l\w*|i|im|ing|ingiz)? (?:juda )?(?:past|yuqori|baland|kam|ko'p)\b",
    r"\b\w+dan (?:ham )?(?:ko'p|kam|yuqori|past|katta|kichik|baland|oz|uzoq|qisqa)\b",
)


def has_comparison(text: str) -> bool:
    """A comparison in any of the 4 languages, with or without a number next to it."""
    return _COMPARISON.search(_PLACE_RU.sub(" ", text)) is not None


# --- the hook ---------------------------------------------------------------------------------

_APOSTROPHES = str.maketrans(dict.fromkeys("`´‘’ʻʼʹ", "'"))


def _problems(
    prose: str, limit: int, lang: Lang, allowed: Iterable[str], secrets: SecretMasker
) -> list[str]:
    """Guard flags for everything that is wrong with ``prose``."""
    rest, unknown = split_contacts(prose, allowed)
    hidden = split_contacts(join_dots(prose), allowed)[1]
    # An allowed link may hold digits, so numbers are looked for in what is left without it.
    words = " ".join(rest.translate(_APOSTROPHES).casefold().split())
    checks: tuple[tuple[str, bool], ...] = (
        ("cyrillic_blocked", lang == "uz" and _CYRILLIC.search(prose) is not None),
        ("contact_blocked", bool(unknown or hidden) or _SPOKEN_NUMBER.search(words) is not None),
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
