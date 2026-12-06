# Tests for OAuth2/PKCE authorization server.
# Created: 2026-02-20

import base64
import hashlib
import secrets

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pocketpaw.api.oauth2.server import AuthorizationServer
from pocketpaw.api.oauth2.storage import OAuthStorage
from pocketpaw.api.v1.oauth2 import router


def _make_pkce_pair():
    """Generate a PKCE code_verifier and code_challenge pair."""
    verifier = secrets.token_urlsafe(32)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    return verifier, challenge


@pytest.fixture
def storage():
    return OAuthStorage()


@pytest.fixture
def server(storage):
    return AuthorizationServer(storage)


@pytest.fixture
def test_app(server, monkeypatch):
    import pocketpaw.api.oauth2.server as mod

    monkeypatch.setattr(mod, "_server", server)
    app = FastAPI()

    @app.middleware("http")
    async def _signed_in_owner(request, call_next):
        # Stands in for AuthMiddleware: the instance owner is signed in.
        request.state.full_access = True
        return await call_next(request)

    app.include_router(router, prefix="/api/v1")
    return app


def _with_csrf(client, form):
    """Fetch the consent page for *form* and add its CSRF token."""
    import re

    params = {k: v for k, v in form.items() if k not in ("action", "csrf_token")}
    page = client.get("/api/v1/oauth/authorize", params=params)
    assert page.status_code == 200, page.text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    return {**form, "csrf_token": token}


@pytest.fixture
def client(test_app):
    from pocketpaw.security.rate_limiter import api_limiter, auth_limiter

    # The consent GET + POST pair spends two auth_limiter tokens per flow.
    auth_limiter._buckets.clear()
    api_limiter._buckets.clear()
    return TestClient(test_app)


# ===================== AuthorizationServer unit tests =====================


