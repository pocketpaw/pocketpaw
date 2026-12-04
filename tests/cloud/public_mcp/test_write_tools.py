"""Public MCP write tools: create_site, edit_site, publish_site.

The run path is mocked at its boundary only: ``agent_router.start_agent_turn`` (the
chat chokepoint ``public_mcp.agent_run`` calls) and the sessions service's
``create``. ``publish_pocket`` is mocked in the sites service. Tokens, the sites
list and membership come from the read-tool fixtures in ``test_public_mcp``.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from pocketpaw_ee.cloud._core.errors import CloudError, DailyTurnLimitError, NotFound
from pocketpaw_ee.cloud.public_mcp.server import build_mcp
from pocketpaw_ee.sites.publish_gate import PublishBlocked

from tests.cloud.public_mcp import test_public_mcp as base
from tests.cloud.public_mcp.test_public_mcp import SITES, _call, _post, _rpc, _site

oauth = base.oauth  # the read tests' token fixture

WRITE = ("sites:read", "sites:write")
ALL = ("sites:read", "sites:write", "sites:publish")


@pytest.fixture
def turns(monkeypatch):
    """Records every started turn and the sessions opened for them. With
    ``state["mint"]`` the turn mints a draft site stamped with its session, the
    way the agent's create tool does mid-run."""
    calls: list[dict] = []
    sessions: dict[str, SimpleNamespace] = {
        "sess-other": SimpleNamespace(id="sess-other", workspace="ws-b", owner="u7")
    }
    state = {"mint": False, "raise": None, "gate": None}

    async def fake_create(ctx, workspace_id, body):
        sid = f"sess-{len(sessions)}"
        sessions[sid] = SimpleNamespace(id=sid, workspace=workspace_id, owner=ctx.user_id)
        return sessions[sid]

    async def fake_get(ctx, session_id):
        if session_id not in sessions:
            raise NotFound("session", session_id)
        return sessions[session_id]

    async def fake_delete(ctx, session_id):
        sessions.pop(session_id, None)

    async def fake_gates(workspace_id, user_id):
        if state["gate"] is not None:
            raise state["gate"]

    async def fake_turn(scope, scope_id, body, user_id, workspace_id, *, origin="chat"):
        calls.append(
            {
                "scope": scope,
                "scope_id": scope_id,
                "body": body,
                "user": user_id,
                "ws": workspace_id,
                "origin": origin,
            }
        )
        if state["raise"] is not None:
            raise state["raise"]
        if state["mint"] and not body.surface_meta:
            mint(scope_id, workspace_id)

    def mint(session_id, workspace_id="ws-a"):
        SITES[workspace_id].insert(
            0,
            _site(
                "s-new",
                "Bakery v2",
                generation="generating",
                generation_session_id=session_id,
            ),
        )

    monkeypatch.setattr("pocketpaw_ee.cloud.sessions.service.create", fake_create)
    monkeypatch.setattr("pocketpaw_ee.cloud.sessions.service.get", fake_get)
    monkeypatch.setattr("pocketpaw_ee.cloud.sessions.service.delete", fake_delete)
    monkeypatch.setattr("pocketpaw_ee.cloud.chat.agent_router.check_turn_gates", fake_gates)
    runs: dict[str, str] = {}

    async def fake_state(workspace_id, session_id):
        return runs.get(session_id)

    monkeypatch.setattr("pocketpaw_ee.sites.generation.session_state", fake_state)
    monkeypatch.setattr("pocketpaw_ee.cloud.chat.agent_router.start_agent_turn", fake_turn)
    saved = {ws: list(rows) for ws, rows in SITES.items()}
    yield SimpleNamespace(calls=calls, state=state, mint=mint, sessions=sessions, runs=runs)
    for ws, rows in saved.items():
        SITES[ws][:] = rows


# --- create_site -------------------------------------------------------------------


async def test_create_returns_build_id_at_once(oauth, turns):
    started = time.monotonic()
    res = await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery site"})
    assert time.monotonic() - started < 5
    call = turns.calls[0]
    assert res["structuredContent"] == {
        "build_id": call["scope_id"],
        "site_id": None,
        "status": "building",
    }
    assert "get_site" in res["content"][0]["text"]
    assert call["scope"] == "session" and call["scope_id"].startswith("sess-")
    assert call["body"].content.endswith("A bakery site")
    assert call["body"].surface == "sites" and call["body"].surface_meta == {}
    assert (call["user"], call["ws"]) == ("u1", "ws-a")
    assert call["origin"] == "public_mcp"


