# tests/ee/test_refero_mcp_server.py — the Refero design-research MCP surface:
# search_styles, get_style, search_screens, view_reference (image blocks for a
# screen uuid or a style preview) and propose_styles (tested on its own in
# tests/ee/agent/test_refero_propose_styles.py).
#
# The load-bearing test here is REACHABILITY, not registration. /sites runs a
# hard allow-list: a tool can be built, registered on an ambient in-process
# server, and advertised in a skill, and still be silently unreachable because
# its id is absent from that list. So this file asserts the ids survive the
# REAL claude_sdk filter predicate rather than asserting they exist.
#
# The second one is the id/name drift guard. The allow-list is a set of
# STRINGS; the server's tools are decorated functions. Nothing connects them at
# import time, so renaming a tool without renaming its constant produces a tool
# nobody can call and an allow-list entry that matches nothing — with no error
# anywhere.

from __future__ import annotations

import json

import pytest
from pocketpaw_ee.agent.mcp_servers import refero as refero_mcp
from pocketpaw_ee.cloud.surface import SurfaceKind, SurfaceMeta, resolve_profile


def _survives_sites_filter(tool_id: str) -> bool:
    """Mirror claude_sdk's non-exclusive allow-filter predicate exactly."""
    from pocketpaw.agents.claude_sdk import (
        ALWAYS_ALLOWED_MCP_SERVERS,
        POCKET_CREATION_GRANT,
        _mcp_server_of,
    )
    from pocketpaw.agents.sdk_mcp_atlas import ATLAS_TOOL_IDS
    from pocketpaw.agents.sdk_mcp_studio import STUDIO_TOOL_IDS
    from pocketpaw.agents.sdk_mcp_widgets import WIDGET_TOOL_IDS

    allow = resolve_profile(SurfaceKind.SITES, SurfaceMeta()).allow_mcp_tool_ids
    assert allow is not None, "/sites must keep a restrictive allow-list"
    grant = (
        allow
        | POCKET_CREATION_GRANT
        | frozenset(WIDGET_TOOL_IDS)
        | frozenset(ATLAS_TOOL_IDS)
        | frozenset(STUDIO_TOOL_IDS)
    )
    return (
        not tool_id.startswith("mcp__")
        or tool_id in grant
        or _mcp_server_of(tool_id) in ALWAYS_ALLOWED_MCP_SERVERS
    )


def test_design_research_is_reachable_on_every_sites_mode():
    """Present in the allow set is not the claim — surviving the filter is.

    Checked on all three /sites modes because they resolve through different
    branches of ``_sites_profile``, and a grant that only reached ripple-create
    would leave the svelte/react authoring path — the one whose skill actually
    talks about design systems — without it.
    """
    for meta in (SurfaceMeta(), SurfaceMeta(engine="svelte"), SurfaceMeta(engine="react")):
        profile = resolve_profile(SurfaceKind.SITES, meta)
        allow = profile.allow_mcp_tool_ids
        assert allow is not None
        for tool_id in refero_mcp.REFERO_TOOL_IDS:
            assert tool_id in allow, f"{tool_id} missing from /sites allow set for {meta!r}"
            assert tool_id not in profile.deny_mcp_tool_ids

    for tool_id in refero_mcp.REFERO_TOOL_IDS:
        assert _survives_sites_filter(tool_id), f"{tool_id} would be filtered out on /sites"

    # Control: the allow-list is real, not a no-op that keeps everything.
    assert not _survives_sites_filter("mcp__pocketpaw_foresight__save_scenario")


def test_tool_ids_match_the_tools_the_server_actually_builds():
    """A constant that names no real tool is an allow-list entry matching nothing.

    Nothing links the id strings to the decorated functions at import time, so
    this is the only thing standing between a rename and a silently uncallable
    tool.
    """
    built = refero_mcp.build_refero_server()
    if built is None:
        pytest.skip("claude_agent_sdk not installed")
    name, _server = built
    assert name == refero_mcp.SERVER_NAME

    declared = {tid.split("__")[-1] for tid in refero_mcp.REFERO_TOOL_IDS}
    assert declared == {
        "search_styles",
        "get_style",
        "search_screens",
        "view_reference",
        "propose_styles",
    }
    # Every id must namespace under this server, or the filter's server check
    # and the allow-list disagree about who owns the tool.
    for tid in refero_mcp.REFERO_TOOL_IDS:
        assert tid.startswith(f"mcp__{refero_mcp.SERVER_NAME}__")


