# tests/ee/game/test_world_endpoint.py — the composed-world routes
# (GET/POST /api/v1/game/pockets/{id}/world) and the bridge under them.
#
# Unit layer: the engine subprocess is faked at the bridge boundary
# (``engine._create_subprocess_exec``) with a tiny CLI double that does a real
# RFC 7386 merge-patch and calls a world playable when it has ``game.win``. The
# pocket is a real mongomock Beanie doc created through game.service, so the
# save, the refusal (nothing saved) and the cross-workspace 404 are read back
# from Mongo, not from a mock.
#
# Integration layer: ``test_real_engine_round_trip`` runs the real built CLI
# when PAW_ENGINE_DIR points at a paw-engine build. It is the one allowed skip:
# the engine is an optional external binary, not the pocketpaw_ee install the
# repo's fail-not-skip rule is about.

"""Tests for the composed game world endpoint and engine bridge."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from tests.ee.game.test_router import USER_ID, WS_OWNER, _build_app, _seed_butcher_pocket

PLAYABLE = {"title": "t", "game": {"win": True, "gold": 10}}


def _merge_patch(target: Any, patch: Any) -> Any:
    if not isinstance(patch, dict):
        return patch
    out = dict(target) if isinstance(target, dict) else {}
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = _merge_patch(out.get(key), value)
    return out


class _FakeProc:
    def __init__(self, argv: tuple[str, ...], calls: list) -> None:
        self.argv = argv
        self.calls = calls
        self.returncode: int | None = None

    async def communicate(self, stdin: bytes) -> tuple[bytes, bytes]:
        cmd = self.argv[-1]
        data = json.loads(stdin)
        self.calls.append((cmd, data))
        if cmd == "merge":
            world = (
                data["replace"] if "replace" in data else _merge_patch(data["world"], data["merge"])
            )
            ok = bool((world.get("game") or {}).get("win"))
            out = {
                "world": world,
                "ok": ok,
                "problems": [] if ok else ["too hard: greedy loses"],
                "warnings": [],
                "report": {"bots": {"greedy": {"outcome": "win" if ok else "lose"}}, "ms": 3},
            }
        elif cmd == "play":
            out = {
                "outcome": "win",
                "time": 12.5,
                "counters": [{"t": 0, "gold": 10}, {"t": 12.5, "gold": 4}],
                "events": [{"type": "build"}] * 3,
                "warnings": [],
            }
        else:
            out = {"traits": ["tags", "health"], "verbs": ["build"]}
        self.returncode = 0
        return (b"log line\n" + json.dumps(out).encode() + b"\n", b"")

    def kill(self) -> None:  # pragma: no cover - not reached by the fake
        pass

    async def wait(self) -> int:  # pragma: no cover
        return 0


@pytest.fixture()
def fake_engine(tmp_path, monkeypatch):
    """PAW_ENGINE_DIR with a dist/cli.js and the subprocess seam faked."""
    from pocketpaw_ee.game import engine

    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "cli.js").write_text("// fake")
    monkeypatch.setenv("PAW_ENGINE_DIR", str(tmp_path))
    calls: list = []

    async def _exec(*argv, **_kw):
        assert "shell" not in _kw
        # The child sees only what node needs, never the server's secrets.
        assert set(_kw["env"]) <= {"PATH", "HOME", "NODE_OPTIONS"}
        return _FakeProc(argv, calls)

    monkeypatch.setattr(engine, "_create_subprocess_exec", _exec)
    return calls


def _client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _stored(pocket_id: str):
    from bson import ObjectId
    from pocketpaw_ee.cloud.models.pocket import Pocket as _PocketDoc

    return await _PocketDoc.get(ObjectId(pocket_id))


URL = "/api/v1/game/pockets/{}/world"


@pytest.mark.asyncio
async def test_replace_then_merge_saves_world_report_and_version(
    beanie_test_db, monkeypatch, fake_engine, _recording_bus_for_game
):
    pocket_id = await _seed_butcher_pocket()
    before = (await _stored(pocket_id)).rippleSpec
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        empty = await c.get(URL.format(pocket_id))
        assert empty.status_code == 200, empty.text
        assert empty.json() == {"world": None, "report": None, "rev": 0}

        r = await c.post(URL.format(pocket_id), json={"replace": PLAYABLE})
        assert r.status_code == 200, r.text
        assert r.json()["ok"] is True
        assert r.json()["rev"] == 1
        assert (await c.get(URL.format(pocket_id))).json()["rev"] == 1
        assert fake_engine[-1] == ("merge", {"world": {}, "replace": PLAYABLE})

        r = await c.post(
            URL.format(pocket_id), json={"merge": {"game": {"gold": 20}, "title": None}}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True
        assert body["world"] == {"game": {"win": True, "gold": 20}}

        got = (await c.get(URL.format(pocket_id))).json()
    assert got["world"] == {"game": {"win": True, "gold": 20}}
    assert got["report"]["bots"]["greedy"]["outcome"] == "win"

    doc = await _stored(pocket_id)
    assert doc.gameWorld == {"game": {"win": True, "gold": 20}}
    # The souls world of #1606 is untouched and the living-world pattern kept.
    assert doc.rippleSpec == before
    assert doc.pattern == "living-world"
    assert any(type(e).__name__ == "PocketUpdated" for e in _recording_bus_for_game.events)

    from pocketpaw_ee.versions.models import ArtifactVersion

    versions = await ArtifactVersion.find(
        ArtifactVersion.scope_type == "game_world", ArtifactVersion.scope_id == pocket_id
    ).to_list()
    assert len(versions) == 2


@pytest.mark.asyncio
async def test_unplayable_change_is_refused_and_nothing_saved(
    beanie_test_db, monkeypatch, fake_engine
):
    pocket_id = await _seed_butcher_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        assert (await c.post(URL.format(pocket_id), json={"replace": PLAYABLE})).json()["ok"]
        r = await c.post(URL.format(pocket_id), json={"merge": {"game": {"win": None}}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False
    assert body["problems"] == ["too hard: greedy loses"]
    assert body["world"] == {"title": "t", "game": {"gold": 10}}
    doc = await _stored(pocket_id)
    assert doc.gameWorld == PLAYABLE
    assert doc.gameWorldReport["bots"]["greedy"]["outcome"] == "win"


@pytest.mark.asyncio
async def test_first_change_refused_leaves_no_world(beanie_test_db, monkeypatch, fake_engine):
    pocket_id = await _seed_butcher_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        r = await c.post(URL.format(pocket_id), json={"replace": {"game": {}}})
    assert r.json()["ok"] is False
    assert (await _stored(pocket_id)).gameWorld is None


@pytest.mark.parametrize("body", [{}, {"merge": {"a": 1}, "replace": {"a": 1}}])
@pytest.mark.asyncio
async def test_both_or_neither_is_422(beanie_test_db, monkeypatch, fake_engine, body):
    pocket_id = await _seed_butcher_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        r = await c.post(URL.format(pocket_id), json=body)
    assert r.status_code == 422, r.text
    assert fake_engine == []


@pytest.mark.asyncio
async def test_oversized_body_is_413_before_the_engine(beanie_test_db, monkeypatch, fake_engine):
    pocket_id = await _seed_butcher_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        r = await c.post(URL.format(pocket_id), json={"replace": {"x": "a" * 1_100_000}})
    assert r.status_code == 413, r.text
    assert fake_engine == []


@pytest.mark.asyncio
async def test_other_workspace_pocket_is_404(beanie_test_db, monkeypatch, fake_engine):
    pocket_id = await _seed_butcher_pocket(workspace_id="ws_other")
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        g = await c.get(URL.format(pocket_id))
        p = await c.post(URL.format(pocket_id), json={"replace": PLAYABLE})
    assert g.status_code == 404, g.text
    assert p.status_code == 404, p.text
    assert fake_engine == []
    assert (await _stored(pocket_id)).gameWorld is None


async def _readable_not_editable_pocket() -> str:
    """Another member's PUBLIC pocket: readable by USER_ID, not editable."""
    pocket_id = await _seed_butcher_pocket(user_id="someone-else")
    doc = await _stored(pocket_id)
    await doc.set({"visibility": "public"})
    return pocket_id


