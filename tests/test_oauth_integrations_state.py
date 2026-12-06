"""OAuth integration state is a single-use server-side nonce (#999).

The callback must only store tokens for a flow this server started: forged,
legacy-shaped, replayed and expired states are refused before any code
exchange, the bucket comes from the server-side record (never the callback
URL), and nothing from the query string reaches the HTML unescaped.
"""

from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from pocketpaw.api.v1 import oauth_integrations as mod

_AUTHORIZE = "/api/v1/oauth/integrations/authorize"
_CALLBACK = "/api/v1/oauth/integrations/callback"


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
        # Stands in for the EE auth bridge: X-User marks a signed-in member.
        user = request.headers.get("x-user")
        if user:
            request.state.user_id = user
            request.state.ee_user_authenticated = True
        return await call_next(request)

    app.include_router(mod.router, prefix="/api/v1")
    return TestClient(app, follow_redirects=False), calls


def _start(client, *, user_id: str = "", as_user: str = "") -> str:
    params = {"service": "google_gmail"}
    if user_id:
        params["user_id"] = user_id
    resp = client.get(_AUTHORIZE, params=params, headers={"x-user": as_user} if as_user else {})
    assert resp.status_code in (302, 307), resp.text
    return parse_qs(urlparse(resp.headers["location"]).query)["state"][0]


def _finish(client, state: str, *, as_user: str = ""):
    return client.get(
        _CALLBACK,
        params={"code": "c", "state": state},
        headers={"x-user": as_user} if as_user else {},
    )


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


def test_pending_states_are_bounded(exchanges) -> None:
    client, _calls = exchanges
    first = _start(client)
    for _ in range(mod._MAX_PENDING):
        _start(client)
    assert len(mod._pending) <= mod._MAX_PENDING
    assert _finish(client, first).status_code == 403  # oldest was evicted


def test_error_param_is_escaped(exchanges) -> None:
    client, _calls = exchanges
    resp = client.get(_CALLBACK, params={"error": "<script>alert(1)</script>"})
    assert "<script>" not in resp.text
    assert "&lt;script&gt;" in resp.text


def test_exception_text_is_escaped(exchanges, monkeypatch) -> None:
    client, _calls = exchanges

    async def _boom(self, **_k):
        raise RuntimeError("<img src=x onerror=alert(1)>")

    monkeypatch.setattr("pocketpaw.clients.oauth.OAuthManager.exchange_code", _boom)
    resp = _finish(client, _start(client))
    assert "<img" not in resp.text
