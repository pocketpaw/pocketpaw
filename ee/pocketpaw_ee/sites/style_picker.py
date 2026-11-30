# ee/pocketpaw_ee/sites/style_picker.py — Refero styles for the /sites create picker.
#
# Before a NEW site is built, the create rail shows a grid of Refero styles found
# by searching with the user's description; the ids they pick ride the surface
# meta (``SurfaceMeta.style_ids``) and the create preamble tells the agent to
# fetch and blend them. This module is the search behind
# ``GET /api/v1/sites/styles``: one call to ``tools.builtin.refero.search_styles``
# off the event loop, reshaped to the wire contract.
#
# Invariants:
#   * Never raises for an upstream failure. No token -> ``configured=False``; a
#     Refero error or empty answer -> ``styles=[]`` with a logged warning, so the
#     client skips the picker and the create send goes out as before.
#   * ``preview_url`` passes ``reference_images.clean_https_url`` against
#     Refero's ``IMAGE_HOSTS`` (the same allow-list tool media uses). A style
#     whose preview fails it, or with no UUID id, is dropped: a tile is a picture
#     and an id the preamble can hand to ``get_style``. ``url`` must be plain
#     https or it is None.
#   * Refero search has no offset, so "show more" asks for ``offset + limit``
#     records and slices, never past ``MAX_TOTAL``.
#   * Design: docs/design/drafts/2026-11-30-sites-style-picker-tasks.md (workspace).

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

from pocketpaw.tools.builtin import refero
from pocketpaw.tools.builtin.reference_images import clean_https_url
from pocketpaw_ee.cloud.surface.dto import normalize_style_id

logger = logging.getLogger(__name__)

#: The furthest "show more" can page: offset + limit never exceeds this.
MAX_TOTAL = 24
_MAX_TITLE = 120
_MAX_DESCRIPTION = 300


@dataclass(frozen=True)
class PickerStyle:
    id: str
    title: str
    description: str
    preview_url: str
    url: str | None


@dataclass(frozen=True)
class PickerResult:
    configured: bool
    styles: list[PickerStyle] = field(default_factory=list)


def _text(value: Any, cap: int) -> str:
    return " ".join(value.split())[:cap] if isinstance(value, str) else ""


def _to_style(record: dict[str, Any]) -> PickerStyle | None:
    style_id = normalize_style_id(record.get("uuid"))
    preview_url = clean_https_url(record.get("preview_url"), refero.IMAGE_HOSTS)
    if style_id is None or preview_url is None:
        return None
    return PickerStyle(
        id=style_id,
        title=_text(record.get("title"), _MAX_TITLE) or "Untitled style",
        description=_text(record.get("description"), _MAX_DESCRIPTION),
        preview_url=preview_url,
        url=clean_https_url(record.get("url")),
    )


async def search_styles(query: str, *, limit: int, offset: int) -> PickerResult:
    """One page of styles for ``query`` (already validated by the route)."""
    if not refero.is_configured():
        return PickerResult(configured=False)
    want = min(offset + limit, MAX_TOTAL)
    if offset >= want:
        return PickerResult(configured=True)
    try:
        records = await asyncio.to_thread(refero.search_styles, query, want)
    except Exception:  # noqa: BLE001 - an upstream failure is an empty picker, never a 5xx
        logger.warning("sites style picker: Refero style search failed", exc_info=True)
        return PickerResult(configured=True)
    if not records:
        logger.warning("sites style picker: Refero returned no styles")
        return PickerResult(configured=True)
    styles: list[PickerStyle] = []
    seen: set[str] = set()
    for record in records[offset:want]:
        style = _to_style(record) if isinstance(record, dict) else None
        if style is not None and style.id not in seen:
            seen.add(style.id)
            styles.append(style)
    return PickerResult(configured=True, styles=styles)
