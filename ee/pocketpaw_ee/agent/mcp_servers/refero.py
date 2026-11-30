# refero.py — in-process MCP server exposing Refero design research (curated
# visual styles + real product screens) to the claude_agent_sdk cloud chat
# backend.
#
# WHY IN-PROCESS: the site-authoring skills run on the claude_agent_sdk backend,
# which only sees IN-PROCESS MCP servers; a plain BaseTool is invisible to it,
# the same reason stock_images.py / site_media.py / sites_create.py exist. The
# method for using these tools (search several angles, open the pictures, lock
# one direction, keep a decision ledger) lives in the bundled `sites-references`
# skill; this file is the data half.
#
# WHY IT EARNS ITS PLACE: a prohibition list bounds how bad output gets; a
# reference sets what good looks like. A Refero style carries colour ROLES, a
# type scale, spacing, elevation and explicit do/don't rules taken from a page
# that shipped. ``view_reference`` returns the screenshot of a screen (by uuid)
# or a style preview (by ``preview_url``) as IMAGE blocks, tiled through
# ``pocketpaw.tools.builtin.reference_images`` so every section stays legible:
# opening the picture, not reading the description, is what changes the result.
#
# What this file does: clones the stock_images.py shape — one
# ``create_sdk_mcp_server`` with an SDK import-guard, ``SERVER_NAME`` /
# ``*_TOOL_ID`` allowlist constants and the ``_error_response`` /
# ``_success_response`` helpers. Like stock images this is a PURE READ: it
# searches and returns references, needs no workspace/user identity, persists
# nothing and binds no session. Every tool wraps the OSS-core
# ``pocketpaw.tools.builtin.refero`` helpers, so this backend and the BaseTool
# surface share ONE code path.
#
# DEGRADATION: unconfigured (no token) returns an empty result set, never an
# error — Refero needs a paid plan, so that is the common case, and a site build
# must proceed WITHOUT design research rather than fail. The tool descriptions
# say so explicitly, because an agent told "search returned nothing" will
# otherwise retry or invent a citation.
#
# USER-VISIBLE MEDIA: ``search_styles`` / ``search_screens`` and the
# ``preview_url`` path of ``view_reference`` append a ``__paw_media`` block
# (``pocketpaw.agents.tool_media``) naming the images, so the chat shows the
# user what the agent is looking at. The backend strips it before the model
# reads the result. A ``screen_id`` view has no public image URL and adds none.
#
# PROPOSE: ``propose_styles`` is the one tool here that is not a read. On a NEW
# site the agent researches, then shows the user its 3-4 recommended styles; the
# handler only validates (``style_proposal_payload``) and acks "end your turn".
# run_core turns the CALL into a ``style_proposal`` stream frame and stores it on
# the reply Message (``style_proposal``), exactly like ``ask.py``'s ``ask_user``.
# ``PROPOSE_STYLES_SCHEMA`` is the one input contract: the SDK validates calls
# against it and the payload checks it first, so a grid never shows for a call
# the SDK refused. Only styles whose preview this run opened with
# ``view_reference`` (recorded per run, canonical URL) can be proposed; fewer
# than two opened is an error naming the rest. An accepted call marks the run
# (``mark_styles_proposed``) and the sites create tools refuse for the rest of
# it. Without a Refero token it refuses, and only a /sites create can reach it
# (``resolve_profile`` denies it everywhere else).
#
# EE→OSS boundary: imports the helpers from src/pocketpaw (allowed — EE depends
# on OSS core), and the surface service loads REFERO_TOOL_IDS as a plain
# frozenset[str] inside a try/except.
"""Agent-side MCP surface for Refero design research (styles + screens)."""

from __future__ import annotations

import json
import logging
import unicodedata
from typing import Any

from pocketpaw.agents.tool_media import with_media

logger = logging.getLogger(__name__)

