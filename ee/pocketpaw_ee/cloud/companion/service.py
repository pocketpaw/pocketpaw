# companion/service.py — the user's companion pet agent: create once, resolve always.
#
# A pet is a normal Paw OS agent (captain's call): an ``Agent`` row in the
# user's workspace, private, owned by the user, ``soul_enabled`` so the soul
# file carries its persona, OCEAN "DNA" and memory. It is created through the
# shared ``agents_service.create`` path, never a second insert path.
#
# Identity is ``(workspace, slug="companion-<user_id>", owner=user_id)``. The
# slug is per user, so two members of one workspace get two agents and two
# soul files (``souls/<workspace>/companion-<user_id>.soul``), and the
# (workspace, slug) uniqueness the create path enforces makes creation
# idempotent even under a double-submit.
#
# Pin contract (read by chat session resolution and the CM-4b voice bot):
#   ``companion_agent(workspace_id, user_id)`` -> the pet ``Agent`` or ``None``.
#   ``companion_agent_id(workspace_id, user_id)`` -> its id or ``None``.
#   The chosen TTS voice is ``agent.config.voice["voice_id"]`` (a Deepgram
#   Aura-2 model id from ``COMPANION_VOICES``); ``voice_of(agent)`` reads it with
#   the default fallback.

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from pocketpaw_ee.cloud._core.errors import ConflictError, NotFound, ValidationError
from pocketpaw_ee.cloud.agents import service as agents_service
from pocketpaw_ee.cloud.agents.domain import Agent
from pocketpaw_ee.cloud.agents.dto import CreateAgentRequest
from pocketpaw_ee.cloud.livekit.agent import _TTS_MODEL as DEFAULT_VOICE

# Aura-2 English voices offered at onboarding. The bot's own default
# (``livekit.agent._TTS_MODEL``) is first and is what an unset pick falls back to.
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


class OnboardingAnswers(BaseModel):
    """The three onboarding questions plus a name and a voice pick."""

    name: str = Field(default="Paw", min_length=1, max_length=40)
    energy: Literal["calm", "playful"]
    tone: Literal["gentle", "straight"]
    curiosity: Literal["steady", "curious"]
    voice: str | None = None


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
    """The pet's Aura-2 voice id, falling back to the bot default."""
    voice = agent.config.voice or {}
    return str(voice.get("voice_id") or DEFAULT_VOICE)


async def companion_agent(workspace_id: str, user_id: str) -> Agent | None:
    """The user's pet agent in ``workspace_id``, or ``None`` before onboarding."""
    try:
        agent = await agents_service.get_by_slug(workspace_id, _slug(user_id))
    except NotFound:
        return None
    # The slug embeds the user id; the owner check is belt and braces.
    return agent if agent.owner == user_id else None


async def companion_agent_id(workspace_id: str, user_id: str) -> str | None:
    """Session-pin hook: the agent a ``companion`` session runs as, or ``None``."""
    agent = await companion_agent(workspace_id, user_id)
    return agent.id if agent is not None else None


async def ensure_companion_agent(
    workspace_id: str, user_id: str, answers: OnboardingAnswers
) -> tuple[Agent, bool]:
    """Create the pet once; later calls return the existing one unchanged.

    Returns ``(agent, created)``. Answers on a repeat call are ignored: the soul
    already holds the pet's identity and onboarding is not an edit path.
    """
    existing = await companion_agent(workspace_id, user_id)
    if existing is not None:
        return existing, False

    voice = answers.voice or DEFAULT_VOICE
    if voice not in COMPANION_VOICES:
        raise ValidationError("companion.unknown_voice", f"Unknown voice '{voice}'")

    body = CreateAgentRequest(
        name=answers.name,
        slug=_slug(user_id),
        visibility="private",
        persona=_PERSONA.format(name=answers.name),
        soul_enabled=True,
        soul_archetype="The Companion",
        soul_ocean=ocean_from_answers(answers),
        voice={"enabled": True, "provider": "deepgram", "voice_id": voice},
        tags=["companion"],
    )
    try:
        agent = await agents_service.create(
            agents_service.legacy_ctx(user_id, workspace_id), workspace_id, body
        )
    except ConflictError:
        # A concurrent first call won the slug; return its agent.
        raced = await companion_agent(workspace_id, user_id)
        if raced is None:
            raise
        return raced, False
    return agent, True
