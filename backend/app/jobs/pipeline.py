"""``pipeline`` job: collect -> extract -> verify -> store -> evaluate -> notify (000, 010).

This module owns the first four steps (spec 010). ``evaluate`` (020) and ``notify`` (030)
are optional hooks injected by whoever assembles the job, so this file never sends
messages (000 REQ-000-29).

CLI::

    python -m app.jobs.pipeline [--mode live|snapshot|demo_fixture] [--path DIR]
                                [--llm live|recorded] [--allow-demo]

The CLI goes through ``app.core.locks.run_job_cli`` (job lock, ``demo_mode`` skip, exit
codes). Bad arguments (``--llm recorded`` with ``live``, a missing or escaping ``--path``)
end with exit code 2 (REQ-010-11).
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import httpx
from pydantic import ValidationError
from sqlalchemy import Engine

from app.core.clock import BusinessClock, BusinessDate, RealClock, SystemClock
from app.core.locks import JobContext, JobFunction, run_job_cli
from app.ingest.body_text import ParsedPage, content_hash
from app.ingest.collect import (
    Fetcher,
    FetchError,
    FixtureError,
    LiveItem,
    fetch_govuz_page,
    list_live,
    load_fixture,
    resolve_fixture_dir,
    verify_with_feedback,
)
from app.ingest.store import (
    NoticeSnapshotRow,
    NoticeStore,
    NoticeVersionRow,
    create_notice_tables,
    utc,
)
from app.ingest.summary import ensure_summaries
from app.ingest.verify import (
    MAX_BODY_CHARS,
    ExtractOutcome,
    VersionResult,
    build_rules_input,
    verify_version,
)
from app.llm.client import (
    LlmClient,
    LlmError,
    RecordedLlm,
    can_reextract,
    extract_with_retry,
)
from app.llm.prompts import PROMPT_VERSION
from app.schemas.common import SourceKind
from app.schemas.extraction import ExtractionRun, ExtractionSource, LlmExtraction
from app.schemas.notice import NoticeEvent, NoticeForRules, PipelineRunRequest

__all__ = [
    "FIXTURES_DIR",
    "NoticeOutcome",
    "PipelineReport",
    "EvaluateHook",
    "NotifyHook",
    "PipelineDeps",
    "PipelineInputError",
    "PipelineNoticeError",
    "run_pipeline",
    "make_pipeline_job",
    "build_parser",
    "main",
]

logger = logging.getLogger("app.jobs")

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "fixtures"
"""Repository ``fixtures/`` (the CLI runs from a checkout of the repository)."""

OutcomeStatus = Literal[
    "new_version",
    "unchanged",
    "fallback_snapshot",
    "fetch_failed",
    "fixture_kind_mismatch",
    "fixture_invalid",
    "failed",
]


@dataclass
class NoticeOutcome:
    """What happened to one notice in this run (kept in the job summary, 050)."""

    notice_id: str
    status: OutcomeStatus
    version: int | None = None
    kind: str | None = None
    verification: str | None = None
    reason_codes: list[str] = field(default_factory=list)
    became_current: bool = False
    extraction_source: ExtractionSource | None = None


@dataclass
class PipelineReport:
    run_id: str
    mode: SourceKind
    llm: str
    outcomes: list[NoticeOutcome] = field(default_factory=list)
    list_failures: list[str] = field(default_factory=list)
    llm_calls: int = 0
    rules_inputs: list[NoticeForRules] = field(default_factory=list)


EvaluateHook = Callable[[Sequence[NoticeForRules], BusinessDate], object]
"""020 evaluate step: every current ``NoticeForRules`` and the run's business date."""

NotifyHook = Callable[[PipelineReport, BusinessDate], object]
"""030 notify step, after evaluate."""


class PipelineNoticeError(Exception):
    """Some notices failed with an unexpected error. The others were committed; the job
    still ends as failed so the run record shows it (050 ``job_runs``)."""

    def __init__(self, notice_ids: list[str], report: PipelineReport | None = None) -> None:
        super().__init__("notice_failed")
        self.notice_ids = notice_ids
        self.report = report  # the whole run, for the job_runs summary


