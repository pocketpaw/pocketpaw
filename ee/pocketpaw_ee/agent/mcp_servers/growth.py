# The agent-facing /growth surface: the in-process ``pocketpaw_growth`` MCP server.
#
# The chat agent on the /growth rail sets up a brand, runs hunts, works
# prospects, FILES sends for human approval and reads ``growth_audit``. Every
# tool is a catalog command (``cloud/growth/commands.py`` and
# ``cloud/growth/social/commands.py``) served through ``_commands.sdk_tools``,
# which takes identity from the chat ContextVars and audits each call; the logic
# lives in ``cloud/growth/service_agent.py``. ``HAND_WRITTEN`` names any tool
# kept out of the catalog with its reason (none today; shrink-only, pinned by
# the MCP contract test). Procedure: the bundled ``growth-analyze`` skill.
#
# Invariants a change must not break:
#   * The agent's reach ends at ``proposed``. No tool sends; no tool takes a
#     ``status`` to set; the gate seams are never referenced here or in the
#     command modules (tests pin it). ``growth_update_draft`` edits only a draft.
#   * No tool takes ``workspace_id``; the bound brand is read from the chat turn.
#   * ``GROWTH_TOOL_NAMES`` is the tool set a surface allowlist references.

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

SERVER_NAME = "pocketpaw_growth"

# Tools kept hand-written instead of served from the catalog: name -> reason.
HAND_WRITTEN: dict[str, str] = {}

# Stable tool ids: Claude Code namespaces in-process MCP tools as
# ``mcp__<server>__<tool>``; a surface profile allowlist references these.
GROWTH_TOOL_NAMES: tuple[str, ...] = (
    "growth_list_prospects",
    "growth_get_prospect",
    "growth_list_drafts",
    "growth_upsert_prospect",
    "growth_create_draft",
    "growth_update_draft",
    "growth_propose_send",
    "growth_propose_send_batch",
    "growth_linkedin_queue",
    # Discovery: define and dry-run a hunt, never schedule one (a schedule is a
    # standing spend commitment a human makes after seeing a preview).
    "growth_list_icps",
    "growth_get_icp",
    "growth_create_icp",
    "growth_preview_icp",
    # Analyze a project and audit a brand. Blueprint saves are drafts; nothing approves.
    "growth_list_brands",
    "growth_create_brand",
    "growth_analyze_website",
    "growth_get_blueprint",
    "growth_seed_blueprint",
    "growth_save_blueprint_unit",
    "growth_update_icp",
    "growth_file_icp_preview",
    "growth_research_prospect",
    "growth_draft_prospect",
    "growth_audit",
    # Reply cards (nothing here posts).
    "growth_get_today",
    "growth_add_reply_cards",
    "growth_update_watch_list",
)

GROWTH_TOOL_IDS: tuple[str, ...] = tuple(f"mcp__{SERVER_NAME}__{n}" for n in GROWTH_TOOL_NAMES)


def _build_tools() -> list[Any] | None:
    """The SDK tool objects, or ``None`` when the Claude Agent SDK isn't installed."""
    try:
        import claude_agent_sdk  # noqa: F401
    except ImportError:
        logger.debug("claude_agent_sdk not installed; %s MCP disabled", SERVER_NAME)
        return None

    from pocketpaw_ee.cloud.growth.commands import COMMANDS
    from pocketpaw_ee.cloud.growth.social.commands import COMMANDS as REPLY_CARD_COMMANDS

    from ._commands import sdk_tools

    return sdk_tools((*REPLY_CARD_COMMANDS, *COMMANDS), SERVER_NAME)


def build_growth_server() -> tuple[str, Any] | None:
    """The in-process SDK MCP server for /growth, or ``None`` when the Claude
    Agent SDK isn't installed (chat must never break because of us)."""
    tools = _build_tools()
    if tools is None:
        return None

    from claude_agent_sdk import create_sdk_mcp_server

    server = create_sdk_mcp_server(name=SERVER_NAME, version="1.0.0", tools=tools)
    return SERVER_NAME, server


__all__ = [
    "GROWTH_TOOL_IDS",
    "GROWTH_TOOL_NAMES",
    "HAND_WRITTEN",
    "SERVER_NAME",
    "build_growth_server",
]
