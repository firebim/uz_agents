"""Bot webhook and DM status API (spec 030 REQ-030-1~5·7·8, DT-030-1~8).

* ``POST /telegram/webhook``: secret header check (REQ-000-9, 401 ``webhook_unauthorized``),
  each ``update_id`` handled once (REQ-030-1), ``/start``, block/unblock, write access and
  the help reply. Always 200 after the secret check; errors are only logged. With
  ``AGENT_ENABLED=true`` the chat agent answers a free-text message after the 200. Calendar
  buttons are handled after the 200 with either setting (``app.api.telegram_agent``).
* ``GET /me/notify``: ``NotifyStatus`` (REQ-030-7).

The router is independent: the app that mounts it calls :func:`configure_notify_api` once to
give it the 010/020 readers and the Bot API client (``app.state.notify``).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, FastAPI, Header, Request
from fastapi.concurrency import run_in_threadpool
from sqlmodel import Session

from app.agent.inflight import create_inflight_table, open_turn
from app.agent.memory import SqlTurnMemory
from app.agent.service import AgentService
from app.agent.tools import (
    NoticeSource,
    ServerIdentity,
    SqlNoticeSource,
    UserBinding,
    calendar_callback_key,
)
from app.api.deps import AppServices, CurrentUser, Services
from app.api.profile_store import SqlProfileStore, default_lang
from app.api.telegram_agent import (
    ButtonPress,
    IncomingTurn,
    TelegramAgent,
    read_update,
    send_and_track,
)
from app.core.auth import AuthUser, verify_webhook_secret
from app.core.clock import BusinessDate
from app.llm.client import ChatLlm, QwenClient
from app.notify.notifier import TelegramBotApi, load_notifier_config
from app.notify.render import (
    Button,
    NoticeReader,
    OutgoingMessage,
    ProfileReader,
    render_plain,
)
from app.notify.store import (
    BotContactRow,
    apply_dm_event,
    create_notify_tables,
    get_dm_status,
    get_lang_hint,
    mark_update_seen,
)
from app.notify.templates import resolve_lang, translate
from app.schemas.common import ErrorResponse, Lang
from app.schemas.notify import NotifierMode, NotifyStatus

__all__ = [
    "HELP_COOLDOWN",
    "NotifyApiServices",
    "configure_notify_api",
    "get_notify_services",
    "NotifyServices",
    "apply_init_data_write_access",
    "user_lang",
    "router",
]

logger = logging.getLogger("app.api.telegram")

HELP_COOLDOWN = dt.timedelta(seconds=60)
"""REQ-030-4: at most one ``help.only_alerts`` per user per 60 s (``RealClock``)."""

router = APIRouter(tags=["telegram"])


@dataclass
class NotifyApiServices:
    """Per-process state of the 030 routers."""

    bot_api: TelegramBotApi
    notices: NoticeReader
    profiles: ProfileReader
    notifier_mode: NotifierMode
    calendar_sent: dict[tuple[int, str], dt.datetime] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    agent: TelegramAgent = field(init=False)
    """Set by :func:`configure_notify_api`."""


def configure_notify_api(
    app: FastAPI,
    *,
    notices: NoticeReader,
    profiles: ProfileReader,
    bot_api: TelegramBotApi | None = None,
    init_db: bool = True,
    agent_llm: Callable[[], ChatLlm] | None = None,
) -> NotifyApiServices:
    """Wire the 030 routers into an app made by ``create_app``. ``agent_llm`` replaces the
    Qwen client of the chat agent in tests.

    Checks the notifier settings (REQ-030-22, raises ``ConfigError``) and creates the 030
    tables when ``init_db``.
    """
    services: AppServices = app.state.services
    config = load_notifier_config(services.settings)
    if init_db:
        try:
            create_notify_tables(services.engine)
            create_inflight_table(services.engine)
        except Exception as exc:  # DB asleep: start anyway, like create_app
            logger.warning("notify_db_init_failed error=%s", type(exc).__name__)
    if bot_api is None:
        bot_api = TelegramBotApi(
            services.settings.telegram_bot_token.get_secret_value(),
            real_clock=services.real_clock,
        )
    notify = NotifyApiServices(
        bot_api=bot_api, notices=notices, profiles=profiles, notifier_mode=config.mode
    )
    notify.agent = _make_agent(services, notify, agent_llm)
    app.state.notify = notify
    return notify


def _make_agent(
    services: AppServices, notify: NotifyApiServices, llm: Callable[[], ChatLlm] | None
) -> TelegramAgent:
    """Cheap: the LLM client and the graph are made on the first turn."""
    from app.api.calendar import make_calendar_service  # it imports this module

    settings, engine = services.settings, services.engine
    source: NoticeSource = SqlNoticeSource(engine)
    reports = SqlProfileStore(engine)

    def qwen() -> ChatLlm:
        return QwenClient(
            base_url=settings.llm_base_url.get_secret_value(),
            api_key=settings.llm_api_key.get_secret_value(),
            model=settings.llm_model,
        )

    def bind(who: ServerIdentity) -> UserBinding:
        return UserBinding(
            profile=lambda: notify.profiles(who.user_id),
            on_list=lambda notice_id: reports.get_self_report(who.user_id, notice_id),
            identity=who,
        )

    return TelegramAgent(
        services=services,
        agent=AgentService(
            llm=llm or qwen,
            secrets=settings.secret_values(),
            clock=services.business_clock(),
            real_clock=services.real_clock,
            memory=SqlTurnMemory(engine),
            notices=source,
        ),
        bot_api=notify.bot_api,
        calendar=make_calendar_service(services, notify),
        # The buttons belong to this bot's chats, so they are signed with a key made from its
        # token and end with it.
        callback_key=calendar_callback_key(settings.telegram_bot_token.get_secret_value()),
        bind=bind,
        lang_of=lambda user_id: user_lang(services, notify, user_id),
        notice_ids=lambda: (notice.id for notice in source.list_notices()),
    )


def get_notify_services(request: Request) -> NotifyApiServices:
    return request.app.state.notify


NotifyServices = Annotated[NotifyApiServices, Depends(get_notify_services)]


def user_lang(services: AppServices, notify: NotifyApiServices, user_id: int) -> Lang:
    """REQ-030-14: profile ``lang`` -> ``lang_hint`` -> ``uz``."""
    profile = notify.profiles(user_id)
    with Session(services.engine) as session:
        hint = get_lang_hint(session, user_id)
    return resolve_lang(profile.lang if profile else None, hint)


def _allows_write_to_pm(authorization: str | None) -> bool:
    """``user.allows_write_to_pm`` of an initData header that already passed auth."""
    if not authorization:
        return False
    scheme, _, credentials = authorization.strip().partition(" ")
    if scheme != "tma":
        return False
    try:
        fields = dict(parse_qsl(credentials.strip(), keep_blank_values=True))
        user = json.loads(fields.get("user", ""))
    except ValueError:
        return False
    return isinstance(user, dict) and user.get("allows_write_to_pm") is True


def apply_init_data_write_access(
    services: AppServices, user: AuthUser, authorization: str | None
) -> None:
    """REQ-030-8, DT-030-5·6: ``allows_write_to_pm=true`` lifts only ``not_allowed``."""
    if user.is_mock or not _allows_write_to_pm(authorization):
        return
    with Session(services.engine) as session:
        apply_dm_event(session, user.id, "init_data_allows_write", services.real_clock.now())
        session.commit()


# --- GET /me/notify -------------------------------------------------------------------------


@router.get("/me/notify", response_model=NotifyStatus)
def get_notify_status(
    services: Services,
    notify: NotifyServices,
    user: CurrentUser,
    authorization: Annotated[str | None, Header()] = None,
) -> NotifyStatus:
    """REQ-030-7. No profile needed."""
    apply_init_data_write_access(services, user, authorization)
    with Session(services.engine) as session:
        status = get_dm_status(session, user.id)
    allowed = {"allowed": True, "blocked": False, "not_allowed": None}[status]
    return NotifyStatus(dm_status=status, dm_allowed=allowed, notifier_mode=notify.notifier_mode)


# --- POST /telegram/webhook -----------------------------------------------------------------


@router.post(
    "/telegram/webhook",
    responses={401: {"model": ErrorResponse}},
)
async def telegram_webhook(
    request: Request,
    services: Services,
    notify: NotifyServices,
    x_telegram_bot_api_secret_token: Annotated[
        str | None, Header(alias="X-Telegram-Bot-Api-Secret-Token")
    ] = None,
) -> dict[str, Any]:
    """REQ-000-9 then REQ-030-1~5. Always ``{}`` once the secret matched."""
    verify_webhook_secret(
        x_telegram_bot_api_secret_token,
        services.settings.telegram_webhook_secret.get_secret_value(),
    )
    raw = await request.body()
    try:
        update = json.loads(raw)
    except ValueError:
        logger.warning("webhook_bad_json")
        return {}
    async with notify.agent.arrival(update):
        work = await run_in_threadpool(handle_update, update, services, notify)
        if work is not None:
            notify.agent.accept(work)  # runs after this answer (REQ-030-4)
    return {}


def handle_update(
    update: Any, services: AppServices, notify: NotifyApiServices
) -> IncomingTurn | ButtonPress | None:
    """Handle one update once (REQ-030-1), or return what the chat agent has to do with it.
    Never raises."""
    if not isinstance(update, dict):
        return None
    update_id = update.get("update_id")
    if not isinstance(update_id, int) or isinstance(update_id, bool):
        return None
    try:
        work = read_update(update, agent_enabled=services.settings.agent_enabled)
        now = services.real_clock.now()
        with Session(services.engine) as session:
            first = mark_update_seen(session, update_id, now)
            if first and isinstance(work, IncomingTurn):
                # Together with the mark: Telegram will not send a seen update again, so a
                # crash from here on must leave a trace (REQ-060-14).
                open_turn(session, update_id, work.user_id, now)
            session.commit()
        if not first:
            return None  # seen before (REQ-030-1)
        if work is not None:
            return work
        _process(update, services, notify)
    except Exception as exc:  # REQ-030-1: log only, still 200
        logger.error("webhook_error update_id=%s error=%s", update_id, type(exc).__name__)
    return None


def _private(chat: Any) -> bool:
    return isinstance(chat, dict) and chat.get("type") == "private"


def _user_id(obj: dict[str, Any]) -> int | None:
    sender = obj.get("from")
    uid = sender.get("id") if isinstance(sender, dict) else None
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0:
        chat = obj.get("chat")
        uid = chat.get("id") if isinstance(chat, dict) else None
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0:
        return None
    return uid


def _is_start(text: str) -> bool:
    parts = text.strip().split(maxsplit=1)
    if not parts:
        return False
    command = parts[0]
    return command == "/start" or command.startswith("/start@")


def _process(update: dict[str, Any], services: AppServices, notify: NotifyApiServices) -> None:
    now = services.real_clock.now()
    member = update.get("my_chat_member")
    message = update.get("message")
    if isinstance(member, dict):
        if not _private(member.get("chat")):
            return  # REQ-030-5
        uid = _user_id(member)
        new = member.get("new_chat_member")
        status = new.get("status") if isinstance(new, dict) else None
        if uid is None or status not in ("kicked", "member"):
            return
        with Session(services.engine) as session:  # DT-030-2·3, no reply (REQ-030-3)
            apply_dm_event(session, uid, status, now)
            session.commit()
        return
    if not isinstance(message, dict) or not _private(message.get("chat")):
        return  # REQ-030-5
    uid = _user_id(message)
    if uid is None:
        return
    if "write_access_allowed" in message:
        with Session(services.engine) as session:  # DT-030-4, no reply (REQ-030-3)
            apply_dm_event(session, uid, "write_access_allowed", now)
            session.commit()
        return
    text = message.get("text")
    if not isinstance(text, str):
        return  # REQ-030-4: no reply to messages without text
    business = services.business_clock().resolve()
    if _is_start(text):
        sender = message.get("from") if isinstance(message.get("from"), dict) else {}
        code = sender.get("language_code")
        hint = default_lang(code if isinstance(code, str) else None)
        with Session(services.engine) as session:  # DT-030-1, REQ-030-2
            apply_dm_event(session, uid, "start", now, lang_hint=hint)
            session.commit()
        _reply(services, notify, uid, "start.welcome", business)
        return
    with Session(services.engine) as session:  # REQ-030-4
        row = session.get(BotContactRow, uid)
        last = row.last_help_at if row is not None else None
        if last is not None and now - last < HELP_COOLDOWN:
            return
        if row is None:
            row = BotContactRow(user_id=uid, dm_status="not_allowed", dm_status_at=now)
        row.last_help_at = now
        session.add(row)
        session.commit()
    _reply(services, notify, uid, "help.only_alerts", business)


def _reply(
    services: AppServices,
    notify: NotifyApiServices,
    uid: int,
    key: str,
    business: BusinessDate,
) -> None:
    lang = user_lang(services, notify, uid)
    button = Button("web_app", translate(lang, "button.open_app"), services.settings.miniapp_url)
    message = OutgoingMessage(render_plain(key, lang, business), button)
    send_and_track(services, notify.bot_api, uid, message)
