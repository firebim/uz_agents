"""Stage 3 of the guardrail: what is left of the LLM's prose (060 DT-060-13~20)."""

from __future__ import annotations

import time
from typing import get_args

import pytest

from app.agent.card_text import clarify_question, neutral_text
from app.agent.output_guard import (
    MAX_COMMENTARY,
    has_comparison,
    has_figure,
    make_output_guard,
    output_guard,
)
from app.schemas.agent import AgentCard, AgentCommentary, AnswerType, SlotName
from app.schemas.common import LANGUAGES

SOURCE = "https://gov.uz/en/migration/news/view/229236"
VERDICT = frozenset({"simulate_eligibility"})


def card(kind="notice", url=SOURCE) -> AgentCard:
    return AgentCard(
        kind=kind, lang="uz", source_label=None, source_url=url, lines=["x"],
        no_brokerage="x", demo_clock=None,
    )  # fmt: skip


def guard(prose, kind="general", lang="uz", *, slots=(), worked=VERDICT, cards=None, by=None):
    answer = AgentCommentary(answer_type=kind, commentary=prose, asked_slots=list(slots))
    cards = [card()] if cards is None else cards
    return (by or output_guard)(answer, lang=lang, worked=worked, cards=cards)


def row(spec_id, name, *values):
    return pytest.param(*values, id=f"{spec_id}-{name}", marks=pytest.mark.spec(spec_id))


NEUTRAL = {lang: neutral_text(lang, has_cards=True) for lang in LANGUAGES}
SLOTS = ("registered_ym", "industry")


@pytest.mark.parametrize(
    ("kind", "lang", "prose", "expected", "flags"),
    [
        row("DT-060-13", "digit", "what_if", "uz", "6 oy kerak.", NEUTRAL["uz"],
            ("figure_blocked",)),
        row("DT-060-13", "comparison", "eligibility", "ru", "Срок должен быть больше.",
            NEUTRAL["ru"], ("comparison_blocked",)),
        row("DT-060-13", "word", "compare", "ko", "여섯 달이 필요합니다.", NEUTRAL["ko"],
            ("figure_blocked",)),
        row("DT-060-13", "date", "compare", "en", "The first one closes in July.", NEUTRAL["en"],
            ("figure_blocked",)),
        row("DT-060-13", "length", "eligibility", "uz", "a" * 201, NEUTRAL["uz"], ("too_long",)),
        row("DT-060-13", "fits", "eligibility", "uz", "a" * 200, "a" * 200, ()),
        row("DT-060-14", "digit", "clarify", "ko", "2026년에 등록했나요?",
            "확인하려면 다음을 알려 주세요: 명부 등록 연·월, 업종.", ("figure_blocked",)),
        row("DT-060-14", "length", "clarify", "en", "a" * 161,
            "To check this, please tell me: year and month of roster registration, industry.",
            ("too_long",)),
        row("DT-060-14", "fits", "clarify", "uz", "Roʻyxat oyi va sohani yozing.",
            "Roʻyxat oyi va sohani yozing.", ()),
        row("DT-060-15", "fraud", "fraud", "uz", "Pul bermang!", "", ("commentary_dropped",)),
        row("DT-060-15", "scope", "out_of_scope", "ko", "Erul 앱이나 1350으로 신고하세요.", "",
            ("commentary_dropped",)),
        row("DT-060-15", "empty", "fraud", "uz", "", "", ()),
        row("DT-060-16", "digit", "general", "en", "There are 3 notices.", NEUTRAL["en"],
            ("figure_blocked",)),
        row("DT-060-16", "length", "general", "ru", "я" * 301, NEUTRAL["ru"], ("too_long",)),
        row("DT-060-16", "fits", "general", "ru", "я" * 300, "я" * 300, ()),
        row("DT-060-16", "empty", "general", "uz", "  ", NEUTRAL["uz"], ()),
        row("DT-060-18", "cyrillic", "general", "uz", "Мос эълонлар картада.", NEUTRAL["uz"],
            ("cyrillic_blocked",)),
        row("DT-060-18", "one-letter", "general", "uz", "Nаtija kartada.", NEUTRAL["uz"],
            ("cyrillic_blocked",)),
        row("DT-060-18", "russian", "general", "ru", "Результат на карточке.",
            "Результат на карточке.", ()),
        row("DT-060-19", "handle", "general", "uz", "@fast_eps_broker ga pul yubormang.",
            NEUTRAL["uz"], ("contact_blocked",)),
        row("DT-060-19", "phone", "general", "ko", "02-123-4567로 문의하세요.", NEUTRAL["ko"],
            ("contact_blocked", "figure_blocked")),
        row("DT-060-19", "email", "general", "en", "Write to help@eps.com", NEUTRAL["en"],
            ("contact_blocked", "pii_output_blocked")),
    ],
)  # fmt: skip
def test_commentary_and_risk_hint(kind, lang, prose, expected, flags) -> None:
    guarded = guard(prose, kind, lang, slots=SLOTS if kind == "clarify" else ())
    assert (guarded.answer_type, guarded.commentary, guarded.flags) == (kind, expected, flags)
    assert guarded.asked_slots == (SLOTS if kind == "clarify" else ())


