"""Storage port and shared dependencies of the 020 API (``me``, ``opportunities``).

The routers depend only on:

- ``get_profile_store``: a ``ProfileStore`` (profiles, self reports, evaluations, notices);
- ``get_current_user``: the user from verified initData (000 REQ-000-8);
- ``get_today``: ``BusinessClock.today()`` (000, REQ-020-1).

They are placeholders here and are wired to ``app.core`` (DB, auth, Clock) through
``app.dependency_overrides`` or by replacing the dependency when the app is assembled.
``InMemoryProfileStore`` is the reference implementation used by the tests.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Protocol

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from app.rules.evaluate import evaluate, is_target
from app.rules.input_hash import compute_input_hash
from app.rules.phase import days_left, notice_phase
from app.schemas.common import LANGUAGES, ErrorResponse, Lang
from app.schemas.eligibility import (
    Eligibility,
    NoticeBrief,
    OnList,
    Opportunity,
    ProfileInput,
)
from app.schemas.notice import NoticeForRules

__all__ = [
    "CurrentUser",
    "ProfileStore",
    "InMemoryProfileStore",
    "get_profile_store",
    "get_current_user",
    "get_today",
    "default_lang",
    "error_response",
    "ensure_eligibility",
    "target_notices",
    "build_opportunity",
]


@dataclass(frozen=True)
class CurrentUser:
    """User taken from verified initData. ``language_code`` is ``user.language_code``."""

    user_id: int
    language_code: str | None = None


class ProfileStore(Protocol):
    """Persistence that the 020 API needs. One row per user / per (user, notice)."""

    def get_profile(self, user_id: int) -> ProfileInput | None: ...

    def save_profile(self, user_id: int, profile: ProfileInput) -> None: ...

    def list_notices(self) -> list[NoticeForRules]:
        """Current version of every notice (``closed`` included). Non-targets may be in it."""
        ...

    def get_notice(self, notice_id: str) -> NoticeForRules | None: ...

    def notice_title(self, notice_id: str, lang: Lang) -> str:
        """Title in ``lang`` (010 summary, else the HTML title)."""
        ...

    def get_self_report(self, user_id: int, notice_id: str) -> OnList | None: ...

    def set_self_report(self, user_id: int, notice_id: str, on_list: OnList | None) -> None: ...

    def get_eligibility(self, user_id: int, notice_id: str) -> Eligibility | None: ...

    def save_eligibility(self, user_id: int, notice_id: str, eligibility: Eligibility) -> None: ...


@dataclass
class InMemoryProfileStore:
    """Dict-backed ``ProfileStore`` (tests, local demo). ``saves`` counts evaluation writes."""

    profiles: dict[int, ProfileInput] = field(default_factory=dict)
    notices: dict[str, NoticeForRules] = field(default_factory=dict)
    titles: dict[str, dict[str, str]] = field(default_factory=dict)
    self_reports: dict[tuple[int, str], OnList | None] = field(default_factory=dict)
    eligibilities: dict[tuple[int, str], Eligibility] = field(default_factory=dict)
    saves: int = 0

    def add_notice(self, notice: NoticeForRules, title: str | dict[str, str] = "") -> None:
        self.notices[notice.id] = notice
        self.titles[notice.id] = title if isinstance(title, dict) else {"": title}

    def get_profile(self, user_id: int) -> ProfileInput | None:
        return self.profiles.get(user_id)

    def save_profile(self, user_id: int, profile: ProfileInput) -> None:
        self.profiles[user_id] = profile

    def list_notices(self) -> list[NoticeForRules]:
        return list(self.notices.values())

    def get_notice(self, notice_id: str) -> NoticeForRules | None:
        return self.notices.get(notice_id)

    def notice_title(self, notice_id: str, lang: Lang) -> str:
        titles = self.titles.get(notice_id, {})
        return titles.get(lang) or titles.get("") or next(iter(titles.values()), notice_id)

    def get_self_report(self, user_id: int, notice_id: str) -> OnList | None:
        return self.self_reports.get((user_id, notice_id))

    def set_self_report(self, user_id: int, notice_id: str, on_list: OnList | None) -> None:
        self.self_reports[(user_id, notice_id)] = on_list

    def get_eligibility(self, user_id: int, notice_id: str) -> Eligibility | None:
        return self.eligibilities.get((user_id, notice_id))

    def save_eligibility(self, user_id: int, notice_id: str, eligibility: Eligibility) -> None:
        self.eligibilities[(user_id, notice_id)] = eligibility
        self.saves += 1


def _not_wired(name: str) -> HTTPException:
    return HTTPException(status_code=500, detail=f"{name} dependency is not configured")


def get_profile_store() -> ProfileStore:
    raise _not_wired("ProfileStore")


def get_current_user() -> CurrentUser:
    raise _not_wired("initData auth")


def get_today() -> dt.date:
    raise _not_wired("BusinessClock")


def default_lang(language_code: str | None) -> Lang:
    """First-visit language (000 REQ-000-21): part before ``-``, lower case, else ``uz``."""
    if language_code:
        head = language_code.split("-", 1)[0].lower()
        for lang in LANGUAGES:
            if head == lang:
                return lang
    return "uz"


def error_response(status: int, code: str) -> JSONResponse:
    """``ErrorResponse`` body (000 §3.3). 422 maps to ``error.invalid_input`` (040 §3.4)."""
    message_key = "error.invalid_input" if status == 422 else "error.generic"
    body = ErrorResponse(code=code, message_key=message_key)
    return JSONResponse(status_code=status, content=body.model_dump())


def ensure_eligibility(
    store: ProfileStore,
    user_id: int,
    profile: ProfileInput,
    notice: NoticeForRules,
    today: dt.date,
    on_list: OnList | None,
) -> Eligibility:
    """Stored evaluation if ``input_hash`` is unchanged, else evaluate and save (REQ-020-7).

    ``on_list`` is the user's stored self report for this notice (read once by the caller).
    """
    stored = store.get_eligibility(user_id, notice.id)
    if stored is not None and stored.input_hash == compute_input_hash(profile, notice, on_list):
        return stored
    eligibility = evaluate(profile, notice, on_list, evaluated_on=today)
    store.save_eligibility(user_id, notice.id, eligibility)
    return eligibility


def target_notices(store: ProfileStore) -> list[NoticeForRules]:
    return [n for n in store.list_notices() if is_target(n)]


def build_opportunity(
    store: ProfileStore,
    user_id: int,
    profile: ProfileInput,
    notice: NoticeForRules,
    today: dt.date,
) -> Opportunity:
    on_list = store.get_self_report(user_id, notice.id)
    eligibility = ensure_eligibility(store, user_id, profile, notice, today, on_list)
    lang: Lang = profile.lang or "uz"
    brief = NoticeBrief(
        id=notice.id,
        title=store.notice_title(notice.id, lang),
        source_kind=notice.source_kind,
        source_url=notice.source_url,
        snapshot_at=notice.snapshot_at,
        published_on=notice.published_on,
        open_on=notice.open_on,
        deadline=notice.deadline,
        phase=notice_phase(notice.open_on, notice.deadline, today),
        days_left=days_left(notice.deadline, today),
    )
    return Opportunity(
        notice=brief,
        eligibility=eligibility,
        on_list=on_list,
    )