class PipelineInputError(Exception):
    """The run request itself is invalid (CLI exit 2, API 422 ``invalid_request``)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class PipelineDeps:
    """Everything the pipeline talks to. Tests inject fakes here."""

    real_clock: RealClock
    llm_factory: Callable[[], LlmClient] | None = None
    http_client_factory: Callable[[], httpx.Client] | None = None
    fixtures_dir: Path = FIXTURES_DIR
    sleep: Callable[[float], None] | None = None
    evaluate: EvaluateHook | None = None
    notify: NotifyHook | None = None


class _CountingLlm:
    """Wraps the live client to count calls (for the report and tests)."""

    def __init__(self, inner: LlmClient, report: PipelineReport) -> None:
        self._inner = inner
        self._report = report
        self.model = inner.model

    def extract(self, body_text: str) -> LlmExtraction:
        self._report.llm_calls += 1
        return self._inner.extract(body_text)

    @property
    def can_reextract(self) -> bool:
        return can_reextract(self._inner)

    def reextract(
        self, body_text: str, previous: LlmExtraction, issues: Sequence[tuple[str, str]]
    ) -> LlmExtraction:
        self._report.llm_calls += 1
        return self._inner.reextract(body_text, previous, issues)  # type: ignore[attr-defined]

    def summarize(self, body_text: str, lang):  # type: ignore[no-untyped-def]
        self._report.llm_calls += 1
        return self._inner.summarize(body_text, lang)


@dataclass
class _Input:
    """One page ready for DT-010-28~32."""

    notice_id: str
    source_url: str
    raw_html: str
    page: ParsedPage
    fetched_at: dt.datetime
    published_on: dt.date | None


class _Run:
    def __init__(
        self,
        deps: PipelineDeps,
        request: PipelineRunRequest,
        run_id: str,
        store: NoticeStore,
    ) -> None:
        self.deps = deps
        self.request = request
        self.store = store
        self.report = PipelineReport(run_id=run_id, mode=request.mode, llm=request.llm)
        self._live_llm: _CountingLlm | None = None
        self._recorded: RecordedLlm | None = None

    def now(self) -> dt.datetime:
        return self.deps.real_clock.now()

    # --- LLM ---------------------------------------------------------------------------

    def live_llm(self) -> _CountingLlm | None:
        if self.request.llm != "live" or self.deps.llm_factory is None:
            return None
        if self._live_llm is None:
            self._live_llm = _CountingLlm(self.deps.llm_factory(), self.report)
        return self._live_llm

    def extract(
        self, body_text: str, chash: str
    ) -> tuple[LlmExtraction | None, ExtractOutcome, ExtractionSource, str]:
        """REQ-010-7·9·10·11·12: too long, recorded, cache, then the LLM with one retry."""
        recorded = self.request.llm == "recorded"
        source: ExtractionSource = "recorded" if recorded else "llm"
        if len(body_text) > MAX_BODY_CHARS:
            model = self._recorded.model if recorded and self._recorded else self._model()
            return None, "too_long", source, model  # DT-010-20
        if recorded:
            assert self._recorded is not None
            try:
                return self._recorded.extract(body_text), "ok", "recorded", self._recorded.model
            except LlmError as exc:
                logger.warning("recorded_llm_failed reason=%s", exc.reason)
                return None, "llm_failed", "recorded", self._recorded.model
        model = self._model()
        cached = self.store.get_cached_extraction(chash, PROMPT_VERSION, model)
        if cached is not None:
            try:
                return LlmExtraction.model_validate(cached), "ok", "cache", model
            except ValidationError:
                logger.warning("extraction_cache_invalid")
        llm = self.live_llm()
        if llm is None:
            return None, "llm_failed", "llm", model
        # No DB transaction stays open during the (up to 2 x 60 s) LLM call. What is stored
        # so far (notice row, snapshot) is safe on its own: a snapshot without a version is
        # extracted again on the next run (DT-010-30, ``ingest``).
        self.store.commit()
        try:
            extraction = extract_with_retry(llm, body_text)
        except LlmError:
            return None, "llm_failed", "llm", model  # DT-010-21
        return extraction, "ok", "llm", model  # cached by ``new_version`` after repairs

    def repair(
        self, snapshot: NoticeSnapshotRow, extraction: LlmExtraction, result: VersionResult
    ) -> tuple[LlmExtraction, VersionResult]:
        """Bounded re-extraction of a fresh live answer that is held (T-28, ADR-0006 D1)."""
        llm = self.live_llm()
        if result.passed or llm is None or not llm.can_reextract:
            return extraction, result
        inputs = {
            "notice_id": snapshot.notice_id,
            "body_text": snapshot.body_text,
            "published_on": snapshot.published_on,
        }
        self.store.commit()  # as in ``extract``: no transaction stays open during LLM calls
        done = verify_with_feedback(llm, extraction=extraction, **inputs)
        assert done.extraction is not None
        return done.extraction, done.result

    def _model(self) -> str:
        llm = self.live_llm()
        return llm.model if llm is not None else "unconfigured"

    # --- DT-010-28~32 ------------------------------------------------------------------

    def ingest(
        self, item: _Input, *, source_kind: SourceKind, snapshot_at: dt.datetime | None
    ) -> NoticeOutcome:
        """Store a fetched (or fixture) page; extract only for a new hash."""
        chash = content_hash(item.page.body_text)
        latest = self.store.latest_snapshot(item.notice_id)
        self.store.upsert_notice(
            item.notice_id,
            source_url=item.source_url,
            source_kind=source_kind,
            snapshot_at=snapshot_at,
            last_seen_at=self.now(),
        )
        if latest is not None and latest.content_hash == chash:  # DT-010-29 / 32
            if self.store.version_for_hash(item.notice_id, chash) is not None:
                return NoticeOutcome(item.notice_id, "unchanged")
            return self.new_version(latest, status="new_version")  # interrupted earlier run
        snapshot = self.store.add_snapshot(  # DT-010-28 / 32
            NoticeSnapshotRow(
                notice_id=item.notice_id,
                content_hash=chash,
                raw_html=item.raw_html,
                body_text=item.page.body_text,
                html_title=item.page.html_title,
                published_on=item.published_on,
                source_kind=source_kind,
                source_url=item.source_url,
                fetched_at=item.fetched_at,
            )
        )
        return self.new_version(snapshot, status="new_version")

    def fallback(self, notice_id: str, source_url: str, reason: str) -> NoticeOutcome:
        """DT-010-30·31: a page could not be fetched."""
        latest = self.store.latest_snapshot(notice_id)
        if latest is None:  # DT-010-31
            logger.warning("fetch_failed notice_id=%s reason=%s", notice_id, reason)
            return NoticeOutcome(notice_id, "fetch_failed", reason_codes=["fetch_failed"])
        notice = self.store.get_notice(notice_id)
        self.store.upsert_notice(  # DT-010-30: [CACHED] with the snapshot's fetch time
            notice_id,
            source_url=notice.source_url if notice is not None else source_url,
            source_kind="snapshot",
            snapshot_at=utc(latest.fetched_at),
            last_seen_at=None,
        )
        logger.info("fetch_failed_fallback notice_id=%s reason=%s", notice_id, reason)
        if self.store.version_for_hash(notice_id, latest.content_hash) is None:
            outcome = self.new_version(latest, status="fallback_snapshot")
            return outcome
        return NoticeOutcome(notice_id, "fallback_snapshot", reason_codes=["fetch_failed"])

    def new_version(self, snapshot: NoticeSnapshotRow, *, status: OutcomeStatus) -> NoticeOutcome:
        notice = self.store.get_notice(snapshot.notice_id)
        assert notice is not None and snapshot.id is not None
        version = notice.latest_version + 1
        started = self.now()
        extraction, outcome, source, model = self.extract(snapshot.body_text, snapshot.content_hash)
        result = verify_version(
            notice_id=notice.id,
            body_text=snapshot.body_text,
            published_on=snapshot.published_on,
            extraction=extraction,
            outcome=outcome,
        )
        if source == "llm" and extraction is not None:
            extraction, result = self.repair(snapshot, extraction, result)
            # Only now: after a crash between the calls, the next run starts over instead of
            # reading a failed answer from the cache (REQ-010-10).
            self.store.put_cached_extraction(
                snapshot.content_hash, PROMPT_VERSION, model, extraction.model_dump(mode="json")
            )
        snapshot_at = utc(notice.snapshot_at) if notice.source_kind == "snapshot" else None
        rules = build_rules_input(
            notice_id=notice.id,
            version=version,
            result=result,
            published_on=snapshot.published_on,
            source_kind=notice.source_kind,  # type: ignore[arg-type]
            source_url=notice.source_url,
            snapshot_at=snapshot_at,
        )
        created = self.now()
        self.store.add_version(
            NoticeVersionRow(
                notice_id=notice.id,
                version=version,
                snapshot_id=snapshot.id,
                content_hash=snapshot.content_hash,
                kind=result.kind,
                verification=result.verification,
                hold_reason=result.hold_reason,
                extraction=extraction.model_dump(mode="json") if extraction else None,
                rules_input=rules.model_dump(mode="json") if rules is not None else None,
                issues=[i.model_dump() for i in result.issues],
                documents=result.documents,
                submit_where=result.submit_where,
                created_at=created,
            )
        )
        self.store.add_run(
            ExtractionRun(
                run_id=self.report.run_id,
                notice_id=notice.id,
                version=version,
                model=model,
                prompt_version=PROMPT_VERSION,
                duration_ms=max(0, int((created - started).total_seconds() * 1000)),
                extraction_source=source,
                issues=result.issues,
                kind=result.kind,
                verification=result.verification,
                created_at=created,
            )
        )
        previous_current = notice.current_version
        notice.latest_version = version
        # Every passed version becomes current (REQ-010-18), also an ``info`` version without
        # a published date that is not handed to 020 (rules_input is None, 010 §3.3).
        became_current = result.passed
        if became_current:
            self._record_event(notice.id, version, previous_current, result, created)
            notice.current_version = version
            self._summaries(snapshot)
        # REQ-010-19: a version that did not pass leaves the current version alone.
        self.store.session.add(notice)
        self.store.session.flush()
        logger.info(
            "notice_version notice_id=%s version=%d kind=%s verification=%s source=%s",
            notice.id,
            version,
            result.kind,
            result.verification,
            source,
        )
        return NoticeOutcome(
            notice.id,
            status,
            version=version,
            kind=result.kind,
            verification=result.verification,
            reason_codes=result.reason_codes,
            became_current=became_current,
            extraction_source=source,
        )

    def _record_event(
        self,
        notice_id: str,
        version: int,
        previous_current: int | None,
        result: VersionResult,
        created: dt.datetime,
    ) -> None:
        if previous_current is None:
            event = NoticeEvent(
                notice_id=notice_id,
                version=version,
                kind="notice_verified",
                old_deadline=None,
                new_deadline=result.deadline if result.kind == "opportunity" else None,
                created_at=created,
            )
        else:
            previous = self.store.get_version(notice_id, previous_current)
            old = None
            if previous is not None and previous.rules_input is not None:
                raw = previous.rules_input.get("deadline")
                old = dt.date.fromisoformat(raw) if raw else None
            new = result.deadline if result.kind == "opportunity" else None
            if old == new:
                return
            event = NoticeEvent(
                notice_id=notice_id,
                version=version,
                kind="deadline_changed",
                old_deadline=old,
                new_deadline=new,
                created_at=created,
            )
        self.store.add_event(event)

    def _summaries(self, snapshot: NoticeSnapshotRow) -> None:
        """REQ-010-21. Never fails the version; skipped without a live LLM."""
        try:
            ensure_summaries(
                self.store,
                content_hash=snapshot.content_hash,
                body_text=snapshot.body_text,
                llm=self.live_llm(),
            )
        except Exception as exc:  # summaries are display only
            logger.warning("summary_step_failed error=%s", type(exc).__name__)

    # --- modes -------------------------------------------------------------------------

    def run_fixture(self) -> None:
        """DT-010-32: one fixture directory, no network."""
        mode = self.request.mode
        assert self.request.path is not None
        directory = resolve_fixture_dir(self.deps.fixtures_dir, mode, self.request.path)
        try:
            fixture = load_fixture(directory, mode)
        except FixtureError as exc:
            logger.warning("fixture_rejected path=%s code=%s", directory.name, exc.code)
            status: OutcomeStatus = (
                "fixture_kind_mismatch"
                if exc.code == "fixture_kind_mismatch"
                else "fixture_invalid"
            )
            self.report.outcomes.append(
                NoticeOutcome(directory.name, status, reason_codes=[exc.code])
            )
            return
        if self.request.llm == "recorded":
            self._recorded = RecordedLlm(fixture.llm_json)
        item = _Input(
            notice_id=fixture.notice_id,
            source_url=fixture.source_url,
            raw_html=fixture.raw_html,
            page=fixture.page,
            fetched_at=fixture.fetched_at,
            published_on=fixture.published_on,  # meta.json, unchanged (REQ-010-5)
        )
        snapshot_at = fixture.fetched_at if mode == "snapshot" else None
        self._each(
            fixture.notice_id, lambda: self.ingest(item, source_kind=mode, snapshot_at=snapshot_at)
        )

    def _each(self, notice_id: str, step: Callable[[], NoticeOutcome]) -> None:
        """Process and commit one notice. An unexpected error rolls back only that notice."""
        try:
            outcome = step()
            self.store.commit()
        except Exception as exc:
            self.store.rollback()
            logger.error("notice_failed notice_id=%s error=%s", notice_id, type(exc).__name__)
            outcome = NoticeOutcome(notice_id, "failed", reason_codes=[type(exc).__name__])
        self.report.outcomes.append(outcome)

    def run_live(self) -> None:
        """REQ-010-1·4, DT-010-28~31."""
        client = self.deps.http_client_factory() if self.deps.http_client_factory else None
        kwargs = {} if self.deps.sleep is None else {"sleep": self.deps.sleep}
        fetcher = Fetcher(client, **kwargs)  # type: ignore[arg-type]
        try:
            listing = list_live(fetcher)
            self.report.list_failures = listing.list_failures
            for item in listing.items:
                self._each(item.notice_id, lambda item=item: self._live_item(fetcher, item))
        finally:
            fetcher.close()
            if client is not None:
                client.close()

    def _live_item(self, fetcher: Fetcher, item: LiveItem) -> NoticeOutcome:
        if item.tme_post is not None:
            post = item.tme_post
            data = _Input(
                notice_id=item.notice_id,
                source_url=item.source_url,
                raw_html=post.raw_html,
                page=post.page,
                fetched_at=self.now(),
                published_on=post.page.published_on,
            )
            return self.ingest(data, source_kind="live", snapshot_at=None)
        try:
            raw_html, page = fetch_govuz_page(fetcher, item.source_url)
        except FetchError as exc:
            return self.fallback(item.notice_id, item.source_url, exc.reason)
        data = _Input(
            notice_id=item.notice_id,
            source_url=item.source_url,
            raw_html=raw_html,
            page=page,
            fetched_at=self.now(),  # RealClock (REQ-010-2)
            published_on=page.published_on,
        )
        return self.ingest(data, source_kind="live", snapshot_at=None)


def _check_request(request: PipelineRunRequest, fixtures_dir: Path) -> None:
    if request.mode == "live":
        if request.llm == "recorded":
            raise PipelineInputError("recorded_needs_fixture_mode")
        return
    if request.path is None:
        raise PipelineInputError("path_required")
    try:
        resolve_fixture_dir(fixtures_dir, request.mode, request.path)
    except FixtureError as exc:
        raise PipelineInputError(exc.code) from None


def run_pipeline(
    engine: Engine,
    request: PipelineRunRequest,
    deps: PipelineDeps,
    *,
    run_id: str,
    business: BusinessDate | None = None,
) -> PipelineReport:
    """Run collect -> extract -> verify -> store, then the evaluate and notify hooks.

    Each notice is committed on its own so one bad notice does not undo the others, and no
    transaction is open during LLM calls. Notices that failed unexpectedly make the run
    raise :class:`PipelineNoticeError` after the hooks ran for the others.
    ``business`` is the run's business date; only the hooks use it (REQ-010-20).
    """
    _check_request(request, deps.fixtures_dir)
    create_notice_tables(engine)
    with NoticeStore.scope(engine) as store:
        run = _Run(deps, request, run_id, store)
        if request.mode == "live":
            run.run_live()
        else:
            run.run_fixture()
        report = run.report
    with NoticeStore.scope(engine) as store:
        report.rules_inputs = store.list_rules_inputs()
    if business is not None and deps.evaluate is not None:
        deps.evaluate(report.rules_inputs, business)
    if business is not None and deps.notify is not None:
        deps.notify(report, business)
    logger.info(
        "pipeline_done run_id=%s mode=%s notices=%d llm_calls=%d",
        run_id,
        request.mode,
        len(report.outcomes),
        report.llm_calls,
    )
    failed = [o.notice_id for o in report.outcomes if o.status == "failed"]
    if failed:
        raise PipelineNoticeError(failed, report)
    return report


def make_pipeline_job(
    deps: PipelineDeps, default_request: PipelineRunRequest | None = None
) -> JobFunction:
    """A ``JobFunction`` for ``run_job_cli`` and ``POST /admin/jobs/pipeline``.

    The API passes its ``PipelineRunRequest`` as ``ctx.request``; the CLI uses
    ``default_request``.
    """

    def pipeline_job(ctx: JobContext) -> PipelineReport:
        request = ctx.request if isinstance(ctx.request, PipelineRunRequest) else None
        request = request or default_request or PipelineRunRequest()
        return run_pipeline(
            ctx.engine,
            request,
            deps,
            run_id=ctx.run_id,
            business=ctx.business,
        )

    return pipeline_job


# --- CLI ---------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.jobs pipeline")
    parser.add_argument("--mode", choices=["live", "snapshot", "demo_fixture"], default="live")
    parser.add_argument("--path", default=None)
    parser.add_argument("--llm", choices=["live", "recorded"], default="live")
    parser.add_argument("--allow-demo", action="store_true")
    return parser


def _cli_path(raw: str, fixtures_dir: Path) -> Path:
    """``--path`` as given (from the working directory or the repository root), else as a
    name under the mode's fixture root. The result is checked by ``resolve_fixture_dir``."""
    given = Path(raw)
    if given.is_absolute():
        return given.resolve()
    for base in (Path.cwd(), fixtures_dir.parent):
        candidate = base / given
        if candidate.exists():
            return candidate.resolve()
    return given


