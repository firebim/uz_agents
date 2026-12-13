"""Profile, opportunities and self-report API (020 §3.1, REQ-020-3·4·6·7·10·15, AC-020-2).

The routers are mounted on a bare FastAPI app with the store, auth and today
dependencies overridden, so these tests do not need ``app.core`` (T-11).
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import me, opportunities
from app.api.profile_store import (
    CurrentUser,
    InMemoryProfileStore,
    default_lang,
    get_current_user,
    get_profile_store,
    get_today,
)
from tests.rules.factories import D, cond, notice, replay_notices

TODAY = D("2026-10-08")

SHIP = notice(
    [
        cond("validity_after", {"anchor_date": "2027-02-05", "months": 6}, group=1, id_="c1a"),
        cond("registration_pending", group=1, id_="c1b"),
        cond("min_score", {"min_score": 80}, group=2, id_="c2"),
        cond(
            "birth_year_range",
            {"born_from": "1992-01-02", "born_to": "2006-12-31"},
            group=3,
            id_="c3",
        ),
    ],
    id_="hand:ship",
    published_on=D("2026-10-06"),
    open_on=D("2026-10-06"),
    deadline=D("2026-10-23"),
)

PROFILE_A: dict[str, Any] = {
    "registered_ym": "2025-02",
    "industry": "manufacturing",
    "eps_topik_score": 85,
    "birth_year": 1996,
}


class Ctx:
    def __init__(self, store: InMemoryProfileStore) -> None:
        self.store = store
        self.user = CurrentUser(user_id=1, language_code="ko-KR")
        self.today = TODAY
        app = FastAPI()
        app.include_router(me.router)
        app.include_router(opportunities.router)
        app.dependency_overrides[get_profile_store] = lambda: self.store
        app.dependency_overrides[get_current_user] = lambda: self.user
        app.dependency_overrides[get_today] = lambda: self.today
        self.client = TestClient(app)

    def put_profile(self, **fields: Any):
        return self.client.put("/me/profile", json={**PROFILE_A, **fields})

    def opportunities(self, include_closed: bool = False) -> list[dict[str, Any]]:
        res = self.client.get("/opportunities", params={"include_closed": include_closed})
        assert res.status_code == 200, res.text
        return res.json()

    def report(self, notice_id: str, on_list: str | None):
        return self.client.put(f"/me/notices/{notice_id}/self-report", json={"on_list": on_list})


@pytest.fixture
def ctx() -> Ctx:
    store = InMemoryProfileStore()
    for n in replay_notices().values():
        store.add_notice(n, {"ko": f"{n.id} 제목", "uz": f"{n.id} sarlavha"})
    return Ctx(store)


@pytest.mark.spec("AC-020-2")
def test_boundary_month_resolved_by_exact_date() -> None:
    store = InMemoryProfileStore()
    store.add_notice(SHIP, "Shipbuilding training")
    c = Ctx(store)

    res = c.put_profile(registered_ym="2025-08")
    assert res.status_code == 200
    assert res.json()["expiry"] == {
        "expiry_month": "2027-08",
        "expiry_earliest": "2027-08-01",
        "expiry_latest": "2027-08-31",
        "exact": False,
        "days_to_expiry": (D("2027-08-01") - TODAY).days,
    }
    (opp,) = c.opportunities()
    assert opp["eligibility"]["status"] == "needs_check"
    assert "validity_boundary_month" in opp["eligibility"]["codes"]

    res = c.put_profile(registered_ym="2025-08", expiry_date_exact="2027-08-20")
    assert res.status_code == 200
    expiry = res.json()["expiry"]
    assert (expiry["expiry_earliest"], expiry["expiry_latest"], expiry["exact"]) == (
        "2027-08-20",
        "2027-08-20",
        True,
    )
    (opp,) = c.opportunities()
    assert (opp["eligibility"]["status"], opp["eligibility"]["codes"]) == ("eligible", [])

    res = c.put_profile(registered_ym="2025-08", expiry_date_exact="2027-08-01")
    assert res.json()["expiry"]["expiry_earliest"] == "2027-08-01"
    (opp,) = c.opportunities()
    assert opp["eligibility"]["status"] == "not_eligible"
    assert "validity_too_short" in opp["eligibility"]["codes"]
    validity = opp["eligibility"]["conditions"][0]
    assert (validity["threshold"], validity["user_value"]) == ("2027-08-05", "2027-08-01")


def test_get_me_without_profile(ctx: Ctx) -> None:
    res = ctx.client.get("/me")
    assert res.status_code == 200
    assert res.json() == {"profile": None, "expiry": None}


@pytest.mark.spec("REQ-020-4")
def test_put_profile_returns_me_and_get_me_matches(ctx: Ctx) -> None:
    res = ctx.put_profile()
    assert res.status_code == 200
    body = res.json()
    assert body["profile"]["registered_ym"] == "2025-02"
    assert body["profile"]["lang"] == "ko"  # first visit: from language_code (REQ-000-21)
    assert body["expiry"]["expiry_month"] == "2027-02"
    assert body["expiry"]["days_to_expiry"] == (D("2027-02-01") - TODAY).days
    assert ctx.client.get("/me").json() == body


@pytest.mark.spec("DT-020-4")
@pytest.mark.spec("DT-020-5")
@pytest.mark.spec("DT-020-62")
@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"registered_ym": "2026-11"}, "registration_in_future"),
        (
            {"registered_ym": "2025-02", "expiry_date_exact": "2025-01-31"},
            "expiry_before_registration",
        ),
        ({"registered_ym": "2026-11", "expiry_date_exact": "2026-10-15"}, "registration_in_future"),
        ({"birth_year": 2027}, "invalid_request"),
    ],
)
def test_put_profile_rule_errors(ctx: Ctx, fields: dict[str, Any], code: str) -> None:
    res = ctx.put_profile(**fields)
    assert res.status_code == 422
    assert res.json() == {"code": code, "message_key": "error.invalid_input"}
    assert ctx.store.get_profile(1) is None
    assert ctx.store.eligibilities == {}


@pytest.mark.parametrize(
    "fields",
    [
        {"eps_topik_score": 201},
        {"birth_year": 1899},
        {"registered_ym": "2025-13"},
        {"industry": "mining"},
        {"unknown_field": 1},
    ],
)
def test_put_profile_invalid_body_is_422(ctx: Ctx, fields: dict[str, Any]) -> None:
    assert ctx.put_profile(**fields).status_code == 422
    assert ctx.store.get_profile(1) is None


@pytest.mark.spec("REQ-020-10")
def test_profile_required(ctx: Ctx) -> None:
    res = ctx.client.get("/opportunities")
    assert res.status_code == 409
    assert res.json()["code"] == "profile_required"
    res = ctx.report("govuz:231352", "yes")
    assert res.status_code == 409
    assert res.json()["code"] == "profile_required"
    assert ctx.store.self_reports == {}


@pytest.mark.spec("AC-020-1")
@pytest.mark.spec("REQ-020-6")
def test_self_report_reevaluates_that_notice(ctx: Ctx) -> None:
    ctx.put_profile(registered_ym="2025-09")  # persona B
    before = {o["notice"]["id"]: o for o in ctx.opportunities()}
    assert before["govuz:231352"]["eligibility"]["codes"] == ["expiry_not_near"]
    saves = ctx.store.saves

    res = ctx.report("govuz:231352", "yes")
    assert res.status_code == 200
    opp = res.json()
    assert opp["on_list"] == "yes"
    assert opp["eligibility"]["status"] == "eligible"
    assert ctx.store.saves == saves + 1  # only this notice was re-evaluated

    after = {o["notice"]["id"]: o for o in ctx.opportunities()}
    assert after["govuz:231352"] == opp
    assert after["govuz:229236"] == before["govuz:229236"]

    res = ctx.report("govuz:231352", None)
    assert res.json()["on_list"] is None
    assert res.json()["eligibility"]["status"] == "not_eligible"


@pytest.mark.spec("REQ-020-6")
@pytest.mark.spec("REQ-020-3")
def test_self_report_errors(ctx: Ctx) -> None:
    held = notice([cond("on_list", notice_id="x:held")], id_="x:held", verification="held")
    info = notice([cond("on_list", notice_id="x:info")], id_="x:info", kind="info")
    ctx.store.add_notice(held, "held")
    ctx.store.add_notice(info, "info")
    ctx.put_profile()

    for notice_id in ("nope:1", "x:held", "x:info"):
        res = ctx.report(notice_id, "yes")
        assert res.status_code == 404, notice_id
        assert res.json() == {"code": "notice_not_found", "message_key": "error.generic"}

    res = ctx.report("govuz:229236", "yes")  # no on_list condition
    assert res.status_code == 422
    assert res.json()["code"] == "on_list_not_applicable"
    assert ctx.store.self_reports == {}

    assert ctx.report("govuz:231352", "maybe").status_code == 422


@pytest.mark.spec("REQ-020-3")
@pytest.mark.spec("REQ-020-4")
def test_profile_save_evaluates_all_targets_including_closed(ctx: Ctx) -> None:
    closed = notice(
        [cond("min_score", {"min_score": 80}, notice_id="x:closed")],
        id_="x:closed",
        deadline=D("2026-09-30"),
    )
    held = notice([cond("other", notice_id="x:held")], id_="x:held", verification="held")
    ctx.store.add_notice(closed, "closed")
    ctx.store.add_notice(held, "held")
    ctx.put_profile()
    assert set(ctx.store.eligibilities) == {
        (1, "govuz:229236"),
        (1, "govuz:231352"),
        (1, "x:closed"),
    }
    ids = [o["notice"]["id"] for o in ctx.opportunities()]
    assert "x:closed" not in ids and "x:held" not in ids
    ids = [o["notice"]["id"] for o in ctx.opportunities(include_closed=True)]
    assert "x:closed" in ids and "x:held" not in ids


@pytest.mark.spec("REQ-020-7")
def test_unchanged_input_hash_skips_rows(ctx: Ctx) -> None:
    ctx.put_profile()
    assert ctx.store.saves == 2
    first = dict(ctx.store.eligibilities)

    ctx.today = D("2026-10-09")  # a new business date alone changes nothing
    ctx.put_profile(lang="uz")  # lang is not a judging field
    ctx.opportunities()
    assert ctx.store.saves == 2
    assert ctx.store.eligibilities == first

    ctx.put_profile(eps_topik_score=70)
    assert ctx.store.saves == 4  # a judging field changed: both rows are recomputed
    changed = ctx.store.eligibilities[(1, "govuz:229236")]
    assert changed.evaluated_on == D("2026-10-09")
    assert changed.input_hash != first[(1, "govuz:229236")].input_hash


@pytest.mark.spec("REQ-020-15")
def test_opportunity_fields_and_sorting(ctx: Ctx) -> None:
    extra = [
        notice([], id_="x:upcoming", open_on=D("2026-10-20"), deadline=D("2026-10-30")),
        notice([], id_="x:open-null", deadline=None),
        notice([], id_="x:open-early", deadline=D("2026-10-10")),
        notice([cond("min_score", {"min_score": 90}, notice_id="x:no")], id_="x:no"),
        notice([], id_="x:closed", deadline=D("2026-10-01")),
    ]
    for n in extra:
        ctx.store.add_notice(n, n.id)
    ctx.put_profile()  # persona A
    got = ctx.opportunities(include_closed=True)
    assert [(o["notice"]["id"], o["eligibility"]["status"], o["notice"]["phase"]) for o in got] == [
        ("x:open-early", "eligible", "open"),
        ("x:open-null", "eligible", "open"),
        ("x:upcoming", "eligible", "upcoming"),
        ("x:closed", "eligible", "closed"),
        ("govuz:231352", "needs_check", "open"),
        ("govuz:229236", "not_eligible", "open"),
        ("x:no", "not_eligible", "open"),
    ]
    real = {o["notice"]["id"]: o for o in got}["govuz:229236"]
    assert real["notice"] == {
        "id": "govuz:229236",
        "title": "govuz:229236 제목",
        "source_kind": "snapshot",
        "source_url": "https://gov.uz/en/migration/news/view/229236",
        "snapshot_at": "2026-12-13T07:44:53Z",
        "published_on": "2026-10-06",
        "open_on": "2026-10-06",
        "deadline": "2026-10-23",
        "phase": "open",
        "days_left": 15,
    }
    assert real["on_list"] is None
    assert real["eligibility"]["rules_version"]
    assert real["eligibility"]["input_hash"].startswith("sha256:")


def test_users_are_isolated(ctx: Ctx) -> None:
    ctx.put_profile()
    ctx.report("govuz:231352", "yes")
    ctx.user = CurrentUser(user_id=2, language_code=None)
    assert ctx.client.get("/me").json() == {"profile": None, "expiry": None}
    ctx.put_profile()
    assert ctx.client.get("/me").json()["profile"]["lang"] == "uz"
    opp = {o["notice"]["id"]: o for o in ctx.opportunities()}["govuz:231352"]
    assert opp["on_list"] is None
    assert opp["eligibility"]["status"] == "needs_check"


def test_lang_kept_when_omitted(ctx: Ctx) -> None:
    ctx.put_profile(lang="ru")
    ctx.user = CurrentUser(user_id=1, language_code="en")
    assert ctx.put_profile().json()["profile"]["lang"] == "ru"


@pytest.mark.parametrize(
    ("code", "lang"),
    [("en-US", "en"), ("RU", "ru"), ("ko", "ko"), ("uz-Latn", "uz"), ("de", "uz"), (None, "uz")],
)
def test_default_lang(code: str | None, lang: str) -> None:
    assert default_lang(code) == lang


def test_unwired_dependencies_fail_loudly() -> None:
    app = FastAPI()
    app.include_router(me.router)
    res = TestClient(app).get("/me")
    assert res.status_code == 500


def test_today_used_for_days_left(ctx: Ctx) -> None:
    ctx.put_profile()
    ctx.today = TODAY + dt.timedelta(days=5)
    got = {o["notice"]["id"]: o["notice"]["days_left"] for o in ctx.opportunities()}
    assert got == {"govuz:229236": 10, "govuz:231352": 5}


@pytest.mark.spec("REQ-020-4")
@pytest.mark.parametrize(
    "fields",
    [
        {"registered_ym": "0000-01"},
        {"registered_ym": "0000-01", "expiry_date_exact": "2026-12-01"},
    ],
)
def test_year_zero_registration_is_422_not_500(ctx: Ctx, fields: dict[str, Any]) -> None:
    """r1 R1: rejected before saving, so later reads keep working."""
    res = ctx.put_profile(**fields)
    assert res.status_code == 422
    assert res.json() == {"code": "invalid_request", "message_key": "error.invalid_input"}
    assert ctx.store.get_profile(1) is None
    assert ctx.client.get("/me").json() == {"profile": None, "expiry": None}
    assert ctx.client.get("/opportunities").status_code == 409


@pytest.mark.spec("REQ-020-6")
@pytest.mark.spec("REQ-020-9")
def test_self_report_needs_a_usable_on_list_condition(ctx: Ctx) -> None:
    """An on_list condition with broken params is ``other``: no self report on it."""
    broken = notice([cond("on_list", {"extra": 1}, notice_id="x:broken")], id_="x:broken")
    ctx.store.add_notice(broken, "broken")
    ctx.put_profile()
    res = ctx.report("x:broken", "yes")
    assert res.status_code == 422
    assert res.json()["code"] == "on_list_not_applicable"
    assert ctx.store.self_reports == {}


def test_self_report_openapi_documents_error_responses() -> None:
    app = FastAPI()
    app.include_router(opportunities.router)
    op = app.openapi()["paths"]["/me/notices/{notice_id}/self-report"]["put"]
    assert {"200", "404", "409", "422"} <= set(op["responses"])


class CountingStore(InMemoryProfileStore):
    def __init__(self) -> None:
        super().__init__()
        self.report_reads = 0

    def get_self_report(self, user_id: int, notice_id: str):
        self.report_reads += 1
        return super().get_self_report(user_id, notice_id)


def test_self_report_is_read_once_per_notice() -> None:
    store = CountingStore()
    for n in replay_notices().values():
        store.add_notice(n, n.id)
    c = Ctx(store)
    c.put_profile()
    assert store.report_reads == 2
    store.report_reads = 0
    c.opportunities()
    assert store.report_reads == 2


def test_opportunities_full_sort_order() -> None:
    """020 §3.1: status, phase, deadline ascending (null last), then notice id."""
    store = InMemoryProfileStore()
    for id_, open_on, deadline in [
        ("o:b-same", None, "2026-10-20"),
        ("o:a-same", None, "2026-10-20"),
        ("o:late", None, "2026-10-25"),
        ("o:null-b", None, None),
        ("o:null-a", None, None),
        ("o:early", None, "2026-10-12"),
        ("u:late", "2026-10-15", "2026-10-30"),
        ("u:early", "2026-10-15", "2026-10-20"),
    ]:
        store.add_notice(
            notice([], id_=id_, open_on=open_on and D(open_on), deadline=deadline and D(deadline)),
            id_,
        )
    c = Ctx(store)
    c.put_profile()
    assert [o["notice"]["id"] for o in c.opportunities()] == [
        "o:early",
        "o:a-same",
        "o:b-same",
        "o:late",
        "o:null-a",
        "o:null-b",
        "u:early",
        "u:late",
    ]
