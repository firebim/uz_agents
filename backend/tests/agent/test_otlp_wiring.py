"""``OTLP_ENDPOINT`` and ``OTLP_AUTH_HEADER`` (060 §3.5, REQ-060-16): from the environment to the
sink of the running app, and its flush at the end. ``httpx.MockTransport`` only."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

import httpx
import pytest

from app import main
from app.agent.otlp_sink import OtlpTraceSink
from app.agent.tracing import DbTraceSink, JsonLogTraceSink
from app.core.logging import install_log_masking, uninstall_log_masking
from app.core.settings import SECRET_NAMES, ConfigError, load_settings
from app.eval.scripted_llm import synth, text
from tests.agent.telegram_world import ChatWorld, D, TurnLlm
from tests.core.test_settings import API_ENV

BACKEND = Path(__file__).resolve().parents[2]
URL = "https://langfuse.test/api/public/otel/v1/traces"
TOKEN = "cGstbGYtMTpzay1sZi0yLW5vdC1yZWFs"
AUTH = f"Basic {TOKEN}"
OTLP = {"OTLP_ENDPOINT": URL, "OTLP_AUTH_HEADER": AUTH}
QUESTION = "savol"


@pytest.fixture(autouse=True)
def _no_global_masking():
    yield
    uninstall_log_masking()


# --- settings ---------------------------------------------------------------------------------


@pytest.mark.spec("REQ-000-25")
@pytest.mark.parametrize("env", [{}, {"OTLP_ENDPOINT": " ", "OTLP_AUTH_HEADER": ""}])
def test_unset_means_empty(env: dict[str, str]) -> None:
    settings = load_settings("api", {**API_ENV, **env})
    assert settings.otlp_endpoint == ""
    assert settings.otlp_auth_header.get_secret_value() == ""
    assert "" not in settings.secret_values()


@pytest.mark.spec("REQ-000-27")
@pytest.mark.parametrize("url", [URL, "http://localhost:4318/v1/traces"])
def test_http_and_https_endpoints_are_accepted(url: str) -> None:
    assert load_settings("api", {**API_ENV, "OTLP_ENDPOINT": f" {url} "}).otlp_endpoint == url


@pytest.mark.spec("REQ-000-27")
@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OTLP_ENDPOINT", "langfuse.test/v1/traces"),
        ("OTLP_ENDPOINT", "ftp://langfuse.test/v1/traces"),
        ("OTLP_ENDPOINT", "https:///v1/traces"),
        ("OTLP_ENDPOINT", "https://langfuse.test:port/v1/traces"),
        ("OTLP_ENDPOINT", "https://langfuse.test/v1 traces"),
        ("OTLP_ENDPOINT", "https://pk-lf-1:sk-lf-2@langfuse.test/v1/traces"),  # not masked in logs
        ("OTLP_ENDPOINT", "https://langfuse.test/v1/traces?api_key=sk-lf-2"),
        ("OTLP_ENDPOINT", "https://langfuse.test?api_key=sk-lf-2"),
        ("OTLP_ENDPOINT", "https://langfuse.test/v1/traces?"),
        ("OTLP_ENDPOINT", "https://langfuse.test/v1/traces#sk-lf-2"),
        ("OTLP_AUTH_HEADER", "Basic abc\r\nX-Other: 1"),
        ("OTLP_AUTH_HEADER", "Basic ключ"),
    ],
)
def test_a_bad_value_stops_the_start_by_name_only(
    name: str, value: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR), pytest.raises(ConfigError) as err:
        load_settings("api", {**API_ENV, name: value})
    assert err.value.names == [name]
    assert value not in caplog.text and value not in str(err.value)


@pytest.mark.spec("REQ-000-26")
def test_the_auth_header_is_masked_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    settings = load_settings("api", {**API_ENV, **OTLP})
    assert "OTLP_AUTH_HEADER" in SECRET_NAMES and "OTLP_ENDPOINT" not in SECRET_NAMES
    assert {AUTH, TOKEN} <= set(settings.secret_values())
    assert TOKEN not in repr(settings)
    install_log_masking(settings.secret_values())
    log = logging.getLogger("tests.otlp")
    with caplog.at_level(logging.INFO, logger="tests.otlp"):
        log.info("sending with %s", AUTH)
        log.info("the token alone: %s", TOKEN)
    assert "sending with" in caplog.text and TOKEN not in caplog.text


# --- the app ----------------------------------------------------------------------------------


@pytest.mark.spec("REQ-060-16")
@pytest.mark.parametrize("env", [{}, OTLP], ids=["unset", "set"])
def test_the_exporter_is_imported_only_with_an_endpoint(env: dict[str, str]) -> None:
    code = (
        "import sys\n"
        "from app.core.settings import load_settings\n"
        "from app.main import create_app\n"
        "app = create_app(load_settings('api'), jobs={})\n"
        "print('app.agent.otlp_sink' in sys.modules, app.state.agent.otlp is not None)"
    )
    clean = {k: v for k, v in os.environ.items() if not k.startswith("OTLP_")}
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        env={**clean, **API_ENV, "DATABASE_URL": "sqlite://", **env},
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert done.stdout.split() == [str(bool(env))] * 2


class Receiver:
    """Answers when ``gate`` is open."""

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.entered = threading.Event()
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.entered.set()
        self.gate.wait(20)
        self.requests.append(request)
        return httpx.Response(200, json={})


def open_world(tmp_path: Path, receiver: Receiver, **env: str) -> ChatWorld:
    w = ChatWorld(tmp_path, TurnLlm({QUESTION: [text(), synth("general")]}), **{**OTLP, **env})
    otlp = w.app.state.agent.otlp
    assert isinstance(otlp, OtlpTraceSink)
    otlp._client = httpx.Client(transport=httpx.MockTransport(receiver))
    return w


@pytest.mark.spec("REQ-060-16")
def test_without_an_endpoint_the_sinks_are_as_before(tmp_path: Path) -> None:
    with ChatWorld(tmp_path) as w:
        runtime = w.app.state.agent
        assert runtime.otlp is None
        assert [type(s) for s in runtime.tracer._sinks] == [DbTraceSink, JsonLogTraceSink]


@pytest.mark.spec("REQ-060-16")
def test_the_end_of_the_app_waits_for_the_last_trace(tmp_path: Path) -> None:
    receiver = Receiver()
    with open_world(tmp_path, receiver) as w:
        runtime = w.app.state.agent
        kinds = [type(s) for s in runtime.tracer._sinks]
        assert kinds == [DbTraceSink, JsonLogTraceSink, OtlpTraceSink]
        assert w.say(D, QUESTION)  # answered while the receiver still holds the trace
        assert receiver.entered.wait(10) and receiver.requests == []
        threading.Timer(0.2, receiver.gate.set).start()
    (request,) = receiver.requests
    assert str(request.url) == URL and request.headers["authorization"] == AUTH
    (resource,) = json.loads(request.content)["resourceSpans"]
    assert resource["scopeSpans"][0]["spans"][0]["name"] == "agent_turn"
    assert runtime.otlp.failures == 0


@pytest.mark.spec("REQ-060-16")
def test_a_dead_receiver_does_not_hold_the_end_of_the_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(main, "OTLP_FLUSH_SECONDS", 0.05)
    receiver = Receiver()
    try:
        with open_world(tmp_path, receiver) as w:
            assert w.say(D, QUESTION)
        assert receiver.requests == []
        assert "agent_trace_export_unfinished" in caplog.text
    finally:
        receiver.gate.set()


@pytest.mark.spec("REQ-060-16")
def test_the_endpoint_works_without_an_auth_header(tmp_path: Path) -> None:
    receiver = Receiver()
    receiver.gate.set()
    with open_world(tmp_path, receiver, OTLP_AUTH_HEADER="") as w:
        assert w.say(D, QUESTION)
    (request,) = receiver.requests
    assert "authorization" not in request.headers


def test_drain_and_flush_fit_into_the_shutdown_time_of_render() -> None:
    from app.api.telegram_agent import DRAIN_SECONDS

    assert DRAIN_SECONDS + main.OTLP_FLUSH_SECONDS < 30
