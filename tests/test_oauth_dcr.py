# Tests for third-party MCP client onboarding: RFC 7591 dynamic registration
# (POST /api/v1/oauth/register), client ID metadata documents (CIMD) and the
# untrusted-client gates on authorize/consent (resource bound to <issuer>/mcp,
# MCP scopes only, checked against MCP_SCOPES not the stored list, sites scopes
# by default). Mutations in
# tests/mutations/oauth_gates.json are expected to fail a test here.

import asyncio
import base64
import hashlib
import json
import re
import secrets
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import pocketpaw.api.oauth2.clients as clients_mod
import pocketpaw.api.oauth2.storage as storage_mod
import pocketpaw.api.v1.oauth2 as route_mod
from pocketpaw.api.oauth2.models import OAuthClient
from pocketpaw.api.oauth2.server import AuthorizationServer
from pocketpaw.api.oauth2.storage import OAuthStorage
from pocketpaw.api.v1.oauth2 import router
from pocketpaw.security.safe_fetch import BlockedURLError, FetchResult

ISSUER = "https://api.example.test"
MCP = ISSUER + "/mcp"
CIMD_URL = "https://app.example.com/oauth/client.json"
CB = "https://app.example.com/cb"


def _pkce():
    v = secrets.token_urlsafe(32)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


@pytest.fixture
def server(tmp_path, monkeypatch):
    import pocketpaw.api.oauth2.server as mod

    srv = AuthorizationServer(OAuthStorage(persist_path=tmp_path / "oauth_tokens.json"))
    monkeypatch.setattr(mod, "_server", srv)
    monkeypatch.setenv("POCKETPAW_PUBLIC_BASE_URL", ISSUER)
    monkeypatch.setattr(route_mod, "_dcr_limiter", None)
    clients_mod._cimd_cache.clear()
    from pocketpaw.security.rate_limiter import api_limiter, auth_limiter

    auth_limiter._buckets.clear()
    api_limiter._buckets.clear()
    return srv


def _app(state):
    app = FastAPI()

    @app.middleware("http")
    async def _who(request, call_next):
        for k, v in state.items():
            setattr(request.state, k, v)
        return await call_next(request)

    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


@pytest.fixture
def owner(server):
    return _app({"full_access": True})


@pytest.fixture
def cloud_user(server, monkeypatch):
    # Provider hooks off (the OSS shape); the workspace picker is tested in test_api_oauth2.
    monkeypatch.setattr("pocketpaw.api.v1.oauth2._auth_hook", lambda name: None)
    return _app(
        {
            "full_access": False,
            "user_id": "u1",
            "workspace_id": "ws1",
            "ee_user_authenticated": True,
        }
    )


def _register(client, **over):
    body = {"client_name": "Claude", "redirect_uris": [CB], **over}
    return client.post("/api/v1/oauth/register", json=body)


def _authorize(client, client_id, **over):
    _, challenge = _pkce()
    params = {
        "client_id": client_id,
        "redirect_uri": CB,
        "code_challenge": challenge,
        "resource": MCP,
        **over,
    }
    return client.get(
        "/api/v1/oauth/authorize", params={k: v for k, v in params.items() if v is not None}
    )


# ----------------------------- DCR -----------------------------


