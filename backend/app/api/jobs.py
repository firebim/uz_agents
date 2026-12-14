"""``POST /admin/jobs/{job}`` (spec 000 REQ-000-17·19, §3.4; body from 010 §3.1).

The dashboard runs the same job function the cron CLI runs. The job lock is taken before
answering, so a running job (from the API or the CLI) gives 409 ``job_running`` at once.
On 202 the job runs in the background and releases the lock when it ends.

A ``pipeline`` body with a fixture ``path`` is resolved before answering (symlinks, ``..``,
existence; 010 §3.1), so a bad path is 422 ``invalid_request`` and never a 202 whose run
fails later.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app.api.deps import AdminUser, ApiError, AppServices, Services
from app.core.locks import (
    JOB_NAMES,
    JobContext,
    JobFunction,
    new_run_id,
    try_acquire_job_lock,
)
from app.ingest.collect import FixtureError, resolve_fixture_dir
from app.schemas.common import ErrorResponse, JobAccepted
from app.schemas.notice import PipelineRunRequest

router = APIRouter(tags=["admin"])
logger = logging.getLogger("app.jobs")


def _invalid() -> ApiError:
    return ApiError(422, "invalid_request", "error.invalid_input")


def _run(func: JobFunction, ctx: JobContext) -> None:
    """Background body: run the job, log failures by class name only, release the lock."""
    try:
        func(ctx)
    except Exception as exc:
        logger.error(
            "job_failed job=%s run_id=%s error=%s", ctx.job, ctx.run_id, type(exc).__name__
        )
    finally:
        ctx.lock.release()


def _start(
    services: AppServices, job: str, func: JobFunction, request: PipelineRunRequest | None
) -> JobContext | None:
    lock = try_acquire_job_lock(services.engine, job)
    if lock is None:
        return None
    try:
        business = services.business_clock().resolve()  # read under the lock
        return JobContext(
            run_id=new_run_id(),
            job=job,  # type: ignore[arg-type]  # checked against JOB_NAMES
            trigger="api",
            business=business,
            real_clock=services.real_clock,
            engine=services.engine,
            lock=lock,
            request=request,
        )
    except BaseException:
        lock.release()
        raise


@router.post(
    "/admin/jobs/{job}",
    status_code=202,
    response_model=JobAccepted,
    responses={
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
async def run_job(
    job: str,
    request: Request,
    background: BackgroundTasks,
    services: Services,
    _admin: AdminUser,
) -> JobAccepted:
    func = services.jobs.get(job) if job in JOB_NAMES else None
    if func is None:
        raise ApiError(404, "job_unknown")

    body: PipelineRunRequest | None = None
    raw = await request.body()
    if raw.strip():
        if job != "pipeline":  # only ``pipeline`` takes a body (010 §3.1)
            raise _invalid()
        try:
            body = PipelineRunRequest.model_validate_json(raw)
        except ValidationError:
            raise _invalid() from None
        if body.mode != "live" and body.path is not None:
            try:
                await run_in_threadpool(
                    resolve_fixture_dir, services.fixtures_dir, body.mode, body.path
                )
            except FixtureError:
                raise _invalid() from None

    ctx = await run_in_threadpool(_start, services, job, func, body)
    if ctx is None:
        raise ApiError(409, "job_running")
    background.add_task(_run, func, ctx)
    return JobAccepted(job=ctx.job, run_id=ctx.run_id)
