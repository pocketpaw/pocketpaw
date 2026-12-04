"""First visit from the public MCP consent: ``ensure_personal_workspace`` creates one
owned workspace through ``workspace.service.create`` (owned cap and early access
grant live there), a second visit creates nothing, and the provider runs the same
license gate as ``POST /workspaces``."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pocketpaw_ee.cloud.workspace import service as ws
from pocketpaw_ee.extensions import CloudAuthProvider


@pytest.fixture
def store(monkeypatch):
    state = {"owned": None, "creates": [], "license": None}

    async def find_one(query):
        assert query == {"owner": "u1", "deleted_at": None}
        return state["owned"]

    async def create(ctx, body):
        state["creates"].append((ctx.user_id, body.name, body.slug))
        state["owned"] = SimpleNamespace(id="ws-new")
        return SimpleNamespace(id="ws-new")

    async def require_license():
        if state["license"] is not None:
            raise state["license"]

    monkeypatch.setattr(ws._WorkspaceDoc, "find_one", find_one)
    monkeypatch.setattr(ws, "create", create)
    monkeypatch.setattr("pocketpaw_ee.cloud.license.require_license", require_license)
    return state


async def test_first_visit_creates_once_second_visit_nothing(store):
    provider = CloudAuthProvider()
    assert await provider.ensure_personal_workspace("u1") == "ws-new"
    assert await provider.ensure_personal_workspace("u1") == "ws-new"
    assert len(store["creates"]) == 1
    user, name, slug = store["creates"][0]
    assert (user, name) == ("u1", "Personal") and slug.startswith("personal-")


async def test_license_check_runs_on_first_visit(store):
    store["license"] = HTTPException(status_code=403, detail="license")
    with pytest.raises(HTTPException):
        await CloudAuthProvider().ensure_personal_workspace("u1")
    assert store["creates"] == []


async def test_create_carries_the_grant_and_the_owned_cap():
    import inspect

    src = inspect.getsource(ws.create)
    assert "grant_early_access_best_effort" in src and "max_owned_workspaces()" in src


async def test_member_workspaces_raises_on_a_db_error(monkeypatch):
    async def boom(_id):
        raise RuntimeError("db down")

    monkeypatch.setattr(ws._UserDoc, "get", boom)
    with pytest.raises(RuntimeError):
        await ws.member_workspaces("5f0c1a2b3c4d5e6f7a8b9c0d")
    assert await ws.member_workspaces("not-an-object-id") == []
