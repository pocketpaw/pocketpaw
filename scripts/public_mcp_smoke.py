"""Smoke test for the public Paw Sites MCP endpoint.

Connects with the MCP SDK client over streamable HTTP, lists the tools and
calls ``list_sites``. Exits non-zero on any failure.

    MCP_URL=http://localhost:8888/mcp MCP_TOKEN=ppat_... uv run python scripts/public_mcp_smoke.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def main() -> int:
    url = os.environ.get("MCP_URL", "http://localhost:8888/mcp")
    token = os.environ.get("MCP_TOKEN")
    if not token:
        print("set MCP_TOKEN to a ppat_ access token issued for this /mcp resource")
        return 2
    headers = {"Authorization": f"Bearer {token}"}
    async with streamablehttp_client(url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("tools:", ", ".join(t.name for t in tools.tools))
            result = await session.call_tool("list_sites", {})
            print("summary:", result.content[0].text if result.content else "")
            print("data:", json.dumps(result.structuredContent, indent=2))
            return 1 if result.isError else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
