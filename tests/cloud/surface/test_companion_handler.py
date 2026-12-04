# test_companion_handler.py — the companion surface row and its preamble.
#
# Pins the contract other slices build on: the ``companion`` SurfaceKind has a
# registry row on the ripple-on default profile, and its preamble carries the
# AI disclosure, the 988 crisis rule and the no-guilt rule.

from __future__ import annotations

import pytest
from pocketpaw_ee.cloud.surface.domain import SurfaceKind, SurfaceMeta
from pocketpaw_ee.cloud.surface.handlers import companion
from pocketpaw_ee.cloud.surface.surface_registry import SURFACES


def test_companion_row_exists():
    rows = [s for s in SURFACES if s.kind is SurfaceKind.COMPANION]
    assert len(rows) == 1
    row = rows[0]
    assert SurfaceKind("companion") is SurfaceKind.COMPANION
    assert row.route == "/companion"
    assert row.build_preamble is companion.build_preamble
    # Ripple-on default: no static profile, no resolver.
    assert row.profile is None and row.profile_resolver is None


@pytest.mark.asyncio
async def test_preamble_discloses_ai_and_carries_safety_rules():
    pre = await companion.build_preamble("ws", "u", SurfaceMeta())
    text = pre.text
    assert '<surface kind="companion"' in text
    assert "first reply" in text and "you are an AI" in text
    assert "Never claim or imply to be human" in text
    assert "988" in text and "Suicide and Crisis Lifeline" in text
    assert "Never guilt the user" in text
    assert "ui-spec" in text
    assert pre.cache_key
