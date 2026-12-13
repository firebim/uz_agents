"""Notice storage (010 §3.4): notices, snapshots, versions, caches, events, extraction runs.

Times are stored as UTC. SQLite gives naive datetimes back, so readers re-attach UTC.
``rules_input`` is stored per ``passed`` version; the source fields (``source_kind``,
``source_url``, ``snapshot_at``) handed to 020 always come from the current ``notices``
row (010 §3.3).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import JSON, Column, DateTime, Engine, Text, UniqueConstraint
from sqlmodel import Field, Session, SQLModel, col, select

from app.schemas.common import Lang
from app.schemas.extraction import ExtractionRun, VerificationIssue
from app.schemas.notice import NoticeEvent, NoticeForRules

__all__ = [
    "NoticeRow",
    "NoticeSnapshotRow",
    "NoticeVersionRow",
    "ExtractionCacheRow",
    "NoticeSummaryRow",
    "NoticeEventRow",
    "ExtractionRunRow",
    "NOTICE_TABLES",
    "create_notice_tables",
    "utc",
    "NoticeStore",
]


_TS = DateTime(timezone=True)
"""UTC timestamps (``timestamptz`` on Postgres)."""


def utc(value: dt.datetime | None) -> dt.datetime | None:
    """Aware UTC datetime (naive values from SQLite are UTC)."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=dt.UTC)
    return value.astimezone(dt.UTC)


class NoticeRow(SQLModel, table=True):
    __tablename__ = "notices"

    id: str = Field(primary_key=True)
    source_url: str
    source_kind: str
    snapshot_at: dt.datetime | None = Field(default=None, nullable=True, sa_type=_TS)
    current_version: int | None = Field(default=None, nullable=True)
    latest_version: int = 0
    last_seen_at: dt.datetime | None = Field(default=None, nullable=True, sa_type=_TS)


class NoticeSnapshotRow(SQLModel, table=True):
    __tablename__ = "notice_snapshots"

    id: int | None = Field(default=None, primary_key=True)
    notice_id: str = Field(index=True)
    content_hash: str = Field(index=True)
    raw_html: str = Field(sa_column=Column(Text, nullable=False))
    body_text: str = Field(sa_column=Column(Text, nullable=False))
    html_title: str
    published_on: dt.date | None = Field(default=None, nullable=True)
    source_kind: str
    source_url: str
    fetched_at: dt.datetime = Field(sa_type=_TS)


class NoticeVersionRow(SQLModel, table=True):
    __tablename__ = "notice_versions"

    notice_id: str = Field(primary_key=True)
    version: int = Field(primary_key=True)
    snapshot_id: int
    content_hash: str
    kind: str | None = Field(default=None, nullable=True)
    verification: str
    hold_reason: str | None = Field(default=None, nullable=True)
    extraction: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    rules_input: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON))
    issues: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    documents: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    submit_where: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: dt.datetime = Field(sa_type=_TS)


class ExtractionCacheRow(SQLModel, table=True):
    __tablename__ = "extraction_cache"

    content_hash: str = Field(primary_key=True)
    prompt_version: str = Field(primary_key=True)
    model: str = Field(primary_key=True)
    extraction: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))


class NoticeSummaryRow(SQLModel, table=True):
    __tablename__ = "notice_summaries"

    content_hash: str = Field(primary_key=True)
    lang: str = Field(primary_key=True)
    text: str = Field(sa_column=Column(Text, nullable=False))


class NoticeEventRow(SQLModel, table=True):
    __tablename__ = "notice_events"

    notice_id: str = Field(primary_key=True)
    version: int = Field(primary_key=True)
    kind: str = Field(primary_key=True)
    old_deadline: dt.date | None = Field(default=None, nullable=True)
    new_deadline: dt.date | None = Field(default=None, nullable=True)
    created_at: dt.datetime = Field(sa_type=_TS)


class ExtractionRunRow(SQLModel, table=True):
    __tablename__ = "extraction_runs"
    __table_args__ = (UniqueConstraint("run_id", "notice_id", "version"),)

    id: int | None = Field(default=None, primary_key=True)
    run_id: str = Field(index=True)
    notice_id: str = Field(index=True)
    version: int
    model: str
    prompt_version: str
    duration_ms: int
    extraction_source: str
    issues: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    kind: str | None = Field(default=None, nullable=True)
    verification: str
    created_at: dt.datetime = Field(sa_type=_TS)


