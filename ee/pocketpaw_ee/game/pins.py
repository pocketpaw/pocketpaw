# ee/pocketpaw_ee/game/pins.py — "pin a comment" on a paused game: the pin
# shape, its two Beanie docs and the store (save, list, get, resolve,
# delete_for_pocket). world_service.replay_pin / resolve_pin run the engine on
# top of this; the REST routes and the /game agent's MCP tools both call here.
#
# Invariants:
#   * pins never live on the pocket doc (it is loaded whole on every world
#     read): ``game_pins`` holds pins, ``game_pin_worlds`` holds one world copy
#     per (pocket, rev), shared by every pin made on that rev;
#   * every call goes through ``pockets.service.get_game_world`` first, so the
#     cross-workspace 404, the non-game 400 and the read check are the world's;
#   * the shape is validated here (not only at the HTTP edge) so the MCP path is
#     checked too; junk is a 422, a full pocket is a 429;
#   * a world copy for the pocket's CURRENT rev is always the server's world; a
#     client-sent world is stored only for an older rev (> 0) with no copy yet,
#     and only once the engine's ``validate`` passes (no engine: refused, 503);
#   * a world copy is dropped when no OPEN pin references it (on resolve).

"""Game pins: pause, point at a hex, leave a note; replay it later."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

import pymongo
from beanie import Document, PydanticObjectId
from bson.errors import InvalidId
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, field_validator
from pydantic import ValidationError as PydanticValidationError
from pymongo.errors import DuplicateKeyError

from pocketpaw_ee.cloud._core.errors import (
    CloudError,
    ConflictError,
    Forbidden,
    NotFound,
    PayloadTooLarge,
    ValidationError,
)
from pocketpaw_ee.game import engine
from pocketpaw_ee.game.world_service import MAX_WORLD_BYTES, _size, to_cloud_error

MAX_ACTIONS = 300
MAX_NOTE = 500
#: 10 minutes at 30 ticks a second, the engine's own play ceiling.
MAX_TICK = 18000
TICKS_PER_SECOND = 30
MAX_OPEN_PER_PERSON = 10
MAX_OPEN_PER_POCKET = 50
MAX_NEAR = 50
MAX_COUNTERS = 50
#: List answers stop here; resolved pins pile up with no other bound.
MAX_LIST = 200

PinStatus = Literal["open", "fixed", "wontfix"]
#: Ids, kinds and counter names: player-written strings that reach the agent,
#: so they are id-shaped (no spaces, no prose). ``#`` and ``,`` cover the
#: engine's layout ids ("q,r#n"). Mongo safety is still checked in ``save``.
_Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:,#-]{1,64}$")]
_Key = _Id
#: The engine's tile key: "q,r".
_Tile = Annotated[str, StringConstraints(pattern=r"^-?\d{1,4},-?\d{1,4}$")]
_Num = Annotated[int | float, Field(allow_inf_nan=False)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Build(_Strict):
    kind: _Id
    tile: _Tile


class BuildAction(_Strict):
    t: Annotated[int | float, Field(ge=0, le=MAX_TICK / TICKS_PER_SECOND, allow_inf_nan=False)]
    build: _Build


class SellAction(_Strict):
    t: Annotated[int | float, Field(ge=0, le=MAX_TICK / TICKS_PER_SECOND, allow_inf_nan=False)]
    sell: _Id


class Near(_Strict):
    id: _Id
    kind: _Id
    hp: _Num | None = None


class Seen(_Strict):
    counters: dict[_Key, _Num] = Field(max_length=MAX_COUNTERS)
    near: list[Near] = Field(default_factory=list, max_length=MAX_NEAR)


class PinIn(_Strict):
    """What a client may send for a new pin. ``id``, ``by``, ``created``,
    ``status`` and ``fix`` are the server's and refused here."""

    note: Annotated[str, StringConstraints(min_length=1, max_length=MAX_NOTE)]
    tick: Annotated[StrictInt, Field(ge=0, le=MAX_TICK)]
    hex: tuple[StrictInt, StrictInt]
    thing: _Id | None = None
    world_rev: Annotated[StrictInt, Field(ge=0)]
    #: The vendored paw-engine VERSION: a git SHA, so no player text rides it.
    engine: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{7,40}$")] = ""
    actions: list[BuildAction | SellAction] = Field(default_factory=list, max_length=MAX_ACTIONS)
    seen: Seen

    @field_validator("hex")
    @classmethod
    def _hex_range(cls, v: tuple[int, int]) -> tuple[int, int]:
        if any(abs(n) > 999_999 for n in v):
            raise ValueError("hex coordinates out of range")
        return v


class GamePin(Document):
    """One pin on a game pocket. Only this module touches it."""

    workspace: str
    pocket: str
    note: str
    tick: int
    hex: list[int]
    thing: str | None = None
    world_rev: int
    engine: str = ""
    actions: list[dict[str, Any]] = Field(default_factory=list)
    seen: dict[str, Any]
    status: PinStatus = "open"
    fix: dict[str, Any] | None = None
    by: str
    created: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "game_pins"
        indexes = [
            pymongo.IndexModel(
                [("workspace", 1), ("pocket", 1), ("status", 1)], name="pocket_status"
            ),
        ]


