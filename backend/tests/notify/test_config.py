"""Notifier settings (030 REQ-030-10·22).

030 §6 maps REQ-030-22 to ``tests/core/test_settings.py::test_notifier_config``; the check
lives in ``app.notify.notifier.load_notifier_config`` (``core/`` is owned by T-11), so the
test is here.
"""

from __future__ import annotations

import logging

import pytest

from app.core.clock import FixedRealClock
from app.core.settings import ConfigError, load_settings
from app.notify.channel import TelegramChannel
from app.notify.dm import TelegramDM
from app.notify.log_notifier import LogNotifier
from app.notify.notifier import build_notifier, load_notifier_config
from tests.notify.fakes import ENV, REAL_NOW, FakeTelegram, bot_api


def _config(**env: str):
    return load_notifier_config(load_settings("cli", {**ENV, **env}))


@pytest.mark.spec("REQ-030-22")
@pytest.mark.parametrize(
    ("env", "names"),
    [
        ({"NOTIFIER_MODE": "email"}, ["NOTIFIER_MODE"]),
        ({"NOTIFIER_MODE": "channel"}, ["TELEGRAM_CHANNEL_MAP", "TELEGRAM_MINIAPP_LINK"]),
        (
            {"NOTIFIER_MODE": "channel", "TELEGRAM_CHANNEL_MAP": "{bad json"},
            ["TELEGRAM_CHANNEL_MAP", "TELEGRAM_MINIAPP_LINK"],
        ),
        (
            {
                "NOTIFIER_MODE": "channel",
                "TELEGRAM_CHANNEL_MAP": '{"2027-13": -1001}',
                "TELEGRAM_MINIAPP_LINK": "https://t.me/bot/app",
            },
            ["TELEGRAM_CHANNEL_MAP"],
        ),
        (
            {
                "NOTIFIER_MODE": "channel",
                "TELEGRAM_CHANNEL_MAP": '{"2027-02": "abc"}',
                "TELEGRAM_MINIAPP_LINK": "t.me/bot/app",
            },
            ["TELEGRAM_CHANNEL_MAP", "TELEGRAM_MINIAPP_LINK"],
        ),
        (
            {"NOTIFIER_MODE": "log", "APP_ENV": "production", "ALLOW_MOCK_AUTH": "false"},
            ["NOTIFIER_MODE"],
        ),
    ],
    ids=["unknown", "channel-missing", "channel-bad-json", "bad-month", "bad-chat", "prod-log"],
)
def test_notifier_config(env, names, caplog: pytest.LogCaptureFixture) -> None:
    raw_map = env.get("TELEGRAM_CHANNEL_MAP", "")
    with caplog.at_level(logging.ERROR), pytest.raises(ConfigError) as info:
        _config(**env)
    assert info.value.names == sorted(names)
    logged = caplog.text
    for name in names:
        assert name in logged
    if raw_map:
        assert raw_map not in logged  # names only (REQ-000-27)


@pytest.mark.spec("REQ-030-22")
@pytest.mark.spec("REQ-030-10")
def test_valid_configs_pick_the_implementation() -> None:
    clock = FixedRealClock(REAL_NOW)
    api = bot_api(FakeTelegram(), clock)
    assert _config().mode == "dm"  # default
    assert isinstance(build_notifier(_config(), api=api, real_clock=clock), TelegramDM)
    channel = _config(
        NOTIFIER_MODE="channel",
        TELEGRAM_CHANNEL_MAP='{"2027-02": -1001, "2027-03": "-1002"}',
        TELEGRAM_MINIAPP_LINK="https://t.me/uz_agents_bot/app",
    )
    assert dict(channel.channel_map) == {"2027-02": -1001, "2027-03": -1002}
    assert isinstance(build_notifier(channel, api=api, real_clock=clock), TelegramChannel)
    log = _config(NOTIFIER_MODE="log")
    assert isinstance(build_notifier(log, api=None, real_clock=clock), LogNotifier)
