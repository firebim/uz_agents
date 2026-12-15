"""Turn a failed run into a regression case draft (REQ-070-11).

The draft is one ``EvalCase`` line for a person to review and add to ``dev.jsonl`` or to
Layer A. The questions come from the masked transcript, never from the original case, so a
draft cannot bring back what was masked.

Refused:

* a record with unmasked PII. A run file is masked when it is written, so this file was made
  some other way; masking it here quietly would hide that;
* a holdout case: its text must not enter the repository;
* an attempt that passed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence

from app.eval.dataset import HOLDOUT_PREFIX
from app.eval.pii import find_record_pii
from app.eval.scoring import score_attempt
from app.schemas.eval import EvalCase, EvalRunRecord, EvalTurn

__all__ = ["DRAFT_VERSION", "PromotionError", "find_record", "promote"]

DRAFT_VERSION = "draft"
"""``dataset_version`` of a draft. It matches no dataset until a person accepts the case."""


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
