"""Companion voice bot: one user, one agent, spoken turns (``COMPANION_VOICE`` spike).

Runs as a subprocess (``python -m pocketpaw_ee.cloud.livekit.agent_companion``)
that ``companion.py`` spawns per 1:1 room. It subclasses ``CallMeetingAgent`` so
the call bot's Deepgram pieces are reused as they are: Nova-3 STT per mic
(``_pipe_audio_to_stt``), the "paw-voice" track and Aura-2 TTS (``_start_voice``,
``_speaker_worker``, ``_speak``), and the Redis ``say`` / ``say_end`` / ``stop``
command channel ``livekit:bot:cmd:{room}``. The call bot itself is untouched.

What differs: no meeting notes or summaries (both overridden as no-ops); each
FINAL transcript is RPUSHed as ``{turn_id, text, t_final, t_eos, stt_stream_s}``
onto ``livekit:companion:utt:{room}`` for the API process, which runs the real
agent turn and streams sentences back as ``say`` commands with
``ask_id = turn_id``. When a turn's audio has played out the inherited
``_signal_done`` pushes ``livekit:ask:done:{turn_id}``, and the bot RPUSHes one
metrics JSON line onto ``livekit:companion:metrics:{room}`` (also logged).

The subprocess has no Mongo and no realtime bus; state events are the API's job.
Timestamps are wall-clock ``time.time()`` on the same host, so cross-process
deltas are meaningful only when bot and API share a machine (they do today).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any

from pocketpaw_ee.cloud.livekit.agent import BOT_IDENTITY, CallMeetingAgent

logger = logging.getLogger(__name__)

REDIS_UTTERANCE_KEY = "livekit:companion:utt:{room}"
REDIS_METRICS_KEY = "livekit:companion:metrics:{room}"
_REDIS_TTL = 3600
# A 1:1 room with nobody left in it ends after this many seconds.
_EMPTY_GRACE_SECONDS = 10


class CompanionVoiceAgent(CallMeetingAgent):
    """``CallMeetingAgent`` minus notes, plus per-utterance hand-off and turn metrics."""

    def __init__(self, room_name: str, bot_token: str, livekit_url: str = "") -> None:
        # The command channel is keyed by group_id; the room name is the key here.
        super().__init__(room_name, room_name, bot_token, livekit_url)
        self._turns: dict[str, dict[str, Any]] = {}

    # -- notes machinery off ------------------------------------------------

    async def _clear_live_transcript(self) -> None:
        return None

    async def _progressive_worker(self) -> None:
        return None

    async def _finalize_notes(self) -> None:
        return None

    def add_transcript_segment(self, speaker: str, text: str, identity: str = "") -> None:
        # Nothing reads a companion transcript; don't grow memory or mirror to Redis.
        return None

    async def _monitor_room(self) -> None:
        """End once the room has had a human and then none for ``_EMPTY_GRACE_SECONDS``."""
        had_human = False
        empty_since: float | None = None
        while self._running:
            room = self._rtc_room
            humans = 0
            if room is not None:
                humans = sum(1 for pid in room.remote_participants if pid != BOT_IDENTITY)
            if humans:
                had_human, empty_since = True, None
            elif had_human:
                empty_since = empty_since or time.time()
                if time.time() - empty_since > _EMPTY_GRACE_SECONDS:
                    logger.info("Companion: room %s empty, ending", self.room_name)
                    self._running = False
                    await self._disconnect_rtc()
                    return
            await asyncio.sleep(1)

    # -- STT -> utterance hand-off -----------------------------------------

    async def _collect_stt_results(
        self, stt_stream: Any, participant_id: str, participant_name: str
    ) -> None:
        from livekit.agents.stt import SpeechEventType

        stream_start = time.time()  # approx: called right after the STT stream opens
        try:
            async for event in stt_stream:
                if not self._running:
                    break
                if event.type != SpeechEventType.FINAL_TRANSCRIPT or not event.alternatives:
                    continue
                alt = event.alternatives[0]
                text = alt.text.strip()
                if text:
                    await self._hand_off(text, alt, stream_start)
        except Exception as exc:
            logger.debug("Companion: STT collection ended for %s: %s", participant_id, exc)

    async def _hand_off(self, text: str, alt: Any, stream_start: float) -> None:
        now = time.time()
        end_time = float(getattr(alt, "end_time", 0.0) or 0.0)
        utt = {
            "turn_id": uuid.uuid4().hex[:12],
            "text": text,
            "t_final": now,
            # End of speech, from Deepgram's word timing; approximate.
            "t_eos": stream_start + end_time if end_time else now,
            "stt_stream_s": round(now - stream_start, 2),
        }
        self._turns[utt["turn_id"]] = dict(utt, tts_chars=0)
        logger.info("Companion: final [%s] %s", utt["turn_id"], text)
        redis = await self._get_redis()
        if redis is None:
            return
        key = REDIS_UTTERANCE_KEY.format(room=self.room_name)
        try:
            await redis.rpush(key, json.dumps(utt))
            await redis.expire(key, _REDIS_TTL)
        except Exception as exc:
            logger.warning("Companion: could not hand off utterance: %s", exc)

    # -- TTS metrics --------------------------------------------------------

    def _handle_command(self, raw: Any) -> None:
        try:
            cmd = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        except (TypeError, ValueError, AttributeError):
            cmd = None
        if isinstance(cmd, dict):
            turn = self._turns.get(str(cmd.get("ask_id") or ""))
            if turn is not None:
                if cmd.get("type") == "say":
                    turn["tts_chars"] += len(str(cmd.get("text") or ""))
                elif cmd.get("type") == "say_end":
                    turn["agent_first_token_ms"] = cmd.get("agent_first_token_ms")
        super()._handle_command(raw)

    async def _speak(self, text: str) -> None:
        turn = self._turns.get(self._speaking_ask_id)
        async with self._tts.synthesize(text) as stream:
            async for audio in stream:
                if turn is not None and "t_first_tts" not in turn:
                    turn["t_first_tts"] = time.time()
                await self._audio_source.capture_frame(audio.frame)

    async def _signal_done(self, ask_id: str) -> None:
        await super()._signal_done(ask_id)
        turn = self._turns.pop(ask_id, None)
        if turn is not None:
            await self._record_metrics(turn)

    async def _record_metrics(self, turn: dict[str, Any]) -> None:
        metrics = turn_metrics(turn)
        logger.info("companion.turn_metrics %s", json.dumps(metrics))
        redis = await self._get_redis()
        if redis is None:
            return
        key = REDIS_METRICS_KEY.format(room=self.room_name)
        try:
            await redis.rpush(key, json.dumps(metrics))
            await redis.expire(key, _REDIS_TTL)
        except Exception as exc:
            logger.warning("Companion: could not record metrics: %s", exc)


def turn_metrics(turn: dict[str, Any]) -> dict[str, Any]:
    """One turn's latency + cost inputs; ``*_ms`` are relative to the STT final."""
    t_final = turn["t_final"]
    first_tts = turn.get("t_first_tts")
    return {
        "turn_id": turn["turn_id"],
        "stt_final_ms": round((t_final - turn["t_eos"]) * 1000),  # end of speech -> final
        "agent_first_token_ms": turn.get("agent_first_token_ms"),
        "first_tts_byte_ms": round((first_tts - t_final) * 1000) if first_tts else None,
        "stt_stream_s": turn["stt_stream_s"],
        "tts_chars": turn["tts_chars"],
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Companion voice bot")
    parser.add_argument("--room", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--url", default="")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    async def _main() -> None:
        agent = CompanionVoiceAgent(args.room, args.token, args.url)
        await agent.start()
        while agent._running:
            await asyncio.sleep(1)
        await agent.stop()

    asyncio.run(_main())
