"""Companion voice: a 1:1 LiveKit room where the user talks to their own pet agent.

``POST /api/v1/companion/voice/rooms`` -> ``{room, token, url, expires_at, session_id}``.
Dark unless ``COMPANION_VOICE`` is truthy (read per request; off answers 404;
``GET /companion/voices`` reports it as ``voice_call``). The route resolves the
user's pet (``companion.service.companion_agent``; no pet yet = the workspace
default agent and voice), checks the chat session (the client's open one, through
the same ``resolve_scope_context(surface="companion")`` the text chat uses, else a
new session pinned to the pet), mints the user's token, spawns ``agent_companion``
with ``--voice`` set to ``voice_of(pet)``, and starts one turn loop in THIS process
(the agent run needs Mongo and the realtime bus, which the bot does not have).

The turn loop BLPOPs the bot's finals from ``livekit:companion:utt:{room}`` (finals
queued during a turn merge into one) and hands each to ``run_turn`` with the room's
``_VoiceBrain``: it persists the user message into the session thread, builds a
short voice prompt (the pet's soul persona, a soul recall time-boxed to 300 ms, the
last 8 thread messages, ``VOICE_RULES``, which embed ``COMPANION_SAFETY_RULES``)
and streams ONE reply through ``llm.stream_text`` (Cloudflare first). Deltas lose
a trailing ``[[CARD: ...]]`` marker, are regrouped by ``split_sentences`` and
published as ``say`` commands after one ``turn_start``, then ``say_end``. A complete
card marker starts the real agent run (surface ``companion``, same user message id)
in the background; its reply lands in the thread unspoken. Once playback is done
the spoken reply is persisted, broadcast as ``message.new`` on the session (the
run path's own broadcast, so the open thread reloads) and fed to ``pool.observe``.

Barge-in: ``run_turn`` also waits on ``livekit:companion:barge:{turn_id}``. On a cut
the bot is already silent; the API cancels the stream, skips the playback wait,
persists only what was heard as ``run_status="interrupted"`` (nothing when cut while
thinking) and goes back to ``listening``. A fully streamed card marker still runs.
A done payload of ``{interrupted, heard}`` also ends a turn as cut; a room ending
mid-reply saves the bot's ``heard`` key. Long waits use ``assistant.blpop_polled``.

It emits ``companion.voice_state`` (``listening`` / ``thinking`` / ``talking`` /
``idle``) to the user. Voice time is metered per USER (``DailyMeter.
COMPANION_VOICE_SECONDS``, UTC day) against the plan's ``companion_voice_seconds_per_day``
(``GET /companion/voice/budget``); the workspace call budget is not used. Creating a
room RESERVES its whole session (the smaller of ``COMPANION_VOICE_MAX_SECONDS``, default
900, and what is left) with one atomic ``try_spend``, so parallel creates and other
workers can never overspend; under ``MIN_SESSION_SECONDS`` left, or a failed reserve, is
a 402 ``billing.voice_limit``. A room ends at ``expires_at`` (when the budget is the
limit, the pet first says ``GOODBYE_LINE``), on ``POST .../rooms/{room}/end`` (owner
only), when the user opens another one (in this process), and once the bot exits. Every
path runs ``end_room``, which refunds the unused part once (only the call that pops the
room): reserved minus the time since the bot's join mark, all of it with no join. An
unreadable mark, a failed refund or a restart keeps the reservation (fail closed).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from pocketpaw_ee.cloud._core.errors import CloudError
from pocketpaw_ee.cloud._core.realtime.emit import emit
from pocketpaw_ee.cloud._core.realtime.events import CompanionVoiceState
from pocketpaw_ee.cloud.companion.safety import COMPANION_SAFETY_RULES
from pocketpaw_ee.cloud.livekit import service as livekit_service
from pocketpaw_ee.cloud.livekit.agent import REDIS_ASK_DONE_KEY, REDIS_BOT_CMD_CHANNEL
from pocketpaw_ee.cloud.livekit.agent_companion import (
    REDIS_BARGE_KEY,
    REDIS_HEARD_KEY,
    REDIS_JOINED_KEY,
    REDIS_UTTERANCE_KEY,
)
from pocketpaw_ee.cloud.livekit.assistant import blpop_polled
from pocketpaw_ee.cloud.livekit.llm import split_sentences
from pocketpaw_ee.cloud.metering import service as metering_service
from pocketpaw_ee.cloud.metering.domain import DailyMeter
from pocketpaw_ee.cloud.shared.deps import current_user, current_workspace_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/companion/voice", tags=["Companion voice"])

BOT_MODULE = "pocketpaw_ee.cloud.livekit.agent_companion"
_DONE_WAIT_SECONDS = 60
_SOUL_TIMEOUT_SECONDS = 0.3
_VOICE_MAX_TOKENS = 200
COMPANION_SURFACE = "companion"  # SurfaceKind.COMPANION, without importing the registry

# room -> (bot process, turn loop task); in-memory like the call bot's registry.
_rooms: dict[str, tuple[Any, asyncio.Task]] = {}
# room -> (reserved seconds, the UTC day they were reserved on, wall-clock creation time).
_reserved: dict[str, tuple[int, str, float]] = {}

VOICE_METER = DailyMeter.COMPANION_VOICE_SECONDS
GOODBYE_LINE = "That's all our talk time for today. Talk to you tomorrow!"
_GOODBYE_LEAD_SECONDS = 6  # the goodbye starts this long before the budget runs out
MIN_SESSION_SECONDS = 15  # with less than this left, a new room is refused


def _usable(left: int) -> int:
    """Seconds a new room could actually get: 0 under ``MIN_SESSION_SECONDS``."""
    return left if left >= MIN_SESSION_SECONDS else 0


def _voice_limit() -> CloudError:
    return CloudError(402, "billing.voice_limit", "Voice limit: daily voice minutes used up")


def enabled() -> bool:
    return os.environ.get("COMPANION_VOICE", "").strip().lower() in {"1", "true", "yes", "on"}


def _max_seconds() -> int:
    try:
        return max(60, int(os.environ.get("COMPANION_VOICE_MAX_SECONDS", "900")))
    except ValueError:
        return 900


class CompanionVoiceBudget(BaseModel):
    seconds_per_day: int | None  # None = uncapped
    seconds_used: int
    seconds_left: int | None  # None = uncapped
    resets_at: datetime  # the next UTC midnight


class CompanionRoomRequest(BaseModel):
    session_id: str | None = None  # continue an existing chat session; else a new one


class CompanionRoomResponse(BaseModel):
    room: str
    token: str
    url: str
    expires_at: datetime
    session_id: str  # the chat thread the spoken turns land in


# ---------------------------------------------------------------------------
# Turn handling (pure; the I/O is injected so it can be tested without services)
# ---------------------------------------------------------------------------

Deltas = Callable[[str], AsyncIterator[str]]
Publish = Callable[[dict[str, Any]], Awaitable[None]]
EmitState = Callable[[str], Awaitable[None]]
WaitDone = Callable[[str], Awaitable[dict[str, Any] | None]]  # a dict = cut, from the bot
WaitBarge = Callable[[str], Awaitable[dict[str, Any]]]
ReadHeard = Callable[[str], Awaitable[str | None]]
OnReply = Callable[[str, bool], Awaitable[None]]  # (spoken text, interrupted)
OnCard = Callable[[str], Awaitable[None]]

_CARD_MARKER = "[[CARD:"

VOICE_RULES = f"""You are talking out loud with the user in a live voice call.
- Reply in 1 to 3 short spoken sentences. Plain words only: no markdown, lists, headings, \
code, links or emoji.
{COMPANION_SAFETY_RULES}
- If the user asks for something visual, a list, a tracker, a plan, or anything that needs \
tools or a card in the chat, say a short acknowledgement such as "On it, I'll put that in the \
chat." and end with one final line exactly like: [[CARD: <what to build>]]"""


async def strip_card_marker(deltas: AsyncIterator[str], found: list[str]) -> AsyncIterator[str]:
    """Pass deltas through minus a trailing ``[[CARD: ...]]`` line; its request goes to ``found``.

    A possible partial marker at the end of the buffer is held back, so a marker split
    across deltas never reaches the speaker. The request lands in ``found`` as soon as
    the closing ``]]`` streams (or the stream ends inside the marker), so a turn cut
    off right after a complete marker still knows about it.
    """
    buf, in_marker, closed = "", False, False
    async for delta in deltas:
        buf += delta
        if not in_marker:
            i = buf.find(_CARD_MARKER)
            if i < 0:
                keep = next(
                    (
                        k
                        for k in range(min(len(buf), len(_CARD_MARKER) - 1), 0, -1)
                        if _CARD_MARKER.startswith(buf[-k:])
                    ),
                    0,
                )
                if len(buf) > keep:
                    yield buf[: len(buf) - keep]
                    buf = buf[len(buf) - keep :]
                continue
            if buf[:i]:
                yield buf[:i]
            buf, in_marker = buf[i + len(_CARD_MARKER) :], True
        if not closed and "]]" in buf:
            closed = True
            _add_card(buf, found)
    if in_marker and not closed:
        _add_card(buf, found)
    elif not in_marker and buf:
        yield buf


def _add_card(marker_body: str, found: list[str]) -> None:
    request = marker_body.split("]]", 1)[0].strip()
    if request:
        found.append(request)


def build_voice_prompt(
    *,
    agent_name: str,
    persona: str,
    memories: list[str],
    history: list[dict[str, str]],
    text: str,
) -> tuple[str, str]:
    """The fast brain's ``(system, user)`` pair; history is folded into ``user``."""
    system = [f"You are {agent_name}." if agent_name else "You are the user's companion."]
    if persona:
        system.append(f"Persona:\n{persona}")
    if memories:
        system.append("What you remember about the user:\n" + "\n".join(f"- {m}" for m in memories))
    system.append(VOICE_RULES)
    lines = [f"{h.get('role', 'user')}: {h.get('content', '')}" for h in history[-8:]]
    user = (
        "Recent conversation:\n" + "\n".join(lines) + "\n\n" if lines else ""
    ) + f"The user just said: {text}"
    return "\n\n".join(system), user