class TestRegister:
    def test_happy_path(self, owner, server):
        r = _register(owner)
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["token_endpoint_auth_method"] == "none"
        assert "client_secret" not in body
        assert body["redirect_uris"] == [CB]
        stored = server.storage.get_client(body["client_id"])
        assert stored.registration == "dcr" and stored.untrusted
        assert r.headers["cache-control"] == "no-store"

    def test_persists_across_restart(self, owner, server, tmp_path):
        cid = _register(owner).json()["client_id"]
        again = OAuthStorage(persist_path=tmp_path / "oauth_tokens.json")
        assert again.get_client(cid).registration == "dcr"

    def test_loopback_http_allowed(self, owner):
        for uri in ("http://localhost:3000/cb", "http://127.0.0.1/cb", "http://[::1]:9/cb"):
            assert _register(owner, redirect_uris=[uri]).status_code == 201, uri

    @pytest.mark.parametrize(
        "uri",
        [
            "http://app.example.com/cb",
            "cursor://cb",
            "javascript:alert(1)",
            "https://app.example.com/cb#frag",
            "https://user@app.example.com/cb",
            "https://app.example.com/" + "a" * 600,
        ],
    )
    def test_bad_redirect_uri(self, owner, uri):
        r = _register(owner, redirect_uris=[uri])
        assert r.status_code == 400
        assert r.json()["error"] == "invalid_redirect_uri"

    @pytest.mark.parametrize(
        "over",
        [
            {"grant_types": ["client_credentials"]},
            {"grant_types": ["implicit"]},
            {"response_types": ["token"]},
            {"token_endpoint_auth_method": "client_secret_basic"},
            {"scope": "admin"},
            {"client_name": "x" * 101},
        ],
    )
    def test_bad_metadata(self, owner, over):
        r = _register(owner, **over)
        assert r.status_code == 400
        assert r.json()["error"] == "invalid_client_metadata"

    def test_too_many_redirect_uris(self, owner):
        r = _register(owner, redirect_uris=[f"https://a.example/{i}" for i in range(11)])
        assert r.status_code == 400

    def test_per_ip_limit(self, owner, monkeypatch):
        monkeypatch.setenv("POCKETPAW_OAUTH_DCR_PER_HOUR", "3")
        codes = [_register(owner).status_code for _ in range(4)]
        assert codes == [201, 201, 201, 429]

    def test_limit_keys_on_forwarded_ip(self, owner, monkeypatch):
        monkeypatch.setenv("POCKETPAW_OAUTH_DCR_PER_HOUR", "1")
        h = {"X-Forwarded-For": "203.0.113.9, 198.51.100.1"}
        b = {"client_name": "x", "redirect_uris": [CB]}
        assert owner.post("/api/v1/oauth/register", json=b, headers=h).status_code == 201
        assert owner.post("/api/v1/oauth/register", json=b, headers=h).status_code == 429
        h2 = {"X-Forwarded-For": "203.0.113.9, 198.51.100.2"}
        assert owner.post("/api/v1/oauth/register", json=b, headers=h2).status_code == 201

    def test_metadata_advertises_registration(self, server):
        from pocketpaw.api.v1.oauth2 import well_known_router

        app = FastAPI()
        app.include_router(well_known_router)
        meta = TestClient(app).get("/.well-known/oauth-authorization-server").json()
        assert meta["registration_endpoint"] == ISSUER + "/api/v1/oauth/register"
        assert meta["client_id_metadata_document_supported"] is True

    def test_reachable_through_real_middleware(self, server, monkeypatch):
        from pocketpaw.dashboard import app

        monkeypatch.setattr("pocketpaw.dashboard_auth._is_genuine_localhost", lambda r: False)
        c = TestClient(app, raise_server_exceptions=False)
        r = c.post("/api/v1/oauth/register", json={"client_name": "x", "redirect_uris": [CB]})
        assert r.status_code == 201, r.text


# ----------------------- untrusted-client gates -----------------------


