"""Smoke test for the public Paw Sites MCP endpoint. Run it against a LOCAL backend
only, never production.

Connects with the MCP SDK client over streamable HTTP, lists the tools and calls
``list_sites``. With ``SMOKE_CREATE`` set it also creates a site from that
description, polls ``get_site`` until the site leaves ``building`` (or
``SMOKE_TIMEOUT_S``, default 900, passes) and prints how long that took. With
``SMOKE_PUBLISH=1`` it then publishes the site. Exits non-zero on any failure.

    MCP_URL=http://localhost:8888/mcp MCP_TOKEN=ppat_... \\
    SMOKE_CREATE="a one-page site for a bakery" SMOKE_PUBLISH=1 \\
    uv run python scripts/public_mcp_smoke.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def _call(session: ClientSession, name: str, args: dict) -> dict:
    result = await session.call_tool(name, args)
    print(f"{name}:", result.content[0].text if result.content else "")
    if result.isError:
        raise SystemExit(1)
    return result.structuredContent or {}


async def _find_new_site(session: ClientSession, before: set[str], deadline: float) -> str:
    while time.monotonic() < deadline:
        sites = (await _call(session, "list_sites", {})).get("sites", [])
        new = [s["id"] for s in sites if s["id"] not in before]
        if new:
            return new[0]
        await asyncio.sleep(10)
    raise SystemExit("the new site never appeared in list_sites")


async def main() -> int:
    url = os.environ.get("MCP_URL", "http://localhost:8888/mcp")
    token = os.environ.get("MCP_TOKEN")
    if not token:
        print("set MCP_TOKEN to a ppat_ access token issued for this /mcp resource")
        return 2
    if "api.pocketpaw.xyz" in url:
        print("refusing to run against production")
        return 2
    description = os.environ.get("SMOKE_CREATE", "").strip()
    timeout = float(os.environ.get("SMOKE_TIMEOUT_S", "900"))
    headers = {"Authorization": f"Bearer {token}"}
    async with streamablehttp_client(url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("tools:", ", ".join(t.name for t in tools.tools))
            listed = await _call(session, "list_sites", {})
            print("data:", json.dumps(listed, indent=2))
            if not description:
                return 0

            started = time.monotonic()
            deadline = started + timeout
            created = await _call(session, "create_site", {"description": description})
            print(f"create_site answered in {time.monotonic() - started:.1f}s")
            site_id = created.get("site_id") or await _find_new_site(
                session, {s["id"] for s in listed.get("sites", [])}, deadline
            )
            status = "building"
            while status == "building" and time.monotonic() < deadline:
                await asyncio.sleep(15)
                status = (await _call(session, "get_site", {"site_id": site_id}))["status"]
            print(f"build ended as {status} after {time.monotonic() - started:.0f}s")
            if status == "building" or status == "failed":
                return 1
            if os.environ.get("SMOKE_PUBLISH") == "1":
                await _call(session, "publish_site", {"site_id": site_id})
            return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