SERVER_NAME = "pocketpaw_refero"
# Claude Code namespaces in-process MCP tools as ``mcp__<server>__<tool>``.
SEARCH_STYLES_TOOL_ID = f"mcp__{SERVER_NAME}__search_styles"
GET_STYLE_TOOL_ID = f"mcp__{SERVER_NAME}__get_style"
SEARCH_SCREENS_TOOL_ID = f"mcp__{SERVER_NAME}__search_screens"
VIEW_REFERENCE_TOOL_ID = f"mcp__{SERVER_NAME}__view_reference"
PROPOSE_STYLES_TOOL_ID = f"mcp__{SERVER_NAME}__propose_styles"

REFERO_TOOL_IDS = (
    SEARCH_STYLES_TOOL_ID,
    GET_STYLE_TOOL_ID,
    SEARCH_SCREENS_TOOL_ID,
    VIEW_REFERENCE_TOOL_ID,
    PROPOSE_STYLES_TOOL_ID,
)

# Every name a backend reports for a ``propose_styles`` call: the SDK id, and
# pydantic_ai's bridged ``<server>_<tool>`` (``tool_bridge`` PrefixedToolset).
# run_core matches on this set so both backends emit the same frame.
PROPOSE_STYLES_TOOL_NAMES = frozenset({PROPOSE_STYLES_TOOL_ID, f"{SERVER_NAME}_propose_styles"})

# Bounds on a proposal: enough for a real choice, few enough to compare at a
# glance. The user may pick up to ``MAX_PICK`` to blend (``SurfaceMeta.style_ids``
# carries the same cap).
_MIN_PROPOSED = 2
_MAX_PROPOSED = 4
MAX_PICK = 3
_MAX_TITLE = 80
_MAX_WHY = 200
_MAX_MESSAGE = 300

# The ONE input contract for ``propose_styles``. The SDK validates every call
# against this schema before the handler runs (``jsonschema.validate`` in
# ``create_sdk_mcp_server``), and ``style_proposal_payload`` checks the same
# dict with ``_schema_errors`` first, so a call the SDK refuses can never put a
# grid on screen (run_core emits the frame from the payload, not the result).
PROPOSE_STYLES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "styles": {
            "type": "array",
            "minItems": _MIN_PROPOSED,
            "maxItems": _MAX_PROPOSED,
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "Style uuid from search_styles."},
                    "title": {"type": "string", "maxLength": _MAX_TITLE},
                    "preview_url": {
                        "type": "string",
                        "description": "The style's preview_url from search_styles.",
                    },
                    "why": {
                        "type": "string",
                        "maxLength": _MAX_WHY,
                        "description": "One line on why it fits this business.",
                    },
                },
                "required": ["id", "title", "preview_url", "why"],
            },
        },
        "message": {"type": "string", "maxLength": _MAX_MESSAGE},
    },
    "required": ["styles"],
    "additionalProperties": False,
}

_JSON_TYPES: dict[str, type | tuple[type, ...]] = {
    "object": dict,
    "array": list,
    "string": str,
}


def _schema_errors(value: Any, schema: dict[str, Any]) -> bool:
    """True when ``value`` breaks ``schema``. Covers exactly the keywords
    ``PROPOSE_STYLES_SCHEMA`` uses (type, properties, required,
    additionalProperties false, items, min/maxItems, maxLength), with JSON
    Schema's meaning, so it agrees with the SDK's ``jsonschema.validate``."""
    expected = schema.get("type")
    if expected is not None and not isinstance(value, _JSON_TYPES[expected]):
        return True
    if isinstance(value, str) and len(value) > schema.get("maxLength", len(value)):
        return True
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            return True
        items = schema.get("items")
        if items is not None and any(_schema_errors(v, items) for v in value):
            return True
    if isinstance(value, dict):
        props = schema.get("properties", {})
        if any(key not in value for key in schema.get("required", ())):
            return True
        if schema.get("additionalProperties") is False and set(value) - set(props):
            return True
        if any(_schema_errors(value[k], sub) for k, sub in props.items() if k in value):
            return True
    return False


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


async def _run(fn: Any, *args: Any) -> Any:
    """Run the (synchronous, network-bound) Refero call off the event loop so the
    httpx exchange does not block the chat turn."""
    import asyncio

    return await asyncio.to_thread(fn, *args)


