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
    from pocketpaw_ee.cloud.livekit.agent import DEFAULT_TTS_MODEL

    agent, _ = await service.ensure_companion_agent("w1", U1, _answers())
    assert service.voice_of(agent) == DEFAULT_TTS_MODEL == service.COMPANION_VOICES[0]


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


# ── review fixes: race, squatting, voice allow-list, HTTP ───────────────────


async def test_concurrent_first_calls_create_one_pet(soul_home, monkeypatch) -> None:
    import asyncio

    # Force the interleaving: both callers read "no claim" before either inserts,
    # so only the unique (workspace, user) index can stop a second pet.
    real_find = service._find_claim

    async def slow_find(ws: str, uid: str):
        claim = await real_find(ws, uid)
        await asyncio.sleep(0.01)
        return claim

    monkeypatch.setattr(service, "_find_claim", slow_find)
    (a, c1), (b, c2) = await asyncio.gather(
        service.ensure_companion_agent("w1", U1, _answers()),
        service.ensure_companion_agent("w1", U1, _answers(energy="calm")),
    )
    assert a.id == b.id
    assert sorted([c1, c2]) == [False, True]
    souls = list((soul_home / "souls" / "w1").glob("*.soul"))
    assert len(souls) == 1


async def test_squatted_slug_gets_suffixed_pet_not_409(soul_home) -> None:
    from pocketpaw_ee.cloud.agents import service as agents_service
    from pocketpaw_ee.cloud.agents.dto import CreateAgentRequest

    squat = await agents_service.create(
        agents_service.legacy_ctx(U2, "w1"),
        "w1",
        CreateAgentRequest(name="Squat", slug=f"companion-{U1}", soul_enabled=False),
    )
    pet, created = await service.ensure_companion_agent("w1", U1, _answers())
    assert created is True
    assert pet.id != squat.id and pet.owner == U1
    assert pet.slug.startswith("companion-") and pet.slug != squat.slug
    # The squatter's agent never resolves as U1's pet.
    assert await service.companion_agent_id("w1", U1) == pet.id


async def test_voice_of_ignores_voice_off_the_list(soul_home) -> None:
    from dataclasses import replace

    agent, _ = await service.ensure_companion_agent("w1", U1, _answers(voice="aura-2-luna-en"))
    tampered = replace(agent, config=replace(agent.config, voice={"voice_id": "evil"}))
    assert service.voice_of(tampered) == service.DEFAULT_VOICE


async def test_http_get_404_then_post_creates(soul_home) -> None:
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from httpx import ASGITransport, AsyncClient
    from pocketpaw_ee.cloud._core.deps import current_user_id, current_workspace_id
    from pocketpaw_ee.cloud._core.errors import CloudError
    from pocketpaw_ee.cloud.companion.router import router
    from pocketpaw_ee.cloud.license import require_license

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[require_license] = lambda: None
    app.dependency_overrides[current_workspace_id] = lambda: "w1"
    app.dependency_overrides[current_user_id] = lambda: U1
    for route in router.routes:  # the agent.create gate is a per-route closure
        for dep in getattr(route, "dependencies", []):
            if dep.dependency is not require_license:
                app.dependency_overrides[dep.dependency] = lambda: None

    @app.exception_handler(CloudError)
    async def _err(_req, exc: CloudError):  # noqa: ANN202
        return JSONResponse(status_code=exc.status_code, content=exc.to_dict())

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/v1/companion/agent")).status_code == 404
        r = await c.post(
            "/api/v1/companion/agent",
            json={"energy": "calm", "tone": "gentle", "curiosity": "steady"},
        )
        assert r.status_code == 200
        body = r.json()
        assert set(body) == {"agent_id", "created", "voice"}
        assert body["created"] is True and body["voice"] == service.DEFAULT_VOICE
        again = (await c.get("/api/v1/companion/agent")).json()
        assert again == {**body, "created": False}
        # The voice list also says whether the voice room is on, so the client
        # shows the mic only when POST /companion/voice/rooms would not 404.
        import os

        prev = os.environ.pop("COMPANION_VOICE", None)
        try:
            assert (await c.get("/api/v1/companion/voices")).json()["voice_call"] is False
            os.environ["COMPANION_VOICE"] = "1"
            assert (await c.get("/api/v1/companion/voices")).json()["voice_call"] is True
        finally:
            os.environ.pop("COMPANION_VOICE", None)
            if prev is not None:
                os.environ["COMPANION_VOICE"] = prev
