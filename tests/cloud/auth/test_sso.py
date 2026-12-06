"""Tests for OIDC SSO config + login flow.

The login tests drive the real ``complete_login`` path and mock only the four
``oidc.*`` calls that talk to the identity provider. The account-binding
section pins the rule for who an SSO login may sign in: a member of the
workspace whose config is used, or an address under a domain that workspace
has DNS-verified.
"""

from __future__ import annotations

import os

os.environ.setdefault("POCKETPAW_HIBP_ENABLED", "false")
os.environ.setdefault("POCKETPAW_REDIS_URL", "redis://test:6379/0")
os.environ.setdefault(
    "POCKETPAW_SSO_REDIRECT_URI",
    "http://localhost:8888/api/v1/auth/sso/callback",
)

import fakeredis.aioredis
import pytest
import pytest_asyncio
from beanie import PydanticObjectId
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud._core import redis_client
from pocketpaw_ee.cloud._core.errors import Forbidden
from pocketpaw_ee.cloud._core.http import add_error_handler
from pocketpaw_ee.cloud.auth.core import UserCreate, UserManager, get_user_db
from pocketpaw_ee.cloud.auth.router import router as auth_router
from pocketpaw_ee.cloud.auth.sso import crypto, oidc
from pocketpaw_ee.cloud.auth.sso import service as sso_service
from pocketpaw_ee.cloud.models.user import User, WorkspaceMembership
from pocketpaw_ee.cloud.models.workspace import VerifiedDomain, Workspace

_ADMIN_EMAIL = "admin@acme.com"
_ADMIN_PASSWORD = "StrongPass123!"
_WS_SLUG = "acme"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _build_app() -> FastAPI:
    app = FastAPI()
    add_error_handler(app)
    app.include_router(auth_router, prefix="/api/v1")
    return app


async def _seed_admin_and_workspace() -> tuple[str, str]:
    async for db in get_user_db():
        manager = UserManager(db)
        admin = await manager.create(UserCreate(email=_ADMIN_EMAIL, password=_ADMIN_PASSWORD))
        break
    ws = Workspace(name="Acme", slug=_WS_SLUG, owner=str(admin.id))
    await ws.insert()
    admin.workspaces.append(
        WorkspaceMembership(workspace=str(ws.id), role="owner"),
    )
    admin.active_workspace = str(ws.id)
    await admin.save()
    return str(admin.id), str(ws.id)