NOTICE_TABLES = (
    NoticeRow,
    NoticeSnapshotRow,
    NoticeVersionRow,
    ExtractionCacheRow,
    NoticeSummaryRow,
    NoticeEventRow,
    ExtractionRunRow,
)


def create_notice_tables(engine: Engine) -> None:
    """Create the 010 tables if they are missing."""
    SQLModel.metadata.create_all(
        engine,
        tables=[t.__table__ for t in NOTICE_TABLES],  # type: ignore[attr-defined]
    )


class NoticeStore:
    """Repository over one SQLModel session. The caller commits (or uses :meth:`scope`)."""

    def __init__(self, session: Session) -> None:
        self.session = session

    @classmethod
    @contextmanager
    def scope(cls, engine: Engine) -> Iterator[NoticeStore]:
        with Session(engine) as session:
            try:
                yield cls(session)
                session.commit()
            except BaseException:
                session.rollback()
                raise

    def commit(self) -> None:
        self.session.commit()

    def rollback(self) -> None:
        self.session.rollback()

    # --- notices / snapshots -----------------------------------------------------------

    def get_notice(self, notice_id: str) -> NoticeRow | None:
        return self.session.get(NoticeRow, notice_id)

    def list_notice_rows(self) -> list[NoticeRow]:
        return list(self.session.exec(select(NoticeRow).order_by(col(NoticeRow.id))))

    def upsert_notice(
        self,
        notice_id: str,
        *,
        source_url: str,
        source_kind: str,
        snapshot_at: dt.datetime | None,
        last_seen_at: dt.datetime | None,
    ) -> NoticeRow:
        row = self.get_notice(notice_id)
        if row is None:
            row = NoticeRow(id=notice_id, source_url=source_url, source_kind=source_kind)
        row.source_url = source_url
        row.source_kind = source_kind
        row.snapshot_at = snapshot_at
        if last_seen_at is not None:
            row.last_seen_at = last_seen_at
        self.session.add(row)
        self.session.flush()
        return row

    def latest_snapshot(self, notice_id: str) -> NoticeSnapshotRow | None:
        stmt = (
            select(NoticeSnapshotRow)
            .where(NoticeSnapshotRow.notice_id == notice_id)
            .order_by(col(NoticeSnapshotRow.id).desc())
        )
        return self.session.exec(stmt).first()

    def get_snapshot(self, snapshot_id: int) -> NoticeSnapshotRow | None:
        return self.session.get(NoticeSnapshotRow, snapshot_id)

    def add_snapshot(self, row: NoticeSnapshotRow) -> NoticeSnapshotRow:
        self.session.add(row)
        self.session.flush()
        return row

    # --- versions ----------------------------------------------------------------------

    def get_version(self, notice_id: str, version: int) -> NoticeVersionRow | None:
        return self.session.get(NoticeVersionRow, (notice_id, version))

    def versions(self, notice_id: str) -> list[NoticeVersionRow]:
        stmt = (
            select(NoticeVersionRow)
            .where(NoticeVersionRow.notice_id == notice_id)
            .order_by(col(NoticeVersionRow.version))
        )
        return list(self.session.exec(stmt))

    def version_for_hash(self, notice_id: str, content_hash: str) -> NoticeVersionRow | None:
        stmt = select(NoticeVersionRow).where(
            NoticeVersionRow.notice_id == notice_id,
            NoticeVersionRow.content_hash == content_hash,
        )
        return self.session.exec(stmt).first()

    def add_version(self, row: NoticeVersionRow) -> NoticeVersionRow:
        self.session.add(row)
        self.session.flush()
        return row

    # --- caches ------------------------------------------------------------------------

    def get_cached_extraction(
        self, content_hash: str, prompt_version: str, model: str
    ) -> dict[str, Any] | None:
        row = self.session.get(ExtractionCacheRow, (content_hash, prompt_version, model))
        return row.extraction if row is not None else None

    def put_cached_extraction(
        self, content_hash: str, prompt_version: str, model: str, extraction: dict[str, Any]
    ) -> None:
        row = self.session.get(ExtractionCacheRow, (content_hash, prompt_version, model))
        if row is None:
            row = ExtractionCacheRow(
                content_hash=content_hash,
                prompt_version=prompt_version,
                model=model,
                extraction=extraction,
            )
        else:  # replace a broken entry with the new answer
            row.extraction = extraction
        self.session.add(row)
        self.session.flush()

    def get_summary(self, content_hash: str, lang: str) -> str | None:
        row = self.session.get(NoticeSummaryRow, (content_hash, lang))
        return row.text if row is not None else None

    def put_summary(self, content_hash: str, lang: str, text: str) -> None:
        row = self.session.get(NoticeSummaryRow, (content_hash, lang))
        if row is None:
            row = NoticeSummaryRow(content_hash=content_hash, lang=lang, text=text)
        else:
            row.text = text
        self.session.add(row)
        self.session.flush()

    # --- events / runs -----------------------------------------------------------------

    def add_event(self, event: NoticeEvent) -> bool:
        """Insert once per ``(notice_id, version, kind)``. ``False`` if it already exists."""
        key = (event.notice_id, event.version, event.kind)
        if self.session.get(NoticeEventRow, key) is not None:
            return False
        self.session.add(NoticeEventRow(**event.model_dump()))
        self.session.flush()
        return True

    def events(self, notice_id: str | None = None) -> list[NoticeEvent]:
        stmt = select(NoticeEventRow).order_by(
            col(NoticeEventRow.notice_id), col(NoticeEventRow.version)
        )
        if notice_id is not None:
            stmt = stmt.where(NoticeEventRow.notice_id == notice_id)
        return [
            NoticeEvent(
                notice_id=r.notice_id,
                version=r.version,
                kind=r.kind,  # type: ignore[arg-type]
                old_deadline=r.old_deadline,
                new_deadline=r.new_deadline,
                created_at=utc(r.created_at),  # type: ignore[arg-type]
            )
            for r in self.session.exec(stmt)
        ]

    def add_run(self, run: ExtractionRun) -> None:
        data = run.model_dump(mode="json")
        data["created_at"] = run.created_at
        self.session.add(ExtractionRunRow(**data))
        self.session.flush()

    def runs(self, notice_id: str) -> list[ExtractionRun]:
        stmt = (
            select(ExtractionRunRow)
            .where(ExtractionRunRow.notice_id == notice_id)
            .order_by(col(ExtractionRunRow.id))
        )
        return [
            ExtractionRun(
                run_id=r.run_id,
                notice_id=r.notice_id,
                version=r.version,
                model=r.model,
                prompt_version=r.prompt_version,
                duration_ms=r.duration_ms,
                extraction_source=r.extraction_source,  # type: ignore[arg-type]
                issues=[VerificationIssue.model_validate(i) for i in r.issues],
                kind=r.kind,  # type: ignore[arg-type]
                verification=r.verification,  # type: ignore[arg-type]
                created_at=utc(r.created_at),  # type: ignore[arg-type]
            )
            for r in self.session.exec(stmt)
        ]

    # --- 020 / API readers --------------------------------------------------------------

    def current_version_row(self, notice_id: str) -> NoticeVersionRow | None:
        notice = self.get_notice(notice_id)
        if notice is None or notice.current_version is None:
            return None
        return self.get_version(notice_id, notice.current_version)

    def rules_input(self, notice_id: str) -> NoticeForRules | None:
        """``NoticeForRules`` of the current version with the notice's current source."""
        notice = self.get_notice(notice_id)
        if notice is None or notice.current_version is None:
            return None
        row = self.get_version(notice_id, notice.current_version)
        if row is None or row.rules_input is None:
            return None
        data = dict(row.rules_input)
        data["source_kind"] = notice.source_kind
        data["source_url"] = notice.source_url
        snapshot_at = utc(notice.snapshot_at) if notice.source_kind == "snapshot" else None
        data["snapshot_at"] = snapshot_at.isoformat() if snapshot_at is not None else None
        return NoticeForRules.model_validate(data)

    def list_rules_inputs(self) -> list[NoticeForRules]:
        """Current version of every notice that has one (020 ``list_notices``)."""
        out: list[NoticeForRules] = []
        for notice in self.list_notice_rows():
            rules = self.rules_input(notice.id)
            if rules is not None:
                out.append(rules)
        return out

    def html_title(self, notice_id: str) -> str | None:
        row = self.current_version_row(notice_id)
        if row is None:
            return None
        snapshot = self.get_snapshot(row.snapshot_id)
        return snapshot.html_title if snapshot is not None else None

    def notice_title(self, notice_id: str, lang: Lang) -> str:
        """Summary in ``lang`` for the current version, else ``html_title`` (REQ-010-21).

        The stored summary is checked again with the same rule as ``GET /notices/{id}``.
        """
        from app.ingest.summary import display_title  # summary imports this module

        row = self.current_version_row(notice_id)
        if row is None:
            return notice_id
        html_title = self.html_title(notice_id) or notice_id
        return display_title(self.get_summary(row.content_hash, lang), lang, html_title)