def test_the_provider_advertises_exactly_the_servers_ids():
    """The entry-point provider is what puts the ids on the SDK allow-list."""
    from pocketpaw_ee.extensions import CloudReferoMcpProvider

    assert CloudReferoMcpProvider().tool_ids() == list(refero_mcp.REFERO_TOOL_IDS)


# ── handlers ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_blank_query_is_refused_without_calling_upstream():
    """A blank query must not spend a call against the monthly quota."""
    for handler in (refero_mcp._search_styles_handler, refero_mcp._search_screens_handler):
        out = await handler({"query": "   "})
        assert out.get("is_error") is True
    out = await refero_mcp._get_style_handler({})
    assert out.get("is_error") is True


@pytest.mark.asyncio
async def test_styles_search_returns_the_helper_result(monkeypatch):
    monkeypatch.setattr(
        "pocketpaw.tools.builtin.refero.search_styles",
        lambda q, n: [{"uuid": "u1", "title": "Depot"}],
    )
    out = await refero_mcp._search_styles_handler({"query": "developer tool"})

    assert out.get("is_error") is not True
    body = json.loads(out["content"][0]["text"])
    assert body == {"ok": True, "count": 1, "results": [{"uuid": "u1", "title": "Depot"}]}


@pytest.mark.asyncio
async def test_an_unconfigured_refero_is_an_empty_result_not_an_error():
    """Refero needs a paid plan, so unconfigured is the COMMON case.

    It has to look like "nothing matched", because an ``is_error`` response
    makes the agent retry or apologise mid-build instead of just designing.
    """
    out = await refero_mcp._search_styles_handler({"query": "anything"})

    assert out.get("is_error") is not True
    body = json.loads(out["content"][0]["text"])
    assert body["ok"] is True
    assert body["results"] == []


@pytest.mark.asyncio
async def test_an_upstream_failure_is_reported_not_raised(monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("refero exploded")

    monkeypatch.setattr("pocketpaw.tools.builtin.refero.search_screens", _boom)
    out = await refero_mcp._search_screens_handler({"query": "pricing page"})

    assert out.get("is_error") is True
    assert "refero exploded" in out["content"][0]["text"]


# ── view_reference ──────────────────────────────────────────────────────────


def _png() -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (800, 600), (250, 250, 250)).save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_view_reference_returns_the_screen_as_images(monkeypatch):
    seen: list[tuple] = []

    def _image(screen_id, size):
        seen.append((screen_id, size))
        return _png()

    monkeypatch.setattr("pocketpaw.tools.builtin.refero.get_screen_image", _image)
    out = await refero_mcp._view_reference_handler({"screen_id": "s-1"})

    assert out.get("is_error") is not True
    kinds = [part["type"] for part in out["content"]]
    assert kinds[0] == "image" and kinds[-1] == "text"
    assert seen == [("s-1", "full")]


@pytest.mark.asyncio
async def test_view_reference_refuses_a_preview_url_off_refero(monkeypatch):
    """The URL is agent-supplied, so it must never become a fetch of anywhere."""
    out = await refero_mcp._view_reference_handler({"preview_url": "https://evil.com/x.jpg"})
    assert out.get("is_error") is True
    assert "evil.com" in out["content"][0]["text"]


@pytest.mark.asyncio
async def test_view_reference_needs_a_screen_or_a_preview():
    out = await refero_mcp._view_reference_handler({})
    assert out.get("is_error") is True


@pytest.mark.asyncio
async def test_a_missing_screenshot_is_an_error_that_says_carry_on(monkeypatch):
    monkeypatch.setattr("pocketpaw.tools.builtin.refero.get_screen_image", lambda *_a: None)
    out = await refero_mcp._view_reference_handler({"screen_id": "gone"})
    assert out.get("is_error") is True
    assert "carry on" in out["content"][0]["text"].lower()


