"""The public MCP door's tool list, pinned as a JSON snapshot.

Every public tool's name, title, description, inputSchema, annotations and
scope, sorted by name, compared with ``public_tools_snapshot.json`` beside this
file. A change to what third-party clients see then shows up as a snapshot diff
in review instead of slipping through. Regenerate after an intended change:

    UPDATE_SNAPSHOT=1 uv run pytest -o addopts="" \
        tests/cloud/public_mcp/test_public_tools_snapshot.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from pocketpaw_ee.cloud.public_mcp.server import TOOL_SCOPES, build_mcp

SNAPSHOT = Path(__file__).with_name("public_tools_snapshot.json")


async def _live() -> list[dict]:
    tools = await build_mcp().list_tools()
    return [
        {
            "name": t.name,
            "title": t.title,
            "description": t.description,
            "inputSchema": t.inputSchema,
            "annotations": t.annotations.model_dump() if t.annotations else None,
            "scope": TOOL_SCOPES.get(t.name),
        }
        for t in sorted(tools, key=lambda t: t.name)
    ]


async def test_public_tools_match_the_snapshot():
    live = await _live()
    if os.environ.get("UPDATE_SNAPSHOT") == "1":
        SNAPSHOT.write_text(json.dumps(live, indent=2, sort_keys=True) + "\n")
    assert live == json.loads(SNAPSHOT.read_text()), (
        "public MCP tools changed; if intended, regenerate with UPDATE_SNAPSHOT=1"
    )
