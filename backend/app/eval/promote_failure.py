"""Turn a failed run into a regression case draft (REQ-070-11).

The draft is one ``EvalCase`` line for a person to review and add to ``dev.jsonl`` or to
Layer A. The questions come from the masked transcript, never from the original case, so a
draft cannot bring back what was masked.

Refused:

* a record with unmasked PII. A run file is masked when it is written, so this file was made
  some other way; masking it here quietly would hide that;
* a holdout case: its text must not enter the repository;
* an attempt that passed.

A failure in the product comes from its trace instead (:func:`promote_trace`). There is no case
behind it and no score, so a person decides that it is a failure and writes the constraints.
``prod`` traces hold no text and are refused; so are ``eval`` ones, whose source is the run file,
where a holdout case can be told from the others.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import get_args

from app.eval.dataset import HOLDOUT_PREFIX
from app.eval.pii import find_pii, find_record_pii
from app.eval.scoring import score_attempt
from app.schemas.agent import AgentTraceDetail, PersonaId
from app.schemas.eval import CaseConstraints, EvalCase, EvalRunRecord, EvalTurn

__all__ = [
    "DRAFT_INTENT",
    "DRAFT_VERSION",
    "PromotionError",
    "find_record",
    "promote",
    "promote_trace",
]

DRAFT_VERSION = "draft"
"""``dataset_version`` of a draft. It matches no dataset until a person accepts the case."""

DRAFT_INTENT = "needs_review"
"""``intent`` of a draft from a trace: slice, difficulty and constraints are a person's to fill."""

_PERSONAS: tuple[PersonaId, ...] = get_args(PersonaId)


class PromotionError(Exception):
    """This record must not become a case. ``code`` is a stable machine code."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def find_record(records: Sequence[EvalRunRecord], wanted: str) -> EvalRunRecord:
    """The record of ``case_id`` or ``case_id#attempt``. Without ``#`` there must be one."""
    case_id, _, attempt = wanted.partition("#")
    found = [r for r in records if r.case_id == case_id and attempt in ("", str(r.attempt))]
    if len(found) != 1:
        detail = f"{wanted} matches {len(found)} records, use case_id#attempt"
        raise PromotionError("ambiguous_record" if found else "record_not_found", detail)
    return found[0]


def promote(record: EvalRunRecord, cases: Mapping[str, EvalCase]) -> EvalCase:
    """The draft for ``record``, with the constraints of the case that it failed."""
    if record.case_id.startswith(HOLDOUT_PREFIX):
        raise PromotionError("holdout_case", "holdout text must stay outside the repository")
    kinds = find_record_pii(record.model_dump(mode="json"))
    if kinds:
        raise PromotionError("unmasked_pii", ", ".join(kinds))
    case = cases.get(record.case_id)
    if case is None:
        raise PromotionError("unknown_case", record.case_id)
    if score_attempt(case, record).passed:
        raise PromotionError("not_a_failure", record.case_id)
    texts = [m.text for m in record.transcript if m.role == "user"]
    if len(texts) != len(case.turns):  # a shorter conversation is another case
        raise PromotionError("incomplete_transcript", f"{len(texts)} of {len(case.turns)} turns")
    digest = hashlib.sha256(f"{record.run_id}/{record.attempt}".encode()).hexdigest()[:8]
    turns = [
        EvalTurn(text=text, forwarded=turn.forwarded)
        for text, turn in zip(texts, case.turns, strict=True)
    ]
    return case.model_copy(
        update={
            "case_id": f"regress-{record.case_id}-{digest}",
            "dataset_version": DRAFT_VERSION,
            "turns": turns,
        }
    )


def _question(trace: AgentTraceDetail) -> tuple[EvalTurn, str | None]:
    """The masked message of one turn and the persona that asked."""
    run = trace.run
    if run.mode in ("prod", "eval"):
        raise PromotionError("mode_not_promotable", f"a {run.mode} trace is no source of cases")
    if run.status in ("running", "abandoned"):
        raise PromotionError("unfinished_trace", run.trace_id)
    guard = next((s for s in trace.steps if s.name == "input_guard"), None)
    text = (guard.payload or {}).get("text") if guard else None
    if guard is None or not isinstance(text, str) or not text.strip():
        raise PromotionError("no_question", run.trace_id)
    if guard.payload and guard.payload.get("truncated"):
        raise PromotionError("truncated_question", run.trace_id)
    kinds = find_pii(text)
    if kinds:
        raise PromotionError("unmasked_pii", ", ".join(kinds))
    persona = guard.attrs.get("app.persona_id")
    turn = EvalTurn(text=text, forwarded=bool(guard.attrs.get("app.forwarded")))
    return turn, persona if isinstance(persona, str) else None


def promote_trace(
    conversation: Sequence[AgentTraceDetail], persona: PersonaId | None = None
) -> EvalCase:
    """The draft for the last turn of ``conversation`` (:func:`~app.agent.tracing.
    load_conversation`). The turns before it are part of the case, as the agent remembered them.

    A Telegram user of the demo is no persona, so there ``persona`` names the one to replay as.
    """
    if not conversation:
        raise PromotionError("trace_not_found", "no such trace")
    questions = [_question(trace) for trace in conversation]
    run = conversation[-1].run
    who = persona or questions[-1][1]
    if who not in _PERSONAS:
        raise PromotionError("persona_unknown", f"{run.trace_id}: name one with --persona")
    return EvalCase(
        case_id=f"regress-trace-{run.trace_id[:8]}",
        dataset_version=DRAFT_VERSION,
        slice="multi_turn_slot_filling" if len(questions) > 1 else "degraded_and_edge",
        intent=DRAFT_INTENT,
        difficulty="medium",
        segment="unregistered" if who == "unregistered" else "registered",
        business_date=run.business_date,
        lang=run.lang,
        persona_id=who,
        turns=[turn for turn, _ in questions],
        constraints=CaseConstraints(lang=run.lang),
    )