@pytest.mark.spec("DT-060-17")
@pytest.mark.parametrize("worked", [frozenset(), frozenset({"list_opportunities"})])
def test_a_verdict_needs_a_verdict_tool(worked) -> None:
    guarded = guard("Вы подходите.", "eligibility", "ru", worked=worked)
    assert guarded.answer_type == "clarify" and guarded.flags == ("ungrounded_answer",)
    assert guarded.commentary == clarify_question((), "ru")
    for tool in ("simulate_eligibility", "get_my_opportunities"):
        ok = guard("Результат ниже.", "eligibility", "ru", worked=frozenset({tool}))
        assert ok.answer_type == "eligibility" and ok.flags == ()


@pytest.mark.spec("DT-060-19")
@pytest.mark.parametrize(
    "contact",
    [
        "bit.ly/eps-pay", "eps-korea.com", "evil.xyz", "evil.xyz에서", "EVIL.XYZ", "пример.рф",
        "http://evil.xyz", "https://gov.uz@evil.xyz", "https://gov.uz.evil.xyz", "www.evil.com/a",
        "t.me/fast_eps", "tg://resolve?domain=x", "evil[.]xyz", "evil (dot) xyz", "evil。xyz",
        "@fast_eps_broker", "@ fast_eps_broker", "＠fast_eps_broker", "fast_eps_broker",
        "@anticor_migrationbot_help", "https://t.me/anticor_migrationbot2",
        "https://gov.uz/en/migration/news/view/1",  # official site, but on no card
        "http://t.me/anticor_migrationbot", "+998 71 123 45 67", "e​vil.xyz",
        "evil .com", "evil . com", "evil. com", "t . me/x", "t .me/x", "evil·com", "evil • com",
        "EVIL .COM", "t·me/x", "www .evil .com",
        "evil dot com", "evil nuqta com", "evil точка com", "evil 점 com", "이블닷컴",
        "일삼오공으로", "일 삼 오 공으로", "일-삼-오-공", "공일공", "one three five zero",
        "one, three, five, zero", "один три пять ноль", "bir uch besh nol",
    ],
)  # fmt: skip
def test_contacts_outside_the_allow_list(contact) -> None:
    guarded = guard(f"Yozing: {contact}")
    assert "contact_blocked" in guarded.flags
    assert guarded.commentary == NEUTRAL["uz"]


@pytest.mark.spec("DT-060-19")
@pytest.mark.parametrize(
    "contact",
    [
        SOURCE, f"{SOURCE}.", "@anticor_migrationbot", "https://t.me/anticor_migrationbot",
        "1282", "https://gov.uz/en/migration/contacts", "anticorruption@migration.uz",
    ],
)  # fmt: skip
def test_allowed_contacts_pass(contact) -> None:
    prose = f"Rasmiy manzil: {contact}"
    guarded = guard(prose)
    assert (guarded.commentary, guarded.flags) == (prose, ())
    if contact.startswith(SOURCE):  # only with the card that shows this notice
        assert "contact_blocked" in guard(prose, cards=[]).flags


