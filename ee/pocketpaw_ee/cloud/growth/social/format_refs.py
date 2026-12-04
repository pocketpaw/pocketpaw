# ee/pocketpaw_ee/cloud/growth/social/format_refs.py — format references: real brand UGC posts
# (TikTok / Instagram, from the UGC Formats library) stored per brand profile so the ideas path
# can ground its ideas in formats that already worked for similar brands.
#
# ``FormatRefsSource`` is the seam to the library: ``filters`` (the allowed brands, topics, hook
# types and styles), ``search`` and ``post``. Code calls it; no agent ever gets library tools.
# ``resolve_refs_source`` returns None unless ``POCKETPAW_GROWTH_FORMAT_REFS=1`` (read at call
# time) and a source is installed (``set_production_refs_source``; tests install fakes).
#
# Stored as one ``FormatRefs`` doc per (workspace, profile), each ref a ``FormatReference`` dict:
# text and links only, never video, cover images or a full transcript.

from __future__ import annotations

import os
from datetime import date
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

SWITCH_ENV = "POCKETPAW_GROWTH_FORMAT_REFS"
MAX_REFS = 8
MAX_BEATS = 6
BEAT_CHARS = 120
NOTE_CHARS = 160
HOOK_CHARS = 200


class SearchQuery(BaseModel):
    """One library search. Every filter value comes from ``filters()``."""

    brands: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    hook_types: list[str] = Field(default_factory=list)
    styles: list[str] = Field(default_factory=list)
    sort: str = "reach"
    limit: int = Field(default=8, ge=4, le=8)


class FormatRefsSource(Protocol):
    async def filters(self) -> dict[str, Any]: ...

    async def search(self, q: SearchQuery) -> list[dict[str, Any]]: ...

    async def post(self, slug: str) -> dict[str, Any]: ...


class FormatReference(BaseModel):
    """One stored reference, as the ideas path reads it."""

    ref: str
    slug: str
    url: str = ""
    brand: str = ""
    kind: Literal["video", "carousel"] = "video"
    hook: str = Field(default="", max_length=HOOK_CHARS)
    hook_type: str = ""
    style: str = ""
    views: int | None = None
    reach: float | None = None
    beats: list[str] = Field(default_factory=list, max_length=MAX_BEATS)
    why_close: str = Field(default="", max_length=NOTE_CHARS)
    borrow: str = Field(default="", max_length=NOTE_CHARS)
    collected_on: date | None = None


_production_source: FormatRefsSource | None = None


def set_production_refs_source(src: FormatRefsSource | None) -> None:
    global _production_source
    _production_source = src


def resolve_refs_source() -> FormatRefsSource | None:
    """The installed source, or None while the switch is off (the feature is off)."""
    if os.environ.get(SWITCH_ENV, "").strip() != "1":
        return None
    return _production_source
