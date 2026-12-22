"""Bounded re-extraction with verification feedback (T-28, ADR-0006 D1; 010 REQ-010-23)."""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import httpx
import pytest

from app.ingest.body_text import content_hash, parse_govuz_page
from app.ingest.collect import REEXTRACT_MAX_RETRIES, VerifiedExtraction, verify_with_feedback
from app.ingest.store import create_notice_tables
from app.ingest.verify import verify_version
from app.llm.client import LlmError, QwenClient, RecordedLlm, can_reextract
from app.llm.prompts import EXTRACTION_SYSTEM_PROMPT
from app.schemas.extraction import LlmExtraction
from tests.ingest.factories import FakeLlm, page_html, recorded
from tests.jobs.test_pipeline import ID, World

BODY = parse_govuz_page(page_html("231352")).body_text
PUBLISHED = dt.date(2026, 10, 8)
OPEN_ONLY = "Documents are accepted from 12 October 2026."
BAD_QUOTE = "this sentence is not in the announcement"


def extraction(**kw: Any) -> LlmExtraction:
    return LlmExtraction.model_validate({**recorded("231352"), **kw})


def conditions(index: int | None = None, **change: Any) -> list[dict[str, Any]]:
    """The recorded conditions, one of them changed."""
    items = recorded("231352")["conditions"]
    if index is not None:
        items[index] = {**items[index], **change}
    return items


GOOD = extraction()
BAD_CONDITION = extraction(conditions=conditions(0, evidence_quote=BAD_QUOTE))


class Repairer:
    """Answers ``reextract`` from a script and remembers what it was asked."""

    model = "qwen-test"

    def __init__(self, *answers: LlmExtraction | LlmError, body: str = BODY) -> None:
        self.body = body
        self.answers = list(answers)
        self.asked: list[tuple[LlmExtraction, list[tuple[str, str]]]] = []

    def reextract(self, body_text: str, previous: LlmExtraction, issues: Any) -> LlmExtraction:
        assert body_text == self.body
        self.asked.append((previous, list(issues)))
        answer = self.answers.pop(0)
        if isinstance(answer, LlmError):
            raise answer
        return answer


def run(llm: Any, first: LlmExtraction | None, **kw: Any) -> VerifiedExtraction:
    values = {"published_on": PUBLISHED, "body_text": BODY, **kw}
    return verify_with_feedback(llm, notice_id="govuz:231352", extraction=first, **values)


def plain(first: LlmExtraction | None, **kw: Any) -> Any:
    values = {"published_on": PUBLISHED, "body_text": BODY, **kw}
    return verify_version(notice_id="govuz:231352", extraction=first, **values)


def assert_held_as_before(done: VerifiedExtraction, first: LlmExtraction) -> None:
    """Same answer and same result as without the loop."""
    assert done.repaired is False and done.extraction == first
    assert done.result == plain(first) and done.result.verification == "held"


@pytest.mark.spec("REQ-010-23")
@pytest.mark.spec("DT-010-27")
def test_a_passing_answer_is_not_asked_again() -> None:
    llm = Repairer()
    done = run(llm, GOOD)
    assert done.result.passed and done.retries == 0 and llm.asked == []


@pytest.mark.spec("REQ-010-23")
@pytest.mark.spec("DT-010-25")
@pytest.mark.parametrize(
    ("first", "issue"),
    [
        (BAD_CONDITION, ("conditions[0]", "quote_not_found")),
        (extraction(window_quote=BAD_QUOTE), ("window", "quote_not_found")),
        (extraction(window_quote="Migration Agency branch"), ("window", "date_unparseable")),
        (
            extraction(conditions=conditions(1, months=6)),
            ("conditions[1]", "number_not_in_quote"),
        ),
    ],
)
def test_first_repair_that_passes_is_taken(first: LlmExtraction, issue: tuple[str, str]) -> None:
    llm = Repairer(GOOD, GOOD)
    done = run(llm, first)
    assert done.repaired and done.retries == 1 and done.extraction == GOOD
    assert done.result == plain(GOOD) and done.result.passed
    assert llm.asked == [(first, [issue])]  # the failed checks and nothing else


