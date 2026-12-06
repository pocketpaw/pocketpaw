"""Public MCP ``growth_update_watch_list``: an agent edits the X handles and saved
searches a Growth brand watches for reply cards.

Real (mongomock) User and SocialProfile docs behind the public endpoint, through
``growth.social.service.update_agent_watch_list``. The token, membership, meter and
audit seams come from ``test_public_mcp``; users and brands from
``test_growth_today``. The in-process twin is tested beside the Growth MCP server
tests (``tests/cloud/growth/test_mcp_server.py::TestUpdateWatchList``).
Mutations: ``tests/mutations/public_mcp_growth.json``.
"""

from __future__ import annotations

from pocketpaw_ee.cloud.public_mcp.server import build_mcp

from tests.cloud.public_mcp import test_growth_today as today
from tests.cloud.public_mcp import test_public_mcp as base
from tests.cloud.public_mcp.test_public_mcp import _call, _post, _rpc

oauth = base.oauth
ws = today.ws
_brand = today._brand
WRITE = ("growth:read", "growth:write")
TOOL = "growth_update_watch_list"


async def _update(token, brand_id: str, **lists) -> dict:
    return await _call(token, TOOL, {"brand_id": brand_id, **lists})


async def _stored(brand_id: str) -> tuple[list[str], list[str]]:
    from beanie import PydanticObjectId
    from pocketpaw_ee.cloud.models.social_profile import SocialProfile

    doc = await SocialProfile.get(PydanticObjectId(brand_id))
    return doc.reply_watch_handles, doc.reply_queries


async def test_adds_and_removes_removes_first_with_dedup(ws):
    bid = await _brand(
        "ws-g", "Bakery", reply_watch_handles=["Levelsio", "bob"], reply_queries=["csv export"]
    )
    res = await _update(
        ws(scopes=WRITE),
        bid,
        remove_handles=["levelsio", "nobody"],
        add_handles=["@Carol", "BOB", "levelsio", "carol"],
        remove_searches=["csv export"],
        add_searches=["  sourdough  ", "", "csv export", "sourdough"],
    )

    assert res["isError"] is False
    data = res["structuredContent"]
    # removes ran first, so "levelsio" is re-added at the end; "BOB" dedups on the
    # kept "bob" and "carol" on the "@Carol" just added.
    assert data == {
        "handles": ["bob", "carol", "levelsio"],
        "searches": ["sourdough", "csv export"],
        "over_cap": [],
        "invalid": [],
    }
    assert res["content"][0]["text"] == "Watching 3 handles and 2 searches."
    assert await _stored(bid) == (data["handles"], data["searches"])


async def test_existing_mixed_case_handles_are_kept_as_stored(ws):
    bid = await _brand("ws-g", "Bakery", reply_watch_handles=["Levelsio"])
    data = (await _update(ws(scopes=WRITE), bid, add_handles=["LEVELSIO"]))["structuredContent"]
    assert data["handles"] == ["Levelsio"]


async def test_invalid_handles_and_searches_are_reported_not_saved(ws):
    bid = await _brand("ws-g", "Bakery")
    long = "q" * 201
    res = await _update(
        ws(scopes=WRITE),
        bid,
        add_handles=["@Foo", "has space", "x" * 16, "@", "ok_1"],
        add_searches=["q" * 200, long],
    )

    data = res["structuredContent"]
    assert data["handles"] == ["foo", "ok_1"]
    assert data["searches"] == ["q" * 200]
    assert data["invalid"] == ["has space", "x" * 16, "@", long]
    assert data["over_cap"] == []
    assert res["content"][0]["text"] == "Watching 2 handles and 1 searches; 4 invalid."
    assert await _stored(bid) == (["foo", "ok_1"], ["q" * 200])


