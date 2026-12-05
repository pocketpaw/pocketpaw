# ee/pocketpaw_ee/game/world_service.py — the composed game world of a game
# pocket: read it, change it through the engine, play it headless, view what its
# blocks resolve to, describe the vocabulary. Both the HTTP routes
# (game/router.py) and the /game agent's MCP tools (agent/mcp_servers/game.py)
# call these, so the two share one gate.
#
# Invariants:
#   * a change runs the engine's ``merge`` (merge-patch or replace, then the full
#     check) BEFORE anything is saved; ``ok:false`` returns the problems and saves
#     NOTHING, so a stored world always passed its check;
#   * the save is a compare-and-set on the world's revision counter, so two
#     agents merging at once cannot silently drop one change (409, read again);
#   * a world Mongo can't store safely ($ / . keys, ints past int64) is a 422
#     from pockets.service.set_game_world, and nothing is saved;
#   * the request is size-capped here, not only at the HTTP edge, so the MCP path
#     is capped too;
#   * persistence goes through ``pockets.service`` (the only Pocket writer); this
#     module never touches a Beanie document.
# Pins (game/pins.py) are replayed here: ``replay_pin`` runs the engine's
# ``play`` with the pin's world and actions up to its tick, and ``resolve_pin``
# stores the before/after replays as the pin's fix.
# Engine failures surface as ``engine.EngineError``; ``to_cloud_error`` maps them
# to the HTTP envelope (503 engine not installed, 504, 400, 502).

"""Composed game world: read, merge through the engine, play, describe, replay pins."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pocketpaw_ee.cloud._core.errors import (
    BadRequest,
    CloudError,
    ConflictError,
    PayloadTooLarge,
    ValidationError,
)
from pocketpaw_ee.game import engine

#: Largest serialized ``replace`` / ``merge`` accepted, and largest stored world.
MAX_WORLD_BYTES = 1024 * 1024
#: The engine's own ceiling on a headless run.
MAX_PLAY_SECONDS = 600
PLAY_BOTS = ("idle", "greedy")

_ENGINE_STATUS = {"engine_missing": 503, "engine_busy": 503, "timeout": 504, "bad_input": 400}


def to_cloud_error(exc: engine.EngineError) -> CloudError:
    """The HTTP envelope for an engine failure."""
    status = _ENGINE_STATUS.get(exc.code, 502)
    message = {"engine_missing": "engine not installed", "engine_busy": "engine busy"}.get(
        exc.code, exc.message
    )
    return CloudError(status, f"game.{exc.code}", message)


def _size(value: Any) -> int:
    return len(json.dumps(value, separators=(",", ":")).encode("utf-8"))


async def read_world(workspace_id: str, user_id: str, pocket_id: str) -> dict:
    """``{world, report, rev}`` of the pocket (world and report ``None`` before the
    first change; ``rev`` counts saved changes)."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    return await pockets_service.get_game_world(workspace_id, user_id, pocket_id)


async def change_world(
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    *,
    merge: dict | None = None,
    replace: dict | None = None,
) -> dict:
    """Apply exactly one of ``merge`` (RFC 7386 merge-patch, null deletes) or
    ``replace`` through the engine and save it only when the check passes.

    Returns ``{ok, world, problems, warnings, report, rev}``; on ``ok:false`` the
    world is the refused one, nothing was saved and ``rev`` is unchanged."""
    if (merge is None) == (replace is None):
        raise ValidationError("game.invalid_world_change", "Send exactly one of merge or replace.")
    change = merge if merge is not None else replace
    if not isinstance(change, dict):
        raise ValidationError("game.invalid_world_change", "merge / replace must be an object.")
    if _size(change) > MAX_WORLD_BYTES:
        raise PayloadTooLarge(
            "game.world_too_large", f"The change is over {MAX_WORLD_BYTES} bytes."
        )

    from pocketpaw_ee.cloud.pockets import service as pockets_service

    current = await pockets_service.get_game_world(workspace_id, user_id, pocket_id, for_edit=True)
    payload: dict[str, Any] = {"world": current["world"] or {}}
    payload["replace" if replace is not None else "merge"] = change
    result = await engine.run("merge", payload)

    world = result.get("world")
    ok = bool(result.get("ok")) and isinstance(world, dict)
    problems = list(result.get("problems") or [])
    if ok and _size(world) > MAX_WORLD_BYTES:
        ok = False
        problems.append(f"the merged world is over {MAX_WORLD_BYTES} bytes")
    out = {
        "ok": ok,
        "world": world,
        "problems": problems,
        "warnings": list(result.get("warnings") or []),
        "report": result.get("report") or {},
        "rev": current["rev"] + 1 if ok else current["rev"],
    }
    if ok:
        await pockets_service.set_game_world(
            workspace_id,
            user_id,
            pocket_id,
            base_rev=current["rev"],
            world=world,
            report=out["report"],
        )
    return out


