"""Job CLI: ``python -m app.jobs pipeline|remind|bot_setup [...]`` (000 REQ-000-17, 010 §3.1).

* ``pipeline [--mode live|snapshot|demo_fixture] [--path DIR] [--llm live|recorded]
  [--allow-demo]``: exit 2 on bad arguments (REQ-010-11).
* ``remind [--allow-demo]``.
* ``bot_setup``: 030 REQ-030-6 (no job lock, no ``demo_mode`` check).

``pipeline`` and ``remind`` run through ``run_job_cli`` (job lock, ``demo_mode`` skip with
exit 0, exit 1 when the job raised) with the same job functions as the API, so every run
that holds the lock leaves a ``job_runs`` row (050 REQ-050-12).
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Mapping, Sequence

from sqlalchemy import Engine

from app.core.clock import BusinessClock, RealClock, SystemClock
from app.jobs import JobWiring, build_jobs

__all__ = ["main", "run_job"]

COMMANDS = ("pipeline", "remind", "bot_setup")


def _prepare(environ: Mapping[str, str] | None, engine: Engine | None, real_clock: RealClock):
    """Settings, engine (tables created) and business clock, or ``None`` on a bad env."""
    from app.api.profile_store import create_profile_tables
    from app.core.db import create_core_tables, db_clock_reader, make_engine
    from app.core.logging import install_log_masking
    from app.core.settings import ConfigError, load_settings
    from app.ingest.store import create_notice_tables
    from app.jobs.job_runs import create_job_run_tables
    from app.notify.store import create_notify_tables

    try:
        settings = load_settings("cli", environ)
    except ConfigError:
        return None  # variable names are already logged (REQ-000-27)
    install_log_masking(settings.secret_values())
    if engine is None:
        engine = make_engine(settings.database_url.get_secret_value())
    for create in (
        create_core_tables,
        create_notice_tables,
        create_notify_tables,
        create_profile_tables,
        create_job_run_tables,
    ):
        create(engine)
    business_clock = BusinessClock(
        real_clock, env_today=settings.clock_today, db_clock_date=db_clock_reader(engine)
    )
    return settings, engine, business_clock


def run_job(
    job: str,
    argv: Sequence[str],
    *,
    environ: Mapping[str, str] | None = None,
    engine: Engine | None = None,
    real_clock: RealClock | None = None,
    wiring_overrides: Mapping[str, object] | None = None,
) -> int:
    """Run ``pipeline`` or ``remind`` from the command line; returns the exit code."""
    from app.core.locks import run_job_cli
    from app.core.settings import ConfigError
    from app.jobs import pipeline as pipeline_module

    request = None
    allow_demo = False
    overrides = dict(wiring_overrides or {})
    fixtures_dir = overrides.get("fixtures_dir") or pipeline_module.FIXTURES_DIR
    if job == "pipeline":
        parser = pipeline_module.build_parser()
        try:
            args = parser.parse_args(list(argv))
        except SystemExit as exc:
            return int(exc.code or 0)
        try:
            request = pipeline_module._request_from_args(args, fixtures_dir)  # noqa: SLF001
        except pipeline_module.PipelineInputError as exc:
            print(f"pipeline: invalid arguments ({exc.code})", file=sys.stderr)
            return 2
        allow_demo = args.allow_demo
    else:
        parser = argparse.ArgumentParser(prog="python -m app.jobs remind")
        parser.add_argument("--allow-demo", action="store_true")
        try:
            args = parser.parse_args(list(argv))
        except SystemExit as exc:
            return int(exc.code or 0)
        allow_demo = args.allow_demo

    real_clock = real_clock or SystemClock()
    prepared = _prepare(environ, engine, real_clock)
    if prepared is None:
        return 1
    settings, engine, business_clock = prepared
    wiring = JobWiring(settings=settings, real_clock=real_clock, **overrides)  # type: ignore[arg-type]
    try:
        func = build_jobs(wiring, default_request=request)[job]
        if job == "remind":
            wiring.notify_deps(engine)  # check the notifier settings before the run (REQ-030-22)
    except ConfigError:
        return 1
    return run_job_cli(
        job,  # type: ignore[arg-type]
        func,
        engine=engine,
        business_clock=business_clock,
        real_clock=real_clock,
        allow_demo=allow_demo,
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] not in COMMANDS:
        print(f"usage: python -m app.jobs {{{'|'.join(COMMANDS)}}} [options]", file=sys.stderr)
        return 2
    command, rest = args[0], args[1:]
    if command == "bot_setup":
        from app.jobs import bot_setup

        return bot_setup.main(rest)
    return run_job(command, rest)


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
