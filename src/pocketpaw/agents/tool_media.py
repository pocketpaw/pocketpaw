# tool_media.py — images a tool result carries for the USER, beside what the model sees.
#
# Refero/Inspo references and preview_site screenshots reach the model as MCP
# image blocks; the chat user saw only a text step row. A producing tool now
# appends one extra text block, ``{"__paw_media": [...]}`` (``media_block``), and
# the claude_sdk backend lifts it into ``AgentEvent(type="tool_result",
# metadata={"media": [...]})``. run_core forwards that list on the SSE
# ``tool_result`` frame and the step recorder persists it, outside the output cap.
#
# THE MODEL NEVER READS THE TAG. The SDK forwards only ``content`` to the CLI, so
# the tag would land in the model's context; a PostToolUse hook on exactly
# ``MEDIA_TOOL_IDS`` takes it out (``updatedMCPToolOutput``) and parks the list by
# ``tool_use_id`` for the result event. If the hook never runs, the event path
# still strips the tag from the text it emits (``split_media``), so the UI is
# right either way; only the model would see the line.
#
# TRUST: only tools in ``MEDIA_TOOL_IDS`` are read at all, and only a tag that is
# the WHOLE text of the LAST block (what ``with_media`` appends), never a substring,
# because tool text can echo model-supplied arguments. ``sanitize_media`` is the
# allow-list: strict https URLs on the reference image hosts, or a backend-relative
# ``/api/v1/media/<name>``, re-serialized from their parsed parts; ``page_url``
# under the same strict rules; enumerated ``kind``/``source``/``viewport``; capped
# strings; at most ``MAX_MEDIA`` items. URLs only, never image bytes.
"""Side-channel media on tool results: build, extract, and allow-list."""

from __future__ import annotations

import json
import re
from typing import Any

MEDIA_KEY = "__paw_media"
MAX_MEDIA = 12
_MAX_TEXT = 200

# The in-process MCP tools that emit media. Plain names, so the CLI reads the
# joined matcher as an exact-name list. EE tests pin these against the servers'
# own ``*_TOOL_ID`` constants.
MEDIA_TOOL_IDS: tuple[str, ...] = (
    "mcp__pocketpaw_refero__search_styles",
    "mcp__pocketpaw_refero__search_screens",
    "mcp__pocketpaw_refero__view_reference",
    "mcp__pocketpaw_inspo__view_reference_screenshot",
    "mcp__pocketpaw_sites_manager__preview_site",
)

_KINDS = frozenset({"reference", "screenshot"})
_SOURCES = frozenset({"refero", "inspo", "preview"})
_VIEWPORTS = frozenset({"desktop", "tablet", "mobile"})
# Same shape ``cloud/media/router.serve_media`` accepts: one flat file name.
_MEDIA_PATH_RE = re.compile(r"/api/v1/media/[A-Za-z0-9][A-Za-z0-9._-]{0,200}\Z")
_TAG_START = '{"' + MEDIA_KEY + '"'


def _image_hosts() -> tuple[str, ...]:
    from pocketpaw.tools.builtin.inspo import IMAGE_HOSTS as inspo_hosts
    from pocketpaw.tools.builtin.refero import IMAGE_HOSTS as refero_hosts

    return (*refero_hosts, *inspo_hosts)


def _clean_url(url: Any) -> str | None:
    """The image URL re-serialized from its parsed parts, or None when it is not
    allowed: a ``/api/v1/media/<name>`` path, or a strict https URL on an image host
    (``reference_images.clean_https_url``: no backslash, userinfo, port, whitespace
    or control characters)."""
    from pocketpaw.tools.builtin.reference_images import clean_https_url

    if not isinstance(url, str):
        return None
    if _MEDIA_PATH_RE.fullmatch(url) and ".." not in url:
        return url
    return clean_https_url(url, _image_hosts())