class TestUntrustedGates:
    def test_full_flow_cloud_user(self, cloud_user, server):
        cid = _register(cloud_user).json()["client_id"]
        verifier, challenge = _pkce()
        page = _authorize(cloud_user, cid, code_challenge=challenge)
        assert page.status_code == 200, page.text
        assert "Unverified app" in page.text
        form = {
            k: re.search(rf'name="{k}" value="([^"]*)"', page.text).group(1)
            for k in (
                "csrf_token",
                "client_id",
                "redirect_uri",
                "scope",
                "code_challenge",
                "code_challenge_method",
                "state",
                "resource",
            )
        }
        assert form["scope"] == "sites:read growth:read"
        r = cloud_user.post(
            "/api/v1/oauth/authorize/consent",
            data={**form, "action": "allow"},
            follow_redirects=False,
        )
        assert r.status_code == 302
        code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
        tok = cloud_user.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": cid,
                "code_verifier": verifier,
                "redirect_uri": CB,
            },
        )
        assert tok.status_code == 200, tok.text
        assert server.verify_access_token(tok.json()["access_token"]).resource == MCP
        assert server.storage.get_client(cid).token_issued

    def test_no_scope_defaults_to_reads(self, owner):
        """A client that names no scope gets every read and nothing that writes;
        the MCP server asks for a write scope when a tool needs one."""
        registered = _register(owner).json()
        assert registered["scope"] == "sites:read growth:read"
        page = _authorize(owner, registered["client_id"])
        assert page.status_code == 200
        assert 'name="scope" value="sites:read growth:read"' in page.text
        for write in ("sites:write", "sites:publish", "growth:write", "growth:propose"):
            assert write not in page.text

    def test_read_default_client_can_step_up_to_writes(self, owner):
        """The registration answer names only reads, but the client stays
        registered for every MCP scope, so a step-up challenge can be met."""
        cid = _register(owner).json()["client_id"]
        page = _authorize(owner, cid, scope="growth:read growth:write growth:propose")
        assert page.status_code == 200, page.text
        assert 'name="scope" value="growth:read growth:write growth:propose"' in page.text
        assert "nothing sends until you do" in page.text

    def test_growth_scopes_can_be_asked_for_by_name(self, owner):
        cid = _register(owner).json()["client_id"]
        page = _authorize(owner, cid, scope="sites:read growth:read")
        assert page.status_code == 200, page.text
        assert "Read your Growth brands, prospects, drafts and reply cards" in page.text
        assert 'name="scope" value="sites:read growth:read"' in page.text
        form = {
            k: re.search(rf'name="{k}" value="([^"]*)"', page.text).group(1)
            for k in (
                "csrf_token",
                "client_id",
                "redirect_uri",
                "scope",
                "code_challenge",
                "code_challenge_method",
                "state",
                "resource",
            )
        }
        r = owner.post(
            "/api/v1/oauth/authorize/consent",
            data={**form, "action": "allow"},
            follow_redirects=False,
        )
        assert r.status_code == 302
        assert "code=" in r.headers["location"], r.headers["location"]

    def test_missing_resource_refused_even_for_owner(self, owner):
        cid = _register(owner).json()["client_id"]
        assert _authorize(owner, cid, resource=None).status_code == 403

    def test_wrong_resource_refused(self, owner):
        cid = _register(owner).json()["client_id"]
        assert _authorize(owner, cid, resource="https://evil.example/mcp").status_code == 403

    def test_admin_scope_refused_even_for_owner(self, owner):
        cid = _register(owner).json()["client_id"]
        assert _authorize(owner, cid, scope="admin").status_code == 403
        assert _authorize(owner, cid, scope="sites:read chat").status_code == 403

    def test_consent_post_refuses_non_sites_scope(self, owner):
        cid = _register(owner).json()["client_id"]
        r = owner.post(
            "/api/v1/oauth/authorize/consent",
            data={
                "client_id": cid,
                "redirect_uri": CB,
                "scope": "admin",
                "code_challenge": "c" * 43,
                "resource": MCP,
                "action": "allow",
            },
            follow_redirects=False,
        )
        assert r.status_code == 403

    def test_server_refuses_unbound_code_for_untrusted(self, owner, server):
        cid = _register(owner).json()["client_id"]
        _, ch = _pkce()
        code, err = server.authorize(cid, CB, "sites:read", ch)
        assert code is None and err == "invalid_target"

    def test_unregistered_redirect_refused(self, owner):
        cid = _register(owner).json()["client_id"]
        assert _authorize(owner, cid, redirect_uri="https://evil.example/cb").status_code == 400

    def test_desktop_default_scope_unchanged(self, owner):
        _, ch = _pkce()
        page = owner.get(
            "/api/v1/oauth/authorize",
            params={
                "client_id": "pocketpaw-desktop",
                "redirect_uri": "tauri://oauth-callback",
                "code_challenge": ch,
            },
        )
        assert page.status_code == 200
        assert 'name="scope" value="chat sessions"' in page.text
        assert "Unverified" not in page.text

    def test_rfc_token_unknown_client_is_generic(self, owner):
        r = owner.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": "x",
                "client_id": "nope",
                "code_verifier": "v",
            },
        )
        assert r.status_code == 400 and r.json()["error"] == "invalid_grant"


