# ee/pocketpaw_ee/game/router.py — REST surface for RUNNING game worlds,
# mounted under /api/v1 beside the sites router (cloud/__init__.py).
#
# Guards: router-level require_plan_feature("game") (the same PLAN_FEATURES
# flag the in-process create tool gates on; game is go+, like studio), plus
# require_action_any_workspace("game.write" / "game.read") per route, both
# MEMBER in guards/actions.py.
#
# Errors use the CloudError JSON envelope: an unknown or cross-tenant world_id
# is 404 NotFound("game_world") (the runtime raises the same KeyError for both,
# so a guessed handle never confirms a foreign world exists); an unknown
# player/npc, a bad kind, a spent world or a malformed world spec is 400.
#
# Contract (the /game frontend is built against these field names):
#   POST /game/worlds                      {pocket_id} -> {world_id, snapshot}
#   POST /game/worlds/{wid}/beat           {player, text, kind?, npc?} -> beat summary
#   GET  /game/worlds/{wid}/events?since=N -> {events: [...]}
#   GET  /game/worlds/{wid}/snapshot       -> snapshot dict + "engine"
#   POST /game/worlds/{wid}/reputation     {npc, player} -> {npc, player, line, notoriety}
#   POST /game/seed_example                {} -> {pocket_id, created}
#   GET  /game/pockets/{pid}/world         -> {world, report, rev}
#   POST /game/pockets/{pid}/world         {replace} | {merge} -> {ok, world, problems,
#                                          warnings, report, rev}; ok:false saves nothing
#   POST  /game/pockets/{pid}/pins         pin (+ world?) -> pin          (read access)
#   GET   /game/pockets/{pid}/pins         -> {pins} newest first, no actions
#   GET   /game/pockets/{pid}/pins/{id}    -> pin with actions
#   POST  /game/pockets/{pid}/pins/{id}/replay {on: pin|current} -> {state,
#                                          reproduced, world_rev, on}
#   PATCH /game/pockets/{pid}/pins/{id}    {status: fixed|wontfix, note} -> pin
#                                          (edit access, or the author's wontfix)
#
# The composed-world pair runs through game/world_service.py (the same functions
# the agent's MCP tools call). A body over 1 MB is a 413 before the engine is
# spawned (after FastAPI has parsed it); an engine that isn't installed is a
# 503 "engine not installed".

