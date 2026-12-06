"""Catalog commands on the public door: each limited call spends its meter once.

A public catalog command claims its declared ``Limit`` inside ``run_command``,
not through ``server._call`` / ``limits.PRECHECKED``, so a regression that
claims it twice (or not at all) shows here as a meter count other than 1. The
door's audit stays the one ``_AuditedMcp`` record per call. Harness and
fixtures come from ``test_public_mcp`` and ``test_growth_today``.
"""

from __future__ import annotations

from tests.cloud.public_mcp import test_growth_today as today
from tests.cloud.public_mcp import test_public_mcp as base
from tests.cloud.public_mcp.test_public_mcp import _call

oauth = base.oauth
ws = today.ws
WRITE = ("growth:read", "growth:write")
CARD = {"post_url": "https://x.com/alice/status/1", "author": "a", "gist": "g", "angle": "a"}


def _spent(meter: str) -> list[int]:
    return [n for key, n in base.METER.items() if key[2] == meter]


async def test_one_watch_list_call_spends_the_meter_once(ws):
    bid = await today._brand("ws-g", "Bakery")
    res = await _call(ws(scopes=WRITE), "growth_update_watch_list", {"brand_id": bid})
    assert res["isError"] is False
    assert _spent("public_mcp_watch_edits_hour") == [1]
    assert [(a["tool_name"], a["status"]) for a in base.AUDIT] == [
        ("growth_update_watch_list", "ok")
    ]


async def test_one_reply_cards_call_spends_the_meter_once(ws):
    bid = await today._brand("ws-g", "Bakery")
    res = await _call(
        ws(scopes=WRITE), "growth_add_reply_cards", {"brand_id": bid, "cards": [CARD]}
    )
    assert res["isError"] is False
    assert _spent("public_mcp_reply_cards_hour") == [1]


async def test_reply_cards_ten_calls_an_hour_per_caller(ws):
    bid = await today._brand("ws-g", "Bakery")
    token = ws(scopes=WRITE)
    errors = []
    for _ in range(11):
        res = await _call(token, "growth_add_reply_cards", {"brand_id": bid, "cards": []})
        errors.append(res["isError"])
    assert errors == [False] * 10 + [True]
    text = res["content"][0]["text"]
    assert "10 times" in text and "last hour" in text and "minutes" in text


async def test_read_command_spends_nothing(ws):
    await today._brand("ws-g", "Bakery")
    assert (await _call(ws(), "growth_get_today"))["isError"] is False
    assert base.METER == {}


async def test_tools_list_is_sorted_by_name_over_rpc(ws):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    r = await base._post(ws(), body)
    names = [t["name"] for t in r.json()["result"]["tools"]]
    assert names == sorted(names) and "growth_get_today" in names and "list_sites" in names


async def test_public_malformed_card_is_rejected_alone(ws):
    bid = await today._brand("ws-g", "Bakery")
    bad = {**CARD, "post_url": "https://x.com/alice/status/2", "author": 5}
    good = {**CARD, "post_url": "https://x.com/alice/status/3"}
    res = await _call(
        ws(scopes=WRITE),
        "growth_add_reply_cards",
        {"brand_id": bid, "cards": [CARD, bad, "x", good]},
    )
    data = res["structuredContent"]
    assert data["added"] == 2 and len(data["rejected"]) == 2
