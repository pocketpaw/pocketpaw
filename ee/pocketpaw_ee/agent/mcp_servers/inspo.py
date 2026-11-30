# inspo.py — in-process MCP server exposing design research over real shipped
# websites to the cloud chat backend.
#
# Wraps inspomcp.dev: an archive of ~2,300 captured pages across ~830 real
# shipped sites, each with a DESIGN.md extracted from the live DOM (role-tagged
# palette, type ramp, spacing scale, macrostructure). MIT, free, unauthenticated,
# read-only. A prohibition list bounds how bad a generated site gets; a real
# reference says what good looks like, so the /sites preamble sends the agent
# here BEFORE it picks a direction.
#
# Tools: ``research_page_design`` (brief -> macrostructure pick + exemplar slugs),
# ``get_reference_design_system`` (slug -> measured tokens) and
# ``view_reference_screenshot`` (slug -> the captured page as IMAGE blocks, tiled
# so a long page stays legible). The screenshot result also appends a
# ``__paw_media`` block (``pocketpaw.agents.tool_media``) with the image's blob URL
# so the chat shows the user the same picture; the backend strips that block
# before the model reads the result.
#
# BUNDLED, not an external server: as an external server it needed two
# independent switches (install, grant), both default off, so a deploy silently
# researched nothing. In-process it is simply present, like stock and palette.
#
# Shape: clones ``stock_images.py`` (SDK import-guard, ``SERVER_NAME`` /
# ``*_TOOL_ID`` constants, ``_error_response`` / ``_success_response``). A PURE
# READ: no identity, nothing persisted, no session. The upstream call is one
# JSON-RPC POST with no MCP handshake (no session lifecycle to leak), and lives in
# the OSS core ``pocketpaw.tools.builtin.inspo`` so the non-SDK backends share the
# code path; the surface service loads INSPO_TOOL_IDS as a plain frozenset[str].
"""Agent-side MCP surface for design research over real shipped websites."""

from __future__ import annotations

import json
import logging
from typing import Any

from pocketpaw.agents.tool_media import with_media
from pocketpaw.tools.builtin import inspo as _inspo

logger = logging.getLogger(__name__)

SERVER_NAME = "pocketpaw_inspo"
# Claude Code namespaces in-process MCP tools as ``mcp__<server>__<tool>``.
RESEARCH_PAGE_DESIGN_TOOL_ID = f"mcp__{SERVER_NAME}__research_page_design"
GET_REFERENCE_DESIGN_SYSTEM_TOOL_ID = f"mcp__{SERVER_NAME}__get_reference_design_system"
VIEW_REFERENCE_SCREENSHOT_TOOL_ID = f"mcp__{SERVER_NAME}__view_reference_screenshot"

INSPO_TOOL_IDS = (
    RESEARCH_PAGE_DESIGN_TOOL_ID,
    GET_REFERENCE_DESIGN_SYSTEM_TOOL_ID,
    VIEW_REFERENCE_SCREENSHOT_TOOL_ID,
)

# The upstream map and endpoint live in the OSS core so the BaseTools share them.
# Re-exported under their old names so this module's contract is unchanged.
_UPSTREAM = _inspo._UPSTREAM
_endpoint = _inspo.endpoint


def _error_response(message: str) -> dict[str, Any]:
    """Build an MCP error response in the shape Claude's SDK expects."""
    return {
        "content": [{"type": "text", "text": f"Error: {message}"}],
        "is_error": True,
    }


def _success_response(body: Any) -> dict[str, Any]:
    """Build an MCP success response carrying ``body`` as JSON."""
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(body, separators=(",", ":"), default=str),
            }
        ]
    }


async def _research_handler(args: dict) -> dict:
    """MCP handler for ``inspo__research_page_design``."""
    brief = args.get("brief")
    if not isinstance(brief, str) or not brief.strip():
        return _error_response("research_page_design requires a non-empty `brief`.")

    try:
        body = await _inspo.research_page_design(brief)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspo: research_page_design failed", exc_info=True)
        return _error_response(
            f"design research unavailable ({exc}). Proceed on your own inference — "
            "do not retry and do not stall the build."
        )

    return _success_response({"ok": True, "reference": body})


async def _design_system_handler(args: dict) -> dict:
    """MCP handler for ``inspo__get_reference_design_system``."""
    slug = args.get("slug")
    if not isinstance(slug, str) or not slug.strip():
        return _error_response(
            "get_reference_design_system requires a `slug` from a research_page_design result."
        )

    try:
        body = await _inspo.get_reference_design_system(slug)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspo: get_reference_design_system failed", exc_info=True)
        return _error_response(
            f"design system lookup unavailable ({exc}). Proceed with the structure you "
            "already have."
        )

    return _success_response({"ok": True, "slug": slug.strip(), "design_system": body})


