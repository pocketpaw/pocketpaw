"""Companion voice spike: the room endpoint (flag, spawn mocked) and the turn handler.

The bot subprocess is never spawned: ``_spawn_bot`` and the LiveKit API are
patched, and ``tests/conftest.py``'s ``_refuse_real_livekit_agent`` also covers
``pocketpaw_ee.cloud.livekit.agent_companion`` by its module-name prefix.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pocketpaw_ee.cloud._core.http import add_error_handler
from pocketpaw_ee.cloud.livekit import companion
from pocketpaw_ee.cloud.livekit.agent_companion import CompanionVoiceAgent, turn_metrics
from pocketpaw_ee.cloud.shared.deps import current_user, current_workspace_id


def _client() -> TestClient:
    app = FastAPI()
    add_error_handler(app)
    app.include_router(companion.router, prefix="/api/v1")
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id="u1")
    app.dependency_overrides[current_workspace_id] = lambda: "ws1"
    return TestClient(app)


class TestRoomEndpoint:
    def test_flag_off_is_404_and_spawns_nothing(self, monkeypatch):
        monkeypatch.delenv("COMPANION_VOICE", raising=False)
        with patch.object(companion, "create_companion_room", new=AsyncMock()) as create:
            resp = _client().post("/api/v1/companion/voice/rooms", json={})
        assert resp.status_code == 404
        create.assert_not_awaited()

    def test_flag_on_returns_room_token_expiry(self, monkeypatch):
        monkeypatch.setenv("COMPANION_VOICE", "1")
        lk = MagicMock()
        lk.__aenter__ = AsyncMock(return_value=lk)
        lk.__aexit__ = AsyncMock(return_value=False)
        lk.room.create_room = AsyncMock()
        proc = SimpleNamespace(returncode=None)
        with (
            patch("pocketpaw_ee.cloud.license.require_license", new=AsyncMock()),
            patch.object(companion.livekit_service, "_ensure_configured"),
            patch.object(
                companion.livekit_service,
                "_call_budget_remaining",
                new=AsyncMock(return_value=(1800, 600)),
            ),
            patch.object(
                companion.livekit_service, "_generate_token", new=AsyncMock(return_value="jwt")
            ),
            patch.object(companion, "_new_session", new=AsyncMock(return_value="sess1")),
            patch("livekit.api.LiveKitAPI", return_value=lk),
            patch.object(companion, "_spawn_bot", new=AsyncMock(return_value=proc)) as spawn,
            patch.object(companion, "_turn_loop", new=AsyncMock()),
            patch.object(companion, "_end_at", new=AsyncMock()),
        ):
            resp = _client().post("/api/v1/companion/voice/rooms", json={})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["room"].startswith("companion-u1-")
        assert body["token"] == "jwt"
        assert body["expires_at"]
        spawn.assert_awaited_once()
        companion._rooms.pop(body["room"], None)

    def test_free_plan_is_refused(self, monkeypatch):
        monkeypatch.setenv("COMPANION_VOICE", "1")
        with (
            patch("pocketpaw_ee.cloud.license.require_license", new=AsyncMock()),
            patch.object(companion.livekit_service, "_ensure_configured"),
            patch.object(
                companion.livekit_service,
                "_call_budget_remaining",
                new=AsyncMock(return_value=(0, 0)),
            ),
            patch.object(companion, "_spawn_bot", new=AsyncMock()) as spawn,
        ):
            resp = _client().post("/api/v1/companion/voice/rooms", json={})
        assert resp.status_code >= 400
        spawn.assert_not_awaited()


async def _deltas(_text: str):
    for d in ["Hi the", "re! How", " are you? I'm", " fine."]:
        await asyncio.sleep(0)
        yield d


class TestRunTurn:
    async def test_streams_sentences_then_listens(self):
        published: list[dict] = []
        states: list[str] = []
        done: list[str] = []

        async def publish(cmd):
            published.append(cmd)

        async def emit_state(s):
            states.append(s)

        async def wait_done(turn_id):
            done.append(turn_id)

        utt = {"turn_id": "t1", "text": "hello", "t_final": time.time()}
        metrics = await companion.run_turn(
            utt, agent_deltas=_deltas, publish=publish, emit_state=emit_state, wait_done=wait_done
        )
        says = [c["text"] for c in published if c["type"] == "say"]
        assert says == ["Hi there!", "How are you?", "I'm fine."]
        assert published[-1]["type"] == "say_end"
        assert published[-1]["agent_first_token_ms"] is not None
        assert all(c["ask_id"] == "t1" for c in published)
        assert states == ["thinking", "talking", "listening"]
        assert done == ["t1"]
        assert metrics["sentences"] == 3

    async def test_empty_reply_skips_talking_and_done_wait(self):
        async def nothing(_t):
            return
            yield  # pragma: no cover

        states: list[str] = []
        wait_done = AsyncMock()

        async def emit_state(s):
            states.append(s)

        await companion.run_turn(
            {"turn_id": "t2", "text": "x", "t_final": time.time()},
            agent_deltas=nothing,
            publish=AsyncMock(),
            emit_state=emit_state,
            wait_done=wait_done,
        )
        assert states == ["thinking", "listening"]
        wait_done.assert_not_awaited()


class TestBotMetrics:
    def test_turn_metrics_relative_to_final(self):
        m = turn_metrics(
            {
                "turn_id": "t",
                "t_final": 100.0,
                "t_eos": 99.7,
                "t_first_tts": 101.25,
                "stt_stream_s": 12.0,
                "tts_chars": 42,
                "agent_first_token_ms": 800,
            }
        )
        assert m["stt_final_ms"] == 300
        assert m["first_tts_byte_ms"] == 1250
        assert m["agent_first_token_ms"] == 800
        assert m["tts_chars"] == 42

    def test_commands_count_tts_chars_and_reuse_say_queue(self):
        bot = CompanionVoiceAgent("companion-u1-x", "tok")
        bot._turns["t1"] = {"turn_id": "t1", "tts_chars": 0}
        bot._handle_command('{"type": "say", "ask_id": "t1", "text": "Hello."}')
        bot._handle_command('{"type": "say_end", "ask_id": "t1", "agent_first_token_ms": 5}')
        assert bot._turns["t1"]["tts_chars"] == 6
        assert bot._turns["t1"]["agent_first_token_ms"] == 5
        assert bot._say_queue.qsize() == 2  # the inherited say/say_end handling still ran


@pytest.fixture(autouse=True)
def _null_bus():
    from pocketpaw_ee.cloud._core.realtime import bus as bus_mod

    class _NullBus:
        async def publish(self, _event):
            return

        def subscribe(self, *_a):
            return

    prev = bus_mod._bus
    bus_mod._bus = _NullBus()
    yield
    bus_mod._bus = prev
