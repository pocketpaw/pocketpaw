# tests/cloud/surface/test_studio_editor_preamble.py — the /studio/editor
# preamble, and specifically the gallery-attach half of it.
#
# Created: 2026-09-10 (feat/studio-editor-gallery-attach). The handler shipped
# 2026-09-08 with no test file of its own; this is it, scoped to the attach
# contract the paw-enterprise composer now emits.
#
# WHAT THE FRONTEND SENDS. The user types `@` in the editor's chat rail, picks a
# /studio gallery item, and the page imports it into the project's media rail
# BEFORE the message is sent. By the time the agent reads the turn it is an
# ordinary asset with a real assetId, so ``SurfaceMeta.timeline`` grows three
# things and no new op:
#
#   timeline["assets"][n]["attached"] -> true on the ones that arrived this turn
#   timeline["attached"]              -> list[str] of those asset ids, in pick order
#   timeline["attach_failed"]         -> list[str], already "<name>: <reason>"
#
# THE ONE THAT MATTERS is ``test_preamble_no_longer_claims_media_cannot_be_
# imported``. The old rule read "You cannot import or generate media from here",
# which is now half false — an agent that believes it would answer "attach the
# beach clip" with a refusal while the affordance sat in the composer. The other
# tests guard the rendering; that one guards the claim.
#
# Absence is asserted against a fixture that produces the block in a sibling test,
# so "no ATTACHED heading" cannot pass because the heading was renamed.

from __future__ import annotations

from typing import Any

from pocketpaw_ee.cloud.surface import SurfaceMeta
from pocketpaw_ee.cloud.surface.handlers import studio_editor

WORKSPACE = "ws-surface-studioeditor"
USER = "u-studioeditor"

# Realistic ids: 24-char ObjectId-shaped, sharing a head, differing in the tail —
# a short fixture id would render ~10 chars narrower than production and would
# also skip ``entity_line``'s tail path entirely (ids at or under 8 chars pass
# through whole).
ASSET_BEACH = "68c0f1a2b3c4d5e6f7a1b201"
ASSET_DRONE = "68c0f1a2b3c4d5e6f7a1b202"
ASSET_OLD = "68c0f1a2b3c4d5e6f7a1b203"


def _asset(asset_id: str, name: str, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": asset_id,
        "kind": "video",
        "name": name,
        "duration_ms": 4200,
        "in_use": False,
    }
    base.update(extra)
    return base


def _timeline(**over: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "name": "Summer reel",
        "aspect_ratio": "16:9",
        "fps": 30,
        "duration_ms": 12000,
        "tracks": [{"id": "trk-1", "name": "V1", "kind": "video", "role": "main", "clip_count": 0}],
        "assets": [_asset(ASSET_OLD, "old-intro.mp4")],
        "clips": [],
    }
    doc.update(over)
    return doc


async def _render(timeline: dict[str, Any] | None) -> str:
    meta = SurfaceMeta(route_path="/studio/editor", timeline=timeline)
    return (await studio_editor.build_preamble(WORKSPACE, USER, meta)).text


def _has_block(preamble: str, heading: str) -> bool:
    """Is ``heading`` present as a BLOCK, not as prose?

    Both headings are also named inside ``_PROCEDURE`` — the rules tell the agent
    what to do when each block appears — so a plain ``in`` check can never be
    false and would make every absence assertion below vacuous. A block heading
    starts its line; the procedure mentions it mid-sentence."""
    return any(line.startswith(heading) for line in preamble.splitlines())


def _rail_row_for(preamble: str, name: str) -> str:
    """The MEDIA RAIL row naming ``name``.

    Scoped to the rail block on purpose: the same asset is named again under
    ATTACHED THIS TURN, and a bare substring search would not tell the two apart
    — which is exactly the confusion ``test_a_non_attached_asset_gains_no_
    marker`` exists to rule out.
    """
    rail = preamble.split("MEDIA RAIL", 1)[1].split("ATTACHED THIS TURN", 1)[0]
    rows = [line for line in rail.splitlines() if line.startswith(f"- {name} (")]
    assert len(rows) == 1, f"expected one rail row for {name!r}, got {rows}"
    return rows[0]