"""REST surface for running game worlds (start / beat / poll / reputation)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from pocketpaw_ee.cloud._core.context import RequestContext, request_context
from pocketpaw_ee.cloud._core.deps import require_action_any_workspace, require_plan_feature
from pocketpaw_ee.cloud._core.errors import BadRequest, CloudError, NotFound, PayloadTooLarge
from pocketpaw_ee.game import engine, pins, runtime, world_service
from pocketpaw_ee.game.dto import (
    BeatRequest,
    EventsResponse,
    PinListResponse,
    PinResponse,
    ReplayPinRequest,
    ReplayPinResponse,
    ReputationRequest,
    ReputationResponse,
    ResolvePinRequest,
    SavePinRequest,
    SeedExampleResponse,
    StartWorldRequest,
    StartWorldResponse,
    WorldChangeRequest,
    WorldChangeResponse,
    WorldResponse,
)

router = APIRouter(
    prefix="/game",
    tags=["Game"],
    dependencies=[Depends(require_plan_feature("game"))],
)

# The canonical seed world — "The Butcher Remembers" (the soul-protocol demo
# arc as a pocket). seed_example is idempotent-ish: an existing same-named
# game pocket in the workspace is returned instead of re-created.
_BUTCHER_NAME = "The Butcher Remembers"
_BUTCHER_VIBE = "tense"
_BUTCHER_SPEC: dict = {
    "cast": [
        {
            "name": "Bjorn",
            "archetype": "The Butcher",
            "persona": (
                "I am Bjorn, a proud, gruff medieval butcher. I keep an honest "
                "stall and a long memory."
            ),
            "zone": "stall",
        },
        {
            "name": "Astrid",
            "archetype": "The Innkeeper",
            "persona": (
                "I am Astrid, the wary, sharp-eyed innkeeper. I pour honest ale, "
                "keep clean rooms, and miss nothing that happens under my roof."
            ),
            "zone": "tables",
        },
    ],
    "zones": ["stall", "tavern", "tables", "door"],
    # No dials on purpose — create_game_world fills all seven from the
    # "tense" vibe preset (the canonical preset dials for this world).
}


@router.post("/worlds", response_model=StartWorldResponse)
async def start_world(
    body: StartWorldRequest,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.write")),
) -> StartWorldResponse:
    """Wake a persisted game pocket into a live in-memory GameWorld.

    The pocket read (``pockets_service.get``) raises NotFound / Forbidden
    itself → 404 / 403 via the standard envelope; a pocket living under
    another workspace is a 404 for this caller (tenant check against
    ``get_pocket_workspace``). A non-game pocket or a spec the runtime can't
    wake is a 400. Worlds are v0-ephemeral — they die with the process."""

    # Local import — keep the game package importable without eagerly pulling
    # the cloud pockets module (the same posture as game/service.py).
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket = await pockets_service.get(body.pocket_id, ctx.user_id)
    pocket_workspace = await pockets_service.get_pocket_workspace(body.pocket_id)
    if pocket_workspace != ctx.workspace_id:
        # Cross-tenant read → the same 404 a missing pocket gets.
        raise NotFound("pocket", body.pocket_id)
    if (pocket.get("type") or "") != "game":
        raise BadRequest(
            "game.not_a_game_pocket",
            f"pocket '{body.pocket_id}' is not a game pocket (type="
            f"{pocket.get('type')!r}) — only Pocket type='game' carries a world spec",
        )

    try:
        world_id, snap = await runtime.start_world(
            workspace_id=ctx.workspace_id, pocket_id=body.pocket_id, pocket=pocket
        )
    except ValueError as exc:
        raise BadRequest("game.invalid_world_spec", str(exc)) from exc
    return StartWorldResponse(world_id=world_id, snapshot=snap)


@router.post("/worlds/{world_id}/beat")
async def beat(
    world_id: str,
    body: BeatRequest,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.write")),
) -> dict:
    """One player line into the world; returns the beat summary dict
    (reaction, grudge_level, bond, phase, pacing, spark, ...) verbatim from
    the engine. ``kind`` omitted → the deterministic keyword classifier
    decides; ``npc`` omitted → the first NPC."""
    try:
        return await runtime.beat(
            world_id,
            workspace_id=ctx.workspace_id,
            player=body.player,
            text=body.text,
            kind=body.kind,
            npc=body.npc,
        )
    except KeyError as exc:
        raise NotFound("game_world", world_id) from exc
    except (LookupError, ValueError) as exc:
        # Unknown player/npc, or an explicit kind the profile doesn't know.
        raise BadRequest("game.invalid_beat", str(exc)) from exc


@router.get("/worlds/{world_id}/events", response_model=EventsResponse)
async def events(
    world_id: str,
    since: int = Query(default=0, ge=0),
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.read")),
) -> EventsResponse:
    """The world's event stream with ``t > since`` — the client poll cursor."""
    try:
        return EventsResponse(
            events=runtime.events_since(world_id, workspace_id=ctx.workspace_id, since=since)
        )
    except KeyError as exc:
        raise NotFound("game_world", world_id) from exc


@router.get("/worlds/{world_id}/snapshot")
async def snapshot(
    world_id: str,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.read")),
) -> dict:
    """The HUD bootstrap: zones, director phase, per-NPC relationship state,
    plus the ``engine`` stamp."""
    try:
        return runtime.snapshot(world_id, workspace_id=ctx.workspace_id)
    except KeyError as exc:
        raise NotFound("game_world", world_id) from exc


@router.post("/worlds/{world_id}/reputation", response_model=ReputationResponse)
async def reputation(
    world_id: str,
    body: ReputationRequest,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.read")),
) -> ReputationResponse:
    """An NPC reads the player's PORTABLE reputation off their player.soul and
    reacts to it — works even when that NPC was never personally wronged."""
    try:
        result = await runtime.reputation(
            world_id, workspace_id=ctx.workspace_id, npc=body.npc, player=body.player
        )
    except KeyError as exc:
        raise NotFound("game_world", world_id) from exc
    except LookupError as exc:
        raise BadRequest("game.invalid_reputation", str(exc)) from exc
    return ReputationResponse(**result)


@router.post("/seed_example", response_model=SeedExampleResponse)
async def seed_example(
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.write")),
) -> SeedExampleResponse:
    """Create (or return) the canonical Butcher pocket — the known-good world
    to demo the runtime against.

    Idempotent-ish: the workspace's pockets visible to the caller are listed
    (``pockets_service.list_pockets`` — the same owned/team/shared/workspace
    visibility scope every gallery read uses) and an existing game pocket
    named "The Butcher Remembers" is returned instead of re-created. Creation
    goes through ``game.service.create_game_world`` — the exact deterministic
    path the /game chat tool uses (dials filled from the "tense" preset)."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.game.service import create_game_world

    existing = await pockets_service.list_pockets(ctx.workspace_id, ctx.user_id)
    for pocket in existing:
        if pocket.get("name") == _BUTCHER_NAME and (pocket.get("type") or "") == "game":
            pocket_id = str(pocket.get("_id") or pocket.get("id") or "")
            if pocket_id:
                return SeedExampleResponse(pocket_id=pocket_id, created=False)

    view = await create_game_world(
        workspace_id=ctx.workspace_id,
        user_id=ctx.user_id,
        name=_BUTCHER_NAME,
        vibe=_BUTCHER_VIBE,
        world_spec=_BUTCHER_SPEC,
    )
    pocket_id = str(view.get("_id") or view.get("id") or "")
    if not pocket_id:
        raise CloudError(500, "game.seed_failed", "seed create returned no pocket id")
    return SeedExampleResponse(pocket_id=pocket_id, created=True)


#: A change body: the 1 MB world cap plus the ``{"merge": ...}`` envelope.
MAX_WORLD_BODY = world_service.MAX_WORLD_BYTES + 1024


async def _world_body_limit(request: Request) -> None:
    """Refuse a world change over 1 MB before it reaches the engine. FastAPI has
    already read and parsed the body by the time a dependency runs, so this caps
    what is sent on, not what is parsed; the proxy's body limit bounds that."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_WORLD_BODY:
        raise PayloadTooLarge("game.world_too_large", "That world change is too large.")
    if len(await request.body()) > MAX_WORLD_BODY:
        raise PayloadTooLarge("game.world_too_large", "That world change is too large.")


