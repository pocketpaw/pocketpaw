# Contract test for PocketPaw's two MCP doors and the scope lists they share.
#
# The agent door is the in-process SDK servers in ee/.../agent/mcp_servers/
# (Growth's tools come from ``growth._build_tools()``); the public door is the
# FastMCP server in ee/.../cloud/public_mcp/ (``build_mcp()``). This file fails
# the build when they drift:
#   * twins: every catalog command on both doors (``cloud.catalog``) is served by
#     both with the same description and the same normalized TOP-LEVEL input
#     schema (property names, non-null types, ``required``); every agent Growth
#     tool is a catalog command except ``growth.HAND_WRITTEN`` (pinned exactly);
#   * scopes: MCP_SCOPES, SCOPE_WORDS, SCOPES_SUPPORTED and the TOOL_SCOPES
#     values are one set, equal to the sites scopes plus the catalog's public
#     scopes, and TOOL_SCOPES keys are exactly the public tools; the no-scope
#     default ``MCP_READ_SCOPES`` is exactly the scopes the read tools declare;
#   * the Growth command modules never reference the send/approve gate seams;
#   * every public tool sets readOnlyHint, destructiveHint and openWorldHint;
#   * every public write tool is limited: in ``limits.PRECHECKED``, declaring a
#     catalog ``Limit``, or publish_site;
#   * which agent MCP modules record their calls through ``_audit``; a module
#     serving catalog commands through ``_commands.sdk_tools`` counts, since the
#     adapter records every call.
# KNOWN_TWIN_DRIFT, KNOWN_UNLIMITED and UNAUDITED_MODULES are shrink-only and
# pinned exactly: fixing an entry without removing it also fails.
# ``public_tools()`` and ``agent_growth_tools()`` are reused by later slices.
#
# Audit finding. No generic recorder covers agent-door tool calls: the
# claude_sdk hooks are the tool gate (log line on deny), the media PostToolUse
# hook and the dangerous-shell PreToolUse hook (audits blocked shell only), and
# cloud/chat/runs/steps.py stores tool calls as display steps on the message,
# not audit rows. So an agent tool is audited only if its module calls the
# ``_audit`` helpers itself. The ratchet is per module, not per tool. The
# public door IS audited generically: ``_AuditedMcp.call_tool`` records every
# tools/call. workspace_admin's denials are audited by guards/audit.py and its
# write goes through Instinct approval; deliver and refero record into chat
# state, not the audit log.
# Mutations: tests/mutations/mcp_contract.json.

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from pocketpaw_ee.agent.mcp_servers import growth
from pocketpaw_ee.cloud import catalog
from pocketpaw_ee.cloud.public_mcp import limits
from pocketpaw_ee.cloud.public_mcp.auth import SCOPES_SUPPORTED
from pocketpaw_ee.cloud.public_mcp.server import TOOL_SCOPES, build_mcp

from pocketpaw.api.oauth2.models import MCP_READ_SCOPES, MCP_SCOPES, SITES_SCOPES
from pocketpaw.api.v1.oauth2 import SCOPE_WORDS

MCP_SERVERS_DIR = Path(growth.__file__).parent

# (tool, aspect) pairs that differ between the doors. Empty: twins come from
# one catalog declaration. Shrink-only.
KNOWN_TWIN_DRIFT: frozenset[tuple[str, str]] = frozenset()
# Agent Growth tools not served from the catalog: name -> reason. Shrink-only.
KNOWN_HAND_WRITTEN: dict[str, str] = {}
# publish_site checks its own limit after the site lookup, so a bogus site id
# never spends the quota (see limits.py).
SELF_LIMITED = frozenset({"publish_site"})
# Public write tools with no public-door limit. Empty; shrink-only.
KNOWN_UNLIMITED: frozenset[str] = frozenset()
# Agent MCP modules that define @tool( but never call the _audit helpers.
UNAUDITED_MODULES = frozenset(
    {
        "ask",
        "code",
        "craft",
        "daytona",
        "deliver",
        "files",
        "fx",
        "icons",
        "inspo",
        "lens",
        "other_hand",
        "palette",
        "pawbar",
        "refero",
        "rooms",
        "site_media",
        "stock_images",
        "surfaces",
        "timeline",
        "workspace_admin",
    }
)
AUDIT_FUNCS = frozenset(
    {"record_tool_call", "record_decision", "log_runtime_sink", "record_workspace_sink"}
)
HINTS = ("readOnlyHint", "destructiveHint", "openWorldHint")


async def public_tools() -> dict[str, Any]:
    """The public door's tools by name (``mcp.types.Tool``)."""
    return {t.name: t for t in await build_mcp().list_tools()}


def agent_growth_tools() -> dict[str, Any]:
    """The agent door's Growth tools by name (``SdkMcpTool``)."""
    tools = growth._build_tools()
    assert tools is not None, "claude_agent_sdk is not importable; the agent door has no tools"
    return {t.name: t for t in tools}


def _types(prop: dict) -> frozenset[str]:
    branches = prop.get("anyOf") or [prop]
    found = set()
    for b in branches:
        t = b.get("type", "object" if "$ref" in b else None)
        found.update(t if isinstance(t, list) else [t])
    return frozenset(found - {"null", None})


