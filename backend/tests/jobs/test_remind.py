"""``remind`` alert computation: idempotent re-runs and catch-up (020 AC-020-4).

The ``remind`` job itself (claiming, sending, ``SentAlert`` rows) is 030 / T-14. Here the
sent records are simulated by ``Timeline``, which records every intent as sent, and the
020 rules decide what each run must send.
"""

from __future__ import annotations

import pytest

from tests.rules.factories import D, Timeline, cond, days, notice, profile

USER = 1
D_PROFILE = profile(eps_topik_score=85)
OPEN = D("2027-07-04")


def demo(deadline: str, published_on=OPEN, open_on=OPEN):
    return notice(
        [cond("min_score", {"min_score": 80}, notice_id="demo:welding")],
        id_="demo:welding",
        published_on=published_on,
        open_on=open_on,
        deadline=D(deadline),
    )


def run(t: Timeline, today: str, deadline: str, mode: str = "remind") -> list[str]:
    out = t.run(
        today=D(today), user_id=USER, profile=D_PROFILE, notices=[demo(deadline)], mode=mode
    )
    return [i.kind for i in out]


@pytest.mark.spec("AC-020-4")
def test_remind_idempotent_and_catch_up() -> None:
    # 1) Running 07-07 twice: the second run has no intents.
    t = Timeline()
    assert run(t, "2027-07-04", "2027-07-14", "pipeline") == ["new_notice"]
    assert run(t, "2027-07-04", "2027-07-14") == []
    assert run(t, "2027-07-07", "2027-07-14") == ["deadline_d7"]
    assert run(t, "2027-07-07", "2027-07-14") == []

    # 2) The 07-07 run is missed: 07-08 sends D-7 once, then nothing until D-2.
    t = Timeline()
    assert run(t, "2027-07-04", "2027-07-14") == ["new_notice"]
    assert run(t, "2027-07-08", "2027-07-14") == ["deadline_d7"]
    assert run(t, "2027-07-08", "2027-07-14") == []
    assert run(t, "2027-07-09", "2027-07-14") == []
    assert run(t, "2027-07-12", "2027-07-14") == ["deadline_d2"]
    assert run(t, "2027-07-13", "2027-07-14") == []

    # 3) The notice first arrives at days_left 5: new_notice only, no D-7; D-2 at 2.
    t = Timeline()
    got = []
    for today in days(D("2027-07-09"), D("2027-07-15")):
        got += [(today.isoformat(), k) for k in run(t, today.isoformat(), "2027-07-14")]
    assert got == [("2027-07-09", "new_notice"), ("2027-07-12", "deadline_d2")]

    # 4) Deadline moves 07-14 -> 07-20 on 07-08 and back to 07-14 on 07-10.
    t = Timeline()
    got = []
    for today in days(OPEN, D("2027-07-15")):
        if D("2027-07-08") <= today < D("2027-07-10"):
            deadline = "2027-07-20"
        else:
            deadline = "2027-07-14"
        out = t.run(
            today=today, user_id=USER, profile=D_PROFILE, notices=[demo(deadline)], mode="remind"
        )
        got += [
            (
                today.isoformat(),
                i.kind,
                i.previous_deadline and i.previous_deadline.isoformat(),
                i.deadline and i.deadline.isoformat(),
            )
            for i in out
        ]
    assert got == [
        ("2027-07-04", "new_notice", None, "2027-07-14"),
        ("2027-07-07", "deadline_d7", None, "2027-07-14"),
        ("2027-07-08", "deadline_changed", "2027-07-14", "2027-07-20"),
        ("2027-07-10", "deadline_changed", "2027-07-20", "2027-07-14"),
        ("2027-07-12", "deadline_d2", None, "2027-07-14"),
    ]


@pytest.mark.spec("AC-020-4")
@pytest.mark.spec("REQ-020-11")
def test_remind_catches_up_new_notice_after_failed_notify() -> None:
    """If pipeline notify sent nothing (failure), the next remind sends ``new_notice``."""
    t = Timeline()
    assert run(t, "2027-07-05", "2027-07-14") == ["new_notice"]
    assert run(t, "2027-07-05", "2027-07-14", "pipeline") == []
