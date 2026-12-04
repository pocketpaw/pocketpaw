# tests/cloud/companion/test_companion_voice_budget.py — the companion voice minute cap.
#
# Pins, on the real ``DailyUsage`` meter (mongomock) and a fakeredis join mark:
# a room reserves its session atomically (K parallel creates against a budget
# for one room open exactly one); a room is refused at zero and under
# ``MIN_SESSION_SECONDS``; the expiry is capped at what is left; the watchdog
# says the goodbye and then ends the room; two users have separate meters; every
# end path refunds the unused part exactly once (all of it with no join, none on
# an unreadable mark or a failed refund); the bot marks the join once; and
# ``GET /companion/voice/budget`` reports the right numbers.
# The bot subprocess is never spawned (``_spawn_bot`` is mocked throughout).
from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis
import pytest
from pocketpaw_ee.cloud._core.errors import CloudError
from pocketpaw_ee.cloud.billing import plans
from pocketpaw_ee.cloud.livekit import companion
from pocketpaw_ee.cloud.livekit.agent_companion import REDIS_JOINED_KEY, CompanionVoiceAgent
from pocketpaw_ee.cloud.metering import service as metering

pytestmark = pytest.mark.usefixtures("mongo_db")

U1 = "a" * 24
U2 = "b" * 24


@pytest.fixture
def redis(monkeypatch):
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr("pocketpaw_ee.cloud._core.redis_client.get_redis", lambda: fake)
    return fake


@pytest.fixture
def cap(monkeypatch):
    """The plan's allowance, without a Workspace row: ``cap.value = n``."""
    holder = SimpleNamespace(value=600)

    async def resolve(_workspace_id):
        return SimpleNamespace(companion_voice_seconds_per_day=holder.value)

    from pocketpaw_ee.cloud.entitlements import service as ent

    monkeypatch.setattr(ent, "resolve_entitlements", resolve)
    return holder


@pytest.fixture(autouse=True)
def _clean_rooms():
    yield
    for room in [r for r in companion._rooms if r.startswith("companion-")]:
        companion._rooms.pop(room, None)
    companion._reserved.clear()


async def _used(user: str) -> int:
    return await metering.used(subject_type="user", subject_id=user, meter=companion.VOICE_METER)


async def _charge(user: str, seconds: int) -> None:
    await metering.charge(
        subject_type="user", subject_id=user, meter=companion.VOICE_METER, amount=seconds
    )


def _livekit():
    lk = MagicMock()
    lk.__aenter__ = AsyncMock(return_value=lk)
    lk.__aexit__ = AsyncMock(return_value=False)
    lk.room.create_room = AsyncMock()
    return lk


def _create_patches(end_at=None):
    return (
        patch.object(companion.livekit_service, "_ensure_configured"),
        patch.object(
            companion.livekit_service, "_generate_token", new=AsyncMock(return_value="jwt")
        ),
        patch.object(companion, "_pet_and_voice", new=AsyncMock(return_value=(None, "v"))),
        patch.object(companion, "_new_session", new=AsyncMock(return_value="s")),
        patch("livekit.api.LiveKitAPI", return_value=_livekit()),
        patch.object(
            companion, "_spawn_bot", new=AsyncMock(return_value=SimpleNamespace(returncode=0))
        ),
        patch.object(companion, "_turn_loop", new=AsyncMock()),
        patch.object(companion, "_end_at", new=end_at or AsyncMock()),
    )


async def _create(user: str, end_at=None) -> dict:
    p = _create_patches(end_at)
    with p[0], p[1], p[2], p[3], p[4], p[5] as spawn, p[6], p[7]:
        out = await companion.create_companion_room("ws1", user)
    assert spawn.await_count == 1
    return out


# ---------------------------------------------------------------------------
# Plans
# ---------------------------------------------------------------------------


def test_free_allowance_is_a_setting_with_a_10_minute_placeholder(monkeypatch):
    monkeypatch.delenv("POCKETPAW_COMPANION_VOICE_FREE_SECONDS", raising=False)
    assert plans.get_plan("free").companion_voice_seconds_per_day == 600
    monkeypatch.setenv("POCKETPAW_COMPANION_VOICE_FREE_SECONDS", "300")
    assert plans.get_plan("free").companion_voice_seconds_per_day == 300
    monkeypatch.setenv("POCKETPAW_COMPANION_VOICE_FREE_SECONDS", "ten minutes")
    assert plans.get_plan("free").companion_voice_seconds_per_day == 600
    assert plans.get_plan("enterprise").companion_voice_seconds_per_day is None
    assert plans.get_plan("pro").companion_voice_seconds_per_day > 600


