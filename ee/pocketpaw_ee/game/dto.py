# ee/pocketpaw_ee/game/dto.py — request/response DTOs for the /api/v1/game
# REST surface (running worlds and the composed world). Mirrors the sites/dto.py
# posture: distinct <Op>Request and <...>Response classes, never one model for
# both directions. The beat summary, the world snapshot, the composed world and
# its check report stay UNMODELED dicts on purpose: their shapes are owned by
# soul-protocol's GameWorld and by paw-engine, and a Pydantic mirror here would
# drift the moment either grows a field. Field names are a fixed contract; the
# /game frontend is built against them.

"""DTOs for the game-worlds REST surface."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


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


class WorldChangeResponse(BaseModel):
    """The engine's answer to a change. ``ok`` false → nothing was saved and
    ``world`` is the refused world; ``problems`` say why."""

    ok: bool
    world: dict | None
    problems: list[str]
    warnings: list[str]
    report: dict