# --- the attached asset reaches both places ---


async def test_an_attached_asset_is_marked_on_the_rail_and_listed_below() -> None:
    """An asset attached this turn renders twice, doing two different jobs.

    On the RAIL it carries ``attached=yes`` so the agent can pick it out of a
    forty-row list. Under ATTACHED THIS TURN it is named again with its id,
    because "add these" has to resolve to an ordered list of ids and the rail's
    order is the rail's, not the user's."""
    preamble = await _render(
        _timeline(
            assets=[
                _asset(ASSET_OLD, "old-intro.mp4"),
                _asset(ASSET_BEACH, "beach.mp4", attached=True),
            ],
            attached=[ASSET_BEACH],
        )
    )

    row = _rail_row_for(preamble, "beach.mp4")
    assert "attached=yes" in row
    # The pre-existing facts survive — the marker is additive, not a replacement.
    assert "kind=video" in row
    assert "duration=4.2s" in row
    assert "used=no" in row

    assert _has_block(preamble, "ATTACHED THIS TURN")
    block = preamble.split("ATTACHED THIS TURN", 1)[1]
    assert "beach.mp4" in block
    # Addressable: the id renders as the resolvable tail entity_line produces.
    assert ASSET_BEACH[-8:] in block
    lower = block.lower()
    assert "gallery" in lower
    assert "order listed" in lower


async def test_the_attached_block_keeps_the_users_pick_order() -> None:
    """Rows follow ``timeline["attached"]``, not the rail.

    The rail is ordered by import; the pick list is ordered by the user. "Add
    these three" means the second order, so rendering from ``assets`` would
    quietly arrange the clips in the wrong sequence — a failure that produces a
    plausible video nobody asked for."""
    preamble = await _render(
        _timeline(
            assets=[
                _asset(ASSET_BEACH, "beach.mp4", attached=True),
                _asset(ASSET_DRONE, "drone.mp4", attached=True),
            ],
            attached=[ASSET_DRONE, ASSET_BEACH],
        )
    )

    block = preamble.split("ATTACHED THIS TURN", 1)[1]
    assert block.index("drone.mp4") < block.index("beach.mp4")


async def test_an_attached_id_with_no_rail_row_is_still_listed() -> None:
    """A picked id the rail projection did not carry is rendered, not dropped.

    Silently shortening the list would turn "add all three" into an arrangement
    of two, which reads as success. The id is still placeable, so it goes in."""
    preamble = await _render(_timeline(attached=[ASSET_BEACH]))

    block = preamble.split("ATTACHED THIS TURN", 1)[1]
    assert ASSET_BEACH[-8:] in block


# --- the negative: an ordinary asset gains nothing ---


async def test_a_non_attached_asset_gains_no_marker() -> None:
    """Assets already on the rail are untouched.

    If everything renders ``attached``, the marker means nothing and the agent
    picks the wrong clip out of a list where all forty look equally pointed-at."""
    preamble = await _render(
        _timeline(
            assets=[
                _asset(ASSET_OLD, "old-intro.mp4"),
                _asset(ASSET_BEACH, "beach.mp4", attached=True),
            ],
            attached=[ASSET_BEACH],
        )
    )

    assert "attached=" not in _rail_row_for(preamble, "old-intro.mp4")
    # And not smuggled in as a negative fact either — a row saying attached=no
    # spends the characters the marker was meant to save.
    assert "attached=no" not in preamble


# --- failures surface ---


