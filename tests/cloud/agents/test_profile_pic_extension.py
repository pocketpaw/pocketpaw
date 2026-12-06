# Agent profile pictures are served publicly from our origin by the
# /uploads/avatars StaticFiles mount, which picks Content-Type from the file
# extension. These tests pin that the stored extension comes from the checked
# content type, never the client filename, so "x.svg" / "x.html" can't become
# stored XSS, and that a non-image type is refused outright.

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PNG = b"\x89PNG\r\n\x1a\n" + b"body"


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    from pocketpaw_ee.cloud.agents import router as agents_router
    from pocketpaw_ee.cloud.license import require_license
    from pocketpaw_ee.cloud.shared.deps import current_user_id

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(agents_router.agents_service, "legacy_ctx", lambda *a: None)

    async def _update(_ctx, _agent_id, _body):
        return SimpleNamespace()

    monkeypatch.setattr(agents_router.agents_service, "update", _update)

    app = FastAPI()
    app.dependency_overrides[require_license] = lambda: None
    app.dependency_overrides[current_user_id] = lambda: "u1"
    app.include_router(agents_router.router, prefix="/api/v1")
    return TestClient(app), tmp_path / ".pocketpaw" / "uploads" / "avatars"


@pytest.mark.parametrize("filename", ["pic.svg", "pic.html", "pic", "pic.png.svg"])
def test_extension_follows_content_type_not_filename(client, filename):
    tc, avatars = client
    r = tc.post("/api/v1/agents/a1/profile-pic", files={"file": (filename, b"<svg/>", "image/png")})
    assert r.status_code == 200, r.text
    assert r.json()["url"].endswith(".png")
    assert [p.suffix for p in avatars.iterdir()] == [".png"]


def test_svg_content_type_is_refused(client):
    tc, avatars = client
    r = tc.post(
        "/api/v1/agents/a1/profile-pic",
        files={"file": ("pic.svg", b"<svg onload='alert(1)'/>", "image/svg+xml")},
    )
    assert r.status_code == 400
    assert not avatars.exists() or not any(avatars.iterdir())
