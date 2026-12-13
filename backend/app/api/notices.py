"""``GET /notices/{id}`` (010 §3.5). initData auth; values come from the current version.

The router is self-contained. Whoever assembles the app wires three dependencies (like the
020 routers in ``app.api.profile_store``):

- ``get_notice_reader``: a :class:`NoticeReader` (``SqlNoticeReader(engine)`` in production);
- ``get_current_user``: the verified initData user (shared with the 020 routers);
- ``get_calendar_url_builder``: 030's ``calendar_url`` rule (030 §3.1). Until 030 is wired
  it answers ``null``.

``get_notice_lang`` gives the user's language; by default it is the first-visit rule on
``language_code`` (000 REQ-000-21) and can be replaced by the stored profile ``lang``.
404 ``notice_not_found``: unknown id, no current version (only ``held``/``extract_failed``),
or a current version of kind ``info``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Protocol

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from sqlmodel import Session

from app.api.profile_store import CurrentUser, default_lang, error_response, get_current_user
from app.ingest.store import NoticeStore
from app.ingest.summary import display_title
from app.schemas.common import ErrorResponse, Lang
from app.schemas.notice import NoticeDetail, NoticeForRules

__all__ = [
    "router",
    "NoticeView",
    "NoticeReader",
    "SqlNoticeReader",
    "CalendarUrlBuilder",
    "get_notice_reader",
    "get_calendar_url_builder",
    "get_notice_lang",
    "build_notice_detail",
]

router = APIRouter(tags=["notices"])

CalendarUrlBuilder = Callable[[NoticeForRules, Lang], str | None]
"""030 §3.1: ``calendar_url`` for a notice and the user's ``lang`` (or ``None``)."""


@dataclass(frozen=True)
class NoticeView:
    """Everything ``NoticeDetail`` needs from storage for one current version."""

    rules: NoticeForRules
    html_title: str
    summary: str | None
    documents: list[str]
    submit_where: str | None


class NoticeReader(Protocol):
    def notice_view(self, notice_id: str, lang: Lang) -> NoticeView | None:
        """The current version of ``notice_id`` or ``None`` (no notice / no current)."""
        ...


class SqlNoticeReader:
    """:class:`NoticeReader` over the 010 tables."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def notice_view(self, notice_id: str, lang: Lang) -> NoticeView | None:
        with Session(self._engine) as session:
            store = NoticeStore(session)
            rules = store.rules_input(notice_id)
            row = store.current_version_row(notice_id)
            if rules is None or row is None:
                return None
            return NoticeView(
                rules=rules,
                html_title=store.html_title(notice_id) or "",
                summary=store.get_summary(row.content_hash, lang),
                documents=list(row.documents or []),
                submit_where=row.submit_where,
            )


def _not_wired(name: str) -> HTTPException:
    return HTTPException(status_code=500, detail=f"{name} dependency is not configured")


def get_notice_reader() -> NoticeReader:
    raise _not_wired("NoticeReader")


def _no_calendar(_notice: NoticeForRules, _lang: Lang) -> str | None:
    return None


def get_calendar_url_builder() -> CalendarUrlBuilder:
    return _no_calendar


def get_notice_lang(user: Annotated[CurrentUser, Depends(get_current_user)]) -> Lang:
    return default_lang(user.language_code)


def build_notice_detail(
    view: NoticeView, lang: Lang, calendar_url: CalendarUrlBuilder
) -> NoticeDetail | None:
    """``NoticeDetail`` for an ``opportunity`` current version, ``None`` for ``info``."""
    rules = view.rules
    if rules.kind != "opportunity":
        return None
    return NoticeDetail(
        id=rules.id,
        title=display_title(view.summary, lang, view.html_title),
        html_title=view.html_title,
        source_kind=rules.source_kind,
        source_url=rules.source_url,
        snapshot_at=rules.snapshot_at,
        published_on=rules.published_on,
        open_on=rules.open_on,
        deadline=rules.deadline,
        deadline_may_change=rules.deadline_may_change,
        conditions=rules.conditions,
        documents=view.documents,
        submit_where=view.submit_where,
        calendar_url=calendar_url(rules, lang),
    )


UserDep = Annotated[CurrentUser, Depends(get_current_user)]
ReaderDep = Annotated[NoticeReader, Depends(get_notice_reader)]
LangDep = Annotated[Lang, Depends(get_notice_lang)]
CalendarDep = Annotated[CalendarUrlBuilder, Depends(get_calendar_url_builder)]


@router.get(
    "/notices/{notice_id}",
    response_model=NoticeDetail,
    responses={401: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
def get_notice(
    notice_id: str,
    _user: UserDep,
    reader: ReaderDep,
    lang: LangDep,
    calendar_url: CalendarDep,
) -> NoticeDetail | JSONResponse:
    # ``_user`` keeps initData auth on this route even if ``get_notice_lang`` is replaced
    # by a profile lookup that no longer depends on the user.
    view = reader.notice_view(notice_id, lang)
    detail = build_notice_detail(view, lang, calendar_url) if view is not None else None
    if detail is None:
        return error_response(404, "notice_not_found")
    return detail
