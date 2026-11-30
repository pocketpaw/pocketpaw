# tests/cloud/surface/test_sites_picked_styles.py — the /sites create preamble when
# the user picked Refero styles in the create rail (``SurfaceMeta.style_ids``).
#
# Pins: with Refero configured, a create names every picked id for ``get_style``,
# asks for one blended direction when there are several, and forbids its own style
# search while still allowing screen research; with no token, or no picks, the
# ordinary research step runs unchanged. Refine, chat and an unresolved site never
# honour the ids, and the honoured ids move the create cache key while ignored ids
# leave every key alone.

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pocketpaw_ee.cloud.surface.domain import SurfaceMeta
from pocketpaw_ee.cloud.surface.handlers import sites as sites_handler

pytestmark = pytest.mark.asyncio

WORKSPACE = "ws-surface-sites-picked"
USER = "u-sites-picked"

A = "00000000-0000-4000-8000-00000000000a"
B = "00000000-0000-4000-8000-00000000000b"
C = "00000000-0000-4000-8000-00000000000c"

_STYLES = "mcp__pocketpaw_refero__search_styles"
_STYLE = "mcp__pocketpaw_refero__get_style"
_SCREENS = "mcp__pocketpaw_refero__search_screens"
_PICKED_HEADING = "THE USER PICKED THE LOOK"
_RESEARCH_HEADING = "RESEARCH REAL SITES, AND LOOK AT THEM"


@pytest.fixture
def refero_token(monkeypatch):
    import pocketpaw.config as config

    def _set(token: str | None) -> None:
        monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(refero_api_token=token))

    _set("rf_test")
    return _set


async def _create(*ids: str) -> str:
    meta = SurfaceMeta(route_path="/sites", style_ids=tuple(ids))
    return (await sites_handler.build_preamble(WORKSPACE, USER, meta)).text


async def test_one_pick_fetches_it_and_skips_the_style_search(refero_token) -> None:
    text = await _create(A)

    assert _PICKED_HEADING in text
    assert _RESEARCH_HEADING not in text
    assert f"`{A}`" in text
    assert f"Call `{_STYLE}` once for EACH id" in text
    assert "do NOT search styles yourself" in text
    assert f"(no `{_STYLES}`)" in text
    # Screens for structure are still allowed.
    assert _SCREENS in text
    assert "BLEND" not in text
    # The rest of the create preamble is intact.
    assert 'mode="create"' in text
    assert "DRAFT-FIRST" in text


async def test_several_picks_are_each_fetched_and_blended(refero_token) -> None:
    text = await _create(A, B, C)

    for style_id in (A, B, C):
        assert f"`{style_id}`" in text
    assert "3 Refero styles" in text
    assert "BLEND them into ONE direction" in text
    assert "say exactly what you take from each of the others" in text


async def test_without_a_refero_token_the_picks_are_ignored(refero_token) -> None:
    refero_token(None)

    text = await _create(A, B)

    assert _PICKED_HEADING not in text
    assert A not in text and B not in text
    assert _RESEARCH_HEADING in text


async def test_no_picks_keep_the_ordinary_research_step(refero_token) -> None:
    text = await _create()

    assert _PICKED_HEADING not in text
    assert _RESEARCH_HEADING in text
    assert _STYLES in text


async def test_refine_and_chat_ignore_style_ids(refero_token, monkeypatch) -> None:
    async def _engine(*_a, **_k):
        return "project"

    monkeypatch.setattr(sites_handler, "_refine_engine", _engine)
    for mode in ("build", "chat"):
        meta = SurfaceMeta(
            route_path="/sites/[siteId]",
            pocket_id="p1",
            site_id="s1",
            mode=mode,
            style_ids=(A,),
        )
        text = (await sites_handler.build_preamble(WORKSPACE, USER, meta)).text
        assert _PICKED_HEADING not in text, mode
        assert A not in text, mode


async def test_unresolved_site_ignores_style_ids(refero_token, monkeypatch) -> None:
    async def _none(*_a, **_k):
        return None

    monkeypatch.setattr(sites_handler, "_site_pocket_id", _none)
    meta = SurfaceMeta(route_path="/sites/[siteId]", site_id="s1", style_ids=(A,))

    text = (await sites_handler.build_preamble(WORKSPACE, USER, meta)).text

    assert _PICKED_HEADING not in text
    assert A not in text


async def test_picks_move_the_create_cache_key(refero_token) -> None:
    keys = {
        ids: (
            await sites_handler.build_preamble(
                WORKSPACE, USER, SurfaceMeta(route_path="/sites", style_ids=ids)
            )
        ).cache_key
        for ids in ((), (A,), (A, B), (B, A))
    }

    assert len(set(keys.values())) == 4


async def test_ignored_picks_leave_the_key_alone(refero_token) -> None:
    async def _key(meta: SurfaceMeta) -> str | None:
        return (await sites_handler.build_preamble(WORKSPACE, USER, meta)).cache_key

    chat = SurfaceMeta(route_path="/sites/[siteId]", pocket_id="p1", mode="chat")
    from dataclasses import replace

    assert await _key(chat) == await _key(replace(chat, style_ids=(A,)))

    refero_token(None)
    create = SurfaceMeta(route_path="/sites")
    assert await _key(create) == await _key(replace(create, style_ids=(A,)))