async def test_create_includes_site_id_when_already_minted(oauth, turns):
    turns.state["mint"] = True
    res = await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery"})
    assert res["structuredContent"]["site_id"] == "s-new"


async def test_create_with_name_puts_it_in_the_prompt(oauth, turns):
    await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery", "name": "Crumb"})
    assert "Crumb" in turns.calls[0]["body"].content


# --- get_site by build_id ----------------------------------------------------------


async def test_get_site_by_build_id_before_and_after_the_site_exists(oauth, turns):
    token = oauth(scopes=WRITE)
    created = await _call(token, "create_site", {"description": "A bakery"})
    build_id = created["structuredContent"]["build_id"]

    res = await _call(token, "get_site", {"build_id": build_id})
    assert not res.get("isError")
    assert res["structuredContent"] == {
        "build_id": build_id,
        "site_id": None,
        "status": "building",
        "preview_url": None,
        "live_url": None,
    }
    assert "still starting" in res["content"][0]["text"]
    assert "call get_site again" in res["content"][0]["text"]

    turns.mint(build_id)
    res = await _call(token, "get_site", {"build_id": build_id})
    data = res["structuredContent"]
    assert data["id"] == "s-new" and data["build_id"] == build_id
    assert data["status"] == "building"  # the agent is still writing it


async def test_get_site_build_waiting_or_ended_without_a_site(oauth, turns):
    token = oauth(scopes=WRITE)
    build_id = (await _call(token, "create_site", {"description": "x"}))["structuredContent"][
        "build_id"
    ]
    turns.runs[build_id] = "waiting"
    res = await _call(token, "get_site", {"build_id": build_id})
    assert res["structuredContent"]["status"] == "waiting"
    text = res["content"][0]["text"]
    assert "Finish it in Paw OS" in text and "https://os.example.test/sites" in text
    turns.runs[build_id] = "ready"
    res = await _call(token, "get_site", {"build_id": build_id})
    assert res["structuredContent"]["status"] == "failed"


async def test_get_site_waiting_site_says_finish_in_paw_os(oauth, turns):
    SITES["ws-a"].insert(0, _site("s-w", "Asking", generation="waiting"))
    res = await _call(oauth(), "get_site", {"site_id": "s-w"})
    assert res["structuredContent"]["status"] == "waiting"
    assert "https://os.example.test/sites/s-w" in res["content"][0]["text"]


async def test_get_site_other_workspace_build_id_is_not_found(oauth, turns):
    turns.mint("sess-other", "ws-b")
    res = await _call(oauth(), "get_site", {"build_id": "sess-other"})
    assert res["isError"] is True and res["content"][0]["text"] == "Site not found."
    res = await _call(oauth(), "get_site", {"build_id": "sess-nope"})
    assert res["isError"] is True and res["content"][0]["text"] == "Site not found."


async def test_get_site_needs_an_id(oauth):
    res = await _call(oauth(), "get_site", {})
    assert res["isError"] is True


# --- write budget ------------------------------------------------------------------


async def test_writes_have_their_own_hourly_budget(oauth, turns, monkeypatch):
    monkeypatch.setenv("POCKETPAW_PUBLIC_MCP_WRITES_PER_HOUR", "2")
    token = oauth(scopes=WRITE)
    create = _rpc("create_site", {"description": "x"})
    edit = _rpc("edit_site", {"site_id": "s2", "instruction": "x"})
    codes = [(await _post(token, body)).status_code for body in (create, edit, create)]
    assert codes == [200, 200, 429]
    r = await _post(token, edit)
    assert r.status_code == 429 and "site builds" in r.json()["error"]
    assert len(turns.calls) == 2
    assert (await _post(token, _rpc("list_sites"))).status_code == 200  # reads unaffected
    other = oauth("ppat_" + "c" * 30, scopes=WRITE, user_id="u7", workspace_id="ws-b")
    assert (await _post(other, create)).status_code == 200


async def test_budgets_follow_the_caller_not_the_header_text(oauth, turns, monkeypatch):
    monkeypatch.setenv("POCKETPAW_PUBLIC_MCP_WRITES_PER_HOUR", "2")
    token = oauth(scopes=WRITE)
    refreshed = oauth("ppat_" + "d" * 30, scopes=WRITE)  # same user, workspace, client
    create = _rpc("create_site", {"description": "x"})
    async with base._client() as c:
        spaced = {**base.HEADERS, "Authorization": f"Bearer   {token}"}
        assert (await c.post("/mcp", headers=spaced, json=create)).status_code == 200
    assert (await _post(refreshed, create)).status_code == 200
    assert (await _post(token, create)).status_code == 429