async def run_turn(
    utt: dict[str, Any],
    *,
    agent_deltas: Deltas,
    publish: Publish,
    emit_state: EmitState,
    wait_done: WaitDone,
    on_reply: OnReply | None = None,
    on_card: OnCard | None = None,
    wait_barge: WaitBarge | None = None,
    read_heard: ReadHeard | None = None,
) -> dict[str, Any]:
    """Answer one final transcript out loud; returns the API-side turn metrics.

    ``on_card(request)`` runs once, as soon as a complete card marker has streamed.
    ``on_reply(text, interrupted)`` runs at the end with what the user heard: the
    whole reply after playback, or the bot's ``heard`` text when ``wait_barge`` fired
    first (the stream is then cancelled and playback is not waited for). Callback
    errors are logged, never raised. ``wait_done`` returning ``{interrupted, heard}``
    also counts as a cut (the bot's fallback when its barge notice is lost or the watch
    failed). A turn cancelled mid-reply (the room ending) still hands ``on_reply`` the
    bot's ``read_heard`` text, as interrupted, in the background.
    """
    turn_id, t_final = utt["turn_id"], float(utt["t_final"])
    await publish({"type": "turn_start", "ask_id": turn_id})
    await emit_state("thinking")
    first_token_ms: int | None = None
    card: list[str] = []
    spoken: list[str] = []
    card_started = False
    cut_at_done: dict[str, Any] | None = None

    async def timed() -> AsyncIterator[str]:
        nonlocal first_token_ms
        async for delta in agent_deltas(utt["text"]):
            if first_token_ms is None and delta.strip():
                first_token_ms = round((time.time() - t_final) * 1000)
            yield delta

    async def start_card() -> None:
        nonlocal card_started
        if card and not card_started and on_card is not None:
            card_started = True
            await _quietly(on_card(card[0]), "on_card", turn_id)

    async def answer() -> None:
        try:
            async for sentence in split_sentences(strip_card_marker(timed(), card)):
                if not spoken:
                    await emit_state("talking")
                spoken.append(sentence)
                await publish({"type": "say", "ask_id": turn_id, "text": sentence})
        finally:
            await publish(
                {"type": "say_end", "ask_id": turn_id, "agent_first_token_ms": first_token_ms}
            )
        await start_card()
        if spoken:
            nonlocal cut_at_done
            try:
                played = await wait_done(turn_id)
                if isinstance(played, dict) and played.get("interrupted"):
                    cut_at_done = played
            except Exception:  # a Redis blip: count the reply as played, never lose it
                logger.warning("companion: playback wait failed for %s", turn_id, exc_info=True)

    try:
        barge = await _unless(answer(), wait_barge(turn_id) if wait_barge else None)
    except asyncio.CancelledError:
        # The room is ending mid-reply (hang-up, time limit): keep what was heard.
        if spoken and on_reply is not None:
            _spawn(_save_cut(turn_id, " ".join(spoken), on_reply, read_heard))
        raise
    barge = barge or cut_at_done
    await start_card()  # after a cut: a marker that fully streamed before it still counts
    reply = " ".join(spoken) if barge is None else str(barge.get("heard") or "")
    await emit_state("listening")  # before the persist, so the UI flips with the voice
    if on_reply is not None:
        await _quietly(on_reply(reply, barge is not None), "on_reply", turn_id)
    metrics = {
        "turn_id": turn_id,
        "agent_first_token_ms": first_token_ms,
        "sentences": len(spoken),
        "card": bool(card),
        "interrupted": barge is not None,
    }
    logger.info("companion.turn %s", json.dumps(metrics))
    return metrics


