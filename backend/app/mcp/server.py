"""Read-only MCP server over the four public agent tools (T-28, 060 REQ-060-5~7, ADR-0006 D3).

Other agents and MCP clients can use the same stateless tools as the chat agent:
``list_opportunities``, ``get_notice_detail``, ``simulate_eligibility`` and
``get_fraud_guidance``. Nothing else is served, and the tools are not copied:

* **One registry.** Names, descriptions and argument schemas come from
  :func:`app.agent.tools.build_registry` (``openai_tools(with_user=False)``), and every call goes
  through :meth:`ToolRegistry.execute`. The MCP side therefore keeps ``extra="forbid"``, the
  structured ``{"error": ...}`` answers, the notice text filters (``llm_title``,
  ``llm_safe_quote``; no ``body_text`` or ``evidence_quote``) and the rule engine verdicts of the
  agent exactly, and a fix there is a fix here.
* **Fail closed.** :data:`MCP_TOOL_NAMES` is an allow list. If the registry's public tools ever
  differ from it, the server refuses to start instead of serving a new tool unreviewed.
* **No user.** The server builds its own :class:`ToolContext` with ``user=None``: the user tools
  (``get_my_profile``, ``get_my_opportunities``, ``propose_calendar``) do not exist here, no
  schema names a user (constitution 11, checked again with :func:`names_user`), and a caller has
  no way to hand in an identity.
* **Business date.** Each call resolves :class:`BusinessClock` (REQ-000-1, REQ-060-3), so a demo
  clock set through ``PUT /admin/clock`` applies to the next call.
* **Read only.** Every tool is annotated ``readOnlyHint``/``idempotentHint`` and is: the registry
  tools never write (REQ-060-5). The server has no resources and no prompts.

The SDK is the official MCP Python SDK. In 2.x its FastMCP class is called ``MCPServer``; this
module subclasses it and replaces only :meth:`call_tool`. Import this module only where the
server runs: ``app.mcp`` itself and ``app.main`` do not load the SDK.

Run over stdio (reads the database of ``DATABASE_URL``)::

    python -m app.mcp.server
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.tools.base import Tool
from mcp.types import CallToolResult, InputRequiredResult, TextContent, ToolAnnotations

from app.agent.tools import (
    NoticeSource,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolTurn,
    build_registry,
    names_user,
)
from app.core.clock import BusinessClock
from app.schemas.common import Lang

__all__ = [
    "MCP_TOOL_NAMES",
    "SERVER_NAME",
    "ReadOnlyMcpServer",
    "build_mcp_server",
    "main",
]

logger = logging.getLogger("app.mcp")

MCP_TOOL_NAMES: tuple[str, ...] = (
    "list_opportunities",
    "get_notice_detail",
    "simulate_eligibility",
    "get_fraud_guidance",
)
"""The stateless public tools of REQ-060-5, in registry order. Nothing else is served."""

SERVER_NAME = "uz-agents-notices"

_INSTRUCTIONS = (
    "Read-only access to verified Uzbekistan Migration Agency notices about work in Korea "
    "(EPS / SPAS). Verdicts come from the official rule engine. Card handles in answers are "
    "opaque references; follow source_url for the original notice."
)

_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


def _stub() -> None:  # pragma: no cover - never called, call_tool goes to the registry
    raise RuntimeError("MCP tools run through ToolRegistry.execute")


def _property_names(node: Any) -> list[str]:
    """Every property name at any depth of a JSON Schema."""
    names: list[str] = []
    if isinstance(node, Mapping):
        properties = node.get("properties")
        if isinstance(properties, Mapping):
            names.extend(str(k) for k in properties)
        for value in node.values():
            names.extend(_property_names(value))
    elif isinstance(node, list | tuple):
        for value in node:
            names.extend(_property_names(value))
    return names


def _mcp_tool(function: Mapping[str, Any]) -> Tool:
    """An SDK tool with the registry's own description and argument schema.

    The schema is the one the LLM gets (``additionalProperties: false``), not one the SDK infers
    from a Python signature, so the two can never disagree.
    """
    name, parameters = str(function["name"]), dict(function["parameters"])
    for prop in _property_names(parameters):
        if names_user(prop):
            raise ValueError(f"{name}: argument {prop} names a user")
    tool = Tool.from_function(
        _stub,
        name=name,
        description=str(function["description"]),
        annotations=_READ_ONLY,
        structured_output=False,
    )
    return tool.model_copy(update={"parameters": parameters})


def _result(result: ToolResult) -> CallToolResult:
    """The registry answer as MCP content: the same JSON as the agent's ``tool`` message."""
    return CallToolResult(
        content=[TextContent(type="text", text=result.to_json())],
        structured_content=result.content,
        is_error=result.error is not None,
    )


