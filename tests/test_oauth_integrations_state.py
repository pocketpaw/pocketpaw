"""OAuth integration state is a single-use server-side nonce (#999).

The callback must only store tokens for a flow this server started: forged,
legacy-shaped, replayed and expired states are refused before any code
exchange, the bucket comes from the server-side record (never the callback
URL), and nothing from the query string reaches the HTML unescaped. Every
route needs an authenticated caller, a plain member only ever writes their own
bucket, and the old dashboard URLs (/api/oauth/authorize, /oauth/callback) run
the same handlers.
"""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from pocketpaw.api.v1 import oauth_integrations as mod

# The conftest default grants every request full access; these tests are about
# who is allowed, so they run with real scope checks.
pytestmark = pytest.mark.enforce_scope

_AUTHORIZE = "/api/v1/oauth/integrations/authorize"
_CALLBACK = "/api/v1/oauth/integrations/callback"
_DISCONNECT = "/api/v1/oauth/integrations/disconnect"
_LEGACY_AUTHORIZE = "/api/oauth/authorize"
_LEGACY_CALLBACK = "/oauth/callback"
_OWNER = {"x-owner": "1"}  # local owner: full access, no member identity


@pytest.fixture
def exchanges(monkeypatch):
    """Client plus the list of exchange_code calls the callback made."""
    calls: list[dict] = []

    async def _exchange(self, **kwargs):
        calls.append(kwargs)

    async def _connect(*_a, **_k):
        return None

    settings = SimpleNamespace(
        web_port=8888,
        google_oauth_client_id="cid",
        google_oauth_client_secret="secret",
        spotify_client_id="sid",
        spotify_client_secret="ssecret",
    )
    monkeypatch.setattr("pocketpaw.config.Settings.load", staticmethod(lambda: settings))
    monkeypatch.setattr("pocketpaw.clients.oauth.OAuthManager.exchange_code", _exchange)
    monkeypatch.setattr(
        "pocketpaw.api.v1.connectors._get_registry", lambda: SimpleNamespace(connect=_connect)
    )
    getattr(mod, "_pending", {}).clear()

    app = FastAPI()

    @app.middleware("http")
    async def _fake_auth(request: Request, call_next):
        # Stands in for dashboard_auth + the EE auth bridge: X-User marks a
        # signed-in member, X-Owner a full-access caller (localhost, master
        # token, dashboard session). Neither header = anonymous.
        user = request.headers.get("x-user")
        if user:
            request.state.user_id = user
            request.state.ee_user_authenticated = True
        if request.headers.get("x-owner"):
            request.state.full_access = True
        return await call_next(request)

    app.include_router(mod.router, prefix="/api/v1")
    app.include_router(mod.legacy_router)
    return TestClient(app, follow_redirects=False), calls


def _who(as_user: str) -> dict:
    return {"x-user": as_user} if as_user else _OWNER


def _start(client, *, user_id: str = "", as_user: str = "", path: str = _AUTHORIZE) -> str:
    params = {"service": "google_gmail"}
    if user_id:
        params["user_id"] = user_id
    resp = client.get(path, params=params, headers=_who(as_user))
    assert resp.status_code in (302, 307), resp.text
    return parse_qs(urlparse(resp.headers["location"]).query)["state"][0]


def _finish(client, state: str, *, as_user: str = "", path: str = _CALLBACK):
    return client.get(path, params={"code": "c", "state": state}, headers=_who(as_user))


def test_valid_flow_stores_tokens_in_the_bound_bucket(exchanges) -> None:
    client, calls = exchanges
    state = _start(client, user_id="alice")
    # Opaque: the state itself carries no provider, service or user id.
    assert "alice" not in state and "google" not in state and len(state) >= 32
    resp = _finish(client, state)
    assert resp.status_code == 200
    assert "Authorization Successful" in resp.text
    assert len(calls) == 1
    assert calls[0]["user_id"] == "alice"
    assert calls[0]["provider"] == "google" and calls[0]["service"] == "google_gmail"


def test_shared_bucket_flow_still_works_without_user_id(exchanges) -> None:
    client, calls = exchanges
    assert _finish(client, _start(client)).status_code == 200
    assert calls[0]["user_id"] is None