@pytest.mark.asyncio
async def test_read_only_member_is_403_before_the_engine(beanie_test_db, monkeypatch, fake_engine):
    pocket_id = await _readable_not_editable_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        g = await c.get(URL.format(pocket_id))
        p = await c.post(URL.format(pocket_id), json={"replace": PLAYABLE})
    assert g.status_code == 200, g.text
    assert p.status_code == 403, p.text
    assert fake_engine == []
    assert (await _stored(pocket_id)).gameWorld is None


@pytest.mark.asyncio
async def test_non_game_pocket_is_400(beanie_test_db, monkeypatch, fake_engine):
    from pocketpaw_ee.cloud.pockets.service import agent_create

    _view, pocket_id, _err = await agent_create(
        workspace_id=WS_OWNER, owner_id=USER_ID, name="Plain", description="", type_="custom"
    )
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        r = await c.post(URL.format(pocket_id), json={"replace": PLAYABLE})
    assert r.status_code == 400, r.text


@pytest.mark.asyncio
async def test_plan_without_game_is_denied(beanie_test_db, monkeypatch, fake_engine):
    import pocketpaw_ee.cloud.workspace.service as ws_svc

    pocket_id = await _seed_butcher_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    monkeypatch.setattr(ws_svc, "get_workspace_plan", AsyncMock(return_value="free"))
    async with _client(app) as c:
        g = await c.get(URL.format(pocket_id))
        p = await c.post(URL.format(pocket_id), json={"replace": PLAYABLE})
    assert g.status_code == 403, g.text
    assert p.status_code == 403, p.text
    assert fake_engine == []