def normalize_schema(schema: dict) -> dict:
    """Top-level property names with their non-null types, plus ``required``."""
    props = schema.get("properties", {})
    return {
        "properties": {name: _types(p) for name, p in props.items()},
        "required": frozenset(schema.get("required", [])),
    }


async def test_twins_match_except_known_drift():
    public, agent = await public_tools(), agent_growth_tools()
    twins = {c.name for c in catalog.all_commands() if {"agent", "public"} <= c.doors}
    assert twins, "no command is on both doors; the twin check checks nothing"
    assert twins <= set(public) & set(agent), "a two-door command is missing from a door"
    drift = set()
    for name in twins:
        if public[name].description != agent[name].description:
            drift.add((name, "description"))
        if normalize_schema(public[name].inputSchema) != normalize_schema(agent[name].input_schema):
            drift.add((name, "schema"))
    assert drift - KNOWN_TWIN_DRIFT == set(), "new drift between the two MCP doors"
    assert KNOWN_TWIN_DRIFT - drift == set(), "fixed: remove these from KNOWN_TWIN_DRIFT"


def test_every_agent_growth_tool_is_a_catalog_command():
    agent_commands = {c.name for c in catalog.for_door("agent")}
    assert set(agent_growth_tools()) == agent_commands | set(growth.HAND_WRITTEN)
    assert set(growth.GROWTH_TOOL_NAMES) == set(agent_growth_tools())
    assert len(agent_growth_tools()) == 27
    assert growth.HAND_WRITTEN == KNOWN_HAND_WRITTEN


async def test_no_scope_default_is_exactly_the_read_scopes():
    public = await public_tools()
    read_scopes = {TOOL_SCOPES[n] for n, t in public.items() if t.annotations.readOnlyHint}
    assert set(MCP_READ_SCOPES) == read_scopes
    write_scopes = {TOOL_SCOPES[n] for n, t in public.items() if not t.annotations.readOnlyHint}
    assert not set(MCP_READ_SCOPES) & write_scopes


def test_growth_command_modules_never_reach_the_gate_seams():
    """The agent's reach ends at ``proposed``: the modules behind every Growth tool
    never name the executor's seams or a Blueprint approve."""
    from pocketpaw_ee.cloud.growth import commands, service_agent

    seams = (
        "gate_transition",
        "mark_linkedin_sent",
        "service.transition",
        "approve_unit",
        "social_blueprint.approve(",
        "set_format_status",
    )
    for module in (growth, commands, service_agent):
        source = Path(module.__file__).read_text(encoding="utf-8")
        code = "\n".join(ln for ln in source.splitlines() if not ln.lstrip().startswith("#"))
        for seam in seams:
            assert seam not in code, f"{module.__name__} references {seam}"


async def test_scope_lists_agree():
    assert set(MCP_SCOPES) == set(SCOPE_WORDS)
    assert set(MCP_SCOPES) == set(SITES_SCOPES) | catalog.public_scopes()
    assert set(MCP_SCOPES) == set(SCOPES_SUPPORTED)
    assert set(MCP_SCOPES) == set(TOOL_SCOPES.values())
    assert set(TOOL_SCOPES) == set(await public_tools())


async def test_every_public_tool_sets_its_hints():
    for name, tool in (await public_tools()).items():
        assert tool.annotations is not None, name
        for hint in HINTS:
            assert getattr(tool.annotations, hint) is not None, f"{name}.{hint}"


async def test_every_public_write_tool_is_limited():
    public = await public_tools()
    writes = {n for n, t in public.items() if t.annotations.readOnlyHint is not True}
    declared = {c.name for c in catalog.for_door("public") if c.limit is not None}
    unlimited = writes - limits.PRECHECKED - SELF_LIMITED - declared
    assert unlimited == KNOWN_UNLIMITED
    assert SELF_LIMITED <= set(public)


def _audits(source: str) -> bool:
    tree = ast.parse(source)
    imports = any(
        isinstance(n, ast.ImportFrom)
        and ((n.module or "").endswith("_audit") or any(a.name == "_audit" for a in n.names))
        for n in ast.walk(tree)
    )
    calls = {
        n.func.id if isinstance(n.func, ast.Name) else n.func.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name | ast.Attribute)
    }
    serves_commands = "sdk_tools" in calls and any(
        isinstance(n, ast.ImportFrom)
        and ((n.module or "").endswith("_commands") or any(a.name == "sdk_tools" for a in n.names))
        for n in ast.walk(tree)
    )
    return (imports and bool(calls & AUDIT_FUNCS)) or serves_commands


def test_serving_catalog_commands_counts_as_audited():
    src = "from ._commands import sdk_tools\n\n@tool('x')\ndef f(): return sdk_tools([], 's')\n"
    assert _audits(src)
    assert not _audits("@tool('x')\ndef f(): return [sdk_tools]\n")


def test_unaudited_modules_pinned():
    tool_modules = {
        p.stem: p.read_text() for p in MCP_SERVERS_DIR.glob("*.py") if "@tool(" in p.read_text()
    }
    assert len(tool_modules) > 30, "scan found too few tool modules; path moved?"
    unaudited = {name for name, src in tool_modules.items() if not _audits(src)}
    assert unaudited - UNAUDITED_MODULES == set(), "module stopped recording via _audit"
    assert UNAUDITED_MODULES - unaudited == set(), "now audited: remove from UNAUDITED_MODULES"