async def _save_cut(
    turn_id: str, published: str, on_reply: OnReply, read_heard: ReadHeard | None
) -> None:
    heard = None
    if read_heard is not None:
        try:
            heard = await read_heard(turn_id)
        except Exception:
            logger.warning("companion: heard text unreadable for %s", turn_id, exc_info=True)
    # No report from the bot (no sentence started, or Redis is gone): fall back to every
    # sentence published, which may be more than the user heard.
    await on_reply(published if heard is None else heard, True)


async def _quietly(coro: Awaitable[Any], what: str, turn_id: str) -> None:
    try:
        await coro
    except Exception:
        logger.exception("companion: %s failed for turn %s", what, turn_id)


async def _unless(main: Awaitable[None], cut: Awaitable[Any] | None) -> Any:
    """Run ``main`` to the end and return None, unless ``cut`` finishes first.

    Then ``main`` is cancelled and ``cut``'s result is returned. A ``cut`` that fails
    is logged and ``main`` runs on. Cancelling the caller cancels both.
    """
    main_task = asyncio.ensure_future(main)
    if cut is None:
        await main_task
        return None
    cut_task = asyncio.ensure_future(cut)
    try:
        await asyncio.wait({main_task, cut_task}, return_when=asyncio.FIRST_COMPLETED)
        if not main_task.done() and cut_task.exception() is not None:
            logger.warning("companion: barge-in watch failed", exc_info=cut_task.exception())
            await main_task
    finally:
        for task in (main_task, cut_task):
            task.cancel()
        await asyncio.gather(main_task, cut_task, return_exceptions=True)
    if not main_task.cancelled():
        main_task.result()  # re-raise the answer's own error
        return None
    return cut_task.result()


