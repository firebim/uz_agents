"""Agent service, two-tier fallback, Telegram HTML and the in-flight table (060 REQ-060-14)."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import html
import logging
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.agent import inflight
from app.agent.card_text import STATUS, TEXT, text
from app.agent.chat import TurnRequest, TurnResult
from app.agent.fallback import PRESETS, find_preset
from app.agent.inflight import InflightRow
from app.agent.memory import AgentTurnRow, SqlTurnMemory, create_agent_tables
from app.agent.service import AgentService, KeyedLocks, Saturated, TurnGate, TurnLimits
from app.agent.telegram_html import render_answer, render_note
from app.agent.tools import ServerIdentity, UserBinding
from app.core.clock import BusinessDate, FixedBusinessClock, FixedRealClock
from app.core.db import make_engine
from app.eval.scripted_llm import fail, synth, tools
from app.eval.scripted_llm import text as ready
from app.eval.world import EVAL_DATE, WELDING, EvalWorld, persona_profile
from app.llm.client import LlmUsage
from app.notify.render import MAX_MESSAGE_LENGTH, telegram_length
from app.schemas.agent import CALLBACK_DATA_MAX_BYTES, AgentCard, CalendarProposal
from app.schemas.common import LANGUAGES
from tests.agent.telegram_world import KEY, TurnLlm
from tests.notify.fakes import ENV

NOW = dt.datetime(2027, 7, 4, 7, tzinfo=dt.UTC)
SECRET = ENV["LLM_API_KEY"]
DEMO = BusinessDate(EVAL_DATE, "admin")
LIVE = BusinessDate(EVAL_DATE, "system")
DT12 = pytest.mark.spec("DT-060-12")
REQ14 = pytest.mark.spec("REQ-060-14")
DETAIL = ("get_notice_detail", {"notice_id": WELDING})
DONE = (tools(DETAIL), ready(), synth("general", "Natija kartada."))


class Desk:
    """An :class:`AgentService` on a database file (its turns run in several threads)."""

    def __init__(self, tmp_path: Path, llm: Any = None, **options: Any) -> None:
        self.engine: Engine = make_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
        create_agent_tables(self.engine)
        self.real = FixedRealClock(NOW)
        self.service = AgentService(
            llm=lambda: llm or TurnLlm(),
            secrets=[SECRET],
            clock=FixedBusinessClock(EVAL_DATE),
            real_clock=self.real,
            memory=SqlTurnMemory(self.engine),
            notices=EvalWorld(),
            **options,
        )

    def ask(self, message: str, *, persona: Any = "D", key: str = "u1", **over: Any):  # noqa: ANN201
        values: dict[str, Any] = {
            "lang": "uz",
            "channel": "telegram",
            "user": UserBinding(
                profile=lambda: persona_profile(persona), identity=ServerIdentity(7001)
            ),
            "callback_key": KEY,
        }
        return self.service.answer(TurnRequest(session_key=key, text=message, **(values | over)))

    def rows(self) -> list[AgentTurnRow]:
        with Session(self.engine) as session:
            return list(session.exec(select(AgentTurnRow).order_by(AgentTurnRow.id)))  # type: ignore


def kinds(result: TurnResult) -> list[str]:
    return [card.kind for card in result.cards]


# --- order and load ---------------------------------------------------------------------------


@REQ14
def test_keyed_locks_serialize_one_key_and_forget_idle_ones() -> None:
    locks, log = KeyedLocks(), []

    async def work(key: str, name: str) -> None:
        async with locks.hold(key):
            log.append(f"{name}+")
            await asyncio.sleep(0.01)
            log.append(f"{name}-")

    async def main() -> None:
        await asyncio.gather(work("a", "1"), work("a", "2"), work("b", "3"))
        with pytest.raises(RuntimeError):
            async with locks.hold("a"):
                raise RuntimeError
        assert len(locks) == 0

    asyncio.run(main())
    assert log.index("1-") < log.index("2+")
    assert log.index("3+") < log.index("1-")  # another key does not wait


@REQ14
def test_gate_runs_three_queues_ten_and_refuses_the_next() -> None:
    async def main() -> None:
        gate, opened, running, most = TurnGate(), asyncio.Event(), 0, 0

        async def turn() -> None:
            nonlocal running, most
            async with gate.turn():
                running += 1
                most = max(most, running)
                await opened.wait()
                running -= 1

        tasks = [asyncio.create_task(turn()) for _ in range(13)]
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert running == 3
        with pytest.raises(Saturated):
            async with gate.turn():
                pass
        opened.set()
        await asyncio.gather(*tasks)
        assert most == 3
        async with gate.turn():  # room again
            pass

    asyncio.run(main())


@REQ14
def test_waiting_for_the_own_turn_takes_no_slot(tmp_path: Path) -> None:
    llm = TurnLlm({"birinchi": DONE, "ikkinchi": DONE, "boshqa": DONE})
    llm.gates["birinchi"] = threading.Event()
    desk = Desk(tmp_path, llm, gate=TurnGate(running=2, waiting=0))

    async def main() -> list[TurnResult]:
        own = [asyncio.create_task(desk.ask(q, key="a")) for q in ("birinchi", "ikkinchi")]
        while not llm.entered:
            await asyncio.sleep(0.005)
        other = await desk.ask("boshqa", key="b")
        assert set(llm.entered) == {"birinchi", "boshqa"}
        llm.gates["birinchi"].set()
        return [*await asyncio.gather(*own), other]

    assert [r.status for r in asyncio.run(main())] == ["ok"] * 3


@REQ14
def test_refused_turns_wait_for_their_conversation_too(tmp_path: Path) -> None:
    """Over the limit, or with a full queue: stored after the turn that came before."""
    for reason, options in (
        ("rate_limited", {"limits": TurnLimits(per_minute=1)}),
        ("saturated", {}),
    ):
        llm = TurnLlm({"birinchi": DONE})
        llm.gates["birinchi"] = threading.Event()
        (tmp_path / reason).mkdir()
        desk = Desk(tmp_path / reason, llm, **options)

        async def main(desk: Desk = desk, llm: TurnLlm = llm, reason: str = reason) -> Any:
            first = asyncio.create_task(desk.ask("birinchi"))
            while not llm.entered:
                await asyncio.sleep(0.005)
            if reason == "saturated":
                desk.service._gate._most = 0  # others fill the queue
            rest = [asyncio.create_task(desk.ask(f"keyingi {n}")) for n in range(4)]
            await asyncio.sleep(0.1)
            assert desk.rows() == [] and not any(task.done() for task in rest)
            llm.gates["birinchi"].set()
            return [await first, *await asyncio.gather(*rest)]

        first, *rest = asyncio.run(main())
        assert first.status == "ok" and {r.error for r in rest} == {reason}
        assert [row.user_text_masked for row in desk.rows()] == [
            "birinchi",
            *(f"keyingi {n}" for n in range(4)),
        ]


@REQ14
def test_limits_by_minute_and_day() -> None:
    limits = TurnLimits(per_minute=2, per_day=3)
    minute = dt.timedelta(minutes=1)
    assert [limits.take("a", NOW) for _ in range(3)] == [True, True, False]
    assert limits.take("b", NOW)
    assert limits.take("a", NOW + minute)
    assert not limits.take("a", NOW + 5 * minute)  # the day's three are used
    assert limits.take("a", NOW + dt.timedelta(days=1))
    assert set(limits._turns) == {"a"}  # "b" was forgotten


@REQ14
@DT12
@pytest.mark.spec("AC-060-5")
def test_a_full_queue_answers_at_once_without_the_llm(tmp_path: Path) -> None:
    llm = TurnLlm({"birinchi": DONE, "ikkinchi": DONE})
    llm.gates["birinchi"] = threading.Event()
    desk = Desk(tmp_path, llm, gate=TurnGate(running=1, waiting=1))

    async def main() -> list[TurnResult]:
        first = asyncio.create_task(desk.ask("birinchi", key="a"))
        second = asyncio.create_task(desk.ask("ikkinchi", key="b"))
        while not llm.entered:
            await asyncio.sleep(0.005)
        third = await desk.ask("Vositachi pul soʻrayapti", key="c")
        assert not first.done() and not second.done()
        llm.gates["birinchi"].set()
        return [await first, await second, third]

    first, second, third = asyncio.run(main())
    assert (first.status, second.status) == ("ok", "ok")
    assert (third.status, third.error) == ("fallback_offline", "saturated")
    assert kinds(third) == ["offline", "fraud"]  # DT-060-20 holds here too
    assert third.cards[0].source_label == "[OFFLINE]"
    assert any(WELDING in line for line in third.cards[0].lines)
    assert "soʻrayapti" not in llm.sent()


@REQ14
@DT12
def test_over_the_limit_answers_without_the_llm(tmp_path: Path) -> None:
    desk = Desk(tmp_path, TurnLlm({"savol": DONE}), limits=TurnLimits(per_minute=1))
    ok = asyncio.run(desk.ask("savol"))
    over = asyncio.run(desk.ask("savol"))
    assert (ok.status, over.status, over.error) == ("ok", "fallback_offline", "rate_limited")


@REQ14
@pytest.mark.spec("AC-060-5")
def test_two_users_at_once_do_not_mix(tmp_path: Path) -> None:
    """Both turns are inside the LLM at the same time, with different people behind them."""
    steps = (tools(("get_my_profile", {})), ready(), synth("general", "Natija kartada."))
    llm = TurnLlm({"savol-AAA": steps, "savol-BBB": steps})
    both = threading.Barrier(2)

    class Gate(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            if not self.is_set():
                both.wait(10)
                self.set()
            return True

    llm.gates = {"savol-AAA": Gate(), "savol-BBB": Gate()}
    desk = Desk(tmp_path, llm)

    async def main() -> Any:
        return await asyncio.gather(
            desk.ask("savol-AAA", key="a", persona="D"),
            desk.ask("savol-BBB", key="b", persona="E", lang="ru"),
        )

    a, b = asyncio.run(main())
    for result, lang, month in ((a, "uz", "2026-09"), (b, "ru", "2026-02")):
        (card,) = result.cards
        assert (card.kind, card.lang) == ("profile", lang)
        assert any(month in line for line in card.lines)
    for mine, other in (("savol-AAA", "savol-BBB"), ("savol-BBB", "savol-AAA")):
        assert other not in str(llm.turns[mine].requests)
    stored = {row.session_key: row.user_text_masked for row in desk.rows()}
    assert stored == {"a": "savol-AAA", "b": "savol-BBB"}


@REQ14
def test_the_second_message_of_a_user_sees_the_first(tmp_path: Path) -> None:
    llm = TurnLlm({"birinchi": DONE, "ikkinchi": DONE})
    desk = Desk(tmp_path, llm)

    async def main() -> None:
        await asyncio.gather(desk.ask("birinchi"), desk.ask("ikkinchi"))

    asyncio.run(main())
    assert "birinchi" in str(llm.turns["ikkinchi"].requests[0])


# --- the two tiers ----------------------------------------------------------------------------


@DT12
@pytest.mark.spec("AC-060-4")
@pytest.mark.parametrize("persona", ["D", "unregistered"])
def test_tier_2_is_the_rule_engine_summary(tmp_path: Path, persona: Any) -> None:
    llm = TurnLlm({"vositachi": [tools(DETAIL, content="JUNK"), fail("APITimeoutError")]})
    result = asyncio.run(Desk(tmp_path, llm).ask("vositachi pul soʻradi", persona=persona))
    assert (result.status, result.error) == ("fallback_offline", "APITimeoutError")
    assert kinds(result) == ["offline", "fraud"]
    offline = result.cards[0]
    assert offline.source_label == "[OFFLINE]"
    line = next(line for line in offline.lines if WELDING in line)
    assert "2027-07-20" in line and "[DEMO]" in line
    assert ("✅" in line or "mos" in line) == (persona == "D")  # a verdict needs a profile
    assert "JUNK" not in repr(result)


@DT12
@pytest.mark.parametrize("reason", ["timeout", "saturated"])
@pytest.mark.parametrize(
    ("question", "expected"),
    [(q, p) for p in PRESETS for q in p.questions],
    ids=lambda value: getattr(value, "name", None),
)
def test_tier_1_answers_every_representative_question(
    tmp_path: Path, question: str, expected: Any, reason: str
) -> None:
    llm = TurnLlm({question: [fail("APITimeoutError")]})
    gate = TurnGate(running=0, waiting=0) if reason == "saturated" else None
    desk = Desk(tmp_path, llm, gate=gate)
    result = asyncio.run(desk.ask(question))
    assert result.status == "fallback_cached"
    assert result.answer_type == expected.answer_type
    head, *cards = result.cards
    assert (head.kind, head.source_label) == ("offline", "[OFFLINE] [CACHED]")
    assert head.lines == [TEXT["cached"]["uz"]] and head.demo_clock
    proposals = [c.calendar_proposal for c in cards if c.calendar_proposal]
    if expected.name == "fraud":
        assert [c.kind for c in cards] == ["fraud"]
    elif expected.name == "my_opportunities":
        # Computed now, for this user: D fits both, E's registration ends too early.
        assert {c.kind for c in cards} == {"eligibility"}
    else:
        assert [c.kind for c in cards] == ["notice", "notice"]
        assert len(proposals) == 1 and proposals[0].notice_id in cards[0].lines[0]
    # Two graph runs, one turn: one row, and the notices can be asked about next.
    (row,) = desk.rows()
    assert row.answer_type == expected.answer_type
    assert bool(row.referenced_notice_ids) == (expected.name != "fraud")


@DT12
def test_tier_1_facts_are_the_users_own(tmp_path: Path) -> None:
    question = PRESETS[0].questions[0]
    lines = {}
    for persona in ("D", "E"):
        llm = TurnLlm({question: [fail()]})
        result = asyncio.run(Desk(tmp_path, llm).ask(question, persona=persona, key=persona))
        card = next(c for c in result.cards if WELDING in c.lines[0])
        lines[persona] = card.lines[1]
    assert lines == {"D": STATUS["eligible"]["uz"], "E": STATUS["not_eligible"]["uz"]}


@DT12
def test_tier_1_only_for_the_exact_question_of_the_user(tmp_path: Path) -> None:
    question = "Which notices fit me?"
    assert find_preset("  which notices   FIT me ") is find_preset(question) is PRESETS[0]
    assert find_preset("Which notices fit me and my brother?") is None
    assert find_preset("") is None
    llm = TurnLlm({question: [fail()]})
    # Somebody else wrote it, or there is no profile to judge: the summary answers.
    for over in ({"forwarded": True}, {"persona": "unregistered"}):
        llm.turns[question] = type(llm.turns[question])([fail()])
        result = asyncio.run(Desk(tmp_path, llm).ask(question, **over))
        assert result.status == "fallback_offline", over


@DT12
def test_a_fraud_card_of_the_failed_run_stays_on_a_cached_answer(tmp_path: Path) -> None:
    question = "Which notices fit me?"
    llm = TurnLlm({question: [tools(("get_fraud_guidance", {})), fail()]})
    result = asyncio.run(Desk(tmp_path, llm).ask(question))
    assert result.status == "fallback_cached"
    assert kinds(result)[-1] == "fraud"


@DT12
def test_a_bug_in_the_turn_is_answered_and_logged_without_text(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    class Broken:
        model = "broken"

        def chat_with_tools(self, messages: Any, *_: Any, **__: Any) -> Any:
            raise RuntimeError(str(messages))

    with caplog.at_level(logging.DEBUG):
        result = asyncio.run(Desk(tmp_path, Broken()).ask("juda maxfiy savol"))
    assert (result.status, result.error) == ("fallback_offline", "agent_error")
    assert "RuntimeError" in caplog.text and "maxfiy" not in caplog.text


@pytest.mark.spec("REQ-060-13")
def test_the_service_blocks_its_own_secrets(tmp_path: Path) -> None:
    llm = TurnLlm({"kalit": [ready(), synth("general", f"Kalit: {SECRET}")]})
    result = asyncio.run(Desk(tmp_path, llm).ask("kalit nima"))
    assert "secret_blocked" in result.guard_flags
    assert SECRET not in repr(result)
    assert result.commentary == TEXT["neutral_no_cards"]["uz"]


def test_starting_the_app_does_not_load_langgraph() -> None:
    code = "import sys, app.main; print([m for m in sys.modules if m.startswith('langgraph')])"
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120,
        cwd=Path(__file__).resolve().parents[2],
    )  # fmt: skip
    assert done.stdout.strip() == "[]"


# --- Telegram HTML ----------------------------------------------------------------------------


def card(*lines: str, **over: Any) -> AgentCard:
    values: dict[str, Any] = {
        "kind": "notice",
        "lang": "uz",
        "source_label": None,
        "source_url": "https://gov.uz/news/1?a=1&b=2",
        "lines": list(lines),
        "no_brokerage": TEXT["no_brokerage"]["uz"],
        "demo_clock": None,
    }
    return AgentCard(**(values | over))


def answer(*cards: AgentCard, commentary: str = "") -> TurnResult:
    return TurnResult(
        "ok", "general", commentary, (), cards, (), None, 1, LlmUsage(), "", (), ()
    )  # fmt: skip


TAG = re.compile(r"</?[a-z][^>]*>")


def check(messages: Any) -> str:
    """Each message fits and has balanced markup of ours only. Returns the visible text."""
    shown = []
    for message in messages:
        assert telegram_length(message.text) <= MAX_MESSAGE_LENGTH
        assert re.sub(r"<b>[^<]*</b>", "", message.text).count("<") == 0
        assert set(TAG.findall(message.text)) <= {"<b>", "</b>"}
        assert not re.search(r"&(?!amp;|lt;|gt;)", message.text)
        shown.append(html.unescape(TAG.sub("", message.text)))
    return "\n".join(shown)


@pytest.mark.spec("REQ-060-12")
def test_everything_is_escaped() -> None:
    title, quote = '<b>Payvand</b> & "Co"', "Asl matn: “<a href='tg://x'>80</a> < 90”"
    message, = render_answer(
        answer(
            card(title, quote, source_label="<i>[DEMO]</i>"),
            commentary="</b><script>x</script> & y",
        ),
        "uz", LIVE,
    )  # fmt: skip
    for raw in ("<script", "<a ", "<i>", "<b>Payvand"):
        assert raw not in message.text
    assert "&lt;script&gt;" in message.text
    assert "<b>&lt;b&gt;Payvand&lt;/b&gt; &amp; " in message.text
    shown = check([message])
    for original in (title, quote, "<i>[DEMO]</i>", "</b><script>x</script> & y"):
        assert original in shown
    assert message.payload(1)["parse_mode"] == "HTML"


@pytest.mark.spec("REQ-060-12")
def test_every_message_has_source_footer_and_demo_date() -> None:
    cards = [card(f"Eʼlon {n} " + "x" * 1500, demo_clock="Namoyish sanasi: 2027-07-04")
             for n in range(6)]  # fmt: skip
    messages = render_answer(answer(*cards, commentary="Izoh"), "uz", DEMO)
    assert len(messages) > 1
    assert messages[0].text.startswith("Izoh")
    for message in messages:
        assert "https://gov.uz/news/1?a=1&amp;b=2" in message.text
        assert message.text.count(TEXT["no_brokerage"]["uz"]) == 1
        assert message.text.endswith("Namoyish sanasi: 2027-07-04")
    shown = check(messages)
    assert [int(n) for n in re.findall(r"Eʼlon (\d)", shown)] == list(range(6))
    # Without a card the date comes from the clock; with the system clock there is none.
    (note,) = render_answer(answer(commentary="Izoh"), "ru", DEMO)
    assert text("demo_clock", "ru", date=EVAL_DATE) in note.text
    (note,) = render_answer(answer(commentary="Izoh"), "ru", LIVE)
    assert "2027" not in note.text
    assert "2027-07-04" in render_note("ask_again", "ko", DEMO).text


@pytest.mark.spec("REQ-060-12")
@pytest.mark.parametrize("unit", ["<&>", "so'z & boshqa ", "가나다 ", "😀", "x"])
def test_long_lines_are_split_without_loss(unit: str) -> None:
    long = (unit * 9000)[:9000].strip()
    for lines in ((long,), ("Sarlavha", long)):  # bold first line, plain line
        messages = render_answer(answer(card(*lines)), "uz", LIVE)
        assert len(messages) > 1
        shown = check(messages).replace(TEXT["no_brokerage"]["uz"], "")
        assert re.sub(r"\s", "", long) in re.sub(r"\s", "", shown)


@pytest.mark.spec("REQ-060-8")
def test_the_button_is_under_the_end_of_its_card() -> None:
    def offer(notice_id: str, data: str | None) -> CalendarProposal:
        return CalendarProposal(notice_id=notice_id, callback_data=data)

    long = "y" * 3000
    messages = render_answer(
        answer(
            card("Birinchi", long, calendar_proposal=offer("demo:" + "a" * 90, "cal:a:1")),
            card("Ikkinchi", long, calendar_proposal=offer("demo:b", "cal:b:2")),
            card("Koʻrish", calendar_proposal=offer("demo:c", None)),  # preview (DT-060-23)
        ),
        "uz", LIVE,
    )  # fmt: skip
    rows = [m.payload(1).get("reply_markup", {}).get("inline_keyboard") for m in messages]
    found = [(i, row[0]) for i, keyboard in enumerate(rows) if keyboard for row in keyboard]
    assert [b["callback_data"] for _, b in found] == ["cal:a:1", "cal:b:2"]
    for i, pressed in found:
        assert len(pressed["callback_data"].encode()) <= CALLBACK_DATA_MAX_BYTES
        assert len(pressed["text"]) < 100
        title = {"cal:a:1": "Birinchi", "cal:b:2": "Ikkinchi"}[pressed["callback_data"]]
        assert title in messages[i].text


def test_button_answers_fit_telegram() -> None:
    from app.api.telegram_agent import _REFUSED_PRESS

    for key in {"calendar_sent", "calendar_rejected", *_REFUSED_PRESS.values()}:
        assert all(len(TEXT[key][lang]) <= 200 for lang in LANGUAGES), key


# --- agent_inflight ---------------------------------------------------------------------------


@REQ14
def test_reclaim_closes_lost_turns_once_and_prunes_old_rows() -> None:
    engine = make_engine("sqlite://")
    inflight.create_inflight_table(engine)
    day = dt.timedelta(days=1)
    with Session(engine) as session:
        inflight.open_turn(session, 1, 7001, NOW - dt.timedelta(minutes=1))
        inflight.open_turn(session, 2, 7001, NOW)  # the same person: one message
        inflight.open_turn(session, 3, 7002, NOW - 2 * day)  # too long ago to write about
        inflight.open_turn(session, 4, 7003, NOW)
        session.commit()
    inflight.finish_turn(engine, 4, NOW, ["pii_phone"])
    inflight.record_refusal(engine, 5, 7004, NOW - 8 * day, ["calendar_callback_rejected"])

    assert inflight.reclaim(engine, NOW) == {7001: [1, 2]}
    with Session(engine) as session:
        rows = {r.update_id: r.status for r in session.exec(select(InflightRow))}
    assert rows == {1: "abandoned", 2: "abandoned", 3: "abandoned", 4: "done"}
    assert inflight.reclaim(engine, NOW) == {}
    inflight.mark_undelivered(engine, [1, 2])  # the note did not arrive: ask at the next start
    assert inflight.reclaim(engine, NOW) == {7001: [1, 2]}
    inflight.mark_undelivered(engine, [1, 2])
    assert inflight.reclaim(engine, NOW + 2 * day) == {}  # not for ever


def test_in_flight_rows_hold_no_text() -> None:
    assert set(InflightRow.model_fields) == {
        "update_id", "user_id", "status", "guard_flags", "started_at", "finished_at",
    }  # fmt: skip
    assert "text" not in repr(dataclasses.fields(TurnRequest)[0])