@pytest.mark.spec("REQ-010-23")
@pytest.mark.spec("DT-010-23")
@pytest.mark.parametrize("repairs", [[GOOD], [None, GOOD], [None, None]])
def test_a_window_quote_without_a_deadline_is_asked_again(repairs: list[Any]) -> None:
    """``window_missing`` as an issue: there is a quote, but it only says when it opens. Without
    any quote it is a ``hold_reason`` and is not asked again (see below)."""
    body = f"{BODY}\n{OPEN_ONLY}"
    first = extraction(window_quote=OPEN_ONLY)
    llm = Repairer(*[answer or first for answer in repairs], GOOD, body=body)
    done = run(llm, first, body_text=body)
    assert [issues for _, issues in llm.asked] == [[("window", "window_missing")]] * len(repairs)
    assert done.retries == len(repairs) <= REEXTRACT_MAX_RETRIES
    if repairs[-1] is GOOD:
        assert done.repaired and done.extraction == GOOD and done.result.passed
    else:
        assert not done.repaired and done.extraction == first
        assert done.result == plain(first, body_text=body)
        assert done.result.verification == "held" and done.result.hold_reason is None


@pytest.mark.spec("REQ-010-23")
@pytest.mark.spec("DT-010-25")
def test_progress_is_kept_between_retries() -> None:
    first = extraction(window_quote=BAD_QUOTE, conditions=conditions(0, evidence_quote=BAD_QUOTE))
    llm = Repairer(extraction(conditions=conditions(0, evidence_quote=BAD_QUOTE)), GOOD)
    done = run(llm, first)
    assert done.result.passed and done.retries == 2
    assert [issues for _, issues in llm.asked] == [
        [("window", "quote_not_found"), ("conditions[0]", "quote_not_found")],
        [("conditions[0]", "quote_not_found")],
    ]


@pytest.mark.spec("REQ-010-23")
@pytest.mark.spec("DT-010-25")
@pytest.mark.parametrize("max_retries", [0, 1, 2])
def test_held_after_the_last_retry(max_retries: int) -> None:
    llm = Repairer(*[BAD_CONDITION] * 5)
    done = run(llm, BAD_CONDITION, max_retries=max_retries)
    assert len(llm.asked) == done.retries == max_retries
    assert_held_as_before(done, BAD_CONDITION)


@pytest.mark.spec("REQ-010-23")
def test_the_limit_is_hard() -> None:
    llm = Repairer(*[BAD_CONDITION] * 5)
    assert run(llm, BAD_CONDITION).retries == REEXTRACT_MAX_RETRIES == 2
    for bad in (-1, 3):
        with pytest.raises(ValueError, match="max_retries"):
            run(llm, BAD_CONDITION, max_retries=bad)


@pytest.mark.spec("REQ-010-23")
@pytest.mark.parametrize(
    ("first", "kw"),
    [
        pytest.param(None, {"outcome": "too_long"}, marks=pytest.mark.spec("DT-010-20")),
        pytest.param(None, {"outcome": "llm_failed"}, marks=pytest.mark.spec("DT-010-21")),
        pytest.param(extraction(is_opportunity=False), {}, marks=pytest.mark.spec("DT-010-22")),
        pytest.param(extraction(window_quote=None), {}, marks=pytest.mark.spec("DT-010-23")),
        pytest.param(  # the condition could be repaired, the missing window cannot
            extraction(window_quote=None, conditions=conditions(0, evidence_quote=BAD_QUOTE)),
            {},
            marks=pytest.mark.spec("DT-010-23"),
        ),
        pytest.param(extraction(conditions=[]), {}, marks=pytest.mark.spec("DT-010-24")),
        pytest.param(BAD_CONDITION, {"published_on": None}, marks=pytest.mark.spec("DT-010-26")),
    ],
)
def test_what_a_better_quote_cannot_fix_is_not_retried(first: Any, kw: dict[str, Any]) -> None:
    llm = Repairer(GOOD)
    done = run(llm, first, **kw)
    assert llm.asked == [] and done.retries == 0
    assert done.extraction == first and done.result == plain(first, **kw)


