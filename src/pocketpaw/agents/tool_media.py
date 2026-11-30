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
# TRUST: only tools in ``MEDIA_TOOL_IDS`` are read at all, so a web page or file
# carrying a well-formed tag is ignored. ``sanitize_media`` is the allow-list:
# https URLs on the reference image hosts, or a backend-relative
# ``/api/v1/media/<name>``; enumerated ``kind``/``source``/``viewport``; capped
# strings; at most ``MAX_MEDIA`` items. URLs only, never image bytes.
"""Side-channel media on tool results: build, extract, and allow-list."""

from __future__ import annotations

import json
import re
from typing import Any

MEDIA_KEY = "__paw_media"
MAX_MEDIA = 12
_MAX_TEXT = 200
_MAX_URL = 2048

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


def _url_allowed(url: str) -> bool:
    from pocketpaw.tools.builtin.reference_images import host_allowed

    if _MEDIA_PATH_RE.fullmatch(url):
        return ".." not in url
    return host_allowed(url, _image_hosts())


def _short(value: Any) -> str:
    return value.strip()[:_MAX_TEXT] if isinstance(value, str) else ""


def sanitize_media(items: Any) -> list[dict[str, str]]:
    """The allow-listed, normalized subset of ``items`` (at most ``MAX_MEDIA``)."""
    if not isinstance(items, list):
        return []
    out: list[dict[str, str]] = []
    for item in items:
        if len(out) >= MAX_MEDIA:
            break
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or len(url) > _MAX_URL or not _url_allowed(url):
            continue
        kind, source = item.get("kind"), item.get("source")
        if kind not in _KINDS or source not in _SOURCES:
            continue
        clean = {"url": url, "kind": kind, "source": source}
        if title := _short(item.get("title")):
            clean["title"] = title
        page_url = item.get("page_url")
        if (
            isinstance(page_url, str)
            and page_url.startswith("https://")
            and len(page_url) <= _MAX_URL
        ):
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


def _split_text(text: str) -> tuple[str, list[Any]]:
    """Remove every tag object from a string; return what is left and the items."""
    found: list[Any] = []
    decoder = json.JSONDecoder()
    start = text.find(_TAG_START)
    while start != -1:
        try:
            obj, end = decoder.raw_decode(text, start)
        except ValueError:
            start = text.find(_TAG_START, start + 1)
            continue
        if isinstance(obj, dict) and isinstance(obj.get(MEDIA_KEY), list):
            found.extend(obj[MEDIA_KEY])
            head, tail = text[:start].rstrip(), text[end:].lstrip()
            text = f"{head}\n{tail}" if head and tail else head or tail
            start = text.find(_TAG_START, len(head))
        else:
            start = text.find(_TAG_START, end)
    return text, found


def _block_text(block: Any) -> str | None:
    if isinstance(block, dict):
        text = block.get("text")
        return text if block.get("type", "text") == "text" and isinstance(text, str) else None
    text = getattr(block, "text", None)
    return text if isinstance(text, str) else None


def _split_blocks(blocks: list[Any]) -> tuple[list[Any], list[Any]]:
    kept: list[Any] = []
    found: list[Any] = []
    for block in blocks:
        text = _block_text(block)
        if text is None or _TAG_START not in text:
            kept.append(block)
            continue
        rest, items = _split_text(text)
        found.extend(items)
        if not items:
            kept.append(block)
        elif rest.strip():
            kept.append(
                {**block, "text": rest}
                if isinstance(block, dict)
                else {"type": "text", "text": rest}
            )
    return kept, found


def split_media(content: Any) -> tuple[Any, list[dict[str, str]]]:
    """``(content without the tag, sanitized media)`` for any tool-result shape:
    a string, a list of blocks, or an MCP ``{"content": [...]}`` envelope. Content
    with no tag comes back unchanged (the same object)."""
    if isinstance(content, str):
        if _TAG_START not in content:
            return content, []
        rest, items = _split_text(content)
        return rest, sanitize_media(items)
    if isinstance(content, list):
        kept, items = _split_blocks(content)
        if not items:
            return content, []
        return kept, sanitize_media(items)
    if isinstance(content, dict) and isinstance(content.get("content"), (list, str)):
        inner, media = split_media(content["content"])
        if not media:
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