async def test_read_rate_follows_the_caller(oauth, monkeypatch):
    monkeypatch.setenv("POCKETPAW_PUBLIC_MCP_RATE_PER_MIN", "2")
    token = oauth()
    async with base._client() as c:
        spaced = {**base.HEADERS, "Authorization": f"Bearer  {token}"}
        assert (await c.post("/mcp", headers=spaced, json=_rpc("list_sites"))).status_code == 200
    assert (await _post(oauth("ppat_" + "e" * 30), _rpc("list_sites"))).status_code == 200
    assert (await _post(token, _rpc("list_sites"))).status_code == 429


async def test_scope_is_rechecked_inside_the_tool_call(oauth, turns, monkeypatch):
    from pocketpaw_ee.cloud.public_mcp import server as mcp_server

    monkeypatch.setattr(mcp_server, "_missing_tool_scope", lambda names, scopes: None)
    res = await _call(oauth(), "create_site", {"description": "x"})
    assert res["isError"] is True and "sites:write" in res["content"][0]["text"]
    assert turns.calls == []


@pytest.mark.parametrize(
    ("exc", "needle"),
    [
        (CloudError(402, "credits.insufficient", "Traceback (most recent call last)"), "credits"),
        (CloudError(402, "credits.quota_exceeded", "boom"), "credits"),
        (CloudError(403, "plan.feature_denied", "boom"), "plan"),
        (DailyTurnLimitError(5), "daily limit"),
    ],
)
async def test_refused_run_is_a_plain_message_with_top_up_link(oauth, turns, exc, needle):
    turns.state["raise"] = exc
    res = await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery"})
    assert res["isError"] is True
    text = res["content"][0]["text"]
    assert needle in text.lower()
    assert "https://os.example.test/settings/billing" in text
    dumped = json.dumps(res)
    for leak in ("Traceback", "credits.", "plan.feature_denied", "boom"):
        assert leak not in dumped


async def test_edit_internal_key_error_is_not_reported_as_not_found(oauth, turns):
    turns.state["raise"] = KeyError("x")
    res = await _call(oauth(scopes=WRITE), "edit_site", {"site_id": "s2", "instruction": "x"})
    assert res["isError"] is True and res["content"][0]["text"] != "Site not found."


async def test_refused_at_the_gate_opens_no_session(oauth, turns):
    before = dict(turns.sessions)
    turns.state["gate"] = CloudError(402, "credits.insufficient", "boom")
    res = await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery"})
    assert res["isError"] is True and "credits" in res["content"][0]["text"]
    assert turns.sessions == before and turns.calls == []


async def test_refused_turn_deletes_its_session(oauth, turns):
    before = dict(turns.sessions)
    turns.state["raise"] = CloudError(402, "credits.insufficient", "boom")
    await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery"})
    assert turns.sessions == before


async def test_run_in_progress_has_its_own_message(oauth, turns):
    turns.state["raise"] = CloudError(429, "credits.run_in_progress", "boom")
    res = await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery"})
    assert "already running" in res["content"][0]["text"]
    assert "out of credits" not in res["content"][0]["text"]


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("create_site", {"description": "x" * 10_001}),
        ("edit_site", {"site_id": "s2", "instruction": "x" * 10_001}),
    ],
)
async def test_text_over_ten_thousand_chars_is_refused(oauth, turns, tool, args):
    res = await _call(oauth(scopes=WRITE), tool, args)
    assert res["isError"] is True and "10,000" in res["content"][0]["text"]
    assert turns.calls == []


async def test_unexpected_run_error_is_generic(oauth, turns):
    turns.state["raise"] = RuntimeError("mongo exploded at host db-1")
    res = await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery"})
    assert res["isError"] is True
    assert "mongo" not in json.dumps(res)


# --- edit_site ---------------------------------------------------------------------


async def test_edit_runs_agent_on_that_site(oauth, turns):
    res = await _call(oauth(scopes=WRITE), "edit_site", {"site_id": "s2", "instruction": "Bigger"})
    assert res["structuredContent"] == {"site_id": "s2", "status": "building"}
    call = turns.calls[0]
    assert call["body"].content == "Bigger"
    assert call["body"].surface == "sites" and call["body"].surface_meta == {"pocket_id": "p-s2"}


async def test_edit_other_workspace_site_is_not_found(oauth, turns):
    res = await _call(oauth(scopes=WRITE), "edit_site", {"site_id": "s9", "instruction": "x"})
    assert res["isError"] is True and res["content"][0]["text"] == "Site not found."
    assert turns.calls == []


# --- publish_site ------------------------------------------------------------------