async def test_a_failed_attach_is_reported_rather_than_swallowed() -> None:
    """The honesty floor. An import that failed leaves nothing to place, so the
    agent has to say which file did not arrive — placing the rest quietly looks
    like the whole request went through."""
    preamble = await _render(
        _timeline(
            assets=[_asset(ASSET_BEACH, "beach.mp4", attached=True)],
            attached=[ASSET_BEACH],
            attach_failed=["drone-4k.mp4: network error"],
        )
    )

    assert _has_block(preamble, "ATTACHMENTS THAT FAILED")
    assert "drone-4k.mp4: network error" in preamble
    lower = preamble.lower()
    assert "did not" in lower
    # The procedure has to tell the agent what to DO about it, not just show it.
    assert "name those files" in lower


async def test_failed_attaches_are_capped_like_last_edit_failures() -> None:
    """Twenty failures do not get twenty lines. Prose, not entities — the cap is
    the same ``_MAX_FAILURES`` the last-edit block uses, and the overflow is
    counted so the agent knows it is not seeing all of them."""
    failures = [f"clip-{n:02d}.mp4: upload rejected" for n in range(20)]
    preamble = await _render(_timeline(attach_failed=failures))

    block = preamble.split("ATTACHMENTS THAT FAILED", 1)[1]
    assert "clip-00.mp4" in block
    assert "clip-09.mp4" in block
    assert "clip-10.mp4" not in block
    assert f"…and {20 - studio_editor._MAX_FAILURES} more" in block


# --- absence renders nothing ---


async def test_no_attachment_renders_no_block_and_no_stray_heading() -> None:
    """The ordinary turn — no `@`, nothing attached — is byte-identical to what
    shipped before this feature, so the blocks cost nothing when unused.

    Both the absent key and the explicit empty list are covered: the frontend
    omits them when there is nothing, but an emitter that sends ``[]`` must not
    render a heading over an empty list."""
    for timeline in (
        _timeline(),
        _timeline(attached=[], attach_failed=[]),
    ):
        preamble = await _render(timeline)

        assert not _has_block(preamble, "ATTACHED THIS TURN")
        assert not _has_block(preamble, "ATTACHMENTS THAT FAILED")
        assert "attached=" not in preamble
        # The rest of the timeline still rendered — the assertions above are not
        # passing because the whole block went missing.
        assert "MEDIA RAIL" in preamble
        assert "old-intro.mp4" in preamble


async def test_an_empty_rail_points_at_the_attach_affordance() -> None:
    """With nothing to place, the preamble names the way media gets there.

    It used to name only 'drag files onto the rail' / 'Add files', neither of
    which is the affordance sitting in the composer the user is typing into."""
    preamble = await _render(_timeline(assets=[]))

    assert "MEDIA RAIL: empty" in preamble
    assert "`@`" in preamble
    assert "gallery" in preamble.lower()


# --- the claim that changed ---


async def test_preamble_no_longer_claims_media_cannot_be_imported() -> None:
    """THE regression this task closes.

    The rule read "You cannot import or generate media from here". Attach IS
    import, so half of that sentence became false the day the composer shipped —
    and a false capability claim does not error, it just makes the agent refuse
    a request the product supports. Generation is still out (that is /studio),
    and inventing an assetId is still out; only the import claim goes."""
    preamble = await _render(_timeline())
    lower = preamble.lower()

    assert "cannot import or generate media" not in lower
    assert "cannot import" not in lower
    # The replacement has to tell the user how media actually gets in.
    assert "`@`" in preamble
    assert "attach" in lower
    # Still forbids the two things that were always forbidden.
    assert "never invent one" in lower
    assert "/studio surface" in preamble
    # And the rail is still the only source of an assetId.
    assert "assetid must come from the media rail" in lower


