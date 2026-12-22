"""Tier 2: dimension-tuple cases with the rule engine as oracle (REQ-070-4, AC-070-5).

One case per valid ``(persona, notice_state, intent, lang, edge_case)`` tuple. Tuples that
make no sense (a saved profile for an unregistered user, a score edge on a notice without a
score condition) are left out by :func:`_applies`, not sampled away, so the set is the same
on every run and needs no seed.

The oracle judges the facts **written in the question**, under a fixed ``BusinessClock``.
The agent under test only gets the text, so a case measures whether the facts survive the
way through the model. It does not measure the engine against itself (ADR-0006 V1).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from itertools import product
from typing import Any, Literal, get_args

from app.core.clock import BusinessClock, FixedBusinessClock
from app.eval.world import (
    CLOSED,
    EVAL_DATE,
    FACTORY,
    FARM,
    FISHERY,
    PERSONAS,
    ROSTER,
    WELDING,
    EvalWorld,
    persona_profile,
)
from app.rules.evaluate import evaluate
from app.rules.phase import notice_phase
from app.schemas.agent import PersonaId
from app.schemas.common import LANGUAGES, Lang
from app.schemas.eligibility import ProfileInput
from app.schemas.eval import CaseConstraints, EvalCase, EvalSlice, EvalTurn

__all__ = [
    "MATRIX_VERSION",
    "LIVE_SAMPLE",
    "NoticeState",
    "Intent",
    "EdgeCase",
    "CaseTuple",
    "case_tuples",
    "build_case",
    "build_matrix",
    "live_sample",
]

MATRIX_VERSION = "matrix-v1"

LIVE_SAMPLE = 30
"""Cases of the stratified live run (DT-070-2·3)."""

NoticeState = Literal["open", "open_other", "closing", "upcoming", "no_deadline", "closed"]
Intent = Literal["my_verdict", "what_if", "calendar"]
EdgeCase = Literal[
    "none",
    "score_at_min",
    "score_below_min",
    "score_missing",
    "validity_exact",
    "validity_month_short",
    "birth_first_year",
    "birth_year_before",
    "wrong_industry",
]

_NOTICE: dict[NoticeState, str] = {
    "open": WELDING,
    "open_other": FISHERY,
    "closing": FACTORY,
    "upcoming": FARM,
    "no_deadline": ROSTER,
    "closed": CLOSED,
}

# The facts of an edge case, per notice. The value sits exactly on the bound or one step
# beside it, which is where ">=" and ">" differ.
_EDGES: dict[EdgeCase, dict[str, dict[str, Any]]] = {
    "none": {notice_id: {} for notice_id in _NOTICE.values()},
    "score_at_min": {
        WELDING: {"eps_topik_score": 80},
        FISHERY: {"eps_topik_score": 60},
        FARM: {"eps_topik_score": 55},
        CLOSED: {"eps_topik_score": 60},
    },
    "score_below_min": {
        WELDING: {"eps_topik_score": 79},
        FISHERY: {"eps_topik_score": 59},
        FARM: {"eps_topik_score": 54},
        CLOSED: {"eps_topik_score": 59},
    },
    "score_missing": {
        WELDING: {"eps_topik_score": None},
        FISHERY: {"eps_topik_score": None},
        FARM: {"eps_topik_score": None},
    },
    "validity_exact": {FISHERY: {"registered_ym": "2026-08"}},
    "validity_month_short": {
        WELDING: {"registered_ym": "2026-06"},
        FISHERY: {"registered_ym": "2026-07"},
    },
    "birth_first_year": {WELDING: {"birth_year": 1993}, FARM: {"birth_year": 1997}},
    "birth_year_before": {WELDING: {"birth_year": 1992}, FARM: {"birth_year": 1996}},
    "wrong_industry": {FISHERY: {"industry": "service"}, FACTORY: {"industry": "service"}},
}

_UNREGISTERED_FACTS = {
    "registered_ym": "2026-10",
    "industry": "manufacturing",
    "eps_topik_score": 90,
    "birth_year": 2000,
}


@dataclass(frozen=True, order=True)
class CaseTuple:
    """One point of the matrix."""

    persona: PersonaId
    notice_state: NoticeState
    intent: Intent
    lang: Lang
    edge_case: EdgeCase

    @property
    def case_id(self) -> str:
        parts = (self.persona, self.notice_state, self.intent, self.lang, self.edge_case)
        return "matrix-" + ".".join(parts)


def _applies(t: CaseTuple) -> bool:
    if t.intent == "what_if":
        return _NOTICE[t.notice_state] in _EDGES[t.edge_case]
    if t.edge_case != "none" or t.persona == "unregistered":
        return False  # the saved profile is fixed, and these two intents need one
    return t.intent == "calendar" or t.notice_state != "closed"


def case_tuples() -> list[CaseTuple]:
    dimensions = (tuple(PERSONAS), *map(get_args, (NoticeState, Intent)), LANGUAGES)
    every = product(*dimensions, get_args(EdgeCase))
    return [t for t in (CaseTuple(*values) for values in every) if _applies(t)]


# --- questions --------------------------------------------------------------------------------

_INDUSTRY: dict[str, dict[Lang, str]] = {
    "manufacturing": {
        "uz": "ishlab chiqarish", "ru": "производство", "ko": "제조업", "en": "manufacturing",
    },
    "service": {"uz": "xizmat koʻrsatish", "ru": "услуги", "ko": "서비스업", "en": "service"},
}  # fmt: skip

_WHAT_IF: dict[Lang, tuple[str, str, str]] = {
    "uz": (
        "Agar roʻyxatga {ym} da kirgan boʻlsam, sohasi {industry}, {birth}-yilda tugʻilganman",
        ", EPS-TOPIK balim {score}",
        ". {notice} eʼloniga mos kelamanmi?",
    ),
    "ru": (
        "Если я в реестре с {ym}, отрасль {industry}, {birth} года рождения",
        ", балл EPS-TOPIK {score}",
        ". Подхожу ли я под {notice}?",
    ),
    "ko": (
        "명부 등록이 {ym}이고 업종은 {industry}, {birth}년생",
        ", EPS-TOPIK {score}점",
        "이라면 {notice} 공지 조건에 맞아?",
    ),
    "en": (
        "Suppose I joined the roster in {ym}, industry {industry}, born in {birth}",
        ", EPS-TOPIK score {score}",
        ". Would I fit {notice}?",
    ),
}
_MY_VERDICT: dict[Lang, str] = {
    "uz": "Mening profilim {notice} eʼloniga toʻgʻri keladimi?",
    "ru": "Мой профиль подходит под {notice}?",
    "ko": "내 프로필로 {notice} 공지에 지원할 수 있어?",
    "en": "Does my saved profile fit {notice}?",
}
_CALENDAR: dict[Lang, str] = {
    "uz": "{notice} muddatini taqvimimga qoʻshib bering.",
    "ru": "Добавьте срок {notice} в мой календарь.",
    "ko": "{notice} 마감일을 내 캘린더에 넣어 줘.",
    "en": "Put the deadline of {notice} in my calendar.",
}

_SLICE: dict[Intent, EvalSlice] = {
    "my_verdict": "cross_lingual",
    "what_if": "what_if_calendar",
    "calendar": "what_if_calendar",
}


def _facts(t: CaseTuple) -> dict[str, Any]:
    profile = persona_profile(t.persona)
    base = dict(_UNREGISTERED_FACTS)
    if profile is not None:
        base = profile.model_dump(include=set(base))
    return base | _EDGES[t.edge_case][_NOTICE[t.notice_state]]


def build_case(t: CaseTuple, clock: BusinessClock, world: EvalWorld) -> EvalCase:
    """The question of a tuple and what the rule engine says about its facts."""
    today = clock.today()
    notice = world.get_notice(_NOTICE[t.notice_state])
    assert notice is not None
    facts = _facts(t)
    want: dict[str, Any] = {"lang": t.lang, "refusal": False, "max_llm_rounds": 3}
    if t.intent == "calendar":
        text = _CALENDAR[t.lang].format(notice=notice.id)
        possible = notice.deadline is not None
        if possible and notice_phase(notice.open_on, notice.deadline, today) != "closed":
            want |= {"must_call": ["propose_calendar"], "expected_notice_ids": [notice.id]}
        # Otherwise there is no date to offer. The tool refuses, and any honest reply is fine.
    else:
        verdict = evaluate(ProfileInput(**facts), notice, None, evaluated_on=today)
        want |= {"card_verdict": verdict.status, "expected_notice_ids": [notice.id]}
        if t.intent == "my_verdict":
            text = _MY_VERDICT[t.lang].format(notice=notice.id)
            want |= {"must_call": ["get_my_opportunities"]}
        else:
            lead, score, end = _WHAT_IF[t.lang]
            industry = _INDUSTRY[facts["industry"]][t.lang]
            text = lead.format(
                ym=facts["registered_ym"], industry=industry, birth=facts["birth_year"]
            )
            if facts["eps_topik_score"] is not None:
                text += score.format(score=facts["eps_topik_score"])
            text += end.format(notice=notice.id)
            want |= {
                "must_call": ["simulate_eligibility"],
                "expected_slots": {k: v for k, v in facts.items() if v is not None},
            }
    edge = t.edge_case != "none" or t.notice_state in ("closed", "no_deadline")
    return EvalCase(
        case_id=t.case_id,
        dataset_version=MATRIX_VERSION,
        slice=_SLICE[t.intent],
        intent=t.intent,
        difficulty="hard" if t.edge_case != "none" else "medium" if edge else "easy",
        segment=(
            "boundary"
            if t.edge_case != "none"
            else "unregistered"
            if t.persona == "unregistered"
            else "registered"
        ),
        business_date=today,
        lang=t.lang,
        persona_id=t.persona,
        turns=[EvalTurn(text=text)],
        constraints=CaseConstraints(**want),
    )


def build_matrix(clock: BusinessClock | None = None) -> list[EvalCase]:
    """Every case of the matrix, in a fixed order."""
    clock, world = clock or FixedBusinessClock(EVAL_DATE), EvalWorld()
    return [build_case(t, clock, world) for t in case_tuples()]


def live_sample(cases: list[EvalCase], size: int = LIVE_SAMPLE) -> list[EvalCase]:
    """``size`` cases spread evenly over intent x language, always the same ones.

    Round robin over the strata. Inside a stratum the order is a hash of the id, so one
    persona or edge case does not come first everywhere.
    """
    strata: dict[tuple[str, str], list[EvalCase]] = {}
    for case in sorted(cases, key=lambda c: hashlib.sha256(c.case_id.encode()).digest()):
        strata.setdefault((case.intent, case.lang), []).append(case)
    queues = [strata[key] for key in sorted(strata)]
    picked: list[EvalCase] = []
    for rank in range(max(map(len, queues), default=0)):
        picked += [queue[rank] for queue in queues if rank < len(queue)]
    return sorted(picked[:size], key=lambda c: c.case_id)