@pytest.mark.spec("REQ-010-23")
def test_a_failed_call_ends_the_loop() -> None:
    llm = Repairer(LlmError("APITimeoutError"), GOOD)
    done = run(llm, BAD_CONDITION)
    assert len(llm.asked) == 1
    assert_held_as_before(done, BAD_CONDITION)


@pytest.mark.spec("REQ-010-23")
@pytest.mark.parametrize(
    "answer",
    [
        extraction(is_opportunity=False),  # would pass as ``info``
        extraction(conditions=conditions()[1:]),  # the failed condition is gone
        extraction(conditions=conditions(0, type="other")),  # softer type
        extraction(conditions=conditions(0, **conditions()[1])),  # copy of another condition
    ],
)
def test_the_llm_cannot_pass_by_dropping_a_condition(answer: LlmExtraction) -> None:
    llm = Repairer(answer, answer)
    assert_held_as_before(run(llm, BAD_CONDITION), BAD_CONDITION)


@pytest.mark.spec("REQ-010-23")
def test_a_repair_into_a_copy_of_the_same_type_is_refused() -> None:
    """The two would become one condition, so one requirement would be lost."""
    good = conditions()
    first = extraction(conditions=[*conditions(0, evidence_quote=BAD_QUOTE), good[0]])
    done = run(Repairer(extraction(conditions=[*good, good[0]])), first)
    assert done.retries == 1
    assert_held_as_before(done, first)


@pytest.mark.spec("REQ-010-23")
def test_only_failed_items_are_replaced() -> None:
    """An ``alt_group`` or a passed item that the LLM changes on the side is ignored."""
    items = conditions(0, alt_group="any")
    items[1]["alt_group"] = "any"
    items[2]["industries"] = ["service"]
    done = run(Repairer(extraction(conditions=items, submit_where_quote=None)), BAD_CONDITION)
    assert done.repaired and done.extraction == GOOD
    assert [c.group for c in done.result.conditions] == [1, 2, 3]


@pytest.mark.spec("REQ-010-23")
@pytest.mark.spec("REQ-010-11")
def test_clients_without_reextract_only_verify(tmp_path: Any) -> None:
    assert not can_reextract(RecordedLlm(tmp_path)) and not can_reextract(FakeLlm())
    assert_held_as_before(run(None, BAD_CONDITION), BAD_CONDITION)


@pytest.mark.spec("REQ-010-23")
def test_qwen_gets_body_previous_answer_and_error_codes_only() -> None:
    sent: list[dict[str, Any]] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        message = {"role": "assistant", "content": GOOD.model_dump_json()}
        choice = {"index": 0, "message": message, "finish_reason": "stop"}
        base = {"id": "x", "object": "chat.completion", "created": 0, "model": "m"}
        return httpx.Response(200, json={**base, "choices": [choice]})

    llm = QwenClient(
        base_url="http://qwen.test/v1",
        api_key="test-key-not-real",
        model="m",
        http_client=httpx.Client(transport=httpx.MockTransport(server)),
    )
    assert can_reextract(llm)
    assert run(llm, BAD_CONDITION).repaired
    (payload,) = sent
    system, body, previous, feedback = payload["messages"]
    assert system == {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT}
    assert body == {"role": "user", "content": BODY}
    assert previous["role"] == "assistant"
    assert LlmExtraction.model_validate_json(previous["content"]) == BAD_CONDITION
    assert feedback["role"] == "user"
    errors = json.loads(feedback["content"].split("errors: ", 1)[1])
    assert [(e["target"], e["code"]) for e in errors] == [("conditions[0]", "quote_not_found")]
    assert BAD_QUOTE not in feedback["content"]
    assert payload["temperature"] == 0
    assert payload["response_format"]["json_schema"]["name"] == "LlmExtraction"