async def _search_styles_handler(args: dict) -> dict:
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        return _error_response("search_styles requires a non-empty `query`.")
    limit = args.get("limit")
    if not isinstance(limit, int):
        limit = 6

    try:
        from pocketpaw.tools.builtin.refero import search_styles

        results = await _run(search_styles, query.strip(), limit)
    except Exception as exc:  # noqa: BLE001
        logger.warning("refero: style search failed", exc_info=True)
        return _error_response(f"design style search failed: {exc}")

    media = [
        {
            "url": r.get("preview_url"),
            "kind": "reference",
            "source": "refero",
            "title": r.get("title"),
            "page_url": r.get("url"),
        }
        for r in results
        if isinstance(r, dict)
    ]
    return with_media(
        _success_response({"ok": True, "count": len(results), "results": results}), media
    )


async def _get_style_handler(args: dict) -> dict:
    style_id = args.get("style_id")
    if not isinstance(style_id, str) or not style_id.strip():
        return _error_response("get_style requires a `style_id` uuid from search_styles.")

    try:
        from pocketpaw.tools.builtin.refero import get_style

        style = await _run(get_style, style_id.strip())
    except Exception as exc:  # noqa: BLE001
        logger.warning("refero: style fetch failed", exc_info=True)
        return _error_response(f"design style fetch failed: {exc}")

    return _success_response({"ok": bool(style), "style": style})


async def _search_screens_handler(args: dict) -> dict:
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        return _error_response("search_screens requires a non-empty `query`.")
    limit = args.get("limit")
    if not isinstance(limit, int):
        limit = 6

    try:
        from pocketpaw.tools.builtin.refero import search_screens

        results = await _run(search_screens, query.strip(), "web", limit)
    except Exception as exc:  # noqa: BLE001
        logger.warning("refero: screen search failed", exc_info=True)
        return _error_response(f"design screen search failed: {exc}")

    media = [
        {
            "url": r.get("thumbnail_url"),
            "kind": "reference",
            "source": "refero",
            "title": r.get("source"),
            "page_url": r.get("page_url"),
        }
        for r in results
        if isinstance(r, dict)
    ]
    return with_media(
        _success_response({"ok": True, "count": len(results), "results": results}), media
    )


