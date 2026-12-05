# ee/pocketpaw_ee/game/dto.py — request/response DTOs for the /api/v1/game
# REST surface (running worlds and the composed world). Mirrors the sites/dto.py
# posture: distinct <Op>Request and <...>Response classes, never one model for
# both directions. The beat summary, the world snapshot, the composed world and
# its check report stay UNMODELED dicts on purpose: their shapes are owned by
# soul-protocol's GameWorld and by paw-engine, and a Pydantic mirror here would
# drift the moment either grows a field. The pin request reuses pins.PinIn so the
# HTTP edge and the store validate one shape; the replayed engine state stays a
# dict for the same reason the world does. Field names are a fixed contract; the
# /game frontend is built against them.

"""DTOs for the game-worlds REST surface."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from pocketpaw_ee.game.pins import MAX_NOTE, PinIn


class StartWorldRequest(BaseModel):
    """POST /game/worlds — wake a game pocket into a live world."""

    pocket_id: str = Field(min_length=1, max_length=64)


class StartWorldResponse(BaseModel):
    """The new world handle + the HUD bootstrap snapshot (engine-stamped)."""

    world_id: str
    snapshot: dict


class BeatRequest(BaseModel):
    """POST /game/worlds/{wid}/beat — one player line into the world.

    ``kind`` absent → the deterministic keyword classifier decides.
    ``npc`` absent → the beat routes to the world's first NPC.
    """

    player: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=2000)
    kind: str | None = Field(default=None, max_length=40)
    npc: str | None = Field(default=None, max_length=80)


class EventsResponse(BaseModel):
    """GET /game/worlds/{wid}/events?since=N — events with t > since."""

    events: list[dict]


class ReputationRequest(BaseModel):
    """POST /game/worlds/{wid}/reputation — an NPC reads a player's
    portable reputation and reacts."""

    npc: str = Field(min_length=1, max_length=80)
    player: str = Field(min_length=1, max_length=80)


class ReputationResponse(BaseModel):
    """The reaction line + the notoriety band it was driven by."""

    npc: str
    player: str
    line: str
    notoriety: str


class SeedExampleResponse(BaseModel):
    """POST /game/seed_example — the canonical Butcher pocket (created or
    found; ``created`` says which)."""

    pocket_id: str
    created: bool


class WorldChangeRequest(BaseModel):
    """POST /game/pockets/{id}/world — EXACTLY ONE of ``replace`` (a whole
    world) or ``merge`` (an RFC 7386 merge-patch; null deletes a key). Both or
    neither is a 422."""

    replace: dict | None = None
    merge: dict | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> WorldChangeRequest:
        if (self.replace is None) == (self.merge is None):
            raise ValueError("Body must carry exactly one of 'replace' or 'merge'.")
        return self


class WorldResponse(BaseModel):
    """GET /game/pockets/{id}/world — the saved world and its last check
    report (both null before the first change)."""

    world: dict | None
    report: dict | None
    rev: int = 0


class WorldChangeResponse(BaseModel):
    """The engine's answer to a change. ``ok`` false → nothing was saved and
    ``world`` is the refused world; ``problems`` say why."""

    ok: bool
    world: dict | None
    problems: list[str]
    warnings: list[str]
    report: dict
    rev: int = 0


class SavePinRequest(PinIn):
    """POST /game/pockets/{id}/pins — a pin, plus ``world`` only when the
    pocket's rev moved past ``world_rev`` mid-game."""

    world: dict | None = None


class PinResponse(BaseModel):
    """A pin. ``actions`` is absent from list answers."""

    id: str
    note: str
    tick: int
    hex: list[int]
    thing: str | None
    world_rev: int
    engine: str
    seen: dict
    status: str
    fix: dict | None
    by: str
    created: str
    actions: list[dict] | None = None


class PinListResponse(BaseModel):
    """GET /game/pockets/{id}/pins — newest first, without actions."""

    pins: list[PinResponse]


class ReplayPinRequest(BaseModel):
    """POST /game/pockets/{id}/pins/{pin_id}/replay."""

    on: Literal["pin", "current"] = "pin"


class ReplayPinResponse(BaseModel):
    """The engine's state at the pin's tick; ``reproduced`` is null for current."""

    state: dict
    reproduced: bool | None
    world_rev: int
    on: str


class ResolvePinRequest(BaseModel):
    """PATCH /game/pockets/{id}/pins/{pin_id} — close a pin."""

    status: Literal["fixed", "wontfix"]
    note: str = Field(default="", max_length=MAX_NOTE)
