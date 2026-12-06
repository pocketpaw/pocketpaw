"""Public MCP ``growth_get_today`` and the Growth scopes.

Real (mongomock) User, SocialProfile and ReplyDraft docs behind the public
endpoint; the token, membership and audit seams come from ``test_public_mcp``.
The service-level 14-day window and the in-process twin live beside the Growth
MCP server tests (``tests/cloud/growth/test_mcp_server.py``).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pocketpaw_ee.cloud.public_mcp.server import build_mcp

from tests.cloud.public_mcp import test_public_mcp as base
from tests.cloud.public_mcp.test_public_mcp import _call, _client, _post, _rpc

oauth = base.oauth
GROWTH = ("growth:read",)


async def _user(email: str, workspace: str) -> str:
    from pocketpaw_ee.cloud.models.user import User, WorkspaceMembership

    doc = User(
        email=email,
        hashed_password="x",
        is_active=True,
        is_verified=True,
        active_workspace=workspace,
        workspaces=[WorkspaceMembership(workspace=workspace, role="member")],
    )
    await doc.insert()
    return str(doc.id)


async def _brand(workspace: str, name: str, **kw) -> str:
    from pocketpaw_ee.cloud.models.social_profile import SocialProfile

    doc = SocialProfile(workspace=workspace, company_name=name, **kw)
    await doc.insert()
    return str(doc.id)


async def _card(workspace: str, profile: str, post_id: str, age: timedelta, **kw) -> None:
    from pocketpaw_ee.cloud.models.reply_draft import ReplyDraft

    doc = ReplyDraft(workspace=workspace, profile=profile, target_post_id=post_id, **kw)
    await doc.insert()
    when = datetime.now(UTC) - age
    await ReplyDraft.get_pymongo_collection().update_one(
        {"_id": doc.id}, {"$set": {"createdAt": when}}
    )


@pytest.fixture
async def ws(mongo_db, oauth, monkeypatch):
    """A member of ``ws-g`` (and an outsider whose User doc is not), each with a
    token for ``ws-g``."""
    member = await _user("m@growth.test", "ws-g")
    outsider = await _user("o@growth.test", "ws-elsewhere")
    monkeypatch.setitem(base.MEMBERS, member, ("ws-g", {"ws-g"}))
    monkeypatch.setitem(base.MEMBERS, outsider, ("ws-g", {"ws-g"}))

    def mint(user=member, scopes=GROWTH, n="a"):
        return oauth("ppat_" + n * 30, scopes=scopes, user_id=user, workspace_id="ws-g")

    mint.member, mint.outsider = member, outsider
    return mint


# --- metadata and scopes -----------------------------------------------------------


async def test_metadata_lists_growth_scopes(oauth):
    async with _client() as c:
        prm = (await c.get("/.well-known/oauth-protected-resource/mcp")).json()
    assert {"growth:read", "growth:write"} <= set(prm["scopes_supported"])

    from pocketpaw.api.v1.oauth2 import SCOPE_WORDS

    assert (
        SCOPE_WORDS["growth:read"].lower()
        == "read your growth brands, prospects, drafts and reply cards"
    )
    assert SCOPE_WORDS["growth:write"].lower() == (
        "add prospects, drafts and reply cards, and edit who you watch"
    )


async def test_token_without_growth_read_gets_403_naming_it(ws):
    r = await _post(ws(scopes=("sites:read",)), _rpc("growth_get_today"))
    assert r.status_code == 403
    assert r.json()["scope"] == "growth:read"
    assert 'scope="growth:read"' in r.headers["www-authenticate"]


async def test_growth_only_token_reads_growth_but_not_sites(ws):
    await _brand("ws-g", "Bakery")
    token = ws()
    assert (await _call(token, "growth_get_today"))["isError"] is False
    r = await _post(token, _rpc("list_sites"))
    assert r.status_code == 403 and r.json()["scope"] == "sites:read"


# --- the tool ----------------------------------------------------------------------


async def test_no_brands_is_an_empty_list(ws):
    res = await _call(ws(), "growth_get_today")
    assert res["structuredContent"] == {"brands": []}
    assert "no Growth brands" in res["content"][0]["text"]


async def test_one_brand_returns_full_detail(ws):
    bid = await _brand(
        "ws-g",
        "Bakery",
        reply_watch_handles=["levelsio"],
        reply_queries=["sourdough"],
        reply_cards_per_day=7,
    )
    await _card("ws-g", bid, "p1", timedelta(minutes=1), target_url="https://x.com/a/1", author="a")
    await _card("ws-g", bid, "p2", timedelta(days=3), status="posted")
    await _card("ws-elsewhere", "other", "p9", timedelta(minutes=1))

    data = (await _call(ws(), "growth_get_today"))["structuredContent"]
    assert data["brands"] == [{"id": bid, "name": "Bakery"}]
    assert data["brand"] == {
        "id": bid,
        "name": "Bakery",
        "watch": {"handles": ["levelsio"], "searches": ["sourdough"], "cards_per_day": 7},
        "today": [
            {"target_url": "https://x.com/a/1", "author": "a", "status": "new", "origin": "cloud"}
        ],
        "recent_target_post_ids": ["p1", "p2"],
    }
    assert "note" not in data


async def test_several_brands_no_id_lists_with_note(ws):
    a = await _brand("ws-g", "Bakery")
    b = await _brand("ws-g", "Dentist")
    res = await _call(ws(), "growth_get_today")
    data = res["structuredContent"]
    assert data["brands"] == [{"id": a, "name": "Bakery"}, {"id": b, "name": "Dentist"}]
    assert "brand" not in data and "brand_id" in data["note"]
    assert "brand_id" in res["content"][0]["text"]

    picked = (await _call(ws(n="b"), "growth_get_today", {"brand_id": b}))["structuredContent"]
    assert picked["brand"]["id"] == b and picked["brand"]["today"] == []


async def test_another_workspaces_brand_is_not_found(ws):
    await _brand("ws-g", "Mine")
    foreign = await _brand("ws-elsewhere", "Theirs")
    for brand_id in (foreign, "not-an-id"):
        res = await _call(ws(), "growth_get_today", {"brand_id": brand_id})
        assert res["isError"] is True
        assert res["content"][0]["text"] == "Brand not found."


async def test_user_without_growth_read_gets_a_tool_error(ws):
    await _brand("ws-g", "Bakery")
    res = await _call(ws(user=ws.outsider), "growth_get_today")
    assert res["isError"] is True
    assert "permission" in res["content"][0]["text"]
    assert "Bakery" not in str(res)


async def test_tool_is_read_only_with_title_and_no_workspace_input():
    tools = {t.name: t for t in await build_mcp().list_tools()}
    tool = tools["growth_get_today"]
    assert tool.title
    a = tool.annotations
    assert (a.readOnlyHint, a.destructiveHint, a.openWorldHint) == (True, False, False)
    assert set(tool.inputSchema["properties"]) == {"brand_id"}
    assert "required" not in tool.inputSchema
