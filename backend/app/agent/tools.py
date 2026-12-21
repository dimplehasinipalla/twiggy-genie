"""How Genie reaches the Twiggy MCP tools.

Two interchangeable backends, both using the MCP server's own tool registry,
schemas and validation:

* InProcessTools (default): calls the MCPServer object directly. No network hop,
  so nothing to misconfigure on the host.
* HttpMcpTools: a real MCP client over Streamable HTTP, exactly like Claude Desktop
  or the contest's hidden tests. Set GENIE_MCP_URL to use it.
"""

import json
import os
from typing import Any, Protocol

from mcp.server.mcpserver.exceptions import ToolError


class ToolResult:
    def __init__(self, ok: bool, data: Any):
        self.ok = ok
        self.data = data  # structured dict on success, error text on failure

    def as_text(self) -> str:
        return json.dumps(self.data, default=str) if self.ok else str(self.data)


class ToolBackend(Protocol):
    async def list_tools(self) -> list[dict]: ...
    async def call(self, name: str, arguments: dict) -> ToolResult: ...


def _tool_dict(t: Any) -> dict:
    return {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}


class InProcessTools:
    def __init__(self, token: str):
        self.token = token

    async def list_tools(self) -> list[dict]:
        from app.mcp_server import mcp

        return [_tool_dict(t) for t in await mcp.list_tools()]

    async def call(self, name: str, arguments: dict) -> ToolResult:
        from app.mcp_server import inprocess_token, mcp

        reset = inprocess_token.set(self.token)
        try:
            result = await mcp.call_tool(name, arguments)
        except ToolError as e:
            return ToolResult(False, str(e))
        finally:
            inprocess_token.reset(reset)
        if result.is_error:
            return ToolResult(False, result.content[0].text if result.content else "tool error")
        return ToolResult(True, result.structured_content)


class HttpMcpTools:
    """Opens one MCP connection per chat turn."""

    def __init__(self, token: str, url: str):
        self.token, self.url = token, url
        self._client = None
        self._http = None

    async def __aenter__(self):
        import httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client

        self._http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {self.token}"}, timeout=30)
        self._client = Client(streamable_http_client(self.url, http_client=self._http))
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *exc):
        await self._client.__aexit__(*exc)
        await self._http.aclose()

    async def list_tools(self) -> list[dict]:
        return [_tool_dict(t) for t in (await self._client.list_tools()).tools]

    async def call(self, name: str, arguments: dict) -> ToolResult:
        result = await self._client.call_tool(name, arguments)
        if result.is_error:
            return ToolResult(False, result.content[0].text if result.content else "tool error")
        return ToolResult(True, result.structured_content)


def mcp_url() -> str | None:
    return os.getenv("GENIE_MCP_URL") or None
