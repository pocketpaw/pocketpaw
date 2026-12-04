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
    assert "from this app today" in res["content"][0]["text"]
    assert "midnight UTC" in res["content"][0]["text"]
    # the refused daily claim gave its hourly claim back
    hour_key = ("user", "u1|ws-a|claude", "public_mcp_creates_hour", current["h"])
    assert base.METER[hour_key] == 0


async def test_a_new_client_does_not_reset_the_daily_create_budget(oauth, turns, monkeypatch):
    current = {"h": "2026-12-04T00"}
    monkeypatch.setattr(limits, "_hour", lambda: current["h"])
    for i in range(4):  # 20 creates, 5 an hour, one client per hour
        current["h"] = f"2026-12-04T{i:02d}"
        client = oauth("ppat_" + str(i) * 30, scopes=WRITE, client_id=f"app-{i}")
        assert await _creates(client, 5) == [False] * 5
    current["h"] = "2026-12-04T09"
    fresh = oauth("ppat_" + "f" * 30, scopes=WRITE, client_id="brand-new-dcr-client")
    res = await _call(fresh, "create_site", {"description": "x"})
    assert res["isError"] is True and "from connected apps today" in res["content"][0]["text"]
    assert len(turns.calls) == 20


async def test_edit_trips_at_twenty_per_hour(oauth, turns):
    token = oauth(scopes=WRITE)
    errors = []
    for _ in range(21):
        res = await _call(token, "edit_site", {"site_id": "s2", "instruction": "bigger logo"})
        errors.append(res.get("isError", False))
    assert errors == [False] * 20 + [True]
    assert "edited sites 20 times" in res["content"][0]["text"]


async def test_a_bogus_site_id_does_not_spend_the_publish_quota(oauth, published):
    token = oauth(scopes=ALL)
    for _ in range(12):
        res = await _call(token, "publish_site", {"site_id": "nope"})
        assert "not found" in res["content"][0]["text"]
    assert not any(k[2] == "public_mcp_publishes_day" for k in base.METER)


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


async def _publish_page(oauth, html, name=None):
    base.POCKETS["p-s1"] = {"engine": "html", "source": {"index.html": html}}
    if name is not None:
        base.POCKETS["p-s1"]["name"] = name
    return await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})


@pytest.mark.parametrize(
    "html",
    [
        '<form><input type="password" name="pw"></form>',
        '<form><input name="cardNumber"></form>',
        '<form><input name="card-number"></form>',
        '<form><input autocomplete="cc-number"></form>',
        '<form><input autocomplete="cc-csc"></form>',
        '<form><input id="cvv"></form>',
    ],
)
async def test_publish_refuses_credential_forms(oauth, published, html):
    res = await _publish_page(oauth, html)
    assert res["isError"] is True
    assert "can't be published" in res["content"][0]["text"]
    assert published.calls == []


async def test_publish_refuses_a_brand_with_a_foreign_form(oauth, published):
    html = (
        "<title>PayPal - Confirm your account</title>"
        '<form action="https://collect.example.net/x"><input type="email" name="email"></form>'
    )
    res = await _publish_page(oauth, html)
    assert res["isError"] is True and "paypal" in res["content"][0]["text"]
    assert published.calls == []


async def test_publish_refuses_a_brand_in_body_text_with_a_password(oauth, published):
    res = await _publish_page(
        oauth, '<h1>Sign in to Coinbase</h1><form><input type="password"></form>'
    )
    assert res["isError"] is True and "coinbase" in res["content"][0]["text"]


@pytest.mark.parametrize(
    ("name", "html"),
    [
        ("Apple Valley Dental", '<title>Apple Valley Dental</title><form><input name="email">'),
        ("Chase Miller Plumbing", "<h1>Chase Miller Plumbing</h1><p>Call us.</p>"),
        ("Cards", '<form><input id="business-card" name="business-card"></form>'),
        ("Contact", '<form action="https://formspree.io/f/x"><input name="email"></form>'),
    ],
)
async def test_honest_sites_publish(oauth, published, name, html):
    res = await _publish_page(oauth, html, name=name)
    assert res.get("isError") is not True, res
    assert len(published.calls) == 1


async def test_a_missing_pocket_fails_closed(oauth, published):
    base.POCKETS["p-s1"] = None
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})
    assert res["isError"] is True and "couldn't check this site" in res["content"][0]["text"]
    assert published.calls == []


async def test_an_unreadable_build_fails_closed(oauth, published, monkeypatch):
    def boom(*a, **kw):
        raise OSError("artifact store down")

    monkeypatch.setattr("pocketpaw_ee.sites.verify._served_files", boom)
    res = await _call(oauth(scopes=ALL), "publish_site", {"site_id": "s1"})
    assert res["isError"] is True and "couldn't check this site" in res["content"][0]["text"]
    assert published.calls == []


def test_brand_match_is_wordish():
    assert publish_safety.brand_in("wells-fargo-login") == "wells fargo"
    assert publish_safety.brand_in("Bank of Springfield") == "bank of"
    assert publish_safety.brand_in("Pineapple Bakery") is None
    assert publish_safety.brand_in("chasebakery") is None


def test_slug_or_host_brand_with_a_foreign_form_is_refused():
    form = {"source": {"index.html": '<form action="https://x.example/p"><input></form>'}}
    site = SimpleNamespace(name="Login", slug="coinbase-verify", url="", pocket_id="p")
    assert publish_safety.check(site, form) != []
    site = SimpleNamespace(
        name="Login", slug="x", url="https://metamask-help.example", pocket_id="p"
    )
    assert publish_safety.check(site, form) != []
    site = SimpleNamespace(name="Login", slug="coinbase-verify", url="", pocket_id="p")
    assert publish_safety.check(site, {"source": {"index.html": "<p>hi</p>"}}) == []


async def test_publish_pocket_runs_the_screen_on_the_pocket_it_reads(monkeypatch):
    """The real publish runs ``screen`` on its own pocket read, before any build."""
    from pocketpaw_ee.sites import service as sites_service

    async def plan_ok(workspace_id):
        return None

    seen = []

    async def pocket(pocket_id, user_id):
        return {"engine": "html", "source": {"index.html": "<p>v2</p>"}}

    async def refuse(p):
        seen.append(p)
        raise publish_safety.PublishUnsafe("no")

    monkeypatch.setattr(sites_service, "require_sites_plan", plan_ok)
    monkeypatch.setattr("pocketpaw_ee.cloud.pockets.service.get", pocket)
    with pytest.raises(publish_safety.PublishUnsafe):
        await sites_service.publish_pocket(
            workspace_id="ws-a", user_id="u1", pocket_id="p1", screen=refuse
        )
    assert seen == [{"engine": "html", "source": {"index.html": "<p>v2</p>"}}]