@pytest.mark.asyncio
async def test_engine_missing_is_503(beanie_test_db, monkeypatch):
    monkeypatch.delenv("PAW_ENGINE_DIR", raising=False)
    pocket_id = await _seed_butcher_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        r = await c.post(URL.format(pocket_id), json={"replace": PLAYABLE})
    assert r.status_code == 503, r.text
    assert "engine not installed" in r.text
    assert (await _stored(pocket_id)).gameWorld is None


@pytest.mark.asyncio
async def test_concurrent_write_is_409_and_keeps_the_other_world(beanie_test_db, fake_engine):
    """A write that lands between the read (rev 0) and the save wins; ours is refused."""
    from pocketpaw_ee.cloud._core.errors import ConflictError
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket_id = await _seed_butcher_pocket()
    await pockets_service.set_game_world(
        WS_OWNER, USER_ID, pocket_id, base_rev=0, world={"other": 1}, report={}
    )
    with pytest.raises(ConflictError):
        await pockets_service.set_game_world(
            WS_OWNER, USER_ID, pocket_id, base_rev=0, world=PLAYABLE, report={}
        )
    doc = await _stored(pocket_id)
    assert doc.gameWorld == {"other": 1}
    assert doc.gameWorldRev == 1


@pytest.mark.asyncio
async def test_write_racing_after_the_read_is_409(beanie_test_db, fake_engine, monkeypatch):
    """The other write lands after set_game_world read the doc: the rev filter on
    the update itself refuses ours."""
    from pocketpaw_ee.cloud._core.errors import ConflictError
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket_id = await _seed_butcher_pocket()
    stale = await _stored(pocket_id)
    await pockets_service.set_game_world(
        WS_OWNER, USER_ID, pocket_id, base_rev=0, world={"other": 1}, report={}
    )

    async def _stale_read(_ws, _pid):
        return stale

    monkeypatch.setattr(pockets_service, "_fetch_game_pocket", _stale_read)
    with pytest.raises(ConflictError):
        await pockets_service.set_game_world(
            WS_OWNER, USER_ID, pocket_id, base_rev=0, world=PLAYABLE, report={}
        )
    assert (await _stored(pocket_id)).gameWorld == {"other": 1}


@pytest.mark.asyncio
async def test_doc_without_the_rev_field_saves_at_rev_zero(beanie_test_db, fake_engine):
    """A pocket written before gameWorldRev existed has no such key in Mongo."""
    from pocketpaw_ee.cloud.models.pocket import Pocket as _PocketDoc
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket_id = await _seed_butcher_pocket()
    doc = await _stored(pocket_id)
    await _PocketDoc.get_pymongo_collection().update_one(
        {"_id": doc.id}, {"$unset": {"gameWorldRev": ""}}
    )
    await pockets_service.set_game_world(
        WS_OWNER, USER_ID, pocket_id, base_rev=0, world=PLAYABLE, report={}
    )
    assert (await _stored(pocket_id)).gameWorld == PLAYABLE


