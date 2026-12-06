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
#   * size caps: every agent tool the ``agent/mcp_servers`` builders and the
#     registry providers build, and every catalog command, keeps its description
#     <= ``MAX_DESCRIPTION`` (600) and its compact input schema JSON <=
#     ``MAX_SCHEMA`` (2000); today's offenders sit in OVERSIZE_TOOLS at their
#     measured size, which may only go down;
#   * HAND_TOOL_COUNT: the ``@tool(`` decorators in ``agent/mcp_servers`` (tools
#     not on the catalog), which may only go down.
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
# Mutations: tests/mutations/mcp_contract.json, tests/mutations/mcp_context.json.

from __future__ import annotations

import ast
import functools
import importlib
import inspect
import json
from pathlib import Path
from typing import Any
from unittest import mock

import claude_agent_sdk
from pocketpaw_ee.agent.mcp_servers import growth, pawbar
from pocketpaw_ee.cloud import catalog
from pocketpaw_ee.cloud._core.commands import MAX_DESCRIPTION, command_schema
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
# The most characters a tool's input schema may take as compact JSON.
MAX_SCHEMA = 2000
# ``@tool(`` decorators in agent/mcp_servers: tools not served from the catalog.
# Down-only: a new agent tool is a catalog command.
HAND_TOOL_COUNT = 194
# Tools over a cap: (tool id or ``catalog.<name>``, "description" | "schema") ->
# measured size. Pinned exactly and down-only: trim one and lower its number,
# get it under the cap and delete the line. Generated, never hand-typed.
OVERSIZE_TOOLS: dict[tuple[str, str], int] = {
    ("mcp__pocketpaw_ask__ask_user", "description"): 899,
    ("mcp__pocketpaw_belt__belt_propose_change", "description"): 882,
    ("mcp__pocketpaw_code__editFile", "description"): 754,
    ("mcp__pocketpaw_code__writeFile", "description"): 655,
    ("mcp__pocketpaw_connectors__connector_execute", "description"): 1054,
    ("mcp__pocketpaw_connectors__list_connector_actions", "description"): 684,
    ("mcp__pocketpaw_connectors__list_senses", "description"): 732,
    ("mcp__pocketpaw_connectors__sense_execute", "description"): 780,
    ("mcp__pocketpaw_craft__edit_design", "description"): 1005,
    ("mcp__pocketpaw_craft__edit_photo", "description"): 892,
    ("mcp__pocketpaw_craft__edit_vector", "description"): 761,
    ("mcp__pocketpaw_decisions__decisions_explain", "description"): 763,
    ("mcp__pocketpaw_deliver__deliver_artifact", "description"): 829,
    ("mcp__pocketpaw_external_actions__propose_external_action", "description"): 903,
    ("mcp__pocketpaw_fabric__fabric_query", "description"): 984,
    ("mcp__pocketpaw_fabric__fabric_type_update", "description"): 790,
    ("mcp__pocketpaw_figma__figma_inspect", "description"): 622,
    ("mcp__pocketpaw_files__list_uploads", "description"): 703,
    ("mcp__pocketpaw_files__read_upload", "description"): 1199,
    ("mcp__pocketpaw_foresight__get_insights", "description"): 703,
    ("mcp__pocketpaw_fx__get_effect", "description"): 920,
    ("mcp__pocketpaw_fx__search_effects", "description"): 613,
    ("mcp__pocketpaw_game__create_game_world", "description"): 1191,
    ("mcp__pocketpaw_icons__search_icons", "description"): 759,
    ("mcp__pocketpaw_inspo__research_page_design", "description"): 791,
    ("mcp__pocketpaw_media__image_generate", "description"): 654,
    ("mcp__pocketpaw_media__video_generate", "description"): 632,
    ("mcp__pocketpaw_meetings__find_meeting_transcript", "description"): 1014,
    ("mcp__pocketpaw_meetings__read_meeting_transcript", "description"): 652,
    ("mcp__pocketpaw_palette__extract_palette", "description"): 795,
    ("mcp__pocketpaw_palette__scale_from_color", "description"): 721,
    ("mcp__pocketpaw_pocket__add_widget", "description"): 1153,
    ("mcp__pocketpaw_pocket__update_widget", "description"): 1088,
    ("mcp__pocketpaw_pocket_planner__plan_pocket", "description"): 642,
    ("mcp__pocketpaw_pocket_specialist__create", "schema"): 3379,
    ("mcp__pocketpaw_pocket_specialist__edit", "description"): 857,
    ("mcp__pocketpaw_refero__get_style", "description"): 675,
    ("mcp__pocketpaw_refero__propose_styles", "description"): 688,
    ("mcp__pocketpaw_refero__search_screens", "description"): 703,
    ("mcp__pocketpaw_refero__search_styles", "description"): 963,
    ("mcp__pocketpaw_site_media__generate_site_image", "description"): 902,
    ("mcp__pocketpaw_site_media__generate_site_video", "description"): 1433,
    ("mcp__pocketpaw_sites_manager__apply_site_recipe", "description"): 713,
    ("mcp__pocketpaw_sites_manager__compare_site_to_reference", "description"): 666,
    ("mcp__pocketpaw_sites_manager__create_dynamic_site", "description"): 1561,
    ("mcp__pocketpaw_sites_manager__create_html_site", "description"): 1927,
    ("mcp__pocketpaw_sites_manager__create_landing_site", "description"): 1238,
    ("mcp__pocketpaw_sites_manager__create_react_site", "description"): 2793,
    ("mcp__pocketpaw_sites_manager__create_react_site", "schema"): 2602,
    ("mcp__pocketpaw_sites_manager__create_svelte_site", "description"): 2547,
    ("mcp__pocketpaw_sites_manager__create_svelte_site", "schema"): 2058,
    ("mcp__pocketpaw_sites_manager__edit_html_file", "description"): 4148,
    ("mcp__pocketpaw_sites_manager__edit_react_component", "description"): 3760,
    ("mcp__pocketpaw_sites_manager__edit_svelte_component", "description"): 4703,
    ("mcp__pocketpaw_sites_manager__get_site_build_status", "description"): 1414,
    ("mcp__pocketpaw_sites_manager__list_site_assets", "description"): 838,
    ("mcp__pocketpaw_sites_manager__play_test_site", "description"): 1296,
    ("mcp__pocketpaw_sites_manager__preview_site", "description"): 995,
    ("mcp__pocketpaw_sites_manager__publish", "description"): 893,
    ("mcp__pocketpaw_sites_manager__read_site_source", "description"): 2315,
    ("mcp__pocketpaw_sites_manager__request_site_secret", "description"): 706,
    ("mcp__pocketpaw_sites_manager__set_site_dependencies", "description"): 1387,
    ("mcp__pocketpaw_sites_manager__verify_site", "description"): 824,
    ("mcp__pocketpaw_stock__search_stock_images", "description"): 765,
    ("mcp__pocketpaw_timeline__add_media", "description"): 756,
    ("mcp__pocketpaw_timeline__add_motion_graphic", "description"): 4832,
    ("mcp__pocketpaw_workspace_admin__billing_plan_change", "description"): 614,
    ("mcp__pocketpaw_workspace_admin__billing_usage_read", "description"): 965,
    ("mcp__pocketpaw_workspace_admin__workspace_delete", "description"): 625,
}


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