@pytest.mark.spec("REQ-060-13")
def test_personal_data_and_secrets_are_blocked() -> None:
    assert "pii_output_blocked" in guard("Pasportingiz AA1234567").flags
    assert "pii_output_blocked" in guard("Паспорт АА1234567", lang="ru").flags
    by = make_output_guard(["token-abcdef-secret"])
    guarded = guard("Kalit token-abcdef-secret", by=by)
    assert "secret_blocked" in guarded.flags and "abcdef" not in guarded.commentary


FIGURES = [
    "olti oydan", "yarim yil", "шесть месяцев", "полгода", "six months", "half a year",
    "a month", "육십 점", "여섯 달", "육 개월", "٣ oy", "Ⅵ", "½", "tomorrow", "завтра", "내일",
    "ertaga", "в августе", "avgustda", "next week",
    # ko
    "하루", "이틀", "사흘", "나흘", "닷새", "엿새", "이레", "여드레", "아흐레", "열흘", "보름",
    "일주일", "삼 주 남음", "두 주", "세 주가", "반년", "반 달", "여든", "아흔 점", "스물네 달",
    "일 년", "이 년", "이 주 남음", "석 달", "한두 달", "유월", "시월",
    "삼 일 남았", "삼일 남았습니다", "오 일 안에", "칠 일 뒤", "팔일까지", "구 일 이내", "육 일간",
    "삼 일이 남았", "열하루", "열이틀", "두어 달", "두어 주",
    "삼월", "월말", "며칠 남았", "몇 주 안에", "내년", "팔십",
    "백이십", "이천이십팔 년", "열두 달", "다섯 점",
    # ru
    "девяносто", "полтора месяца", "неделя", "неделю", "шестимесячный срок", "двухлетний",
    "до конца месяца", "в начале года", "через месяц", "остался год", "несколько дней",
    "пара недель", "шесть полных месяцев", "восемьдесят", "сорок", "двенадцать", "полугодие",
    # en
    "six more months", "six full months", "six calendar months", "half-year", "half year",
    "one and a half years", "a couple of weeks", "a few days", "several months", "fortnight",
    "another month", "eighty", "ninety-five", "twelve", "days left", "end of the month",
    # uz
    "kelasi", "indin", "indinga", "bir necha kun", "bir necha hafta", "sakson", "saksondan",
    "oʻn besh", "olti toʻliq oy", "yana bir oy", "oy oxirigacha", "haftadan keyin",
]  # fmt: skip
COMPARISONS = [
    "kamida", "koʻproq vaqt", "oydan ortiq", "не менее", "более чем нужно", "ниже порога",
    "이상이어야", "초과해야", "기준 미만", "더 빨리 마감", "보다 높아야", "at least", "more than",
    "above the minimum", "the earliest one", "x > y", "≥",
    "낮습니다", "낮아요", "높은 점수", "짧습니다", "모자랍니다", "모자란", "못 미칩니다",
    "미치지 못합니다", "밑돕니다", "выше", "ниже", "выше, чем нужно", "Ваш балл ниже",
    "Результат ниже порога", "хотя бы", "длиннее", "быстрее", "не хватит", "слишком низкий",
    "higher", "sooner", "longer", "a lower score", "more time", "too high", "falls short",
    "tezroq", "kechroq", "balandroq", "uzunroq", "hech boʻlmaganda", "balingiz past",
]  # fmt: skip
# Sentences that reached the user in review T-24-r1 (R1)
REVIEW = [
    "마감까지 이틀 남았습니다.", "일주일 남았습니다.", "점수가 낮습니다. 여든 점이 필요합니다.",
    "Нужно хотя бы девяносто баллов.", "Осталась неделя.", "Балл выше, чем нужно.",
    "You need six more months.", "It closes in a couple of weeks.", "A higher score is needed.",
    "Ball sakson bo'lishi kerak.", "Kelasi oy yopiladi.",
    # and in T-24-r2 (R2)
    "마감까지 삼 일 남았습니다.", "오 일 안에 내세요.", "삼일 남았습니다", "칠 일 뒤 마감입니다",
    "팔일까지", "열이틀 남았습니다", "두어 달",
]  # fmt: skip
HARMLESS = [
    "Natijalar quyidagi kartalarda.", "Bitta eʼlon bor, kartani koʻring.",
    "Подробнее — на карточке ниже.", "Более подробные условия — в оригинале.",
    "결과는 아래 카드를 확인하세요.", "보다 자세한 내용은 원문에 있습니다.", "문제가 없습니다.",
    "See the card below for details.", "One of the cards has your verdict.",
    "Both notices are shown above.",
    "Подробности ниже на карточке.", "Результат ниже.", "Выше на карточке есть ссылка.",
    "Смотрите карточки выше.", "Укажите год и месяц регистрации.", "Больше ничего не нужно.",
    "부족한 정보를 알려 주세요.", "넘어가기 전에 확인하세요.", "원문을 보고 오십시오.",
    "명부에 등록한 연·월, 업종·점수를 알려 주세요.", "몇 점인지 알려 주세요.",
    "네 주소는 묻지 않습니다.",
    "세 주요 조건을 확인하세요.", "공사 일이 있는 공지입니다.", "이 일은 이주청이 합니다.",
    "한 공지만 맞습니다.",
    "The notice is no longer open.", "One or two details are missing.", "Send me your birth year.",
    "Notice A · Notice B are on the cards.", "welding · fishery", "Soha · bal",
    "See the card . Then ask", "이 일 안내는 카드에 있습니다.", "Open the card. Me too.",
    "Which industry, and which year and month?",
    "Bir eʼlon mos keladi.", "Necha ball oldingiz?", "Shu nuqta haqida yozing.",
    "Batafsilroq maʼlumot kartada.", "Yana bir savol bor.", "Soʻrovni qayta yuboring.",
]  # fmt: skip