# ---------------------------------------------------------------------------
# Room creation
# ---------------------------------------------------------------------------


async def test_room_is_refused_at_zero_and_spawns_nothing(cap, redis):
    await _charge(U1, 600)
    p = _create_patches()
    with p[0], p[1], p[2], p[3], p[4], p[5] as spawn, p[6], p[7]:
        with pytest.raises(CloudError) as exc:
            await companion.create_companion_room("ws1", U1)
    assert exc.value.status_code == 402
    assert exc.value.code == "billing.voice_limit"
    assert "call" not in str(exc.value.message).lower()
    spawn.assert_not_awaited()


async def test_a_free_plan_with_minutes_can_talk_despite_no_call_minutes(cap, redis):
    """The workspace call budget (Free = 0) no longer gates the pet room."""
    with patch.object(
        companion.livekit_service, "_call_budget_remaining", new=AsyncMock(return_value=(0, 0))
    ):
        out = await _create(U1)
    assert out["room"] in companion._rooms


async def test_expiry_is_capped_at_what_is_left_and_the_watchdog_says_goodbye(cap, redis):
    await _charge(U1, 500)  # 100 s left of 600
    end_at = AsyncMock()
    out = await _create(U1, end_at)
    left = (out["expires_at"] - datetime.now(UTC)).total_seconds()
    assert 95 < left <= 100
    assert await _used(U1) == 600  # the 100 s are reserved up front
    end_at.assert_called_once()
    assert end_at.call_args.kwargs == {"goodbye": True}


async def test_a_session_under_the_max_cap_needs_no_goodbye(cap, redis):
    cap.value = None  # uncapped: the 900 s session cap is the limit
    end_at = AsyncMock()
    out = await _create(U1, end_at)
    left = (out["expires_at"] - datetime.now(UTC)).total_seconds()
    assert 890 < left <= 900
    assert end_at.call_args.kwargs == {"goodbye": False}


async def test_two_users_have_separate_meters(cap, redis):
    await _charge(U1, 600)
    with pytest.raises(CloudError):
        await _create(U1)
    out = await _create(U2)  # U1's spend does not touch U2
    assert out["room"].startswith(f"companion-{U2}-")
    assert await companion.voice_budget("ws1", U1) == (600, 600)
    assert await companion.voice_budget("ws1", U2) == (600, 600)  # U2's own reservation


# ---------------------------------------------------------------------------
# Watchdog
# ---------------------------------------------------------------------------


async def test_watchdog_says_goodbye_then_ends_the_room(redis):
    room = f"companion-{U1}-wd"
    loop_task = asyncio.ensure_future(asyncio.sleep(60))
    companion._rooms[room] = (SimpleNamespace(returncode=0), loop_task)
    order: list[str] = []
    published: list[dict] = []

    async def publish(_channel, raw):
        published.append(json.loads(raw))
        order.append(json.loads(raw)["type"])

    async def done(_key, _timeout):
        order.append("played")
        return "1"

    async def end(r):
        order.append("end")
        companion._rooms.pop(r, None)

    redis.publish = publish
    with (
        patch.object(companion, "blpop_polled", new=done),
        patch.object(companion, "end_room", new=end),
    ):
        deadline = datetime.now(UTC) + timedelta(seconds=companion._GOODBYE_LEAD_SECONDS)
        await asyncio.wait_for(companion._end_at(room, deadline, goodbye=True), 3)
    assert order == ["stop", "say", "say_end", "played", "end"]
    assert published[1]["text"] == companion.GOODBYE_LINE
    assert published[1]["ask_id"] == published[2]["ask_id"]
    assert not any(c["type"] == "turn_start" for c in published)  # nothing can barge it
    await asyncio.sleep(0)
    assert loop_task.cancelled()  # no late reply talks over the goodbye