async def _screenshot_handler(args: dict) -> dict:
    """MCP handler for ``inspo__view_reference_screenshot``: slug -> image blocks."""
    from pocketpaw.tools.builtin import reference_images

    slug = args.get("slug")
    if not isinstance(slug, str) or not slug.strip():
        return _error_response(
            "view_reference_screenshot requires a `slug` from a research_page_design result."
        )
    view = args.get("view") if args.get("view") in ("hero", "full", "mobile") else "full"

    try:
        url = await _inspo.reference_screenshot_url(slug, view)
        data = await reference_images.fetch_image(url, _inspo.IMAGE_HOSTS)
        # A phone-width capture is narrow and tall, so its tiles are taller too.
        tiles = reference_images.to_tiles(data, tile_ratio=2.0 if view == "mobile" else 1.25)
    except Exception as exc:  # noqa: BLE001
        logger.warning("inspo: view_reference_screenshot failed", exc_info=True)
        return _error_response(
            f"screenshot unavailable ({exc}). Carry on from the text you already have."
        )

    note = (
        f"{slug.strip()} ({view}): {len(tiles)} image(s), top of the page first. Read the "
        "composition (what carries the fold, where the product visual sits, how much "
        "colour is spent and where), not the copy."
    )
    # The same picture for the user, by its (allow-listed) blob URL.
    media = [{"url": url, "kind": "reference", "source": "inspo", "title": slug.strip()}]
    return with_media(
        {"content": [*reference_images.image_blocks(tiles), {"type": "text", "text": note}]},
        media,
    )


def build_inspo_server() -> tuple[str, Any] | None:
    """Build the in-process SDK MCP server for design research, or return
    ``None`` if the Claude Agent SDK isn't installed. Matches the ``(name,
    server)`` / ``None`` shape of ``build_stock_server`` so the backend's MCP
    registration loop treats it identically."""
    try:
        from claude_agent_sdk import create_sdk_mcp_server, tool
    except ImportError:
        logger.debug("claude_agent_sdk not installed; pocketpaw_inspo MCP disabled")
        return None

    @tool(
        "research_page_design",
        (
            "Look up how REAL shipped websites in this category are actually "
            "built, before you design one. Returns a macrostructure pick with "
            "the reasoning behind it, a shortlist of runners-up, and real "
            "exemplar sites with slugs you can pass to "
            "`view_reference_screenshot` (LOOK at the page) and "
            "`get_reference_design_system` (its measured tokens). Call it BEFORE "
            "you choose the look, and again per section when a section's shape "
            "is the open question (e.g. 'waitlist hero with product visual', "
            "'social proof counter'). Args: `brief` (required — the site or "
            "section in plain words, e.g. 'landing page for a family dental "
            "clinic'). These are real pages, so take their design and not their "
            "compliance: contrast floors and honest copy still bind. If it "
            "errors, proceed on your own inference without retrying."
        ),
        {
            "type": "object",
            "properties": {
                "brief": {
                    "type": "string",
                    "minLength": 1,
                    "description": "The site in plain words — what it is for and who it serves.",
                },
            },
            "required": ["brief"],
            "additionalProperties": False,
        },
    )
    async def research_page_design_tool(args):  # type: ignore[no-untyped-def]
        return await _research_handler(args)

    @tool(
        "get_reference_design_system",
        (
            "The DESIGN.md for one real site, extracted from its live DOM: "
            "actual fonts, frequency-ranked palette with the role each colour "
            "plays, type ramp, spacing scale, CSS variables, container width. "
            "Args: `slug` (required — an exemplar slug from a "
            "`research_page_design` result). Use it on the reference you locked "
            "to take real values — type ramp, radius, where the accent is "
            "actually spent — keeping every colour in the role it plays there."
        ),
        {
            "type": "object",
            "properties": {
                "slug": {
                    "type": "string",
                    "minLength": 1,
                    "description": "An exemplar slug returned by research_page_design.",
                },
            },
            "required": ["slug"],
            "additionalProperties": False,
        },
    )
    async def get_reference_design_system_tool(args):  # type: ignore[no-untyped-def]
        return await _design_system_handler(args)

    @tool(
        "view_reference_screenshot",
        (
            "LOOK at a real site: returns its captured screenshot as images you can "
            "see. Args: `slug` (required — an exemplar slug from "
            "`research_page_design`), optional `view`: `full` (whole page, default), "
            "`hero` (the fold only), `mobile` (whole page at phone width). Text "
            "descriptions miss what matters most, so open the 3-5 strongest "
            "references before you decide the look: the hero composition, whether "
            "the product is shown, how light or dark the page is, where colour is "
            "spent. Long pages come back as several images, top first."
        ),
        {
            "type": "object",
            "properties": {
                "slug": {
                    "type": "string",
                    "minLength": 1,
                    "description": "An exemplar slug returned by research_page_design.",
                },
                "view": {
                    "type": "string",
                    "enum": ["full", "hero", "mobile"],
                    "description": "Which capture to return (default full).",
                },
            },
            "required": ["slug"],
            "additionalProperties": False,
        },
    )
    async def view_reference_screenshot_tool(args):  # type: ignore[no-untyped-def]
        return await _screenshot_handler(args)

    server = create_sdk_mcp_server(
        name=SERVER_NAME,
        version="1.0.0",
        tools=[
            research_page_design_tool,
            get_reference_design_system_tool,
            view_reference_screenshot_tool,
        ],
    )
    return SERVER_NAME, server


__all__ = [
    "GET_REFERENCE_DESIGN_SYSTEM_TOOL_ID",
    "INSPO_TOOL_IDS",
    "RESEARCH_PAGE_DESIGN_TOOL_ID",
    "SERVER_NAME",
    "VIEW_REFERENCE_SCREENSHOT_TOOL_ID",
    "build_inspo_server",
]
