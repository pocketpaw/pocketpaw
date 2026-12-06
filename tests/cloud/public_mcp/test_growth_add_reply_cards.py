"""Public MCP ``growth_add_reply_cards``: an agent's reply targets become ``new``
reply cards marked ``origin="agent"``.

Real (mongomock) User, SocialProfile and ReplyDraft docs behind the public
endpoint, through ``growth.social.service.add_agent_reply_cards``. The token,
membership and audit seams come from ``test_public_mcp``; the users, brands and
cards from ``test_growth_today``. The in-process twin is tested beside the Growth
MCP server tests (``tests/cloud/growth/test_mcp_server.py::TestAddReplyCards``).
Mutations: ``tests/mutations/public_mcp_growth.json``.
"""

from __future__ import annotations

from datetime import timedelta

from pocketpaw_ee.cloud.growth.social.replies import check_reply, intent_url
from pocketpaw_ee.cloud.public_mcp.server import build_mcp

from tests.cloud.public_mcp import test_growth_today as today
from tests.cloud.public_mcp import test_public_mcp as base
from tests.cloud.public_mcp.test_public_mcp import _call, _post, _rpc

oauth = base.oauth
ws = today.ws
_brand, _card = today._brand, today._card
WRITE = ("growth:read", "growth:write")
TOOL = "growth_add_reply_cards"


def _c(post_id: str = "1", handle: str = "alice", **kw) -> dict:
    return {
        "post_url": f"https://x.com/{handle}/status/{post_id}",
        "author": handle,
        "gist": "How do people export CSV from their dashboards?",
        "angle": "We ship one-click CSV export.",
        **kw,
    }


async def _add(token, brand_id: str, cards: list[dict]) -> dict:
    return await _call(token, TOOL, {"brand_id": brand_id, "cards": cards})


async def _stored(**query) -> list:
    from pocketpaw_ee.cloud.models.reply_draft import ReplyDraft

    return await ReplyDraft.find(query).sort("createdAt").to_list()


async def test_happy_path_stores_an_agent_card(ws):
    bid = await _brand("ws-g", "Bakery")
    draft = "One-click CSV export lives under Settings, give it a try"
    card = _c(
        "1234567890",
        post_url="https://mobile.twitter.com/Alice_1/status/1234567890?s=20",
        author="@Alice_1",
        draft_text=draft,
    )
    res = await _add(ws(scopes=WRITE), bid, [card, _c("55", handle="bob")])

    assert res["isError"] is False
    assert res["structuredContent"] == {"added": 2, "skipped_duplicate": 0, "rejected": []}
    assert res["content"][0]["text"] == "Added 2 reply card(s)."
    first, second = await _stored(workspace="ws-g", profile=bid)
    assert (first.origin, first.status, first.platform) == ("agent", "new", "x")
    assert first.target_post_id == "1234567890"
    assert first.target_url == "https://x.com/Alice_1/status/1234567890"
    assert first.author == "Alice_1"
    assert (first.context, first.source_text) == (card["gist"], card["gist"])
    assert first.why == card["angle"]
    assert first.draft_text == draft
    assert first.intent_url == intent_url("1234567890", draft)
    assert second.draft_text == "" and second.intent_url == intent_url("55", "")


async def test_over_long_text_is_truncated_not_rejected(ws):
    bid = await _brand("ws-g", "Bakery")
    res = await _add(
        ws(scopes=WRITE), bid, [_c(gist="g" * 900, angle="a" * 900, author="@" + "u" * 100)]
    )
    assert res["structuredContent"]["added"] == 1
    (doc,) = await _stored(profile=bid)
    assert (len(doc.context), len(doc.why), doc.author) == (500, 300, "u" * 64)


async def test_bad_urls_and_missing_fields_are_rejected(ws):
    bid = await _brand("ws-g", "Bakery")
    bad = [
        "http://x.com/a/status/1",
        "https://x.com.evil.test/a/status/1",
        "https://user@x.com/a/status/1",
        "https://x.com/a/likes",
        "https://x.com/a/status/12ab",
        "https://evil.test/a/status/1",
        "",
    ]
    cards = [_c(post_url=u) for u in bad] + [
        _c("7", gist=""),
        _c("8", angle="  "),
        _c("9", author="@"),
        {"post_url": "https://x.com/a/status/10"},
    ]
    data = (await _add(ws(scopes=WRITE), bid, cards))["structuredContent"]

    assert data["added"] == 0
    assert data["rejected"] == [{"post_url": u, "reason": "bad_url"} for u in bad] + [
        {"post_url": f"https://x.com/{h}/status/{i}", "reason": "missing_field"}
        for h, i in (("alice", 7), ("alice", 8), ("alice", 9), ("a", 10))
    ]
    assert await _stored(profile=bid) == []