async def test_watchdog_still_ends_the_room_when_the_goodbye_fails(redis):
    room = f"companion-{U1}-wd2"
    companion._rooms[room] = (SimpleNamespace(returncode=0), MagicMock())
    end = AsyncMock(side_effect=lambda r: companion._rooms.pop(r, None))
    redis.publish = AsyncMock(side_effect=ConnectionError("redis down"))
    with patch.object(companion, "end_room", new=end):
        await asyncio.wait_for(companion._end_at(room, datetime.now(UTC), goodbye=True), 3)
    end.assert_awaited_once_with(room)


async def test_watchdog_does_nothing_for_an_already_ended_room(redis):
    with patch.object(companion, "end_room", new=AsyncMock()) as end:
        await companion._end_at(f"companion-{U1}-gone", datetime.now(UTC), goodbye=True)
    end.assert_not_awaited()


# ---------------------------------------------------------------------------
# Exactly-once charging across the end paths
# ---------------------------------------------------------------------------


RESERVED = 100


async def _register(redis, room: str, joined_ago: float | None, created_ago: float = 40):
    """A live room holding a 100 s reservation, as ``create_companion_room`` leaves it."""
    now = time.time()
    loop = asyncio.ensure_future(asyncio.sleep(60))
    companion._rooms[room] = (SimpleNamespace(returncode=0), loop)
    companion._reserved[room] = (RESERVED, metering.today(), now - created_ago)
    await _charge(companion._room_user(room), RESERVED)
    if joined_ago is not None:
        await redis.set(REDIS_JOINED_KEY.format(room=room), str(now - joined_ago))


async def _end_by_user(room):
    await companion.post_end_companion_room(room, user=SimpleNamespace(id=U1))


async def _end_by_watchdog(room):
    await companion._end_at(room, datetime.now(UTC))


async def _end_by_bot_exit(room):
    proc, _ = companion._rooms[room]
    blocking = SimpleNamespace(blpop=AsyncMock(return_value=None))
    with (
        patch("pocketpaw_ee.cloud._core.redis_client.get_blocking_redis", return_value=blocking),
        patch.object(companion, "emit", new=AsyncMock()),
    ):
        task = asyncio.ensure_future(companion._turn_loop(room, "ws1", U1, "s"))
        companion._rooms[room] = (proc, task)
        await asyncio.wait_for(task, 3)
        await asyncio.sleep(0)
        await asyncio.gather(*list(companion._background))  # the spawned end_room


async def _end_by_new_room(room):
    await _create(U1)


@pytest.mark.parametrize(
    "end_path", [_end_by_user, _end_by_watchdog, _end_by_bot_exit, _end_by_new_room]
)
async def test_each_end_path_refunds_the_unused_part_once(cap, redis, end_path):
    if end_path is _end_by_new_room:
        cap.value = None  # the replacing room reserves nothing, so only the old refund shows
    room = f"companion-{U1}-once"
    await _register(redis, room, joined_ago=30)
    with patch("livekit.api.LiveKitAPI", side_effect=RuntimeError("no livekit here")):
        await end_path(room)
        assert room not in companion._rooms
        await companion.end_room(room)  # a second end (a race, a retry) is a no-op
        await companion.end_room(room)
    assert 29 <= await _used(U1) <= 31  # 30 s used of 100 reserved


async def test_early_end_with_no_join_refunds_everything(cap, redis):
    room = f"companion-{U1}-nojoin"
    await _register(redis, room, joined_ago=None)  # the bot's join timeout fired
    with patch("livekit.api.LiveKitAPI", side_effect=RuntimeError("no livekit here")):
        await companion.end_room(room)
    assert await _used(U1) == 0


async def test_use_past_the_reservation_never_charges_more(cap, redis):
    room = f"companion-{U1}-long"
    await _register(redis, room, joined_ago=500, created_ago=600)
    with patch("livekit.api.LiveKitAPI", side_effect=RuntimeError("no livekit here")):
        await companion.end_room(room)
    assert await _used(U1) == RESERVED


async def test_an_unreadable_join_mark_keeps_the_reservation(cap, redis):
    room = f"companion-{U1}-redisdown"
    await _register(redis, room, joined_ago=None)
    redis.get = AsyncMock(side_effect=ConnectionError("redis down"))
    with patch("livekit.api.LiveKitAPI", side_effect=RuntimeError("no livekit here")):
        await companion.end_room(room)
    assert await _used(U1) == RESERVED