def _short(value: Any) -> str:
    return value.strip()[:_MAX_TEXT] if isinstance(value, str) else ""


def sanitize_media(items: Any) -> list[dict[str, str]]:
    """The allow-listed, normalized subset of ``items`` (at most ``MAX_MEDIA``)."""
    from pocketpaw.tools.builtin.reference_images import clean_https_url

    if not isinstance(items, list):
        return []
    out: list[dict[str, str]] = []
    for item in items:
        if len(out) >= MAX_MEDIA:
            break
        if not isinstance(item, dict):
            continue
        url = _clean_url(item.get("url"))
        if url is None:
            continue
        kind, source = item.get("kind"), item.get("source")
        if kind not in _KINDS or source not in _SOURCES:
            continue
        clean = {"url": url, "kind": kind, "source": source}
        if title := _short(item.get("title")):
            clean["title"] = title
        # Any https host (it is the referenced site), under the same strict rules.
        if page_url := clean_https_url(item.get("page_url")):
            clean["page_url"] = page_url
        if kind == "screenshot" and item.get("viewport") in _VIEWPORTS:
            clean["viewport"] = item["viewport"]
        out.append(clean)
    return out


def media_block(items: list[dict[str, Any]]) -> dict[str, str] | None:
    """The tagged text block a producer appends to its MCP ``content``, or None
    when nothing survives the allow-list (so a tool never emits an empty tag)."""
    clean = sanitize_media(items)
    if not clean:
        return None
    return {"type": "text", "text": json.dumps({MEDIA_KEY: clean}, separators=(",", ":"))}


def with_media(response: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
    """``response`` (an MCP result dict) with the media block appended, if any."""
    block = media_block(items)
    if block is None:
        return response
    return {**response, "content": [*response.get("content", []), block]}


def _tag_items(text: Any) -> list[Any] | None:
    """The items when ``text`` is, in its entirety, a media tag (what ``media_block``
    emits); None otherwise. Never a substring: tool text can echo model-supplied
    arguments, and a tag planted inside them must not be read."""
    if not isinstance(text, str):
        return None
    body = text.strip()
    if not body.startswith(_TAG_START) or not body.endswith("}"):
        return None
    try:
        obj = json.loads(body)
    except ValueError:
        return None
    if isinstance(obj, dict) and set(obj) == {MEDIA_KEY} and isinstance(obj[MEDIA_KEY], list):
        return obj[MEDIA_KEY]
    return None


def _block_text(block: Any) -> str | None:
    if isinstance(block, dict):
        text = block.get("text")
        return text if block.get("type", "text") == "text" and isinstance(text, str) else None
    text = getattr(block, "text", None)
    return text if isinstance(text, str) else None


def split_media(content: Any) -> tuple[Any, list[dict[str, str]]]:
    """``(content without the tag, sanitized media)`` for a tool result: a list of
    blocks, an MCP ``{"content": [...]}`` envelope, or a string.

    The tag is read ONLY as the whole text of the LAST block (or the whole string),
    exactly what ``with_media`` appends. Content with no tag comes back unchanged
    (the same object), and so does an error envelope."""
    if isinstance(content, str):
        items = _tag_items(content)
        return (content, []) if items is None else ("", sanitize_media(items))
    if isinstance(content, list):
        items = _tag_items(_block_text(content[-1])) if content else None
        if items is None:
            return content, []
        return content[:-1], sanitize_media(items)
    if (
        isinstance(content, dict)
        and not content.get("is_error")
        and not content.get("isError")
        and isinstance(content.get("content"), (list, str))
    ):
        inner, media = split_media(content["content"])
        if inner is content["content"]:
            return content, []
        return {**content, "content": inner}, media
    return content, []


__all__ = [
    "MAX_MEDIA",
    "MEDIA_KEY",
    "MEDIA_TOOL_IDS",
    "media_block",
    "sanitize_media",
    "split_media",
    "with_media",
]
