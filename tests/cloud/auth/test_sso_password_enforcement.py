"""Workspace SSO enforcement on the password login doors (#1306).

``SsoConfig.enforced`` must refuse every password-backed session mint: the
cookie login, the bearer login, and the MFA challenge that completes either.
The owner of the enforcing workspace keeps password login as the break-glass,
sessions issued before enforcement keep working, and a failed workspace lookup
refuses (fails closed) instead of answering 500 or letting the login through.
"""

from __future__ import annotations

import os

os.environ.setdefault("POCKETPAW_HIBP_ENABLED", "false")

from datetime import UTC, datetime

import pyotp
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud._core.http import add_error_handler
from pocketpaw_ee.cloud.auth import mfa as mfa_service
from pocketpaw_ee.cloud.auth.core import UserCreate, UserManager, get_user_db
from pocketpaw_ee.cloud.auth.router import router as auth_router
from pocketpaw_ee.cloud.auth.social import service as social_service
from pocketpaw_ee.cloud.models.user import User, WorkspaceMembership
from pocketpaw_ee.cloud.models.workspace import SsoConfig, Workspace

_OWNER = "owner@acme.com"
_MEMBER = "member@acme.com"
_MFA_MEMBER = "mfa-member@acme.com"
_PASSWORD = "StrongPass123!"
_TOTP_SECRET = "JBSWY3DPEHPK3PXP"
_BACKUP_CODE = "backup-code-0001"
_COOKIE = "/api/v1/auth/login"
_BEARER = "/api/v1/auth/bearer/login"


async def _seed() -> Workspace:
    users: dict[str, User] = {}
    async for db in get_user_db():
        manager = UserManager(db)
        for email in (_OWNER, _MEMBER, _MFA_MEMBER):
            users[email] = await manager.create(UserCreate(email=email, password=_PASSWORD))
        break
    ws = Workspace(name="Acme", slug="acme", owner=str(users[_OWNER].id))
    await ws.insert()
    for email, user in users.items():
        role = "owner" if email == _OWNER else "member"
        user.workspaces.append(WorkspaceMembership(workspace=str(ws.id), role=role))
        if email == _MFA_MEMBER:
            user.mfa_totp_secret = _TOTP_SECRET
            user.mfa_enabled = True
            user.mfa_backup_codes = [mfa_service.hash_backup_code(_BACKUP_CODE)]
        await user.save()
    return ws


async def _enforce(ws: Workspace, enforced: bool = True) -> None:
    ws.sso_config = SsoConfig(
        provider="okta",
        issuer="https://acme.okta.com",
        client_id="client-123",
        client_secret_encrypted="x",
        allowed_domains=["acme.com"],
        enforced=enforced,
    )
    await ws.save()