class GamePinWorld(Document):
    """The world a pin was made on: one copy per (pocket, rev), shared."""

    workspace: str
    pocket: str
    rev: int
    world: dict[str, Any]

    class Settings:
        name = "game_pin_worlds"
        indexes = [
            pymongo.IndexModel(
                [("workspace", 1), ("pocket", 1), ("rev", 1)], name="pocket_rev", unique=True
            ),
        ]


def _out(doc: GamePin, *, actions: bool = True) -> dict:
    out = {
        "id": str(doc.id),
        "note": doc.note,
        "tick": doc.tick,
        "hex": list(doc.hex),
        "thing": doc.thing,
        "world_rev": doc.world_rev,
        "engine": doc.engine,
        "seen": doc.seen,
        "status": doc.status,
        "fix": doc.fix,
        "by": doc.by,
        "created": doc.created.isoformat(),
    }
    if actions:
        out["actions"] = doc.actions
    return out


async def _gate(workspace_id: str, user_id: str, pocket_id: str, *, for_edit: bool = False) -> dict:
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    return await pockets_service.get_game_world(workspace_id, user_id, pocket_id, for_edit=for_edit)


def _validate(data: dict) -> PinIn:
    try:
        return PinIn.model_validate(data)
    except PydanticValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:5]
        )
        raise ValidationError("game.invalid_pin", f"The pin is not valid: {problems}.") from exc


async def _fetch(workspace_id: str, pocket_id: str, pin_id: str) -> GamePin:
    try:
        oid = PydanticObjectId(pin_id)
    except (InvalidId, TypeError, ValueError):
        raise NotFound("game_pin", pin_id) from None
    doc = await GamePin.find_one(
        GamePin.id == oid, GamePin.workspace == workspace_id, GamePin.pocket == pocket_id
    )
    if doc is None:
        raise NotFound("game_pin", pin_id)
    return doc


async def _store_world(workspace_id: str, pocket_id: str, rev: int, world: dict) -> None:
    try:
        await GamePinWorld(workspace=workspace_id, pocket=pocket_id, rev=rev, world=world).insert()
    except DuplicateKeyError:
        pass  # a concurrent first save stored it; that copy is the one


async def _check_client_world(world: dict, rev: int) -> None:
    """A client-sent world must be for a rev the pocket had (``save`` already
    refused revs past the current one) and pass the engine's ``validate``.
    Fails closed: no engine, no client world (503 via ``to_cloud_error``)."""
    if rev <= 0:
        raise ValidationError(
            "game.invalid_pin_world", "world_rev is not a saved world of this pocket."
        )
    try:
        result = await engine.run("validate", {"world": world})
    except engine.EngineError as exc:
        raise to_cloud_error(exc) from exc
    if not result.get("ok"):
        problems = "; ".join(str(p) for p in list(result.get("problems") or [])[:5])
        raise ValidationError(
            "game.invalid_pin_world",
            f"The pin's world is not a valid world: {problems or 'unknown'}.",
        )


async def save(
    workspace_id: str, user_id: str, pocket_id: str, data: dict, *, world: dict | None = None
) -> dict:
    """Validate and store a pin (anyone who can read the pocket). ``world`` is
    the world the pin was made on, needed only when ``world_rev`` is older than
    the pocket's rev and no copy of that rev is stored yet (409 otherwise)."""
    pin = _validate(data)
    current = await _gate(workspace_id, user_id, pocket_id)
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    problem = pockets_service.game_json_problem(pin.seen.model_dump(), "seen")
    if problem:
        raise ValidationError("game.invalid_pin", f"The pin is not valid: {problem}.")
    if not current["world"] or pin.world_rev > current["rev"]:
        raise ValidationError("game.invalid_pin", "world_rev is not a saved world of this pocket.")

    # ponytail: count-then-insert races by one or two pins; a cap, not a quota.
    open_q = {"workspace": workspace_id, "pocket": pocket_id, "status": "open"}
    if await GamePin.find(open_q).count() >= MAX_OPEN_PER_POCKET:
        raise CloudError(
            429, "game.pin_limit", f"This pocket has {MAX_OPEN_PER_POCKET} open pins already."
        )
    if await GamePin.find({**open_q, "by": user_id}).count() >= MAX_OPEN_PER_PERSON:
        raise CloudError(
            429, "game.pin_limit", f"You have {MAX_OPEN_PER_PERSON} open pins on this pocket."
        )

    rev = pin.world_rev
    copy = await GamePinWorld.find_one({"workspace": workspace_id, "pocket": pocket_id, "rev": rev})
    if copy is None:
        if rev == current["rev"]:
            await _store_world(workspace_id, pocket_id, rev, current["world"])
        elif world is None:
            raise ConflictError(
                "game.pin_world_needed",
                "The world changed since this game started. Send the world the pin was made on.",
            )
        else:
            if not isinstance(world, dict):
                raise ValidationError("game.invalid_pin", "world must be an object.")
            if _size(world) > MAX_WORLD_BYTES:
                raise PayloadTooLarge(
                    "game.world_too_large", f"The world is over {MAX_WORLD_BYTES} bytes."
                )
            problem = pockets_service.game_json_problem(world, "world")
            if problem:
                raise ValidationError("game.invalid_world", f"The world can't be saved: {problem}.")
            await _check_client_world(world, rev)
            # ponytail: a valid world at a real past rev is still the client's
            # word; matching it against the game_world version timeline is the upgrade.
            await _store_world(workspace_id, pocket_id, rev, world)

    doc = GamePin(
        workspace=workspace_id,
        pocket=pocket_id,
        note=pin.note,
        tick=pin.tick,
        hex=list(pin.hex),
        thing=pin.thing,
        world_rev=rev,
        engine=pin.engine,
        actions=[a.model_dump() for a in pin.actions],
        seen=pin.seen.model_dump(),
        by=user_id,
    )
    await doc.insert()
    # no-event: pins are read on demand by the /game board; nothing subscribes yet.
    return _out(doc)


