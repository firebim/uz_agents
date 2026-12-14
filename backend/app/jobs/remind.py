"""``remind`` job: every 020 alert intent for today, sent through 030 (REQ-020-11, REQ-030-9).

``python -m app.jobs.remind [--allow-demo]`` runs it from cron through ``run_job_cli``: it
skips with exit code 0 while ``demo_mode`` is on unless ``--allow-demo``, and when another
``remind`` holds the job lock (REQ-000-17·19).

Profiles, eligibilities and notices come from a :class:`RemindSource`. Without a
``source_factory`` (the cron entry) :func:`main` runs the wired job of :mod:`app.jobs.__main__`
over the database (``SqlRemindSource``, every table, the ``job_runs`` record of 050
REQ-050-12). A ``source_factory`` keeps the bare job for tests of this module.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Protocol

from sqlalchemy import Engine
from sqlmodel import Session

from app.core.clock import BusinessClock, RealClock, SystemClock
from app.core.db import create_core_tables, db_clock_reader, make_engine
from app.core.locks import JobContext, JobFunction, run_job_cli
from app.core.logging import install_log_masking
from app.core.settings import ConfigError, load_settings
from app.notify.dispatch import NotifyDeps, notify_intents
from app.notify.notifier import NotifierConfig, TelegramBotApi, load_notifier_config
from app.notify.render import NoticeInfo
from app.notify.store import create_notify_tables, sent_alert_records
from app.rules.alerts import AlertMode, alert_intents_for_user, sent_records
from app.rules.evaluate import is_target
from app.schemas.eligibility import AlertIntent, Eligibility, ProfileInput
from app.schemas.notice import NoticeForRules
from app.schemas.notify import NotifyReport, SentAlert

__all__ = [
    "RemindSource",
    "SourceFactory",
    "compute_intents",
    "run_remind",
    "make_remind_job",
    "main",
]

logger = logging.getLogger("app.jobs.remind")


class RemindSource(Protocol):
    """Read access to 010/020 data for one run."""

    def profiles(self) -> Iterable[tuple[int, ProfileInput]]:
        """Every user with a stored profile."""
        ...

    def notices(self) -> Sequence[NoticeForRules]:
        """Current version of every notice."""
        ...

    def eligibility(
        self, user_id: int, profile: ProfileInput, notice: NoticeForRules, today: dt.date
    ) -> Eligibility | None:
        """Stored (or freshly computed) evaluation of ``user_id`` for ``notice``."""
        ...

    def notice_info(self, notice_id: str) -> NoticeInfo | None:
        """Current version for rendering and the REQ-030-11 check."""
        ...

    def profile(self, user_id: int) -> ProfileInput | None: ...


SourceFactory = Callable[[Engine], RemindSource]


def compute_intents(
    source: RemindSource,
    sent: Sequence[SentAlert],
    today: dt.date,
    mode: AlertMode = "remind",
) -> list[AlertIntent]:
    """020 alert intents of every user for ``today`` from the sent records (REQ-020-11)."""
    records = sent_records(sent)
    notices = list(source.notices())
    targets = [n for n in notices if is_target(n)]
    intents: list[AlertIntent] = []
    for user_id, profile in source.profiles():
        eligibilities: Mapping[str, Eligibility] = {
            n.id: e
            for n in targets
            if (e := source.eligibility(user_id, profile, n, today)) is not None
        }
        intents += alert_intents_for_user(
            user_id=user_id,
            profile=profile,
            notices=notices,
            eligibilities=eligibilities,
            sent=records,
            today=today,
            mode=mode,
        )
    return intents


def run_remind(job: JobContext, *, source: RemindSource, deps: NotifyDeps) -> NotifyReport:
    """One ``remind`` run (REQ-020-11, REQ-030-9)."""
    with Session(job.engine) as session:
        sent = sent_alert_records(session)
    intents = compute_intents(source, sent, job.business.today, "remind")
    return notify_intents(job, intents, deps)


def make_remind_job(
    source_factory: SourceFactory,
    config: NotifierConfig,
    api: TelegramBotApi | None,
) -> JobFunction:
    """A ``JobFunction`` for ``run_job_cli`` / ``POST /admin/jobs/remind``."""

    def job(ctx: JobContext) -> NotifyReport:
        source = source_factory(ctx.engine)
        deps = NotifyDeps(
            config=config, api=api, notices=source.notice_info, profiles=source.profile
        )
        return run_remind(ctx, source=source, deps=deps)

    return job


def main(
    argv: list[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    engine: Engine | None = None,
    real_clock: RealClock | None = None,
    source_factory: SourceFactory | None = None,
    api: TelegramBotApi | None = None,
) -> int:
    """CLI entry point. Returns the exit code (REQ-000-17·19·27, REQ-030-22)."""
    if source_factory is None:
        from app.jobs.__main__ import run_job

        return run_job(
            "remind",
            list(sys.argv[1:] if argv is None else argv),
            environ=environ,
            engine=engine,
            real_clock=real_clock,
            wiring_overrides={"bot_api": api} if api is not None else None,
        )
    parser = argparse.ArgumentParser(prog="python -m app.jobs.remind")
    parser.add_argument("--allow-demo", action="store_true")
    args = parser.parse_args(argv)
    try:
        settings = load_settings("cli", environ)
        config = load_notifier_config(settings)
    except ConfigError:
        return 1  # variable names are already logged
    install_log_masking(settings.secret_values())
    real_clock = real_clock or SystemClock()
    if engine is None:
        engine = make_engine(settings.database_url.get_secret_value())
    create_core_tables(engine)
    create_notify_tables(engine)
    if api is None and config.mode != "log":
        api = TelegramBotApi(settings.telegram_bot_token.get_secret_value(), real_clock=real_clock)
    business_clock = BusinessClock(
        real_clock, env_today=settings.clock_today, db_clock_date=db_clock_reader(engine)
    )
    job = make_remind_job(source_factory, config, api)
    return run_job_cli(
        "remind",
        job,
        engine=engine,
        business_clock=business_clock,
        real_clock=real_clock,
        allow_demo=args.allow_demo,
    )


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
