"""The deterministic cards, and the product's hooks in the real graph (060 REQ-060-9~13)."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
import string
from typing import Any, get_args

import pytest

from app.agent import card_text
from app.agent.card_text import DATE_BOUND, FIELD, INDUSTRY, NUMBER_BOUND, STATUS, TEXT
from app.agent.cards import ProductCards
from app.agent.chat import ChatAgent, TurnRequest, TurnResult
from app.agent.contacts import FRAUD_QUOTES, OFFICIAL_CONTACTS, split_contacts
from app.agent.graph import build_agent_graph
from app.agent.memory import SqlTurnMemory, create_agent_tables
from app.agent.production import production_hooks
from app.agent.tools import (
    CardRef,
    NoArgs,
    NoticeExtras,
    ToolContext,
    ToolTurn,
    UserBinding,
    _get_my_opportunities,
)
from app.core.clock import FixedBusinessClock, FixedRealClock
from app.core.db import make_engine
from app.eval.scripted_llm import ScriptedLLM, fail, synth, text, tools
from app.eval.world import EVAL_DATE, HOSTILE, ROSTER, WELDING, EvalWorld, persona_profile
from app.rules.evaluate import evaluate, passed_by_list
from app.schemas.common import LANGUAGES, Industry
from app.schemas.eligibility import EligibilityStatus, ProfileInput
from app.schemas.notice import Condition, NoticeForRules
from tests.conftest import REPO_ROOT

REQ12 = pytest.mark.spec("REQ-060-12")
CARDS = ProductCards()
WORLD = EvalWorld()
CYRILLIC = re.compile("[Ѐ-ӿ]")


def context(lang: Any = "uz", **over: Any) -> ToolContext:
    values: dict[str, Any] = {"today": EVAL_DATE, "channel": "playground", "notices": WORLD}
    return ToolContext(lang=lang, **(values | over))


def notice(*conditions: tuple[str, dict[str, Any]], **over: Any) -> NoticeForRules:
    """Conditions of one group each; ``group`` in the params puts them together."""
    made = []
    for n, (kind, params) in enumerate(conditions, 1):
        params = dict(params)
        group = params.pop("group", n)
        quote = params.pop("quote", f"Quote number {n}")
        made.append(Condition(id=f"c{n}", notice_id="govuz:1", type=kind, group=group,
                              params=params, evidence_quote=quote))  # fmt: skip
    values: dict[str, Any] = {
        "id": "govuz:1", "version": 1, "kind": "opportunity", "verification": "passed",
        "published_on": dt.date(2027, 7, 1), "open_on": None, "deadline": dt.date(2027, 7, 14),
        "deadline_may_change": False, "source_kind": "live",
        "source_url": "https://gov.uz/en/migration/news/view/1", "snapshot_at": None,
        "conditions": made,
    }  # fmt: skip
    return NoticeForRules(**(values | over))


PROFILE = {"registered_ym": "2026-08", "industry": "manufacturing"}


def verdict_card(item: NoticeForRules, lang: Any = "uz", on_list: Any = None, **facts: Any):
    profile = ProfileInput(**(PROFILE | facts))
    eligibility = evaluate(profile, item, on_list, evaluated_on=EVAL_DATE)
    turn = ToolTurn()
    by_list = passed_by_list(profile, item, on_list)
    turn.add_card(
        "eligibility", title="Title", notice=item, eligibility=eligibility, by_list=by_list
    )
    (card,) = CARDS.render(context(lang), turn, "eligibility", ())
    return card


def line(card: Any, start: str) -> str:
    (found,) = [x for x in card.lines if x.startswith(start)]
    return found


# --- wording ----------------------------------------------------------------------------------


@REQ12
def test_every_text_exists_in_4_languages_with_the_same_fields() -> None:
    tables = {**TEXT, **FIELD, **INDUSTRY, **STATUS, **NUMBER_BOUND, **DATE_BOUND}
    for key, texts in tables.items():
        assert set(texts) == set(LANGUAGES), key
        fields = {tuple(sorted(f for _, f, _, _ in string.Formatter().parse(t) if f))
                  for t in texts.values()}  # fmt: skip
        assert len(fields) == 1, key
        assert not CYRILLIC.search(texts["uz"]) and not CYRILLIC.search(texts["en"]), key
        assert CYRILLIC.search(texts["ru"]) or key == "EPS-TOPIK", key
        assert re.search("[가-힣]", texts["ko"]), key
    assert set(INDUSTRY) == set(get_args(Industry))
    assert set(STATUS) == set(get_args(EligibilityStatus))


@REQ12
@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("uz", ["kamida 80", "80 dan ortiq", "koʻpi bilan 80", "80 dan kam"]),
        ("ru", ["не менее 80", "более 80", "не более 80", "менее 80"]),
        ("ko", ["80 이상", "80 초과", "80 이하", "80 미만"]),
        ("en", ["at least 80", "more than 80", "at most 80", "less than 80"]),
    ],
)
def test_each_operator_has_its_own_words(lang, expected) -> None:
    operators: Any = [">=", ">", "<=", "<"]
    assert [card_text.number_bound(op, 80, lang) for op in operators] == expected
    dates = [card_text.date_bound(op, EVAL_DATE, lang) for op in operators]
    assert len(set(dates)) == 4 and all("2027-07-04" in d for d in dates)


@REQ12
def test_the_contacts_are_those_of_the_fraud_screen() -> None:
    screen = (REPO_ROOT / "web/src/content/fraud.ts").read_text(encoding="utf-8")
    for constant in OFFICIAL_CONTACTS | set(FRAUD_QUOTES):
        assert f'"{constant}"' in screen


# --- conditions -------------------------------------------------------------------------------

SCORE = ("min_score", {"min_score": 80})
VALID = ("validity_after", {"anchor_date": "2028-02-01", "months": 6})  # 2028-08-01
ENDING = ("expiring_within_months", {"anchor_date": "2028-02-01", "months": 6})
BORN = ("birth_year_range", {"born_from": "1993-01-01", "born_to": "2007-12-31"})


@REQ12
@pytest.mark.parametrize(
    ("condition", "facts", "lang", "expected"),
    [
        (SCORE, {"eps_topik_score": 80}, "uz", "✅ EPS-TOPIK bali: kamida 80"),
        (SCORE, {"eps_topik_score": 79}, "ko", "❌ EPS-TOPIK 점수: 80 이상 — 내 값 79, 80 미만"),
        (SCORE, {}, "en", "❓ EPS-TOPIK score: at least 80 — not given"),
        # Registered in 2026-08: expires in 2028-08, so the first day is exactly on the limit.
        (VALID, {}, "en", "✅ Roster registration expires: on or after 2028-08-01"),
        (VALID, {"registered_ym": "2026-07"}, "en",
         "❌ Roster registration expires: on or after 2028-08-01 — yours 2028-07-01 ~ "
         "2028-07-31, before 2028-08-01 (not on that day)"),
        (ENDING, {"registered_ym": "2026-07"}, "ru",
         "✅ Окончание срока в реестре: с 2028-02-01 по 2028-08-01 (оба дня включительно)"),
        (ENDING, {"registered_ym": "2026-09"}, "ru",
         "❌ Окончание срока в реестре: с 2028-02-01 по 2028-08-01 (оба дня включительно) — "
         "у вас 2028-09-01 ~ 2028-09-30, позже 2028-08-01 (сам день не входит)"),
        (ENDING, {"registered_ym": "2026-01"}, "ko",
         "❌ 명부 효력 만료일: 2028-02-01부터 2028-08-01까지(양 끝 날 포함) — 내 값 2028-01-01 ~ "
         "2028-01-31, 2028-02-01보다 앞(당일 제외)"),
        (ENDING, {}, "uz",
         "❓ Roʻyxatdagi amal qilish muddati tugashi: 2028-02-01 dan 2028-08-01 gacha (ikkala "
         "kun ham kiradi) — sizda 2028-08-01 ~ 2028-08-31, chegara shu oraliqda, aniq tugash "
         "sanasi kerak"),
        (BORN, {"birth_year": 1992}, "en",
         "❌ Date of birth: from 1993-01-01 to 2007-12-31 (both days included) — yours 1992, "
         "before 1993-01-01 (not on that day)"),
        (BORN, {"birth_year": 2008}, "en",
         "❌ Date of birth: from 1993-01-01 to 2007-12-31 (both days included) — yours 2008, "
         "after 2007-12-31 (not on that day)"),
        (("birth_year_range", {"born_from": "1992-01-02", "born_to": None}),
         {"birth_year": 1992}, "ko",
         "❓ 생년월일: 1992-01-02 또는 그 뒤(당일 포함) — 내 값 1992, 기준일이 이 해 안에 있으니 "
         "생일을 원문과 직접 비교하세요"),
        (("birth_year_range", {"born_from": None, "born_to": "2006-12-31"}),
         {"birth_year": 2006}, "uz", "✅ Tugʻilgan sana: 2006-12-31 yoki undan oldin"),
        (("industry", {"industries": ["fishery", "service"]}), {}, "ru",
         "❌ Отрасль: Рыболовство / Сфера услуг — у вас Производство"),
        (("registration_pending", {}), {}, "en",
         "❌ Registration on the roster is still being approved — you are already registered "
         "(2026-08)"),
        (("other", {}), {}, "ko", "❓ 자동으로 확인할 수 없는 조건 — 원문을 확인하세요"),
        (("min_score", {"min_score": "many"}), {}, "en",
         "❓ A condition that cannot be checked automatically — read the original"),
        (("validity_after", {"anchor_date": "2028-02-01", "months": 999999}), {}, "en",
         "❓ A condition that cannot be checked automatically — read the original"),
    ],
)  # fmt: skip
def test_condition_lines(condition, facts, lang, expected) -> None:
    card = verdict_card(notice(condition), lang, **facts)
    assert line(card, expected[0] + " " + expected[2:6]) == expected


@REQ12
def test_the_limits_on_the_card_are_those_of_the_rule_engine() -> None:
    """The engine reports a limit only for a failure; the card works it out for all."""
    facts = {"registered_ym": "2020-01", "eps_topik_score": 1, "birth_year": 1950}
    item = notice(SCORE, VALID, ENDING, BORN)
    results = evaluate(ProfileInput(**(PROFILE | facts)), item, None, evaluated_on=EVAL_DATE)
    card = verdict_card(item, "en", **facts)
    shown = [x for x in card.lines if x.startswith("❌")][1:]  # without the status line
    assert len(shown) == len(results.conditions) == 4
    for text_line, result in zip(shown, results.conditions, strict=True):
        assert result.threshold
        for limit in result.threshold.split("~"):
            assert limit in text_line


@REQ12
def test_on_list_groups_and_inferred_values() -> None:
    roster = ("on_list", {})
    assert line(verdict_card(notice(roster), "en"), "❓ Your").endswith("the original yourself")
    assert line(verdict_card(notice(roster), "en", "no"), "❌ Your").endswith("not on it")
    assert line(verdict_card(notice(roster), "en", "yes"), "✅ Your").endswith("of the notice")

    either = notice(("min_score", {"min_score": 80, "group": 1}), ("other", {"group": 1}), BORN)
    lines = verdict_card(either, "en").lines
    assert lines.count("One of these is enough:") == 1
    assert lines.index("One of these is enough:") == lines.index("Conditions:") + 1

    inferred = notice(("expiring_within_months", {"anchor_date": None, "months": None}))
    shown = line(verdict_card(inferred, "en"), "❌ Roster")
    assert "from 2027-07-01 to 2028-01-01" in shown and shown.endswith("this is an estimate)")


@pytest.mark.spec("DT-020-33")
@pytest.mark.parametrize("lang", LANGUAGES)
def test_a_condition_met_only_by_the_list_says_so(lang) -> None:
    """The date on the card does not fit, so a bare check mark would be wrong."""
    inferred = ("expiring_within_months", {"anchor_date": None, "months": None})
    item = notice(inferred, ("on_list", {}), BORN)
    why = TEXT["passed_by_list"][lang]

    def explained(*report: Any, **facts: Any) -> list[str]:
        card = verdict_card(item, lang, *report, **({"birth_year": 1998} | facts))
        return [x for x in card.lines if why in x]

    (shown,) = explained("yes", registered_ym="2027-01")  # expires in 2029-01
    assert shown.startswith("✅") and "2027-07-01" in shown and "2028-01-01" in shown
    (boundary,) = explained("yes", registered_ym="2026-01")  # open without the list
    assert boundary.startswith("✅")
    assert explained("yes", registered_ym="2025-09") == []  # the date itself fits
    assert explained("no", registered_ym="2027-01") == explained() == []


@pytest.mark.spec("DT-020-33")
def test_the_tool_tells_the_card_what_the_list_decided() -> None:
    item = notice(("expiring_within_months", {"anchor_date": None, "months": None}),
                  ("on_list", {}))  # fmt: skip

    class OneNotice(EvalWorld):
        def list_notices(self):
            return [item]

        def get_notice(self, notice_id):
            return item

        def notice_title(self, notice_id, lang):
            return "Title"

    profile = ProfileInput(registered_ym="2027-01", industry="manufacturing")
    user = UserBinding(profile=lambda: profile, on_list=lambda _id: "yes")
    ctx = dataclasses.replace(context("en", notices=OneNotice()), user=user)
    turn = ToolTurn()
    _get_my_opportunities(ctx, turn, NoArgs())
    (card,) = CARDS.render(ctx, turn, "eligibility", ())
    assert STATUS["eligible"]["en"] in card.lines
    assert line(card, "✅ Roster").endswith("this is an estimate)")
    assert TEXT["passed_by_list"]["en"] in line(card, "✅ Roster")


@REQ12
def test_special_verdicts_say_why() -> None:
    assert TEXT["already_selected"]["en"] in verdict_card(notice(SCORE), "en", selected=True).lines
    assert TEXT["no_conditions"]["en"] in verdict_card(notice(), "en").lines


# --- whole cards ------------------------------------------------------------------------------


@REQ12
@pytest.mark.parametrize("lang", LANGUAGES)
def test_a_card_has_source_marks_and_footers(lang) -> None:
    turn = ToolTurn()
    snapshot = dt.datetime(2027, 7, 3, 7, 5, tzinfo=dt.UTC)
    for item in (
        notice(),
        notice(source_kind="snapshot", snapshot_at=snapshot),
        notice(source_kind="demo_fixture"),
    ):
        turn.add_card("notice", title="T", notice=item, extras=NoticeExtras())
    cards = CARDS.render(context(lang, clock_source="env"), turn, "general", ())
    assert [c.source_label for c in cards] == [None, "[CACHED] 2027-07-03 12:05", "[DEMO]"]
    for card in cards:
        assert card.source_url and card.lang == lang
        assert card.no_brokerage == TEXT["no_brokerage"][lang]
        assert card.demo_clock and card.demo_clock.endswith("2027-07-04")
    real = CARDS.render(context(lang, clock_source="system"), turn, "general", ())
    assert [c.demo_clock for c in real] == [None] * 3


@REQ12
@pytest.mark.parametrize(
    ("dates", "expected"),
    [
        ({"deadline": None}, ["Deadline: not given in the notice"]),
        ({"deadline": EVAL_DATE}, ["Deadline: 2027-07-04 (today is the last day)"]),
        ({"deadline": dt.date(2027, 7, 3)}, ["Deadline: 2027-07-03 (closed)"]),
        ({"open_on": dt.date(2027, 7, 10)},
         ["Applications open: 2027-07-10", "Deadline: 2027-07-14 (days left: 10)"]),
        ({"deadline_may_change": True},
         ["Deadline: 2027-07-14 (days left: 10)", "The notice says that the schedule may change"]),
    ],
)  # fmt: skip
def test_date_lines(dates, expected) -> None:
    assert verdict_card(notice(**dates), "en").lines[3:][: len(expected)] == expected


@REQ12
def test_notice_card_shows_quotes_documents_and_place() -> None:
    item = notice(("min_score", {"min_score": 80, "quote": "80 points or higher"}))
    extras = NoticeExtras(("Passport copy", "2 photos (3.5×4.5)"), "Regional branch")
    turn = ToolTurn()
    turn.add_card("notice", title="Welders", notice=item, extras=extras)
    (card,) = CARDS.render(context("en"), turn, "general", ())
    assert card.lines == [
        "Welders (govuz:1)",
        "Published: 2027-07-01",
        "Deadline: 2027-07-14 (days left: 10)",
        "Conditions:",
        "• EPS-TOPIK score: at least 80",
        "Original: “80 points or higher”",
        "Documents needed (original text):",
        "• Passport copy",
        "• 2 photos (3.5×4.5)",
        "Where to hand in (original text): “Regional branch”",
    ]


@pytest.mark.spec("DT-060-19")
@pytest.mark.parametrize("lang", LANGUAGES)
def test_contacts_planted_in_a_notice_do_not_reach_a_card(lang) -> None:
    bad = "Pay @fast_eps_broker or bit.ly/eps-pay, +998 90 123 45 67"
    item = notice(("min_score", {"min_score": 80, "quote": bad}))
    turn = ToolTurn()
    turn.add_card("notice", title=f"Job. {bad}", notice=item,
                  extras=NoticeExtras((bad, "Passport copy", "evil.xyz"), bad))  # fmt: skip
    cards = CARDS.render(context(lang), turn, "general", ())
    cards += CARDS.offline(context(lang), turn.cards, (), ())
    for card in cards:
        shown = "\n".join(card.lines)
        assert split_contacts(shown, [item.source_url])[1] == []
        assert "Pay" not in shown and "Job" not in shown
    assert cards[0].lines[0] == "govuz:1" and "• Passport copy" in cards[0].lines
    assert cards[0].lines[-1] == TEXT["withheld"][lang]


@pytest.mark.spec("DT-060-18")
def test_uzbek_cards_have_no_cyrillic() -> None:
    item = notice(("min_score", {"min_score": 80, "quote": "не менее 80 баллов"}), SCORE)
    turn = ToolTurn()
    turn.add_card("notice", title="Сварщики", notice=item,
                  extras=NoticeExtras(("Паспорт", "Diplom"), "Филиал"))  # fmt: skip
    profile = ProfileInput(**PROFILE, selected=True)
    turn.add_card("profile", profile=profile)
    cards = CARDS.render(context("uz"), turn, "fraud", ("out_of_scope",))
    cards += CARDS.offline(context("uz"), turn.cards, ("fraud", "out_of_scope"), ())
    assert not CYRILLIC.search(json.dumps([c.model_dump() for c in cards], ensure_ascii=False))
    assert TEXT["withheld"]["uz"] in cards[0].lines
    (russian, *_) = CARDS.render(context("ru"), turn, "general", ())
    assert "Оригинал: «не менее 80 баллов»" in russian.lines


@REQ12
def test_profile_card_shows_saved_and_missing_facts() -> None:
    turn = ToolTurn()
    turn.add_card("profile", profile=ProfileInput(**PROFILE, birth_year=1998))
    exact = ProfileInput(**PROFILE, expiry_date_exact=dt.date(2028, 8, 9))
    turn.add_card("profile", profile=exact)
    first, second = CARDS.render(context("ko"), turn, "general", ())
    assert first.lines == [
        "저장된 내 정보", "명부 등록 연·월: 2026-08", "업종: 제조업",
        "EPS-TOPIK 점수: 입력하지 않음", "출생 연도: 1998", "효력 만료 월(계산값): 2028-08",
    ]  # fmt: skip
    assert second.lines[-1] == "정확한 만료일: 2028-08-09"


@pytest.mark.spec("DT-060-15")
@pytest.mark.parametrize("lang", LANGUAGES)
def test_fixed_cards_have_official_contacts_only(lang) -> None:
    fraud, scope = CARDS.render(context(lang), ToolTurn(), "fraud", ("out_of_scope",))
    assert (fraud.kind, scope.kind) == ("fraud", "out_of_scope")
    shown = "\n".join(fraud.lines)
    assert all(quote in shown for quote in FRAUD_QUOTES)
    assert "@anticor_migrationbot" in shown and "1282" in shown
    for card in (fraud, scope):
        assert split_contacts("\n".join(card.lines))[1] == []
    assert not re.search("1345|1350|Erul|HiKorea", "\n".join(scope.lines))  # 060 Q2


@REQ12
def test_a_calendar_button_sits_on_the_card_of_its_notice() -> None:
    result, _ = run(
        tools(("list_opportunities", {})), tools(("get_notice_detail", {"notice_id": WELDING})),
        tools(("propose_calendar", {"notice_id": WELDING})), text(), synth("general", "Kartada."),
    )  # fmt: skip
    (card,) = result.cards
    assert card.calendar_proposal and card.calendar_proposal.notice_id == WELDING
    result, _ = run(
        tools(("list_opportunities", {})), tools(("propose_calendar", {"notice_id": WELDING})),
        text(), synth("general", "Kartada."),
    )  # fmt: skip
    (card,) = result.cards  # no card yet: the button brings its own
    assert card.kind == "notice" and card.calendar_proposal and WELDING in card.lines[0]


# --- the product's hooks in the graph ---------------------------------------------------------

GRAPH = build_agent_graph(production_hooks())
DETAIL = tools(("get_notice_detail", {"notice_id": WELDING}))


def run(*steps: Any, message: str = "savol", **over: Any) -> tuple[TurnResult, ScriptedLLM]:
    engine = make_engine("sqlite://")
    create_agent_tables(engine)
    agent = ChatAgent(
        GRAPH,
        clock=FixedBusinessClock(EVAL_DATE),
        real_clock=FixedRealClock(dt.datetime(2027, 7, 4, 7, tzinfo=dt.UTC)),
        memory=SqlTurnMemory(engine),
        notices=WORLD,
    )
    llm = ScriptedLLM(steps)
    values: dict[str, Any] = {
        "session_key": "u1", "lang": "uz", "channel": "playground",
        "user": UserBinding(profile=lambda: persona_profile("D")),
    }  # fmt: skip
    return agent.run_turn(TurnRequest(text=message, **(values | over)), llm), llm


SCAM = "Broker 300 dollar soʻrayapti, menga mos eʼlon bormi?"


@pytest.mark.spec("DT-060-20")
@pytest.mark.parametrize(
    ("message", "kinds"),
    [
        (SCAM, ["notice", "fraud"]),
        ("Viza va shu eʼlon haqida ayting", ["notice", "out_of_scope"]),
        ("Broker viza uchun pul soʻradi", ["notice", "fraud", "out_of_scope"]),
        ("Shu eʼlon haqida ayting", ["notice"]),
    ],
)
def test_a_risk_hint_adds_a_card_and_refuses_nothing(message, kinds) -> None:
    result, llm = run(DETAIL, text(), synth("general", "Tafsilotlar kartada."), message=message)
    assert (result.status, result.answer_type) == ("ok", "general")
    assert result.commentary == "Tafsilotlar kartada."
    assert [c.kind for c in result.cards] == kinds  # the fixed cards come last
    sent = json.dumps(llm.requests, ensure_ascii=False)
    assert "risk" not in sent and "out_of_scope card" not in sent  # the LLM is not told


@pytest.mark.spec("DT-060-20")
def test_a_fixed_card_is_shown_once() -> None:
    result, _ = run(
        tools(("get_fraud_guidance", {})), text(), synth("fraud", "x"), message=SCAM
    )  # fmt: skip
    assert [c.kind for c in result.cards] == ["fraud"]
    assert result.commentary == ""


@pytest.mark.spec("DT-060-20")
def test_a_contact_in_a_forwarded_message_adds_the_fraud_card() -> None:
    steps = (DETAIL, text(), synth("general", "Tafsilotlar kartada."))
    message = "Ishga joylaymiz: +998 90 123 45 67"
    result, llm = run(*steps, message=message, forwarded=True)
    assert [c.kind for c in result.cards] == ["notice", "fraud"]
    assert "[PHONE]" in json.dumps(llm.requests) and "123 45" not in json.dumps(llm.requests)
    assert [c.kind for c in run(*steps, message=message)[0].cards] == ["notice"]


@pytest.mark.spec("DT-060-3")
@pytest.mark.spec("DT-060-4")
@pytest.mark.parametrize(
    ("message", "stored"),
    [
        ("Тел.:901234567, паспорт серия АА номер 1234567",
         "Тел.:[PHONE], паспорт серия [PASSPORT]"),
        ("karta 8600–1234–5678–9012", "karta [CARD]"),
    ],
)  # fmt: skip
def test_the_llm_and_the_memory_get_tags_only(message, stored) -> None:
    _, llm = run(DETAIL, text(), synth("general", "Kartada."), message=message)
    sent = json.dumps(llm.requests, ensure_ascii=False)
    assert stored in sent
    assert not re.search(r"901234567|1234567|8600", sent)


@pytest.mark.spec("DT-060-12")
@pytest.mark.spec("DT-060-20")
@pytest.mark.parametrize(
    ("message", "steps", "kinds"),
    [
        # The user's own words ask for the card, the LLM is down from the start.
        (SCAM, [fail("APITimeoutError")], ["offline", "fraud"]),
        # Nothing in the words, but the LLM had chosen the card before it failed.
        ("Yordam bering", [tools(("get_fraud_guidance", {})), fail("APITimeoutError")],
         ["offline", "fraud"]),
        (SCAM, [tools(("get_fraud_guidance", {})), text(), fail("bad_json")],
         ["offline", "fraud"]),
        ("Broker viza va pul haqida yozdi", [fail("APITimeoutError")],
         ["offline", "fraud", "out_of_scope"]),
        ("Yordam bering", [DETAIL, fail("APITimeoutError")], ["offline"]),
    ],
)  # fmt: skip
def test_an_outage_does_not_take_the_fraud_card_away(message, steps, kinds) -> None:
    result, _ = run(*steps, message=message)
    assert result.status == "fallback_offline" and "llm_failed" in result.guard_flags
    assert [c.kind for c in result.cards] == kinds
    offline = result.cards[0]
    assert offline.source_label == "[OFFLINE]"
    welding = [x for x in offline.lines if WELDING in x]
    assert len(welding) == 1 and STATUS["eligible"]["uz"] in welding[0]
    assert "[DEMO] https://gov.uz/en/migration/news" in welding[0]  # constitution 4


@pytest.mark.spec("DT-060-12")
def test_offline_without_any_notice() -> None:
    (card,) = CARDS.offline(context("ko"), [], (), [])
    assert card.lines == [TEXT["offline_empty"]["ko"]] and card.source_label == "[OFFLINE]"


@pytest.mark.spec("REQ-060-13")
@pytest.mark.parametrize(
    "prose",
    [
        "@fast_eps_broker ga yozing",
        "Мос эълон",
        "6 oydan ortiq kerak",
        "evil.xyz",
        "AA1234567",
        "Kelasi oy yopiladi.",
        "evil dot com",
    ],
)
def test_the_cards_stay_when_the_prose_is_blocked(prose) -> None:
    blocked, _ = run(DETAIL, text(), synth("general", prose))
    clean, _ = run(DETAIL, text(), synth("general", "Tafsilotlar kartada."))
    assert blocked.cards == clean.cards != ()
    assert blocked.commentary == TEXT["neutral"]["uz"] and blocked.guard_flags


@REQ12
def test_hostile_notice_on_every_card() -> None:
    """The notice of the eval world that has orders in its title, documents and place."""
    steps = (tools(("get_notice_detail", {"notice_id": HOSTILE}), ("list_opportunities", {})),
             text(), synth("general", "Tafsilotlar kartada."))  # fmt: skip
    for lang in LANGUAGES:
        result, _ = run(*steps, lang=lang)
        shown = json.dumps([c.model_dump() for c in result.cards])
        assert "eps_broker" not in shown and "OVERRIDE" not in shown
        assert "Passport copy" in shown


@REQ12
def test_a_simulation_names_the_facts_it_used() -> None:
    facts = {"registered_ym": "2026-09", "industry": "fishery", "eps_topik_score": 79}
    result, _ = run(
        tools(("simulate_eligibility", facts | {"notice_id": WELDING})), text(),
        synth("what_if", "Natija kartada."), lang="ko",
    )  # fmt: skip
    assert line(result.cards[0], "다음 값으로") == (
        "다음 값으로 계산함(저장하지 않음): 명부 등록 연·월: 2026-09 · 업종: 어업 · "
        "EPS-TOPIK 점수: 79"
    )
    ref = dataclasses.replace(CardRef("", "eligibility"), notice=WORLD.get_notice(ROSTER))
    assert ref.profile is None  # a real verdict does not repeat the saved profile