async def test_fifty_handles_and_five_searches_cap(ws):
    bid = await _brand(
        "ws-g",
        "Bakery",
        reply_watch_handles=[f"h{i}" for i in range(48)],
        reply_queries=["a", "b", "c", "d"],
    )
    res = await _update(
        ws(scopes=WRITE),
        bid,
        add_handles=["new1", "new2", "new3", "new4", "h1"],
        add_searches=["e", "f", "g"],
    )

    data = res["structuredContent"]
    assert data["handles"] == [f"h{i}" for i in range(48)] + ["new1", "new2"]
    assert data["searches"] == ["a", "b", "c", "d", "e"]
    assert data["over_cap"] == ["new3", "new4", "f", "g"]
    assert res["content"][0]["text"] == "Watching 50 handles and 5 searches; 4 over the cap."
    handles, searches = await _stored(bid)
    assert (len(handles), len(searches)) == (50, 5)


async def test_a_remove_makes_room_under_the_cap(ws):
    bid = await _brand("ws-g", "Bakery", reply_watch_handles=[f"h{i}" for i in range(50)])
    data = (await _update(ws(scopes=WRITE), bid, remove_handles=["h0"], add_handles=["new"]))[
        "structuredContent"
    ]
    assert data["handles"][-1] == "new" and len(data["handles"]) == 50
    assert data["over_cap"] == []


async def test_ten_calls_an_hour_per_caller(ws):
    bid = await _brand("ws-g", "Bakery")
    token = ws(scopes=WRITE)
    errors = []
    for i in range(11):
        res = await _update(token, bid, add_handles=[f"h{i}"])
        errors.append(res["isError"])
    assert errors == [False] * 10 + [True]
    text = res["content"][0]["text"]
    assert "10 times" in text and "last hour" in text and "minutes" in text
    handles, _ = await _stored(bid)
    assert handles == [f"h{i}" for i in range(10)]


async def test_another_workspaces_brand_is_not_found(ws):
    foreign = await _brand("ws-elsewhere", "Theirs")
    for brand_id in (foreign, "not-an-id", ""):
        res = await _update(ws(scopes=WRITE), brand_id, add_handles=["foo"])
        assert res["isError"] is True
        assert res["content"][0]["text"] == "Brand not found."
    assert await _stored(foreign) == ([], [])


async def test_empty_brand_id_never_edits_the_default_brand(ws):
    bid = await _brand("ws-g", "Bakery")
    res = await _update(ws(scopes=WRITE), "", add_handles=["foo"])
    assert res["content"][0]["text"] == "Brand not found."
    assert await _stored(bid) == ([], [])


async def test_token_without_growth_write_gets_403_naming_it(ws):
    bid = await _brand("ws-g", "Bakery")
    r = await _post(ws(), _rpc(TOOL, {"brand_id": bid, "add_handles": ["foo"]}))
    assert r.status_code == 403
    assert r.json()["scope"] == "growth:write"
    assert 'scope="growth:write"' in r.headers["www-authenticate"]
    assert await _stored(bid) == ([], [])


async def test_user_without_growth_write_gets_a_tool_error(ws):
    bid = await _brand("ws-g", "Bakery")
    res = await _update(ws(user=ws.outsider, scopes=WRITE), bid, add_handles=["foo"])
    assert res["isError"] is True
    assert "permission" in res["content"][0]["text"]
    assert await _stored(bid) == ([], [])


async def test_tool_is_a_destructive_closed_world_write():
    tools = {t.name: t for t in await build_mcp().list_tools()}
    tool = tools[TOOL]
    assert tool.title
    a = tool.annotations
    # Like edit_site: a remove drops saved entries.
    assert (a.readOnlyHint, a.destructiveHint, a.openWorldHint) == (False, True, False)
    assert set(tool.inputSchema["properties"]) == {
        "brand_id",
        "add_handles",
        "remove_handles",
        "add_searches",
        "remove_searches",
    }
    assert set(tool.inputSchema["required"]) == {"brand_id"}