async def play_world(
    workspace_id: str, user_id: str, pocket_id: str, *, seconds: float, bot: str | None = None
) -> dict:
    """A headless run of the saved world: outcome, time, final counters and an
    event count (the event list itself stays out of the answer)."""
    if bot is not None and bot not in PLAY_BOTS:
        raise ValidationError("game.invalid_bot", f"bot must be one of {', '.join(PLAY_BOTS)}.")
    current = await read_world(workspace_id, user_id, pocket_id)
    if not current["world"]:
        raise BadRequest("game.no_world", "This pocket has no composed world yet.")
    seconds = min(max(float(seconds), 0.0), MAX_PLAY_SECONDS)
    payload: dict[str, Any] = {"world": current["world"], "seconds": seconds}
    if bot is not None:
        payload["bot"] = bot
    result = await engine.run("play", payload)
    counters = result.get("counters")
    return {
        "outcome": result.get("outcome"),
        "time": result.get("time"),
        "counters": counters[-1] if isinstance(counters, list) and counters else None,
        "events": len(result.get("events") or []),
        "error": result.get("error"),
        "warnings": list(result.get("warnings") or []),
    }


async def view_world(world: dict) -> dict:
    """The engine's resolved view of a block world: ``{ok, game, parts, things,
    warnings}`` (the game section, every part in use with its source, every thing
    with its hex and the block it came from). Needs the engine; ``read_world``
    does not, so the REST read keeps working where no engine is installed."""
    return await engine.run("view", {"world": world})


async def describe() -> dict:
    """The engine's vocabulary (traits, effects, reactions, when, ops, verbs, ...)."""
    return await engine.run("describe", {})


def _reproduced(seen: dict, state: dict) -> bool:
    """The replay shows what the player saw: same counters, and every nearby
    thing they saw is there with the same kind and hp."""
    if (state.get("counters") or {}) != (seen.get("counters") or {}):
        return False
    things = {t.get("id"): t for t in state.get("things") or [] if isinstance(t, dict)}
    for near in seen.get("near") or []:
        thing = things.get(near.get("id"))
        if thing is None or thing.get("kind") != near.get("kind"):
            return False
        if thing.get("hp") != near.get("hp"):
            return False
    return True


async def _replay(workspace_id: str, user_id: str, pocket_id: str, pin: dict, on: str) -> dict:
    from pocketpaw_ee.game import pins

    if on == "pin":
        world = await pins.world_for(workspace_id, pocket_id, pin["world_rev"])
        rev = pin["world_rev"]
        if world is None:
            raise ConflictError(
                "game.pin_world_gone", "This pin's world is no longer kept; replay it on current."
            )
    elif on == "current":
        current = await read_world(workspace_id, user_id, pocket_id)
        world, rev = current["world"], current["rev"]
        if not world:
            raise BadRequest("game.no_world", "This pocket has no composed world yet.")
    else:
        raise ValidationError("game.invalid_replay", "on must be pin or current.")
    result = await engine.run(
        "play",
        {
            "world": world,
            "actions": pin["actions"],
            "until": pin["tick"],
            "focus": {"hex": pin["hex"], "radius": 1},
        },
    )
    state = result.get("state")
    if not isinstance(state, dict):
        raise engine.EngineError(
            "no_state", "The game engine did not return a state; it may predate replay."
        )
    return {
        "state": state,
        "reproduced": _reproduced(pin["seen"], state) if on == "pin" else None,
        "world_rev": rev,
        "on": on,
    }


async def replay_pin(
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    pin_id: str,
    *,
    on: Literal["pin", "current"] = "pin",
) -> dict:
    """Rebuild a pin's moment: ``{state, reproduced, world_rev, on}``. ``on="pin"``
    runs the world the pin was made on and says whether the state matches what
    the player saw; ``on="current"`` runs today's world (``reproduced`` null)."""
    from pocketpaw_ee.game import pins

    pin = await pins.get(workspace_id, user_id, pocket_id, pin_id)
    return await _replay(workspace_id, user_id, pocket_id, pin, on)


async def resolve_pin(
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    pin_id: str,
    *,
    status: Literal["fixed", "wontfix"],
    note: str = "",
) -> dict:
    """Close a pin: edit access, or its author marking it ``wontfix``. Stores
    ``fix = {note, before, after, by, at}``, ``before`` the replay on the pin's
    world and ``after`` the replay on the current one. Returns the pin."""
    from pocketpaw_ee.game import pins

    if status not in ("fixed", "wontfix"):
        raise ValidationError("game.invalid_pin_status", "status must be fixed or wontfix.")
    if len(note) > pins.MAX_NOTE:
        raise ValidationError("game.invalid_pin", f"note is over {pins.MAX_NOTE} characters.")
    pin = await pins.get(workspace_id, user_id, pocket_id, pin_id)
    if pin["status"] != "open":
        raise ConflictError("game.pin_closed", "This pin is already resolved.")
    # Refuse before spending two engine runs.
    await pins.check_resolve(workspace_id, user_id, pocket_id, pin, status)
    before = await _replay(workspace_id, user_id, pocket_id, pin, "pin")
    after = await _replay(workspace_id, user_id, pocket_id, pin, "current")
    fix = {
        "note": note,
        "before": before,
        "after": after,
        "by": user_id,
        "at": datetime.now(UTC).isoformat(),
    }
    return await pins.resolve(workspace_id, user_id, pocket_id, pin_id, status=status, fix=fix)


__all__ = [
    "MAX_PLAY_SECONDS",
    "MAX_WORLD_BYTES",
    "change_world",
    "describe",
    "play_world",
    "read_world",
    "replay_pin",
    "resolve_pin",
    "to_cloud_error",
    "view_world",
]
