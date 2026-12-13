"""Builders shared by the 020 tests (rules, api, jobs)."""

from __future__ import annotations

import datetime as dt
from typing import Any

from app.rules.alerts import AlertMode, SentRecord, alert_intents_for_user
from app.rules.evaluate import evaluate
from app.schemas.eligibility import AlertIntent, Eligibility, OnList, ProfileInput
from app.schemas.notice import Condition, NoticeForRules
from tests.conftest import FIXTURES, load_json

D = dt.date.fromisoformat
REPLAY_DATE = D("2026-10-08")
EXPECTED_DIR = FIXTURES / "expected"


def profile(**overrides: Any) -> ProfileInput:
    """Persona A of AC-020-1 by default (2025-02, manufacturing, 85, 1996)."""
    data: dict[str, Any] = {
        "registered_ym": "2025-02",
        "expiry_date_exact": None,
        "industry": "manufacturing",
        "eps_topik_score": 85,
        "birth_year": 1996,
        "selected": False,
    }
    data.update(overrides)
    return ProfileInput.model_validate(data)


def cond(
    type_: str,
    params: dict[str, Any] | None = None,
    *,
    group: int = 1,
    id_: str | None = None,
    notice_id: str = "test:1",
    quote: str = "quote",
) -> Condition:
    return Condition(
        id=id_ or f"c{type_[:4]}{group}",
        notice_id=notice_id,
        type=type_,  # type: ignore[arg-type]
        group=group,
        params=params or {},
        evidence_quote=quote,
    )


def notice(
    conditions: list[Condition] | None = None,
    *,
    id_: str = "test:1",
    published_on: dt.date = REPLAY_DATE,
    open_on: dt.date | None = None,
    deadline: dt.date | None = None,
    kind: str = "opportunity",
    verification: str = "passed",
    source_kind: str = "demo_fixture",
    snapshot_at: dt.datetime | None = None,
) -> NoticeForRules:
    return NoticeForRules.model_validate(
        {
            "id": id_,
            "version": 1,
            "kind": kind,
            "verification": verification,
            "published_on": published_on,
            "open_on": open_on,
            "deadline": deadline,
            "deadline_may_change": True,
            "source_kind": source_kind,
            "source_url": f"https://example.test/{id_}",
            "snapshot_at": snapshot_at,
            "conditions": [c.model_dump() for c in conditions or []],
        }
    )


def replay_notices() -> dict[str, NoticeForRules]:
    """``rules_input`` of the two real notices (T-07 expected values)."""
    notices = {}
    for name in ("229236", "231352"):
        data = load_json(EXPECTED_DIR / f"{name}.extraction.json")["rules_input"]
        n = NoticeForRules.model_validate(data)
        notices[n.id] = n
    return notices


def replay_expected() -> dict[str, Any]:
    return load_json(EXPECTED_DIR / "replay-2026-10-08.eligibility.json")


def eligibility(p: ProfileInput, n: NoticeForRules, on_list: OnList | None = None) -> Eligibility:
    return evaluate(p, n, on_list, evaluated_on=REPLAY_DATE)


class Timeline:
    """Runs alert computation day by day and records every intent as sent (030 stand-in)."""

    def __init__(self) -> None:
        self.sent: list[SentRecord] = []
        self._tick = 0

    def record(self, intent: AlertIntent) -> None:
        self._tick += 1
        self.sent.append(
            SentRecord(
                user_id=intent.user_id,
                kind=intent.kind,
                notice_id=intent.notice_id,
                deadline=intent.deadline,
                business_date=intent.business_date,
                sent_at=dt.datetime.combine(intent.business_date, dt.time(9))
                + dt.timedelta(seconds=self._tick),
                expiry_earliest=intent.expiry_earliest,
            )
        )

    def run(
        self,
        *,
        today: dt.date,
        user_id: int,
        profile: ProfileInput,
        notices: list[NoticeForRules],
        mode: AlertMode = "remind",
    ) -> list[AlertIntent]:
        eligibilities = {n.id: evaluate(profile, n, None, evaluated_on=today) for n in notices}
        intents = alert_intents_for_user(
            user_id=user_id,
            profile=profile,
            notices=notices,
            eligibilities=eligibilities,
            sent=self.sent,
            today=today,
            mode=mode,
        )
        for intent in intents:
            self.record(intent)
        return intents


def days(start: dt.date, end: dt.date) -> list[dt.date]:
    return [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