@pytest.mark.parametrize(
    "forged",
    ["google:google_gmail:victim", "google:google_gmail", "not-a-real-nonce", ""],
)
def test_forged_or_legacy_state_is_rejected(exchanges, forged) -> None:
    client, calls = exchanges
    _start(client, user_id="alice")  # a live flow exists; the forgery still fails
    resp = _finish(client, forged)
    assert resp.status_code == 403
    assert calls == []


def test_anonymous_callers_are_refused_everywhere(exchanges, monkeypatch) -> None:
    # Off genuine localhost /api/v1 is auth-optional in the middleware, so the
    # routes have to refuse an unauthenticated caller themselves.
    client, calls = exchanges
    deleted: list = []
    monkeypatch.setattr(
        "pocketpaw.clients.token_store.TokenStore.delete",
        lambda self, service, user_id=None: deleted.append((service, user_id)),
    )
    for path in (_AUTHORIZE, _LEGACY_AUTHORIZE):
        assert client.get(path, params={"service": "google_gmail"}).status_code == 403
    assert mod._pending == {}
    state = _start(client)
    for path in (_CALLBACK, _LEGACY_CALLBACK):
        assert client.get(path, params={"code": "c", "state": state}).status_code == 403
    assert calls == []
    assert client.post(_DISCONNECT, json={"service": "google_gmail"}).status_code == 403
    assert deleted == []


def test_member_without_user_id_gets_their_own_bucket_not_the_shared_one(exchanges) -> None:
    client, calls = exchanges
    assert _finish(client, _start(client, as_user="alice"), as_user="alice").status_code == 200
    assert calls[0]["user_id"] == "alice"


def test_member_disconnect_only_touches_their_own_bucket(exchanges, monkeypatch) -> None:
    client, _calls = exchanges
    deleted: list = []
    monkeypatch.setattr(
        "pocketpaw.clients.token_store.TokenStore.delete",
        lambda self, service, user_id=None: deleted.append((service, user_id)),
    )
    resp = client.post(_DISCONNECT, json={"service": "google_gmail"}, headers={"x-user": "alice"})
    assert resp.status_code == 200
    resp = client.post(_DISCONNECT, json={"service": "google_gmail"}, headers=_OWNER)
    assert resp.status_code == 200
    assert deleted == [("google_gmail", "alice"), ("google_gmail", None)]


def test_legacy_dashboard_urls_run_the_same_checks(exchanges) -> None:
    client, calls = exchanges
    # Forged and old-format states are refused on the old callback too.
    for forged in ("google:google_gmail", "nope"):
        assert _finish(client, forged, path=_LEGACY_CALLBACK).status_code == 403
    assert calls == []
    # The reflected-XSS payload from the review is escaped.
    payload = "<script src=https://cdn.jsdelivr.net/npm/x></script>"
    resp = client.get(_LEGACY_CALLBACK, params={"error": payload}, headers=_OWNER)
    assert "<script" not in resp.text and "&lt;script" in resp.text
    # A real flow still completes, and both legs use the old redirect URI that
    # existing Google console entries point at.
    resp = client.get(_LEGACY_AUTHORIZE, params={"service": "google_gmail"}, headers=_OWNER)
    query = parse_qs(urlparse(resp.headers["location"]).query)
    assert query["redirect_uri"] == ["http://localhost:8888/oauth/callback"]
    assert _finish(client, query["state"][0], path=_LEGACY_CALLBACK).status_code == 200
    assert calls[0]["redirect_uri"] == "http://localhost:8888/oauth/callback"
    # A state from one callback URL cannot be finished on the other.
    assert _finish(client, _start(client), path=_LEGACY_CALLBACK).status_code == 403


def test_dashboard_serves_the_legacy_urls_from_this_module() -> None:
    from pocketpaw import dashboard

    served = {
        r.path: r.endpoint.__module__
        for r in dashboard.app.routes
        if getattr(r, "path", "") in (_LEGACY_AUTHORIZE, _LEGACY_CALLBACK)
    }
    assert served == {_LEGACY_AUTHORIZE: mod.__name__, _LEGACY_CALLBACK: mod.__name__}


def test_replayed_state_is_rejected(exchanges) -> None:
    client, calls = exchanges
    state = _start(client, user_id="alice")
    assert _finish(client, state).status_code == 200
    assert _finish(client, state).status_code == 403
    assert len(calls) == 1


def test_expired_state_is_rejected(exchanges, monkeypatch) -> None:
    client, calls = exchanges
    state = _start(client, user_id="alice")
    later = mod.time.monotonic() + getattr(mod, "_STATE_TTL", 600) + 1
    monkeypatch.setattr(mod, "_now", lambda: later, raising=False)
    assert _finish(client, state).status_code == 403
    assert calls == []