async def test_a_failed_refund_keeps_the_charge(cap, redis):
    room = f"companion-{U1}-refundfail"
    await _register(redis, room, joined_ago=None)
    with (
        patch.object(metering, "refund", new=AsyncMock(side_effect=RuntimeError("mongo down"))),
        patch("livekit.api.LiveKitAPI", side_effect=RuntimeError("no livekit here")),
    ):
        await companion.end_room(room)  # never raises
    assert room not in companion._rooms
    assert await _used(U1) == RESERVED


async def test_a_lost_room_keeps_its_reservation(cap, redis):
    """A restart drops the registry: the reservation stays charged, never free time."""
    await _create(U1)
    companion._rooms.clear()
    companion._reserved.clear()
    assert await _used(U1) == 600


async def test_refunds_go_to_the_rooms_owner_only(cap, redis):
    room = f"companion-{U2}-own"
    await _register(redis, room, joined_ago=20)
    with patch("livekit.api.LiveKitAPI", side_effect=RuntimeError("no livekit here")):
        await companion.end_room(room)
    assert await _used(U1) == 0
    assert 19 <= await _used(U2) <= 21


async def _parallel_creates(k: int) -> list:
    p = _create_patches()
    with p[0], p[1], p[2], p[3], p[4], p[5], p[6], p[7]:
        return await asyncio.gather(
            *(companion.create_companion_room("ws1", U1) for _ in range(k)),
            return_exceptions=True,
        )


async def test_parallel_creates_on_separate_workers_open_exactly_one(cap, redis):
    """Each worker's sweep sees no room of the other's: only the reserve can stop them."""
    cap.value = 300
    with patch.object(companion, "_owns", return_value=False):
        results = await _parallel_creates(5)
    opened = [r for r in results if isinstance(r, dict)]
    refused = [r for r in results if isinstance(r, CloudError)]
    assert len(opened) == 1 and len(refused) == 4, results
    assert all(r.code == "billing.voice_limit" for r in refused)
    assert await _used(U1) == 300


async def test_parallel_creates_in_one_process_leave_one_live_room(cap, redis):
    """Here a later create may replace an earlier room (refunding it); never two, never over."""
    cap.value = 300
    results = await _parallel_creates(5)
    assert all(isinstance(r, (dict, CloudError)) for r in results), results
    assert len([r for r in companion._rooms if companion._owns(U1, r)]) == 1
    assert await _used(U1) == 300


async def test_under_the_minimum_left_is_refused(cap, redis):
    await _charge(U1, 600 - companion.MIN_SESSION_SECONDS + 1)
    with pytest.raises(CloudError) as exc:
        await _create(U1)
    assert exc.value.code == "billing.voice_limit"


async def test_a_failed_open_hands_the_reservation_back(cap, redis):
    p = _create_patches()
    with (
        p[0],
        p[1],
        p[2],
        p[3],
        p[4],
        p[6],
        p[7],
        patch.object(companion, "_spawn_bot", new=AsyncMock(side_effect=RuntimeError("boom"))),
    ):
        with pytest.raises(RuntimeError):
            await companion.create_companion_room("ws1", U1)
    assert await _used(U1) == 0