@pytest_asyncio.fixture
async def env(mongo_db):  # noqa: ARG001 — forces Beanie init
    ws = await _seed()
    app = FastAPI()
    add_error_handler(app)
    app.include_router(auth_router, prefix="/api/v1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        yield client, ws


async def _login(client: AsyncClient, email: str, path: str = _COOKIE):
    return await client.post(
        path,
        data={"username": email, "password": _PASSWORD},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )


def _assert_refused(resp) -> None:
    assert resp.status_code == 403, resp.text
    assert "auth.sso_enforced" in resp.text
    assert "paw_auth" not in resp.cookies
    assert "access_token" not in resp.text
    assert "mfa_token" not in resp.text


async def test_password_login_works_when_sso_not_enforced(env) -> None:
    client, ws = env
    await _enforce(ws, enforced=False)
    cookie = await _login(client, _MEMBER)
    assert cookie.status_code in (200, 204), cookie.text
    assert "paw_auth" in cookie.cookies
    bearer = await _login(client, _MEMBER, _BEARER)
    assert bearer.status_code == 200, bearer.text
    assert bearer.json()["access_token"]


async def test_cookie_login_refused_when_sso_enforced(env) -> None:
    client, ws = env
    await _enforce(ws)
    _assert_refused(await _login(client, _MEMBER))


async def test_bearer_login_refused_when_sso_enforced(env) -> None:
    client, ws = env
    await _enforce(ws)
    _assert_refused(await _login(client, _MEMBER, _BEARER))


async def test_mfa_member_refused_before_a_pending_token_is_issued(env) -> None:
    client, ws = env
    await _enforce(ws)
    _assert_refused(await _login(client, _MFA_MEMBER))
    _assert_refused(await _login(client, _MFA_MEMBER, _BEARER))


async def test_mfa_challenge_refused_when_sso_enforced_after_the_password_step(env) -> None:
    # The pending token predates enforcement, so the mint-time check is the
    # only thing standing between a valid TOTP code and a session.
    client, ws = env
    token = (await _login(client, _MFA_MEMBER)).json()["mfa_token"]
    await _enforce(ws)
    resp = await client.post(
        "/api/v1/auth/mfa/challenge",
        json={"mfa_token": token, "code": pyotp.TOTP(_TOTP_SECRET).now()},
    )
    _assert_refused(resp)


async def test_refused_mfa_challenge_does_not_burn_a_backup_code(env) -> None:
    # The SSO refusal has to come before the code is checked: a backup code is
    # single-use, and spending one on a login that is refused anyway loses it.
    client, ws = env
    token = (await _login(client, _MFA_MEMBER)).json()["mfa_token"]
    await _enforce(ws)
    resp = await client.post(
        "/api/v1/auth/mfa/challenge", json={"mfa_token": token, "code": _BACKUP_CODE}
    )
    _assert_refused(resp)
    member = await User.find_one(User.email == _MFA_MEMBER)
    assert member.mfa_backup_codes == [mfa_service.hash_backup_code(_BACKUP_CODE)]


async def test_backup_code_still_completes_login_when_not_enforced(env) -> None:
    client, _ws = env
    token = (await _login(client, _MFA_MEMBER)).json()["mfa_token"]
    resp = await client.post(
        "/api/v1/auth/mfa/challenge", json={"mfa_token": token, "code": _BACKUP_CODE}
    )
    assert resp.status_code in (200, 204), resp.text
    member = await User.find_one(User.email == _MFA_MEMBER)
    assert member.mfa_backup_codes == []


async def test_wrong_password_stays_bad_credentials_when_enforced(env) -> None:
    # The SSO refusal must not become an oracle for "this password is right"
    # being skipped: a wrong password still answers 400, never 403.
    client, ws = env
    await _enforce(ws)
    resp = await client.post(
        _COOKIE,
        data={"username": _MEMBER, "password": "wrong-WRONG-9999!"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert resp.status_code == 400
    assert resp.json()["detail"] == "LOGIN_BAD_CREDENTIALS"


async def test_owner_keeps_password_login_as_break_glass(env) -> None:
    client, ws = env
    await _enforce(ws)
    resp = await _login(client, _OWNER)
    assert resp.status_code in (200, 204), resp.text
    assert "paw_auth" in resp.cookies


async def test_session_issued_before_enforcement_keeps_working(env) -> None:
    client, ws = env
    cookie = (await _login(client, _MEMBER)).cookies["paw_auth"]
    await _enforce(ws)
    resp = await client.get("/api/v1/auth/me", cookies={"paw_auth": cookie})
    assert resp.status_code == 200, resp.text


async def test_soft_deleted_workspace_no_longer_enforces(env) -> None:
    # delete() strips memberships, so this is the leftover case: a membership
    # that outlived its workspace (cascade interrupted, or deleted_at set by
    # another path) must not lock that member out of password login.
    client, ws = env
    await _enforce(ws)
    ws.deleted_at = datetime.now(UTC)
    await ws.save()
    resp = await _login(client, _MEMBER)
    assert resp.status_code in (200, 204), resp.text


async def test_workspace_lookup_error_refuses_login(env, monkeypatch) -> None:
    client, _ws = env

    def _boom(*_a, **_k):
        raise RuntimeError("mongo is down")

    monkeypatch.setattr(social_service._WorkspaceDoc, "find", _boom)
    _assert_refused(await _login(client, _MEMBER))
