"""Mini app, webhook and admin authentication (spec 000 REQ-000-8~10, DT-000-1~7·16).

Mini app requests carry ``Authorization: tma <initData>`` (Telegram WebApp) or, only when
``ALLOW_MOCK_AUTH=true``, ``Authorization: mock <user id>``. initData is checked in this
order: header format -> signature -> fields -> age (§2.2).

* ``secret_key = HMAC-SHA256(key="WebAppData", msg=bot_token)``
* ``hash == hex(HMAC-SHA256(key=secret_key, msg=data_check_string))`` (constant time)
* ``data_check_string``: every URL-decoded field except ``hash``, sorted by key, as
  ``key=value`` joined with ``\\n``.
* age = ``RealClock`` now - ``auth_date`` in seconds, allowed from -60 to 86400.

The user id comes only from the verified initData ``user.id`` (REQ-000-8, §4).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl

__all__ = [
    "MAX_AGE_SECONDS",
    "MAX_FUTURE_SECONDS",
    "AuthError",
    "AuthUser",
    "sign_init_data",
    "verify_init_data",
    "authenticate",
    "verify_webhook_secret",
    "authorize_admin",
    "constant_time_equals",
]

MAX_AGE_SECONDS = 86_400
"""DT-000-3·4: initData older than this is expired."""

MAX_FUTURE_SECONDS = 60
"""DT-000-4·5: initData may be up to this far in the future (clock skew)."""

_POSITIVE_INT = re.compile(r"^[1-9][0-9]*$")
_UNSIGNED_INT = re.compile(r"^[0-9]+$")


class AuthError(Exception):
    """Authentication or authorization failure with its HTTP status and reason code."""

    def __init__(self, code: str, status: int = 401) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class AuthUser:
    """An authenticated mini app user. ``id`` is the Telegram user id."""

    id: int
    is_mock: bool = False
    language_code: str | None = None


def constant_time_equals(given: str | None, expected: str) -> bool:
    """Constant-time comparison of two strings. ``None`` or an empty expectation fails."""
    if given is None or not expected:
        return False
    return hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


def _secret_key(bot_token: str) -> bytes:
    return hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()


def sign_init_data(fields: dict[str, str], bot_token: str) -> str:
    """Return ``hash`` for ``fields`` (``hash`` excluded). Used by tests and tools."""
    data_check_string = "\n".join(f"{k}={fields[k]}" for k in sorted(fields) if k != "hash")
    return hmac.new(
        _secret_key(bot_token), data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def verify_init_data(init_data: str, bot_token: str, now: dt.datetime) -> AuthUser:
    """Check a raw initData string (DT-000-2·3·4·5·16). ``now`` comes from ``RealClock``."""
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise AuthError("auth_bad_signature") from exc
    fields: dict[str, str] = {}
    for key, value in pairs:
        if key in fields:  # ambiguous data_check_string
            raise AuthError("auth_bad_signature")
        fields[key] = value

    given_hash = fields.get("hash")
    if not given_hash or not bot_token:
        raise AuthError("auth_bad_signature")  # DT-000-2
    if not constant_time_equals(given_hash, sign_init_data(fields, bot_token)):
        raise AuthError("auth_bad_signature")  # DT-000-2

    auth_date_raw = fields.get("auth_date", "")
    if not _UNSIGNED_INT.match(auth_date_raw):
        raise AuthError("auth_malformed")  # DT-000-16
    try:
        user = json.loads(fields.get("user", ""))
    except ValueError as exc:
        raise AuthError("auth_malformed") from exc  # DT-000-16
    user_id = user.get("id") if isinstance(user, dict) else None
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0:
        raise AuthError("auth_malformed")  # DT-000-16

    age = int(now.timestamp()) - int(auth_date_raw)
    if age > MAX_AGE_SECONDS:
        raise AuthError("auth_expired")  # DT-000-3
    if age < -MAX_FUTURE_SECONDS:
        raise AuthError("auth_clock_skew")  # DT-000-5

    language = user.get("language_code")
    return AuthUser(id=user_id, language_code=language if isinstance(language, str) else None)


def authenticate(
    authorization: str | None,
    *,
    bot_token: str,
    allow_mock_auth: bool,
    now: dt.datetime,
) -> AuthUser:
    """Authenticate a mini app ``Authorization`` header (DT-000-1~7·16)."""
    if not authorization:
        raise AuthError("auth_missing")  # DT-000-1
    scheme, _, credentials = authorization.strip().partition(" ")
    credentials = credentials.strip()
    if scheme == "tma":
        return verify_init_data(credentials, bot_token, now)
    if scheme == "mock" and _POSITIVE_INT.match(credentials):
        if not allow_mock_auth:
            raise AuthError("auth_mock_disabled")  # DT-000-7
        return AuthUser(id=int(credentials), is_mock=True)  # DT-000-6
    raise AuthError("auth_missing")  # DT-000-1


def verify_webhook_secret(header_value: str | None, expected: str) -> None:
    """REQ-000-9: ``X-Telegram-Bot-Api-Secret-Token`` must equal the webhook secret."""
    if not constant_time_equals(header_value, expected):
        raise AuthError("webhook_unauthorized", 401)


def authorize_admin(
    *,
    admin_token_header: str | None,
    authorization: str | None,
    admin_token: str,
    admin_telegram_ids: frozenset[int],
    bot_token: str,
    allow_mock_auth: bool,
    now: dt.datetime,
) -> AuthUser | None:
    """REQ-000-10: allow ``/admin/*`` by ``X-Admin-Token`` or an admin Telegram user.

    Returns the admin user (``None`` when the token was used). Anything else is 403
    ``admin_forbidden``; the underlying auth reason is not revealed.
    """
    if admin_token_header is not None and constant_time_equals(admin_token_header, admin_token):
        return None
    if authorization:
        try:
            user = authenticate(
                authorization, bot_token=bot_token, allow_mock_auth=allow_mock_auth, now=now
            )
        except AuthError:
            user = None
        if user is not None and user.id in admin_telegram_ids:
            return user
    raise AuthError("admin_forbidden", 403)