# ------------------- round 2: cap, storage, consent -------------------


def _dcr(cid, *, age=0.0, used=False):
    import time

    return OAuthClient(
        client_id=cid,
        client_name=cid,
        redirect_uris=[CB],
        allowed_scopes=["sites:read"],
        registration="dcr",
        created_at=time.time() - age,
        token_issued=used,
    )


class TestRoundTwo:
    def test_ipv6_limit_per_64(self, owner, monkeypatch):
        monkeypatch.setenv("POCKETPAW_OAUTH_DCR_PER_HOUR", "1")
        b = {"client_name": "x", "redirect_uris": [CB]}

        def reg(ip):
            h = {"X-Forwarded-For": ip}
            return owner.post("/api/v1/oauth/register", json=b, headers=h).status_code

        assert reg("2001:db8:1:2::1") == 201
        assert reg("2001:db8:1:2:ffff:ffff:ffff:ffff") == 429
        assert reg("2001:db8:1:3::1") == 201
        assert reg("198.51.100.7") == 201
        assert reg("198.51.100.8") == 201

    async def test_register_near_cap_prunes_unused(self, server, monkeypatch):
        monkeypatch.setattr(storage_mod, "MAX_DCR_CLIENTS", 3)
        st = server.storage
        for c in (_dcr("old", age=90000), _dcr("kept", age=90000, used=True), _dcr("new")):
            st._clients[c.client_id] = c
        assert await st.register_client(_dcr("fresh"))
        assert st.get_client("old") is None
        assert st.get_client("kept") is not None and st.get_client("new") is not None

    async def test_full_cap_without_stale_refuses(self, server, monkeypatch):
        monkeypatch.setattr(storage_mod, "MAX_DCR_CLIENTS", 2)
        st = server.storage
        for cid in ("a", "b"):
            st._clients[cid] = _dcr(cid)
        assert not await st.register_client(_dcr("c"))

    def test_load_prunes_unused(self, tmp_path):
        st = OAuthStorage(persist_path=tmp_path / "oauth_tokens.json")
        for c in (_dcr("old", age=90000), _dcr("kept", age=90000, used=True), _dcr("new")):
            st._clients[c.client_id] = c
        st._save_clients()
        again = OAuthStorage(persist_path=tmp_path / "oauth_tokens.json")
        assert again.get_client("old") is None
        assert again.get_client("kept").token_issued
        assert again.get_client("new") is not None
        assert again.get_client("pocketpaw-desktop") is not None

    def test_write_is_atomic(self, server, monkeypatch, tmp_path):
        calls = []
        real = storage_mod.os.replace
        monkeypatch.setattr(
            storage_mod.os, "replace", lambda a, b: (calls.append((a, b)), real(a, b))
        )
        server.storage._clients["x"] = _dcr("x")
        server.storage._save_clients()
        assert len(calls) == 1 and calls[0][1] == tmp_path / "oauth_clients.json"
        assert calls[0][0] != calls[0][1] and calls[0][0].name.endswith(".tmp")
        assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []

    def test_write_runs_off_event_loop(self, owner, monkeypatch):
        seen = []
        real = OAuthStorage._save_clients

        def spy(self):
            try:
                asyncio.get_running_loop()
                seen.append("on-loop")
            except RuntimeError:
                seen.append("thread")
            real(self)

        monkeypatch.setattr(OAuthStorage, "_save_clients", spy)
        assert _register(owner).status_code == 201
        assert seen == ["thread"]

    def test_consent_names_redirect_host_and_escapes(self, owner):
        cid = _register(owner, client_name="<script>alert(1)</script>").json()["client_id"]
        page = _authorize(owner, cid)
        assert page.status_code == 200
        assert "<script>alert(1)</script>" not in page.text
        assert "&lt;script&gt;" in page.text
        assert "Unverified app" in page.text and "sends you back to app.example.com" in page.text

    def test_unverified_note_escapes_host(self):
        c = _dcr("https://a<b>.example/c.json")
        c.registration = "cimd"
        note = route_mod._unverified_note(c, CB)
        assert "<b>" not in note and "a&lt;b&gt;.example" in note

    def test_fragment_rejected_even_empty(self, owner):
        r = _register(owner, redirect_uris=["https://app.example.com/cb#"])
        assert r.status_code == 400 and r.json()["error"] == "invalid_redirect_uri"

    def test_ipv6_loopback_any_port(self):
        c = _dcr("x")
        c.redirect_uris = ["http://[::1]/cb"]
        assert c.matches_redirect_uri("http://[::1]:5555/cb")
        assert not c.matches_redirect_uri("http://[::1]:5555/other")

    def test_registration_audited_without_metadata(self, owner, monkeypatch):
        events = []

        class _Log:
            def log_api_event(self, **kw):
                events.append(kw)

        monkeypatch.setattr("pocketpaw.security.audit.get_audit_logger", lambda: _Log())
        r = owner.post(
            "/api/v1/oauth/register",
            json={"client_name": "Claude", "redirect_uris": [CB]},
            headers={"X-Forwarded-For": "2001:db8:9:9::5"},
        )
        cid = r.json()["client_id"]
        (ev,) = [e for e in events if e["action"] == "oauth_client_registered"]
        assert ev == {
            "action": "oauth_client_registered",
            "target": f"client:{cid}",
            "ip_bucket": "2001:db8:9:9::/64",
            "client_name_len": 6,
        }


