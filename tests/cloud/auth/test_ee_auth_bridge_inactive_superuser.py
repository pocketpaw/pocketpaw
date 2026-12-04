# The EE auth bridge grants full_access only to a superuser who is also active.
#
# A deactivated platform admin keeps is_superuser=True on the record; if the
# bridge looked at that flag alone, a still-valid JWT for that account would keep
# the OSS superuser bypass. These tests stub the user lookup so they run without
# a database.

from __future__ import annotations

import os

os.environ.setdefault("AUTH_SECRET", "test-bridge-secret-do-not-use-in-prod")

from types import SimpleNamespace

import pocketpaw_ee.cloud._core.ee_auth_bridge as bridge
import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(bridge.EEAuthBridgeMiddleware)

    @app.get("/api/v1/whoami")
    async def _whoami(request: Request) -> dict:
        return {"full_access": bool(getattr(request.state, "full_access", False))}

    return app


@pytest.mark.parametrize("active, expected", [(True, True), (False, False)])
async def test_superuser_full_access_requires_active(monkeypatch, active, expected):
    user = SimpleNamespace(id="u1", active_workspace="w1", is_active=active, is_superuser=True)

    async def _resolve(token):
        return user, b"verifier"

    monkeypatch.setattr(bridge, "_resolve_user", _resolve)
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://t") as c:
        resp = await c.get("/api/v1/whoami", cookies={"paw_auth": "jwt"})
    assert resp.json() == {"full_access": expected}