@router.get("/pockets/{pocket_id}/world", response_model=WorldResponse)
async def get_world(
    pocket_id: str,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.read")),
) -> WorldResponse:
    """The pocket's composed world and its last check report. Another
    workspace's pocket is a 404; a non-game pocket is a 400."""
    return WorldResponse(**await world_service.read_world(ctx.workspace_id, ctx.user_id, pocket_id))


@router.post(
    "/pockets/{pocket_id}/world",
    response_model=WorldChangeResponse,
    dependencies=[Depends(_world_body_limit)],
)
async def change_world(
    pocket_id: str,
    body: WorldChangeRequest,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.write")),
) -> WorldChangeResponse:
    """Merge or replace the world through the engine. The engine's check runs
    first: ``ok:false`` comes back with its problems and nothing is saved."""
    try:
        result = await world_service.change_world(
            ctx.workspace_id, ctx.user_id, pocket_id, merge=body.merge, replace=body.replace
        )
    except engine.EngineError as exc:
        raise world_service.to_cloud_error(exc) from exc
    return WorldChangeResponse(**result)


@router.post(
    "/pockets/{pocket_id}/pins",
    response_model=PinResponse,
    status_code=201,
    dependencies=[Depends(_world_body_limit)],
)
async def save_pin(
    pocket_id: str,
    body: SavePinRequest,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.read")),
) -> PinResponse:
    """Pin a note on a paused game (anyone who can read the pocket)."""
    data = body.model_dump(exclude={"world"})
    pin = await pins.save(ctx.workspace_id, ctx.user_id, pocket_id, data, world=body.world)
    return PinResponse(**pin)


@router.get("/pockets/{pocket_id}/pins", response_model=PinListResponse)
async def list_pins(
    pocket_id: str,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.read")),
) -> PinListResponse:
    """The pocket's pins, newest first, without their actions."""
    rows = await pins.list_pins(ctx.workspace_id, ctx.user_id, pocket_id)
    return PinListResponse(pins=[PinResponse(**r) for r in rows])


@router.get("/pockets/{pocket_id}/pins/{pin_id}", response_model=PinResponse)
async def get_pin(
    pocket_id: str,
    pin_id: str,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.read")),
) -> PinResponse:
    """One pin with its actions."""
    return PinResponse(**await pins.get(ctx.workspace_id, ctx.user_id, pocket_id, pin_id))


@router.post("/pockets/{pocket_id}/pins/{pin_id}/replay", response_model=ReplayPinResponse)
async def replay_pin(
    pocket_id: str,
    pin_id: str,
    body: ReplayPinRequest,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.read")),
) -> ReplayPinResponse:
    """Rebuild the pin's moment through the engine, on its own world or today's."""
    try:
        result = await world_service.replay_pin(
            ctx.workspace_id, ctx.user_id, pocket_id, pin_id, on=body.on
        )
    except engine.EngineError as exc:
        raise world_service.to_cloud_error(exc) from exc
    return ReplayPinResponse(**result)


@router.patch("/pockets/{pocket_id}/pins/{pin_id}", response_model=PinResponse)
async def resolve_pin(
    pocket_id: str,
    pin_id: str,
    body: ResolvePinRequest,
    ctx: RequestContext = Depends(request_context),
    _: object = Depends(require_action_any_workspace("game.read")),
) -> PinResponse:
    """Close a pin with before/after replays. Edit access, or the pin's author
    marking it wontfix (checked in the service, so the MCP path is gated too)."""
    try:
        pin = await world_service.resolve_pin(
            ctx.workspace_id, ctx.user_id, pocket_id, pin_id, status=body.status, note=body.note
        )
    except engine.EngineError as exc:
        raise world_service.to_cloud_error(exc) from exc
    return PinResponse(**pin)