@pytest_asyncio.fixture
async def env(mongo_db, monkeypatch):  # noqa: ARG001
    crypto._reset_for_tests()
    oidc._clear_discovery_cache()
    admin_id, ws_id = await _seed_admin_and_workspace()
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(redis_client, "get_redis", lambda: fake)
    app = _build_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        # Login as admin to get the cookie for admin routes
        resp = await client.post(
            "/api/v1/auth/login",
            data={"username": _ADMIN_EMAIL, "password": _ADMIN_PASSWORD},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert resp.status_code in (200, 204), resp.text
        yield client, admin_id, ws_id, fake


# ---------------------------------------------------------------------------
# Crypto + service unit tests
# ---------------------------------------------------------------------------


def test_crypto_roundtrip(monkeypatch):
    crypto._reset_for_tests()
    monkeypatch.setenv("AUTH_SECRET", "test-secret")
    monkeypatch.delenv("POCKETPAW_SSO_ENCRYPTION_KEY", raising=False)
    ct = crypto.encrypt("sso-client-secret")
    assert ct != "sso-client-secret"
    assert crypto.decrypt(ct) == "sso-client-secret"


@pytest.mark.asyncio
async def test_upsert_encrypts_secret(env):
    _client, _admin_id, ws_id, _fake = env
    cfg = await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    assert cfg.client_secret_encrypted != "super-secret"
    assert crypto.decrypt(cfg.client_secret_encrypted) == "super-secret"

    # Round-trip from doc.
    ws = await Workspace.get(PydanticObjectId(ws_id))
    assert ws is not None
    assert ws.sso_config is not None
    assert crypto.decrypt(ws.sso_config.client_secret_encrypted) == "super-secret"


# ---------------------------------------------------------------------------
# Login flow — happy path
# ---------------------------------------------------------------------------


_DISCOVERY = {
    "authorization_endpoint": "https://acme.okta.com/oauth2/v1/authorize",
    "token_endpoint": "https://acme.okta.com/oauth2/v1/token",
    "userinfo_endpoint": "https://acme.okta.com/oauth2/v1/userinfo",
    "jwks_uri": "https://acme.okta.com/oauth2/v1/keys",
}


async def _fake_discover(issuer, provider_key):
    return _DISCOVERY


async def _fake_exchange_code(
    token_endpoint,
    code,
    client_id,
    client_secret,
    redirect_uri,
    *,
    code_verifier=None,
):
    return {"id_token": "fake.id.token", "access_token": "fake-access-token"}


async def _fake_parse(id_token, jwks_uri, *, audience, issuer, nonce=None):
    return {
        "email": "newuser@acme.com",
        "name": "New User",
        "aud": audience,
        "iss": issuer,
        "nonce": nonce,
    }


async def _fake_userinfo(userinfo_endpoint, access_token):
    return {"email": "newuser@acme.com", "name": "New User", "email_verified": True}


async def _mark_domain(ws_id: str, domain: str, *, verified: bool) -> None:
    """Put a domain claim on the workspace, as ``workspace.domains`` would."""
    ws = await Workspace.get(PydanticObjectId(ws_id))
    assert ws is not None
    ws.verified_domains.append(
        VerifiedDomain(domain=domain, verification_token="paw-verify=test", verified=verified)
    )
    await ws.save()


@pytest.mark.asyncio
async def test_begin_login_stores_state_and_returns_authorize_url(env, monkeypatch):
    _client, _admin_id, ws_id, fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    monkeypatch.setattr(oidc, "discover", _fake_discover)

    url = await sso_service.begin_login(_WS_SLUG)
    assert url.startswith("https://acme.okta.com/oauth2/v1/authorize?")
    assert "code_challenge=" in url
    assert "state=" in url

    # The state row in Redis carries the workspace_id binding.
    state = url.split("state=")[1].split("&")[0]
    raw = await fake.get(f"sso_state:{state}")
    assert raw is not None
    import json

    payload = json.loads(raw)
    assert payload["workspace_id"] == ws_id
    assert "code_verifier" in payload
    assert "nonce" in payload
    # Nonce must also ride the authorize URL so the provider echoes it.
    assert f"nonce={payload['nonce']}" in url


@pytest.mark.asyncio
async def test_complete_login_jit_provisions(env, monkeypatch):
    _client, _admin_id, ws_id, fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    await _mark_domain(ws_id, "acme.com", verified=True)
    monkeypatch.setattr(oidc, "discover", _fake_discover)
    monkeypatch.setattr(oidc, "exchange_code", _fake_exchange_code)
    monkeypatch.setattr(oidc, "parse_id_token", _fake_parse)
    monkeypatch.setattr(oidc, "fetch_userinfo", _fake_userinfo)

    # Seed a state row that points at the workspace.
    import json

    await fake.setex(
        "sso_state:abc123",
        600,
        json.dumps({"workspace_id": ws_id, "code_verifier": "v", "nonce": None}),
    )
    user = await sso_service.complete_login("auth-code", "abc123")
    assert user.email == "newuser@acme.com"
    # Sentinel — never plaintext-empty (that risked verifier-treats-as-OK).
    assert user.hashed_password.startswith("!sso-only-")
    assert len(user.hashed_password) > 32
    assert user.is_verified is True
    assert any(m.workspace == ws_id and m.role == "member" for m in user.workspaces)

    # State was one-shot consumed.
    assert await fake.get("sso_state:abc123") is None


@pytest.mark.asyncio
async def test_complete_login_nonce_mismatch_rejects(env, monkeypatch):
    _client, _admin_id, ws_id, fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    monkeypatch.setattr(oidc, "discover", _fake_discover)
    monkeypatch.setattr(oidc, "exchange_code", _fake_exchange_code)
    monkeypatch.setattr(oidc, "fetch_userinfo", _fake_userinfo)

    # Token claims carry the wrong nonce — must reject before any user write.
    async def _bad_nonce_parse(id_token, jwks_uri, *, audience, issuer, nonce=None):
        import jwt as _pyjwt

        raise _pyjwt.InvalidTokenError("nonce mismatch")

    monkeypatch.setattr(oidc, "parse_id_token", _bad_nonce_parse)

    import json

    await fake.setex(
        "sso_state:nonce-test",
        600,
        json.dumps({"workspace_id": ws_id, "code_verifier": "v", "nonce": "expected"}),
    )
    with pytest.raises(Exception):  # pyjwt.InvalidTokenError bubbles
        await sso_service.complete_login("auth-code", "nonce-test")


@pytest.mark.asyncio
async def test_complete_login_state_mismatch_rejects(env):
    _client, _admin_id, _ws_id, _fake = env
    with pytest.raises(Forbidden):
        await sso_service.complete_login("auth-code", "nope-no-state")


@pytest.mark.asyncio
async def test_complete_login_domain_mismatch_no_jit(env, monkeypatch):
    _client, _admin_id, ws_id, fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],  # outsider.com is NOT here
    )
    monkeypatch.setattr(oidc, "discover", _fake_discover)
    monkeypatch.setattr(oidc, "exchange_code", _fake_exchange_code)

    async def _outsider_parse(id_token, jwks_uri, *, audience, issuer, nonce=None):
        return {
            "email": "stranger@outsider.com",
            "aud": audience,
            "iss": issuer,
            "nonce": nonce,
        }

    async def _outsider_userinfo(userinfo_endpoint, access_token):
        return {"email": "stranger@outsider.com"}

    monkeypatch.setattr(oidc, "parse_id_token", _outsider_parse)
    monkeypatch.setattr(oidc, "fetch_userinfo", _outsider_userinfo)

    import json

    await fake.setex(
        "sso_state:xyz",
        600,
        json.dumps({"workspace_id": ws_id, "code_verifier": "v", "nonce": None}),
    )
    with pytest.raises(Forbidden) as exc_info:
        await sso_service.complete_login("auth-code", "xyz")
    assert exc_info.value.code == "sso.domain_not_allowed"

    # User was NOT created.
    assert await User.find_one(User.email == "stranger@outsider.com") is None


