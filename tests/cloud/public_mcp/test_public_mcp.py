"""Public MCP endpoint: bearer checks, protected-resource metadata, read tools.

Tokens are stored straight into a tmp-backed OAuth server with the fields the
OAuth side stamps (``resource``, ``scopes``, ``user_id``). The sites service is
monkeypatched, so no Mongo is needed.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud.public_mcp import auth as mcp_auth
from pocketpaw_ee.cloud.public_mcp.results import tool_result
from pocketpaw_ee.cloud.public_mcp.server import PublicMcpDispatch, build_mcp
from pocketpaw_ee.sites.dto import SiteResponse

from pocketpaw.api.oauth2.models import OAuthToken
from pocketpaw.api.oauth2.server import AuthorizationServer
from pocketpaw.api.oauth2.storage import OAuthStorage

BASE = "https://api.example.test"
RESOURCE = f"{BASE}/mcp"
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _site(id_: str, name: str, **kw) -> SiteResponse:
    kw.setdefault("deployed", False)
    return SiteResponse(
        id=id_, pocket_id=f"p-{id_}", name=name, script_name="s", signed_key="SECRET-KEY", **kw
    )


SITES = {
    "ws-a": [
        _site("s2", "Bakery", deployed=True, url="https://bakery.example"),
        _site("s1", "Dentist", build_status="failed", build_reason="deploy_failed:boom"),
    ],
    "ws-b": [_site("s9", "Other tenant")],
}


@pytest.fixture
def oauth(monkeypatch, tmp_path):
    server = AuthorizationServer(OAuthStorage(persist_path=tmp_path / "tokens.json"))
    monkeypatch.setattr("pocketpaw.api.oauth2.server._server", server)
    monkeypatch.setenv("POCKETPAW_PUBLIC_BASE_URL", BASE)
    monkeypatch.setenv("POCKETPAW_FRONTEND_BASE_URL", "https://os.example.test")

    async def fake_list(workspace_id):
        return SITES.get(workspace_id, [])

    monkeypatch.setattr("pocketpaw_ee.sites.service.list_for_workspace", fake_list)

    def mint(
        token="ppat_" + "a" * 30,
        *,
        resource=RESOURCE,
        scopes=("sites:read",),
        user_id="u1",
        workspace_id="ws-a",
    ):
        tok = OAuthToken(
            access_token=token,
            refresh_token=token + "r",
            client_id="claude",
            scope=" ".join(scopes),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        if resource is not None:
            tok.resource = resource
        tok.scopes = list(scopes)
        tok.user_id = user_id
        tok.workspace_id = workspace_id
        server.storage.store_token(tok)
        return token

    return mint


async def _inner(scope, receive, send):
    await send({"type": "http.response.start", "status": 299, "headers": []})
    await send({"type": "http.response.body", "body": b"inner"})


def _client():
    return AsyncClient(transport=ASGITransport(app=PublicMcpDispatch(_inner)), base_url=BASE)


async def _call(token, name, args=None):
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": args or {}},
    }
    async with _client() as c:
        r = await c.post("/mcp", headers={**HEADERS, "Authorization": f"Bearer {token}"}, json=body)
    assert r.status_code == 200, r.text
    return r.json()["result"]


async def test_list_sites_happy_path_and_audit(oauth, caplog):
    token = oauth()
    with caplog.at_level(logging.INFO, logger="pocketpaw_ee.cloud.public_mcp.audit"):
        res = await _call(token, "list_sites")
    sites = res["structuredContent"]["sites"]
    assert [s["id"] for s in sites] == ["s2", "s1"]
    assert sites[0] == {
        "id": "s2",
        "name": "Bakery",
        "status": "published",
        "preview_url": "https://os.example.test/sites/s2",
        "live_url": "https://bakery.example",
    }
    assert sites[1]["status"] == "failed" and sites[1]["live_url"] is None
    assert res["content"][0]["type"] == "text" and "2 site(s)" in res["content"][0]["text"]
    assert "SECRET-KEY" not in json.dumps(res)
    audit = [r.getMessage() for r in caplog.records if r.name.endswith(".audit")]
    assert audit == ["public_mcp tool=list_sites workspace=ws-a client=claude result=ok"]
    assert token not in caplog.text


async def test_get_site_happy_path(oauth):
    res = await _call(oauth(), "get_site", {"site_id": "s1"})
    data = res["structuredContent"]
    assert data["status"] == "failed"
    assert data["build_error"] == "The last build failed."
    assert "deploy_failed" not in json.dumps(res)


async def test_get_site_other_workspace_is_not_found(oauth):
    res = await _call(oauth(), "get_site", {"site_id": "s9"})
    assert res["isError"] is True
    assert res["content"][0]["text"] == "Site not found."
    assert "forbidden" not in json.dumps(res).lower()


async def test_open_in_paw_os(oauth):
    token = oauth()
    res = await _call(token, "open_in_paw_os")
    assert res["structuredContent"] == {"url": "https://os.example.test/sites"}
    res = await _call(token, "open_in_paw_os", {"site_id": "s2"})
    assert res["structuredContent"]["url"] == "https://os.example.test/sites/s2"
    res = await _call(token, "open_in_paw_os", {"site_id": "s9"})
    assert res["isError"] is True


async def test_workspace_falls_back_to_users_current_workspace(oauth, monkeypatch):
    async def fake_ws(user_id):
        assert user_id == "u7"
        return "ws-b"

    monkeypatch.setattr(mcp_auth, "_user_workspace", fake_ws)
    res = await _call(oauth(user_id="u7", workspace_id=None), "list_sites")
    assert [s["id"] for s in res["structuredContent"]["sites"]] == ["s9"]


def _challenge(r):
    assert r.status_code == 401
    www = r.headers["www-authenticate"]
    assert www.startswith("Bearer ")
    assert f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp"' in www
    assert 'scope="sites:read"' in www


async def test_no_token_is_401_with_resource_metadata(oauth):
    async with _client() as c:
        _challenge(await c.post("/mcp", headers=HEADERS, json={}))
        _challenge(
            await c.post("/mcp", headers={**HEADERS, "Authorization": "Bearer ppat_nope"}, json={})
        )


@pytest.mark.parametrize("resource", [None, "https://elsewhere.test/mcp", BASE])
async def test_wrong_or_missing_resource_is_401(oauth, resource):
    token = oauth(resource=resource)
    async with _client() as c:
        r = await c.post("/mcp", headers={**HEADERS, "Authorization": f"Bearer {token}"}, json={})
    _challenge(r)
    assert token not in r.text


async def test_token_without_user_is_401(oauth):
    token = oauth(user_id=None)
    async with _client() as c:
        _challenge(
            await c.post("/mcp", headers={**HEADERS, "Authorization": f"Bearer {token}"}, json={})
        )


async def test_missing_scope_is_403_naming_scope(oauth):
    token = oauth(scopes=("sites:write",))
    async with _client() as c:
        r = await c.post("/mcp", headers={**HEADERS, "Authorization": f"Bearer {token}"}, json={})
    assert r.status_code == 403
    assert r.json()["scope"] == "sites:read"
    assert "sites:read" in r.json()["error_description"]
    assert 'scope="sites:read"' in r.headers["www-authenticate"]


async def test_protected_resource_metadata(oauth):
    async with _client() as c:
        r = await c.get("/.well-known/oauth-protected-resource/mcp")
    assert r.status_code == 200
    assert r.json() == {
        "resource": RESOURCE,
        "authorization_servers": [BASE],
        "scopes_supported": ["sites:read", "sites:write", "sites:publish"],
        "bearer_methods_supported": ["header"],
        "resource_name": "Paw Sites",
    }


async def test_other_paths_pass_through(oauth):
    async with _client() as c:
        for path in ("/api/v1/sites", "/mcpx", "/.well-known/oauth-protected-resource"):
            assert (await c.get(path)).status_code == 299


async def test_every_tool_is_read_only_with_title():
    tools = {t.name: t for t in await build_mcp().list_tools()}
    assert set(tools) == {"list_sites", "get_site", "open_in_paw_os"}
    for tool in tools.values():
        assert tool.title
        assert tool.description and "you must" not in tool.description.lower()
        a = tool.annotations
        assert (a.readOnlyHint, a.destructiveHint, a.openWorldHint) == (True, False, False)
    assert tools["get_site"].inputSchema["required"] == ["site_id"]
    assert "required" not in tools["open_in_paw_os"].inputSchema
    assert "ctx" not in json.dumps([t.inputSchema for t in tools.values()])


def test_tool_result_shape():
    r = tool_result("Two sites.", {"sites": []})
    assert r.content[0].type == "text" and r.content[0].text == "Two sites."
    assert r.structuredContent == {"sites": []}
    assert not r.isError
