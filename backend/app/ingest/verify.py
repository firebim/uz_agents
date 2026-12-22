"""Verification of one extraction and the version's ``kind``/``verification`` (010 REQ-010-13~17).

Every quote of the ``LlmExtraction`` is checked against the body (DT-010-1~6); dates and
bounds are parsed by code from verified quotes only (DT-010-7~19); the version state comes
from DT-010-20~27. Only a ``passed`` version produces a ``NoticeForRules``.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Literal

from app.ingest.date_parse import (
    DateParseError,
    parse_anchor,
    parse_birth_bound,
    parse_window,
)
from app.ingest.quote_verify import MIN_DOCUMENT_QUOTE_CHARS, normalize, verify_quote
from app.schemas.common import SourceKind
from app.schemas.extraction import LlmCondition, LlmExtraction, VerificationIssue
from app.schemas.notice import (
    Condition,
    ConditionType,
    NoticeForRules,
    NoticeKind,
    Verification,
)

__all__ = [
    "MAX_BODY_CHARS",
    "ExtractOutcome",
    "VersionResult",
    "condition_id",
    "condition_params",
    "assign_groups",
    "verify_version",
    "RECOVERABLE_CODES",
    "recoverable_issues",
    "build_rules_input",
]

MAX_BODY_CHARS = 20_000
"""REQ-010-12: longer bodies are not sent to the LLM (``held``/``too_long``)."""

ExtractOutcome = Literal["ok", "too_long", "llm_failed"]


def condition_id(type_: str, params: dict[str, Any], evidence_quote: str) -> str:
    """``c`` + first 10 hex of SHA-256(type|params JSON|normalized quote) (010 §3.3)."""
    payload = (
        type_
        + "|"
        + json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "|"
        + normalize(evidence_quote)
    )
    return "c" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:10]


def _iso(value: dt.date | None) -> str | None:
    return value.isoformat() if value is not None else None


@dataclass
class _Checked:
    """One LLM condition after verification. ``params`` is ``None`` when it failed."""

    index: int
    source: LlmCondition
    params: dict[str, Any] | None
    code: str | None


def condition_params(
    cond: LlmCondition, normalized_body: str, published_on: dt.date | None
) -> tuple[dict[str, Any] | None, str | None]:
    """Verify one condition and build its 020 params. Returns ``(params, None)`` or
    ``(None, reason_code)``."""
    numbers: list[int] = []
    if cond.type in ("validity_after", "expiring_within_months") and cond.months is not None:
        numbers.append(cond.months)
    if cond.type == "min_score" and cond.min_score is not None:
        numbers.append(cond.min_score)
    check = verify_quote(cond.evidence_quote, normalized_body, numbers=numbers)
    if not check.ok:
        return None, check.code
    quote = cond.evidence_quote
    try:
        if cond.type == "validity_after":
            anchor = parse_anchor(quote, published_on, required=True, validity_months=cond.months)
            return {"anchor_date": _iso(anchor), "months": cond.months}, None
        if cond.type == "expiring_within_months":
            anchor = parse_anchor(quote, published_on, required=False)
            return {"anchor_date": _iso(anchor), "months": cond.months}, None
        if cond.type == "birth_year_range":
            born_from, born_to = parse_birth_bound(quote, published_on)
            return {"born_from": _iso(born_from), "born_to": _iso(born_to)}, None
    except DateParseError as exc:
        return None, exc.code
    if cond.type == "min_score":
        return {"min_score": cond.min_score}, None
    if cond.type == "industry":
        return {"industries": list(cond.industries or [])}, None
    return {}, None  # on_list, registration_pending, other


def assign_groups(alt_groups: list[str | None]) -> list[int]:
    """010 §3.3: ``null`` -> its own group; equal strings share one; numbered from 1."""
    numbers: dict[str, int] = {}
    out: list[int] = []
    next_group = 1
    for alt in alt_groups:
        if alt is None:
            out.append(next_group)
            next_group += 1
        elif alt in numbers:
            out.append(numbers[alt])
        else:
            numbers[alt] = next_group
            out.append(next_group)
            next_group += 1
    return out


@dataclass
class VersionResult:
    """``kind``/``verification`` and verified values of one version (DT-010-20~27)."""

    kind: NoticeKind | None
    verification: Verification
    hold_reason: str | None = None
    issues: list[VerificationIssue] = field(default_factory=list)
    open_on: dt.date | None = None
    deadline: dt.date | None = None
    deadline_may_change: bool = False
    submit_where: str | None = None
    documents: list[str] = field(default_factory=list)
    conditions: list[Condition] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.verification == "passed"

    @property
    def reason_codes(self) -> list[str]:
        """Error reason codes then the hold reason, first occurrence order, no duplicates."""
        codes = [i.code for i in self.issues if i.severity == "error"]
        if self.hold_reason:
            codes.append(self.hold_reason)
        return list(dict.fromkeys(codes))


def _issue(target: str, code: str, severity: Literal["error", "warn"]) -> VerificationIssue:
    return VerificationIssue(target=target, code=code, severity=severity)


def _verify_warn_items(
    extraction: LlmExtraction, normalized_body: str, result: VersionResult
) -> None:
    """REQ-010-17: documents, schedule-change and submit-where quotes only warn."""
    for i, doc in enumerate(extraction.documents):
        check = verify_quote(doc.quote, normalized_body, min_chars=MIN_DOCUMENT_QUOTE_CHARS)
        if check.ok:
            result.documents.append(doc.quote.strip())
        else:
            result.issues.append(_issue(f"documents[{i}]", check.code or "", "warn"))
    if extraction.deadline_may_change_quote is not None:
        check = verify_quote(extraction.deadline_may_change_quote, normalized_body)
        if check.ok:
            result.deadline_may_change = True
        else:
            result.issues.append(_issue("deadline_may_change", check.code or "", "warn"))
    if extraction.submit_where_quote is not None:
        check = verify_quote(extraction.submit_where_quote, normalized_body)
        if check.ok:
            result.submit_where = extraction.submit_where_quote.strip()
        else:
            result.issues.append(_issue("submit_where", check.code or "", "warn"))


def verify_version(
    *,
    notice_id: str,
    body_text: str,
    published_on: dt.date | None,
    extraction: LlmExtraction | None,
    outcome: ExtractOutcome = "ok",
) -> VersionResult:
    """Decide one version (DT-010-20~27, first matching row) and collect its values."""
    if outcome == "too_long":
        return VersionResult(None, "held", hold_reason="too_long")  # DT-010-20
    if outcome == "llm_failed" or extraction is None:
        return VersionResult(None, "extract_failed", hold_reason="llm_failed")  # DT-010-21

    normalized_body = normalize(body_text)
    if not extraction.is_opportunity:
        result = VersionResult("info", "passed")  # DT-010-22
        _verify_warn_items(extraction, normalized_body, result)
        return result

    result = VersionResult("opportunity", "held")
    _verify_warn_items(extraction, normalized_body, result)

    # Window (DT-010-23). Only an absent quote (null) is a hold without an issue; any
    # quote the LLM gave is checked and every failure is an issue on "window", so 050 can
    # show the quote check from the issues alone.
    window_ok = False
    window_hold: str | None = None
    if extraction.window_quote is None:
        window_hold = "window_missing"
    else:
        check = verify_quote(extraction.window_quote, normalized_body)
        if not check.ok:
            result.issues.append(_issue("window", check.code or "", "error"))
        else:
            try:
                result.open_on, result.deadline = parse_window(
                    extraction.window_quote, published_on
                )
            except DateParseError as exc:
                result.issues.append(_issue("window", exc.code, "error"))
            else:
                if result.deadline is None:  # e.g. only a lower bound ("from 12 October")
                    result.issues.append(_issue("window", "window_missing", "error"))
                else:
                    window_ok = True

    # Conditions (DT-010-25).
    checked: list[_Checked] = []
    for i, cond in enumerate(extraction.conditions):
        params, code = condition_params(cond, normalized_body, published_on)
        checked.append(_Checked(i, cond, params, code))
        if code is not None:
            result.issues.append(_issue(f"conditions[{i}]", code, "error"))
    conditions_ok = all(c.code is None for c in checked)
    if conditions_ok:
        result.conditions = _build_conditions(notice_id, checked)

    if published_on is None:  # DT-010-26
        result.hold_reason = "published_on_missing"
    elif not window_ok:  # DT-010-23
        result.hold_reason = window_hold
    elif not extraction.conditions:  # DT-010-24
        result.hold_reason = "no_conditions"
    elif not conditions_ok:  # DT-010-25: reasons are the condition issues
        result.hold_reason = None
    else:  # DT-010-27
        result.verification = "passed"
    if not result.passed:
        result.open_on = result.open_on if window_ok else None
        result.deadline = result.deadline if window_ok else None
    return result


RECOVERABLE_CODES = frozenset(
    {
        "quote_missing",
        "quote_too_short",
        "quote_elided",
        "quote_not_found",
        "number_not_in_quote",
        "date_unparseable",
        "date_ambiguous",
        "date_inconsistent",
        "bound_unknown",
        "window_missing",
    }
)
"""Errors that a better quote can fix. An allow list: a new code is not retried unreviewed."""


def recoverable_issues(result: VersionResult) -> list[VerificationIssue]:
    """The errors worth one more LLM call, or ``[]`` if a better quote cannot make it pass.

    A ``hold_reason`` (no published date, no window, no conditions, too long, LLM failure) says
    that something is absent, not misquoted. Asking again would only invite an invention.
    """
    if result.verification != "held" or result.hold_reason is not None:
        return []
    errors = [i for i in result.issues if i.severity == "error"]
    return errors if all(i.code in RECOVERABLE_CODES for i in errors) else []


def _build_conditions(notice_id: str, checked: list[_Checked]) -> list[Condition]:
    """Dedupe by id (first kept), then number groups over what is left (010 §3.3)."""
    seen: set[str] = set()
    kept: list[tuple[_Checked, str]] = []
    for c in checked:
        assert c.params is not None
        cid = condition_id(c.source.type, c.params, c.source.evidence_quote)
        if cid in seen:
            continue
        seen.add(cid)
        kept.append((c, cid))
    groups = assign_groups([c.source.alt_group for c, _ in kept])
    out: list[Condition] = []
    for (c, cid), group in zip(kept, groups, strict=True):
        assert c.params is not None
        ctype: ConditionType = c.source.type
        out.append(
            Condition(
                id=cid,
                notice_id=notice_id,
                type=ctype,
                group=group,
                params=c.params,
                evidence_quote=c.source.evidence_quote,
            )
        )
    return out


def build_rules_input(
    *,
    notice_id: str,
    version: int,
    result: VersionResult,
    published_on: dt.date | None,
    source_kind: SourceKind,
    source_url: str,
    snapshot_at: dt.datetime | None,
) -> NoticeForRules | None:
    """``NoticeForRules`` for a ``passed`` version (010 §3.3), else ``None``.

    An ``info`` version without a published date is not passed on (010 §3.3).
    """
    if not result.passed or result.kind is None or published_on is None:
        return None
    is_opportunity = result.kind == "opportunity"
    return NoticeForRules(
        id=notice_id,
        version=version,
        kind=result.kind,
        verification="passed",
        published_on=published_on,
        open_on=result.open_on if is_opportunity else None,
        deadline=result.deadline if is_opportunity else None,
        deadline_may_change=result.deadline_may_change,
        source_kind=source_kind,
        source_url=source_url,
        snapshot_at=snapshot_at if source_kind == "snapshot" else None,
        conditions=result.conditions if is_opportunity else [],
    )