@pytest.mark.asyncio
async def test_complete_login_existing_user_foreign_domain_rejected(env, monkeypatch):
    """An existing non-member outside the allowlist is refused and not joined."""
    _client, _admin_id, ws_id, fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )

    # Seed a foreign user that is NOT a member of ws_id.
    foreign = User(
        email="foreign@outsider.com",
        hashed_password="x",
        is_active=True,
        is_verified=True,
    )
    await foreign.insert()

    monkeypatch.setattr(oidc, "discover", _fake_discover)
    monkeypatch.setattr(oidc, "exchange_code", _fake_exchange_code)

    async def _foreign_parse(id_token, jwks_uri, *, audience, issuer, nonce=None):
        return {
            "email": "foreign@outsider.com",
            "aud": audience,
            "iss": issuer,
            "nonce": nonce,
        }

    async def _foreign_userinfo(userinfo_endpoint, access_token):
        return {"email": "foreign@outsider.com"}

    monkeypatch.setattr(oidc, "parse_id_token", _foreign_parse)
    monkeypatch.setattr(oidc, "fetch_userinfo", _foreign_userinfo)

    import json

    await fake.setex(
        "sso_state:foreign",
        600,
        json.dumps({"workspace_id": ws_id, "code_verifier": "v", "nonce": None}),
    )

    with pytest.raises(Forbidden) as exc_info:
        await sso_service.complete_login("auth-code", "foreign")
    assert exc_info.value.code == "sso.domain_not_allowed"

    # And the user was NOT silently added to ws_id.
    refetched = await User.find_one(User.email == "foreign@outsider.com")
    assert refetched is not None
    assert all(m.workspace != ws_id for m in refetched.workspaces)


