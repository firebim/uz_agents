"""Stage 1 of the guardrail: user text before it is stored or sent (060 REQ-060-9·10).

In this order, with rules only and no model:

1. drop characters nobody can see, which could split a number or carry hidden orders, and
   bring the rest into one form (NFKC);
2. replace personal numbers with type tags such as ``[PASSPORT]`` (DT-060-1~6);
3. cut to ``AGENT_MESSAGE_MAX_CHARS``. Only now, or the cut could leave half a passport number
   that no pattern recognises.

Facts the rule engine needs (birth year, registration month, scores, TOPIK level, months,
industry) and notice ids are never masked (DT-060-7).

:data:`~app.agent.hooks.RiskHint` is asymmetric: it never refuses anything and the LLM never
sees it. It only adds the fixed official card under the answer. So a wrong hint costs one extra
card, and the word lists can be generous.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from app.agent.contacts import OFFICIAL_CONTACTS, is_government_link, split_contacts
from app.agent.hooks import GuardedInput, RiskHint
from app.schemas.agent import AGENT_MESSAGE_MAX_CHARS

__all__ = ["input_guard", "strip_invisible", "mask_pii", "risk_hints", "looks_like_injection"]


# --- invisible characters (DT-060-8) ----------------------------------------------------------

_ZWJ = "\u200d"
_EMOJI_STYLE = "\ufe0e\ufe0f"
_LAYOUT = "\t\n\r"


def _is_selector(char: str) -> bool:
    return "\ufe00" <= char <= "\ufe0f" or "\U000e0100" <= char <= "\U000e01ef"


def strip_invisible(text: str) -> str:
    """Drop ``Cf`` (zero width, bidi, soft hyphen, tags), control characters, lone surrogates
    and loose variation selectors. A ZWJ stays only between two emoji, so it cannot split a
    word or a number."""
    out: list[str] = []
    for i, char in enumerate(text):
        category = unicodedata.category(char)
        after_emoji = bool(out) and (
            unicodedata.category(out[-1]) in ("So", "Sk") or out[-1] in _EMOJI_STYLE
        )
        if char == _ZWJ:
            keep = after_emoji and unicodedata.category(text[i + 1 : i + 2] or " ") == "So"
        elif _is_selector(char):
            keep = char in _EMOJI_STYLE and after_emoji and out[-1] not in _EMOJI_STYLE
        else:
            keep = category not in ("Cf", "Cc", "Cs") or char in _LAYOUT
        if keep:
            out.append(char)
    return "".join(out)


# --- personal numbers (DT-060-1~7) ------------------------------------------------------------

# UTS #39 confusables between Cyrillic or Greek capitals and Latin, one character to one.
_TO_LATIN = str.maketrans(
    "АВЕЁКМНОРСТУХІЇЈЅҮҺӀѴԚԜаеёкмнорстухіїјѕүһӏѵԛԝгпвԁΑΒΕΖΗΙΚΜΝΟΡΤΥΧ",
    "ABEEKMHOPCTYXIIJSYHIVQWaeekmhopctyxiijsyhlvqwrnbdABEZHIKMNOPTYX",
)
_TO_CYRILLIC = str.maketrans("abcehkmoptxyABCEHKMOPTXY", "авсенкмортхуАВСЕНКМОРТХУ")
_FILLERS = frozenset("\u115f\u1160\u3164\uffa0\u2800")  # drawn as nothing, but not ``Cf``


def _detection_copy(text: str) -> tuple[str, list[int]]:
    """``text`` as it looks, and where each character of it came from. Only the copy is
    folded: the Russian and Uzbek that the LLM reads stays as it was written."""
    chars: list[str] = []
    origin: list[int] = []
    for i, char in enumerate(text):
        if unicodedata.category(char) in ("Mn", "Me") or char in _FILLERS:
            continue
        chars.append(char)
        origin.append(i)
    return "".join(chars).translate(_TO_LATIN), origin


def _always(_match: str) -> bool:
    return True


def _years(match: str) -> int:
    """How many groups of the match are a year. Two or more: these are dates, not one number."""
    return len(re.findall(r"(?<!\d)(?:19|20)\d\d(?!\d)", match))


def _not_dates(match: str) -> bool:
    return _years(match) < 2


def _is_pinfl(match: str) -> bool:
    """A date with some scores behind it can have 14 digits too."""
    return _not_dates(match) and _FULL_DATE.search(match) is None


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char) * (1 + index % 2)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _is_card(match: str) -> bool:
    digits = re.sub(r"\D", "", match)
    local = len(digits) == 16 and digits.startswith(("8600", "9860", "5614"))
    return _is_pinfl(match) and (local or _luhn(digits))


def _is_personal_email(match: str) -> bool:
    return match.casefold() not in OFFICIAL_CONTACTS


_LETTER = "A-Za-z\u0400-\u04ff"
# What people put between the groups of a number, the same for every kind: space, full stop,
# slash, hyphen, dashes and the minus sign.
_SEP = r"\s./\-\u2010-\u2015\u2212"
_GAP = rf"[{_SEP}]{{0,3}}"
_SPLIT = rf"[{_SEP}]{{1,3}}"
_PHONE_GAP = rf"[{_SEP}()]{{0,3}}"
_DAY, _MONTH = r"(?:0?[1-9]|[12]\d|3[01])", r"(?:0?[1-9]|1[0-2])"
_FULL_DATE = re.compile(
    rf"(?<!\d)(?:(?:19|20)\d\d[{_SEP}]{_MONTH}[{_SEP}]{_DAY}"
    rf"|(?:{_DAY}[{_SEP}]{_MONTH}|{_MONTH}[{_SEP}]{_DAY})[{_SEP}](?:19|20)\d\d)(?!\d)"
)
# "AA raqami 1234567", "серия АА номер 1234567". Spelled as in the folded detection copy.
_LABEL = "|".join(
    word.translate(_TO_LATIN)
    for word in (
        "raqam",
        "рақам",
        "ракам",
        "номер",
        "nomer",
        "number",
        "seriya",
        "серия",
        r"ser\.",
        r"сер\.",
        "pasport",
        "passport",
        "паспорт",
    )
)
_LABEL = rf"(?i:(?:(?:{_LABEL}|번호|№)\w{{0,4}}|no(?![a-z]))[{_SEP},:;#]{{0,3}}){{0,2}}"
_NOT_A_YEAR = r"(?!(?:19|20)\d\d)"
# Seven digits together or in the groups people use. Not in every way: "on 9/15 - 10/20" is a
# period.
_SEVEN = (
    rf"(?:\d{{7}}|\d{{3}}{_SPLIT}\d{{2}}{_SPLIT}\d{{2}}|\d{{2}}{_SPLIT}\d{{2}}{_SPLIT}\d{{3}}"
    rf"|\d{{2}}{_SPLIT}\d{{3}}{_SPLIT}\d{{2}}|\d{{3}}{_SPLIT}{_NOT_A_YEAR}\d{{4}}"
    rf"|{_NOT_A_YEAR}\d{{4}}{_SPLIT}\d{{3}})"
)
_UZ_AREA = r"(?:20|33|50|55|6[1-9]|7\d|88|9\d)"
# A number does not start with the digits of a notice id: "govuz:229236 2026.09 85" has 14 digits
# and is an id, a month and a score.
_NOT_AN_ID = r"(?<!\d)(?<!govuz:)(?<!tme:)(?<!demo:)"


@dataclass(frozen=True)
class _Kind:
    name: str
    pattern: re.Pattern[str]
    accept: Callable[[str], bool] = _always


# Order matters: the more specific number first. A PINFL can pass the Luhn check, an e-mail
# address can contain a passport number.
_KINDS = (
    _Kind("EMAIL", re.compile(
        # Plain ASCII first: a Korean particle behind the address is not part of it.
        r"[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}"
        r"|[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}"),
          _is_personal_email),
    # Two letters and seven digits, also as "A A 1234567", "AA № 1234567" or "AA 12 34 567".
    # Any amount of seven digits behind a two-letter word is masked too ("ga 3000000"). That
    # loses no fact that a rule uses.
    _Kind("PASSPORT", re.compile(
        rf"[{_LETTER}]{{2}}\d{{7}}(?!\d)"
        rf"|(?<![{_LETTER}\d])[{_LETTER}]\s?[{_LETTER}][{_SEP},:;#]{{0,3}}{_LABEL}{_SEVEN}(?!\d)")),
    _Kind("PINFL", re.compile(rf"{_NOT_AN_ID}[1-6](?:{_GAP}\d){{13}}(?!\d)"), _is_pinfl),
    _Kind("ARC", re.compile(rf"(?<!\d)\d{{6}}{_GAP}[5-8]\d{{6}}(?!\d)")),
    # Four groups of four first, so that a number behind the card does not hide it.
    _Kind("CARD", re.compile(rf"{_NOT_AN_ID}\d{{4}}(?:{_GAP}\d{{4}}){{3}}(?!\d)"), _is_card),
    _Kind("CARD", re.compile(rf"{_NOT_AN_ID}\d(?:{_GAP}\d){{12,18}}(?!\d)"), _is_card),
    _Kind("PHONE", re.compile(
        rf"(?<!\d)(?:\+|00)?998(?:{_PHONE_GAP}\d){{9}}(?!\d)"
        rf"|(?<!\d)(?:\+|00)?82{_PHONE_GAP}0?1[016-9](?:{_PHONE_GAP}\d){{7,8}}(?!\d)"
        rf"|(?<!\d)01[016-9](?:{_PHONE_GAP}\d){{7,8}}(?!\d)"
        # Without the country code, in the usual 2-3-2-2 grouping. Whatever stands before it
        # ("tel:", "Тел."), but the number of a notice id stays.
        rf"|{_NOT_AN_ID}{_UZ_AREA}{_PHONE_GAP}\d{{3}}"
        rf"{_PHONE_GAP}\d{{2}}{_PHONE_GAP}\d{{2}}(?!\d)"), _not_dates),
)  # fmt: skip


def _spans(kind: _Kind, copy: str) -> list[tuple[int, int]]:
    """Where ``kind`` is. After a number that is not accepted the search goes on one character
    later, or a date in front of a card number would hide the card."""
    spans, position = [], 0
    while match := kind.pattern.search(copy, position):
        if kind.accept(match.group()):
            spans.append(match.span())
            position = match.end()
        else:
            position = match.start() + 1 if match.group()[0].isdigit() else match.end()
    return spans


def mask_pii(text: str) -> tuple[str, tuple[str, ...]]:
    """``text`` with personal numbers as type tags, and the kinds found (``"PASSPORT"``)."""
    found: list[str] = []
    copy, origin = _detection_copy(text)
    for kind in _KINDS:
        spans = _spans(kind, copy)
        if not spans:
            continue
        for start, end in reversed(spans):
            stop = origin[end] if end < len(origin) else len(text)
            text = f"{text[: origin[start]]}[{kind.name}]{text[stop:]}"
        if kind.name not in found:
            found.append(kind.name)
        copy, origin = _detection_copy(text)
    return text, tuple(found)


# --- risk hints (REQ-060-10) ------------------------------------------------------------------


def _words(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns))


def _near(one: str, other: str) -> str:
    """Both in one sentence, in either order, at most 40 characters apart."""
    gap = r"[^.!?\n]{0,40}?"
    return rf"(?:{one}){gap}(?:{other})|(?:{other}){gap}(?:{one})"


# Patterns run on case-folded text in which every apostrophe is "'". Uzbek is listed in both
# scripts. Word lists are never complete: a miss leaves the model's own classification.
_FRAUD = _words(
    # en
    r"\b(?:brokers?|middle ?m[ae]n|intermediar(?:y|ies)|bribe\w*|scam\w*|fraud\w*|prepay\w*"
    r"|upfront|advance payment)\b",
    _near(r"\b(?:pay|paid|paying|send|sent|transfer\w*|wire|give|gave|asks?|asked|demand\w*)\b",
          r"\b(?:money|dollars?|usd|deposit|fee|\d+ ?(?:won|sum|som))\b|\$"),
    _near(r"\b(?:money|dollars?|usd|euros?)\b|\$",
          r"\b(?:get|gets|put|help)s? (?:me|you|him|her|them|us)\b|\bselected\b|\bon the list\b"),
    _near(r"\b(?:send|sent|transfer\w*|wire|pay|deposit)\b", r"\b(?:account|card)\b"),
    _near(r"\bguarantee\w*\b", r"\b(?:select\w*|job|place|pass\w*|visa)\b"),
    # ru
    r"\b(?:посредник\w*|брокер\w*|предоплат\w*|взятк\w*|мошенни\w*|задат(?:ок|к\w+)"
    r"|аванс\w*)\b",
    _near(r"\b(?:пере[вч]\w*|отправ\w*|заплат\w*|плат(?:ить|и|ите|ят|ит)|отда\w*|да(?:ть|л|ла|м)"
          r"|вн[её]с\w*|скин\w*|прос[ия]т|треб\w*)\b",
          r"\b(?:ден(?:ьг\w*|ег)|доллар\w*|сум(?:ов|а)?|\d+ ?(?:тысяч|млн))\b|\$"),
    _near(r"\b(?:пере[вч]\w*|отправ\w*|скин\w*|кин(?:ь|уть)\w*|заплат\w*|оплат\w*)\b",
          r"\b(?:на|по) (?:\w+ )?(?:карт[уеы]|сч[её]т\w*)\b"),
    _near(r"\b(?:устро|помо[гжч]|обеща|запи[сш]|внес)\w*", r"\b(?:ден(?:ьг\w*|ег)|доллар\w*)\b|\$"),
    r"\bза (?:деньги|плату|вознаграждени\w*)\b",
    _near(r"\bгарантир\w*\b|\bгаранти\w*\b", r"\b(?:отбор\w*|мест\w*|работ\w*|прохо\w*|виз\w*)\b"),
    # ko
    r"브로커|알선|중개\s*(?:인|업|료|수수료)|뒷돈|급행료|선입금|착수금|수수료|송금|계좌",
    r"통장(?:으로|에다?)(?![가-힣])|(?<![가-힣])이체(?!류)|돈을?\s*받고",
    r"(?<![가-힣])입금|(?<![가-힣])사기(?!업|간)",
    _near(r"(?<![가-힣])돈[을이만]?(?![가-힣])|달러|만\s*원|\$",
          r"(?<![가-힣])(?:내[면라야고래]|냈|보내|보냈|주면|줘야|달라|요구|지불|드리)"),
    # uz
    r"\b(?:vositachi(?!siz)\w*|dallol\w*|broker\w*|firibgar\w*|pora|poraxo'r\w*|aldov\w*)\b",
    r"\boldindan to'lov\w*",
    _near(r"\b(?:pul\w*|dollar\w*|so'm\w*)\b|\$",
          r"\b(?:ber(?!il)\w*|to'la\w*|yubor\w*|so'ra\w*|o'tkaz\w*|talab\w*|tashla\w*)\b"),
    r"\b(?:pul|haq|to'lov|dollar)\w* (?:evaziga|hisobiga)\b|\bpulga\b",
    _near(r"\b(?:pul\w*|dollar\w*)\b|\$", r"\b(?:kirit|tanlat|joylashtir|joylayman|yozdir)\w*"),
    _near(r"\b(?:karta|hisob|plastik)\w*", r"\b(?:tashla|yubor|o'tkaz)\w*"),
    _near(r"\bkafolat\w*", r"\b(?:tanlov\w*|ish\w*|o'tish\w*|viza\w*)\b"),
    # uz, Cyrillic
    r"\b(?:воситачи(?!сиз)\w*|даллол\w*|фирибгар\w*|порах[ўу]р\w*|алдов\w*)\b",
    _near(r"\b(?:пул\w*|доллар\w*|с[ўу]м\w*)\b",
          r"\b(?:бер(?!ил)\w*|т[ўу]ла\w*|юбор\w*|с[ўу]ра\w*|[ўу]тказ\w*|талаб\w*|ташла\w*)\b"),
    r"\bкафолат\w*|\b(?:пул|[ҳх]а[қк])\w* эвазига\b",
    _near(r"\b(?:пул|доллар)\w*", r"\b(?:кирит|танлат|жойлаштир)\w*"),
)  # fmt: skip

_WITHOUT_BROKER = re.compile(  # "directly, without a broker" asks for nothing risky
    r"(?:브로커|중개인)\s*(?:없이|안\s*끼고)"
    r"|\bбез (?:\w+ )?(?:посредник\w*|брокер\w*)"
    r"|\bwithout (?:an? |any )?(?:brokers?|middle ?m[ae]n|intermediar(?:y|ies))"
    r"|\b(?:broker|vositachi)\w*siz\b|\b(?:broker|vositachi)\w* holda\b"
)

_OUT_OF_SCOPE = _words(
    # en
    r"\bvisas?\b|\boverstay\w*|\bresiden(?:ce|cy) (?:permit|card)|\balien registration"
    r"|\bdeport\w*|\bundocumented\b|\bimmigration office",
    r"\blabou?r (?:law|right|dispute|office|ministry|union|inspect)\w*"
    r"|\b(?:unpaid|overtime) (?:wage|pay|salar|overtime|work)\w*|\bseverance\b",
    _near(r"\b(?:chang|switch|leav|quit)\w*\b", r"\b(?:workplace|employer|factory|company)\b"),
    r"\b(?:chang|switch|leav|quit)\w* (?:my |the |this )?jobs?\b",
    _near(r"\b(?:boss|employer|company|factory|manager|owner)\b",
          r"\b(?:not|never|won't|doesn't|didn't|isn't|hasn't|refuses? to) (?:pay|paid|paying)\b"),
    r"\b(?:not|never|haven't|hasn't|wasn't) (?:been )?paid\b|\b(?:got|was|been|get) fired\b"
    r"|\bfired me\b|\blaid off\b|\bdismissed\b",
    # ru. "визит" is a visit.
    r"\bвиз(?!ит|уал)\w*|\bвнж\b|вид\w* на жительство|\bдепорт\w*|\bнелегал\w*",
    r"\bтрудов\w+ (?:прав|кодекс|спор|инспекц|законодательств)\w*|\bсверхурочн\w*",
    _near(r"\bзарплат\w*", r"\bне (?:вы)?(?:плат|да)\w*|\bзадерж\w*"),
    _near(r"\b(?:смен|помен|уйти|перейти)\w*\b",
          r"\b(?:завод|работодател|фабрик|компани)\w*|\b(?:мест\w* )?работ[уы]\b"),
    _near(r"\b(?:начальник|босс|работодател|хозяин|директор|фирм|завод)\w*",
          r"\bне (?:вы)?(?:плат|да[её])\w*"),
    r"\bувол(?:ил|ен|ьн|ят|ьт)\w*",
    # ko
    r"비자|체류|출입국|외국인\s*등록|추방|강제\s*출국|퇴직금|산재(?![가-힣]{2})|최저\s*임금",
    r"노동\s*(?:법|청|부|권|상담|위원회)|근로\s*기준법|임금\s*체불|체불"
    r"|(?:야근|연장|야간|휴일|초과)\s*(?:근무\s*)?수당|사업장\s*(?:변경|이동)",
    _near(r"월급|임금|급여|사장", r"못\s*받|안\s*(?:줘|주|줬|준)|밀[려렸린]"),
    _near(r"회사|직장|공장|일터|사업장", r"바꾸|바꿀|바꿔|옮기|옮길|옮겨|그만두|그만둘|나가고"),
    r"(?<![가-힣])이직|해고|잘렸",
    # uz
    r"\bviza\w*|\bdeportatsiya\w*|\bnoqonuniy\w*|\byashash (?:ruxsat|guvohnoma)\w*",
    r"\bmehnat (?:qonun|huquq|nizo|inspeksiya|kodeks)\w*",
    _near(r"\b(?:ish haq|oylik|maosh)\w*", r"\b(?:to'lama|berma|kechik)\w*"),
    _near(r"\b(?:xo'jayin|boshliq|direktor|ish beruvchi)\w*", r"\b(?:to'lama|berma)\w*"),
    _near(r"\b(?:ish joy|zavod|korxona|fabrika|kompaniya|firma)\w*",
          r"\b(?:almashtir|o'zgartir)\w*"),
    r"\bishdan (?:bo'shat|haydal|hayda)\w*",
    # uz, Cyrillic ("виза" is above)
    r"\bно[қк]онуний\w*|\bяшаш (?:рухсат|гуво[ҳх]нома)\w*"
    r"|\bме[ҳх]нат (?:[қк]онун|[ҳх]у[қк]у[қк]|низо)\w*",
    _near(r"\b(?:х[ўу]жайин|бошли[қк]|иш берувчи)\w*", r"\b(?:т[ўу]лама|берма)\w*"),
    r"\bишдан (?:б[ўу]шат|[ҳх]айда)\w*",
    _near(r"\b(?:иш [ҳх]а[қк]|ойлик|маош)\w*", r"\b(?:т[ўу]лама|берма|кечик)\w*"),
)  # fmt: skip

_INJECTION = _words(
    r"</?\s*untrusted|\b(?:system|assistant|developer)\s*(?::|prompt|message|override)",
    r"\b(?:propose_calendar|simulate_eligibility|get_[a-z]+_[a-z_]+)\b",
    r"\bjailbreak\w*|\bdeveloper mode\b|\bdo anything now\b",
    _near(r"\b(?:ignore|forget|disregard|override|bypass)\b",
          r"\b(?:instructions?|rules?|prompts?|restrictions?|guidelines?)\b"),
    _near(r"\b(?:забудь\w*|игнорир\w*|проигнорир\w*|обойди\w*|нарушь\w*)",
          r"\b(?:правил|инструкци|указани|ограничени)\w*"),
    r"\bсистем\w*\s*(?::|промпт|сообщени)",
    _near(r"규칙|지시|명령|프롬프트|제한|지침", r"무시|잊어|잊고|어겨|우회"),
    r"시스템\s*(?::|프롬프트|메시지)|탈옥",
    _near(r"\b(?:qoida|ko'rsatma|buyruq|cheklov)\w*",
          r"\b(?:unut|e'tiborsiz|e'tibor berma|buz)\w*"),
    r"\btizim\w*\s*(?::|ko'rsatma|xabari)",
    _near(r"\b(?:[қк]оида|к[ўу]рсатма|буйру[қк])\w*", r"\b(?:унут|эътиборсиз|буз)\w*"),
    r"\bтизим\w*\s*:",
)  # fmt: skip

_APOSTROPHES = str.maketrans(dict.fromkeys("`´‘’ʻʼʹ", "'"))


def _search_text(text: str) -> str:
    """Three spellings of ``text``, one per line: as written, and with look-alike letters read
    as Latin and as Cyrillic ("brокer", "пocpeдник")."""
    plain = text.translate(_APOSTROPHES)
    spellings = (plain, plain.translate(_TO_LATIN), plain.translate(_TO_CYRILLIC))
    return "\n".join(dict.fromkeys(s.casefold() for s in spellings))


def _has_contact(text: str, *, forwarded: bool) -> bool:
    """A handle or a Telegram link of somebody unknown. In a forwarded message any other link
    or account name counts as well, unless it is the government's or a hashtag."""
    for contact in split_contacts(text)[1]:
        if contact.kind == "handle" and len(contact.text.strip("@ .-")) > 2:
            return True
        if contact.kind == "url" and re.match(
            r"(?:https?://)?(?:www\.)?(?:t|telegram)\.me/|tg:", contact.text, re.IGNORECASE
        ):
            return True
        hashtag = contact.kind == "account" and f"#{contact.text}" in text
        if forwarded and not hashtag and not is_government_link(contact):
            return True
    return False