def _tool_decorators(source: str) -> int:
    return sum(
        1
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        for dec in node.decorator_list
        if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name) and dec.func.id == "tool"
    )


@functools.cache
def built_agent_tools() -> dict[str, Any]:
    """Every agent-door tool by id (``SdkMcpTool``), built for real: each
    ``build_*_server()`` in agent/mcp_servers plus each registry provider, with
    the SDK's server factory replaced by a recorder. Gates that would hide a tool
    in a test process are opened: deliver's multi-tenant check, and pawbar's run
    context (its per-verb tools come from a widget owner's declared actions, so
    only the built-in handoff tool is measured)."""
    found: dict[str, Any] = {}

    def record(name: str, version: str = "1.0.0", tools: Any = None) -> dict:
        for t in tools or []:
            found[f"mcp__{name}__{t.name}"] = t
        return {"type": "sdk", "name": name}

    from pocketpaw._registry import providers

    with (
        mock.patch.object(claude_agent_sdk, "create_sdk_mcp_server", record),
        mock.patch("pocketpaw_ee.cloud.shared.db.is_multi_tenant_cloud", return_value=True),
        mock.patch.object(pawbar, "_run_context", return_value={"handoff": True}),
    ):
        for path in sorted(MCP_SERVERS_DIR.glob("*.py")):
            module = importlib.import_module(f"{growth.__package__}.{path.stem}")
            for name, fn in vars(module).items():
                if (
                    name.startswith("build_")
                    and name.endswith("_server")
                    and inspect.isfunction(fn)
                    and fn.__module__ == module.__name__
                    and not inspect.signature(fn).parameters
                ):
                    fn()
        for provider in providers("pocketpaw.mcp_servers"):
            provider.build_server()
    return found