@pytest.fixture
def published(monkeypatch):
    calls: list[dict] = []
    state = {"raise": None, "deployed": True, "build_status": "none"}

    async def fake_publish(**kw):
        calls.append(kw)
        if state["raise"] is not None:
            raise state["raise"]
        return SimpleNamespace(
            url="https://dentist.example",
            deployed=state["deployed"],
            build_status=state["build_status"],
            provision_status="none",
        )

    monkeypatch.setattr("pocketpaw_ee.sites.service.publish_pocket", fake_publish)
    return SimpleNamespace(calls=calls, state=state)


async def test_publish_calls_publish_pocket_without_recurring_charge(oauth, published):
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})
    assert res["structuredContent"] == {
        "site_id": "s1",
        "live_url": "https://dentist.example",
        "status": "published",
    }
    assert "https://dentist.example" in res["content"][0]["text"]
    (kw,) = published.calls
    assert kw == {"workspace_id": "ws-a", "user_id": "u1", "pocket_id": "p-s1"}


async def test_publish_still_building_does_not_claim_live(oauth, published):
    published.state["deployed"] = False
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})
    data = res["structuredContent"]
    assert data["status"] == "building" and data["live_url"] is None
    text = res["content"][0]["text"]
    assert "live at" not in text and "get_site" in text


async def test_republish_with_build_in_flight_is_not_live_yet(oauth, published):
    published.state["build_status"] = "queued"  # old version still serves meanwhile
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})
    data = res["structuredContent"]
    assert data["status"] == "building" and data["live_url"] is None
    assert data["previous_live_url"] == "https://dentist.example"
    text = res["content"][0]["text"]
    assert "is live at" not in text and "previous version" in text


async def test_publish_other_workspace_site_is_not_found(oauth, published):
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s9"})
    assert res["isError"] is True and res["content"][0]["text"] == "Site not found."
    assert published.calls == []


@pytest.mark.parametrize(
    ("exc", "needle"),
    [
        (CloudError(403, "plan.feature_denied", "Traceback boom"), "plan"),
        (CloudError(402, "credits.insufficient", "boom"), "credits"),
    ],
)
async def test_publish_refusal_is_plain_with_top_up_link(oauth, published, exc, needle):
    published.state["raise"] = exc
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})
    assert res["isError"] is True
    text = res["content"][0]["text"]
    assert needle in text.lower() and "https://os.example.test/settings/billing" in text
    assert "boom" not in json.dumps(res) and "Traceback" not in json.dumps(res)


async def test_publish_blocked_by_checks_is_plain(oauth, published):
    published.state["raise"] = PublishBlocked([{"kind": "placeholder", "message": "Lorem"}])
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})
    assert res["isError"] is True
    assert "checks" in res["content"][0]["text"]
    assert "sites.publish_blocked" not in json.dumps(res)


# --- scopes and tool shape ---------------------------------------------------------


@pytest.mark.parametrize(
    ("scopes", "tool", "args", "needed"),
    [
        (("sites:read",), "create_site", {"description": "x"}, "sites:write"),
        (("sites:read",), "edit_site", {"site_id": "s2", "instruction": "x"}, "sites:write"),
        (WRITE, "publish_site", {"site_id": "s1"}, "sites:publish"),
    ],
)
async def test_missing_write_scope_is_403(oauth, turns, published, scopes, tool, args, needed):
    r = await _post(oauth(scopes=scopes), _rpc(tool, args))
    assert r.status_code == 403
    assert r.json()["scope"] == needed
    assert f'scope="{needed}"' in r.headers["www-authenticate"]
    assert turns.calls == [] and published.calls == []


async def test_read_tools_still_need_only_read_scope(oauth):
    assert (await _post(oauth(), _rpc("list_sites"))).status_code == 200


async def test_write_tool_annotations():
    tools = {t.name: t for t in await build_mcp().list_tools()}
    hints = {
        "create_site": (False, False, False),
        "edit_site": (False, True, False),
        "publish_site": (False, True, True),
    }
    for name, expected in hints.items():
        tool = tools[name]
        assert tool.title and len(name) < 64
        a = tool.annotations
        assert (a.readOnlyHint, a.destructiveHint, a.openWorldHint) == expected
        text = f"{tool.title} {tool.description}".lower()
        assert "mcp" not in text and "plugin" not in text and "you must" not in text
    assert tools["create_site"].inputSchema["required"] == ["description"]
    assert tools["edit_site"].inputSchema["required"] == ["site_id", "instruction"]
    assert tools["publish_site"].inputSchema["required"] == ["site_id"]