# ---------------------------------------------------------------------------
# Account binding — who an SSO login may sign in
# ---------------------------------------------------------------------------

_OTHER_SLUG = "other"


async def _seed_other_workspace(allowed_domains: list[str]) -> str:
    """A second workspace with its own admin and a self-run OIDC provider."""
    owner = User(email="owner@other.example", hashed_password="x", is_active=True)
    await owner.insert()
    ws = Workspace(name="Other", slug=_OTHER_SLUG, owner=str(owner.id))
    await ws.insert()
    owner.workspaces.append(WorkspaceMembership(workspace=str(ws.id), role="owner"))
    await owner.save()
    await sso_service.upsert_sso_config(
        str(ws.id),
        provider="generic_oidc",
        issuer="https://idp.other.example",
        client_id="client-other",
        client_secret_plain="secret-other",
        allowed_domains=allowed_domains,
    )
    return str(ws.id)


def _mock_idp(monkeypatch, email: str, *, userinfo_extra=None, claims_extra=None) -> None:
    """Stand in for the provider: it asserts ``email`` and nothing else."""

    async def _parse(id_token, jwks_uri, *, audience, issuer, nonce=None):
        return {"email": email, "aud": audience, "iss": issuer, **(claims_extra or {})}

    async def _userinfo(userinfo_endpoint, access_token):
        return {"email": email, **(userinfo_extra or {})}

    monkeypatch.setattr(oidc, "discover", _fake_discover)
    monkeypatch.setattr(oidc, "exchange_code", _fake_exchange_code)
    monkeypatch.setattr(oidc, "parse_id_token", _parse)
    monkeypatch.setattr(oidc, "fetch_userinfo", _userinfo)


async def _seed_state(fake, ws_id: str, state: str = "st") -> str:
    import json

    await fake.setex(
        f"sso_state:{state}",
        600,
        json.dumps({"workspace_id": ws_id, "code_verifier": "v", "nonce": None}),
    )
    return state


async def _workspaces_of(email: str) -> list[str]:
    user = await User.find_one(User.email == email)
    assert user is not None
    return [m.workspace for m in user.workspaces]


@pytest.mark.asyncio
async def test_sso_does_not_sign_in_another_workspaces_user(env, monkeypatch):
    """A workspace listing a domain it has not proven cannot sign in that
    domain's existing users. Driven through the HTTP callback so the assertion
    is on the session cookie, not just a return value."""
    _client, _admin_id, ws_id, fake = env
    other_ws_id = await _seed_other_workspace(["acme.com"])
    _mock_idp(monkeypatch, _ADMIN_EMAIL, userinfo_extra={"email_verified": True})
    state = await _seed_state(fake, other_ws_id)

    transport = ASGITransport(app=_build_app())
    async with AsyncClient(transport=transport, base_url="http://t") as anon:
        resp = await anon.get(f"/api/v1/auth/sso/callback?code=c&state={state}")

    assert resp.status_code == 302
    assert "set-cookie" not in resp.headers, "SSO issued a session for a non-member"
    # Absolute and into the app's sign-in dialog: a relative target resolves
    # against the API origin in a split deploy, and the SPA has no /auth/error.
    assert resp.headers["location"] == (
        "http://localhost:1420/?auth=signin&auth_error=sso.domain_not_verified"
    )
    # The account was not attached to the other workspace either.
    assert await _workspaces_of(_ADMIN_EMAIL) == [ws_id]


