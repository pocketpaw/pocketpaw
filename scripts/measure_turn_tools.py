# measure_turn_tools.py — how many MCP tools a fresh chat turn on a surface loads,
# and what their definitions cost.
#
# Builds every in-process MCP server a cloud turn builds (the core widgets / atlas
# / studio servers plus each ``pocketpaw.mcp_servers`` provider) with the SDK's
# server factory replaced by a recorder, then applies the surface profile the way
# ``claude_sdk._build_options`` does: deny first, then the allow-list plus the
# general grant and the always-allowed servers. A scoped turn starts only the
# servers that own an allowed id, and the CLI lists EVERY tool of a started
# server, so the count is per started server, minus the denied ids. ``allow=None``
# (what a surface with no allow-list gets) starts every built server.
#
# Size = name + description + compact input-schema JSON per tool. Tokens are an
# ESTIMATE (chars / 4), not a count_tokens call. This is the upfront cost with
# tool search off (gateways); with tool search on the CLI defers most of it.
# Not counted: composio and external config servers (per workspace), and
# providers that build nothing without a live run (listed as "not built").
#
#   uv run --no-sync python scripts/measure_turn_tools.py growth
#   uv run --no-sync python scripts/measure_turn_tools.py growth --list

from __future__ import annotations

import argparse
import json
import sys
from typing import Any
from unittest import mock


def build_servers() -> tuple[dict[str, list[Any]], list[str]]:
    """Server name -> its SdkMcpTool list, plus the providers that built nothing."""
    import claude_agent_sdk

    from pocketpaw._registry import providers
    from pocketpaw.agents.sdk_mcp_atlas import build_atlas_context_server
    from pocketpaw.agents.sdk_mcp_studio import build_studio_context_server
    from pocketpaw.agents.sdk_mcp_widgets import build_widgets_context_server

    servers: dict[str, list[Any]] = {}
    not_built: list[str] = []

    def record(name: str, version: str = "1.0.0", tools: Any = None) -> dict:
        servers.setdefault(name, []).extend(tools or [])
        return {"type": "sdk", "name": name}

    with (
        mock.patch.object(claude_agent_sdk, "create_sdk_mcp_server", record),
        # A cloud turn runs multi-tenant; deliver builds only there.
        mock.patch("pocketpaw_ee.cloud.shared.db.is_multi_tenant_cloud", return_value=True),
    ):
        build_widgets_context_server()
        build_atlas_context_server()
        build_studio_context_server()
        for provider in providers("pocketpaw.mcp_servers"):
            if provider.build_server() is None:
                not_built.append(type(provider).__name__)
    return servers, not_built


def turn_tools(
    servers: dict[str, list[Any]],
    allow: frozenset[str] | None,
    deny: frozenset[str] = frozenset(),
    sdk_grants: frozenset[str] = frozenset(),
) -> list[tuple[str, Any]]:
    """(tool id, tool) for every tool the CLI lists on a fresh turn."""
    from pocketpaw.agents.claude_sdk import ALWAYS_ALLOWED_MCP_SERVERS, POCKET_CREATION_GRANT
    from pocketpaw.agents.sdk_mcp_atlas import ATLAS_TOOL_IDS
    from pocketpaw.agents.sdk_mcp_studio import STUDIO_TOOL_IDS
    from pocketpaw.agents.sdk_mcp_widgets import WIDGET_TOOL_IDS
    from pocketpaw.tools.policy import OPT_IN_MCP_SERVERS, ungranted_surface_servers

    skipped = OPT_IN_MCP_SERVERS | ungranted_surface_servers(sdk_grants)
    ids = {
        f"mcp__{name}__{t.name}": (name, t)
        for name, tools in servers.items()
        if name not in skipped
        for t in tools
    }
    ids = {i: v for i, v in ids.items() if i not in deny}
    if allow is None and not deny:
        return sorted((i, t) for i, (_, t) in ids.items())
    grant = (
        (allow or frozenset())
        | POCKET_CREATION_GRANT
        | frozenset(WIDGET_TOOL_IDS)
        | frozenset(ATLAS_TOOL_IDS)
        | frozenset(STUDIO_TOOL_IDS)
    )
    live = {
        name
        for i, (name, _) in ids.items()
        if allow is None or i in grant or name in ALWAYS_ALLOWED_MCP_SERVERS
    }
    return sorted((i, t) for i, (name, t) in ids.items() if name in live)


def cost(tools: list[tuple[str, Any]]) -> tuple[int, int]:
    """(tool count, characters of name + description + compact schema JSON)."""
    from claude_agent_sdk import _build_input_schema

    chars = 0
    for tool_id, t in tools:
        schema = json.dumps(_build_input_schema(t), separators=(",", ":"), ensure_ascii=False)
        chars += len(tool_id) + len(t.description) + len(schema)
    return len(tools), chars


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("surface", help="a SurfaceKind value, e.g. growth")
    parser.add_argument("--list", action="store_true", help="print the tool ids too")
    args = parser.parse_args(argv)

    from pocketpaw_ee.cloud.surface import SurfaceKind, SurfaceMeta, resolve_profile

    profile = resolve_profile(SurfaceKind(args.surface), SurfaceMeta())
    servers, not_built = build_servers()
    grants = profile.allowed_sdk_tools or frozenset()
    rows = {
        "before (allow=None)": turn_tools(servers, None, profile.deny_mcp_tool_ids, grants),
        "after (profile)": turn_tools(
            servers, profile.allow_mcp_tool_ids, profile.deny_mcp_tool_ids, grants
        ),
    }
    print(f"surface={args.surface} built servers={len(servers)} not built: {', '.join(not_built)}")
    for label, tools in rows.items():
        count, chars = cost(tools)
        print(f"{label:20} tools={count:4} chars={chars:7} est_tokens={chars // 4:6} (estimate)")
        if args.list:
            print("  " + "\n  ".join(i for i, _ in tools))
    return 0


if __name__ == "__main__":
    sys.exit(main())
