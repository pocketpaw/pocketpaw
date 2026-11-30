# tests/cloud/surface/test_sites_style_ids_meta.py — ``SurfaceMeta.style_ids``, the
# Refero styles a user picked from the agent's ``propose_styles`` grid.
#
# The DTO validation is lenient on purpose: non-UUIDs are dropped, ids are
# canonicalised and deduped, at most 3 survive, and a malformed value never turns
# the whole /sites surface GENERIC. The ids reach the domain meta intact.

from __future__ import annotations

import pytest
from pocketpaw_ee.cloud.surface import service as surface_service
from pocketpaw_ee.cloud.surface.dto import SurfaceMetaRequest

WS = "ws-style-ids"
USER = "user-style-ids"


def _uuid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def test_style_ids_keep_canonical_uuids_dedupe_and_cap_at_three():
    upper = _uuid(1).upper()
    req = SurfaceMetaRequest(
        style_ids=[upper, _uuid(1), "nope", 7, None, _uuid(2), _uuid(3), _uuid(4)]
    )

    assert req.style_ids == [_uuid(1), _uuid(2), _uuid(3)]


@pytest.mark.parametrize("value", [None, "a-string", 12, {"a": 1}])
def test_style_ids_of_the_wrong_shape_are_empty_not_an_error(value):
    assert SurfaceMetaRequest(style_ids=value).style_ids == []


def test_style_ids_reach_the_domain_meta():
    req = SurfaceMetaRequest(style_ids=[_uuid(5), "junk"])

    meta = surface_service._meta_from_request(req)

    assert meta.style_ids == (_uuid(5),)


async def test_a_bad_style_id_does_not_turn_the_surface_generic():
    ctx = await surface_service.resolve_surface_context(
        WS,
        USER,
        {"surface": "sites", "meta": {"route_path": "/sites", "style_ids": ["x" * 500]}},
    )

    assert ctx.kind.value == "sites"
