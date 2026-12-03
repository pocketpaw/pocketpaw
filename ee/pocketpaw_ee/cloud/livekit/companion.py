"""Companion voice (spike): a 1:1 LiveKit room where the user talks to their own agent.

``POST /api/v1/companion/voice/rooms`` -> ``{room, token, expires_at}``. Dark unless
``COMPANION_VOICE`` is truthy (read per request; off answers 404). The route
creates a ``companion-<user>-<rand>`` room, mints the user's token through
``service._generate_token``, spawns ``agent_companion`` (the voice bot), and starts
one turn loop in THIS process, because the agent run needs Mongo and the realtime
bus, which the bot subprocess does not have.

The turn loop BLPOPs the bot's final transcripts from
``livekit:companion:utt:{room}`` and hands each to ``run_turn``: a real agent turn
through the chat run path (``run_service.create_run`` + ``get_executor().submit``,
then tailing the run's stream transport for ``chunk`` frames), regrouped by
``split_sentences`` and published as ``say`` commands, then ``say_end`` carrying
``agent_first_token_ms``. It emits ``companion.voice_state`` (``listening`` /
``thinking`` / ``talking`` / ``idle``) to the user. The plan's daily call-time cap
applies (Free = no calls) and a watchdog, like ``service._force_end_at_budget``,
ends the room at ``expires_at`` (remaining budget, capped by
``COMPANION_VOICE_MAX_SECONDS``, default 900).

Run-start fast-rejects (billing, daily turns) are not repeated here: the executor
enforces them and ends the run with an error frame, which ends the turn quietly.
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

from pocketpaw_ee.cloud._core.errors import CallLimitError, CloudError
from pocketpaw_ee.cloud._core.realtime.emit import emit
from pocketpaw_ee.cloud._core.realtime.events import CompanionVoiceState
from pocketpaw_ee.cloud.livekit import service as livekit_service
from pocketpaw_ee.cloud.livekit.agent import REDIS_ASK_DONE_KEY, REDIS_BOT_CMD_CHANNEL
from pocketpaw_ee.cloud.livekit.agent_companion import REDIS_UTTERANCE_KEY
from pocketpaw_ee.cloud.livekit.llm import split_sentences
from pocketpaw_ee.cloud.shared.deps import current_user, current_workspace_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/companion/voice", tags=["Companion voice"])

BOT_MODULE = "pocketpaw_ee.cloud.livekit.agent_companion"
_DONE_WAIT_SECONDS = 60
_TURN_TIMEOUT_SECONDS = 120

# room -> (bot process, turn loop task); in-memory like the call bot's registry.
_rooms: dict[str, tuple[Any, asyncio.Task]] = {}


def enabled() -> bool:
    return os.environ.get("COMPANION_VOICE", "").strip().lower() in {"1", "true", "yes", "on"}


def _max_seconds() -> int:
    try:
        return max(60, int(os.environ.get("COMPANION_VOICE_MAX_SECONDS", "900")))
    except ValueError:
        return 900


class CompanionRoomRequest(BaseModel):
    session_id: str | None = None  # continue an existing chat session; else a new one


class CompanionRoomResponse(BaseModel):
    room: str
    token: str
    url: str
    expires_at: datetime


# ---------------------------------------------------------------------------
# Turn handling (pure; the I/O is injected so it can be tested without services)
# ---------------------------------------------------------------------------

Deltas = Callable[[str], AsyncIterator[str]]
Publish = Callable[[dict[str, Any]], Awaitable[None]]
EmitState = Callable[[str], Awaitable[None]]
WaitDone = Callable[[str], Awaitable[None]]


async def run_turn(
    utt: dict[str, Any],
    *,
    agent_deltas: Deltas,
    publish: Publish,
    emit_state: EmitState,
    wait_done: WaitDone,
) -> dict[str, Any]:
    """Answer one final transcript out loud; returns the API-side turn metrics."""
    turn_id, t_final = utt["turn_id"], float(utt["t_final"])
    await emit_state("thinking")
    first_token_ms: int | None = None

    async def timed() -> AsyncIterator[str]:
        nonlocal first_token_ms
        async for delta in agent_deltas(utt["text"]):
            if first_token_ms is None and delta.strip():
                first_token_ms = round((time.time() - t_final) * 1000)
            yield delta

    sentences = 0
    try:
        async for sentence in split_sentences(timed()):
            if sentences == 0:
                await emit_state("talking")
            sentences += 1
            await publish({"type": "say", "ask_id": turn_id, "text": sentence})
    finally:
        await publish(
            {"type": "say_end", "ask_id": turn_id, "agent_first_token_ms": first_token_ms}
        )
    if sentences:
        await wait_done(turn_id)
    await emit_state("listening")
    metrics = {"turn_id": turn_id, "agent_first_token_ms": first_token_ms, "sentences": sentences}
    logger.info("companion.turn %s", json.dumps(metrics))
    return metrics


async def agent_reply_deltas(
    workspace_id: str, user_id: str, session_id: str, text: str
) -> AsyncIterator[str]:
    """Run one real agent turn in ``session_id`` and yield its text deltas.

    Same steps as ``agent_router.post_agent_chat`` for a ``session`` scope: resolve
    the scope, persist the user message, create + submit the run, tail its stream.
    """
    from pocketpaw_ee.cloud.chat import message_service
    from pocketpaw_ee.cloud.chat.agent_service import (
        load_history_for_scope,
        resolve_scope_context,
        session_key_for,
    )
    from pocketpaw_ee.cloud.chat.runs import service as run_service
    from pocketpaw_ee.cloud.chat.runs.domain import RunSpec
    from pocketpaw_ee.cloud.chat.runs.executor import get_executor
    from pocketpaw_ee.cloud.chat.runs.transport import get_stream_transport

    ctx = await resolve_scope_context(
        scope="session",
        scope_id=session_id,
        user_id=user_id,
        agent_id_hint=None,
        expected_workspace_id=workspace_id,
    )
    history = await load_history_for_scope(ctx)
    session_key = session_key_for(ctx)
    user_message_id = await message_service.persist_user_message_for_scope(
        kind=ctx.kind.value,
        scope_id=ctx.scope_id,
        user_id=user_id,
        workspace_id=workspace_id,
        session_key=session_key,
        content=text,
    )
    run_id = uuid.uuid4().hex
    spec = RunSpec(
        run_id=run_id,
        workspace_id=workspace_id,
        context_type="session",
        scope_id=session_id,
        session_key=session_key,
        group=None,
        user_id=user_id,
        agent_id=ctx.target_agent_id,
        client_message_id=run_id,
        user_message_id=user_message_id,
        content=text,
        history=history,
        intent=None,
    )
    await run_service.create_run(spec)
    await get_executor().submit(spec)
    transport = get_stream_transport()
    cursor = "0"
    deadline = time.monotonic() + _TURN_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        async for ev in transport.read_events(run_id, after=cursor, block_ms=2000):
            cursor = ev.entry_id
            if ev.event == "chunk":
                content = ev.data.get("content")
                if isinstance(content, str) and content:
                    yield content
            if ev.is_terminal:
                return
    await transport.request_cancel(run_id)


# ---------------------------------------------------------------------------
# Room lifecycle
# ---------------------------------------------------------------------------


async def _emit_state(user_id: str, room: str, state: str) -> None:
    try:
        await emit(CompanionVoiceState(data={"user_id": user_id, "room": room, "state": state}))
    except Exception:
        logger.warning("companion: failed to emit %s for room %s", state, room)


async def _turn_loop(room: str, workspace_id: str, user_id: str, session_id: str) -> None:
    from pocketpaw_ee.cloud._core.redis_client import get_blocking_redis, get_redis

    channel = REDIS_BOT_CMD_CHANNEL.format(group_id=room)
    key = REDIS_UTTERANCE_KEY.format(room=room)

    async def publish(cmd: dict[str, Any]) -> None:
        await get_redis().publish(channel, json.dumps(cmd))

    async def wait_done(turn_id: str) -> None:
        await get_blocking_redis().blpop(
            [REDIS_ASK_DONE_KEY.format(ask_id=turn_id)], timeout=_DONE_WAIT_SECONDS
        )

    async def emit_state(state: str) -> None:
        await _emit_state(user_id, room, state)

    await emit_state("listening")
    try:
        while True:
            popped = await get_blocking_redis().blpop([key], timeout=5)
            if not popped:
                continue
            try:
                utt = json.loads(popped[1])
                await run_turn(
                    utt,
                    agent_deltas=lambda text: agent_reply_deltas(
                        workspace_id, user_id, session_id, text
                    ),
                    publish=publish,
                    emit_state=emit_state,
                    wait_done=wait_done,
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("companion: turn failed in room %s", room)
                await emit_state("listening")
    finally:
        await _emit_state(user_id, room, "idle")


async def _spawn_bot(room: str, bot_token: str) -> asyncio.subprocess.Process:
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
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    asyncio.create_task(livekit_service._forward_agent_stderr(proc, room))
    return proc


async def end_room(room: str) -> None:
    """Stop the bot, the turn loop and the LiveKit room. Idempotent."""
    entry = _rooms.pop(room, None)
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


async def _end_at(room: str, deadline: datetime) -> None:
    """The minute watchdog: same shape as ``service._force_end_at_budget``."""
    await asyncio.sleep(max(0.0, (deadline - datetime.now(UTC)).total_seconds()))
    if room in _rooms:
        logger.info("companion: room %s reached its time limit", room)
        await end_room(room)


async def _new_session(workspace_id: str, user_id: str) -> str:
    from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind
    from pocketpaw_ee.cloud.chat.agent_service import _get_default_workspace_agent_id
    from pocketpaw_ee.cloud.sessions import service as sessions_service
    from pocketpaw_ee.cloud.sessions.dto import CreateSessionRequest

    agent_id = await _get_default_workspace_agent_id(workspace_id)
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


async def create_companion_room(
    workspace_id: str, user_id: str, session_id: str | None = None
) -> dict[str, Any]:
    livekit_service._ensure_configured()
    cap, remaining = await livekit_service._call_budget_remaining(workspace_id)
    if cap is not None and remaining <= 0:
        raise CallLimitError(cap)
    seconds = _max_seconds() if cap is None else min(_max_seconds(), remaining)
    expires_at = datetime.now(UTC) + timedelta(seconds=seconds)
    session_id = session_id or await _new_session(workspace_id, user_id)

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
    proc = await _spawn_bot(room, bot_token)
    loop_task = asyncio.create_task(_turn_loop(room, workspace_id, user_id, session_id))
    _rooms[room] = (proc, loop_task)
    asyncio.create_task(_end_at(room, expires_at))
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