def _compact(schema: dict) -> int:
    return len(json.dumps(schema, separators=(",", ":"), ensure_ascii=False))


def measured_sizes() -> dict[tuple[str, str], int]:
    """(id, aspect) -> size for every agent tool and every catalog command."""
    sizes: dict[tuple[str, str], int] = {}
    for tool_id, t in built_agent_tools().items():
        sizes[(tool_id, "description")] = len(t.description)
        sizes[(tool_id, "schema")] = _compact(claude_agent_sdk._build_input_schema(t))
    for cmd in catalog.all_commands():
        sizes[(f"catalog.{cmd.name}", "description")] = len(cmd.description)
        sizes[(f"catalog.{cmd.name}", "schema")] = _compact(command_schema(cmd))
    return sizes


def test_the_size_scan_builds_every_tool_module():
    """Guards the caps from passing vacuously: every module with an ``@tool(``
    contributed a built tool, and so did the catalog."""
    built = built_agent_tools()
    modules = {t.handler.__module__.rsplit(".", 1)[-1] for t in built.values()}
    with_tools = {p.stem for p in MCP_SERVERS_DIR.glob("*.py") if _tool_decorators(p.read_text())}
    assert with_tools - modules == set(), "a tool module built nothing; the caps miss it"
    assert set(growth.GROWTH_TOOL_IDS) <= set(built)
    assert len(built) > 200


def test_tool_descriptions_and_schemas_stay_under_their_caps():
    caps = {"description": MAX_DESCRIPTION, "schema": MAX_SCHEMA}
    over = {key: n for key, n in measured_sizes().items() if n > caps[key[1]]}
    new = {k: over[k] for k in over.keys() - OVERSIZE_TOOLS.keys()}
    assert not new, f"over the cap (description {MAX_DESCRIPTION}, schema {MAX_SCHEMA}): {new}"
    fixed = sorted(OVERSIZE_TOOLS.keys() - over.keys())
    assert not fixed, f"now under the cap: remove from OVERSIZE_TOOLS: {fixed}"
    grew = {k: (OVERSIZE_TOOLS[k], n) for k, n in over.items() if n > OVERSIZE_TOOLS[k]}
    assert not grew, f"grew past its pinned size (pinned, now): {grew}"
    shrank = {k: n for k, n in over.items() if n < OVERSIZE_TOOLS[k]}
    assert not shrank, f"shrank: lower these OVERSIZE_TOOLS pins to {shrank}"


def test_hand_written_tool_count_only_goes_down():
    count = sum(_tool_decorators(p.read_text()) for p in MCP_SERVERS_DIR.glob("*.py"))
    assert count <= HAND_TOOL_COUNT, (
        f"{count} @tool( decorators, pinned {HAND_TOOL_COUNT}: serve a new agent tool "
        "from the command catalog (cloud/catalog.py) instead"
    )
    assert count == HAND_TOOL_COUNT, f"lower HAND_TOOL_COUNT to {count}"