# ── media for the user (``__paw_media``) ────────────────────────────────────

_PREVIEW = "https://images.refero.design/styles/u1.jpg"


def _media(out) -> list[dict]:
    tags = [
        json.loads(p["text"])
        for p in out["content"]
        if p["type"] == "text" and p["text"].startswith('{"__paw_media"')
    ]
    return [item for tag in tags for item in tag["__paw_media"]]


@pytest.mark.asyncio
async def test_styles_search_names_each_preview_for_the_user(monkeypatch):
    monkeypatch.setattr(
        "pocketpaw.tools.builtin.refero.search_styles",
        lambda q, n: [
            {"uuid": "u1", "title": "Depot", "url": "https://depot.dev", "preview_url": _PREVIEW},
            # Off the image host: never shown.
            {"uuid": "u2", "title": "Evil", "preview_url": "https://evil.com/x.jpg"},
        ],
    )
    out = await refero_mcp._search_styles_handler({"query": "developer tool"})

    # The body the model reads is unchanged and still first.
    assert json.loads(out["content"][0]["text"])["count"] == 2
    assert _media(out) == [
        {
            "url": _PREVIEW,
            "kind": "reference",
            "source": "refero",
            "title": "Depot",
            "page_url": "https://depot.dev",
        }
    ]


@pytest.mark.asyncio
async def test_screens_search_names_each_thumbnail_for_the_user(monkeypatch):
    thumb = "https://images.refero.design/screens/s1.webp"
    monkeypatch.setattr(
        "pocketpaw.tools.builtin.refero.search_screens",
        lambda q, p, n: [
            {
                "uuid": "s1",
                "source": "Linear",
                "page_url": "https://linear.app/pricing",
                "thumbnail_url": thumb,
            },
        ],
    )
    out = await refero_mcp._search_screens_handler({"query": "pricing page"})

    assert _media(out) == [
        {
            "url": thumb,
            "kind": "reference",
            "source": "refero",
            "title": "Linear",
            "page_url": "https://linear.app/pricing",
        }
    ]


@pytest.mark.asyncio
async def test_an_empty_search_adds_no_media_block():
    out = await refero_mcp._search_styles_handler({"query": "anything"})
    assert len(out["content"]) == 1 and _media(out) == []


@pytest.mark.asyncio
async def test_view_reference_by_preview_names_the_preview(monkeypatch):
    from pocketpaw.tools.builtin import reference_images

    async def _fetch(url, hosts):
        return _png()

    monkeypatch.setattr(reference_images, "fetch_image", _fetch)
    out = await refero_mcp._view_reference_handler({"preview_url": _PREVIEW})

    assert any(p["type"] == "image" for p in out["content"])
    assert _media(out) == [{"url": _PREVIEW, "kind": "reference", "source": "refero"}]


@pytest.mark.asyncio
async def test_view_reference_by_screen_id_has_no_media(monkeypatch):
    """A screen uuid has no public image URL to show."""
    monkeypatch.setattr("pocketpaw.tools.builtin.refero.get_screen_image", lambda *_a: _png())
    out = await refero_mcp._view_reference_handler({"screen_id": "s-1"})
    assert _media(out) == []


def test_media_tool_ids_match_the_servers():
    """``tool_media.MEDIA_TOOL_IDS`` is plain strings (OSS cannot import EE): pin
    them against the servers' own constants so a rename cannot silently drop the
    hook matcher."""
    from pocketpaw_ee.agent.mcp_servers import inspo, sites_create

    from pocketpaw.agents.tool_media import MEDIA_TOOL_IDS

    assert set(MEDIA_TOOL_IDS) == {
        refero_mcp.SEARCH_STYLES_TOOL_ID,
        refero_mcp.SEARCH_SCREENS_TOOL_ID,
        refero_mcp.VIEW_REFERENCE_TOOL_ID,
        inspo.VIEW_REFERENCE_SCREENSHOT_TOOL_ID,
        sites_create.PREVIEW_SITE_TOOL_ID,
    }
