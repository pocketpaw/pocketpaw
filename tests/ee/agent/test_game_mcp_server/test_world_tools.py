# tests/ee/agent/test_game_mcp_server/test_world_tools.py — the composed-world
# MCP tools on ``pocketpaw_game`` (game_world_read / game_world_merge /
# game_play / game_describe). Same identity → plan gate order as
# create_game_world; the engine is the CLI double from
# tests/ee/game/test_world_endpoint.py, and the pocket is a real mongomock doc,
# so a refused merge is proven unsaved from Mongo.

"""Tests for the composed-world MCP tools."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from tests.ee.game.test_router import USER_ID, WS_OWNER, _seed_butcher_pocket
from tests.ee.game.test_world_endpoint import PLAYABLE, fake_engine  # noqa: F401


@pytest.fixture(autouse=True)
def _identity_and_plan():
    with (
        patch(
            "pocketpaw_ee.cloud.workspace.service.get_workspace_plan",
            new=AsyncMock(return_value="go"),
        ),
        patch(
            "pocketpaw_ee.cloud.chat.agent_service.current_workspace_id",
            return_value=WS_OWNER,
        ),
        patch("pocketpaw_ee.cloud.chat.agent_service.current_user_id", return_value=USER_ID),
    ):
        yield


@pytest.fixture(autouse=True)
def _bus():
    from pocketpaw_ee.cloud._core.realtime import bus as bus_mod

    class _Bus:
        async def publish(self, event) -> None:  # noqa: ARG002
            return

        def subscribe(self, event_type, handler) -> None:  # noqa: ARG002
            return

    prev = bus_mod._bus  # type: ignore[attr-defined]
    bus_mod._bus = _Bus()  # type: ignore[attr-defined]
    yield
    bus_mod._bus = prev  # type: ignore[attr-defined]


def _body(out: dict) -> dict:
    assert not out.get("is_error"), out
    return json.loads(out["content"][0]["text"])


def test_world_tool_ids_ride_the_game_allowlist() -> None:
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    for tool in ("game_world_read", "game_world_merge", "game_play", "game_describe"):
        assert f"mcp__pocketpaw_game__{tool}" in game_mcp.GAME_TOOL_IDS


@pytest.mark.asyncio
async def test_merge_loop_saves_ok_and_refuses_unplayable(beanie_test_db, fake_engine) -> None:  # noqa: F811
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    pocket_id = await _seed_butcher_pocket()
    ok = _body(
        await game_mcp._game_world_merge_handler({"pocket_id": pocket_id, "replace": PLAYABLE})
    )
    assert ok["ok"] is True

    refused = _body(
        await game_mcp._game_world_merge_handler(
            {"pocket_id": pocket_id, "merge": {"game": {"win": None}}}
        )
    )
    assert refused["ok"] is False
    assert refused["problems"]

    read = _body(await game_mcp._game_world_read_handler({"pocket_id": pocket_id}))
    assert read["world"] == PLAYABLE


@pytest.mark.asyncio
async def test_merge_needs_exactly_one(beanie_test_db, fake_engine) -> None:  # noqa: F811
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    out = await game_mcp._game_world_merge_handler({"pocket_id": "x", "merge": {}, "replace": {}})
    assert out["is_error"]
    assert fake_engine == []


@pytest.mark.asyncio
async def test_play_and_describe(beanie_test_db, fake_engine) -> None:  # noqa: F811
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    pocket_id = await _seed_butcher_pocket()
    await game_mcp._game_world_merge_handler({"pocket_id": pocket_id, "replace": PLAYABLE})
    played = _body(
        await game_mcp._game_play_handler(
            {"pocket_id": pocket_id, "seconds": 9999, "bot": "greedy"}
        )
    )
    assert played == {
        "outcome": "win",
        "time": 12.5,
        "counters": {"t": 12.5, "gold": 4},
        "events": 3,
        "error": None,
        "warnings": [],
    }
    assert fake_engine[-1][1]["seconds"] == 600  # capped
    assert "traits" in _body(await game_mcp._game_describe_handler({}))


@pytest.mark.asyncio
async def test_play_rejects_unknown_bot(beanie_test_db, fake_engine) -> None:  # noqa: F811
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    pocket_id = await _seed_butcher_pocket()
    out = await game_mcp._game_play_handler({"pocket_id": pocket_id, "seconds": 5, "bot": "cheat"})
    assert out["is_error"]


@pytest.mark.asyncio
async def test_free_plan_is_denied(beanie_test_db, fake_engine) -> None:  # noqa: F811
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    with patch(
        "pocketpaw_ee.cloud.workspace.service.get_workspace_plan",
        new=AsyncMock(return_value="free"),
    ):
        for handler in (game_mcp._game_describe_handler, game_mcp._game_world_read_handler):
            out = await handler({"pocket_id": "x"})
            assert out["is_error"]
            assert "plan.feature_denied" in out["content"][0]["text"]
    assert fake_engine == []


@pytest.mark.asyncio
async def test_cross_workspace_pocket_is_not_found(beanie_test_db, fake_engine) -> None:  # noqa: F811
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    pocket_id = await _seed_butcher_pocket(workspace_id="ws_other")
    out = await game_mcp._game_world_merge_handler({"pocket_id": pocket_id, "replace": PLAYABLE})
    assert out["is_error"]
    assert "not_found" in out["content"][0]["text"]
    assert fake_engine == []


@pytest.mark.asyncio
async def test_missing_identity_is_an_error() -> None:
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    with patch("pocketpaw_ee.cloud.chat.agent_service.current_user_id", return_value=None):
        out = await game_mcp._game_describe_handler({})
    assert out["is_error"]


@pytest.mark.asyncio
async def test_engine_missing_relays_503_message(beanie_test_db, monkeypatch) -> None:
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    monkeypatch.delenv("PAW_ENGINE_DIR", raising=False)
    out = await game_mcp._game_describe_handler({})
    assert out["is_error"]
    assert "engine not installed" in out["content"][0]["text"]


@pytest.mark.asyncio
async def test_read_only_member_merge_is_refused_before_the_engine(
    beanie_test_db,
    fake_engine,  # noqa: F811
) -> None:
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    from tests.ee.game.test_world_endpoint import _readable_not_editable_pocket

    pocket_id = await _readable_not_editable_pocket()
    out = await game_mcp._game_world_merge_handler({"pocket_id": pocket_id, "replace": PLAYABLE})
    assert out["is_error"]
    assert "access_denied" in out["content"][0]["text"]
    assert fake_engine == []


@pytest.mark.asyncio
async def test_oversized_merge_is_refused_before_the_engine(
    beanie_test_db,
    fake_engine,  # noqa: F811
) -> None:
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    pocket_id = await _seed_butcher_pocket()
    out = await game_mcp._game_world_merge_handler(
        {"pocket_id": pocket_id, "replace": {"x": "a" * 1_100_000}}
    )
    assert out["is_error"]
    assert "world_too_large" in out["content"][0]["text"]
    assert fake_engine == []


@pytest.mark.asyncio
async def test_unexpected_error_is_a_tool_error(beanie_test_db, monkeypatch) -> None:
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp
    from pocketpaw_ee.game import world_service

    async def _boom():
        raise RuntimeError("secret internals")

    monkeypatch.setattr(world_service, "describe", _boom)
    out = await game_mcp._game_describe_handler({})
    assert out["is_error"]
    assert "secret internals" not in out["content"][0]["text"]


VIEW = {
    "ok": True,
    "game": {"win": True, "gold": 10},
    "parts": {"raider": {"source": "builtin", "part": {"tags": ["enemy"]}}},
    "things": {"bay>fort": {"kind": "fort", "at": [0, 0], "from": "bay>fort"}},
    "warnings": [],
}


async def _saved_pocket(monkeypatch, view_answer) -> tuple[str, list]:
    """A pocket with PLAYABLE saved, then the engine swapped for one that answers
    ``view`` with ``view_answer`` (a dict, or an exception to raise)."""
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp
    from pocketpaw_ee.game import engine

    pocket_id = await _seed_butcher_pocket()
    assert _body(
        await game_mcp._game_world_merge_handler({"pocket_id": pocket_id, "replace": PLAYABLE})
    )["ok"]
    calls: list = []

    async def _run(cmd, payload):
        calls.append((cmd, payload))
        if isinstance(view_answer, Exception):
            raise view_answer
        return view_answer

    monkeypatch.setattr(engine, "run", _run)
    return pocket_id, calls


@pytest.mark.asyncio
async def test_read_carries_the_block_view(beanie_test_db, fake_engine, monkeypatch) -> None:  # noqa: F811
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    pocket_id, calls = await _saved_pocket(monkeypatch, VIEW)
    read = _body(await game_mcp._game_world_read_handler({"pocket_id": pocket_id}))
    assert read["world"] == PLAYABLE
    assert read["report"]["bots"]["greedy"]["outcome"] == "win"
    assert read["view"] == VIEW
    assert "view_note" not in read
    assert calls == [("view", {"world": PLAYABLE})]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        pytest.param("engine_missing", id="engine-error"),
        pytest.param(
            {"ok": False, "error": 'unknown command "view"; use check, merge, play'},
            id="old-engine",
        ),
    ],
)
async def test_read_survives_a_failed_view(
    beanie_test_db,
    fake_engine,  # noqa: F811
    monkeypatch,
    answer,
) -> None:
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp
    from pocketpaw_ee.game.engine import EngineError

    if answer == "engine_missing":
        answer = EngineError("engine_missing", "engine not installed")
    pocket_id, _ = await _saved_pocket(monkeypatch, answer)
    read = _body(await game_mcp._game_world_read_handler({"pocket_id": pocket_id}))
    assert read["world"] == PLAYABLE
    assert read["report"]
    assert read["view"] is None
    assert read["view_note"].startswith("block contents unavailable: ")


@pytest.mark.asyncio
async def test_read_without_a_world_skips_the_view(beanie_test_db, fake_engine) -> None:  # noqa: F811
    from pocketpaw_ee.agent.mcp_servers import game as game_mcp

    pocket_id = await _seed_butcher_pocket()
    read = _body(await game_mcp._game_world_read_handler({"pocket_id": pocket_id}))
    assert read["world"] is None
    assert "view" not in read
    assert fake_engine == []
