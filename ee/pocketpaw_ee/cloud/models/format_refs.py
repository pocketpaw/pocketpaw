# ee/pocketpaw_ee/cloud/models/format_refs.py — the stored UGC Formats references for one
# Growth › Social profile: up to 8 real brand posts (hook, hook type, style, reach, a few short
# beats, why it is close, what to borrow) the ideas path reads. One row per (workspace, profile),
# replaced on every successful refresh; a failed refresh keeps ``refs`` and sets ``error``.
# ``analogs`` are the library brands the scout picked as closest to this one.
#
# Text and links only: no video, cover image or full transcript. ``refs`` are plain dicts shaped
# and validated by ``growth.social.format_refs.FormatReference``. Only that module may import this
# doc class (import-linter "Growth" contract).

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from pocketpaw_ee.cloud.models.base import TimestampedDocument


class FormatRefs(TimestampedDocument):
    """A social profile's latest format references from UGC Formats."""

    workspace: str
    profile: str
    analogs: list[str] = Field(default_factory=list)
    refs: list[dict] = Field(default_factory=list)
    refreshed_at: datetime | None = None
    error: str | None = None

    class Settings:
        name = "growth_format_refs"
        indexes = [[("workspace", 1), ("profile", 1)]]
