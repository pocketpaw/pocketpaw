"""Companion voice: the room endpoint (flag, spawn mocked), the turn handler and barge-in.

The bot subprocess is never spawned: ``_spawn_bot`` and the LiveKit API are
patched, and ``tests/conftest.py``'s ``_refuse_real_livekit_agent`` also covers
``pocketpaw_ee.cloud.livekit.agent_companion`` by its module-name prefix.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pocketpaw_ee.cloud._core.http import add_error_handler
from pocketpaw_ee.cloud.livekit import companion
from pocketpaw_ee.cloud.livekit.agent_companion import (
    CompanionVoiceAgent,
    is_barge_in,
    turn_metrics,
)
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
            patch.object(
                companion, "_pet_and_voice", new=AsyncMock(return_value=("pet1", "aura-2-luna-en"))
            ),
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
        assert body["session_id"] == "sess1"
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
        assert published[0] == {"type": "turn_start", "ask_id": "t1"}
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


async def _aiter(items):
    for d in items:
        await asyncio.sleep(0)
        yield d


async def _collect(agen):
    return [x async for x in agen]


class TestCardMarker:
    async def test_marker_split_across_deltas_is_stripped_and_extracted(self):
        found: list[str] = []
        deltas = ["On it, I'll put", " that in the chat.\n[", "[CA", "RD: a weekly ", "meal plan]]"]
        out = "".join(await _collect(companion.strip_card_marker(_aiter(deltas), found)))
        assert "[" not in out and "CARD" not in out
        assert out.strip() == "On it, I'll put that in the chat."
        assert found == ["a weekly meal plan"]

    async def test_no_marker_passes_text_and_lone_bracket_through(self):
        found: list[str] = []
        deltas = ["Use [brackets", "] freely", ". Done ["]
        out = "".join(await _collect(companion.strip_card_marker(_aiter(deltas), found)))
        assert out == "Use [brackets] freely. Done ["
        assert found == []

    async def test_run_turn_speaks_without_marker_and_hands_card_to_on_card(self):
        published: list[dict] = []
        replies: list[tuple] = []
        cards: list[str] = []

        async def publish(cmd):
            published.append(cmd)

        async def on_reply(text, interrupted):
            replies.append((text, interrupted))

        async def on_card(card):
            cards.append(card)

        def brain(_t):
            return _aiter(["On it. I'll put that ", "in the chat.\n[[CARD:", " a habit tracker]]"])

        await companion.run_turn(
            {"turn_id": "t3", "text": "track my habits", "t_final": time.time()},
            agent_deltas=brain,
            publish=publish,
            emit_state=AsyncMock(),
            wait_done=AsyncMock(),
            on_reply=on_reply,
            on_card=on_card,
        )
        says = [c["text"] for c in published if c["type"] == "say"]
        assert says == ["On it.", "I'll put that in the chat."]
        assert replies == [("On it. I'll put that in the chat.", False)]
        assert cards == ["a habit tracker"]


class TestVoicePrompt:
    def test_prompt_has_persona_memories_and_rules(self):
        system, user = companion.build_voice_prompt(
            agent_name="Mochi",
            persona="Warm, curious, loves gardening.",
            memories=["User's dog is called Biscuit."],
            history=[{"role": "user", "content": f"m{i}"} for i in range(12)],
            text="How are you?",
        )
        assert "Mochi" in system
        assert "Warm, curious, loves gardening." in system
        assert "Biscuit" in system
        assert "You are an AI" in system and "Never claim" in system
        assert "988" in system
        assert "[[CARD:" in system
        assert "m11" in user and "m3" not in user  # last 8 only
        assert user.endswith("How are you?")


def _ctx():
    return SimpleNamespace(
        kind=SimpleNamespace(value="session"), scope_id="sess1", target_agent_id="agent1"
    )


class _SlowBridge:
    async def recall(self, _q, limit=5):
        await asyncio.sleep(5)
        return ["never"]


class TestVoiceBrain:
    async def test_recall_timeout_still_replies_without_memories(self):
        from pocketpaw_ee.cloud.chat import agent_service, message_service
        from pocketpaw_ee.cloud.livekit import llm

        inst = SimpleNamespace(
            agent_name="Mochi",
            config={"soul_persona": "Kind."},
            soul_manager=SimpleNamespace(bridge=_SlowBridge()),
        )
        pool = SimpleNamespace(get=AsyncMock(return_value=inst))
        seen: dict = {}

        async def fake_stream(system, user, *, max_tokens, prefer=None):
            seen.update(system=system, max_tokens=max_tokens, prefer=prefer)
            yield "Hi there."

        brain = companion._VoiceBrain("ws1", "u1", "sess1")
        with (
            patch.object(
                agent_service, "resolve_scope_context", new=AsyncMock(return_value=_ctx())
            ),
            patch.object(agent_service, "load_history_for_scope", new=AsyncMock(return_value=[])),
            patch.object(agent_service, "session_key_for", return_value="sk"),
            patch.object(
                message_service, "persist_user_message_for_scope", new=AsyncMock(return_value="m1")
            ),
            patch.object(llm, "stream_text", new=fake_stream),
            patch("pocketpaw.agents.pool.get_agent_pool", return_value=pool),
            patch.object(companion, "_SOUL_TIMEOUT_SECONDS", 0.05),
        ):
            started = time.monotonic()
            out = await _collect(brain.deltas("hello"))
        assert out == ["Hi there."]
        assert time.monotonic() - started < 2
        assert "Kind." in seen["system"] and "never" not in seen["system"]
        assert seen["max_tokens"] == companion._VOICE_MAX_TOKENS
        assert seen["prefer"] == "cloudflare"

    async def _finish(self, card, interrupted=False):
        from pocketpaw_ee.cloud.chat import message_service
        from pocketpaw_ee.cloud.chat.runs import executor as executor_mod
        from pocketpaw_ee.cloud.chat.runs import service as run_service

        brain = companion._VoiceBrain("ws1", "u1", "sess1")
        brain._turn = {
            "ctx": _ctx(),
            "session_key": "sk",
            "history": [],
            "user_message_id": "m1",
            "text": "plan my week",
        }
        submit = AsyncMock()
        pool = SimpleNamespace(observe=AsyncMock())
        persist = AsyncMock(return_value=SimpleNamespace(id="m2", content="On it.", createdAt=None))
        broadcast = AsyncMock()
        with (
            patch.object(message_service, "persist_assistant_message_for_scope", new=persist),
            patch.object(companion, "_broadcast_reply", new=broadcast),
            patch.object(run_service, "create_run", new=AsyncMock()) as create_run,
            patch.object(executor_mod, "get_executor", return_value=SimpleNamespace(submit=submit)),
            patch("pocketpaw.agents.pool.get_agent_pool", return_value=pool),
        ):
            if card:
                await brain.start_card(card)
            await brain.finish("On it.", interrupted)
            for _ in range(5):
                await asyncio.sleep(0)
        persist.assert_awaited_once()
        assert persist.await_args.kwargs["content"] == "On it."
        assert persist.await_args.kwargs["run_status"] == ("interrupted" if interrupted else None)
        pool.observe.assert_awaited_once_with("agent1", "plan my week", "On it.")
        # The open thread learns about the spoken reply through the run path's message.new.
        broadcast.assert_awaited_once()
        assert broadcast.await_args.args[1].id == "m2"
        assert broadcast.await_args.args[2] is interrupted
        return create_run, submit

    async def test_no_marker_starts_no_background_run(self):
        create_run, submit = await self._finish(None)
        create_run.assert_not_awaited()
        submit.assert_not_awaited()

    async def test_marker_starts_one_background_run_reusing_user_message(self):
        create_run, submit = await self._finish("a weekly plan")
        create_run.assert_awaited_once()
        submit.assert_awaited_once()
        spec = submit.await_args.args[0]
        assert spec.user_message_id == "m1"
        assert spec.surface == "companion"  # the card run is the pet's, not the default agent
        assert "plan my week" in spec.content and "a weekly plan" in spec.content

    async def test_interrupted_reply_is_persisted_marked_interrupted(self):
        await self._finish(None, interrupted=True)


def test_merge_utterances_keeps_latest_turn_and_joins_text():
    merged = companion.merge_utterances(
        [
            {"turn_id": "a", "text": "I'm feeling a bit tired.", "t_final": 1.0},
            {"turn_id": "b", "text": "Any advice?", "t_final": 2.0},
        ]
    )
    assert merged == {
        "turn_id": "b",
        "text": "I'm feeling a bit tired. Any advice?",
        "t_final": 2.0,
    }


class TestWaitDone:
    async def test_ask_paw_playback_wait_survives_the_socket_timeout(self):
        """A 20-sentence answer waits 45 s; one BLPOP that long used to raise TimeoutError."""
        from pocketpaw_ee.cloud._core import redis_client
        from pocketpaw_ee.cloud.livekit import assistant

        timeouts: list[int] = []

        class _Redis:
            async def blpop(self, _keys, timeout):
                if timeout >= redis_client._BLOCKING_SOCKET_TIMEOUT_SECONDS:
                    raise TimeoutError("Timeout reading from socket")
                timeouts.append(timeout)
                return None if len(timeouts) < 4 else ("k", "1")

        with patch.object(assistant, "_blocking_redis", return_value=_Redis()):
            assert await assistant.wait_for_playback("a1", 20) is True
        assert len(timeouts) == 4

    async def test_polls_in_blpops_shorter_than_the_socket_timeout(self):
        from pocketpaw_ee.cloud._core import redis_client

        timeouts: list[int] = []

        class _Redis:
            async def blpop(self, _keys, timeout):
                timeouts.append(timeout)
                return None if len(timeouts) < 4 else ("k", "1")

        with patch.object(redis_client, "get_blocking_redis", return_value=_Redis()):
            await companion._wait_done("t1")
        assert len(timeouts) == 4
        assert all(t < redis_client._BLOCKING_SOCKET_TIMEOUT_SECONDS for t in timeouts)


async def _hang_after(items, closed: list[str]):
    """A provider stream: yields ``items``, then waits forever; records when it is closed."""
    try:
        for d in items:
            await asyncio.sleep(0)
            yield d
        await asyncio.Event().wait()
    finally:
        closed.append("closed")


class _Turn:
    """``run_turn`` wired to recorders, with a barge the test fires by hand."""

    def __init__(self, deltas, *, wait_done=None):
        self.published: list[dict] = []
        self.states: list[str] = []
        self.replies: list[tuple] = []
        self.cards: list[str] = []
        self.barge: asyncio.Future = asyncio.get_running_loop().create_future()
        self.said = asyncio.Event()
        self.deltas = deltas
        self.wait_done = wait_done or AsyncMock()

    async def publish(self, cmd):
        self.published.append(cmd)
        if cmd["type"] == "say":
            self.said.set()

    async def emit_state(self, s):
        self.states.append(s)

    async def on_reply(self, text, interrupted):
        self.replies.append((text, interrupted))

    async def on_card(self, card):
        self.cards.append(card)

    async def wait_barge(self, _turn_id):
        return await self.barge

    def start(self, turn_id="t9"):
        return asyncio.ensure_future(
            companion.run_turn(
                {"turn_id": turn_id, "text": "hi", "t_final": time.time()},
                agent_deltas=lambda _t: self.deltas,
                publish=self.publish,
                emit_state=self.emit_state,
                wait_done=self.wait_done,
                on_reply=self.on_reply,
                on_card=self.on_card,
                wait_barge=self.wait_barge,
            )
        )

    def says(self):
        return [c["text"] for c in self.published if c["type"] == "say"]


class TestBargeIn:
    async def test_barge_mid_stream_cancels_the_provider_stream_and_keeps_heard_text(self):
        closed: list[str] = []
        t = _Turn(_hang_after(["Hello there. ", "And then"], closed))
        task = t.start()
        await asyncio.wait_for(t.said.wait(), 1)
        t.barge.set_result({"text": "wait", "heard": "Hello there."})
        metrics = await asyncio.wait_for(task, 1)
        assert closed == ["closed"]  # stream_text's own cleanup ran: the request is gone
        assert t.says() == ["Hello there."]
        assert t.published[-1]["type"] == "say_end"
        t.wait_done.assert_not_awaited()
        assert t.replies == [("Hello there.", True)]
        assert t.states == ["thinking", "talking", "listening"]
        assert metrics["interrupted"] is True

    async def test_barge_during_playback_persists_only_what_was_heard(self):
        playing = asyncio.Event()

        async def wait_done(_turn_id):
            playing.set()
            await asyncio.Event().wait()  # the bot is still talking

        t = _Turn(_aiter(["First one. Second one. Third one."]), wait_done=wait_done)
        task = t.start()
        await asyncio.wait_for(playing.wait(), 1)
        t.barge.set_result({"text": "hold on", "heard": "First one. Second one."})
        await asyncio.wait_for(task, 1)
        assert t.says() == ["First one.", "Second one.", "Third one."]
        assert t.replies == [("First one. Second one.", True)]
        assert t.states == ["thinking", "talking", "listening"]

    async def test_barge_while_thinking_says_nothing_and_listens(self):
        closed: list[str] = []
        t = _Turn(_hang_after([], closed))
        task = t.start()
        await asyncio.sleep(0.01)
        t.barge.set_result({"text": "actually never mind", "heard": ""})
        await asyncio.wait_for(task, 1)
        assert closed == ["closed"]
        assert t.says() == []
        assert t.replies == [("", True)]
        assert t.states == ["thinking", "listening"]

    async def test_card_still_runs_when_its_marker_fully_streamed_before_the_cut(self):
        t = _Turn(_hang_after(["On it, I'll put that in the chat.\n[[CARD: a list]]"], []))
        task = t.start()
        await asyncio.wait_for(t.said.wait(), 1)
        await asyncio.sleep(0.01)
        t.barge.set_result({"text": "thanks", "heard": "On it, I'll put that in the chat."})
        await asyncio.wait_for(task, 1)
        assert t.cards == ["a list"]

    async def test_partial_marker_at_the_cut_starts_no_card(self):
        t = _Turn(_hang_after(["On it.\n[[CARD: a li"], []))
        task = t.start()
        await asyncio.wait_for(t.said.wait(), 1)
        t.barge.set_result({"text": "no wait", "heard": "On it."})
        await asyncio.wait_for(task, 1)
        assert t.cards == []

    async def test_a_broken_barge_watch_falls_back_to_the_done_wait(self):
        t = _Turn(
            _aiter(["First. Second."]),
            wait_done=AsyncMock(return_value={"interrupted": True, "heard": "First."}),
        )
        t.barge.set_exception(ConnectionError("redis down"))
        await asyncio.wait_for(t.start(), 1)
        assert t.replies == [("First.", True)]
        assert t.states[-1] == "listening"

    async def test_a_broken_barge_watch_lets_the_answer_finish(self):
        t = _Turn(_aiter(["All good."]))
        t.barge.set_exception(ConnectionError("redis down"))
        await asyncio.wait_for(t.start(), 1)
        assert t.replies == [("All good.", False)]
        t.wait_done.assert_awaited_once()

    async def test_cancelling_the_turn_still_propagates(self):
        t = _Turn(_hang_after([], []))
        task = t.start()
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


class TestReplyNeverLost:
    async def test_room_ending_mid_playback_still_keeps_what_was_said(self):
        playing = asyncio.Event()

        async def wait_done(_turn_id):
            playing.set()
            await asyncio.Event().wait()

        t = _Turn(_aiter(["Bye for now."]), wait_done=wait_done)
        task = t.start()
        await asyncio.wait_for(playing.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _ in range(3):
            await asyncio.sleep(0)
        assert t.replies == [("Bye for now.", True)]

    async def test_room_ending_mid_playback_keeps_only_what_the_bot_says_was_heard(self):
        playing = asyncio.Event()

        async def wait_done(_turn_id):
            playing.set()
            await asyncio.Event().wait()

        replies: list[tuple] = []

        async def on_reply(text, interrupted):
            replies.append((text, interrupted))

        task = asyncio.ensure_future(
            companion.run_turn(
                {"turn_id": "t5", "text": "hi", "t_final": time.time()},
                agent_deltas=lambda _t: _aiter(["One. Two. Three."]),
                publish=AsyncMock(),
                emit_state=AsyncMock(),
                wait_done=wait_done,
                on_reply=on_reply,
                read_heard=AsyncMock(return_value="One."),
            )
        )
        await asyncio.wait_for(playing.wait(), 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _ in range(5):
            await asyncio.sleep(0)
        assert replies == [("One.", True)]

    async def test_a_failed_playback_wait_still_persists_the_whole_reply(self):
        t = _Turn(_aiter(["All done."]), wait_done=AsyncMock(side_effect=TimeoutError("socket")))
        await asyncio.wait_for(t.start(), 1)
        assert t.replies == [("All done.", False)]
        assert t.states[-1] == "listening"

    async def test_barge_during_the_prelude_still_persists_the_user_message(self):
        from pocketpaw_ee.cloud.chat import agent_service, message_service

        persisting, release = asyncio.Event(), asyncio.Event()
        persisted: list[str] = []

        async def slow_persist(**kw):
            persisting.set()
            await release.wait()
            persisted.append(kw["content"])
            return "m1"

        brain = companion._VoiceBrain("ws1", "u1", "sess1")
        with (
            patch.object(
                agent_service, "resolve_scope_context", new=AsyncMock(return_value=_ctx())
            ),
            patch.object(agent_service, "load_history_for_scope", new=AsyncMock(return_value=[])),
            patch.object(agent_service, "session_key_for", return_value="sk"),
            patch.object(message_service, "persist_user_message_for_scope", new=slow_persist),
            patch.object(brain, "_soul_context", new=AsyncMock(return_value=("", "", []))),
        ):
            t = _Turn(brain.deltas("I'm tired"))
            task = t.start()
            await asyncio.wait_for(persisting.wait(), 1)
            t.barge.set_result({"text": "any advice", "heard": ""})
            await asyncio.wait_for(task, 1)
            release.set()
            for _ in range(5):
                await asyncio.sleep(0)
        assert persisted == ["I'm tired"]
        assert brain._turn == {}  # the cut turn never claims the next turn's context


class _Synth:
    def __init__(self, frames):
        self.frames = frames

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def __aiter__(self):
        for f in self.frames:
            yield SimpleNamespace(frame=f)


async def test_speak_records_each_sentence_heard_once():
    r = fakeredis.aioredis.FakeRedis(decode_responses=True)
    bot = _bot(r)
    bot._turns["t1"] = {"turn_id": "t1", "tts_chars": 0}
    bot._speaking_ask_id = "t1"
    bot._tts = SimpleNamespace(synthesize=lambda _text: _Synth(["f1", "f2"]))
    bot._audio_source = SimpleNamespace(capture_frame=AsyncMock())
    await bot._speak("Hello.")
    await bot._speak("How are you?")
    assert bot._turns["t1"]["heard"] == ["Hello.", "How are you?"]
    assert bot._audio_source.capture_frame.await_count == 4
    await asyncio.gather(*list(bot._bg_tasks))
    assert await r.get("livekit:companion:heard:t1") == "Hello. How are you?"
    await r.aclose()


@pytest.mark.parametrize(
    ("text", "barges"),
    [
        ("mm", False),
        ("Mm-hmm.", False),
        ("yeah", False),
        ("OK", False),
        ("Yeah, yeah, okay.", False),
        ("no", False),  # too short to tell from noise
        ("uh huh", False),
        ("Mhmm.", False),
        ("huh", False),
        ("I see.", False),
        ("Got it", False),
        ("Uh-huh, I see, got it.", False),
        ("I see what you mean but", True),
        ("", False),
        ("stop", True),
        ("Wait, actually", True),
        ("Yeah but what about tomorrow", True),
    ],
)
def test_is_barge_in_ignores_backchannels_and_tiny_interims(text, barges):
    assert is_barge_in(text) is barges


def _bot(redis) -> CompanionVoiceAgent:
    bot = CompanionVoiceAgent("companion-u1-x", "tok")
    bot._redis = redis
    bot._running = True
    return bot


def _event(kind, text):
    return SimpleNamespace(type=kind, alternatives=[SimpleNamespace(text=text, end_time=0.0)])


async def _events(items):
    for e in items:
        await asyncio.sleep(0)
        yield e


class TestBotBargeIn:
    async def test_interim_stops_the_voice_and_reports_what_was_heard(self):
        import fakeredis
        from livekit.agents.stt import SpeechEventType

        r = fakeredis.aioredis.FakeRedis(decode_responses=True)
        bot = _bot(r)
        bot._turns["t1"] = {
            "turn_id": "t1",
            "tts_chars": 0,
            "t_final": 1.0,
            "t_eos": 1.0,
            "stt_stream_s": 1.0,
            "heard": ["Hello there."],
        }
        bot._handle_command('{"type": "turn_start", "ask_id": "t1"}')
        bot._handle_command('{"type": "say", "ask_id": "t1", "text": "Next sentence."}')
        assert bot._say_queue.qsize() == 1
        await bot._collect_stt_results(
            _events(
                [
                    _event(SpeechEventType.INTERIM_TRANSCRIPT, "mm-hm"),  # backchannel: ignored
                    _event(SpeechEventType.INTERIM_TRANSCRIPT, "wait, what about"),
                    _event(SpeechEventType.FINAL_TRANSCRIPT, "Wait, what about Friday?"),
                ]
            ),
            "u1",
            "User",
        )
        await asyncio.gather(*list(bot._bg_tasks))
        assert bot._say_queue.qsize() == 0  # queued speech dropped at once, locally
        barge = json.loads(await r.lpop("livekit:companion:barge:t1"))
        assert barge == {"text": "wait, what about", "heard": "Hello there."}
        assert await r.llen("livekit:companion:barge:t1") == 0  # one notice per turn
        # The done key carries the cut too (never a plain "1"), for an API that missed the notice.
        assert await r.lrange("livekit:ask:done:t1", 0, -1) == [
            json.dumps({"interrupted": True, "heard": "Hello there."})
        ]
        # The API's tail for the cut turn is never voiced.
        bot._handle_command('{"type": "say", "ask_id": "t1", "text": "Late sentence."}')
        bot._handle_command('{"type": "say_end", "ask_id": "t1"}')
        assert bot._say_queue.qsize() == 0
        # The barging words were handed off as the next turn.
        utt = json.loads(await r.lpop("livekit:companion:utt:companion-u1-x"))
        assert utt["text"] == "Wait, what about Friday?"
        metrics = json.loads(await r.lpop("livekit:companion:metrics:companion-u1-x"))
        assert metrics["interrupted"] is True
        await r.aclose()

    async def test_lost_barge_notice_still_ends_the_wait_as_a_cut(self):
        class _NoBargeRedis(fakeredis.aioredis.FakeRedis):
            async def rpush(self, key, *values):
                if key.startswith("livekit:companion:barge:"):
                    raise ConnectionError("redis blip")
                return await super().rpush(key, *values)

        r = _NoBargeRedis(decode_responses=True)
        bot = _bot(r)
        bot._turns["t1"] = {
            "turn_id": "t1",
            "tts_chars": 0,
            "t_final": 1.0,
            "t_eos": 1.0,
            "stt_stream_s": 1.0,
            "heard": ["Hi."],
        }
        bot._handle_command('{"type": "turn_start", "ask_id": "t1"}')
        await bot._barge_in("hold on a sec")
        from pocketpaw_ee.cloud._core import redis_client

        with patch.object(redis_client, "get_blocking_redis", return_value=r):
            assert await companion._wait_done("t1") == {"interrupted": True, "heard": "Hi."}
        await r.aclose()

    async def test_no_live_turn_means_no_barge(self):
        import fakeredis
        from livekit.agents.stt import SpeechEventType

        r = fakeredis.aioredis.FakeRedis(decode_responses=True)
        bot = _bot(r)
        await bot._collect_stt_results(
            _events([_event(SpeechEventType.INTERIM_TRANSCRIPT, "tell me a story")]), "u1", "U"
        )
        assert await r.keys("livekit:companion:barge:*") == []
        await r.aclose()

    async def test_done_clears_the_live_turn(self):
        bot = _bot(MagicMock(rpush=AsyncMock(), expire=AsyncMock()))
        bot._handle_command('{"type": "turn_start", "ask_id": "t1"}')
        await bot._signal_done("t1")
        assert bot._live_turn == ""


class TestTurnLoop:
    async def test_the_interrupting_utterance_becomes_the_next_turn(self):
        import fakeredis
        from pocketpaw_ee.cloud._core import redis_client

        r = fakeredis.aioredis.FakeRedis(decode_responses=True)
        room = "companion-u1-x"
        utt_key = f"livekit:companion:utt:{room}"
        seen: list[str] = []
        finished: list[tuple] = []
        second_done = asyncio.Event()

        class _Brain:
            def __init__(self, *_a):
                pass

            async def deltas(self, text):
                seen.append(text)
                if len(seen) == 1:
                    yield "Let me tell you a long story. "
                    await asyncio.Event().wait()
                yield "Sure."

            async def finish(self, reply, interrupted=False):
                finished.append((reply, interrupted))
                if len(finished) == 2:
                    second_done.set()

            async def start_card(self, _card):
                return

        def utt(turn_id, text):
            return json.dumps({"turn_id": turn_id, "text": text, "t_final": time.time()})

        with (
            patch.object(redis_client, "get_blocking_redis", return_value=r),
            patch.object(redis_client, "get_redis", return_value=r),
            patch.object(companion, "_VoiceBrain", _Brain),
        ):
            loop = asyncio.ensure_future(companion._turn_loop(room, "ws1", "u1", "sess1"))
            await r.rpush(utt_key, utt("a", "Tell me a story."))
            while len(seen) < 1:
                await asyncio.sleep(0.01)
            # The user cuts in: the bot reports the barge, then hands off the final.
            await r.rpush("livekit:companion:barge:a", json.dumps({"heard": "Let me tell"}))
            await r.rpush(utt_key, utt("b", "Actually, a short one."))
            # Turn b's playback finishes.
            await r.rpush("livekit:ask:done:b", "1")
            await asyncio.wait_for(second_done.wait(), 5)
            loop.cancel()
            with pytest.raises(asyncio.CancelledError):
                await loop
        assert seen == ["Tell me a story.", "Actually, a short one."]
        assert finished == [("Let me tell", True), ("Sure.", False)]
        await r.aclose()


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


# ---------------------------------------------------------------------------
# CM-4b: the room and the spoken turns belong to the user's pet
# ---------------------------------------------------------------------------


def test_voice_rules_carry_the_canonical_companion_safety_rules():
    from pocketpaw_ee.cloud.companion.safety import COMPANION_SAFETY_RULES
    from pocketpaw_ee.cloud.surface.handlers import companion as surface_companion

    assert COMPANION_SAFETY_RULES in companion.VOICE_RULES
    # One copy: the surface handler re-exports the same object.
    assert surface_companion.COMPANION_SAFETY_RULES is COMPANION_SAFETY_RULES


class TestRoomResolvesToPet:
    def _post(self, monkeypatch, *, pet, session_id=None, check=None):
        monkeypatch.setenv("COMPANION_VOICE", "1")
        lk = MagicMock()
        lk.__aenter__ = AsyncMock(return_value=lk)
        lk.__aexit__ = AsyncMock(return_value=False)
        lk.room.create_room = AsyncMock()
        proc = SimpleNamespace(returncode=None)
        from pocketpaw_ee.cloud.companion import service as pet_service

        new_session = AsyncMock(return_value="new-sess")
        with (
            patch("pocketpaw_ee.cloud.license.require_license", new=AsyncMock()),
            patch.object(companion.livekit_service, "_ensure_configured"),
            patch.object(
                companion.livekit_service,
                "_call_budget_remaining",
                new=AsyncMock(return_value=(None, 0)),
            ),
            patch.object(
                companion.livekit_service, "_generate_token", new=AsyncMock(return_value="jwt")
            ),
            patch.object(pet_service, "companion_agent", new=AsyncMock(return_value=pet)),
            patch.object(companion, "_new_session", new=new_session),
            patch.object(companion, "_check_session", new=check or AsyncMock()),
            patch("livekit.api.LiveKitAPI", return_value=lk),
            patch.object(companion, "_spawn_bot", new=AsyncMock(return_value=proc)) as spawn,
            patch.object(companion, "_turn_loop", new=AsyncMock()) as loop,
            patch.object(companion, "_end_at", new=AsyncMock()),
        ):
            body = {"session_id": session_id} if session_id else {}
            resp = _client().post("/api/v1/companion/voice/rooms", json=body)
        if resp.status_code == 200:
            companion._rooms.pop(resp.json()["room"], None)
        return resp, spawn, new_session, loop

    def test_pet_voice_and_a_new_session_pinned_to_the_pet(self, monkeypatch):
        from pocketpaw_ee.cloud.companion.service import voice_of

        pet = SimpleNamespace(
            id="pet1", config=SimpleNamespace(voice={"voice_id": "aura-2-luna-en"})
        )
        assert voice_of(pet) == "aura-2-luna-en"
        resp, spawn, new_session, loop = self._post(monkeypatch, pet=pet)
        assert resp.status_code == 200, resp.text
        assert resp.json()["session_id"] == "new-sess"
        new_session.assert_awaited_once_with("ws1", "u1", "pet1")
        assert spawn.await_args.args[2] == "aura-2-luna-en"
        assert loop.call_args.args[1:] == ("ws1", "u1", "new-sess")

    def test_no_pet_falls_back_to_default_agent_and_voice(self, monkeypatch):
        from pocketpaw_ee.cloud.livekit.agent import DEFAULT_TTS_MODEL

        resp, spawn, new_session, _ = self._post(monkeypatch, pet=None)
        assert resp.status_code == 200, resp.text
        new_session.assert_awaited_once_with("ws1", "u1", None)
        assert spawn.await_args.args[2] == DEFAULT_TTS_MODEL

    def test_open_session_is_reused_through_the_chat_resolver(self, monkeypatch):
        check = AsyncMock()
        resp, spawn, new_session, loop = self._post(
            monkeypatch, pet=None, session_id="text-sess", check=check
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["session_id"] == "text-sess"
        check.assert_awaited_once_with("ws1", "u1", "text-sess")
        new_session.assert_not_awaited()
        assert loop.call_args.args[3] == "text-sess"

    def test_foreign_session_is_refused_before_any_spend(self, monkeypatch):
        from pocketpaw_ee.cloud._core.errors import NotFound

        check = AsyncMock(side_effect=NotFound("session", "nope"))
        resp, spawn, _, _ = self._post(monkeypatch, pet=None, session_id="nope", check=check)
        assert resp.status_code == 404
        spawn.assert_not_awaited()


async def test_check_session_uses_the_companion_surface_pin():
    from pocketpaw_ee.cloud.chat import agent_service

    with patch.object(agent_service, "resolve_scope_context", new=AsyncMock()) as resolve:
        await companion._check_session("ws1", "u1", "s1")
    kw = resolve.await_args.kwargs
    assert kw["scope"] == "session" and kw["scope_id"] == "s1"
    assert kw["expected_workspace_id"] == "ws1" and kw["surface"] == "companion"


async def test_new_session_prefers_the_pet_then_the_default_agent():
    from pocketpaw_ee.cloud.chat import agent_service
    from pocketpaw_ee.cloud.sessions import service as sessions_service

    create = AsyncMock(return_value=SimpleNamespace(id="s9"))
    default = AsyncMock(return_value="default-agent")
    with (
        patch.object(sessions_service, "create", new=create),
        patch.object(agent_service, "_get_default_workspace_agent_id", new=default),
    ):
        assert await companion._new_session("ws1", "u1", "pet1") == "s9"
        assert create.await_args.args[2].agent_id == "pet1"
        default.assert_not_awaited()
        await companion._new_session("ws1", "u1", None)
        assert create.await_args.args[2].agent_id == "default-agent"


async def test_spoken_turn_lands_in_the_companion_session():
    """``_prepare`` resolves the session with surface companion, so it runs as the pet."""
    from pocketpaw_ee.cloud.chat import agent_service, message_service
    from pocketpaw_ee.cloud.livekit import llm

    async def fake_stream(system, user, *, max_tokens, prefer=None):
        yield "Hi."

    resolve = AsyncMock(return_value=_ctx())
    persist = AsyncMock(return_value="m1")
    brain = companion._VoiceBrain("ws1", "u1", "text-sess")
    with (
        patch.object(agent_service, "resolve_scope_context", new=resolve),
        patch.object(agent_service, "load_history_for_scope", new=AsyncMock(return_value=[])),
        patch.object(agent_service, "session_key_for", return_value="sk"),
        patch.object(message_service, "persist_user_message_for_scope", new=persist),
        patch.object(llm, "stream_text", new=fake_stream),
        patch.object(brain, "_soul_context", new=AsyncMock(return_value=("Mochi", "", []))),
    ):
        await _collect(brain.deltas("hello"))
    kw = resolve.await_args.kwargs
    assert kw["scope_id"] == "text-sess" and kw["surface"] == "companion"
    assert persist.await_args.kwargs["scope_id"] == "sess1"  # the resolved ctx's session
    assert persist.await_args.kwargs["content"] == "hello"
    assert brain._turn["ctx"].target_agent_id == "agent1"


async def test_bot_exit_emits_idle_then_really_ends_the_room():
    """The real ``end_room`` cancels the loop task; ``idle`` must already be out."""
    room = "companion-u1-dead"
    states: list[str] = []

    async def record(event):
        await asyncio.sleep(0.01)  # a real emit awaits I/O, where a cancel can land
        states.append(event.data["state"])

    redis = SimpleNamespace(blpop=AsyncMock(return_value=None))
    proc = SimpleNamespace(returncode=0)
    with (
        patch("pocketpaw_ee.cloud._core.redis_client.get_blocking_redis", return_value=redis),
        patch("pocketpaw_ee.cloud._core.redis_client.get_redis", return_value=redis),
        patch.object(companion, "emit", new=record),
        patch("livekit.api.LiveKitAPI", side_effect=RuntimeError("no livekit here")),
    ):
        task = asyncio.ensure_future(companion._turn_loop(room, "ws1", "u1", "s"))
        companion._rooms[room] = (proc, task)
        await asyncio.wait_for(task, 2)
        for _ in range(10):
            await asyncio.sleep(0)
    assert states == ["listening", "idle"]
    assert room not in companion._rooms  # the real end_room ran to the end


def _end_client(user_id: str) -> TestClient:
    app = FastAPI()
    add_error_handler(app)
    app.include_router(companion.router, prefix="/api/v1")
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=user_id)
    app.dependency_overrides[current_workspace_id] = lambda: "ws1"
    return TestClient(app)


class TestEndRoute:
    def test_owner_ends_their_room(self, monkeypatch):
        monkeypatch.delenv("COMPANION_VOICE", raising=False)  # cleanup works with the flag off
        with patch.object(companion, "end_room", new=AsyncMock()) as end:
            resp = _end_client("u1").post("/api/v1/companion/voice/rooms/companion-u1-abc/end")
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"room": "companion-u1-abc", "ended": True}
        end.assert_awaited_once_with("companion-u1-abc")

    @pytest.mark.parametrize("room", ["companion-u2-abc", "companion-u1x-abc", "call-u1-abc"])
    def test_someone_elses_room_is_404(self, room):
        with patch.object(companion, "end_room", new=AsyncMock()) as end:
            resp = _end_client("u1").post(f"/api/v1/companion/voice/rooms/{room}/end")
        assert resp.status_code == 404
        end.assert_not_awaited()


async def test_a_new_room_ends_the_users_previous_one(monkeypatch):
    companion._rooms["companion-u1-old"] = (SimpleNamespace(returncode=None), MagicMock())
    companion._rooms["companion-u2-other"] = (SimpleNamespace(returncode=None), MagicMock())
    lk = MagicMock()
    lk.__aenter__ = AsyncMock(return_value=lk)
    lk.__aexit__ = AsyncMock(return_value=False)
    lk.room.create_room = AsyncMock()
    ended: list[str] = []

    async def fake_end(room):
        ended.append(room)
        companion._rooms.pop(room, None)

    try:
        with (
            patch.object(companion.livekit_service, "_ensure_configured"),
            patch.object(
                companion.livekit_service,
                "_call_budget_remaining",
                new=AsyncMock(return_value=(None, 0)),
            ),
            patch.object(
                companion.livekit_service, "_generate_token", new=AsyncMock(return_value="jwt")
            ),
            patch.object(companion, "_pet_and_voice", new=AsyncMock(return_value=(None, "v"))),
            patch.object(companion, "_new_session", new=AsyncMock(return_value="s")),
            patch.object(companion, "end_room", new=fake_end),
            patch("livekit.api.LiveKitAPI", return_value=lk),
            patch.object(
                companion,
                "_spawn_bot",
                new=AsyncMock(return_value=SimpleNamespace(returncode=None)),
            ),
            patch.object(companion, "_turn_loop", new=AsyncMock()),
            patch.object(companion, "_end_at", new=AsyncMock()),
        ):
            out = await companion.create_companion_room("ws1", "u1")
        assert ended == ["companion-u1-old"]
        assert "companion-u2-other" in companion._rooms
        assert out["room"] in companion._rooms
    finally:
        for r in [r for r in companion._rooms if r.startswith("companion-u")]:
            companion._rooms.pop(r, None)


async def test_bot_leaves_a_room_nobody_joined(monkeypatch):
    from pocketpaw_ee.cloud.livekit import agent_companion

    monkeypatch.setattr(agent_companion, "JOIN_TIMEOUT_SECONDS", 0)
    bot = CompanionVoiceAgent("companion-u1-x", "tok")
    bot._running = True
    bot._rtc_room = SimpleNamespace(remote_participants={})
    bot._disconnect_rtc = AsyncMock()
    with patch.object(agent_companion.time, "time", side_effect=[100.0, 101.0, 101.0]):
        await asyncio.wait_for(bot._monitor_room(), 2)
    assert bot._running is False
    bot._disconnect_rtc.assert_awaited_once()


async def test_bot_waits_for_a_human_inside_the_join_timeout(monkeypatch):
    bot = CompanionVoiceAgent("companion-u1-x", "tok")
    bot._running = True
    bot._rtc_room = SimpleNamespace(remote_participants={})
    bot._disconnect_rtc = AsyncMock()
    task = asyncio.ensure_future(bot._monitor_room())
    await asyncio.sleep(0.05)
    assert not task.done()  # 30 s default: still waiting
    bot._running = False
    await asyncio.wait_for(task, 3)
    bot._disconnect_rtc.assert_not_awaited()


def test_bot_speaks_in_the_voice_it_was_given():
    from pocketpaw_ee.cloud.livekit.agent import DEFAULT_TTS_MODEL

    assert CompanionVoiceAgent("r", "t").TTS_MODEL == DEFAULT_TTS_MODEL
    assert CompanionVoiceAgent("r", "t", voice="aura-2-luna-en").TTS_MODEL == "aura-2-luna-en"
