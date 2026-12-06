"""Stored files are served as downloads on the cloud VM and media routes.

``GET /cloud/projects/{name}/vm/files/content`` returns a file from the
workspace VM, which the agent and every workspace member can write. ``GET
/media/{name}`` returns a generated asset by name with no session. Both build
their headers with ``uploads.config.download_headers``, so a file outside
``INLINE_MIMES`` is an ``attachment`` with nosniff and the sandbox CSP.

Mutations that must fail these tests: dropping ``download_headers`` from either
route.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud._core.deps import current_workspace_id
from pocketpaw_ee.cloud.media import storage

from pocketpaw.uploads.config import ATTACHMENT_CSP
from pocketpaw.uploads.local import LocalStorageAdapter

ACTIVE = {
    "evil.html": b"<script>alert(1)</script>",
    "evil.svg": b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
}
NON_LATIN1 = "отчёт 報告.html"


def _assert_download(resp, name: str) -> None:
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-disposition"].startswith("attachment; "), name
    assert resp.headers["x-content-type-options"] == "nosniff", name
    assert resp.headers["content-security-policy"] == ATTACHMENT_CSP, name


async def _read_vm_file(monkeypatch, path: str, data: bytes):
    module = importlib.import_module("pocketpaw_ee.cloud.daytona.router")
    store = importlib.import_module("pocketpaw_ee.cloud.daytona.store")

    async def _sandbox_id(workspace_id: str) -> str:
        return "sandbox-1"

    async def _config(workspace_id: str) -> dict:
        return {"root_dir": "/workspace"}

    class _Client:
        async def get_sandbox_by_id(self, sandbox_id: str):
            return SimpleNamespace(state="started", id=sandbox_id)

        async def download_file(self, sandbox_id: str, remote_path: str) -> bytes:
            return data

    monkeypatch.setattr(store, "get_workspace_vm_sandbox_id", _sandbox_id)
    monkeypatch.setattr(store, "get_workspace_vm_config", _config)
    monkeypatch.setattr(module, "daytona_enabled", lambda: True)
    monkeypatch.setattr(module, "get_daytona_client", lambda: _Client())

    app = FastAPI()
    app.include_router(module.router)
    app.dependency_overrides[current_workspace_id] = lambda: "ws-1"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        return await client.get("/cloud/projects/proj/vm/files/content", params={"path": path})


@pytest.mark.parametrize("name", sorted(ACTIVE))
async def test_vm_file_serves_active_types_as_downloads(monkeypatch, name):
    resp = await _read_vm_file(monkeypatch, f"public/{name}", ACTIVE[name])
    _assert_download(resp, name)
    assert resp.content == ACTIVE[name]


async def test_vm_file_with_a_non_latin1_name(monkeypatch):
    _assert_download(await _read_vm_file(monkeypatch, NON_LATIN1, b"<p>hi</p>"), NON_LATIN1)


async def test_vm_text_file_still_reads_inline(monkeypatch):
    resp = await _read_vm_file(monkeypatch, "src/notes.txt", b"hello")
    assert resp.status_code == 200 and resp.text == "hello"
    assert resp.headers["content-disposition"] == 'inline; filename="notes.txt"'
    assert resp.headers["x-content-type-options"] == "nosniff"


# ── GET /media/{name} ────────────────────────────────────────────────────────


@pytest.fixture
def media(tmp_path, monkeypatch):
    import pocketpaw_ee.cloud.media.router as media_module

    monkeypatch.setattr(storage, "_ADAPTER", LocalStorageAdapter(root=tmp_path))
    generated = tmp_path / "generated"
    generated.mkdir()
    app = FastAPI()
    app.include_router(media_module.router, prefix="/api/v1")
    app.dependency_overrides[media_module.optional_workspace_id] = lambda: None
    return TestClient(app), generated


@pytest.mark.parametrize("name", sorted(ACTIVE))
def test_media_never_serves_an_active_file_as_a_page(media, name):
    client, generated = media
    (generated / name).write_bytes(ACTIVE[name])
    resp = client.get(f"/api/v1/media/{name}")
    _assert_download(resp, name)
    assert resp.headers["content-type"] == "application/octet-stream"


def test_media_images_stay_inline_with_nosniff(media):
    client, generated = media
    (generated / "a.png").write_bytes(b"png")
    resp = client.get("/api/v1/media/a.png")
    assert resp.status_code == 200
    assert resp.headers["content-disposition"] == 'inline; filename="a.png"'
    assert resp.headers["x-content-type-options"] == "nosniff"