def test_signed_in_member_cannot_start_a_flow_for_someone_else(exchanges) -> None:
    client, _calls = exchanges
    resp = client.get(
        _AUTHORIZE,
        params={"service": "google_gmail", "user_id": "victim"},
        headers={"x-user": "mallory"},
    )
    assert resp.status_code == 403


def test_state_started_by_one_member_cannot_be_finished_by_another(exchanges) -> None:
    # Login CSRF: mallory starts a flow, then gets alice's browser to load the
    # callback so mallory's Google account lands in a bucket alice uses.
    client, calls = exchanges
    state = _start(client, as_user="mallory")
    assert _finish(client, state, as_user="alice").status_code == 403
    assert calls == []
    # ...and the state is burnt, so mallory cannot reuse it either.
    assert _finish(client, state, as_user="mallory").status_code == 403


def test_pending_states_are_capped_per_caller(exchanges) -> None:
    # One member flooding authorize only ever evicts their own pending flows.
    client, calls = exchanges
    alice = _start(client, as_user="alice")
    first = _start(client, as_user="mallory")
    for _ in range(mod._MAX_PENDING_PER_CALLER):
        _start(client, as_user="mallory")
    mine = [r for r in mod._pending.values() if r["principal"] == "mallory"]
    assert len(mine) == mod._MAX_PENDING_PER_CALLER
    assert _finish(client, first, as_user="mallory").status_code == 403  # own oldest evicted
    assert _finish(client, alice, as_user="alice").status_code == 200
    assert len(calls) == 1


def test_error_param_is_escaped(exchanges) -> None:
    client, _calls = exchanges
    resp = client.get(_CALLBACK, params={"error": "<script>alert(1)</script>"}, headers=_OWNER)
    assert "<script>" not in resp.text
    assert "&lt;script&gt;" in resp.text


def test_exception_text_is_escaped(exchanges, monkeypatch) -> None:
    client, _calls = exchanges

    async def _boom(self, **_k):
        raise RuntimeError("<img src=x onerror=alert(1)>")

    monkeypatch.setattr("pocketpaw.clients.oauth.OAuthManager.exchange_code", _boom)
    resp = _finish(client, _start(client))
    assert "<img" not in resp.text


def test_dashboard_no_longer_lets_anonymous_callers_reach_the_legacy_callback() -> None:
    # /oauth/callback used to be auth-exempt, which is what made its reflected
    # error an unauthenticated XSS on the dashboard origin.
    from pocketpaw import dashboard

    client = TestClient(dashboard.app, follow_redirects=False)  # host "testclient": not localhost
    payload = "<script src=https://cdn.jsdelivr.net/npm/x></script>"
    # The old URL is stopped by the middleware (401); /api/v1 is auth-optional
    # there, so the v1 URL is stopped by the route's own dependency (403).
    for path, refused in ((_LEGACY_CALLBACK, 401), (_CALLBACK, 403)):
        resp = client.get(path, params={"error": payload})
        assert resp.status_code == refused, (path, resp.status_code)
        assert "<script" not in resp.text


def test_genuine_localhost_still_completes_the_flow_through_the_real_middleware(
    exchanges, monkeypatch
) -> None:
    # Single-user mode: no login, the local owner on 127.0.0.1. Every real flow
    # ends here because the redirect URI is localhost.
    from pocketpaw import dashboard

    _client, calls = exchanges
    monkeypatch.setattr("pocketpaw.dashboard_auth._is_genuine_localhost", lambda _r: True)
    client = TestClient(dashboard.app, follow_redirects=False)
    for authorize, callback in ((_LEGACY_AUTHORIZE, _LEGACY_CALLBACK), (_AUTHORIZE, _CALLBACK)):
        resp = client.get(authorize, params={"service": "google_gmail"})
        assert resp.status_code in (302, 307), (authorize, resp.status_code, resp.text)
        state = parse_qs(urlparse(resp.headers["location"]).query)["state"][0]
        done = client.get(callback, params={"code": "c", "state": state})
        assert done.status_code == 200 and "Authorization Successful" in done.text
        denied = client.get(callback, params={"error": "<b>access_denied</b>"})
        assert denied.status_code == 200 and "&lt;b&gt;" in denied.text
    assert [c["user_id"] for c in calls] == [None, None]
