"""Alert intents (020 DT-020-50~60·65, REQ-020-11~15, AC-020-3·5)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from app.rules.alerts import (
    SentRecord,
    alert_intents_for_user,
    expiry_alert_intent,
    notice_alert_intent,
    sent_records,
)
from app.schemas.eligibility import Eligibility
from app.schemas.notify import SentAlert
from tests.rules.factories import D, Timeline, cond, days, notice, profile

TODAY = D("2027-07-07")
USER = 7


def elig(status: str = "eligible", codes: list[str] | None = None) -> Eligibility:
    return Eligibility(
        status=status,  # type: ignore[arg-type]
        codes=codes or [],
        conditions=[],
        rules_version="test",
        evaluated_on=TODAY,
        input_hash="h",
    )


def rec(
    deadline: str | None,
    business_date: str,
    *,
    order: int,
    kind: str = "new_notice",
    notice_id: str = "test:1",
    user_id: int = USER,
) -> SentRecord:
    return SentRecord(
        user_id=user_id,
        kind=kind,  # type: ignore[arg-type]
        notice_id=notice_id,
        deadline=deadline and D(deadline),
        business_date=D(business_date),
        sent_at=dt.datetime(2027, 1, 1) + dt.timedelta(minutes=order),
    )


def a(
    id_: str,
    expected: str | None,
    *,
    status: str = "eligible",
    deadline: str | None = "2027-07-14",
    open_on: str | None = "2027-07-04",
    sent: list[SentRecord] | None = None,
    selected: bool = False,
    previous: str | None = None,
    variant: str = "",
) -> Any:
    return pytest.param(
        {
            "status": status,
            "deadline": deadline,
            "open_on": open_on,
            "sent": sent or [],
            "selected": selected,
        },
        expected,
        previous,
        id=f"{id_}{variant}",
        marks=pytest.mark.spec(id_),
    )


# TODAY = 2027-07-07: deadline 07-14 -> days_left 7, 07-09 -> 2, 07-20 -> 13.
OLD = rec("2027-07-14", "2027-07-04", order=1)  # sent at days_left 10
CASES = [
    a("DT-020-50", "new_notice"),
    a("DT-020-50", "new_notice", status="needs_check", variant="-needs-check"),
    a("DT-020-50", "new_notice", deadline=None, variant="-no-deadline"),
    a("DT-020-50", "new_notice", open_on="2027-07-10", variant="-upcoming"),
    a(
        "DT-020-50",
        "new_notice",
        sent=[rec("2027-07-14", "2027-07-04", order=1, notice_id="other:2")],
        variant="-other-notice-record",
    ),
    a("DT-020-51", None, status="not_eligible"),
    a("DT-020-52", None, deadline="2027-07-06"),
    a("DT-020-52", None, deadline="2027-07-06", sent=[OLD], variant="-with-records"),
    a("DT-020-53", "deadline_d7", sent=[OLD]),
    a(
        "DT-020-53",
        "deadline_d7",
        deadline="2027-07-10",
        sent=[rec("2027-07-10", "2027-07-01", order=1)],
        variant="-days-left-3",
    ),
    a(
        "DT-020-53",
        None,
        sent=[OLD, rec("2027-07-14", "2027-07-07", order=2, kind="deadline_d7")],
        variant="-already-sent",
    ),
    a(
        "DT-020-53",
        None,
        deadline="2027-07-12",
        sent=[rec("2027-07-12", "2027-07-01", order=1), rec("2027-07-12", "2027-07-05", order=2)],
        variant="-covered-at-7",
    ),
    a(
        "DT-020-54",
        "deadline_d2",
        deadline="2027-07-09",
        sent=[rec("2027-07-09", "2027-07-02", order=1)],
    ),
    a(
        "DT-020-54",
        "deadline_d2",
        deadline="2027-07-07",
        sent=[rec("2027-07-07", "2027-06-30", order=1)],
        variant="-day-0",
    ),
    a(
        "DT-020-54",
        "deadline_d2",
        deadline="2027-07-09",
        sent=[
            rec("2027-07-09", "2027-07-02", order=1),
            rec("2027-07-09", "2027-07-03", order=2, kind="deadline_d7"),
        ],
        variant="-after-d7",
    ),
    a(
        "DT-020-54",
        None,
        deadline="2027-07-09",
        sent=[rec("2027-07-09", "2027-07-07", order=1)],
        variant="-new-notice-at-2-covers",
    ),
    a("DT-020-55", None, deadline=None, sent=[rec(None, "2027-07-04", order=1)]),
    a(
        "DT-020-56",
        "deadline_changed",
        deadline="2027-07-20",
        sent=[OLD],
        previous="2027-07-14",
    ),
    a(
        "DT-020-56",
        "deadline_changed",
        deadline=None,
        sent=[OLD],
        previous="2027-07-14",
        variant="-to-null",
    ),
    a(
        "DT-020-56",
        "deadline_changed",
        deadline="2027-07-14",
        sent=[rec(None, "2027-07-04", order=1)],
        previous=None,
        variant="-from-null",
    ),
    a(
        "DT-020-56",
        "deadline_changed",
        deadline="2027-07-14",
        sent=[OLD, rec("2027-07-20", "2027-07-05", order=2, kind="deadline_changed")],
        previous="2027-07-20",
        variant="-reverted-uses-latest",
    ),
    a(
        "DT-020-56",
        "deadline_changed",
        deadline="2027-07-09",
        sent=[OLD],
        previous="2027-07-14",
        variant="-beats-d2",
    ),
    a("DT-020-65", None, deadline="2027-07-20", sent=[rec("2027-07-20", "2027-07-04", order=1)]),
    a(
        "DT-020-65",
        None,
        deadline="2027-07-15",
        sent=[rec("2027-07-15", "2027-07-04", order=1)],
        variant="-days-left-8",
    ),
    a("DT-020-57", None, selected=True),
    a("DT-020-57", None, selected=True, sent=[OLD], variant="-d7"),
]


@pytest.mark.parametrize(("given", "expected", "previous"), CASES)
def test_alert_intents(given: dict[str, Any], expected: str | None, previous: str | None) -> None:
    n = notice(
        open_on=given["open_on"] and D(given["open_on"]),
        deadline=given["deadline"] and D(given["deadline"]),
    )
    intent = notice_alert_intent(
        user_id=USER,
        profile=profile(selected=given["selected"]),
        notice=n,
        eligibility=elig(given["status"]),
        sent=given["sent"],
        today=TODAY,
        mode="remind",
    )
    if expected is None:
        assert intent is None
        return
    assert intent is not None
    assert intent.kind == expected
    assert intent.previous_deadline == (previous and D(previous))
    assert intent.deadline == n.deadline
    assert intent.days_left == (None if n.deadline is None else (n.deadline - TODAY).days)
    assert intent.business_date == TODAY
    assert intent.status == given["status"]


EXPIRY_PROFILE = {"registered_ym": "2024-12"}  # expiry_earliest 2026-12-01


@pytest.mark.parametrize(
    ("today", "sent", "selected", "expected"),
    [
        pytest.param(
            "2026-09-02", False, False, True, id="DT-020-58", marks=pytest.mark.spec("DT-020-58")
        ),
        pytest.param(
            "2026-12-01",
            False,
            False,
            True,
            id="DT-020-58-day-0",
            marks=pytest.mark.spec("DT-020-58"),
        ),
        pytest.param(
            "2026-09-02", True, False, False, id="DT-020-59", marks=pytest.mark.spec("DT-020-59")
        ),
        pytest.param(
            "2026-09-01",
            False,
            False,
            False,
            id="DT-020-60-91",
            marks=pytest.mark.spec("DT-020-60"),
        ),
        pytest.param(
            "2026-12-02",
            False,
            False,
            False,
            id="DT-020-60-past",
            marks=pytest.mark.spec("DT-020-60"),
        ),
        pytest.param(
            "2026-10-01",
            False,
            True,
            False,
            id="DT-020-57-expiry",
            marks=pytest.mark.spec("DT-020-57"),
        ),
    ],
)
def test_expiry_intent(today: str, sent: bool, selected: bool, expected: bool) -> None:
    records = (
        [
            SentRecord(
                user_id=USER,
                kind="expiry_90d",
                notice_id=None,
                deadline=None,
                business_date=D("2026-09-02"),
                sent_at=dt.datetime(2026, 9, 2, 9),
                expiry_earliest=D("2026-12-01"),
            )
        ]
        if sent
        else []
    )
    intent = expiry_alert_intent(
        user_id=USER,
        profile=profile(**EXPIRY_PROFILE, selected=selected),
        sent=records,
        today=D(today),
    )
    assert (intent is not None) is expected
    if intent:
        assert intent.kind == "expiry_90d"
        assert intent.expiry_earliest == D("2026-12-01")
        assert intent.notice_id is None and intent.status is None


@pytest.mark.spec("REQ-020-14")
@pytest.mark.spec("DT-020-59")
def test_expiry_90d_resent_only_for_a_new_expiry_earliest() -> None:
    old = SentRecord(
        user_id=USER,
        kind="expiry_90d",
        notice_id=None,
        deadline=None,
        business_date=D("2026-09-02"),
        sent_at=dt.datetime(2026, 9, 2, 9),
        expiry_earliest=D("2026-12-01"),
    )
    p = profile(registered_ym="2024-12", expiry_date_exact="2026-12-10")
    intent = expiry_alert_intent(user_id=USER, profile=p, sent=[old], today=D("2026-10-01"))
    assert intent is not None and intent.expiry_earliest == D("2026-12-10")
    other_user = SentRecord(**{**old.__dict__, "user_id": USER + 1})
    p2 = profile(registered_ym="2024-12")
    assert expiry_alert_intent(user_id=USER, profile=p2, sent=[other_user], today=D("2026-10-01"))


@pytest.mark.spec("REQ-020-11")
def test_pipeline_mode_only_new_notice_and_deadline_changed() -> None:
    n = notice(open_on=D("2027-07-04"), deadline=D("2027-07-14"))
    common = {
        "user_id": USER,
        "profile": profile(),
        "notice": n,
        "eligibility": elig(),
        "today": TODAY,
    }
    assert notice_alert_intent(**common, sent=[], mode="pipeline").kind == "new_notice"
    assert notice_alert_intent(**common, sent=[OLD], mode="pipeline") is None  # no D-7
    assert notice_alert_intent(**common, sent=[OLD], mode="remind").kind == "deadline_d7"
    moved = n.model_copy(update={"deadline": D("2027-07-20")})
    common["notice"] = moved
    assert notice_alert_intent(**common, sent=[OLD], mode="pipeline").kind == "deadline_changed"
    # pipeline never computes expiry_90d
    p = profile(registered_ym="2024-12")
    args = {"user_id": USER, "profile": p, "notices": [], "eligibilities": {}, "sent": []}
    assert alert_intents_for_user(**args, today=D("2026-10-01"), mode="pipeline") == []
    assert [
        i.kind for i in alert_intents_for_user(**args, today=D("2026-10-01"), mode="remind")
    ] == ["expiry_90d"]


@pytest.mark.spec("REQ-020-12")
def test_one_intent_per_notice_by_priority() -> None:
    # new_notice and D-2 at once -> new_notice; it then covers D-2 at that days_left.
    n = notice(open_on=D("2027-07-04"), deadline=D("2027-07-08"))
    t = Timeline()
    out = t.run(today=TODAY, user_id=USER, profile=profile(), notices=[n])
    assert [i.kind for i in out] == ["new_notice"]
    assert t.run(today=D("2027-07-08"), user_id=USER, profile=profile(), notices=[n]) == []


@pytest.mark.spec("REQ-020-3")
@pytest.mark.parametrize(
    "update", [{"kind": "info"}, {"verification": "held"}, {"verification": "extract_failed"}]
)
def test_no_intent_for_non_target_notice(update: dict[str, str]) -> None:
    n = notice(open_on=D("2027-07-04"), deadline=D("2027-07-14")).model_copy(update=update)
    intent = notice_alert_intent(
        user_id=USER, profile=profile(), notice=n, eligibility=elig(), sent=[], today=TODAY
    )
    assert intent is None


@pytest.mark.spec("REQ-020-15")
def test_intent_carries_source_fields() -> None:
    snap = dt.datetime(2026, 12, 13, 7, 44, 53, tzinfo=dt.UTC)
    n = notice(
        open_on=D("2027-07-04"),
        deadline=D("2027-07-14"),
        source_kind="snapshot",
        snapshot_at=snap,
    )
    intent = notice_alert_intent(
        user_id=USER,
        profile=profile(),
        notice=n,
        eligibility=elig("needs_check", ["on_list_unknown"]),
        sent=[],
        today=TODAY,
    )
    assert intent is not None
    assert (intent.source_kind, intent.source_url, intent.snapshot_at) == (
        "snapshot",
        n.source_url,
        snap,
    )
    assert intent.codes == ["on_list_unknown"]


@pytest.mark.spec("REQ-020-11")
def test_sent_records_reads_sent_and_unknown_in_sent_at_order() -> None:
    def row(i: int, status: str, minute: int | None) -> SentAlert:
        return SentAlert(
            id=i,
            dedupe_key=f"k{i}",
            user_id=USER,
            kind="new_notice",
            notice_id="test:1",
            deadline=D("2027-07-14"),
            previous_deadline=None,
            expiry_earliest=None,
            business_date=D("2027-07-04"),
            channel="dm",
            recipient="r",
            lang="uz",
            status=status,  # type: ignore[arg-type]
            attempts=1,
            claimed_at=dt.datetime(2027, 7, 4, 9),
            sent_at=None if minute is None else dt.datetime(2027, 7, 4, 9, minute),
            telegram_message_id=None,
            error_code=None,
        )

    rows = [row(1, "sent", 30), row(2, "failed", 10), row(3, "unknown", 5), row(4, "pending", None)]
    assert [r.sent_at.minute for r in sent_records(rows)] == [5, 30]


# --- AC-020-3: demo notice timeline with a deadline change -------------------------------

DEMO_OPEN = D("2027-07-04")


def demo_notice(deadline: str) -> Any:
    return notice(
        [cond("min_score", {"min_score": 80}, notice_id="demo:welding")],
        id_="demo:welding",
        published_on=DEMO_OPEN,
        open_on=DEMO_OPEN,
        deadline=D(deadline),
        source_kind="demo_fixture",
    )


@pytest.mark.spec("AC-020-3")
def test_demo_timeline_with_deadline_change() -> None:
    users = {"D": (1, profile(eps_topik_score=85)), "E": (2, profile(eps_topik_score=70))}
    timeline = Timeline()
    got: dict[str, list[tuple[str, str, str | None]]] = {"D": [], "E": []}
    for today in days(DEMO_OPEN, D("2027-07-21")):
        n = demo_notice("2027-07-14" if today < D("2027-07-10") else "2027-07-20")
        modes = ["pipeline", "remind"] if today == DEMO_OPEN else ["remind"]
        for name, (uid, p) in users.items():
            for mode in modes:
                for i in timeline.run(today=today, user_id=uid, profile=p, notices=[n], mode=mode):
                    assert i.source_kind == "demo_fixture"
                    prev = i.previous_deadline and i.previous_deadline.isoformat()
                    got[name].append((today.isoformat(), i.kind, prev))
    assert got["D"] == [
        ("2027-07-04", "new_notice", None),
        ("2027-07-07", "deadline_d7", None),
        ("2027-07-10", "deadline_changed", "2027-07-14"),
        ("2027-07-13", "deadline_d7", None),
        ("2027-07-18", "deadline_d2", None),
    ]
    assert got["E"] == []


# --- AC-020-5: expiry 90 days once, never for selected users ------------------------------


@pytest.mark.spec("AC-020-5")
def test_expiry_90d_once_and_selected() -> None:
    f = profile(registered_ym="2024-12", selected=False)
    g = profile(registered_ym="2024-12", selected=True)
    timeline = Timeline()
    got: dict[str, list[tuple[str, str]]] = {"F": [], "G": []}
    for today in days(D("2026-09-01"), D("2026-09-03")):
        for name, uid, p in (("F", 1, f), ("G", 2, g)):
            for i in timeline.run(today=today, user_id=uid, profile=p, notices=[]):
                assert i.expiry_earliest == D("2026-12-01")
                got[name].append((today.isoformat(), i.kind))
    assert got == {"F": [("2026-09-02", "expiry_90d")], "G": []}