@pytest.mark.parametrize(
    "bad",
    [
        {"game": {"win": True}, "$ne": 1},
        {"game": {"win": True, "rules": [{"a.b": 1}]}},
        {"game": {"win": True, "gold": 10**20}},
    ],
    ids=["dollar-key", "dotted-key-nested", "int-past-int64"],
)
@pytest.mark.asyncio
async def test_world_mongo_cannot_store_is_422_and_nothing_saved(
    beanie_test_db, monkeypatch, fake_engine, bad
):
    """The engine says ok, but the world would read as a Mongo operator / path or
    not encode as BSON: 422, nothing saved, and the next normal save still works."""
    pocket_id = await _seed_butcher_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        r = await c.post(URL.format(pocket_id), json={"replace": bad})
        assert r.status_code == 422, r.text
        assert "game.invalid_world" in r.text
        assert (await _stored(pocket_id)).gameWorld is None
        ok = await c.post(URL.format(pocket_id), json={"replace": PLAYABLE})
    assert ok.status_code == 200, ok.text
    assert ok.json()["ok"] is True
    assert (await _stored(pocket_id)).gameWorld == PLAYABLE


@pytest.mark.asyncio
async def test_refusal_emits_no_event_and_writes_no_version(
    beanie_test_db, monkeypatch, fake_engine, _recording_bus_for_game
):
    from pocketpaw_ee.versions.models import ArtifactVersion

    pocket_id = await _seed_butcher_pocket()
    _recording_bus_for_game.events.clear()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        r = await c.post(URL.format(pocket_id), json={"replace": {"game": {}}})
    assert r.json()["ok"] is False
    assert not any(type(e).__name__ == "PocketUpdated" for e in _recording_bus_for_game.events)
    versions = await ArtifactVersion.find(
        ArtifactVersion.scope_type == "game_world", ArtifactVersion.scope_id == pocket_id
    ).to_list()
    assert versions == []


@pytest.mark.asyncio
async def test_agent_view_omits_the_world(beanie_test_db, fake_engine):
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket_id = await _seed_butcher_pocket()
    await pockets_service.set_game_world(
        WS_OWNER, USER_ID, pocket_id, base_rev=0, world=PLAYABLE, report={"ms": 1}
    )
    view = pockets_service._agent_view_dict(await _stored(pocket_id))
    for key in ("gameWorld", "gameWorldReport", "gameWorldRev"):
        assert key not in view
    assert view["rippleSpec"]  # the rest of the view is still there


# ---------------------------------------------------------------------------
# The bridge itself
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bridge_maps_exit_codes(tmp_path, monkeypatch):
    from pocketpaw_ee.game import engine

    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "cli.js").write_text("")
    monkeypatch.setenv("PAW_ENGINE_DIR", str(tmp_path))

    def _proc(code: int, stdout: bytes):
        class P:
            returncode = code

            async def communicate(self, _stdin):
                return stdout, b"boom"

        return P()

    for code, stdout, want in [
        (1, b'{"ok":false,"error":"bad JSON"}\n', "bad_input"),
        (3, b'{"ok":false,"error":"internal"}\n', "engine_failed"),
        (0, b"not json\n", "engine_failed"),
    ]:

        async def _exec(*_a, _c=code, _o=stdout, **_k):
            return _proc(_c, _o)

        monkeypatch.setattr(engine, "_create_subprocess_exec", _exec)
        with pytest.raises(engine.EngineError) as err:
            await engine.run("check", {})
        assert err.value.code == want