async def test_duplicates_stored_and_in_call_are_skipped(ws):
    bid = await _brand("ws-g", "Bakery")
    await _card("ws-g", bid, "1", timedelta(days=3))
    res = await _add(ws(scopes=WRITE), bid, [_c("1"), _c("2"), _c("2", handle="bob")])

    assert res["structuredContent"] == {"added": 1, "skipped_duplicate": 2, "rejected": []}
    assert res["content"][0]["text"] == "Added 1 reply card(s); 2 already had a card."
    assert [d.target_post_id for d in await _stored(profile=bid)] == ["1", "2"]


async def test_a_draft_failing_check_reply_is_rejected_with_its_reasons(ws):
    bid = await _brand("ws-g", "Bakery")
    bad = "We grew 312% last week — try it"
    long = "x" * 281
    data = (await _add(ws(scopes=WRITE), bid, [_c("1", draft_text=bad), _c("2", draft_text=long)]))[
        "structuredContent"
    ]

    gist = _c()["gist"]
    reasons = ["; ".join(check_reply(t, source_text=gist)) for t in (bad, long)]
    assert all(reasons)
    assert data["rejected"] == [
        {"post_url": "https://x.com/alice/status/1", "reason": reasons[0]},
        {"post_url": "https://x.com/alice/status/2", "reason": reasons[1]},
    ]
    assert data["added"] == 0


async def test_twenty_per_call(ws):
    bid = await _brand("ws-g", "Bakery")
    res = await _add(ws(scopes=WRITE), bid, [_c(str(i)) for i in range(1, 23)])

    data = res["structuredContent"]
    assert data["added"] == 20
    assert data["rejected"] == [
        {"post_url": f"https://x.com/alice/status/{i}", "reason": "too_many"} for i in (21, 22)
    ]
    assert res["content"][0]["text"] == "Added 20 reply card(s); 2 rejected."


async def test_forty_agent_cards_a_day_and_cloud_cards_do_not_count(ws):
    bid = await _brand("ws-g", "Bakery", reply_cards_per_day=5)
    for i in range(38):
        await _card("ws-g", bid, f"a{i}", timedelta(minutes=1), origin="agent")
    for i in range(5):
        await _card("ws-g", bid, f"c{i}", timedelta(minutes=1))
    await _card("ws-g", bid, "old", timedelta(days=1, hours=1), origin="agent")

    data = (await _add(ws(scopes=WRITE), bid, [_c(str(i)) for i in range(1, 5)]))[
        "structuredContent"
    ]
    assert data["added"] == 2
    assert data["rejected"] == [
        {"post_url": f"https://x.com/alice/status/{i}", "reason": "daily_cap"} for i in (3, 4)
    ]


async def test_another_workspaces_brand_is_not_found(ws):
    foreign = await _brand("ws-elsewhere", "Theirs")
    for brand_id in (foreign, "not-an-id"):
        res = await _add(ws(scopes=WRITE), brand_id, [_c()])
        assert res["isError"] is True
        assert res["content"][0]["text"] == "Brand not found."
    assert await _stored() == []


async def test_token_without_growth_write_gets_403_naming_it(ws):
    bid = await _brand("ws-g", "Bakery")
    r = await _post(ws(), _rpc(TOOL, {"brand_id": bid, "cards": [_c()]}))
    assert r.status_code == 403
    assert r.json()["scope"] == "growth:write"
    assert 'scope="growth:write"' in r.headers["www-authenticate"]
    assert await _stored() == []


async def test_user_without_growth_write_gets_a_tool_error(ws):
    bid = await _brand("ws-g", "Bakery")
    res = await _add(ws(user=ws.outsider, scopes=WRITE), bid, [_c()])
    assert res["isError"] is True
    assert "permission" in res["content"][0]["text"]
    assert await _stored() == []


async def test_tool_is_a_non_destructive_closed_world_write():
    tools = {t.name: t for t in await build_mcp().list_tools()}
    tool = tools[TOOL]
    assert tool.title
    a = tool.annotations
    assert (a.readOnlyHint, a.destructiveHint, a.openWorldHint) == (False, False, False)
    assert set(tool.inputSchema["properties"]) == {"brand_id", "cards"}
    assert set(tool.inputSchema["required"]) == {"brand_id", "cards"}