async def _view_reference_handler(args: dict) -> dict:
    """Screen uuid -> Refero's own screenshot; style ``preview_url`` -> a fetch from
    Refero's image host. Either way the answer is image blocks plus one line of text
    saying what they show."""
    from pocketpaw.tools.builtin import reference_images
    from pocketpaw.tools.builtin.refero import IMAGE_HOSTS, get_screen_image

    screen_id = args.get("screen_id")
    preview_url = args.get("preview_url")
    media: list[dict[str, Any]] = []
    try:
        if isinstance(screen_id, str) and screen_id.strip():
            data = await _run(get_screen_image, screen_id.strip(), "full")
            if not data:
                return _error_response(
                    "no screenshot came back for that screen — it may not exist, or Refero "
                    "is unavailable. Carry on from the text you already have."
                )
            label = f"screen {screen_id.strip()}"
        elif isinstance(preview_url, str) and preview_url.strip():
            data = await reference_images.fetch_image(preview_url.strip(), IMAGE_HOSTS)
            label = "style preview"
            media = [{"url": preview_url.strip(), "kind": "reference", "source": "refero"}]
            _record_viewed(preview_url)
        else:
            return _error_response(
                "view_reference needs a `screen_id` (from search_screens) or a "
                "`preview_url` (from search_styles)."
            )
        tiles = reference_images.to_tiles(data)
    except reference_images.ReferenceImageError as exc:
        return _error_response(str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("refero: view_reference failed", exc_info=True)
        return _error_response(f"could not load the reference image: {exc}")

    note = (
        f"{label}: {len(tiles)} image(s), top of the page first. Read the composition "
        "(what carries the fold, where the product visual sits, how much colour is "
        "spent and where), not the copy."
    )
    return with_media(
        {"content": [*reference_images.image_blocks(tiles), {"type": "text", "text": note}]},
        media,
    )


def _clip(value: Any, cap: int) -> str:
    """``value`` with whitespace collapsed, Unicode control and format characters
    (Cc, Cf: bidi overrides, zero-width marks, C0/C1 controls) removed, and cut
    to ``cap`` chars; "" if not text. The result is shown verbatim in the grid."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf"))
    return " ".join(text.split())[:cap].strip()


def _record_viewed(preview_url: str) -> None:
    """Mark a style preview as SEEN in this run (its canonical URL), after the
    image actually loaded. ``propose_styles`` only offers styles seen this way."""
    from pocketpaw.tools.builtin.reference_images import clean_https_url
    from pocketpaw.tools.builtin.refero import IMAGE_HOSTS

    canonical = clean_https_url(preview_url.strip(), IMAGE_HOSTS)
    if canonical is None:
        return
    try:
        from pocketpaw_ee.cloud.chat.agent_service import record_viewed_preview

        record_viewed_preview(canonical)
    except Exception:  # noqa: BLE001 - a view must never fail on bookkeeping
        logger.debug("refero: could not record a viewed preview", exc_info=True)


def _viewed_previews() -> frozenset[str]:
    try:
        from pocketpaw_ee.cloud.chat.agent_service import viewed_previews

        return viewed_previews()
    except Exception:  # noqa: BLE001 - no run context reads as "nothing viewed"
        return frozenset()


def _proposal(args: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """``(payload or None, titles of usable styles whose preview this run never
    opened)``. The body of ``style_proposal_payload``; the handler also uses the
    second half to tell the agent which styles to open."""
    if _schema_errors(args, PROPOSE_STYLES_SCHEMA):
        return None, []
    from pocketpaw.tools.builtin.reference_images import clean_https_url
    from pocketpaw.tools.builtin.refero import IMAGE_HOSTS
    from pocketpaw_ee.cloud.surface.dto import normalize_style_id

    viewed = _viewed_previews()
    styles: list[dict[str, str]] = []
    unviewed: list[str] = []
    seen: set[str] = set()
    for item in args["styles"]:
        if not isinstance(item, dict):
            continue
        style_id = normalize_style_id(item.get("id"))
        title = _clip(item.get("title"), _MAX_TITLE)
        preview_url = clean_https_url(item.get("preview_url"), IMAGE_HOSTS)
        if style_id is None or style_id in seen or not title or preview_url is None:
            continue
        seen.add(style_id)
        if preview_url not in viewed:
            unviewed.append(title)
            continue
        styles.append(
            {
                "id": style_id,
                "title": title,
                "preview_url": preview_url,
                "why": _clip(item.get("why"), _MAX_WHY),
            }
        )
        if len(styles) == _MAX_PROPOSED:
            break
    if len(styles) < _MIN_PROPOSED:
        return None, unviewed
    payload: dict[str, Any] = {"styles": styles, "max_pick": MAX_PICK}
    message = _clip(args.get("message"), _MAX_MESSAGE)
    if message:
        payload = {"message": message, **payload}
    return payload, unviewed


def style_proposal_payload(args: Any) -> dict[str, Any] | None:
    """The ``{message?, styles, max_pick}`` a ``propose_styles`` call renders, or
    ``None`` when the call is unusable. The single validation rule: the handler
    acks exactly this and run_core emits it as the ``style_proposal`` frame.

    The call must first satisfy ``PROPOSE_STYLES_SCHEMA`` (what the SDK checks
    before the handler), else ``None``. Then each style needs a UUID ``id``, a
    title left after ``_clip`` and a ``preview_url`` that passes
    ``clean_https_url`` against Refero's ``IMAGE_HOSTS`` and that this run
    opened with ``view_reference`` (the run's ``viewed_previews``). Items that
    fail are dropped, repeated ids collapse, and fewer than 2 left is ``None``.
    """
    return _proposal(args)[0]


async def _propose_styles_handler(args: dict) -> dict:
    """Ack a style proposal. The grid itself is rendered by run_core from the tool
    CALL (``style_proposal`` frame); this only validates and tells the agent to
    stop. Refuses without a Refero token; when fewer than two usable styles
    were opened with ``view_reference`` this run, with an error naming the
    unopened ones; otherwise, when fewer than two are usable at all, with an error
    that says to build without proposing."""
    from pocketpaw.tools.builtin.refero import is_configured

    if not is_configured():
        return _error_response(
            "Refero is not configured on this deploy, so there is nothing to propose. "
            "Do not propose styles: choose the direction yourself and build."
        )
    payload, unviewed = _proposal(args)
    if payload is None and unviewed:
        return _error_response(
            "You have not looked at these styles in this turn: "
            + ", ".join(unviewed)
            + ". Open each with view_reference first, then propose again."
        )
    if payload is None:
        return _error_response(
            f"propose_styles needs {_MIN_PROPOSED}-{_MAX_PROPOSED} styles, each with a "
            "uuid `id` from search_styles, a `title` and its Refero `preview_url`. "
            "Fewer than two were usable: do not propose; choose the direction "
            "yourself and build."
        )
    # The server-side stop: the sites create tools refuse for the rest of this run.
    try:
        from pocketpaw_ee.cloud.chat.agent_service import mark_styles_proposed

        mark_styles_proposed()
    except Exception:  # noqa: BLE001 - run_core marks it too, from the frame
        logger.debug("refero: could not mark the run as proposed", exc_info=True)
    return _success_response(
        {
            "ok": True,
            "shown": True,
            **payload,
            "note": (
                "Shown to the user. END your turn now and wait for their pick. Do not "
                "start a template, create a site or write any file before it arrives."
            ),
        }
    )


def build_refero_server() -> tuple[str, Any] | None:
    """Build the in-process SDK MCP server for design research, or ``None`` if
    the Claude Agent SDK isn't installed. Matches the ``(name, server)`` / ``None``
    shape of ``build_stock_server`` so the backend's MCP registration loop treats
    it identically."""
    try:
        from claude_agent_sdk import create_sdk_mcp_server, tool
    except ImportError:
        logger.debug("claude_agent_sdk not installed; pocketpaw_refero MCP disabled")
        return None

    @tool(
        "search_styles",
        (
            "Research REAL design systems from shipped websites BEFORE choosing a "
            "visual direction for a page. Returns curated styles — typography, colour "
            "ROLES, spacing, surfaces, imagery guidance and explicit do/don't rules — "
            "extracted from pages that actually shipped. Args: `query` (required — an "
            "aesthetic, industry, audience or named product, e.g. 'editorial "
            "monochrome SaaS landing page', 'premium fintech restrained typography', "
            "'Linear dark developer tool'), optional `limit` (default 6). Returns "
            "{ok, count, results:[{uuid, title, url, preview_url, description}]}. "
            "Search SEVERAL angles before committing, then expand the strongest with "
            "`get_style`. Do not copy one source wholesale and do not average several "
            "into a safe middle — pick one direction and borrow only narrow details "
            "from the rest. An empty `results` means Refero is not configured or "
            "nothing matched: proceed on your own design judgement, do NOT retry and "
            "do NOT claim a reference you did not receive."
        ),
        {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "description": "Aesthetic, industry, audience, or named product.",
                },
                "limit": {
                    "type": "integer",
                    "description": "How many styles to return (default 6).",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    )
    async def search_styles_tool(args):  # type: ignore[no-untyped-def]
        return await _search_styles_handler(args)

    @tool(
        "get_style",
        (
            "Expand ONE style uuid from `search_styles` into its full design system: "
            "north-star thesis, colours WITH THEIR ROLES, type scale, spacing, radius "
            "and elevation, component treatments, imagery guidance, and do/don't "
            "rules. Args: `style_id` (required — a uuid from search_styles). This is "
            "the call that actually gives you something to build from; a search result "
            "alone is just a description. PRESERVE ROLES: if a colour is marked "
            "CTA-only or a face is marked display-only, use it only there or omit it. "
            "If the style depends on photography or illustration, honour that media "
            "role with real or generated assets, or an intentional placeholder — do "
            "not fake it with a decorative box."
        ),
        {
            "type": "object",
            "properties": {
                "style_id": {
                    "type": "string",
                    "minLength": 1,
                    "description": "A style uuid returned by search_styles.",
                }
            },
            "required": ["style_id"],
            "additionalProperties": False,
        },
    )
    async def get_style_tool(args):  # type: ignore[no-untyped-def]
        return await _get_style_handler(args)

    @tool(
        "search_screens",
        (
            "Research REAL product screens for CONCRETE interface decisions — page "
            "structure, content hierarchy, states, and which components a shipped "
            "product actually used. Args: `query` (required — describe what is ON the "
            "screen: 'pricing page annual monthly toggle', 'feature comparison table', "
            "'testimonial wall', 'dashboard empty state'), optional `limit` (default "
            "6). Returns {ok, count, results:[{uuid, source, page_url, thumbnail_url, "
            "page_types, ux_patterns, ui_elements, description}]}. Use AFTER "
            "`search_styles`: styles set the visual language, screens settle the "
            "structure. Web only, which is what a Paw Site is. An empty `results` "
            "means Refero is not configured or nothing matched — proceed without it."
        ),
        {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "description": "What is on the screen — page type, component, or state.",
                },
                "limit": {
                    "type": "integer",
                    "description": "How many screens to return (default 6).",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    )
    async def search_screens_tool(args):  # type: ignore[no-untyped-def]
        return await _search_screens_handler(args)

    @tool(
        "view_reference",
        (
            "LOOK at a reference: returns the actual screenshot as images you can see. "
            "Pass `screen_id` (a uuid from `search_screens`) for the full captured page, "
            "or `preview_url` (from a `search_styles` result) for a style's preview. "
            "Text descriptions miss what matters most, so open the 3-5 strongest "
            "references before you decide the look: the hero composition, whether the "
            "product is shown, how light or dark the page is, where colour is spent. "
            "Long pages come back as several images, top first."
        ),
        {
            "type": "object",
            "properties": {
                "screen_id": {
                    "type": "string",
                    "description": "A screen uuid returned by search_screens.",
                },
                "preview_url": {
                    "type": "string",
                    "description": "A preview_url returned by search_styles.",
                },
            },
            "additionalProperties": False,
        },
    )
    async def view_reference_tool(args):  # type: ignore[no-untyped-def]
        return await _view_reference_handler(args)

    @tool(
        "propose_styles",
        (
            "Show the user the 3-4 Refero styles you recommend for a NEW site, as a "
            "picture grid they pick from (up to 3, blended), instead of choosing the "
            "look for them. Call it AFTER researching with `search_styles` (and "
            "opening the strongest with `view_reference`), BEFORE starting a "
            "template, creating anything or writing any file. Args: `styles` "
            "(required, 2-4 items: `id` = the style's uuid from search_styles, "
            "`title`, `preview_url` = its preview_url from search_styles, `why` = "
            "one line on why it fits this business) and optional `message` (one "
            "short line above the grid). After calling it, END your turn: the "
            "user's pick comes back as the next message. An error means build "
            "without proposing."
        ),
        PROPOSE_STYLES_SCHEMA,
    )
    async def propose_styles_tool(args):  # type: ignore[no-untyped-def]
        return await _propose_styles_handler(args)

    server = create_sdk_mcp_server(
        name=SERVER_NAME,
        version="1.0.0",
        tools=[
            search_styles_tool,
            get_style_tool,
            search_screens_tool,
            view_reference_tool,
            propose_styles_tool,
        ],
    )
    return SERVER_NAME, server


__all__ = [
    "GET_STYLE_TOOL_ID",
    "MAX_PICK",
    "PROPOSE_STYLES_SCHEMA",
    "PROPOSE_STYLES_TOOL_ID",
    "PROPOSE_STYLES_TOOL_NAMES",
    "REFERO_TOOL_IDS",
    "SEARCH_SCREENS_TOOL_ID",
    "SEARCH_STYLES_TOOL_ID",
    "VIEW_REFERENCE_TOOL_ID",
    "SERVER_NAME",
    "build_refero_server",
    "style_proposal_payload",
]