@pytest.mark.asyncio
async def test_bridge_kills_on_timeout(tmp_path, monkeypatch):
    from pocketpaw_ee.game import engine

    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "cli.js").write_text("")
    monkeypatch.setenv("PAW_ENGINE_DIR", str(tmp_path))
    killed: list[bool] = []

    class Slow:
        returncode = None

        async def communicate(self, _stdin):
            await asyncio.sleep(5)

        def kill(self):
            killed.append(True)

        async def wait(self):
            return -9

    async def _exec(*_a, **_k):
        return Slow()

    monkeypatch.setattr(engine, "_create_subprocess_exec", _exec)
    with pytest.raises(engine.EngineError) as err:
        await engine.run("check", {}, timeout=0.05)
    assert err.value.code == "timeout"
    assert killed == [True]


@pytest.mark.asyncio
async def test_bridge_busy_is_503(beanie_test_db, monkeypatch, fake_engine):
    """Every slot taken past the queue wait: 503 engine busy, nothing spawned."""
    from pocketpaw_ee.game import engine

    monkeypatch.setattr(engine, "_slots", asyncio.Semaphore(0))
    monkeypatch.setattr(engine, "QUEUE_WAIT_SEC", 0.05)
    pocket_id = await _seed_butcher_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        r = await c.post(URL.format(pocket_id), json={"replace": PLAYABLE})
    assert r.status_code == 503, r.text
    assert "engine busy" in r.text
    assert fake_engine == []


@pytest.mark.asyncio
async def test_bridge_kills_the_child_on_cancellation(tmp_path, monkeypatch):
    from pocketpaw_ee.game import engine

    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "cli.js").write_text("")
    monkeypatch.setenv("PAW_ENGINE_DIR", str(tmp_path))
    monkeypatch.setattr(engine, "_slots", asyncio.Semaphore(1))
    killed: list[bool] = []
    started = asyncio.Event()

    class Hang:
        returncode = None

        async def communicate(self, _stdin):
            started.set()
            await asyncio.sleep(60)

        def kill(self):
            killed.append(True)

    async def _exec(*_a, **_k):
        return Hang()

    monkeypatch.setattr(engine, "_create_subprocess_exec", _exec)
    task = asyncio.create_task(engine.run("check", {}))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert killed == [True]
    # The slot came back: the next call is not stuck behind the cancelled one.
    assert not engine._slots.locked()


def test_bridge_missing_dir_is_engine_missing(tmp_path, monkeypatch):
    from pocketpaw_ee.game import engine

    monkeypatch.setenv("PAW_ENGINE_DIR", str(tmp_path))  # no dist/cli.js
    with pytest.raises(engine.EngineError) as err:
        engine.cli_argv()
    assert err.value.code == "engine_missing"


# ---------------------------------------------------------------------------
# Integration: the real built CLI
# ---------------------------------------------------------------------------

_ENGINE_DIR = os.environ.get("PAW_ENGINE_DIR", "")


@pytest.mark.skipif(
    not (_ENGINE_DIR and (Path(_ENGINE_DIR) / "dist" / "cli.js").is_file()),
    reason="PAW_ENGINE_DIR is not set to a built paw-engine (bun run build:cli); "
    "the engine is an optional external binary",
)
@pytest.mark.asyncio
async def test_real_engine_round_trip(beanie_test_db, monkeypatch):
    """Replace with the engine's own block world (ok), then a merge that deletes
    its game (refused, nothing saved), then describe and play."""
    from pocketpaw_ee.game import world_service

    point = json.loads((Path(_ENGINE_DIR) / "data" / "worlds" / "point.json").read_text())
    pocket_id = await _seed_butcher_pocket()
    app = _build_app(WS_OWNER, monkeypatch)
    async with _client(app) as c:
        r = await c.post(URL.format(pocket_id), json={"replace": point})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True, body
        assert body["report"]["bots"]["greedy"]["outcome"] == "win"

        r = await c.post(URL.format(pocket_id), json={"merge": {"items": {"game": None}}})
        assert r.status_code == 200, r.text
        assert r.json()["ok"] is False
        assert r.json()["problems"]

    assert (await _stored(pocket_id)).gameWorld == point
    vocab = await world_service.describe()
    assert "traits" in vocab and "verbs" in vocab
    played = await world_service.play_world(WS_OWNER, USER_ID, pocket_id, seconds=30, bot="greedy")
    assert played["outcome"] in {"win", "lose", "none"}
    assert isinstance(played["counters"], dict)