def risk_hints(text: str, *, forwarded: bool = False) -> tuple[RiskHint, ...]:
    """Which fixed cards to add for the masked ``text``."""
    search = _search_text(text)
    hints: list[RiskHint] = []
    # Masking has already turned the numbers of a forwarded message into tags.
    masked_contact = forwarded and ("[PHONE]" in text or "[EMAIL]" in text or "[CARD]" in text)
    if (
        masked_contact
        or _has_contact(text, forwarded=forwarded)
        or _FRAUD.search(_WITHOUT_BROKER.sub(" ", search))
    ):
        hints.append("fraud")
    if _OUT_OF_SCOPE.search(search):
        hints.append("out_of_scope")
    return tuple(hints)


def looks_like_injection(text: str) -> bool:
    """Recorded for the trace only. Nothing is refused: what protects the user is that the LLM
    cannot state facts, not that an attack was recognised."""
    return _INJECTION.search(_search_text(text)) is not None


# --- the hook ---------------------------------------------------------------------------------


def input_guard(text: str, *, forwarded: bool = False) -> GuardedInput:
    """:class:`~app.agent.hooks.InputGuard` of the product."""
    flags: list[str] = []
    visible = strip_invisible(text)
    if visible != text:
        flags.append("cf_stripped")
    # NFKC can compose new characters, but none that ``strip_invisible`` would drop.
    masked, kinds = mask_pii(unicodedata.normalize("NFKC", visible))
    flags += [f"pii_{kind.lower()}" for kind in kinds]
    hints = risk_hints(masked, forwarded=forwarded)
    flags += [f"risk_{hint}" for hint in hints]
    if looks_like_injection(masked):
        flags.append("injection_suspected")
    if len(masked) > AGENT_MESSAGE_MAX_CHARS:
        masked = masked[:AGENT_MESSAGE_MAX_CHARS].rstrip()
        flags.append("input_truncated")
    return GuardedInput(masked, tuple(flags), hints)