@pytest.mark.asyncio
async def test_sso_pending_domain_claim_is_not_proof(env, monkeypatch):
    """A domain claim whose DNS check has not passed counts for nothing."""
    _client, _admin_id, ws_id, fake = env
    other_ws_id = await _seed_other_workspace(["acme.com"])
    await _mark_domain(other_ws_id, "acme.com", verified=False)
    _mock_idp(monkeypatch, _ADMIN_EMAIL)

    with pytest.raises(Forbidden) as exc_info:
        await sso_service.complete_login("c", await _seed_state(fake, other_ws_id))
    assert exc_info.value.code == "sso.domain_not_verified"
    assert await _workspaces_of(_ADMIN_EMAIL) == [ws_id]


@pytest.mark.asyncio
async def test_sso_unverified_domain_does_not_jit_provision(env, monkeypatch):
    _client, _admin_id, _ws_id, fake = env
    other_ws_id = await _seed_other_workspace(["acme.com"])
    _mock_idp(monkeypatch, "fresh@acme.com")

    with pytest.raises(Forbidden) as exc_info:
        await sso_service.complete_login("c", await _seed_state(fake, other_ws_id))
    assert exc_info.value.code == "sso.domain_not_verified"
    assert await User.find_one(User.email == "fresh@acme.com") is None


@pytest.mark.asyncio
async def test_sso_verified_domain_needs_the_allowlist_too(env, monkeypatch):
    """Verifying a domain for auto-join does not by itself open SSO to it."""
    _client, _admin_id, _ws_id, fake = env
    other_ws_id = await _seed_other_workspace([])
    await _mark_domain(other_ws_id, "other.example", verified=True)
    _mock_idp(monkeypatch, "fresh@other.example")

    with pytest.raises(Forbidden) as exc_info:
        await sso_service.complete_login("c", await _seed_state(fake, other_ws_id))
    assert exc_info.value.code == "sso.domain_not_allowed"
    assert await User.find_one(User.email == "fresh@other.example") is None


@pytest.mark.asyncio
async def test_sso_member_signs_in_without_a_verified_domain(env, monkeypatch):
    """Membership of the workspace is enough on its own — configs saved before
    domain verification existed keep working for the people already in."""
    _client, admin_id, ws_id, fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    _mock_idp(monkeypatch, _ADMIN_EMAIL, userinfo_extra={"email_verified": True})

    user = await sso_service.complete_login("c", await _seed_state(fake, ws_id))
    assert str(user.id) == admin_id
    assert await _workspaces_of(_ADMIN_EMAIL) == [ws_id]


@pytest.mark.asyncio
async def test_sso_verified_domain_joins_existing_non_member(env, monkeypatch):
    _client, _admin_id, ws_id, fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    await _mark_domain(ws_id, "acme.com", verified=True)
    colleague = User(email="colleague@acme.com", hashed_password="x", is_active=True)
    await colleague.insert()
    _mock_idp(monkeypatch, "colleague@acme.com")  # provider sends no email_verified

    user = await sso_service.complete_login("c", await _seed_state(fake, ws_id))
    assert user.id == colleague.id
    assert await _workspaces_of("colleague@acme.com") == [ws_id]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("userinfo_extra", "claims_extra"),
    [
        ({"email_verified": False}, None),
        (None, {"email_verified": False}),
        ({"email_verified": "false"}, None),
        # One source vouching does not outvote the other denying.
        ({"email_verified": True}, {"email_verified": False}),
    ],
)
async def test_sso_refuses_unverified_email(env, monkeypatch, userinfo_extra, claims_extra):
    """Refused even for a member under a verified domain, and before any write."""
    _client, _admin_id, ws_id, fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    await _mark_domain(ws_id, "acme.com", verified=True)

    for email in (_ADMIN_EMAIL, "fresh@acme.com"):
        _mock_idp(monkeypatch, email, userinfo_extra=userinfo_extra, claims_extra=claims_extra)
        with pytest.raises(Forbidden) as exc_info:
            await sso_service.complete_login("c", await _seed_state(fake, ws_id))
        assert exc_info.value.code == "sso.email_not_verified"
    assert await User.find_one(User.email == "fresh@acme.com") is None


