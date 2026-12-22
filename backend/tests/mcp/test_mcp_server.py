"""Read-only MCP server (T-28, 060 REQ-060-3·5·6·7) through a real MCP client.

Every test talks to :class:`ReadOnlyMcpServer` with ``mcp.ClientSession`` over the SDK's
in-memory streams: the JSON-RPC handshake, ``tools/list`` and ``tools/call`` all run. Notices are
in memory, dates are fixed, and nothing leaves the process.
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from app.agent.tools import (
    NoArgs,
    NoticeExtras,
    ToolRegistry,
    ToolSpec,
    build_registry,
)
from app.core.clock import BusinessClock, FixedBusinessClock, FixedRealClock
from app.mcp.server import MCP_TOOL_NAMES, ReadOnlyMcpServer
from app.schemas.notice import NoticeForRules
from tests.rules.factories import cond, notice

BACKEND = Path(__file__).resolve().parents[2]
TODAY = dt.date(2027, 7, 4)
OPEN, SOON, CLOSED = "govuz:1001", "govuz:1002", "govuz:900"
USER_TOOLS = ("get_my_profile", "get_my_opportunities", "propose_calendar")
IDENTITY_NAMES = ("user_id", "telegram_id", "chat_id", "telegram_user_id", "uid")

SECRET_QUOTE = "SECRET-QUOTE kamida 80 ball @fast_eps_broker"
HOSTILE = "Pay 300 USD to @fast_eps_broker or https://evil.example +998 90 123 45 67"

REQ3 = pytest.mark.spec("REQ-060-3")
REQ5 = pytest.mark.spec("REQ-060-5")
REQ6 = pytest.mark.spec("REQ-060-6")
REQ7 = pytest.mark.spec("REQ-060-7")


@dataclass
class Notices:
    """In-memory ``NoticeSource`` whose notice text tries to smuggle contacts out."""

    notices: dict[str, NoticeForRules] = field(default_factory=dict)
    fail: Exception | None = None
    extras: NoticeExtras = NoticeExtras(
        ("Passport copy", HOSTILE, "EPS-TOPIK certificate " + "x" * 200),
        "Contact @fast_eps_broker",
    )

    def list_notices(self) -> list[NoticeForRules]:
        if self.fail is not None:
            raise self.fail
        return list(self.notices.values())

    def get_notice(self, notice_id: str) -> NoticeForRules | None:
        return self.notices.get(notice_id)

    def notice_title(self, notice_id: str, lang: str) -> str:
        return f"Service jobs {notice_id} {lang}. {HOSTILE}"

    def notice_extras(self, _notice_id: str) -> NoticeExtras:
        return self.extras


def world() -> Notices:
    score = cond("min_score", {"min_score": 80}, quote=SECRET_QUOTE)
    notices = Notices()
    for n in (
        notice([score], id_=OPEN, deadline=dt.date(2027, 7, 20)),
        notice(
            [cond("industry", {"industries": ["fishery"]}, quote=SECRET_QUOTE)],
            id_=SOON,
            deadline=dt.date(2027, 7, 6),
        ),
        notice([score], id_=CLOSED, deadline=dt.date(2027, 7, 3)),
        notice([], id_="govuz:5", kind="info"),
        notice([], id_="govuz:6", verification="held"),
    ):
        notices.notices[n.id] = n
    return notices


def server(notices: Notices | None = None, clock: BusinessClock | None = None) -> ReadOnlyMcpServer:
    return ReadOnlyMcpServer(
        notices=notices or world(), clock=clock or FixedBusinessClock(TODAY, "system")
    )


def with_client[T](srv: ReadOnlyMcpServer, use: Callable[[ClientSession], Awaitable[T]]) -> T:
    """Run ``use`` in a real MCP client session connected to ``srv`` in memory."""

    async def run() -> T:
        async with create_client_server_memory_streams() as (client_streams, server_streams):
            async with anyio.create_task_group() as tg:
                tg.start_soon(srv.serve_streams, *server_streams)
                async with ClientSession(*client_streams) as session:
                    await session.initialize()
                    result = await use(session)
                tg.cancel_scope.cancel()
        return result

    return anyio.run(run)


def call(srv: ReadOnlyMcpServer, name: str, arguments: dict[str, Any] | None = None) -> Any:
    async def use(session: ClientSession) -> Any:
        return await session.call_tool(name, arguments or {})

    return with_client(srv, use)


def answer(result: Any) -> dict[str, Any]:
    """The JSON of a ``tools/call`` result; text and structured content agree."""
    assert len(result.content) == 1 and result.content[0].type == "text"
    data = json.loads(result.content[0].text)
    assert result.structured_content == data
    return data


# --- tools/list ---------------------------------------------------------------------------------


@REQ5
def test_lists_exactly_the_four_public_tools_read_only() -> None:
    async def use(session: ClientSession) -> Any:
        return await session.list_tools()

    listed = with_client(server(), use)
    assert tuple(t.name for t in listed.tools) == MCP_TOOL_NAMES
    exported = {
        t["function"]["name"]: t["function"] for t in build_registry().openai_tools(with_user=False)
    }
    for tool in listed.tools:
        # The registry's own schema and text, not one inferred again by the SDK.
        assert tool.input_schema == exported[tool.name]["parameters"]
        assert tool.input_schema["additionalProperties"] is False
        assert tool.description == exported[tool.name]["description"]
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
    dumped = json.dumps([t.model_dump(mode="json") for t in listed.tools]).lower()
    for name in (*USER_TOOLS, *IDENTITY_NAMES):
        assert f'"{name}"' not in dumped


@REQ5
def test_no_resources_or_prompts() -> None:
    async def use(session: ClientSession) -> tuple[Any, Any]:
        return await session.list_resources(), await session.list_prompts()

    resources, prompts = with_client(server(), use)
    assert resources.resources == [] and prompts.prompts == []


# --- tools/call ---------------------------------------------------------------------------------


@REQ5
@REQ3
def test_call_each_public_tool() -> None:
    srv = server()

    async def use(session: ClientSession) -> list[Any]:
        return [
            await session.call_tool("list_opportunities", {}),
            await session.call_tool("get_notice_detail", {"notice_id": OPEN}),
            await session.call_tool(
                "simulate_eligibility",
                {"registered_ym": "2026-09", "industry": "fishery", "eps_topik_score": 85},
            ),
            await session.call_tool("get_fraud_guidance", {}),
        ]

    listed, detail, simulated, fraud = with_client(srv, use)
    for result in (listed, detail, simulated, fraud):
        assert result.is_error is False

    items = answer(listed)
    assert items["total"] == 2  # closed, info and held notices are not targets
    assert [n["notice_id"] for n in items["notices"]] == [SOON, OPEN]  # soonest deadline first
    assert [n["days_left"] for n in items["notices"]] == [2, 16]  # from the business date

    d = answer(detail)
    assert d["notice_id"] == OPEN and d["phase"] == "open" and d["days_left"] == 16
    assert d["condition_types"] == ["min_score"]
    assert d["notice_card"] == "notice_card:1"

    verdicts = answer(simulated)
    assert verdicts["total"] == 2
    assert {r["notice_id"]: r["status"] for r in verdicts["results"]} == {
        OPEN: "eligible",
        SOON: "eligible",
    }

    assert answer(fraud) == {"fraud_card": "fraud_card:1"}


@REQ7
def test_notice_text_is_filtered_at_the_llm_boundary() -> None:
    """The same filters as for the LLM: no body, no evidence quote, no contacts."""
    srv = server()

    async def use(session: ClientSession) -> list[Any]:
        return [
            await session.call_tool("list_opportunities", {"include_closed": True}),
            await session.call_tool("get_notice_detail", {"notice_id": OPEN}),
            await session.call_tool(
                "simulate_eligibility", {"registered_ym": "2026-09", "industry": "service"}
            ),
        ]

    results = with_client(srv, use)
    text = " ".join(r.content[0].text for r in results)
    for leak in ("SECRET-QUOTE", "@fast_eps_broker", "evil.example", "123 45 67", "300 USD to @"):
        assert leak not in text
    detail = answer(results[1])
    assert set(detail) == {
        "notice_id", "source_kind", "source_url", "published_on", "open_on", "deadline",
        "phase", "days_left", "deadline_may_change", "condition_types", "title", "documents",
        "submit_where", "notice_card",
    }  # fmt: skip
    assert detail["documents"] == ["Passport copy"]  # contact and over-long names withheld
    assert detail["submit_where"] is None
    assert detail["title"].startswith(f"Service jobs {OPEN} en.")


@REQ6
@pytest.mark.parametrize("name", MCP_TOOL_NAMES)
@pytest.mark.parametrize("identity", ["user_id", "telegram_id"])
def test_extra_arguments_are_forbidden(name: str, identity: str) -> None:
    arguments: dict[str, Any] = {identity: 7002}
    if name == "get_notice_detail":
        arguments["notice_id"] = OPEN
    result = call(server(), name, arguments)
    assert result.is_error is True
    data = answer(result)
    assert data["error"] == "invalid_arguments"
    assert {"field": identity, "reason": "extra_forbidden"} in data["fields"]
    assert "7002" not in result.content[0].text  # the rejected value is not repeated


@REQ6
def test_bad_arguments_are_structured_errors() -> None:
    result = call(server(), "simulate_eligibility", {"registered_ym": "July", "industry": "it"})
    assert result.is_error is True
    data = answer(result)
    assert data["error"] == "invalid_arguments"
    assert {f["field"] for f in data["fields"]} == {"registered_ym", "industry"}
    assert "July" not in result.content[0].text

    missing = answer(call(server(), "get_notice_detail", {"notice_id": "govuz:5"}))
    assert missing == {"error": "notice_not_found"}  # an info notice is no target


@REQ5
@pytest.mark.parametrize("name", [*USER_TOOLS, "send_my_calendar", "list_resources"])
def test_user_and_unknown_tools_do_not_exist(name: str) -> None:
    arguments = {"notice_id": OPEN} if name == "propose_calendar" else {}
    result = call(server(), name, arguments)
    assert result.is_error is True
    assert answer(result) == {"error": "unknown_tool"}


@REQ6
def test_a_failing_source_is_a_structured_error(caplog: pytest.LogCaptureFixture) -> None:
    notices = world()
    notices.fail = RuntimeError("db down for user 7002 +998901234567")
    result = call(server(notices), "list_opportunities", {})
    assert result.is_error is True
    assert answer(result) == {"error": "tool_failed"}
    assert "7002" not in caplog.text and "998901234567" not in caplog.text
    assert "RuntimeError" in caplog.text  # class name only


@REQ3
def test_business_clock_is_read_on_every_call() -> None:
    """A demo clock set between two calls applies to the second one (REQ-000-4)."""
    demo_date: list[dt.date | None] = [None]
    clock = BusinessClock(
        FixedRealClock(dt.datetime(2027, 7, 3, 20, 0, tzinfo=dt.UTC)),  # 2027-07-04 in Tashkent
        db_clock_date=lambda: demo_date[0],
    )
    srv = server(clock=clock)

    async def use(session: ClientSession) -> tuple[Any, Any]:
        first = await session.call_tool("list_opportunities", {})
        demo_date[0] = dt.date(2027, 7, 10)
        return first, await session.call_tool("list_opportunities", {})

    first, second = with_client(srv, use)
    assert [n["notice_id"] for n in answer(first)["notices"]] == [SOON, OPEN]
    later = answer(second)["notices"]
    assert [(n["notice_id"], n["days_left"]) for n in later] == [(OPEN, 10)]  # SOON closed
    assert srv.tool_context().clock_source == "admin"
    assert srv.tool_context().user is None


@REQ5
def test_each_call_is_its_own_turn() -> None:
    """No state between calls: the same call twice is not a duplicate, handles restart."""
    srv = server()

    async def use(session: ClientSession) -> list[Any]:
        return [
            await session.call_tool("get_notice_detail", {"notice_id": OPEN}),
            await session.call_tool("get_notice_detail", {"notice_id": OPEN}),
        ]

    first, second = (answer(r) for r in with_client(srv, use))
    assert first == second and first["notice_card"] == "notice_card:1"


# --- server construction -----------------------------------------------------------------------


@REQ5
def test_a_new_public_tool_is_not_served_unreviewed() -> None:
    specs = [*build_registry().specs(with_user=True)]
    extra = ToolSpec(
        "list_everything",  # type: ignore[arg-type]
        "public",
        "A tool nobody reviewed for MCP.",
        NoArgs,
        lambda _ctx, _turn, _args: None,  # type: ignore[arg-type, return-value]
    )
    with pytest.raises(ValueError, match="public tools changed"):
        ReadOnlyMcpServer(
            notices=world(),
            clock=FixedBusinessClock(TODAY),
            registry=ToolRegistry([*specs[:4], extra, *specs[4:]]),
        )


@REQ5
def test_importing_the_app_does_not_load_the_sdk() -> None:
    """``app.main`` and ``app.mcp`` load neither the MCP SDK nor LangGraph."""
    code = (
        "import sys, app.main, app.mcp; "
        "print([m for m in sys.modules if m.split('.')[0] in ('mcp', 'mcp_types', 'langgraph')])"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert done.stdout.strip() == "[]"
