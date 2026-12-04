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
from pocketpaw_ee.cloud._core.errors import CloudError, DailyTurnLimitError
from pocketpaw_ee.cloud.public_mcp import agent_run
from pocketpaw_ee.cloud.public_mcp.server import build_mcp
from pocketpaw_ee.sites.publish_gate import PublishBlocked

from tests.cloud.public_mcp import test_public_mcp as base
from tests.cloud.public_mcp.test_public_mcp import SITES, _call, _post, _rpc, _site

oauth = base.oauth  # the read tests' token fixture

WRITE = ("sites:read", "sites:write")
ALL = ("sites:read", "sites:write", "sites:publish")


@pytest.fixture
def turns(monkeypatch):
    """Records every started turn. The first create mints a draft site in the
    turn's session, the way the agent's create tool does mid-run."""
    calls: list[dict] = []
    state = {"mint": True, "raise": None}

    async def fake_session(ctx, workspace_id, body):
        return SimpleNamespace(id=f"sess-{len(calls) + 1}")

    async def fake_turn(scope, scope_id, body, user_id, workspace_id):
        calls.append(
            {
                "scope": scope,
                "scope_id": scope_id,
                "body": body,
                "user": user_id,
                "ws": workspace_id,
            }
        )
        if state["raise"] is not None:
            raise state["raise"]
        if state["mint"] and not body.surface_meta:
            SITES[workspace_id].insert(
                0,
                _site(
                    "s-new",
                    "Bakery v2",
                    generation="generating",
                    generation_session_id=scope_id,
                ),
            )

    monkeypatch.setattr("pocketpaw_ee.cloud.sessions.service.create", fake_session)
    monkeypatch.setattr("pocketpaw_ee.cloud.chat.agent_router.start_agent_turn", fake_turn)
    monkeypatch.setattr(agent_run, "MINT_POLL_S", 0.01)
    saved = list(SITES["ws-a"])
    yield SimpleNamespace(calls=calls, state=state)
    SITES["ws-a"][:] = saved


# --- create_site -------------------------------------------------------------------


async def test_create_returns_building_quickly_with_site_id(oauth, turns):
    started = time.monotonic()
    res = await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery site"})
    assert time.monotonic() - started < 5
    data = res["structuredContent"]
    assert data == {"site_id": "s-new", "status": "building"}
    assert "get_site" in res["content"][0]["text"]
    call = turns.calls[0]
    assert call["scope"] == "session" and call["scope_id"] == "sess-1"
    assert call["body"].content.endswith("A bakery site")
    assert call["body"].surface == "sites" and call["body"].surface_meta == {}
    assert (call["user"], call["ws"]) == ("u1", "ws-a")


async def test_create_with_name_puts_it_in_the_prompt(oauth, turns):
    await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery", "name": "Crumb"})
    assert "Crumb" in turns.calls[0]["body"].content


async def test_create_reports_building_when_site_not_minted_yet(oauth, turns, monkeypatch):
    turns.state["mint"] = False
    monkeypatch.setattr(agent_run, "MINT_WAIT_S", 0.05)
    res = await _call(oauth(scopes=WRITE), "create_site", {"description": "A bakery"})
    assert not res.get("isError")
    assert res["structuredContent"] == {"site_id": None, "status": "building"}
    assert "list_sites" in res["content"][0]["text"]


async def test_get_site_reads_generating_draft_as_building(oauth, turns):
    token = oauth(scopes=WRITE)
    await _call(token, "create_site", {"description": "A bakery"})
    res = await _call(token, "get_site", {"site_id": "s-new"})
    assert res["structuredContent"]["status"] == "building"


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
    state = {"raise": None, "deployed": True}

    async def fake_publish(**kw):
        calls.append(kw)
        if state["raise"] is not None:
            raise state["raise"]
        return SimpleNamespace(url="https://dentist.example", deployed=state["deployed"])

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
    assert res["structuredContent"] == {"site_id": "s1", "live_url": None, "status": "building"}
    text = res["content"][0]["text"]
    assert "live at" not in text and "get_site" in text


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
        "edit_site": (False, False, False),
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