class TestAuthorizationServer:
    """Tests for the OAuth2 authorization server logic."""

    def test_authorize_creates_code(self, server):
        verifier, challenge = _make_pkce_pair()
        code, error = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat sessions",
            code_challenge=challenge,
        )
        assert error is None
        assert code is not None

    def test_authorize_invalid_client(self, server):
        _, challenge = _make_pkce_pair()
        code, error = server.authorize(
            client_id="unknown",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        assert error == "invalid_client"
        assert code is None

    def test_authorize_invalid_redirect(self, server):
        _, challenge = _make_pkce_pair()
        code, error = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="https://evil.com/callback",
            scope="chat",
            code_challenge=challenge,
        )
        assert error == "invalid_redirect_uri"

    def test_authorize_invalid_scope(self, server):
        _, challenge = _make_pkce_pair()
        code, error = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="superadmin",
            code_challenge=challenge,
        )
        assert error == "invalid_scope"

    def test_exchange_with_valid_verifier(self, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat sessions",
            code_challenge=challenge,
        )
        result, error = server.exchange(
            code=code,
            client_id="pocketpaw-desktop",
            code_verifier=verifier,
        )
        assert error is None
        assert result is not None
        assert result["access_token"].startswith("ppat_")
        assert result["refresh_token"].startswith("pprt_")
        assert result["token_type"] == "Bearer"
        assert result["scope"] == "chat sessions"

    def test_exchange_invalid_verifier(self, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        result, error = server.exchange(
            code=code,
            client_id="pocketpaw-desktop",
            code_verifier="wrong-verifier",
        )
        assert error == "invalid_code_verifier"

    def test_exchange_invalid_code(self, server):
        result, error = server.exchange(
            code="nonexistent",
            client_id="pocketpaw-desktop",
            code_verifier="whatever",
        )
        assert error == "invalid_code"

    def test_exchange_code_reuse(self, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        server.exchange(code=code, client_id="pocketpaw-desktop", code_verifier=verifier)
        # Second use should fail
        result, error = server.exchange(
            code=code, client_id="pocketpaw-desktop", code_verifier=verifier
        )
        assert error == "code_already_used"

    def test_exchange_wrong_client(self, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        result, error = server.exchange(code=code, client_id="other-client", code_verifier=verifier)
        assert error == "client_mismatch"

    def test_refresh_token(self, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        tokens, _ = server.exchange(
            code=code, client_id="pocketpaw-desktop", code_verifier=verifier
        )
        new_tokens, error = server.refresh(tokens["refresh_token"])
        assert error is None
        assert new_tokens["access_token"] != tokens["access_token"]
        assert new_tokens["refresh_token"] != tokens["refresh_token"]

    def test_refresh_invalid_token(self, server):
        result, error = server.refresh("invalid-refresh")
        assert error == "invalid_refresh_token"

    def test_revoke_access_token(self, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        tokens, _ = server.exchange(
            code=code, client_id="pocketpaw-desktop", code_verifier=verifier
        )
        assert server.revoke(tokens["access_token"]) is True
        assert server.verify_access_token(tokens["access_token"]) is None

    def test_revoke_refresh_token(self, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        tokens, _ = server.exchange(
            code=code, client_id="pocketpaw-desktop", code_verifier=verifier
        )
        assert server.revoke(tokens["refresh_token"]) is True

    def test_verify_access_token(self, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        tokens, _ = server.exchange(
            code=code, client_id="pocketpaw-desktop", code_verifier=verifier
        )
        token = server.verify_access_token(tokens["access_token"])
        assert token is not None
        assert token.scope == "chat"


# ===================== API endpoint tests =====================


class TestOAuth2Endpoints:
    """Tests for OAuth2 REST endpoints."""

    def test_authorize_shows_consent(self, client):
        _, challenge = _make_pkce_pair()
        resp = client.get(
            "/api/v1/oauth/authorize",
            params={
                "client_id": "pocketpaw-desktop",
                "redirect_uri": "tauri://oauth-callback",
                "scope": "chat sessions",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
        )
        assert resp.status_code == 200
        assert "PocketPaw Desktop" in resp.text
        assert "chat" in resp.text

    def test_authorize_invalid_client(self, client):
        _, challenge = _make_pkce_pair()
        resp = client.get(
            "/api/v1/oauth/authorize",
            params={
                "client_id": "unknown",
                "redirect_uri": "tauri://oauth-callback",
                "scope": "chat",
                "code_challenge": challenge,
            },
        )
        assert resp.status_code == 400

    def test_token_exchange_full_flow(self, client, server):
        verifier, challenge = _make_pkce_pair()
        # Create code directly via server for simplicity
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        resp = client.post(
            "/api/v1/oauth/token",
            json={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "client_id": "pocketpaw-desktop",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["access_token"].startswith("ppat_")
        assert data["token_type"] == "Bearer"

    def test_token_refresh(self, client, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        tokens, _ = server.exchange(
            code=code, client_id="pocketpaw-desktop", code_verifier=verifier
        )
        resp = client.post(
            "/api/v1/oauth/token",
            json={
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
            },
        )
        assert resp.status_code == 200
        assert resp.json()["access_token"] != tokens["access_token"]

    def test_token_exchange_invalid_code(self, client):
        resp = client.post(
            "/api/v1/oauth/token",
            json={
                "grant_type": "authorization_code",
                "code": "invalid",
                "code_verifier": "whatever",
                "client_id": "pocketpaw-desktop",
            },
        )
        assert resp.status_code == 400

    def test_revoke_endpoint(self, client, server):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="chat",
            code_challenge=challenge,
        )
        tokens, _ = server.exchange(
            code=code, client_id="pocketpaw-desktop", code_verifier=verifier
        )
        resp = client.post(
            "/api/v1/oauth/revoke",
            json={"token": tokens["access_token"]},
        )
        assert resp.status_code == 200
        assert resp.json()["revoked"] is True

    def test_consent_deny(self, client):
        _, challenge = _make_pkce_pair()
        resp = client.post(
            "/api/v1/oauth/authorize/consent",
            data=_with_csrf(
                client,
                {
                    "action": "deny",
                    "client_id": "pocketpaw-desktop",
                    "redirect_uri": "tauri://oauth-callback",
                    "scope": "chat",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "state": "mystate",
                },
            ),
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert "error=access_denied" in resp.headers["location"]
        assert "state=mystate" in resp.headers["location"]

    def test_consent_allow(self, client):
        _, challenge = _make_pkce_pair()
        resp = client.post(
            "/api/v1/oauth/authorize/consent",
            data=_with_csrf(
                client,
                {
                    "action": "allow",
                    "client_id": "pocketpaw-desktop",
                    "redirect_uri": "tauri://oauth-callback",
                    "scope": "chat",
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "state": "mystate",
                },
            ),
            follow_redirects=False,
        )
        assert resp.status_code == 302
        assert "code=" in resp.headers["location"]
        assert "state=mystate" in resp.headers["location"]


# ============ Discovery, resource binding (RFC 8707), iss (RFC 9207) ============

from urllib.parse import parse_qs, urlparse  # noqa: E402

from pocketpaw.api.oauth2.models import SITES_SCOPES, OAuthClient  # noqa: E402
from pocketpaw.api.v1.oauth2 import well_known_router  # noqa: E402

MCP_RESOURCE = "https://api.example.test/mcp"
ISSUER = "https://api.example.test"


@pytest.fixture
def mcp_client(storage):
    c = OAuthClient(
        client_id="test-mcp",
        client_name="Test MCP",
        redirect_uris=["https://client.example/cb"],
        allowed_scopes=list(SITES_SCOPES),
    )
    storage._clients[c.client_id] = c
    return c


@pytest.fixture
def issuer_env(monkeypatch):
    monkeypatch.setenv("POCKETPAW_PUBLIC_BASE_URL", ISSUER + "/")


def _issue(server, client_id, redirect_uri, scope, resource=None):
    verifier, challenge = _make_pkce_pair()
    code, err = server.authorize(
        client_id=client_id,
        redirect_uri=redirect_uri,
        scope=scope,
        code_challenge=challenge,
        resource=resource,
    )
    assert err is None
    return server.exchange(code=code, client_id=client_id, code_verifier=verifier)


class TestDiscoveryAndResource:
    def test_metadata_document(self, issuer_env, test_app):
        test_app.include_router(well_known_router)
        resp = TestClient(test_app).get("/.well-known/oauth-authorization-server")
        assert resp.status_code == 200
        assert resp.json() == {
            "issuer": ISSUER,
            "authorization_endpoint": f"{ISSUER}/api/v1/oauth/authorize",
            "token_endpoint": f"{ISSUER}/api/v1/oauth/token",
            "revocation_endpoint": f"{ISSUER}/api/v1/oauth/revoke",
            "registration_endpoint": f"{ISSUER}/api/v1/oauth/register",
            "client_id_metadata_document_supported": True,
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": [
                "sites:read",
                "sites:write",
                "sites:publish",
                "growth:read",
                "growth:write",
                "growth:propose",
            ],
            "authorization_response_iss_parameter_supported": True,
        }

    def test_metadata_issuer_matches_public_base_url_default(self, monkeypatch, test_app):
        monkeypatch.delenv("POCKETPAW_PUBLIC_BASE_URL", raising=False)
        test_app.include_router(well_known_router)
        body = TestClient(test_app).get("/.well-known/oauth-authorization-server").json()
        assert body["issuer"] == "http://localhost:8888"
        try:
            from pocketpaw_ee.cloud._core.public_url import public_base_url
        except ImportError:
            return
        assert body["issuer"] == public_base_url()
        monkeypatch.setenv("POCKETPAW_PUBLIC_BASE_URL", " https://a.example.test/ ")
        body = TestClient(test_app).get("/.well-known/oauth-authorization-server").json()
        assert body["issuer"] == public_base_url() == "https://a.example.test"

    def test_metadata_mounted_at_root_and_unauthenticated(self):
        from pocketpaw.dashboard import app

        resp = TestClient(app).get("/.well-known/oauth-authorization-server")
        assert resp.status_code == 200
        assert resp.json()["code_challenge_methods_supported"] == ["S256"]

    def test_resource_carried_to_token_and_refresh(self, server, mcp_client):
        result, err = _issue(
            server, "test-mcp", "https://client.example/cb", "sites:read sites:write", MCP_RESOURCE
        )
        assert err is None
        tok = server.verify_access_token(result["access_token"])
        assert tok.resource == MCP_RESOURCE
        assert tok.scopes == ["sites:read", "sites:write"]

        refreshed, err = server.refresh(result["refresh_token"])
        assert err is None
        tok2 = server.verify_access_token(refreshed["access_token"])
        assert tok2.resource == MCP_RESOURCE
        assert tok2.scopes == ["sites:read", "sites:write"]
        assert (tok2.user_id, tok2.workspace_id) == (None, None)

        again, err = server.refresh(refreshed["refresh_token"], resource=MCP_RESOURCE)
        assert err is None
        assert server.verify_access_token(again["access_token"]).resource == MCP_RESOURCE

    def test_refresh_with_other_resource_refused(self, server, mcp_client):
        result, _ = _issue(
            server, "test-mcp", "https://client.example/cb", "sites:read", MCP_RESOURCE
        )
        bad, err = server.refresh(result["refresh_token"], resource="https://evil.example/mcp")
        assert (bad, err) == (None, "invalid_target")
        # The original pair still works.
        assert server.verify_access_token(result["access_token"]) is not None
        ok, err = server.refresh(result["refresh_token"])
        assert err is None and ok is not None

    def test_exchange_with_other_resource_refused(self, server, mcp_client):
        verifier, challenge = _make_pkce_pair()
        code, _ = server.authorize(
            client_id="test-mcp",
            redirect_uri="https://client.example/cb",
            scope="sites:read",
            code_challenge=challenge,
            resource=MCP_RESOURCE,
        )
        result, err = server.exchange(
            code=code,
            client_id="test-mcp",
            code_verifier=verifier,
            resource="https://evil.example/mcp",
        )
        assert (result, err) == (None, "invalid_target")

    @pytest.mark.parametrize("bad", ["mcp", "/mcp", "https://api.example.test/mcp#frag"])
    def test_invalid_resource_refused(self, server, mcp_client, bad):
        _, challenge = _make_pkce_pair()
        code, err = server.authorize(
            client_id="test-mcp",
            redirect_uri="https://client.example/cb",
            scope="sites:read",
            code_challenge=challenge,
            resource=bad,
        )
        assert (code, err) == (None, "invalid_target")

    def test_unknown_scope_refused(self, server, mcp_client):
        _, challenge = _make_pkce_pair()
        code, err = server.authorize(
            client_id="test-mcp",
            redirect_uri="https://client.example/cb",
            scope="sites:read sites:delete",
            code_challenge=challenge,
        )
        assert (code, err) == (None, "invalid_scope")

    def test_desktop_token_unbound_and_shape_unchanged(self, server):
        result, err = _issue(server, "pocketpaw-desktop", "tauri://oauth-callback", "chat sessions")
        assert err is None
        assert set(result) == {"access_token", "refresh_token", "token_type", "expires_in", "scope"}
        assert server.verify_access_token(result["access_token"]).resource is None
        refreshed, _ = server.refresh(result["refresh_token"])
        assert set(refreshed) == set(result)
        assert server.verify_access_token(refreshed["access_token"]).resource is None

    def test_desktop_cannot_request_sites_scopes(self, server):
        _, challenge = _make_pkce_pair()
        _, err = server.authorize(
            client_id="pocketpaw-desktop",
            redirect_uri="tauri://oauth-callback",
            scope="sites:read",
            code_challenge=challenge,
        )
        assert err == "invalid_scope"

    def test_desktop_consent_page_has_no_resource_input(self, client):
        _, challenge = _make_pkce_pair()
        resp = client.get(
            "/api/v1/oauth/authorize",
            params={
                "client_id": "pocketpaw-desktop",
                "redirect_uri": "tauri://oauth-callback",
                "code_challenge": challenge,
            },
        )
        assert 'name="resource"' not in resp.text
        assert 'value="">\n<button type="submit"' in resp.text

    def test_consent_page_escapes_resource(self, client, mcp_client):
        _, challenge = _make_pkce_pair()
        resp = client.get(
            "/api/v1/oauth/authorize",
            params={
                "client_id": "test-mcp",
                "redirect_uri": "https://client.example/cb",
                "scope": "sites:read",
                "code_challenge": challenge,
                "resource": 'https://x.test/"><script>',
            },
        )
        assert "<script>" not in resp.text
        assert 'name="resource" value="https://x.test/&quot;&gt;&lt;script&gt;"' in resp.text

    def _consent(self, client, **overrides):
        verifier, challenge = _make_pkce_pair()
        form = {
            "action": "allow",
            "client_id": "test-mcp",
            "redirect_uri": "https://client.example/cb",
            "scope": "sites:read",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st",
            **overrides,
        }
        resp = client.post(
            "/api/v1/oauth/authorize/consent",
            data=_with_csrf(client, form),
            follow_redirects=False,
        )
        assert resp.status_code == 302
        return verifier, parse_qs(urlparse(resp.headers["location"]).query)

    def test_iss_on_success_redirect_and_http_flow(self, client, server, mcp_client, issuer_env):
        verifier, q = self._consent(client, resource=MCP_RESOURCE)
        assert q["iss"] == [ISSUER]
        assert q["state"] == ["st"]
        resp = client.post(
            "/api/v1/oauth/token",
            json={
                "grant_type": "authorization_code",
                "code": q["code"][0],
                "code_verifier": verifier,
                "client_id": "test-mcp",
                "resource": MCP_RESOURCE,
            },
        )
        assert resp.status_code == 200
        tok = server.verify_access_token(resp.json()["access_token"])
        assert tok.resource == MCP_RESOURCE
        resp = client.post(
            "/api/v1/oauth/token",
            json={
                "grant_type": "refresh_token",
                "refresh_token": resp.json()["refresh_token"],
                "client_id": "test-mcp",
                "resource": "https://evil.example/mcp",
            },
        )
        assert resp.status_code == 400
        assert resp.json() == {"error": "invalid_target"}

    def test_iss_on_deny_redirect(self, client, mcp_client, issuer_env):
        _, q = self._consent(client, action="deny")
        assert q["error"] == ["access_denied"]
        assert q["iss"] == [ISSUER]

    def test_iss_on_error_redirect(self, client, mcp_client, issuer_env):
        _, q = self._consent(client, scope="nope")
        assert q["error"] == ["invalid_scope"]
        assert q["iss"] == [ISSUER]

    def test_resource_persisted_and_legacy_file_loads(self, tmp_path):
        import json

        path = tmp_path / "tokens.json"
        srv = AuthorizationServer(OAuthStorage(persist_path=path))
        srv.storage._clients["test-mcp"] = OAuthClient(
            client_id="test-mcp",
            client_name="T",
            redirect_uris=["https://client.example/cb"],
            allowed_scopes=list(SITES_SCOPES),
        )
        bound, _ = _issue(srv, "test-mcp", "https://client.example/cb", "sites:read", MCP_RESOURCE)
        plain, _ = _issue(srv, "pocketpaw-desktop", "tauri://oauth-callback", "chat")

        reloaded = OAuthStorage(persist_path=path)
        assert reloaded.get_token(bound["access_token"]).resource == MCP_RESOURCE
        assert reloaded.get_token(plain["access_token"]).resource is None

        data = json.loads(path.read_text())
        for entry in data:
            entry.pop("resource")
        path.write_text(json.dumps(data))
        legacy = OAuthStorage(persist_path=path)
        assert legacy.get_token(bound["access_token"]).resource is None


# ============ Form-encoded token endpoint, RFC 6749 errors, audience, escaping ============


@pytest.fixture(autouse=False)
def _fresh_limiters():
    from pocketpaw.security.rate_limiter import api_limiter, auth_limiter

    auth_limiter._buckets.clear()
    api_limiter._buckets.clear()


GENERIC_GRANT = "The grant is invalid, expired, revoked, or was issued to another client."
EMPTY_FORM = {"content": b"", "headers": {"content-type": "application/x-www-form-urlencoded"}}


@pytest.mark.usefixtures("_fresh_limiters")
class TestRfcTokenEndpoint:
    def _code(self, client, resource=MCP_RESOURCE):
        verifier, challenge = _make_pkce_pair()
        form = {
            "action": "allow",
            "client_id": "test-mcp",
            "redirect_uri": "https://client.example/cb",
            "scope": "sites:read",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if resource:
            form["resource"] = resource
        resp = client.post(
            "/api/v1/oauth/authorize/consent",
            data=_with_csrf(client, form),
            follow_redirects=False,
        )
        return verifier, parse_qs(urlparse(resp.headers["location"]).query)["code"][0]

    def test_form_encoded_exchange_refresh_revoke(self, client, server, mcp_client):
        verifier, code = self._code(client)
        resp = client.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "client_id": "test-mcp",
                "redirect_uri": "https://client.example/cb",
                "resource": MCP_RESOURCE,
            },
        )
        assert resp.status_code == 200
        assert resp.headers["cache-control"] == "no-store"
        body = resp.json()
        assert set(body) == {"access_token", "refresh_token", "token_type", "expires_in", "scope"}
        assert server.verify_access_token(body["access_token"]).resource == MCP_RESOURCE

        resp = client.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": body["refresh_token"],
                "client_id": "test-mcp",
            },
        )
        assert resp.status_code == 200
        new = resp.json()
        assert server.verify_access_token(new["access_token"]).resource == MCP_RESOURCE

        resp = client.post("/api/v1/oauth/revoke", data={"token": new["access_token"]})
        assert resp.status_code == 200
        assert resp.json() == {"revoked": True}
        assert server.verify_access_token(new["access_token"]) is None

    @pytest.mark.parametrize(
        "form, expected",
        [
            (
                {
                    "grant_type": "authorization_code",
                    "code": "x",
                    "code_verifier": "y",
                    "client_id": "test-mcp",
                },
                {"error": "invalid_grant", "error_description": GENERIC_GRANT},
            ),
            (
                {"grant_type": "refresh_token", "refresh_token": "pprt_nope", "client_id": "c"},
                {"error": "invalid_grant", "error_description": GENERIC_GRANT},
            ),
            ({"grant_type": "password"}, {"error": "unsupported_grant_type"}),
            (
                {"grant_type": "authorization_code", "code": "x"},
                {
                    "error": "invalid_request",
                    "error_description": "missing code_verifier, client_id",
                },
            ),
            ({}, {"error": "invalid_request", "error_description": "missing grant_type"}),
        ],
    )
    def test_form_errors_use_rfc6749_shape(self, client, form, expected):
        kwargs = {"data": form} if form else EMPTY_FORM
        resp = client.post("/api/v1/oauth/token", **kwargs)
        assert resp.status_code == 400
        assert resp.json() == expected
        assert resp.headers["cache-control"] == "no-store"

    def test_form_refresh_with_other_resource_is_invalid_target(self, client, mcp_client):
        verifier, code = self._code(client)
        body = client.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "client_id": "test-mcp",
            },
        ).json()
        resp = client.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": body["refresh_token"],
                "client_id": "test-mcp",
                "resource": "https://evil.example/mcp",
            },
        )
        assert (resp.status_code, resp.json()) == (400, {"error": "invalid_target"})

    def test_form_revoke_without_token(self, client):
        resp = client.post("/api/v1/oauth/revoke", **EMPTY_FORM)
        assert resp.status_code == 400
        assert resp.json()["error"] == "invalid_request"

    def test_desktop_json_errors_keep_detail_shape(self, client):
        resp = client.post(
            "/api/v1/oauth/token",
            json={
                "grant_type": "authorization_code",
                "code": "x",
                "code_verifier": "y",
                "client_id": "pocketpaw-desktop",
            },
        )
        assert (resp.status_code, resp.json()) == (400, {"detail": "invalid_code"})
        assert "cache-control" not in resp.headers
        resp = client.post("/api/v1/oauth/token", json={"grant_type": "password"})
        assert resp.status_code == 422
        assert resp.json()["detail"][0]["loc"] == ["body", "grant_type"]
        resp = client.post(
            "/api/v1/oauth/token",
            content=b"{not json",
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 422
        resp = client.post("/api/v1/oauth/revoke", json={})
        assert resp.status_code == 422

    def test_consent_escapes_every_reflected_value(self, client):
        _, challenge = _make_pkce_pair()
        payload = '"><script>alert(1)</script>'
        resp = client.get(
            "/api/v1/oauth/authorize",
            params={
                "client_id": "pocketpaw-desktop",
                "redirect_uri": "tauri://oauth-callback",
                "code_challenge": challenge + payload,
                "code_challenge_method": payload,
                "scope": "chat " + payload,
                "state": payload,
            },
        )
        assert resp.status_code == 200
        assert "<script>" not in resp.text
        assert 'name="state" value="&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"' in resp.text


class TestResourceBoundTokensOffMcp:
    @pytest.fixture
    def app_client(self, server, monkeypatch):
        import pocketpaw.api.oauth2.server as mod
        from pocketpaw.dashboard import app
        from pocketpaw.security.rate_limiter import api_limiter, auth_limiter

        monkeypatch.setattr(mod, "_server", server)
        monkeypatch.setattr("pocketpaw.dashboard_auth._is_genuine_localhost", lambda r: False)
        auth_limiter._buckets.clear()
        api_limiter._buckets.clear()
        return TestClient(app, raise_server_exceptions=False)

    def test_unbound_lookup(self, server, mcp_client):
        bound, _ = _issue(
            server, "test-mcp", "https://client.example/cb", "sites:read", MCP_RESOURCE
        )
        plain, _ = _issue(server, "pocketpaw-desktop", "tauri://oauth-callback", "chat")
        assert server.verify_access_token(bound["access_token"]) is not None
        assert server.verify_unbound_access_token(bound["access_token"]) is None
        assert server.verify_unbound_access_token(plain["access_token"]) is not None

    def test_bound_token_refused_on_api_route_desktop_token_works(
        self, app_client, server, mcp_client
    ):
        bound, _ = _issue(
            server, "test-mcp", "https://client.example/cb", "sites:read", MCP_RESOURCE
        )
        plain, _ = _issue(server, "pocketpaw-desktop", "tauri://oauth-callback", "chat")
        route = "/api/channels/status"
        hdr = {"Authorization": f"Bearer {bound['access_token']}"}
        assert app_client.get(route, headers=hdr).status_code == 401
        assert app_client.get(route, params={"token": bound["access_token"]}).status_code == 401
        resp = app_client.get(route, headers={"Authorization": f"Bearer {plain['access_token']}"})
        assert resp.status_code != 401

    def test_bound_token_refused_at_cookie_login(self, app_client, server, mcp_client):
        bound, _ = _issue(
            server, "test-mcp", "https://client.example/cb", "sites:read", MCP_RESOURCE
        )
        plain, _ = _issue(server, "pocketpaw-desktop", "tauri://oauth-callback", "chat")
        # dashboard_auth's login, then v1/auth.py's (shadowed by ee in the full app).
        from pocketpaw.api.v1.auth import router as v1_auth_router

        v1_app = FastAPI()
        v1_app.include_router(v1_auth_router, prefix="/api/v1")
        for c, path in (
            (app_client, "/api/auth/login"),
            (TestClient(v1_app), "/api/v1/auth/login"),
        ):
            assert c.post(path, json={"token": bound["access_token"]}).status_code == 401
            assert c.post(path, json={"token": plain["access_token"]}).status_code == 200


# ============ Consent requires a signed-in principal and a CSRF token ============


@pytest.fixture
def full_app_client(server, monkeypatch):
    """The real dashboard app with the localhost bypass off (a remote caller)."""
    import pocketpaw.api.oauth2.server as mod
    from pocketpaw.dashboard import app
    from pocketpaw.security.rate_limiter import api_limiter, auth_limiter

    monkeypatch.setattr(mod, "_server", server)
    monkeypatch.setattr("pocketpaw.dashboard_auth._is_genuine_localhost", lambda r: False)
    auth_limiter._buckets.clear()
    api_limiter._buckets.clear()
    return TestClient(app, raise_server_exceptions=False)


class TestConsentBypass:
    def test_unauthenticated_consent_post_yields_no_code(self, full_app_client):
        _, challenge = _make_pkce_pair()
        resp = full_app_client.post(
            "/api/v1/oauth/authorize/consent",
            data={
                "action": "allow",
                "client_id": "pocketpaw-desktop",
                "redirect_uri": "http://localhost:9/",
                "scope": "admin",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            },
            follow_redirects=False,
        )
        assert "code=" not in resp.headers.get("location", "")
        assert resp.status_code == 401

    def test_signed_out_consent_page_is_401_without_csrf(self, full_app_client):
        _, challenge = _make_pkce_pair()
        resp = full_app_client.get(
            "/api/v1/oauth/authorize",
            params={
                "client_id": "pocketpaw-desktop",
                "redirect_uri": "tauri://oauth-callback",
                "code_challenge": challenge,
            },
        )
        assert resp.status_code == 401
        assert "csrf_token" not in resp.text
        assert resp.headers["cache-control"] == "no-store"

    def test_signed_in_owner_desktop_flow_on_full_app(self, full_app_client, server, monkeypatch):
        monkeypatch.setattr("pocketpaw.dashboard_auth.get_access_token", lambda: "master-xyz")
        auth = {"Authorization": "Bearer master-xyz"}
        verifier, challenge = _make_pkce_pair()
        form = {
            "action": "allow",
            "client_id": "pocketpaw-desktop",
            "redirect_uri": "tauri://oauth-callback",
            "scope": "chat",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        params = {k: v for k, v in form.items() if k != "action"}
        page = full_app_client.get("/api/v1/oauth/authorize", params=params, headers=auth)
        assert page.status_code == 200
        import re

        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        resp = full_app_client.post(
            "/api/v1/oauth/authorize/consent",
            data={**form, "csrf_token": csrf},
            headers=auth,
            follow_redirects=False,
        )
        assert resp.status_code == 302
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        tok = full_app_client.post(
            "/api/v1/oauth/token",
            json={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "client_id": "pocketpaw-desktop",
            },
        )
        assert tok.status_code == 200
        record = server.verify_access_token(tok.json()["access_token"])
        assert record.user_id is None  # the instance owner, not a cloud user


class TestConsentCsrf:
    FORM = {
        "action": "allow",
        "client_id": "pocketpaw-desktop",
        "redirect_uri": "tauri://oauth-callback",
        "scope": "chat",
        "code_challenge": "c" * 43,
        "code_challenge_method": "S256",
    }

    def _post(self, client, data):
        return client.post("/api/v1/oauth/authorize/consent", data=data, follow_redirects=False)

    def test_missing_or_forged_csrf_refused(self, client):
        for bad in ({}, {"csrf_token": "1.x.y"}, {"csrf_token": "9999999999.n.deadbeef"}):
            resp = self._post(client, {**self.FORM, **bad})
            assert resp.status_code == 403
            assert "location" not in resp.headers

    def test_csrf_is_single_use(self, client):
        data = _with_csrf(client, self.FORM)
        assert self._post(client, data).status_code == 302
        assert self._post(client, data).status_code == 403

    def test_csrf_bound_to_requested_scope(self, client):
        data = _with_csrf(client, self.FORM)
        assert self._post(client, {**data, "scope": "admin"}).status_code == 403

    def test_expired_csrf_refused(self, client, monkeypatch):
        import pocketpaw.api.v1.oauth2 as routes

        data = _with_csrf(client, self.FORM)
        real = routes.time.time
        monkeypatch.setattr(routes.time, "time", lambda: real() + routes._CSRF_TTL + 5)
        assert self._post(client, data).status_code == 403

    def test_superuser_cloud_user_id_stamped_on_code_and_tokens(self, test_app, server):
        app = FastAPI()

        @app.middleware("http")
        async def _cloud_superuser(request, call_next):
            # ee_auth_bridge marks platform superusers full_access.
            request.state.ee_user_authenticated = True
            request.state.full_access = True
            request.state.user_id = "user-42"
            return await call_next(request)

        app.include_router(router, prefix="/api/v1")
        mod_server = server  # test_app installed it as the singleton
        c = TestClient(app)
        verifier, challenge = _make_pkce_pair()
        form = {**self.FORM, "code_challenge": challenge}
        resp = self._post(c, _with_csrf(c, form))
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        body, err = mod_server.exchange(code, "pocketpaw-desktop", verifier)
        assert err is None
        assert mod_server.verify_access_token(body["access_token"]).user_id == "user-42"
        new, _ = mod_server.refresh(body["refresh_token"])
        assert mod_server.verify_access_token(new["access_token"]).user_id == "user-42"

    def test_token_holder_without_session_cannot_consent(self, server, mcp_client):
        app = FastAPI()

        @app.middleware("http")
        async def _oauth_only(request, call_next):
            request.state.oauth_token = object()  # authenticated by a ppat_, not a session
            request.state.full_access = False
            return await call_next(request)

        app.include_router(router, prefix="/api/v1")
        resp = self._post(TestClient(app), dict(self.FORM))
        assert resp.status_code == 401


# ============ Review must-fixes and hardening ============


def _ws_scope(token):
    return {
        "type": "websocket",
        "path": "/ws",
        "query_string": f"token={token}".encode(),
        "headers": [],
        "client": ("10.0.0.9", 5000),
    }


class TestWebSocketAudience:
    def _tokens(self, server, mcp_client):
        bound, _ = _issue(
            server, "test-mcp", "https://client.example/cb", "sites:read", MCP_RESOURCE
        )
        plain, _ = _issue(server, "pocketpaw-desktop", "tauri://oauth-callback", "chat")
        return bound["access_token"], plain["access_token"]

    def test_ws_scope_handshake_refuses_bound_token(self, server, mcp_client, monkeypatch):
        import pocketpaw.api.oauth2.server as mod
        import pocketpaw.dashboard_auth as da

        monkeypatch.setattr(mod, "_server", server)
        monkeypatch.setattr(da, "_is_genuine_localhost", lambda r: False)
        bound, plain = self._tokens(server, mcp_client)
        assert da._ws_scope_auth_ok(_ws_scope(bound)) is False
        assert da._ws_scope_auth_ok(_ws_scope(plain)) is True

    async def test_dashboard_ws_refuses_bound_token(self, server, mcp_client, monkeypatch):
        from unittest.mock import AsyncMock, MagicMock

        import pocketpaw.api.oauth2.server as mod
        from pocketpaw.dashboard_ws import websocket_handler
        from pocketpaw.security.rate_limiter import ws_limiter

        monkeypatch.setattr(mod, "_server", server)
        ws_limiter._buckets.clear()
        bound, _ = self._tokens(server, mcp_client)
        ws = MagicMock()
        ws.client.host = "10.0.0.9"
        ws.headers = {}
        ws.cookies = {}
        ws.close = AsyncMock()
        ws.accept = AsyncMock()
        await websocket_handler(
            ws,
            bound,
            None,
            _is_genuine_localhost_fn=lambda w: False,
            _get_access_token_fn=lambda: "master-xyz",
        )
        ws.close.assert_awaited_once()
        assert ws.close.await_args.kwargs["code"] == 4003


class TestConsentNoOpenRedirect:
    @pytest.mark.parametrize("action", ["deny", "allow"])
    def test_unregistered_redirect_uri_renders_page(self, client, action):
        resp = client.post(
            "/api/v1/oauth/authorize/consent",
            data={
                "action": action,
                "client_id": "pocketpaw-desktop",
                "redirect_uri": "https://evil.example/x",
                "scope": "chat",
                "code_challenge": "c" * 43,
                "state": "s",
            },
            follow_redirects=False,
        )
        assert resp.status_code == 400
        assert "location" not in resp.headers

    def test_unknown_client_renders_page(self, client):
        resp = client.post(
            "/api/v1/oauth/authorize/consent",
            data={"action": "deny", "client_id": "nope", "redirect_uri": "https://evil.example/x"},
            follow_redirects=False,
        )
        assert resp.status_code == 400
        assert "location" not in resp.headers

    def test_redirect_uri_is_escaped_on_consent_page(self, client):
        # Loopback redirects match on path only, so the query reaches the page.
        uri = 'http://localhost:5555/?a="><script>alert(1)</script>'
        resp = client.get(
            "/api/v1/oauth/authorize",
            params={"client_id": "pocketpaw-desktop", "redirect_uri": uri, "code_challenge": "c"},
        )
        assert resp.status_code == 200
        assert "<script>" not in resp.text
        assert "&quot;&gt;&lt;script&gt;" in resp.text

    def test_consent_page_not_cached(self, client):
        resp = client.get(
            "/api/v1/oauth/authorize",
            params={
                "client_id": "pocketpaw-desktop",
                "redirect_uri": "tauri://oauth-callback",
                "code_challenge": "c",
            },
        )
        assert resp.headers["cache-control"] == "no-store"


class TestHardening:
    @pytest.mark.parametrize(
        "resource, ok",
        [
            ("https://api.example.test/mcp", True),
            ("http://localhost:8888/mcp", True),
            ("http://127.0.0.1/mcp", True),
            ("http://[::1]:8888/mcp", True),
            ("http://api.example.test/mcp", False),
            ("javascript://x/", False),
            ("https://a.test/" + "x" * 512, False),
            ("https://a.test/mcp#f", False),
        ],
    )
    def test_resource_rules(self, resource, ok):
        from pocketpaw.api.oauth2.server import _valid_resource

        assert _valid_resource(resource) is ok

    def test_refresh_token_expires(self, server):
        from datetime import timedelta

        from pocketpaw.api.oauth2.server import REFRESH_TOKEN_TTL

        result, _ = _issue(server, "pocketpaw-desktop", "tauri://oauth-callback", "chat")
        tok = server.storage.get_token(result["access_token"])
        tok.created_at -= REFRESH_TOKEN_TTL + timedelta(minutes=1)
        assert server.refresh(result["refresh_token"]) == (None, "invalid_refresh_token")

    def test_refresh_requires_same_client(self, server):
        result, _ = _issue(server, "pocketpaw-desktop", "tauri://oauth-callback", "chat")
        assert server.refresh(result["refresh_token"], client_id="other") == (
            None,
            "client_mismatch",
        )
        ok, err = server.refresh(result["refresh_token"], client_id="pocketpaw-desktop")
        assert err is None and ok is not None

    def test_rfc_refresh_with_wrong_client_is_generic_invalid_grant(self, client, server):
        result, _ = _issue(server, "pocketpaw-desktop", "tauri://oauth-callback", "chat")
        resp = client.post(
            "/api/v1/oauth/token",
            data={
                "grant_type": "refresh_token",
                "refresh_token": result["refresh_token"],
                "client_id": "other",
            },
        )
        assert (resp.status_code, resp.json()) == (
            400,
            {"error": "invalid_grant", "error_description": GENERIC_GRANT},
        )

    @pytest.mark.parametrize("path", ["/api/v1/oauth/token", "/api/v1/oauth/revoke"])
    def test_duplicate_form_params_refused(self, client, path):
        resp = client.post(
            path,
            content=b"grant_type=refresh_token&token=a&token=b&refresh_token=x&refresh_token=y",
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
        assert resp.status_code == 400
        assert resp.json() == {
            "error": "invalid_request",
            "error_description": "duplicate parameter",
        }


# ============ Only a full-access principal may mint unbound or non-sites tokens ============


@pytest.fixture
def cloud_user_client(test_app, server, issuer_env, monkeypatch):
    """A signed-in, active, NOT superuser cloud user, state stamped as ee_auth_bridge does.
    Provider hooks are off (the OSS shape) unless a test installs them."""
    from pocketpaw.api.v1 import oauth2 as oauth2_mod
    from pocketpaw.security.rate_limiter import api_limiter, auth_limiter

    monkeypatch.setattr(oauth2_mod, "_auth_hook", lambda name: None)

    auth_limiter._buckets.clear()
    api_limiter._buckets.clear()
    app = FastAPI()

    @app.middleware("http")
    async def _cloud_user(request, call_next):
        request.state.workspace_id = "ws-7"
        request.state.user_id = "user-42"
        request.state.ee_user_authenticated = True
        request.state.full_access = False
        return await call_next(request)

    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


class TestCloudUserConsentLimits:
    DESKTOP_ADMIN = {
        "client_id": "pocketpaw-desktop",
        "redirect_uri": "tauri://oauth-callback",
        "scope": "admin chat",
        "code_challenge": "c" * 43,
        "code_challenge_method": "S256",
        "state": "",
    }

    def _mcp_form(self, **over):
        return {
            "client_id": "test-mcp",
            "redirect_uri": "https://client.example/cb",
            "scope": "sites:read sites:write",
            "code_challenge": "c" * 43,
            "code_challenge_method": "S256",
            "state": "",
            "resource": MCP_RESOURCE,
            **over,
        }

    def test_cloud_user_cannot_open_desktop_admin_consent(self, cloud_user_client):
        resp = cloud_user_client.get("/api/v1/oauth/authorize", params=self.DESKTOP_ADMIN)
        assert resp.status_code == 403
        assert "csrf_token" not in resp.text

    def test_cloud_user_cannot_post_desktop_admin_consent(self, cloud_user_client):
        from pocketpaw.api.v1.oauth2 import _make_csrf

        f = self.DESKTOP_ADMIN
        csrf = _make_csrf(
            "user:user-42",
            [f["client_id"], f["redirect_uri"], f["scope"], f["code_challenge"], "S256", "", ""],
        )
        resp = cloud_user_client.post(
            "/api/v1/oauth/authorize/consent",
            data={**f, "action": "allow", "csrf_token": csrf},
            follow_redirects=False,
        )
        assert resp.status_code == 403
        assert "location" not in resp.headers

    @pytest.mark.parametrize(
        "over",
        [
            {"resource": None},
            {"resource": "https://other.example.test/mcp"},
            {"resource": ISSUER + "/api"},
        ],
    )
    def test_cloud_user_needs_the_mcp_resource(self, cloud_user_client, mcp_client, over):
        form = {k: v for k, v in self._mcp_form(**over).items() if v is not None}
        resp = cloud_user_client.get("/api/v1/oauth/authorize", params=form)
        assert resp.status_code == 403

    def test_cloud_user_gets_bound_sites_token_with_user_and_workspace(
        self, cloud_user_client, server, mcp_client
    ):
        verifier, challenge = _make_pkce_pair()
        form = {**self._mcp_form(code_challenge=challenge), "action": "allow"}
        resp = cloud_user_client.post(
            "/api/v1/oauth/authorize/consent",
            data=_with_csrf(cloud_user_client, form),
            follow_redirects=False,
        )
        assert resp.status_code == 302
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        body, err = server.exchange(code, "test-mcp", verifier)
        assert err is None
        tok = server.verify_access_token(body["access_token"])
        assert (tok.resource, tok.user_id, tok.workspace_id) == (MCP_RESOURCE, "user-42", "ws-7")
        assert tok.scopes == ["sites:read", "sites:write"]
        new, _ = server.refresh(body["refresh_token"])
        tok2 = server.verify_access_token(new["access_token"])
        assert (tok2.user_id, tok2.workspace_id) == ("user-42", "ws-7")


# ============ Tokens issued before the consent fix are dead (grant-version marker) ============


def _legacy_token_file(path, access="ppat_legacyAAAA", refresh="pprt_legacyBBBB"):
    """A token record in the pre-fix shape: no grant_v, no resource, no user_id."""
    import json
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    path.write_text(
        json.dumps(
            [
                {
                    "access_token": access,
                    "refresh_token": refresh,
                    "client_id": "pocketpaw-desktop",
                    "scope": "admin chat",
                    "token_type": "Bearer",
                    "expires_at": (now + timedelta(hours=1)).isoformat(),
                    "created_at": now.isoformat(),
                    "revoked": False,
                }
            ]
        )
    )
    return access, refresh


class TestLegacyTokensRefused:
    def test_legacy_record_refused_by_lookup_and_refresh(self, tmp_path):
        access, refresh = _legacy_token_file(tmp_path / "t.json")
        srv = AuthorizationServer(OAuthStorage(persist_path=tmp_path / "t.json"))
        assert srv.verify_unbound_access_token(access) is None
        assert srv.verify_access_token(access) is None
        assert srv.refresh(refresh) == (None, "invalid_refresh_token")

    def test_legacy_record_refused_on_lookup_even_if_in_memory(self, tmp_path):
        from pocketpaw.api.oauth2.models import OAuthToken

        storage = OAuthStorage(persist_path=tmp_path / "t.json")
        legacy = OAuthToken(access_token="ppat_x", refresh_token="pprt_x", client_id="c", scope="")
        legacy.grant_v = None
        storage._tokens["ppat_x"] = legacy
        storage._refresh_index["pprt_x"] = "ppat_x"
        assert storage.get_token("ppat_x") is None
        assert storage.get_token_by_refresh("pprt_x") is None

    def test_legacy_record_dropped_from_file_on_next_save(self, tmp_path):
        import json

        path = tmp_path / "t.json"
        access, _ = _legacy_token_file(path)
        srv = AuthorizationServer(OAuthStorage(persist_path=path))
        new, _ = _issue(srv, "pocketpaw-desktop", "tauri://oauth-callback", "chat")
        saved = json.loads(path.read_text())
        assert [e["access_token"] for e in saved] == [new["access_token"]]
        assert saved[0]["grant_v"] == 2

    def test_new_records_carry_marker(self, server):
        result, _ = _issue(server, "pocketpaw-desktop", "tauri://oauth-callback", "chat")
        assert server.storage.get_token(result["access_token"]).grant_v == 2

    def test_legacy_token_refused_at_both_cookie_logins(self, tmp_path, monkeypatch):
        import pocketpaw.api.oauth2.server as mod
        from pocketpaw.api.v1.auth import router as v1_auth_router
        from pocketpaw.dashboard import app
        from pocketpaw.security.rate_limiter import api_limiter, auth_limiter

        access, _ = _legacy_token_file(tmp_path / "t.json")
        srv = AuthorizationServer(OAuthStorage(persist_path=tmp_path / "t.json"))
        monkeypatch.setattr(mod, "_server", srv)
        monkeypatch.setattr("pocketpaw.dashboard_auth._is_genuine_localhost", lambda r: False)
        auth_limiter._buckets.clear()
        api_limiter._buckets.clear()
        v1_app = FastAPI()
        v1_app.include_router(v1_auth_router, prefix="/api/v1")
        full = TestClient(app, raise_server_exceptions=False)
        for c, path in ((full, "/api/auth/login"), (TestClient(v1_app), "/api/v1/auth/login")):
            assert c.post(path, json={"token": access}).status_code == 401


class TestIssuerBlankEnv:
    def test_blank_env_is_treated_as_unset_not_host_header(self, monkeypatch, test_app):
        monkeypatch.setenv("POCKETPAW_PUBLIC_BASE_URL", "   ")
        test_app.include_router(well_known_router)
        body = (
            TestClient(test_app)
            .get("/.well-known/oauth-authorization-server", headers={"host": "evil.example"})
            .json()
        )
        assert body["issuer"] == "http://localhost:8888"


# ============ MCP consent: sign-in redirect and the workspace picker ============


class TestMcpConsentWorkspace:
    @pytest.fixture
    def hooks(self, monkeypatch):
        from pocketpaw.api.v1 import oauth2 as mod

        state = {"workspaces": [("ws-a", "Acme"), ("ws-b", "Bakery")], "ensured": []}

        async def member_workspaces(user_id):
            return list(state["workspaces"])

        async def ensure_personal_workspace(user_id):
            state["ensured"].append(user_id)
            return "ws-new"

        impl = {
            "member_workspaces": member_workspaces,
            "ensure_personal_workspace": ensure_personal_workspace,
            "sign_in_url": lambda rt: "https://api.example.test/signin?next=" + rt,
        }
        monkeypatch.setattr(mod, "_auth_hook", lambda name: impl.get(name))
        return state

    def _form(self, challenge="c" * 43):
        return {
            "client_id": "test-mcp",
            "redirect_uri": "https://client.example/cb",
            "scope": "sites:read sites:write",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "",
            "resource": MCP_RESOURCE,
        }

    def _page_fields(self, client, form):
        import re

        page = client.get("/api/v1/oauth/authorize", params=form)
        assert page.status_code == 200, page.text
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        offered = re.search(r'name="workspaces_offered" value="([^"]*)"', page.text).group(1)
        return page.text, {**form, "csrf_token": csrf, "workspaces_offered": offered}

    def _post(self, client, data):
        return client.post(
            "/api/v1/oauth/authorize/consent",
            data={**data, "action": "allow"},
            follow_redirects=False,
        )

    def test_page_offers_member_workspaces_in_plain_words(
        self, cloud_user_client, mcp_client, hooks
    ):
        text, _ = self._page_fields(cloud_user_client, self._form())
        assert '<select name="workspace_id">' in text
        assert "Acme" in text and "Bakery" in text
        assert "See your sites" in text and "Build and edit your sites" in text

    def test_consent_binds_the_chosen_workspace(self, cloud_user_client, server, mcp_client, hooks):
        verifier, challenge = _make_pkce_pair()
        _, data = self._page_fields(cloud_user_client, self._form(challenge))
        resp = self._post(cloud_user_client, {**data, "workspace_id": "ws-b"})
        assert resp.status_code == 302
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        body, err = server.exchange(code, "test-mcp", verifier)
        assert err is None
        assert server.verify_access_token(body["access_token"]).workspace_id == "ws-b"

    def test_a_workspace_not_offered_is_refused(self, cloud_user_client, mcp_client, hooks):
        hooks["workspaces"] = [("ws-a", "Acme")]
        _, data = self._page_fields(cloud_user_client, self._form())
        hooks["workspaces"] = [("ws-a", "Acme"), ("ws-b", "Bakery")]  # a member, not offered
        resp = self._post(cloud_user_client, {**data, "workspace_id": "ws-b"})
        assert resp.status_code == 403 and "location" not in resp.headers
        assert "Request expired" in resp.text
        _, data = self._page_fields(cloud_user_client, self._form())
        resp = self._post(cloud_user_client, {**data, "workspace_id": "ws-evil"})
        assert resp.status_code == 403 and "location" not in resp.headers

    def test_tampering_the_offered_set_breaks_csrf(self, cloud_user_client, mcp_client, hooks):
        _, data = self._page_fields(cloud_user_client, self._form())
        data = {**data, "workspaces_offered": "ws-a ws-b ws-evil", "workspace_id": "ws-evil"}
        resp = self._post(cloud_user_client, data)
        assert resp.status_code == 403 and "Request expired" in resp.text

    def test_membership_is_rechecked_on_post(self, cloud_user_client, mcp_client, hooks):
        _, data = self._page_fields(cloud_user_client, self._form())
        hooks["workspaces"] = [("ws-a", "Acme")]  # removed from ws-b meanwhile
        resp = self._post(cloud_user_client, {**data, "workspace_id": "ws-b"})
        assert resp.status_code == 403 and "not a member" in resp.text

    def test_no_workspace_creates_a_personal_one_on_allow_only(
        self, cloud_user_client, server, mcp_client, hooks
    ):
        hooks["workspaces"] = []
        verifier, challenge = _make_pkce_pair()
        text, data = self._page_fields(cloud_user_client, self._form(challenge))
        assert "personal workspace" in text and hooks["ensured"] == []
        resp = self._post(cloud_user_client, {**data, "workspace_id": "new"})
        assert resp.status_code == 302 and hooks["ensured"] == ["user-42"]
        code = parse_qs(urlparse(resp.headers["location"]).query)["code"][0]
        body, _ = server.exchange(code, "test-mcp", verifier)
        assert server.verify_access_token(body["access_token"]).workspace_id == "ws-new"

    def test_signed_out_mcp_authorize_redirects_to_sign_in(
        self, test_app, server, issuer_env, mcp_client, hooks
    ):
        from urllib.parse import unquote

        from pocketpaw.security.rate_limiter import auth_limiter

        auth_limiter._buckets.clear()
        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        resp = TestClient(app).get(
            "/api/v1/oauth/authorize", params=self._form(), follow_redirects=False
        )
        assert resp.status_code == 302
        location = resp.headers["location"]
        assert location.startswith("https://api.example.test/signin?next=/api/v1/oauth/authorize?")
        assert "client_id=test-mcp" in unquote(location)

    def test_signed_out_desktop_authorize_keeps_the_401_page(self, test_app, server, hooks):
        from pocketpaw.security.rate_limiter import auth_limiter

        auth_limiter._buckets.clear()
        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        resp = TestClient(app).get(
            "/api/v1/oauth/authorize",
            params={
                "client_id": "pocketpaw-desktop",
                "redirect_uri": "tauri://oauth-callback",
                "code_challenge": "c" * 43,
            },
            follow_redirects=False,
        )
        assert resp.status_code == 401

    def test_control_character_in_a_bound_field_is_400(self, cloud_user_client, mcp_client, hooks):
        # \x1f is the CSRF message separator: a state carrying it could shift fields.
        form = {**self._form(), "state": "S\x1fsites:publish"}
        resp = cloud_user_client.get("/api/v1/oauth/authorize", params=form)
        assert resp.status_code == 400 and "csrf_token" not in resp.text
        _, data = self._page_fields(cloud_user_client, self._form())
        resp = self._post(cloud_user_client, {**data, "state": "S\x1fX"})
        assert resp.status_code == 400 and "location" not in resp.headers
        resp = self._post(cloud_user_client, {**data, "workspace_id": "ws-a\x00"})
        assert resp.status_code == 400

    def test_a_failed_workspace_lookup_refuses_instead_of_offering_new(
        self, cloud_user_client, mcp_client, hooks, monkeypatch
    ):
        from pocketpaw.api.v1 import oauth2 as mod

        _, data = self._page_fields(cloud_user_client, self._form())
        real = mod._auth_hook

        async def broken(user_id):
            raise RuntimeError("db down")

        monkeypatch.setattr(
            mod, "_auth_hook", lambda n: broken if n == "member_workspaces" else real(n)
        )
        page = cloud_user_client.get("/api/v1/oauth/authorize", params=self._form())
        assert page.status_code == 503 and "Try again" in page.text
        assert "personal workspace" not in page.text and "csrf_token" not in page.text
        resp = self._post(cloud_user_client, {**data, "workspace_id": "ws-b"})
        assert resp.status_code == 503 and "location" not in resp.headers

    @pytest.mark.parametrize(
        "bad",
        [
            "https://evil.example/api/v1/oauth/authorize?x=1",
            "//evil.example/api/v1/oauth/authorize?x=1",
            "/api/v1/oauth/authorize",
            "/api/v1/other?x=1",
            "/api/v1/oauth/authorize?x=1\\@evil",
            "/api/v1/oauth/authorize?x=1\r\nSet-Cookie: a=b",
        ],
    )
    def test_return_to_must_be_this_authorize_page(self, bad):
        from pocketpaw.api.v1.oauth2 import safe_return_to

        assert safe_return_to(bad) is None
        assert safe_return_to("/api/v1/oauth/authorize?client_id=x") is not None