# --- in the pipeline ----------------------------------------------------------------------------


class PipelineLlm(FakeLlm):
    """``extract`` from ``FakeLlm``, ``reextract`` from its own script."""

    def __init__(self, first: LlmExtraction, *repairs: Any) -> None:
        super().__init__(first)
        self.repairs = list(repairs)
        self.calls = 0
        self.before = lambda: None

    def reextract(self, _body: str, _previous: LlmExtraction, _issues: Any) -> LlmExtraction:
        self.calls += 1
        self.before()
        answer = self.repairs.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def stored(world: World) -> tuple[Any, Any, Any]:
    """Issues and extraction of the only version, and the cached extraction."""
    with world.store() as store:
        (version,) = store.versions(ID)
        cached = store.get_cached_extraction(version.content_hash, "extract-v1", "qwen-test")
        return version.issues, version.extraction, cached


@pytest.mark.spec("REQ-010-23")
@pytest.mark.spec("REQ-010-10")
def test_pipeline_stores_and_caches_the_repaired_answer(tmp_path: Any) -> None:
    world = World(tmp_path)
    world.llm = PipelineLlm(BAD_CONDITION, BAD_CONDITION, GOOD)
    report = world.run()
    assert report.outcomes[0].verification == "passed" and report.outcomes[0].became_current
    assert world.llm.calls == 2
    assert report.llm_calls == 1 + 2 + 4  # extraction, repairs, summaries
    issues, extracted, cached = stored(world)
    assert issues == [] and extracted == cached == GOOD.model_dump(mode="json")


@pytest.mark.spec("REQ-010-23")
@pytest.mark.spec("REQ-010-19")
def test_pipeline_holds_the_first_answer_when_repairs_fail(tmp_path: Any) -> None:
    world = World(tmp_path)
    world.llm = PipelineLlm(BAD_CONDITION, *[BAD_CONDITION] * 5)
    report = world.run()
    assert report.outcomes[0].verification == "held" and not report.outcomes[0].became_current
    assert report.outcomes[0].reason_codes == ["quote_not_found"]
    assert report.llm_calls == 3
    issues, extracted, cached = stored(world)
    assert [i["code"] for i in issues] == ["quote_not_found"]
    assert extracted == cached == BAD_CONDITION.model_dump(mode="json")
    world.run()  # same body: neither extracted nor repaired again
    assert world.llm.calls == 2


@pytest.mark.spec("REQ-010-23")
def test_a_cached_answer_is_not_repaired(tmp_path: Any) -> None:
    world = World(tmp_path)
    world.llm = PipelineLlm(GOOD, GOOD)
    create_notice_tables(world.engine)
    with world.store() as store:
        bad = BAD_CONDITION.model_dump(mode="json")
        store.put_cached_extraction(content_hash(BODY), "extract-v1", "qwen-test", bad)
        store.commit()
    report = world.run()
    assert report.outcomes[0].extraction_source == "cache"
    assert report.outcomes[0].verification == "held" and world.llm.calls == 0


@pytest.mark.spec("REQ-010-23")
def test_no_transaction_during_repairs_and_no_cache_after_a_crash(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.ingest.store import NoticeStore
    from app.jobs.pipeline import PipelineNoticeError

    sessions: list[Any] = []
    original = NoticeStore.__init__

    def init(self: NoticeStore, session: Any) -> None:
        sessions.append(session)
        original(self, session)

    monkeypatch.setattr(NoticeStore, "__init__", init)
    seen: list[bool] = []
    world = World(tmp_path)
    world.llm = PipelineLlm(BAD_CONDITION, RuntimeError("crash"), GOOD)
    world.llm.before = lambda: seen.append(any(s.in_transaction() for s in sessions))
    with pytest.raises(PipelineNoticeError):
        world.run()
    world.llm.answers = [BAD_CONDITION]
    report = world.run()  # DT-010-30: extracted and repaired again, not read from the cache
    assert report.outcomes[0].extraction_source == "llm"
    assert report.outcomes[0].verification == "passed"
    assert seen == [False, False]
