"""Invariants written into the contract models (000 §3.4, 010 §3.1, 030 §3.3)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.common import LANGUAGES, ConfigResponse, HealthResponse
from app.schemas.notice import PipelineRunRequest
from app.schemas.notify import NotifyStatus


@pytest.mark.spec("REQ-000-5")
def test_config_response_demo_mode_follows_clock_source() -> None:
    ok = ConfigResponse(
        today="2027-07-04", clock_source="admin", demo_mode=True, languages=list(LANGUAGES)
    )
    assert ok.model_dump(mode="json")["today"] == "2027-07-04"
    assert LANGUAGES == ("uz", "ru", "ko", "en")
    with pytest.raises(ValidationError):
        ConfigResponse(today="2027-07-04", clock_source="system", demo_mode=True, languages=["uz"])
    with pytest.raises(ValidationError):
        ConfigResponse(today="2027-07-04", clock_source="env", demo_mode=False, languages=["uz"])


@pytest.mark.spec("REQ-000-13")
@pytest.mark.parametrize(
    ("data", "ok"),
    [
        (
            {"status": "ok", "db": "ok", "business_date": "2027-07-04", "clock_source": "admin"},
            True,
        ),
        ({"status": "degraded", "db": "error", "business_date": None, "clock_source": None}, True),
        ({"status": "ok", "db": "error", "business_date": None, "clock_source": None}, False),
        ({"status": "degraded", "db": "ok", "business_date": None, "clock_source": None}, False),
        (
            {
                "status": "degraded",
                "db": "error",
                "business_date": "2027-07-04",
                "clock_source": None,
            },
            False,
        ),
    ],
)
def test_health_response_invariants(data: dict[str, Any], ok: bool) -> None:
    data = {**data, "version": "abc1234"}
    if ok:
        HealthResponse.model_validate(data)
    else:
        with pytest.raises(ValidationError):
            HealthResponse.model_validate(data)


@pytest.mark.spec("REQ-030-7")
@pytest.mark.parametrize(
    ("dm_status", "dm_allowed"), [("allowed", True), ("blocked", False), ("not_allowed", None)]
)
def test_notify_status_mapping(dm_status: str, dm_allowed: bool | None) -> None:
    NotifyStatus(dm_status=dm_status, dm_allowed=dm_allowed, notifier_mode="dm")
    wrong = {True: None, False: True, None: False}[dm_allowed]
    with pytest.raises(ValidationError):
        NotifyStatus(dm_status=dm_status, dm_allowed=wrong, notifier_mode="dm")


@pytest.mark.spec("REQ-010-11")
@pytest.mark.parametrize(
    ("body", "ok"),
    [
        ({}, True),
        ({"mode": "snapshot", "path": "229236", "llm": "recorded"}, True),
        ({"mode": "demo_fixture", "path": "welding-2027-v1", "llm": "recorded"}, True),
        ({"mode": "live", "llm": "recorded"}, False),
        ({"mode": "live", "path": "229236"}, False),
        ({"mode": "snapshot"}, False),
        ({"mode": "snapshot", "path": "  "}, False),
        ({"mode": "snapshot", "path": "../demo/welding-2027-v1"}, False),
        ({"mode": "snapshot", "path": "229236/../../secrets"}, False),
        ({"mode": "snapshot", "path": "..\\..\\x"}, False),
        ({"mode": "snapshot", "path": "/etc/passwd"}, False),
        ({"mode": "snapshot", "path": "C:\\fixtures\\x"}, False),
        ({"mode": "snapshot", "path": "229236", "extra": 1}, False),
    ],
)
def test_pipeline_run_request(body: dict[str, Any], ok: bool) -> None:
    if ok:
        PipelineRunRequest.model_validate(body)
    else:
        with pytest.raises(ValidationError):
            PipelineRunRequest.model_validate(body)
