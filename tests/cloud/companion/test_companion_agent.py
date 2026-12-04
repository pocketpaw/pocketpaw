# tests/cloud/companion/test_companion_agent.py — the companion pet agent.
#
# Pins: two users get two agents and two soul files; a repeat call returns the
# same agent; OCEAN and voice come from the onboarding answers; an unknown voice
# is refused; and a ``companion`` session resolves to the caller's pet.
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pocketpaw_ee.cloud._core.errors import ValidationError
from pocketpaw_ee.cloud.chat import agent_service
from pocketpaw_ee.cloud.companion import service
from pocketpaw_ee.cloud.companion.dto import OnboardingAnswers

pytestmark = pytest.mark.usefixtures("mongo_db")

U1 = "a" * 24
U2 = "b" * 24


def _answers(**kw) -> OnboardingAnswers:
    base = {"energy": "playful", "tone": "gentle", "curiosity": "curious"}
    return OnboardingAnswers(**{**base, **kw})


@pytest.fixture
def soul_home(tmp_path, monkeypatch):
    import pocketpaw.config as cfg

    monkeypatch.setattr(cfg, "get_config_dir", lambda: tmp_path)
    return tmp_path


async def test_two_users_get_two_agents_and_two_soul_files(soul_home) -> None:
    a1, c1 = await service.ensure_companion_agent("w1", U1, _answers(name="Mochi"))
    a2, c2 = await service.ensure_companion_agent("w1", U2, _answers(energy="calm"))

    assert c1 and c2
    assert a1.id != a2.id
    assert a1.owner == U1 and a2.owner == U2
    assert a1.visibility == "private"
    assert a1.config.soul_enabled
    souls = sorted(p.name for p in (soul_home / "souls" / "w1").glob("*.soul"))
    assert souls == [f"companion-{U1}.soul", f"companion-{U2}.soul"]


async def test_second_call_returns_same_agent(soul_home) -> None:
    first, created = await service.ensure_companion_agent("w1", U1, _answers())
    again, created_again = await service.ensure_companion_agent("w1", U1, _answers(energy="calm"))
    assert created is True and created_again is False
    assert again.id == first.id
    assert await service.companion_agent_id("w1", U1) == first.id
    # Another workspace is another pet; no cross-workspace leak.
    assert await service.companion_agent_id("w2", U1) is None


async def test_ocean_and_voice_come_from_answers(soul_home) -> None:
    agent, _ = await service.ensure_companion_agent(
        "w1", U1, _answers(energy="calm", tone="straight", voice="aura-2-luna-en")
    )
    ocean = dict(agent.config.soul_ocean)
    assert ocean["extraversion"] == 0.4
    assert ocean["agreeableness"] == 0.6
    assert ocean["openness"] == 0.85
    assert service.voice_of(agent) == "aura-2-luna-en"


async def test_default_voice_is_the_bot_default(soul_home) -> None:
    from pocketpaw_ee.cloud.livekit.agent import _TTS_MODEL

    agent, _ = await service.ensure_companion_agent("w1", U1, _answers())
    assert service.voice_of(agent) == _TTS_MODEL == service.COMPANION_VOICES[0]


async def test_unknown_voice_is_refused(soul_home) -> None:
    with pytest.raises(ValidationError):
        await service.ensure_companion_agent("w1", U1, _answers(voice="aura-2-nope-en"))
    assert await service.companion_agent_id("w1", U1) is None


async def test_companion_session_pins_to_pet(soul_home) -> None:
    pet, _ = await service.ensure_companion_agent("w1", U1, _answers())
    session = SimpleNamespace(owner=U1, workspace="w1", agent="default-agent", pocket=None)
    with (
        patch.object(agent_service, "_get_session", AsyncMock(return_value=session)),
        patch.object(agent_service, "_resolve_about_member", AsyncMock(return_value=None)),
    ):
        ctx = await agent_service.resolve_scope_context(
            scope="session", scope_id="s1", user_id=U1, agent_id_hint=None, surface="companion"
        )
        assert ctx.target_agent_id == pet.id
        # Other surfaces keep the session's own agent.
        other = await agent_service.resolve_scope_context(
            scope="session", scope_id="s1", user_id=U1, agent_id_hint=None, surface="chat"
        )
        assert other.target_agent_id == "default-agent"