# Strong refs: the event loop only weak-refs tasks, so an unreferenced one can vanish mid-run.
_background: set[asyncio.Task] = set()


def _spawn(coro: Awaitable[Any]) -> None:
    task = asyncio.ensure_future(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    task.add_done_callback(_log_task_error)


def _log_task_error(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error("companion: background task failed", exc_info=task.exception())


class _VoiceBrain:
    """The fast voice brain for one room: one short streamed LLM reply per utterance.

    Each turn persists the user message once, builds the prompt from the pinned agent's
    soul (persona + time-boxed recall) and the thread history, and streams through
    ``llm.stream_text``. ``start_card`` starts the real agent run in the background
    when the reply handed off a card; ``finish`` persists what was heard and feeds
    the soul.
    """

    def __init__(self, workspace_id: str, user_id: str, session_id: str) -> None:
        self.workspace_id, self.user_id, self.session_id = workspace_id, user_id, session_id
        self._instance_task: asyncio.Task | None = None
        self._turn: dict[str, Any] = {}

    async def _soul_context(self, agent_id: str | None, text: str) -> tuple[str, str, list[str]]:
        """``(agent_name, persona, memories)``; empty parts when the soul is missing or slow."""
        if not agent_id:
            return "", "", []
        if self._instance_task is None:
            from pocketpaw.agents.pool import get_agent_pool

            # Not cancelled on timeout: a first build may take seconds; later turns reuse it.
            self._instance_task = asyncio.ensure_future(get_agent_pool().get(agent_id))
        done, _ = await asyncio.wait({self._instance_task}, timeout=_SOUL_TIMEOUT_SECONDS)
        if not done:
            return "", "", []
        try:
            inst = self._instance_task.result()
        except Exception:
            logger.warning("companion: agent %s unavailable for the voice prompt", agent_id)
            self._instance_task = None
            return "", "", []
        persona = str((inst.config or {}).get("soul_persona") or "")
        bridge = getattr(inst.soul_manager, "bridge", None) if inst.soul_manager else None
        memories: list[str] = []
        if bridge is not None:
            try:
                memories = await asyncio.wait_for(
                    bridge.recall(text, limit=5), timeout=_SOUL_TIMEOUT_SECONDS
                )
            except TimeoutError:
                logger.info("companion: soul recall over budget, answering without memories")
            except Exception:
                logger.warning("companion: soul recall failed", exc_info=True)
        return inst.agent_name or "", persona, list(memories or [])

    async def _prepare(self, text: str) -> tuple[dict[str, Any], str, str]:
        """Persist the user message and build the prompt: ``(turn, system, user)``."""
        from pocketpaw_ee.cloud.chat import message_service
        from pocketpaw_ee.cloud.chat.agent_service import (
            load_history_for_scope,
            resolve_scope_context,
            session_key_for,
        )

        ctx = await resolve_scope_context(
            scope="session",
            scope_id=self.session_id,
            user_id=self.user_id,
            agent_id_hint=None,
            expected_workspace_id=self.workspace_id,
            surface=COMPANION_SURFACE,  # the text chat's pet pin, same resolver
        )
        session_key = session_key_for(ctx)
        history = await load_history_for_scope(ctx)
        user_message_id, (name, persona, memories) = await asyncio.gather(
            message_service.persist_user_message_for_scope(
                kind=ctx.kind.value,
                scope_id=ctx.scope_id,
                user_id=self.user_id,
                workspace_id=self.workspace_id,
                session_key=session_key,
                content=text,
            ),
            self._soul_context(ctx.target_agent_id, text),
        )
        turn = {
            "ctx": ctx,
            "session_key": session_key,
            "history": history,
            "user_message_id": user_message_id,
            "text": text,
        }
        system, user = build_voice_prompt(
            agent_name=name, persona=persona, memories=memories, history=history, text=text
        )
        return turn, system, user

    async def deltas(self, text: str) -> AsyncIterator[str]:
        from pocketpaw_ee.cloud.livekit.llm import stream_text

        # Shielded: a barge-in during the prelude must not lose the user's words.
        prep = asyncio.ensure_future(self._prepare(text))
        prep.add_done_callback(_log_task_error)
        turn, system, user = await asyncio.shield(prep)
        self._turn = turn  # only once this turn is still live; a cut prelude sets nothing
        async for delta in stream_text(
            system, user, max_tokens=_VOICE_MAX_TOKENS, prefer="cloudflare"
        ):
            yield delta

    async def start_card(self, card: str) -> None:
        """Start the real agent run for a card hand-off, in the background."""
        if self._turn:
            _spawn(self._start_card_run(dict(self._turn), card))

    async def finish(self, reply: str, interrupted: bool = False) -> None:
        """Persist what the user heard (marked interrupted when cut off) and feed the soul."""
        turn, self._turn = self._turn, {}
        if not turn or not reply:
            return
        ctx = turn["ctx"]
        from pocketpaw_ee.cloud.chat import message_service

        msg = await message_service.persist_assistant_message_for_scope(
            kind=ctx.kind.value,
            scope_id=ctx.scope_id,
            user_id=self.user_id,
            workspace_id=self.workspace_id,
            session_key=turn["session_key"],
            target_agent_id=ctx.target_agent_id,
            content=reply,
            run_status="interrupted" if interrupted else None,
        )
        await _quietly(_broadcast_reply(ctx, msg, interrupted), "broadcast", str(msg.id))
        if ctx.target_agent_id:
            from pocketpaw.agents.pool import get_agent_pool

            _spawn(get_agent_pool().observe(ctx.target_agent_id, turn["text"], reply))

    async def _start_card_run(self, turn: dict[str, Any], card: str) -> None:
        """The real agent run for a card hand-off; its reply lands in the thread on its own."""
        from pocketpaw_ee.cloud.chat.runs import service as run_service
        from pocketpaw_ee.cloud.chat.runs.domain import RunSpec
        from pocketpaw_ee.cloud.chat.runs.executor import get_executor

        ctx = turn["ctx"]
        run_id = uuid.uuid4().hex
        spec = RunSpec(
            run_id=run_id,
            workspace_id=self.workspace_id,
            context_type="session",
            scope_id=self.session_id,
            session_key=turn["session_key"],
            group=None,
            user_id=self.user_id,
            agent_id=ctx.target_agent_id,
            client_message_id=run_id,
            user_message_id=turn["user_message_id"],
            content=f"{turn['text']}\n\n(From the voice call, build this as a card: {card})",
            history=turn["history"],
            intent=None,
            surface=COMPANION_SURFACE,
        )
        await run_service.create_run(spec)
        await get_executor().submit(spec)
        logger.info("companion: card run %s started for %r", run_id, card)


async def _broadcast_reply(ctx: Any, msg: Any, interrupted: bool) -> None:
    """``message.new`` for a spoken reply: the run path's broadcast, so the thread reloads."""
    from pocketpaw_ee.cloud.chat.runs.run_core import _broadcast_message_new

    await _broadcast_message_new(
        ctx,
        str(msg.id),
        msg.content,
        [],
        msg.createdAt,
        run_status="interrupted" if interrupted else None,
    )


# ---------------------------------------------------------------------------
# Room lifecycle
# ---------------------------------------------------------------------------


async def _emit_state(user_id: str, room: str, state: str) -> None:
    try:
        await emit(CompanionVoiceState(data={"user_id": user_id, "room": room, "state": state}))
    except Exception:
        logger.warning("companion: failed to emit %s for room %s", state, room)


def merge_utterances(utts: list[dict[str, Any]]) -> dict[str, Any]:
    """One turn from queued finals: the latest turn's id and timing, all the text."""
    return dict(utts[-1], text=" ".join(u["text"] for u in utts))


async def _wait_done(turn_id: str) -> dict[str, Any] | None:
    """Wait up to ``_DONE_WAIT_SECONDS`` for the bot to finish speaking ``turn_id``.

    The bot pushes ``1`` when the reply played out, ``{interrupted, heard}`` when cut.
    """
    raw = await blpop_polled(REDIS_ASK_DONE_KEY.format(ask_id=turn_id), _DONE_WAIT_SECONDS)
    try:
        done = json.loads(raw) if raw else None
    except ValueError:
        return None
    return done if isinstance(done, dict) else None


async def _read_heard(turn_id: str) -> str | None:
    from pocketpaw_ee.cloud._core.redis_client import get_redis

    return await get_redis().get(REDIS_HEARD_KEY.format(turn_id=turn_id))


async def _wait_barge(turn_id: str) -> dict[str, Any]:
    """Block until the bot reports the user cut ``turn_id`` off; ``{text, heard}``."""
    while True:
        raw = await blpop_polled(REDIS_BARGE_KEY.format(turn_id=turn_id), _DONE_WAIT_SECONDS)
        if raw is not None:
            return json.loads(raw)


async def _turn_loop(room: str, workspace_id: str, user_id: str, session_id: str) -> None:
    from pocketpaw_ee.cloud._core.redis_client import get_blocking_redis, get_redis

    channel = REDIS_BOT_CMD_CHANNEL.format(group_id=room)
    key = REDIS_UTTERANCE_KEY.format(room=room)

    async def publish(cmd: dict[str, Any]) -> None:
        await get_redis().publish(channel, json.dumps(cmd))

    async def emit_state(state: str) -> None:
        await _emit_state(user_id, room, state)

    brain = _VoiceBrain(workspace_id, user_id, session_id)
    bot_gone = False
    await emit_state("listening")
    try:
        while True:
            popped = await get_blocking_redis().blpop([key], timeout=5)
            if not popped:
                entry = _rooms.get(room)
                if entry is not None and entry[0].returncode is not None:
                    logger.info("companion: bot for room %s exited, ending", room)
                    bot_gone = True
                    break
                continue
            try:
                # Finals that queued up while the last turn ran (STT often splits one
                # utterance in two, and a barge-in's own words land here) are answered
                # together, as the latest turn.
                utts = [json.loads(popped[1])]
                while more := await get_redis().lpop(key):
                    utts.append(json.loads(more))
                utt = merge_utterances(utts)
                await run_turn(
                    utt,
                    agent_deltas=brain.deltas,
                    publish=publish,
                    emit_state=emit_state,
                    wait_done=_wait_done,
                    on_reply=brain.finish,
                    on_card=brain.start_card,
                    wait_barge=_wait_barge,
                    read_heard=_read_heard,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("companion: turn failed in room %s", room)
                await emit_state("listening")
    finally:
        await _emit_state(user_id, room, "idle")
    if bot_gone:
        # Only after ``idle`` went out: ``end_room`` cancels this very task.
        _spawn(end_room(room))


async def _spawn_bot(room: str, bot_token: str, voice: str) -> asyncio.subprocess.Process:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        BOT_MODULE,
        "--room",
        room,
        "--token",
        bot_token,
        "--url",
        livekit_service.LIVEKIT_URL,
        "--voice",
        voice,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    asyncio.create_task(livekit_service._forward_agent_stderr(proc, room))
    return proc


async def end_room(room: str) -> None:
    """Stop the bot, the turn loop and the LiveKit room. Idempotent."""
    entry = _rooms.pop(room, None)
    reserved = _reserved.pop(room, None)
    if entry is not None and reserved is not None:
        # Only the caller that popped the room refunds it, before the slow teardown.
        await _refund_unused(room, *reserved, ended=time.time())
    if entry is not None:
        proc, loop_task = entry
        loop_task.cancel()
        if proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=10)
            except (ProcessLookupError, TimeoutError):
                proc.kill()
    try:
        from livekit.api import LiveKitAPI
        from livekit.protocol.room import DeleteRoomRequest

        async with LiveKitAPI(
            livekit_service.LIVEKIT_URL,
            livekit_service.LIVEKIT_API_KEY,
            livekit_service.LIVEKIT_API_SECRET,
        ) as lk:
            await lk.room.delete_room(DeleteRoomRequest(room=room))
    except Exception as exc:
        logger.debug("companion: delete room %s: %s", room, exc)


def _room_user(room: str) -> str:
    """``companion-{user_id}-{hex}`` -> ``user_id``."""
    return room.removeprefix("companion-").rsplit("-", 1)[0]


async def _refund_unused(room: str, seconds: int, day: str, created: float, ended: float) -> None:
    """Give back the part of the room's reservation it did not use. Never raises.

    Used time runs from the bot's join mark to ``ended``; no mark = nobody joined =
    a full refund. An unreadable mark or a failed refund keeps the whole reservation:
    fail closed, never under-charge.
    """
    if seconds <= 0:
        return
    from pocketpaw_ee.cloud._core.redis_client import get_redis

    try:
        raw = await get_redis().get(REDIS_JOINED_KEY.format(room=room))
        joined = float(raw) if raw else None
    except Exception:
        logger.warning(
            "companion: join time unreadable for %s, keeping it all", room, exc_info=True
        )
        return
    used = 0 if joined is None else min(seconds, max(0, round(ended - max(joined, created))))
    try:
        await metering_service.refund(
            subject_type="user",
            subject_id=_room_user(room),
            meter=VOICE_METER,
            amount=seconds - used,
            day=day,
        )
    except Exception:
        logger.exception("companion: refund failed for %s, keeping %ds charged", room, seconds)
        return
    logger.info("companion: room %s used %ds of %ds reserved", room, used, seconds)


async def voice_budget(workspace_id: str, user_id: str) -> tuple[int | None, int]:
    """``(seconds_per_day, seconds_used)`` today (UTC); ``None`` per day = uncapped."""
    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    ent = await entitlements_service.resolve_entitlements(workspace_id)
    cap = ent.companion_voice_seconds_per_day
    used = await metering_service.used(subject_type="user", subject_id=user_id, meter=VOICE_METER)
    return cap, used


async def _say_goodbye(room: str) -> None:
    """Silence the pet, say ``GOODBYE_LINE`` through the bot's say path, wait for it to play.

    The turn loop is cancelled first so no late reply talks over it. No ``turn_start``
    goes out, so the bot has no live turn and a barge-in cannot cut the goodbye.
    """
    from pocketpaw_ee.cloud._core.redis_client import get_redis

    entry = _rooms.get(room)
    if entry is not None:
        entry[1].cancel()
    ask_id = f"goodbye-{uuid.uuid4().hex[:8]}"
    channel = REDIS_BOT_CMD_CHANNEL.format(group_id=room)
    try:
        for cmd in (
            {"type": "stop"},
            {"type": "say", "ask_id": ask_id, "text": GOODBYE_LINE},
            {"type": "say_end", "ask_id": ask_id},
        ):
            await get_redis().publish(channel, json.dumps(cmd))
        await blpop_polled(REDIS_ASK_DONE_KEY.format(ask_id=ask_id), _GOODBYE_LEAD_SECONDS)
    except Exception:
        logger.warning("companion: goodbye failed in room %s", room, exc_info=True)


async def _end_at(room: str, deadline: datetime, goodbye: bool = False) -> None:
    """The minute watchdog: same shape as ``service._force_end_at_budget``.

    ``goodbye`` (the voice budget is the limit): wake ``_GOODBYE_LEAD_SECONDS`` early,
    say goodbye, then end, so the session stays inside the budget.
    """
    lead = _GOODBYE_LEAD_SECONDS if goodbye else 0
    await asyncio.sleep(max(0.0, (deadline - datetime.now(UTC)).total_seconds() - lead))
    if room not in _rooms:
        return
    if goodbye:
        logger.info("companion: room %s is out of voice time", room)
        await _say_goodbye(room)
    else:
        logger.info("companion: room %s reached its time limit", room)
    await end_room(room)


async def _pet_and_voice(workspace_id: str, user_id: str) -> tuple[str | None, str]:
    """``(pet agent id, its Aura-2 voice)``; ``(None, default voice)`` before onboarding."""
    from pocketpaw_ee.cloud.companion.service import companion_agent, voice_of
    from pocketpaw_ee.cloud.livekit.agent import DEFAULT_TTS_MODEL

    pet = await companion_agent(workspace_id, user_id)
    return (pet.id, voice_of(pet)) if pet is not None else (None, DEFAULT_TTS_MODEL)


async def _check_session(workspace_id: str, user_id: str, session_id: str) -> None:
    """The text chat's own resolver: a foreign or deleted session fails before any spend."""
    from pocketpaw_ee.cloud.chat.agent_service import resolve_scope_context

    await resolve_scope_context(
        scope="session",
        scope_id=session_id,
        user_id=user_id,
        agent_id_hint=None,
        expected_workspace_id=workspace_id,
        surface=COMPANION_SURFACE,
    )


async def _new_session(workspace_id: str, user_id: str, pet_id: str | None) -> str:
    from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind
    from pocketpaw_ee.cloud.chat.agent_service import _get_default_workspace_agent_id
    from pocketpaw_ee.cloud.sessions import service as sessions_service
    from pocketpaw_ee.cloud.sessions.dto import CreateSessionRequest

    agent_id = pet_id or await _get_default_workspace_agent_id(workspace_id)
    if not agent_id:
        raise CloudError(400, "companion.no_agent", "This workspace has no default agent")
    session = await sessions_service.create(
        RequestContext(
            user_id=user_id,
            workspace_id=workspace_id,
            request_id=uuid.uuid4().hex,
            scope=ScopeKind.SESSION,
            started_at=datetime.now(UTC),
        ),
        workspace_id,
        CreateSessionRequest(title="Voice chat", agent_id=agent_id),
    )
    return session.id  # the session scope resolves by Mongo _id


def _owns(user_id: str, room: str) -> bool:
    return room.startswith(f"companion-{user_id}-")


async def create_companion_room(
    workspace_id: str, user_id: str, session_id: str | None = None
) -> dict[str, Any]:
    livekit_service._ensure_configured()
    # One live room per user: a new one replaces the last (this process's registry).
    # It ends (and refunds) first, so its unused time is free again below.
    for old in [r for r in _rooms if _owns(user_id, r)]:
        await end_room(old)
    cap, used = await voice_budget(workspace_id, user_id)
    remaining = _max_seconds() if cap is None else cap - used
    if remaining < MIN_SESSION_SECONDS:
        raise _voice_limit()
    seconds = min(_max_seconds(), remaining)
    budget_bound = seconds < _max_seconds()
    # The atomic reserve is the real gate: a parallel create (any worker) that read the
    # same ``used`` loses here. Uncapped plans count nothing and reserve 0.
    day = metering_service.today()
    if not await metering_service.try_spend(
        subject_type="user", subject_id=user_id, meter=VOICE_METER, amount=seconds, cap=cap, day=day
    ):
        raise _voice_limit()
    reserved = 0 if cap is None else seconds
    try:
        return await _open_room(
            workspace_id, user_id, session_id, seconds, budget_bound, reserved, day
        )
    except BaseException:
        if reserved:  # nothing was opened: hand the whole reservation back
            await metering_service.refund(
                subject_type="user", subject_id=user_id, meter=VOICE_METER, amount=reserved, day=day
            )
        raise


async def _open_room(
    workspace_id: str,
    user_id: str,
    session_id: str | None,
    seconds: int,
    budget_bound: bool,
    reserved: int,
    day: str,
) -> dict[str, Any]:
    expires_at = datetime.now(UTC) + timedelta(seconds=seconds)
    pet_id, voice = await _pet_and_voice(workspace_id, user_id)
    if session_id:
        await _check_session(workspace_id, user_id, session_id)
    else:
        session_id = await _new_session(workspace_id, user_id, pet_id)

    room = f"companion-{user_id}-{uuid.uuid4().hex[:8]}"
    from livekit.api import LiveKitAPI
    from livekit.protocol.room import CreateRoomRequest

    async with LiveKitAPI(
        livekit_service.LIVEKIT_URL,
        livekit_service.LIVEKIT_API_KEY,
        livekit_service.LIVEKIT_API_SECRET,
    ) as lk:
        await lk.room.create_room(
            CreateRoomRequest(name=room, empty_timeout=60, max_participants=2)
        )
    token = await livekit_service._generate_token(
        room,
        user_id,
        ttl_seconds=seconds,
        publish_sources=["microphone"],
        can_publish_data=False,
    )
    bot_token = await livekit_service._generate_token(
        room,
        "call-bot",
        ttl_seconds=seconds + 60,
        publish_sources=["microphone"],
        can_publish_data=False,
    )
    proc = await _spawn_bot(room, bot_token, voice)
    loop_task = asyncio.create_task(_turn_loop(room, workspace_id, user_id, session_id))
    _rooms[room] = (proc, loop_task)
    _reserved[room] = (reserved, day, time.time())
    _spawn(_end_at(room, expires_at, goodbye=budget_bound))
    return {
        "room": room,
        "token": token,
        "url": livekit_service.LIVEKIT_URL,
        "expires_at": expires_at,
        "session_id": session_id,
    }


@router.post("/rooms", response_model=CompanionRoomResponse)
async def post_companion_room(
    body: CompanionRoomRequest,
    user=Depends(current_user),
    workspace_id: str = Depends(current_workspace_id),
) -> dict[str, Any]:
    if not enabled():
        raise CloudError(404, "companion.disabled", "Companion voice is not enabled")
    from pocketpaw_ee.cloud.license import require_license

    await require_license()
    return await create_companion_room(workspace_id, str(user.id), body.session_id)


@router.get("/budget", response_model=CompanionVoiceBudget)
async def get_companion_voice_budget(
    user=Depends(current_user),
    workspace_id: str = Depends(current_workspace_id),
) -> dict[str, Any]:
    """The caller's own voice allowance today. Works with the flag off."""
    cap, used = await voice_budget(workspace_id, str(user.id))
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return {
        "seconds_per_day": cap,
        "seconds_used": used,
        # Under the minimum a room is refused, so report 0 and the UI disables Talk.
        "seconds_left": None if cap is None else _usable(cap - used),
        "resets_at": midnight + timedelta(days=1),
    }


@router.post("/rooms/{room}/end")
async def post_end_companion_room(room: str, user=Depends(current_user)) -> dict[str, Any]:
    """End the caller's own voice room. Works with the flag off, so cleanup never sticks."""
    if not _owns(str(user.id), room):
        raise CloudError(404, "companion.room_not_found", "No such voice room")
    await end_room(room)
    return {"room": room, "ended": True}
