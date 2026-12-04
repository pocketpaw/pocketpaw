"""Companion voice bot: one user, one agent, spoken turns (``COMPANION_VOICE`` spike).

Runs as a subprocess (``python -m pocketpaw_ee.cloud.livekit.agent_companion``)
that ``companion.py`` spawns per 1:1 room. It subclasses ``CallMeetingAgent`` so
the call bot's Deepgram pieces are reused as they are: Nova-3 STT per mic
(``_pipe_audio_to_stt``), the "paw-voice" track and Aura-2 TTS (``_start_voice``,
``_speaker_worker``, ``_speak``), and the Redis ``say`` / ``say_end`` / ``stop``
command channel ``livekit:bot:cmd:{room}``. The call bot itself is untouched
apart from ``STT_INTERIM_RESULTS``, which this bot turns on, and ``TTS_MODEL``,
which ``--voice`` sets to the pet's Aura-2 voice (the API resolves it).

What differs: no meeting notes or summaries (both overridden as no-ops); each
FINAL transcript is RPUSHed as ``{turn_id, text, t_final, t_eos, stt_stream_s}``
onto ``livekit:companion:utt:{room}`` for the API process, which runs the turn
and streams sentences back as ``say`` commands with ``ask_id = turn_id``, after a
``turn_start`` command naming the turn it is answering. When a turn's audio has
played out the inherited ``_signal_done`` pushes ``livekit:ask:done:{turn_id}``,
and the bot RPUSHes one metrics JSON line onto ``livekit:companion:metrics:{room}``
(also logged).

Barge-in: while a turn is live (thinking or talking), an interim or final transcript
that ``is_barge_in`` accepts stops the voice here at once (``_stop_speaking``), then
RPUSHes ``{text, heard}`` onto ``livekit:companion:barge:{turn_id}``; ``heard`` is the
turn's sentences whose audio had started, the half-spoken one included. It also pushes
the done key with ``{interrupted, heard}`` instead of ``1``, so an API whose barge watch
failed (or that never got the notice) still ends the turn as cut, within its playback
wait. Later ``say`` / ``say_end`` for that turn are dropped. When the first human joins
the bot sets ``livekit:companion:joined:{room}`` (wall-clock seconds, ``SET NX``,
retried each second until it lands); the API meters the user's voice time from it. The
bot exits once the room has emptied, or when nobody joined within
``JOIN_TIMEOUT_SECONDS``. While speaking, the heard text so far is kept in
``livekit:companion:heard:{turn_id}`` for a turn the room ends mid-reply. An interim
made only of backchannel words or phrases ("uh huh", "I see", "got it") or under
``BARGE_IN_MIN_CHARS`` letters never barges in.

The subprocess has no Mongo and no realtime bus; state events are the API's job.
Timestamps are wall-clock ``time.time()`` on the same host, so cross-process
deltas are meaningful only when bot and API share a machine (they do today).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from typing import Any

from pocketpaw_ee.cloud.livekit.agent import (
    BOT_IDENTITY,
    REDIS_ASK_DONE_KEY,
    REDIS_ASK_DONE_TTL,
    CallMeetingAgent,
)

logger = logging.getLogger(__name__)

REDIS_UTTERANCE_KEY = "livekit:companion:utt:{room}"
REDIS_METRICS_KEY = "livekit:companion:metrics:{room}"
REDIS_BARGE_KEY = "livekit:companion:barge:{turn_id}"
REDIS_HEARD_KEY = "livekit:companion:heard:{turn_id}"
# Wall-clock time the first human joined; the API meters voice time from it.
REDIS_JOINED_KEY = "livekit:companion:joined:{room}"
_REDIS_TTL = 3600
# A 1:1 room with nobody left in it ends after this many seconds.
_EMPTY_GRACE_SECONDS = 10
# A room nobody joins (the client failed or went away) ends after this many seconds.
JOIN_TIMEOUT_SECONDS = 30

# Barge-in guard: an interim made only of these words and phrases (hyphens read as
# spaces) never interrupts the pet.
BARGE_IN_BACKCHANNELS = frozenset(
    {
        *"mm mmm mhm mhmm mmhm hmm hm uh um ah oh huh yeah yep yes ok okay alright right "
        "sure true cool nice wow".split(),
        *("mm hm", "mm hmm", "uh huh", "i see", "got it", "fair enough", "oh okay", "oh ok"),
    }
)
# Fewer letters than this never interrupts either.
BARGE_IN_MIN_CHARS = 4


def is_barge_in(text: str) -> bool:
    """True when ``text`` (an interim or final transcript) should cut the pet off."""
    words = re.findall(r"[a-z0-9']+", text.lower().replace("-", " "))
    i = 0
    while i < len(words):  # can the whole interim be read as backchannels?
        step = next((n for n in (2, 1) if " ".join(words[i : i + n]) in BARGE_IN_BACKCHANNELS), 0)
        if not step:
            break
        i += step
    else:
        return False  # only backchannels (or no words at all)
    return len(re.sub(r"[^a-z0-9]", "", "".join(words))) >= BARGE_IN_MIN_CHARS


class CompanionVoiceAgent(CallMeetingAgent):
    """``CallMeetingAgent`` minus notes, plus hand-off, barge-in and turn metrics."""

    STT_INTERIM_RESULTS = True  # barge-in reacts to interims; finals land ~2 s late

    def __init__(
        self, room_name: str, bot_token: str, livekit_url: str = "", voice: str = ""
    ) -> None:
        # The command channel is keyed by group_id; the room name is the key here.
        super().__init__(room_name, room_name, bot_token, livekit_url)
        if voice:
            self.TTS_MODEL = voice
        self._turns: dict[str, dict[str, Any]] = {}
        self._live_turn = ""  # the turn the API is answering (thinking or talking)
        self._interrupted: set[str] = set()  # one id per barge-in; bounded by the call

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
        """End once the room has had a human and then none for ``_EMPTY_GRACE_SECONDS``,
        or never had one within ``JOIN_TIMEOUT_SECONDS``."""
        had_human = marked = False
        joined_at: float | None = None
        empty_since: float | None = None
        started = time.time()
        while self._running:
            room = self._rtc_room
            humans = 0
            if room is not None:
                humans = sum(1 for pid in room.remote_participants if pid != BOT_IDENTITY)
            if humans:
                # The mark keeps the first join time and is retried every tick until it
                # lands: without it the API refunds the whole session.
                joined_at = joined_at or time.time()
                if not marked:
                    marked = await self._record_joined(joined_at)
                had_human, empty_since = True, None
            elif had_human:
                empty_since = empty_since or time.time()
                if time.time() - empty_since > _EMPTY_GRACE_SECONDS:
                    logger.info("Companion: room %s empty, ending", self.room_name)
                    self._running = False
                    await self._disconnect_rtc()
                    return
            elif time.time() - started > JOIN_TIMEOUT_SECONDS:
                logger.info("Companion: nobody joined room %s, ending", self.room_name)
                self._running = False
                await self._disconnect_rtc()
                return
            await asyncio.sleep(1)

    async def _record_joined(self, joined_at: float | None = None) -> bool:
        """Note when the human joined (``SET NX``): voice time is metered from it.

        True once the mark is stored (or was already there); False to retry later.
        """
        redis = await self._get_redis()
        if redis is None:
            return False
        try:
            key = REDIS_JOINED_KEY.format(room=self.room_name)
            await redis.set(key, str(joined_at or time.time()), nx=True, ex=_REDIS_TTL)
        except Exception as exc:
            logger.warning("Companion: could not record the join time, will retry: %s", exc)
            return False
        return True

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
                if not event.alternatives or event.type not in (
                    SpeechEventType.INTERIM_TRANSCRIPT,
                    SpeechEventType.FINAL_TRANSCRIPT,
                ):
                    continue  # START_OF_SPEECH carries no text to tell "mm" from "wait"
                alt = event.alternatives[0]
                text = alt.text.strip()
                if not text:
                    continue
                if self._live_turn and is_barge_in(text):
                    await self._barge_in(text)
                if event.type == SpeechEventType.FINAL_TRANSCRIPT:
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

    # -- barge-in -------------------------------------------------------------

    async def _barge_in(self, text: str) -> None:
        """Cut the live turn off: silence here first, then tell the API what was heard."""
        turn_id, self._live_turn = self._live_turn, ""
        if not turn_id or turn_id in self._interrupted:
            return
        self._interrupted.add(turn_id)
        self._stop_speaking()
        turn = self._turns.get(turn_id)
        heard = " ".join(turn.get("heard", [])) if turn else ""
        if turn is not None:
            turn["interrupted"] = True
        logger.info("Companion: barge-in on [%s] by %r", turn_id, text)
        await self._push_ask_key(
            REDIS_BARGE_KEY.format(turn_id=turn_id),
            json.dumps({"text": text, "heard": heard}),
            _REDIS_TTL,
        )
        # Also end the API's playback wait as a cut, in case the notice above was lost
        # or the API's barge watch broke; it carries the same heard text.
        await self._push_ask_key(
            REDIS_ASK_DONE_KEY.format(ask_id=turn_id),
            json.dumps({"interrupted": True, "heard": heard}),
            REDIS_ASK_DONE_TTL,
        )
        await self._signal_done(turn_id)  # metrics only: the plain "1" done is suppressed

    # -- commands + TTS metrics -----------------------------------------------

    def _handle_command(self, raw: Any) -> None:
        try:
            cmd = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
        except (TypeError, ValueError, AttributeError):
            cmd = None
        if isinstance(cmd, dict):
            ask_id = str(cmd.get("ask_id") or "")
            if cmd.get("type") == "turn_start":
                self._live_turn = ask_id
                return
            if ask_id in self._interrupted and cmd.get("type") in ("say", "say_end"):
                return  # the API's tail for a turn already cut off: never voice it
            turn = self._turns.get(ask_id)
            if turn is not None:
                if cmd.get("type") == "say":
                    turn["tts_chars"] += len(str(cmd.get("text") or ""))
                elif cmd.get("type") == "say_end":
                    turn["agent_first_token_ms"] = cmd.get("agent_first_token_ms")
        super()._handle_command(raw)

    async def _speak(self, text: str) -> None:
        turn = self._turns.get(self._speaking_ask_id)
        started = False
        async with self._tts.synthesize(text) as stream:
            async for audio in stream:
                if turn is not None and not started:
                    started = True
                    turn.setdefault("t_first_tts", time.time())
                    turn.setdefault("heard", []).append(text)
                    self._spawn_bg(self._report_heard(turn["turn_id"], turn["heard"]))
                await self._audio_source.capture_frame(audio.frame)

    async def _report_heard(self, turn_id: str, heard: list[str]) -> None:
        """Keep the heard text where the API finds it if the room ends mid-reply."""
        redis = await self._get_redis()
        if redis is None:
            return
        try:
            await redis.set(REDIS_HEARD_KEY.format(turn_id=turn_id), " ".join(heard), ex=_REDIS_TTL)
        except Exception as exc:
            logger.debug("Companion: could not record heard text: %s", exc)

    async def _signal_done(self, ask_id: str) -> None:
        if ask_id == self._live_turn:
            self._live_turn = ""
        if ask_id not in self._interrupted:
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
        "interrupted": bool(turn.get("interrupted")),
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Companion voice bot")
    parser.add_argument("--room", required=True)
    parser.add_argument("--token", required=True)
    parser.add_argument("--url", default="")
    parser.add_argument("--voice", default="")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    async def _main() -> None:
        agent = CompanionVoiceAgent(args.room, args.token, args.url, args.voice)
        await agent.start()
        while agent._running:
            await asyncio.sleep(1)
        await agent.stop()

    asyncio.run(_main())
