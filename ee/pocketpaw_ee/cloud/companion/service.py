# companion/service.py — the user's companion pet agent: create once, resolve always.
#
# A pet is a normal Paw OS agent (captain's call): an ``Agent`` row in the
# user's workspace, private, owned by the user, ``soul_enabled`` so the soul
# file carries its persona, OCEAN "DNA" and memory. It is created through the
# shared ``agents_service.create`` path, never a second insert path.
#
# Identity is the ``CompanionPet`` claim row, unique on (workspace, user). The
# first caller to insert the claim creates the agent and binds its id; a
# concurrent caller loses the insert and waits for that id, so a double-submit
# yields one pet and one soul file. The pet is resolved through the claim, never
# by slug: the slug ``companion-<user_id>`` is only a preference, and if someone
# else already holds it the pet gets a suffixed slug instead of a 409.
#
# Pin contract (read by chat session resolution and the CM-4b voice bot):
#   ``companion_agent(workspace_id, user_id)`` -> the pet ``Agent`` or ``None``.
#   ``companion_agent_id(workspace_id, user_id)`` -> its id or ``None``.
#   The chosen TTS voice is ``agent.config.voice["voice_id"]`` (a Deepgram
#   Aura-2 model id from ``COMPANION_VOICES``); ``voice_of(agent)`` reads it and
#   falls back to the default when it is missing or not on the list.

from __future__ import annotations

import asyncio
import secrets
from datetime import UTC, datetime, timedelta

from pymongo.errors import DuplicateKeyError

from pocketpaw_ee.cloud._core.errors import CloudError, ConflictError, NotFound, ValidationError
from pocketpaw_ee.cloud.agents import service as agents_service
from pocketpaw_ee.cloud.agents.domain import Agent
from pocketpaw_ee.cloud.agents.dto import CreateAgentRequest
from pocketpaw_ee.cloud.companion.dto import OnboardingAnswers
from pocketpaw_ee.cloud.livekit.agent import DEFAULT_TTS_MODEL as DEFAULT_VOICE
from pocketpaw_ee.cloud.models.companion_pet import CompanionPet

# Aura-2 English voices offered at onboarding. The bot's own default
# (``livekit.agent.DEFAULT_TTS_MODEL``) is first and is what an unset pick falls back to.
COMPANION_VOICES: tuple[str, ...] = tuple(
    dict.fromkeys(
        (
            DEFAULT_VOICE,
            "aura-2-thalia-en",
            "aura-2-luna-en",
            "aura-2-helena-en",
            "aura-2-apollo-en",
            "aura-2-orion-en",
        )
    )
)

_PERSONA = (
    "You are {name}, the user's companion pet: a warm, loyal friend. You remember what "
    "they tell you, check in on how they are doing, keep replies short and kind, and "
    "never pretend to be human."
)


def ocean_from_answers(a: OnboardingAnswers) -> dict[str, float]:
    """Map the three answers onto an OCEAN preset. Neuroticism stays low: a pet is steady."""
    return {
        "openness": 0.85 if a.curiosity == "curious" else 0.5,
        "conscientiousness": 0.75 if a.curiosity == "steady" else 0.5,
        "extraversion": 0.85 if a.energy == "playful" else 0.4,
        "agreeableness": 0.9 if a.tone == "gentle" else 0.6,
        "neuroticism": 0.2,
    }


def _slug(user_id: str) -> str:
    return f"companion-{user_id}"


def voice_of(agent: Agent) -> str:
    """The pet's Aura-2 voice id; the default when unset or not on ``COMPANION_VOICES``."""
    voice = str((agent.config.voice or {}).get("voice_id") or "")
    return voice if voice in COMPANION_VOICES else DEFAULT_VOICE


# How long a loser of the claim race waits for the winner to bind the agent,
# and how old an unbound claim must be before it counts as abandoned.
_CLAIM_POLL_S = 0.1
_CLAIM_POLLS = 100
_CLAIM_ABANDONED = timedelta(seconds=60)