def _refused(name: str, code: str) -> CallToolResult:
    return _result(ToolResult(name=name[:64], content={"error": code}, error=code))


class ReadOnlyMcpServer(MCPServer):
    """``MCPServer`` (FastMCP) serving :data:`MCP_TOOL_NAMES` through one :class:`ToolRegistry`.

    Holds no per-call state: each call gets a fresh :class:`ToolContext` and :class:`ToolTurn`,
    so card handles and the duplicate-call check of one call never reach another.
    """

    def __init__(
        self,
        *,
        notices: NoticeSource,
        clock: BusinessClock,
        lang: Lang = "en",
        registry: ToolRegistry | None = None,
        name: str = SERVER_NAME,
    ) -> None:
        registry = registry or build_registry()
        public = [tool["function"] for tool in registry.openai_tools(with_user=False)]
        names = tuple(str(function["name"]) for function in public)
        if names != MCP_TOOL_NAMES:
            raise ValueError(f"public tools changed: {names}; review them before serving them")
        super().__init__(
            name,
            instructions=_INSTRUCTIONS,
            tools=[_mcp_tool(function) for function in public],
            log_level=None,  # the process configures logging, not a library
        )
        self._registry = registry
        self._notices = notices
        self._clock = clock
        self._lang: Lang = lang

    def tool_context(self) -> ToolContext:
        """The context of one call: today's business date and no user, ever."""
        date = self._clock.resolve()
        return ToolContext(
            today=date.today,
            lang=self._lang,
            channel="api",
            notices=self._notices,
            user=None,
            clock_source=date.clock_source,
        )

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: Any = None,
    ) -> CallToolResult | InputRequiredResult:
        """Run a public tool. Unknown tools and bad arguments are structured errors, as in the
        agent (REQ-060-6); the SDK never sees an exception from here."""
        if name not in MCP_TOOL_NAMES:
            return _refused(name, "unknown_tool")
        if not isinstance(arguments, Mapping):
            return _refused(name, "invalid_arguments")
        result = await anyio.to_thread.run_sync(self._execute, name, dict(arguments))
        return _result(result)

    def _execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        try:
            ctx = self.tool_context()
        except Exception as exc:  # class name only, as everywhere in the agent
            logger.error("mcp_tool_context_failed tool=%s error=%s", name, type(exc).__name__)
            return ToolResult(name=name, content={"error": "tool_failed"}, error="tool_failed")
        return self._registry.execute(ctx, ToolTurn.begin(), name, arguments)

    async def serve_streams(self, read_stream: Any, write_stream: Any) -> None:
        """Serve one client over already connected streams (in-memory tests, custom hosts)."""
        server = self._lowlevel_server
        await server.run(read_stream, write_stream, server.create_initialization_options())


def build_mcp_server(
    notices: NoticeSource, clock: BusinessClock, *, lang: Lang = "en"
) -> ReadOnlyMcpServer:
    return ReadOnlyMcpServer(notices=notices, clock=clock, lang=lang)


def main() -> None:
    """``python -m app.mcp.server``: the server over stdio, on the notices of ``DATABASE_URL``.

    It reads ``DATABASE_URL`` and ``CLOCK_TODAY`` only. ``load_settings`` would also demand the
    bot token and the LLM key, which a read-only server has no use for (constitution 11).
    """
    import os

    from app.agent.tools import SqlNoticeSource
    from app.core.clock import SystemClock, parse_clock_today
    from app.core.db import db_clock_reader, make_engine

    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise SystemExit("config_error: DATABASE_URL")
    engine = make_engine(url)
    clock = BusinessClock(
        SystemClock(),
        env_today=parse_clock_today(os.environ.get("CLOCK_TODAY")),
        db_clock_date=db_clock_reader(engine),
    )
    build_mcp_server(SqlNoticeSource(engine), clock).run("stdio")


if __name__ == "__main__":  # pragma: no cover
    main()