async def list_pins(workspace_id: str, user_id: str, pocket_id: str) -> list[dict]:
    """The pocket's pins, newest first, without their actions (at most MAX_LIST)."""
    await _gate(workspace_id, user_id, pocket_id)
    docs = (
        await GamePin.find({"workspace": workspace_id, "pocket": pocket_id})
        .sort([("created", pymongo.DESCENDING)])
        .limit(MAX_LIST)
        .to_list()
    )
    return [_out(d, actions=False) for d in docs]


async def get(workspace_id: str, user_id: str, pocket_id: str, pin_id: str) -> dict:
    """One pin with its actions (read access)."""
    await _gate(workspace_id, user_id, pocket_id)
    return _out(await _fetch(workspace_id, pocket_id, pin_id))


async def world_for(workspace_id: str, pocket_id: str, rev: int) -> dict | None:
    """The stored world copy for ``rev``, or ``None`` once it was dropped.
    No access check: callers have already passed ``get``."""
    copy = await GamePinWorld.find_one({"workspace": workspace_id, "pocket": pocket_id, "rev": rev})
    return copy.world if copy else None


async def check_resolve(
    workspace_id: str, user_id: str, pocket_id: str, pin: dict, status: str
) -> None:
    """May ``user_id`` resolve ``pin`` to ``status``? Edit access, or the pin's
    own author setting ``wontfix``. Raises Forbidden."""
    try:
        await _gate(workspace_id, user_id, pocket_id, for_edit=True)
    except Forbidden:
        if not (status == "wontfix" and pin["by"] == user_id):
            raise


async def resolve(
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    pin_id: str,
    *,
    status: Literal["fixed", "wontfix"],
    fix: dict,
) -> dict:
    """Close an OPEN pin with ``fix`` and drop its world copy when no open pin
    still needs it. Checks access itself; 409 when the pin is already closed."""
    if status not in ("fixed", "wontfix"):
        raise ValidationError("game.invalid_pin_status", "status must be fixed or wontfix.")
    pin = await get(workspace_id, user_id, pocket_id, pin_id)
    await check_resolve(workspace_id, user_id, pocket_id, pin, status)
    result = await GamePin.get_pymongo_collection().update_one(
        {"_id": PydanticObjectId(pin["id"]), "status": "open"},
        {"$set": {"status": status, "fix": fix}},
    )
    if result.modified_count != 1:
        raise ConflictError("game.pin_closed", "This pin is already resolved.")
    still_open = await GamePin.find(
        {
            "workspace": workspace_id,
            "pocket": pocket_id,
            "world_rev": pin["world_rev"],
            "status": "open",
        }
    ).count()
    if not still_open:
        await GamePinWorld.find(
            {"workspace": workspace_id, "pocket": pocket_id, "rev": pin["world_rev"]}
        ).delete()
    # no-event: as for save.
    return {**pin, "status": status, "fix": fix}


async def delete_for_pocket(workspace_id: str, pocket_id: str) -> None:
    """Drop every pin and world copy of a deleted pocket (no access check: the
    pocket delete already passed the owner check)."""
    q = {"workspace": workspace_id, "pocket": pocket_id}
    await GamePin.find(q).delete()
    await GamePinWorld.find(q).delete()


__all__ = [
    "MAX_ACTIONS",
    "MAX_LIST",
    "MAX_NOTE",
    "MAX_OPEN_PER_PERSON",
    "MAX_OPEN_PER_POCKET",
    "MAX_TICK",
    "GamePin",
    "GamePinWorld",
    "PinIn",
    "check_resolve",
    "delete_for_pocket",
    "get",
    "list_pins",
    "resolve",
    "save",
    "world_for",
]
