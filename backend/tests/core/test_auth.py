"""Mini app / webhook / admin auth (spec 000 REQ-000-8~10, DT-000-1~7·16, AC-000-2)."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from app.api.deps import CurrentUser
from app.core.auth import (
    AuthError,
    AuthUser,
    authenticate,
    authorize_admin,
    verify_webhook_secret,
)
from app.core.clock import FixedRealClock
from app.core.db import make_engine
from app.core.logging import uninstall_log_masking
from app.core.settings import load_settings
from app.main import create_app

BOT_TOKEN = "1234567890:TEST-bot-token-not-a-real-one"
NOW = dt.datetime(2026, 12, 14, 9, 0, 0, tzinfo=dt.UTC)
NOW_TS = int(NOW.timestamp())
USER = {"id": 279058397, "first_name": "Aziz", "language_code": "uz", "allows_write_to_pm": True}


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


def telegram_hash(fields: dict[str, str], bot_token: str = BOT_TOKEN) -> str:
    """Telegram WebApp signature, written out independently of ``app.core.auth``."""
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    dcs = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()) if k != "hash")
    return hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()


def init_data(
    *,
    age: int = 0,
    user: object = USER,
    drop: tuple[str, ...] = (),
    replace: dict[str, str] | None = None,
    bot_token: str = BOT_TOKEN,
    hash_value: str | None = None,
) -> str:
    fields: dict[str, str] = {
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user, separators=(",", ":"), ensure_ascii=False),
        "auth_date": str(NOW_TS - age),
    }
    fields.update(replace or {})
    for key in drop:
        fields.pop(key, None)
    fields["hash"] = hash_value if hash_value is not None else telegram_hash(fields, bot_token)
    return urlencode(fields)  # URL-encoded like Telegram.WebApp.initData


def login_widget_hash() -> str:
    """Login Widget style key (``SHA256(bot_token)``): must be rejected (§2.2)."""
    fields = {
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(USER, separators=(",", ":")),
        "auth_date": str(NOW_TS),
    }
    secret = hashlib.sha256(BOT_TOKEN.encode()).digest()
    dcs = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    return hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()


def spec(id_: str):
    return pytest.mark.spec(id_)


# (header, allow_mock_auth, expected AuthUser id or error code)
CASES = [
    pytest.param(None, False, "auth_missing", marks=spec("DT-000-1"), id="1-no-header"),
    pytest.param("", False, "auth_missing", marks=spec("DT-000-1"), id="1-empty"),
    pytest.param("Bearer abc", False, "auth_missing", marks=spec("DT-000-1"), id="1-bearer"),
    pytest.param("TMA x", False, "auth_missing", marks=spec("DT-000-1"), id="1-upper-scheme"),
    pytest.param("mock abc", True, "auth_missing", marks=spec("DT-000-1"), id="1-mock-text"),
    pytest.param("mock 0", True, "auth_missing", marks=spec("DT-000-1"), id="1-mock-zero"),
    pytest.param("mock -5", True, "auth_missing", marks=spec("DT-000-1"), id="1-mock-neg"),
    pytest.param("mock 1.5", True, "auth_missing", marks=spec("DT-000-1"), id="1-mock-float"),
    pytest.param("mock", True, "auth_missing", marks=spec("DT-000-1"), id="1-mock-empty"),
    pytest.param(
        "tma " + init_data(hash_value="0" * 64),
        False,
        "auth_bad_signature",
        marks=spec("DT-000-2"),
        id="2-wrong-hash",
    ),
    pytest.param(
        "tma " + init_data(drop=("hash",)).replace("&hash=", "&x="),
        False,
        "auth_bad_signature",
        marks=spec("DT-000-2"),
        id="2-no-hash",
    ),
    pytest.param("tma ", False, "auth_bad_signature", marks=spec("DT-000-2"), id="2-empty"),
    pytest.param(
        "tma " + init_data(bot_token="999:other-bot"),
        False,
        "auth_bad_signature",
        marks=spec("DT-000-2"),
        id="2-other-bot",
    ),
    pytest.param(
        "tma " + init_data(hash_value=login_widget_hash()),
        False,
        "auth_bad_signature",
        marks=spec("DT-000-2"),
        id="2-login-widget-key",
    ),
    pytest.param(
        "tma " + init_data(drop=("auth_date",)),
        False,
        "auth_malformed",
        marks=spec("DT-000-16"),
        id="16-no-auth-date",
    ),
    pytest.param(
        "tma " + init_data(replace={"auth_date": "soon"}),
        False,
        "auth_malformed",
        marks=spec("DT-000-16"),
        id="16-auth-date-text",
    ),
    pytest.param(
        "tma " + init_data(drop=("user",)),
        False,
        "auth_malformed",
        marks=spec("DT-000-16"),
        id="16-no-user",
    ),
    pytest.param(
        "tma " + init_data(user={"first_name": "A"}),
        False,
        "auth_malformed",
        marks=spec("DT-000-16"),
        id="16-no-user-id",
    ),
    pytest.param(
        "tma " + init_data(user={"id": "279058397"}),
        False,
        "auth_malformed",
        marks=spec("DT-000-16"),
        id="16-user-id-string",
    ),
    pytest.param(
        "tma " + init_data(user={"id": True}),
        False,
        "auth_malformed",
        marks=spec("DT-000-16"),
        id="16-user-id-bool",
    ),
    pytest.param(
        "tma " + init_data(replace={"user": "not json"}),
        False,
        "auth_malformed",
        marks=spec("DT-000-16"),
        id="16-user-not-json",
    ),
    pytest.param(
        "tma " + init_data(age=86_401),
        False,
        "auth_expired",
        marks=spec("DT-000-3"),
        id="3-age-86401",
    ),
    pytest.param(
        "tma " + init_data(age=86_400 * 30),
        False,
        "auth_expired",
        marks=spec("DT-000-3"),
        id="3-age-30d",
    ),
    pytest.param("tma " + init_data(age=0), False, USER["id"], marks=spec("DT-000-4"), id="4-0"),
    pytest.param(
        "tma " + init_data(age=86_400), False, USER["id"], marks=spec("DT-000-4"), id="4-86400"
    ),
    pytest.param(
        "tma " + init_data(age=-60), False, USER["id"], marks=spec("DT-000-4"), id="4-m60"
    ),
    pytest.param(
        "tma " + init_data(age=-61),
        False,
        "auth_clock_skew",
        marks=spec("DT-000-5"),
        id="5-m61",
    ),
    pytest.param(
        "tma " + init_data(age=-3600),
        False,
        "auth_clock_skew",
        marks=spec("DT-000-5"),
        id="5-1h-future",
    ),
    pytest.param("mock 42", True, 42, marks=spec("DT-000-6"), id="6-mock-on"),
    pytest.param("mock 42", False, "auth_mock_disabled", marks=spec("DT-000-7"), id="7-mock-off"),
]


@pytest.mark.parametrize(("header", "allow_mock", "expected"), CASES)
def test_init_data_auth(header: str | None, allow_mock: bool, expected: int | str) -> None:
    if isinstance(expected, int):
        user = authenticate(header, bot_token=BOT_TOKEN, allow_mock_auth=allow_mock, now=NOW)
        assert user.id == expected
        assert user.is_mock is header.startswith("mock")
        return
    with pytest.raises(AuthError) as err:
        authenticate(header, bot_token=BOT_TOKEN, allow_mock_auth=allow_mock, now=NOW)
    assert err.value.code == expected
    assert err.value.status == 401


@pytest.mark.spec("DT-000-4")
def test_init_data_values_are_url_decoded() -> None:
    """``data_check_string`` uses decoded values: non-ASCII names and ``&``/``=`` survive."""
    user = {"id": 7, "first_name": "Ozod & Co = ok", "last_name": "Ўзбек", "language_code": "ru"}
    result = authenticate(
        "tma " + init_data(user=user), bot_token=BOT_TOKEN, allow_mock_auth=False, now=NOW
    )
    assert result == AuthUser(id=7, is_mock=False, language_code="ru")


@pytest.mark.spec("DT-000-2")
def test_signed_field_tampering_is_rejected() -> None:
    """Changing a signed field (here ``user``) after signing breaks the signature."""
    good = init_data()
    forged = good.replace("279058397", "111111111")
    with pytest.raises(AuthError) as err:
        authenticate("tma " + forged, bot_token=BOT_TOKEN, allow_mock_auth=False, now=NOW)
    assert err.value.code == "auth_bad_signature"


# --- AC-000-2: auth uses the real clock, not the business date -------------------------

BASE_ENV = {
    "DATABASE_URL": "sqlite://",
    "TELEGRAM_BOT_TOKEN": BOT_TOKEN,
    "TELEGRAM_WEBHOOK_SECRET": "test-webhook-secret-value",
    "LLM_BASE_URL": "http://llm.test",
    "LLM_API_KEY": "test-llm-key-value",
    "LLM_MODEL": "qwen-test",
    "ADMIN_TOKEN": "test-admin-token-value",
    "APP_ENV": "development",
    "CORS_ORIGINS": "https://app.example.pages.dev",
    "MINIAPP_URL": "https://app.example.pages.dev",
    "API_BASE_URL": "https://api.example.test",
}


def _client_with_me(real_now: dt.datetime, **env: str) -> TestClient:
    settings = load_settings("api", {**BASE_ENV, **env})
    app = create_app(settings, engine=make_engine("sqlite://"), real_clock=FixedRealClock(real_now))

    @app.get("/test/whoami")  # stands in for GET /me (020/040, T-12) using the same dependency
    def whoami(user: CurrentUser) -> dict[str, int]:
        return {"id": user.id}

    return TestClient(app)


@pytest.mark.spec("AC-000-2")
def test_auth_uses_real_clock() -> None:
    client = _client_with_me(NOW, CLOCK_TODAY="2027-07-04")
    assert client.get("/config").json()["today"] == "2027-07-04"  # business date is pinned

    data = init_data(age=60)  # signed one real minute ago
    ok = client.get("/test/whoami", headers={"Authorization": f"tma {data}"})
    assert ok.status_code == 200
    assert ok.json() == {"id": USER["id"]}

    # One character of ``hash`` changed -> 401 auth_bad_signature.
    head, _, digest = data.rpartition("hash=")
    flipped = ("1" if digest[0] != "1" else "2") + digest[1:]
    bad = client.get("/test/whoami", headers={"Authorization": f"tma {head}hash={flipped}"})
    assert bad.status_code == 401
    assert bad.json() == {"code": "auth_bad_signature", "message_key": "error.generic"}

    # The pinned business date (half a year ahead) does not expire or skew the initData.
    later = _client_with_me(NOW + dt.timedelta(days=2), CLOCK_TODAY="2026-12-14")
    expired = later.get("/test/whoami", headers={"Authorization": f"tma {data}"})
    assert expired.json()["code"] == "auth_expired"


@pytest.mark.spec("DT-000-6")
@pytest.mark.spec("DT-000-7")
def test_mock_auth_over_http() -> None:
    on = _client_with_me(NOW, ALLOW_MOCK_AUTH="true")
    assert on.get("/test/whoami", headers={"Authorization": "mock 5"}).json() == {"id": 5}
    off = _client_with_me(NOW)
    resp = off.get("/test/whoami", headers={"Authorization": "mock 5"})
    assert resp.status_code == 401
    assert resp.json()["code"] == "auth_mock_disabled"
    assert off.get("/test/whoami").json()["code"] == "auth_missing"


# --- REQ-000-9 webhook secret, REQ-000-10 admin --------------------------------------


@pytest.mark.spec("REQ-000-9")
@pytest.mark.parametrize("given", [None, "", "wrong", "test-webhook-secret-valuX"])
def test_webhook_secret_rejects(given: str | None) -> None:
    with pytest.raises(AuthError) as err:
        verify_webhook_secret(given, "test-webhook-secret-value")
    assert (err.value.status, err.value.code) == (401, "webhook_unauthorized")


@pytest.mark.spec("REQ-000-9")
def test_webhook_secret_accepts() -> None:
    verify_webhook_secret("test-webhook-secret-value", "test-webhook-secret-value")
    with pytest.raises(AuthError):
        verify_webhook_secret("", "")  # an unset secret never matches


ADMIN_ID = 555000111


def _admin(token: str | None, authorization: str | None, *, mock: bool = False) -> AuthUser | None:
    return authorize_admin(
        admin_token_header=token,
        authorization=authorization,
        admin_token="test-admin-token-value",
        admin_telegram_ids=frozenset({ADMIN_ID}),
        bot_token=BOT_TOKEN,
        allow_mock_auth=mock,
        now=NOW,
    )


@pytest.mark.spec("REQ-000-10")
def test_admin_paths() -> None:
    assert _admin("test-admin-token-value", None) is None
    admin_data = init_data(user={"id": ADMIN_ID})
    assert _admin(None, f"tma {admin_data}") == AuthUser(id=ADMIN_ID)
    assert _admin(None, f"mock {ADMIN_ID}", mock=True) == AuthUser(id=ADMIN_ID, is_mock=True)

    forbidden = [
        (None, None, False),
        ("wrong-token", None, False),
        ("", None, False),
        (None, "tma " + init_data(), False),  # valid user, not an admin
        (None, "tma " + init_data(user={"id": ADMIN_ID}, age=90_000), False),  # expired
        (None, f"mock {ADMIN_ID}", False),  # mock auth disabled
        ("wrong-token", f"mock {ADMIN_ID + 1}", True),
    ]
    for token, authorization, mock in forbidden:
        with pytest.raises(AuthError) as err:
            _admin(token, authorization, mock=mock)
        assert (err.value.status, err.value.code) == (403, "admin_forbidden")