async def test_a_failed_join_mark_is_retried_and_the_session_is_charged(cap, redis):
    """A Redis blip at join must not make the session free: the bot retries the SET."""
    room = f"companion-{U1}-retry"
    bot = CompanionVoiceAgent(room, "tok")
    real_set = redis.set
    calls = {"n": 0}

    async def flaky_set(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("redis blip")
        return await real_set(*args, **kwargs)

    redis.set = flaky_set
    bot._get_redis = AsyncMock(return_value=redis)
    bot._running = True
    bot._rtc_room = SimpleNamespace(remote_participants={"human": object()})
    bot._disconnect_rtc = AsyncMock()
    task = asyncio.ensure_future(bot._monitor_room())  # ticks every 1 s
    for _ in range(300):
        await asyncio.sleep(0.01)
        if calls["n"] >= 2:
            break
    await asyncio.sleep(0.05)
    bot._running = False
    await asyncio.wait_for(task, 3)
    assert calls["n"] == 2  # failed once, retried once, then stopped
    mark = await redis.get(REDIS_JOINED_KEY.format(room=room))
    assert mark is not None

    # The API sees the mark and keeps the used part charged (not a free session).
    redis.set = real_set
    now = time.time()
    companion._rooms[room] = (
        SimpleNamespace(returncode=0),
        asyncio.ensure_future(asyncio.sleep(60)),
    )
    companion._reserved[room] = (RESERVED, metering.today(), now - 40)
    await _charge(U1, RESERVED)
    await redis.set(REDIS_JOINED_KEY.format(room=room), str(now - 30))  # as if joined 30 s ago
    with patch("livekit.api.LiveKitAPI", side_effect=RuntimeError("no livekit here")):
        await companion.end_room(room)
    assert 29 <= await _used(U1) <= 31


async def test_a_malformed_join_mark_keeps_the_charge_and_still_tears_down(cap, redis):
    room = f"companion-{U1}-badmark"
    await _register(redis, room, joined_ago=None)
    await redis.set(REDIS_JOINED_KEY.format(room=room), "not-a-time")
    with patch("livekit.api.LiveKitAPI", side_effect=RuntimeError("no livekit here")):
        await companion.end_room(room)
    assert room not in companion._rooms
    assert await _used(U1) == RESERVED


async def test_bot_marks_the_first_join_once(redis):
    bot = CompanionVoiceAgent(f"companion-{U1}-mark", "tok")
    bot._get_redis = AsyncMock(return_value=redis)
    bot._running = True
    bot._rtc_room = SimpleNamespace(remote_participants={"human": object()})
    bot._disconnect_rtc = AsyncMock()
    task = asyncio.ensure_future(bot._monitor_room())
    await asyncio.sleep(0.05)
    first = await redis.get(REDIS_JOINED_KEY.format(room=bot.room_name))
    bot._running = False
    await asyncio.wait_for(task, 3)
    assert first is not None and abs(float(first) - time.time()) < 5
    await bot._record_joined()  # SET NX: a rejoin never moves the mark
    assert await redis.get(REDIS_JOINED_KEY.format(room=bot.room_name)) == first


# ---------------------------------------------------------------------------
# GET /companion/voice/budget
# ---------------------------------------------------------------------------


async def test_budget_reports_used_left_and_the_next_utc_midnight(cap, redis):
    await _charge(U1, 120)
    await _charge(U2, 999)  # another user's spend never shows
    out = await companion.get_companion_voice_budget(
        user=SimpleNamespace(id=U1), workspace_id="ws1"
    )
    assert (out["seconds_per_day"], out["seconds_used"], out["seconds_left"]) == (600, 120, 480)
    midnight = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    assert out["resets_at"] == midnight + timedelta(days=1)


async def test_budget_left_never_goes_negative(cap, redis):
    await _charge(U1, 700)  # a goodbye can run a few seconds past the cap
    out = await companion.get_companion_voice_budget(
        user=SimpleNamespace(id=U1), workspace_id="ws1"
    )
    assert out["seconds_left"] == 0


async def test_budget_uncapped_plan_has_no_limit(cap, redis):
    cap.value = None
    out = await companion.get_companion_voice_budget(
        user=SimpleNamespace(id=U1), workspace_id="ws1"
    )
    assert out["seconds_per_day"] is None and out["seconds_left"] is None


def test_budget_route_is_owner_scoped_through_the_session_user():
    from fastapi.routing import APIRoute

    route = next(
        r for r in companion.router.routes if isinstance(r, APIRoute) and r.path.endswith("/budget")
    )
    assert route.methods == {"GET"}
    deps = {d.call for d in route.dependant.dependencies}
    assert companion.current_user in deps and companion.current_workspace_id in deps


async def test_budget_reports_zero_under_the_minimum_session(cap, redis):
    await _charge(U1, 600 - companion.MIN_SESSION_SECONDS + 1)  # 14 s left: a room is refused
    out = await companion.get_companion_voice_budget(
        user=SimpleNamespace(id=U1), workspace_id="ws1"
    )
    assert out["seconds_left"] == 0
    await metering.refund(
        subject_type="user",
        subject_id=U1,
        meter=companion.VOICE_METER,
        amount=1,
        day=metering.today(),
    )
    out = await companion.get_companion_voice_budget(
        user=SimpleNamespace(id=U1), workspace_id="ws1"
    )
    assert out["seconds_left"] == companion.MIN_SESSION_SECONDS