async def test_attach_does_not_add_an_op_to_the_closed_vocabulary() -> None:
    """No verb was added. An attached asset is an ordinary rail asset by the time
    the agent sees it, so ``place_clip`` / ``place_audio`` already place it —
    naming an import op here would advertise a tool the validator rejects."""
    preamble = await _render(_timeline(attached=[ASSET_BEACH]))

    from pocketpaw_ee.agent.mcp_servers.timeline import ADD_MEDIA_TOOL_ID

    for invented in ("import_media", "attach_media", "import_asset"):
        assert invented not in preamble
    # add_media is a separate timeline TOOL for files the agent made, never an op.
    assert preamble.count("add_media") == preamble.count(ADD_MEDIA_TOOL_ID)
    assert "this list is closed" in preamble
    assert "place_clip" in preamble


async def test_no_timeline_still_short_circuits() -> None:
    """With no timeline open there is nothing to attach TO, so none of the new
    blocks may appear on the no-timeline path."""
    preamble = await _render(None)

    assert not _has_block(preamble, "ATTACHED THIS TURN")
    assert not _has_block(preamble, "ATTACHMENTS THAT FAILED")
    assert "No timeline is open" in preamble


# --- motion graphics carry their source ---


async def test_a_motion_graphic_lists_its_id_and_source() -> None:
    """The agent edits a motion graphic by rewriting its HTML, so the preamble
    hands it the source and the id add_motion_graphic's replace_asset_id takes."""
    html = '<div data-composition-id="intro">Launch</div>'
    preamble = await _render(
        _timeline(motion_graphics=[{"asset_id": ASSET_OLD, "name": "Intro title", "html": html}])
    )

    assert _has_block(preamble, "MOTION GRAPHICS")
    block = preamble.split("MOTION GRAPHICS", 1)[1]
    assert ASSET_OLD[-8:] in block
    assert html in block


async def test_a_draft_graphic_carries_its_source_and_placement() -> None:
    html = '<div data-composition-id="mg">Stat</div>'
    draft = {"name": "Stat", "html": html, "replace_range": {"from_ms": 2000, "to_ms": 6000}}
    preamble = await _render(_timeline(draft_graphic=draft))

    block = preamble.split("DRAFT GRAPHIC", 1)[1]
    assert html in block
    assert "replace_range from_ms=2000 to_ms=6000" in block
    assert "A DRAFT GRAPHIC IS A STARTING POINT" in preamble
    assert 'DRAFT GRAPHIC "' not in await _render(_timeline())


async def test_the_procedure_loads_both_motion_skills_and_covers_gallery_graphics() -> None:
    """Graphics made from the editor's Graphics button arrive under MOTION
    GRAPHICS like the agent's own, so the procedure must say they are edited the
    same way and name the skill that knows their house shape."""
    preamble = await _render(_timeline())

    assert "`hyperframes-core`" in preamble
    assert "`studio-motion`" in preamble
    assert "Graphics button" in preamble
    assert "data-preset" in preamble and "data-style" in preamble


async def test_the_procedure_does_not_offer_lower_thirds() -> None:
    """The render is opaque, so a motion graphic cannot overlay footage. The
    procedure says so instead of listing lower thirds as something it makes."""
    flat = " ".join((await _render(_timeline())).split())

    assert (
        "render full frame and opaque, so overlays like lower thirds are not possible yet" in flat
    )
    assert "animated stat, lower third" not in flat


async def test_the_playhead_and_graphic_style_are_rendered() -> None:
    preamble = await _render(_timeline(playhead_ms=10_000, graphic_style="velvet"))

    assert "Playhead: 10.0s (10000 ms)" in preamble
    assert "Graphic style: velvet" in preamble


async def test_absent_playhead_and_style_render_nothing() -> None:
    preamble = await _render(_timeline())

    assert not _has_block(preamble, "Playhead:")
    assert not _has_block(preamble, "Graphic style:")


async def test_the_procedure_teaches_placement_on_the_render_call() -> None:
    flat = " ".join((await _render(_timeline())).split())

    assert "replace_range {from_ms: 10000, to_ms: 14000}" in flat
    assert "data-duration set to exactly that span" in flat
    assert "start_ms = the Playhead" in flat
    assert (
        "Use the Graphic style for a plain house card (title, statement, logo, stat, chart)" in flat
    )
    assert "focusX/focusY = the centre and atMs = that time" in flat


