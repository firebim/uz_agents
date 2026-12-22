"""Admin API of spec 050: trace, dashboard, demo reset (REQ-050-1~19, DT-050-1~22), and the agent
traces and metrics of spec 060 (REQ-060-18).

Every route needs admin auth (000 REQ-000-10: ``X-Admin-Token`` or an initData user in
``ADMIN_TELEGRAM_IDS``), otherwise 403 ``admin_forbidden``. Reads go through
:mod:`app.api.admin_store` and use stored records only (REQ-050-3).
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Query
from sqlmodel import Session

from app.agent.trace_metrics import agent_metrics
from app.agent.tracing import list_runs, load_trace
from app.api.admin_store import build_notice_stats, build_trace, demo_reset, user_counts
from app.api.agent_runtime import Runtime
from app.api.config import config_response
from app.api.deps import AdminUser, ApiError, Business, Services
from app.core.locks import JOB_NAMES, JobLock, try_acquire_job_lock
from app.jobs.job_runs import recent_runs
from app.notify.notifier import load_notifier_config
from app.schemas.admin import DashboardResponse, DemoResetResult, NoticeTrace
from app.schemas.agent import (
    AgentMetricsResponse,
    AgentMode,
    AgentRunSummary,
    AgentTraceDetail,
)
from app.schemas.common import ErrorResponse

__all__ = ["router"]

router = APIRouter(tags=["admin"])
logger = logging.getLogger("app.admin")

_FORBIDDEN = {403: {"model": ErrorResponse}}
_FORBIDDEN_OR_INVALID = {**_FORBIDDEN, 422: {"model": ErrorResponse}}

MAX_TRACES = 200
MAX_WINDOW_HOURS = 168


@router.get("/admin/dashboard", response_model=DashboardResponse, responses=_FORBIDDEN)
def get_dashboard(services: Services, business: Business, _admin: AdminUser) -> DashboardResponse:
    """REQ-050-7~10·14."""
    mode = load_notifier_config(services.settings).mode
    now = services.real_clock.now()
    with Session(services.engine) as session:
        return DashboardResponse(
            config=config_response(business),
            notifier_mode=mode,
            users=user_counts(session),
            notices=build_notice_stats(session, today=business.today, notifier_mode=mode),
            runs=recent_runs(session, now),
        )


@router.get(
    "/admin/notices/{notice_id}/trace",
    response_model=NoticeTrace,
    responses={**_FORBIDDEN, 404: {"model": ErrorResponse}},
)
def get_trace(notice_id: str, services: Services, _admin: AdminUser) -> NoticeTrace:
    """REQ-050-1~6. ``held``/``extract_failed``/``info`` versions are shown too."""
    with Session(services.engine) as session:
        trace = build_trace(session, notice_id)
    if trace is None:
        raise ApiError(404, "notice_not_found")
    return trace


@router.get(
    "/admin/agent/traces", response_model=list[AgentRunSummary], responses=_FORBIDDEN_OR_INVALID
)
def get_agent_traces(
    services: Services,
    _admin: AdminUser,
    mode: AgentMode | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_TRACES)] = 50,
) -> list[AgentRunSummary]:
    """060 §3.1. Newest first, without any reference to a user."""
    return list_runs(services.engine, mode=mode, limit=limit)


@router.get(
    "/admin/agent/traces/{trace_id}",
    response_model=AgentTraceDetail,
    responses={**_FORBIDDEN, 404: {"model": ErrorResponse}},
)
def get_agent_trace(trace_id: str, services: Services, _admin: AdminUser) -> AgentTraceDetail:
    """060 §3.1. The spans of a ``prod`` run have no payload (050 §3.6)."""
    trace = load_trace(services.engine, trace_id)
    if trace is None:
        raise ApiError(404, "trace_not_found")
    return trace


@router.get(
    "/admin/agent/metrics", response_model=AgentMetricsResponse, responses=_FORBIDDEN_OR_INVALID
)
def get_agent_metrics(
    services: Services,
    runtime: Runtime,
    _admin: AdminUser,
    window_hours: Annotated[int, Query(ge=1, le=MAX_WINDOW_HOURS)] = 24,
) -> AgentMetricsResponse:
    """REQ-060-18."""
    return agent_metrics(
        services.engine,
        services.real_clock.now(),
        window_hours=window_hours,
        budget=runtime.budget.today(),
        write_failures=runtime.tracer.failures,
    )


@router.post(
    "/admin/demo/reset",
    response_model=DemoResetResult,
    responses={**_FORBIDDEN, 409: {"model": ErrorResponse}},
)
def post_demo_reset(services: Services, _admin: AdminUser) -> DemoResetResult:
    """REQ-050-18·19, DT-050-20~22: one transaction, both job locks held throughout."""
    business = services.business_clock().resolve()
    if not business.demo_mode:
        raise ApiError(409, "demo_mode_required")  # DT-050-20
    locks: list[JobLock] = []
    try:
        for job in JOB_NAMES:
            lock = try_acquire_job_lock(services.engine, job)
            if lock is None:
                raise ApiError(409, "job_running")  # DT-050-21
            locks.append(lock)
        with services.engine.begin() as conn:  # DT-050-22
            plan = demo_reset(conn, services.settings.demo_telegram_ids)
    finally:
        for lock in locks:
            lock.release()
    logger.info(
        "demo_reset notices=%d users=%d rows=%s",
        plan.notices_deleted,
        plan.users_reset,
        ",".join(f"{t}:{n}" for t, n in sorted(plan.rows_deleted.items())),
    )
    return DemoResetResult(
        notices_deleted=plan.notices_deleted,
        users_reset=plan.users_reset,
        rows_deleted=dict(plan.rows_deleted),
    )