# ----------------------------- CIMD -----------------------------


def _doc(**over):
    return {"client_id": CIMD_URL, "client_name": "Claude", "redirect_uris": [CB], **over}


@pytest.fixture
def fetch(monkeypatch):
    """Replace the pinned fetch in the clients module; record calls."""
    calls = []
    box = {"result": None, "exc": None, "delay": 0}

    async def fake(url, *, max_bytes, timeout, allowed_content_types, headers=None):
        calls.append((url, max_bytes, timeout, allowed_content_types))
        if box["delay"]:
            await asyncio.sleep(box["delay"])
        if box["exc"]:
            raise box["exc"]
        return box["result"]

    def set_doc(doc, *, status=200, final_url=CIMD_URL, truncated=False):
        box["result"] = FetchResult(
            final_url=final_url,
            status_code=status,
            content_type="application/json",
            text=doc if isinstance(doc, str) else json.dumps(doc),
            truncated=truncated,
        )

    monkeypatch.setattr(clients_mod, "safe_get_streamed", fake)
    set_doc(_doc())
    box["calls"], box["set"] = calls, set_doc
    return box


async def _resolve(server, url=CIMD_URL):
    return await clients_mod.resolve_client(url, server.storage)


class TestCimd:
    async def test_happy_path_and_cache(self, server, fetch):
        c = await _resolve(server)
        assert c is not None and c.registration == "cimd" and c.untrusted
        assert c.redirect_uris == [CB]
        url, max_bytes, timeout, types = fetch["calls"][0]
        assert (max_bytes, timeout, types) == (64 * 1024 + 1, 5.0, ("application/json",))
        assert await _resolve(server) is c
        assert len(fetch["calls"]) == 1

    def test_authorize_with_cimd_client(self, owner, fetch):
        page = _authorize(owner, CIMD_URL)
        assert page.status_code == 200, page.text
        assert "Unverified app" in page.text
        assert "Its details come from app.example.com." in page.text

    def test_redirect_not_in_doc(self, owner, fetch):
        assert (
            _authorize(owner, CIMD_URL, redirect_uri="https://evil.example/cb").status_code == 400
        )

    async def test_http_url_refused(self, server, fetch):
        fetch["set"](_doc(client_id="http://app.example.com/oauth/client.json"))
        assert await _resolve(server, "http://app.example.com/oauth/client.json") is None
        assert fetch["calls"] == []

    @pytest.mark.parametrize(
        "url", ["https://127.0.0.1/client.json", "https://10.0.0.5/c.json", "https://[::1]/c.json"]
    )
    async def test_private_ip_refused(self, server, fetch, url):
        fetch["set"](_doc(client_id=url))
        assert await _resolve(server, url) is None
        assert fetch["calls"] == []

    async def test_blocked_by_pinned_fetch(self, server, fetch):
        fetch["exc"] = BlockedURLError("non-public")
        assert await _resolve(server) is None

    async def test_oversized_doc(self, server, fetch):
        fetch["set"](_doc(), truncated=True)
        assert await _resolve(server) is None

    async def test_slow_doc(self, server, fetch, monkeypatch):
        monkeypatch.setattr(clients_mod, "CIMD_TIMEOUT", 0.05)
        fetch["delay"] = 1
        assert await _resolve(server) is None

    async def test_redirected_doc_refused(self, server, fetch):
        fetch["set"](_doc(), final_url="https://other.example.com/client.json")
        assert await _resolve(server) is None

    async def test_client_id_mismatch(self, server, fetch):
        fetch["set"](_doc(client_id="https://other.example.com/client.json"))
        assert await _resolve(server) is None

    async def test_bad_docs(self, server, fetch):
        for bad in (
            "not json",
            _doc(redirect_uris=["http://app.example.com/cb"]),
            _doc(client_secret="s"),
            _doc(redirect_uris=[CB + "#"]),
            _doc(token_endpoint_auth_method="private_key_jwt"),
        ):
            fetch["set"](bad)
            assert await _resolve(server) is None, bad
        fetch["set"](_doc(), status=404)
        assert await _resolve(server) is None

    async def test_bad_url_shapes(self, server, fetch):
        for url in (
            "https://app.example.com/",
            "https://app.example.com/c.json?x=1",
            "https://app.example.com/c.json#f",
            "https://u@app.example.com/c.json",
            "https://app.example.com/a/../c.json",
        ):
            assert await _resolve(server, url) is None, url
        assert fetch["calls"] == []


# ------------- untrusted clients ask against MCP_SCOPES, not the stored list -------------


class TestUntrustedScopeList:
    """A DCR/CIMD client's stored ``allowed_scopes`` is whatever ``MCP_SCOPES`` was
    when it registered; a scope added later must not need a re-registration.
    Mutation: ``tests/mutations/mcp_catalog.json`` (stored-list fallback)."""

    def _code(self, server, client, scope):
        server.storage._clients[client.client_id] = client
        _, ch = _pkce()
        return server.authorize(client.client_id, CB, scope, ch, resource=MCP)

    def test_registered_with_sites_only_may_ask_for_growth(self, server):
        code, err = self._code(server, _dcr("sites-era"), "sites:read growth:read")
        assert err is None and code

    def test_still_refused_a_non_mcp_scope(self, server):
        code, err = self._code(server, _dcr("sites-era"), "growth:read chat")
        assert code is None and err == "invalid_scope"

    def test_static_client_keeps_its_stored_list(self, server):
        static = OAuthClient(client_id="desk", client_name="desk", redirect_uris=[CB])
        assert self._code(server, static, "chat")[1] is None
        code, err = self._code(server, static, "growth:read")
        assert code is None and err == "invalid_scope"
