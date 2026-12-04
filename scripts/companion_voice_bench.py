"""Companion voice latency bench (CM-1): one spoken turn at a time through the real agent.

Two modes:

  gen   Generate the bench inputs with Deepgram Aura-2 (REST /v1/speak): 20 short
        utterance WAVs and 3 voice samples (different Aura-2 voices, same line).
  run   In-process: init Beanie, create a companion room via
        ``livekit.companion.create_companion_room`` (spawns the real bot + turn
        loop), join it as the user, play each utterance, and measure end of
        utterance -> first agent audio frame received. Writes a markdown report
        with p50/p95, the per-stage breakdown the bot records
        (``livekit:companion:metrics:{room}``) and a cost-per-minute estimate.

Keys come from the environment (DEEPGRAM_API_KEY, LIVEKIT_URL/API_KEY/API_SECRET,
POCKETPAW_REDIS_URL, plus whatever the workspace agent's backend needs). Usage:

  uv run python scripts/companion_voice_bench.py gen --out .CM-1-audio
  uv run python scripts/companion_voice_bench.py run --audio .CM-1-audio \\
      --workspace <id> --user <id> --report .CM-1-results.md
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time
import wave
from pathlib import Path

UTTERANCES = [
    "Hey, how are you doing today?",
    "What's a good name for a goldfish?",
    "Tell me one fun fact about octopuses.",
    "What should I cook for dinner tonight?",
    "Can you remind me what we talked about last time?",
    "Give me a quick tip for sleeping better.",
    "What's the capital of Australia?",
    "How do I say thank you in Japanese?",
    "I'm feeling a bit tired, any advice?",
    "Suggest a short walk I could take at lunch.",
    "What's two hundred times three?",
    "Recommend a book for a rainy weekend.",
    "How long should I steep green tea?",
    "What's a nice way to start my morning?",
    "Tell me a very short joke.",
    "What is the tallest mountain in Europe?",
    "Help me name a project about gardening.",
    "How many minutes are in a day?",
    "What's one thing I could learn this week?",
    "Thanks, that's all for now.",
]
SAMPLE_LINE = "Hi! It's good to hear your voice. What's on your mind today?"
SAMPLE_VOICES = ["aura-2-andromeda-en", "aura-2-thalia-en", "aura-2-apollo-en"]
UTTERANCE_VOICE = "aura-2-orion-en"
SAMPLE_RATE = 24000

# Price assumptions (USD), pay-as-you-go list prices as published on the vendors'
# pricing pages (deepgram.com/pricing, livekit.io/pricing); re-check before use.
PRICE_STT_PER_MIN = 0.0077  # Deepgram Nova-3 streaming, per audio minute streamed
PRICE_TTS_PER_1K_CHARS = 0.030  # Deepgram Aura-2
PRICE_LIVEKIT_PER_PARTICIPANT_MIN = 0.0005  # LiveKit Cloud WebRTC participant-minute
PARTICIPANTS = 2  # user + bot


async def _speak_wav(client, key: str, model: str, text: str, path: Path) -> None:
    resp = await client.post(
        "https://api.deepgram.com/v1/speak",
        params={
            "model": model,
            "encoding": "linear16",
            "sample_rate": SAMPLE_RATE,
            "container": "wav",
        },
        headers={"Authorization": f"Token {key}"},
        json={"text": text},
        timeout=30,
    )
    resp.raise_for_status()
    path.write_bytes(resp.content)


async def gen(out: Path) -> None:
    import httpx

    key = os.environ["DEEPGRAM_API_KEY"]
    out.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient() as client:
        for voice in SAMPLE_VOICES:
            await _speak_wav(client, key, voice, SAMPLE_LINE, out / f"sample-{voice}.wav")
        for i, text in enumerate(UTTERANCES):
            await _speak_wav(client, key, UTTERANCE_VOICE, text, out / f"utt-{i:02d}.wav")
    print(f"wrote {len(SAMPLE_VOICES)} samples + {len(UTTERANCES)} utterances to {out}")


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, round(p / 100 * (len(values) - 1)))]


async def run(audio: Path, workspace: str, user: str, report: Path, turns: int) -> None:
    import numpy as np
    from livekit import rtc
    from pocketpaw_ee.cloud._core.realtime import bus as bus_mod
    from pocketpaw_ee.cloud._core.redis_client import get_redis
    from pocketpaw_ee.cloud.livekit import companion
    from pocketpaw_ee.cloud.livekit.agent_companion import REDIS_METRICS_KEY
    from pocketpaw_ee.cloud.shared.db import init_cloud_db

    class _NullBus:  # state events have no sockets to reach in a bench
        async def publish(self, _event):
            return

        def subscribe(self, *_a):
            return

    bus_mod._bus = _NullBus()
    await init_cloud_db(
        os.environ.get("POCKETPAW_MONGO_URI", "mongodb://localhost:27017/paw-enterprise")
    )
    info = await companion.create_companion_room(workspace, user)
    room_name = info["room"]
    print("room", room_name, "session", info["session_id"])

    room = rtc.Room()
    first_frame: dict[str, float] = {}
    utter_end = {"t": 0.0}

    async def watch(track: rtc.Track) -> None:
        async for ev in rtc.AudioStream(track, sample_rate=SAMPLE_RATE, num_channels=1):
            if utter_end["t"] and "t" not in first_frame:
                if np.abs(np.frombuffer(ev.frame.data, dtype=np.int16)).max() > 200:
                    first_frame["t"] = time.time()

    @room.on("track_subscribed")
    def _on_track(track, _pub, participant):
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            asyncio.ensure_future(watch(track))

    await room.connect(info["url"], info["token"])
    source = rtc.AudioSource(SAMPLE_RATE, 1)
    track = rtc.LocalAudioTrack.create_audio_track("mic", source)
    opts = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
    await room.local_participant.publish_track(track, opts)
    await asyncio.sleep(3)  # let the bot subscribe

    redis = get_redis()
    metrics_key = REDIS_METRICS_KEY.format(room=room_name)
    silence = rtc.AudioFrame(b"\0\0" * 240, SAMPLE_RATE, 1, 240)
    measured: list[float] = []
    started = time.time()
    files = sorted(audio.glob("utt-*.wav"))[:turns]
    for path in files:
        with wave.open(str(path)) as w:
            pcm = w.readframes(w.getnframes())
        first_frame.clear()
        utter_end["t"] = 0.0
        done_before = await redis.llen(metrics_key)
        for i in range(0, len(pcm), 480):  # 10 ms frames
            chunk = pcm[i : i + 480].ljust(480, b"\0")
            await source.capture_frame(rtc.AudioFrame(chunk, SAMPLE_RATE, 1, 240))
        utter_end["t"] = time.time()
        deadline = time.time() + 45
        while "t" not in first_frame and time.time() < deadline:
            await source.capture_frame(silence)
        if "t" in first_frame:
            measured.append((first_frame["t"] - utter_end["t"]) * 1000)
            print(f"{path.name}: {measured[-1]:.0f} ms")
        else:
            print(f"{path.name}: no reply within 45s")
        # Pace on the bot: wait until it has recorded this turn's metrics (the reply
        # played out) before the next utterance, so a slow reply can't spill into
        # the next turn's window and read as an instant answer.
        done_until = time.time() + 90
        while time.time() < done_until and await redis.llen(metrics_key) < done_before + 1:
            await source.capture_frame(silence)
        for _ in range(int(2 / 0.01)):
            await source.capture_frame(silence)
    session_min = (time.time() - started) / 60

    raw = await get_redis().lrange(REDIS_METRICS_KEY.format(room=room_name), 0, -1)
    stages = [json.loads(r) for r in raw]
    # A card hand-off runs the real agent in the background of THIS process: let it
    # land in the thread before the process exits.
    from pocketpaw_ee.cloud.chat.runs import service as run_service

    card_until = time.time() + 180
    while time.time() < card_until and await run_service.find_active_run_for_scope(
        workspace_id=workspace, context_type="session", scope_id=info["session_id"]
    ):
        await source.capture_frame(silence)
    await room.disconnect()
    await companion.end_room(room_name)
    _write_report(report, measured, stages, session_min, len(files))


def _write_report(report: Path, measured, stages, session_min: float, attempted: int) -> None:
    def col(name: str) -> list[float]:
        return [s[name] for s in stages if isinstance(s.get(name), (int, float))]

    def fmt(v):
        return "n/a" if v is None else f"{v:.0f}"

    tts_chars = sum(col("tts_chars"))
    stt_cost = session_min * PRICE_STT_PER_MIN
    tts_cost = tts_chars / 1000 * PRICE_TTS_PER_1K_CHARS
    lk_cost = session_min * PARTICIPANTS * PRICE_LIVEKIT_PER_PARTICIPANT_MIN
    total = stt_cost + tts_cost + lk_cost
    lines = [
        "# CM-1 companion voice latency",
        "",
        f"Turns attempted {attempted}, replies heard {len(measured)}, "
        f"session {session_min:.2f} min.",
        "",
        "| metric (ms) | p50 | p95 |",
        "|---|---|---|",
        f"| end of utterance -> first agent audio frame (client) | "
        f"{fmt(_pct(measured, 50))} | {fmt(_pct(measured, 95))} |",
    ]
    for name, label in [
        ("stt_final_ms", "end of speech -> STT final (bot, approx)"),
        ("agent_first_token_ms", "STT final -> agent first token"),
        ("first_tts_byte_ms", "STT final -> first TTS audio byte"),
    ]:
        vals = col(name)
        lines.append(f"| {label} | {fmt(_pct(vals, 50))} | {fmt(_pct(vals, 95))} |")
    lines += [
        "",
        "## Cost estimate (excluding the agent's LLM tokens)",
        "",
        f"- STT: {session_min:.2f} streamed min x ${PRICE_STT_PER_MIN}/min = ${stt_cost:.4f}",
        f"- TTS: {tts_chars:.0f} chars x ${PRICE_TTS_PER_1K_CHARS}/1k = ${tts_cost:.4f}",
        f"- LiveKit: {session_min:.2f} min x {PARTICIPANTS} participants x "
        f"${PRICE_LIVEKIT_PER_PARTICIPANT_MIN} = ${lk_cost:.4f}",
        f"- Total ${total:.4f}; per session-minute ${total / session_min:.4f}"
        if session_min
        else "- Total n/a",
        "",
        "Prices are list-price assumptions (Deepgram pricing page: Nova-3 streaming "
        "$0.0077/min, Aura-2 $0.030/1k chars; LiveKit Cloud $0.0005/participant-min). "
        "Deepgram streaming bills every streamed second, silence included.",
        "",
        "## Per-turn bot metrics",
        "",
        "```",
        *[json.dumps(s) for s in stages],
        "```",
    ]
    if measured:
        lines.insert(4, f"Mean client latency {statistics.mean(measured):.0f} ms.")
    report.write_text("\n".join(lines) + "\n")
    print("wrote", report)


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gen")
    g.add_argument("--out", type=Path, default=Path(".CM-1-audio"))
    r = sub.add_parser("run")
    r.add_argument("--audio", type=Path, default=Path(".CM-1-audio"))
    r.add_argument("--workspace", required=True)
    r.add_argument("--user", required=True)
    r.add_argument("--report", type=Path, default=Path(".CM-1-results.md"))
    r.add_argument("--turns", type=int, default=20)
    a = p.parse_args()
    if a.cmd == "gen":
        asyncio.run(gen(a.out))
    else:
        asyncio.run(run(a.audio, a.workspace, a.user, a.report, a.turns))


if __name__ == "__main__":
    main()
