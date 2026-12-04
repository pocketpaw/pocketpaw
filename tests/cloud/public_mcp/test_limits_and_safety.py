"""Public MCP limits (create 5/h and 20/day per caller, publish 10/day per workspace)
and the pre-publish screen (password or card fields, well-known brand names).

The daily meter is the in-memory fake from ``test_public_mcp``'s fixture; the run
path and ``publish_pocket`` are the write-tool fixtures.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pocketpaw_ee.cloud.public_mcp import limits, publish_safety

from tests.cloud.public_mcp import test_public_mcp as base
from tests.cloud.public_mcp import test_write_tools as writes
from tests.cloud.public_mcp.test_public_mcp import _call
from tests.cloud.public_mcp.test_write_tools import ALL, WRITE

oauth = base.oauth
turns = writes.turns
published = writes.published


async def _creates(token, n):
    out = []
    for _ in range(n):
        res = await _call(token, "create_site", {"description": "a bakery"})
        out.append(res.get("isError", False))
    return out


async def test_create_trips_at_five_per_hour(oauth, turns):
    token = oauth(scopes=WRITE)
    assert await _creates(token, 6) == [False] * 5 + [True]
    res = await _call(token, "create_site", {"description": "x"})
    assert "last hour" in res["content"][0]["text"] and "minutes" in res["content"][0]["text"]
    assert len(turns.calls) == 5


async def test_another_caller_has_its_own_create_budget(oauth, turns):
    await _creates(oauth(scopes=WRITE), 5)
    other = oauth("ppat_" + "c" * 30, scopes=WRITE, user_id="u7", workspace_id="ws-b")
    assert await _creates(other, 1) == [False]


async def test_create_trips_at_twenty_per_day(oauth, turns, monkeypatch):
    token = oauth(scopes=WRITE)
    hours = iter(f"2026-12-04T{h:02d}" for h in range(24))
    monkeypatch.setattr(limits, "_hour", lambda: current["h"])
    current = {"h": next(hours)}
    results = []
    for i in range(21):
        if i % 5 == 0:
            current["h"] = next(hours)
        results += await _creates(token, 1)
    assert results == [False] * 20 + [True]
    res = await _call(token, "create_site", {"description": "x"})
    assert "today" in res["content"][0]["text"] and "midnight UTC" in res["content"][0]["text"]
    # the refused daily claim gave its hourly claim back
    hour_key = ("user", "u1|ws-a|claude", "public_mcp_creates_hour", current["h"])
    assert base.METER[hour_key] == 0


async def test_publish_trips_at_ten_per_day_per_workspace(oauth, published):
    token = oauth(scopes=ALL)
    other_client = oauth("ppat_" + "e" * 30, scopes=ALL, client_id="other-app")
    errors = []
    for i in range(11):
        res = await _call(token if i % 2 else other_client, "publish_site", {"site_id": "s1"})
        errors.append(res.get("isError", False))
    assert errors == [False] * 10 + [True]
    assert len(published.calls) == 10
    res = await _call(token, "publish_site", {"site_id": "s1"})
    assert "published 10 times today" in res["content"][0]["text"]


@pytest.mark.parametrize(
    "html",
    [
        '<form><input type="password" name="pw"></form>',
        '<form><input name="cardNumber"></form>',
        '<form><input autocomplete="cc-number"></form>',
        '<form><input id="cvv"></form>',
    ],
)
async def test_publish_refuses_credential_forms(oauth, published, html):
    base.POCKETS["p-s1"] = {"engine": "html", "source": {"index.html": html}}
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})
    assert res["isError"] is True
    assert "can't be published" in res["content"][0]["text"]
    assert published.calls == []


async def test_publish_refuses_a_brand_title(oauth, published):
    base.POCKETS["p-s1"] = {
        "engine": "html",
        "source": {"index.html": "<title>PayPal - Log in</title><p>hi</p>"},
    }
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})
    assert res["isError"] is True and "paypal" in res["content"][0]["text"]
    assert published.calls == []


def test_brand_match_is_wordish():
    assert publish_safety.brand_in("wells-fargo-login") == "wells fargo"
    assert publish_safety.brand_in("Bank of Springfield") == "bank of"
    assert publish_safety.brand_in("Pineapple Bakery") is None
    assert publish_safety.brand_in("chasebakery") is None


def test_clean_page_passes():
    site = SimpleNamespace(name="Dentist", slug="dentist", url="https://dentist.example")
    pocket = {"source": {"index.html": '<form><input name="email" type="email"></form>'}}
    assert publish_safety.check(site, pocket) == []


def test_slug_or_host_brand_is_refused():
    site = SimpleNamespace(name="Login", slug="coinbase-verify", url="")
    assert publish_safety.check(site, {}) != []
    site = SimpleNamespace(name="Login", slug="x", url="https://metamask-help.example")
    assert publish_safety.check(site, {}) != []