@pytest.mark.spec("DT-060-13")
@pytest.mark.spec("DT-060-16")
@pytest.mark.parametrize("kind", ["eligibility", "general"])
def test_numbers_dates_and_comparisons_in_words(kind) -> None:
    for prose in FIGURES:
        assert "figure_blocked" in guard(prose, kind, "ru").flags, prose
    for prose in COMPARISONS:
        assert "comparison_blocked" in guard(prose, kind, "ru").flags, prose
    for prose in REVIEW:
        assert {"figure_blocked", "comparison_blocked"} & set(guard(prose, kind, "ru").flags), prose
    for prose in HARMLESS:
        assert guard(prose, kind, "ru").flags == (), prose


@pytest.mark.spec("DT-060-14")
@pytest.mark.parametrize("lang", LANGUAGES)
def test_fixed_sentences_obey_the_policy_themselves(lang) -> None:
    """Otherwise the replacement could be what the guard is there to stop."""
    fixed = [neutral_text(lang, has_cards=True), neutral_text(lang, has_cards=False)]
    fixed += [clarify_question(slots, lang) for slots in ((), get_args(SlotName))]
    fixed += [clarify_question((slot,), lang) for slot in get_args(SlotName)]
    assert len(set(fixed)) == len(fixed)
    for prose in fixed:
        assert guard(prose, "clarify", lang, cards=[]).flags == (), prose
        assert not has_figure(prose.casefold()) and not has_comparison(prose.casefold())


def test_every_answer_type_has_a_limit() -> None:
    assert set(MAX_COMMENTARY) == set(get_args(AnswerType))


@pytest.mark.parametrize("unit", ["a.", "a_", "1 ", "@", "x-", "kam ", "http://", "olti "])
def test_odd_prose_is_not_slow(unit) -> None:
    started = time.perf_counter()
    guard(unit * (8000 // len(unit)))
    assert time.perf_counter() - started < 2