@pytest.mark.asyncio
async def test_sso_refuses_deactivated_account(env, monkeypatch):
    _client, _admin_id, ws_id, fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    gone = User(
        email="gone@acme.com",
        hashed_password="x",
        is_active=False,
        workspaces=[WorkspaceMembership(workspace=ws_id, role="member")],
    )
    await gone.insert()
    _mock_idp(monkeypatch, "gone@acme.com")

    with pytest.raises(Forbidden) as exc_info:
        await sso_service.complete_login("c", await _seed_state(fake, ws_id))
    assert exc_info.value.code == "sso.account_inactive"


# ---------------------------------------------------------------------------
# test_connection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_test_connection_happy_path(env, monkeypatch):
    _client, _admin_id, ws_id, _fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    monkeypatch.setattr(oidc, "discover", _fake_discover)
    result = await sso_service.test_connection(ws_id)
    assert result["ok"] is True
    assert result["issuer"] == "https://acme.okta.com"
    assert "token_endpoint" in result["endpoints"]


@pytest.mark.asyncio
async def test_test_connection_bad_discovery_returns_error(env, monkeypatch):
    _client, _admin_id, ws_id, _fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="generic_oidc",
        issuer="https://bad.example.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )

    async def _bad_discover(issuer, provider_key):
        import httpx

        raise httpx.ConnectError("dns")

    monkeypatch.setattr(oidc, "discover", _bad_discover)
    result = await sso_service.test_connection(ws_id)
    assert result["ok"] is False
    assert "discovery_failed" in result["error"]


# ---------------------------------------------------------------------------
# Router-level: admin role required
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_member_cannot_upsert_sso(env):
    client, _admin_id, ws_id, _fake = env
    # Create a plain member account on a fresh client (no admin cookie).
    plain = _build_app()
    transport = ASGITransport(app=plain)
    async with AsyncClient(transport=transport, base_url="http://t") as member_client:
        resp = await member_client.post(
            "/api/v1/auth/register",
            json={"email": "member@acme.com", "password": "StrongPass123!"},
        )
        assert resp.status_code in (200, 201), resp.text
        # Attach as member of the workspace.
        member = await User.find_one(User.email == "member@acme.com")
        assert member is not None
        member.workspaces.append(WorkspaceMembership(workspace=ws_id, role="member"))
        member.active_workspace = ws_id
        await member.save()

        await member_client.post(
            "/api/v1/auth/login",
            data={"username": "member@acme.com", "password": "StrongPass123!"},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

        resp = await member_client.post(
            f"/api/v1/workspaces/{ws_id}/sso",
            json={
                "provider": "okta",
                "issuer": "https://acme.okta.com",
                "client_id": "x",
                "client_secret": "y",
                "allowed_domains": ["acme.com"],
            },
        )
        assert resp.status_code == 403


@pytest.mark.asyncio
async def test_admin_upsert_returns_masked_secret(env):
    client, _admin_id, ws_id, _fake = env
    resp = await client.post(
        f"/api/v1/workspaces/{ws_id}/sso",
        json={
            "provider": "okta",
            "issuer": "https://acme.okta.com",
            "client_id": "client-123",
            "client_secret": "super-secret",
            "allowed_domains": ["acme.com"],
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["client_secret"] == "***"
    assert body["client_id"] == "client-123"

    # GET round-trip — still masked.
    resp = await client.get(f"/api/v1/workspaces/{ws_id}/sso")
    assert resp.status_code == 200
    assert resp.json()["client_secret"] == "***"


@pytest.mark.asyncio
async def test_delete_sso(env):
    client, _admin_id, ws_id, _fake = env
    await sso_service.upsert_sso_config(
        ws_id,
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_plain="super-secret",
        allowed_domains=["acme.com"],
    )
    resp = await client.delete(f"/api/v1/workspaces/{ws_id}/sso")
    assert resp.status_code == 204
    assert await sso_service.get_sso_config(ws_id) is None
