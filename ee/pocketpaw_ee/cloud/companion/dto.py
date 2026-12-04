# companion/dto.py — wire shapes for the companion pet agent endpoints.
# No domain.py: the pet IS an ``agents.domain.Agent``, reused as-is.

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class OnboardingAnswers(BaseModel):
    """The three onboarding questions plus a name and a voice pick."""

    name: str = Field(default="Paw", min_length=1, max_length=40)
    energy: Literal["calm", "playful"]
    tone: Literal["gentle", "straight"]
    curiosity: Literal["steady", "curious"]
    voice: str | None = None


class CompanionAgentResponse(BaseModel):
    """``GET``/``POST /companion/agent``: the pet's id, whether this call made it, its voice."""

    agent_id: str
    created: bool
    voice: str