def _request_from_args(args: argparse.Namespace, fixtures_dir: Path) -> PipelineRunRequest:
    if args.mode == "live" and args.llm == "recorded":
        raise PipelineInputError("recorded_needs_fixture_mode")  # REQ-010-11
    if args.mode != "live" and not args.path:
        raise PipelineInputError("path_required")
    if args.mode == "live" and args.path:
        raise PipelineInputError("path_not_allowed")  # same rule as PipelineRunRequest
    path = None
    if args.mode != "live":
        try:
            directory = resolve_fixture_dir(
                fixtures_dir, args.mode, _cli_path(args.path, fixtures_dir)
            )
        except FixtureError as exc:
            raise PipelineInputError(exc.code) from None
        root = directory.parent
        path = directory.relative_to(root).as_posix()
    try:
        request = PipelineRunRequest(mode=args.mode, path=path, llm=args.llm)
    except ValidationError:
        raise PipelineInputError("invalid_request") from None
    _check_request(request, fixtures_dir)
    return request


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: dict[str, str] | None = None,
    engine: Engine | None = None,
    deps: PipelineDeps | None = None,
    business_clock: BusinessClock | None = None,
) -> int:
    """CLI entry. Returns the exit code (0 ran or skipped, 1 job error, 2 bad arguments).

    The cron entry (``python -m app.jobs.pipeline``, no ``deps``/``business_clock``) runs the
    fully wired job of :mod:`app.jobs.__main__`: every table, the notifier settings check
    (030 REQ-030-22), the 020 evaluate and 030 notify hooks and the ``job_runs`` record
    (050 REQ-050-12). ``deps`` keeps the bare 010 job for tests of this module.
    """
    if deps is None and business_clock is None:
        from app.jobs.__main__ import run_job

        return run_job(
            "pipeline", list(sys.argv[1:] if argv is None else argv), environ=environ, engine=engine
        )
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    fixtures_dir = deps.fixtures_dir if deps is not None else FIXTURES_DIR
    try:
        request = _request_from_args(args, fixtures_dir)
    except PipelineInputError as exc:
        print(f"pipeline: invalid arguments ({exc.code})", file=sys.stderr)
        return 2

    from app.core.db import create_core_tables, db_clock_reader, make_engine
    from app.core.logging import install_log_masking
    from app.core.settings import ConfigError, load_settings
    from app.llm.client import QwenClient

    try:
        settings = load_settings("cli", environ)
    except ConfigError:
        return 1
    install_log_masking(settings.secret_values())
    real_clock = deps.real_clock if deps is not None else SystemClock()
    if engine is None:
        engine = make_engine(settings.database_url.get_secret_value())
    create_core_tables(engine)
    if business_clock is None:
        business_clock = BusinessClock(
            real_clock, env_today=settings.clock_today, db_clock_date=db_clock_reader(engine)
        )
    if deps is None:

        def llm_factory() -> LlmClient:
            return QwenClient(
                base_url=settings.llm_base_url.get_secret_value(),
                api_key=settings.llm_api_key.get_secret_value(),
                model=settings.llm_model,
            )

        deps = PipelineDeps(real_clock=real_clock, llm_factory=llm_factory)
    return run_job_cli(
        "pipeline",
        make_pipeline_job(deps, request),
        engine=engine,
        business_clock=business_clock,
        real_clock=real_clock,
        allow_demo=args.allow_demo,
    )


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