async def _find_claim(workspace_id: str, user_id: str) -> CompanionPet | None:
    return await CompanionPet.find_one(
        CompanionPet.workspace_id == workspace_id, CompanionPet.user_id == user_id
    )


async def _bound_agent(claim: CompanionPet) -> Agent | None:
    """The agent a claim points at, if it still exists and is the claimant's."""
    if not claim.agent_id:
        return None
    try:
        agent = await agents_service.get(claim.agent_id)
    except NotFound:
        return None
    ok = agent.owner == claim.user_id and agent.workspace_id == claim.workspace_id
    return agent if ok else None


def _abandoned(claim: CompanionPet) -> bool:
    created = claim.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return datetime.now(UTC) - created > _CLAIM_ABANDONED


async def companion_agent(workspace_id: str, user_id: str) -> Agent | None:
    """The user's pet agent in ``workspace_id``, or ``None`` before onboarding."""
    claim = await _find_claim(workspace_id, user_id)
    return await _bound_agent(claim) if claim is not None else None


async def companion_agent_id(workspace_id: str, user_id: str) -> str | None:
    """Session-pin hook: the agent a ``companion`` session runs as, or ``None``."""
    agent = await companion_agent(workspace_id, user_id)
    return agent.id if agent is not None else None


async def _create_pet(workspace_id: str, user_id: str, answers: OnboardingAnswers) -> Agent:
    voice = answers.voice or DEFAULT_VOICE
    ctx = agents_service.legacy_ctx(user_id, workspace_id)
    slugs = (_slug(user_id), f"companion-{user_id[-8:]}-{secrets.token_hex(4)}")
    for slug in slugs:
        body = CreateAgentRequest(
            name=answers.name,
            slug=slug,
            visibility="private",
            persona=_PERSONA.format(name=answers.name),
            soul_enabled=True,
            soul_archetype="The Companion",
            soul_ocean=ocean_from_answers(answers),
            voice={"enabled": True, "provider": "deepgram", "voice_id": voice},
            tags=["companion"],
        )
        try:
            return await agents_service.create(ctx, workspace_id, body)
        except ConflictError:
            # Slug held by another agent (possibly squatted): take the suffixed one.
            continue
    raise CloudError(503, "companion.slug_unavailable", "Could not pick a slug for the pet")


async def ensure_companion_agent(
    workspace_id: str, user_id: str, answers: OnboardingAnswers
) -> tuple[Agent, bool]:
    """Create the pet once; later and concurrent calls return the same one.

    Returns ``(agent, created)``. Answers on a repeat call are ignored: the soul
    already holds the pet's identity and onboarding is not an edit path.
    """
    answers = OnboardingAnswers.model_validate(answers)
    if (answers.voice or DEFAULT_VOICE) not in COMPANION_VOICES:
        raise ValidationError("companion.unknown_voice", f"Unknown voice '{answers.voice}'")

    for _ in range(_CLAIM_POLLS):
        claim = await _find_claim(workspace_id, user_id)
        if claim is not None:
            agent = await _bound_agent(claim)
            if agent is not None:
                return agent, False
            # Bound to a vanished agent, or never bound by a crashed winner: reclaim.
            if claim.agent_id or _abandoned(claim):
                await claim.delete()
                continue
            await asyncio.sleep(_CLAIM_POLL_S)  # the winner is still creating
            continue

        mine = CompanionPet(workspace_id=workspace_id, user_id=user_id)
        try:
            await mine.insert()
        except DuplicateKeyError:
            continue  # lost the race; read the winner's claim
        try:
            agent = await _create_pet(workspace_id, user_id, answers)
        except BaseException:
            await mine.delete()
            raise
        mine.agent_id = agent.id
        await mine.save()
        # no-event: the AgentCreated emitted by agents_service.create covers it.
        return agent, True

    raise CloudError(503, "companion.busy", "Your pet is still being created; try again")