# --- what the asset already knows about itself ---


async def test_a_generated_asset_carries_size_audio_and_its_prompt() -> None:
    asset = _asset(
        ASSET_BEACH,
        "beach.mp4",
        source="generation",
        size="1080x1920",
        has_audio=False,
        prompt="drone over a turquoise bay\nat sunset",
    )
    preamble = await _render(_timeline(assets=[asset]))

    row = _rail_row_for(preamble, "beach.mp4")
    assert "size=1080x1920" in row
    assert "audio=none" in row
    assert "source=generated" in row
    assert '    made from prompt: "drone over a turquoise bay at sunset"' in preamble


async def test_a_plain_upload_gains_no_extra_facts() -> None:
    preamble = await _render(
        _timeline(assets=[_asset(ASSET_OLD, "old-intro.mp4", source="upload")])
    )

    row = _rail_row_for(preamble, "old-intro.mp4")
    assert "source=" not in row and "audio=" not in row and "size=" not in row
    assert "made from prompt" not in preamble


async def test_a_scanned_asset_lists_its_scenes_and_sound() -> None:
    asset = _asset(
        ASSET_BEACH,
        "beach.mp4",
        scenes=[
            {"start_ms": 0, "end_ms": 4200, "light": "bright", "colour": "blue", "motion": "some"},
            {
                "start_ms": 4200,
                "end_ms": 9800,
                "light": "dark",
                "colour": "black",
                "motion": "still",
                "fade": "out",
            },
        ],
        sound=[
            {"start_ms": 0, "end_ms": 1000, "level": "silent"},
            {"start_ms": 1000, "end_ms": 9800, "level": "loud", "voice_like": True},
        ],
    )
    preamble = await _render(_timeline(assets=[asset]))

    assert (
        "    scenes: 0.0-4.2s bright blue, some motion · 4.2-9.8s black, still, fades out"
        in preamble
    )
    assert "    sound: 0.0-1.0s silent · 1.0-9.8s loud, voice-like" in preamble
    assert _rail_row_for(preamble, "beach.mp4")


async def test_the_procedure_says_scene_lines_are_heuristics_and_names_the_sheet() -> None:
    flat = " ".join((await _render(_timeline())).split())

    assert "not from watching it" in flat
    assert "SOURCE time inside that asset" in flat
    assert "<asset>-scenes.jpg" in flat


async def test_media_the_agent_makes_has_a_way_onto_the_rail() -> None:
    """An agent that synthesised a voiceover had no way to put it on the timeline.

    The preamble must name the tool that does it, by the exact id the surface
    allows, and must not send the user off to download and re-upload."""
    from pocketpaw_ee.agent.mcp_servers.timeline import ADD_MEDIA_TOOL_ID

    preamble = await _render(_timeline())

    assert f"`{ADD_MEDIA_TOOL_ID}`" in preamble
    assert "never tell the user to download and re-upload" in preamble.lower()


async def test_media_the_agent_makes_lands_on_the_timeline_unasked() -> None:
    """A user had to say "show it on the timeline" after the agent made a score."""
    preamble = " ".join((await _render(_timeline())).split()).lower()

    assert "in the same call" in preamble
    assert "do not ask whether to put it on the timeline" in preamble


async def test_a_new_graphic_starts_by_picking_a_world() -> None:
    """Every graphic came out as the same centred card because nothing asked the
    agent to choose a look; the procedure now routes anything beyond a plain
    house card through the direction skill and names its worlds."""
    preamble = await _render(_timeline())

    assert "`studio-motion-direction` skill" in preamble
    for world in ("calm-demo", "one-take", "beat-cut", "editorial-collage", "launch-beats"):
        assert world in preamble, world
    assert "data-world" in preamble
