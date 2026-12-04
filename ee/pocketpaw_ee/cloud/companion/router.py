# companion/router.py — HTTP surface for the companion pet agent.
#
#   GET  /api/v1/companion/agent   -> {agent_id, created: false, voice}; 404 before onboarding
#   POST /api/v1/companion/agent   body: OnboardingAnswers -> {agent_id, created, voice}
#                                  (same ``agent.create`` action gate as POST /agents)
#   GET  /api/v1/companion/voices  -> {voices: [...], default, voice_call}
#                                  (``voice_call``: the COMPANION_VOICE flag, so the
#                                  client shows the mic only when the room route is on)
#
# Thin: identity from the cloud deps (``current_workspace_id`` depends on
# ``current_active_user``, so an anonymous caller never reaches a handler),
# everything else in ``companion.service``. Errors are ``CloudError``s.

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from pocketpaw_ee.cloud._core.deps import (
    current_user_id,
    current_workspace_id,
    require_action_any_workspace,
)
from pocketpaw_ee.cloud._core.errors import NotFound
from pocketpaw_ee.cloud.companion import service
from pocketpaw_ee.cloud.companion.dto import CompanionAgentResponse, OnboardingAnswers
from pocketpaw_ee.cloud.license import require_license

router = APIRouter(prefix="/companion", tags=["Companion"], dependencies=[Depends(require_license)])


def _wire(agent: Any, created: bool) -> CompanionAgentResponse:
    return CompanionAgentResponse(agent_id=agent.id, created=created, voice=service.voice_of(agent))


@router.get("/agent")
async def get_companion_agent(
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
) -> CompanionAgentResponse:
    agent = await service.companion_agent(workspace_id, user_id)
    if agent is None:
        raise NotFound("companion_agent")
    return _wire(agent, False)


@router.post("/agent", dependencies=[Depends(require_action_any_workspace("agent.create"))])
async def create_companion_agent(
    body: OnboardingAnswers,
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
) -> CompanionAgentResponse:
    agent, created = await service.ensure_companion_agent(workspace_id, user_id, body)
    return _wire(agent, created)


@router.get("/voices")
async def list_voices(_user_id: str = Depends(current_user_id)) -> dict[str, Any]:
    from pocketpaw_ee.cloud.livekit.companion import enabled

    return {
        "voices": list(service.COMPANION_VOICES),
        "default": service.DEFAULT_VOICE,
        "voice_call": enabled(),
    }
