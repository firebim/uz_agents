"""Read-only MCP server over the public agent tools (T-28, ADR-0006 D3).

The server lives in :mod:`app.mcp.server`. This package imports nothing on purpose: the MCP SDK
is loaded only when the server module is imported, so the API process (``app.main``) never pays
for it and never exposes it (``tests/mcp/test_mcp_server.py`` checks ``sys.modules``).
"""
