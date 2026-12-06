"""Stored files are served as downloads on the OSS file routes.

``GET /files/content`` and ``GET /cloud/projects/{name}/files/content`` return a
file a user or an agent wrote. Both must build their headers with
``uploads.config.download_headers``: anything outside ``INLINE_MIMES`` is an
``attachment`` with nosniff and the sandbox CSP, so an .html or .svg opened by
URL is a download and not a page on the API origin. The viewer's own uses
(``fetch().text()``, ``<img>``, the PDF iframe) are unaffected, which the inline
cases pin.

Mutations that must fail these tests: dropping ``download_headers`` from either
route, and building ``Content-Disposition`` without the RFC 5987 form.
"""

from __future__ import annotations

import importlib
from unittest.mock import MagicMock, patch
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pocketpaw.uploads.config import ATTACHMENT_CSP, download_disposition, download_headers
from pocketpaw.uploads.local import LocalStorageAdapter

ACTIVE = {
    "evil.html": b"<script>alert(1)</script>",
    "evil.svg": b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>',
    "evil.xhtml": b"<html xmlns='http://www.w3.org/1999/xhtml'><script>1</script></html>",
    "evil.js": b"alert(1)",
}
NON_LATIN1 = "отчёт 報告.html"


def _assert_download(resp, name: str) -> None:
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-disposition"].startswith("attachment; "), name
    assert resp.headers["x-content-type-options"] == "nosniff", name
    assert resp.headers["content-security-policy"] == ATTACHMENT_CSP, name


# ── the shared helper ────────────────────────────────────────────────────────


def test_headers_for_a_non_latin1_name_encode_as_latin1():
    """Starlette encodes header values as latin-1; a raw non-Latin-1 name raised
    there and the download answered 500."""
    for value in (
        download_headers("text/html", NON_LATIN1)["Content-Disposition"],
        download_headers("image/png", "図.png")["Content-Disposition"],
        download_disposition("text/html", NON_LATIN1),
    ):
        value.encode("latin-1")
        assert "filename*=UTF-8''" in value
    cd = download_headers("text/html", NON_LATIN1)["Content-Disposition"]
    assert cd.endswith("filename*=UTF-8''" + quote(NON_LATIN1, safe=""))


def test_an_ascii_name_keeps_the_plain_form():
    assert download_headers("text/html", "a.html")["Content-Disposition"] == (
        'attachment; filename="a.html"'
    )
    assert download_headers("image/png", "a.png")["Content-Disposition"] == (
        'inline; filename="a.png"'
    )


def test_a_name_cannot_break_out_of_the_header_value():
    cd = download_headers("text/html", 'a"; x=\\\r\nSet-Cookie: é.html')["Content-Disposition"]
    assert "\r" not in cd and "\n" not in cd and "\\" not in cd
    assert cd.count('"') == 2


# ── GET /files/content ───────────────────────────────────────────────────────


@pytest.fixture
def files_client(tmp_path):
    from pocketpaw.api.v1.files import router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    settings = MagicMock()
    settings.file_jail_path = tmp_path
    with (
        patch("pocketpaw.config.get_settings", return_value=settings),
        patch("pocketpaw.tools.fetch.is_safe_path", return_value=True),
    ):
        yield TestClient(app)


@pytest.mark.parametrize("name", sorted(ACTIVE))
def test_files_content_serves_active_types_as_downloads(files_client, tmp_path, name):
    (tmp_path / name).write_bytes(ACTIVE[name])
    resp = files_client.get("/api/v1/files/content", params={"path": str(tmp_path / name)})
    _assert_download(resp, name)
    assert resp.content == ACTIVE[name]
    assert "no-store" in resp.headers["cache-control"]


def test_files_content_keeps_viewer_types_inline(files_client, tmp_path):
    """The dashboard's PDF iframe and text viewer read this route."""
    for name in ("doc.pdf", "notes.txt", "pic.png"):
        (tmp_path / name).write_bytes(b"x")
        resp = files_client.get("/api/v1/files/content", params={"path": str(tmp_path / name)})
        assert resp.status_code == 200
        assert resp.headers["content-disposition"].startswith("inline; "), name
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert "content-security-policy" not in resp.headers


def test_files_content_with_a_non_latin1_name(files_client, tmp_path):
    (tmp_path / NON_LATIN1).write_bytes(b"<p>hi</p>")
    resp = files_client.get("/api/v1/files/content", params={"path": str(tmp_path / NON_LATIN1)})
    _assert_download(resp, NON_LATIN1)


def test_files_download_with_a_non_latin1_name(files_client, tmp_path):
    (tmp_path / NON_LATIN1).write_bytes(b"<p>hi</p>")
    resp = files_client.get("/api/v1/files/download", params={"path": str(tmp_path / NON_LATIN1)})
    assert resp.status_code == 200
    cd = resp.headers["content-disposition"]
    assert cd.startswith("attachment; ")
    assert "filename*=UTF-8''" + quote(NON_LATIN1, safe="") in cd
    assert resp.headers["x-content-type-options"] == "nosniff"


# ── GET /cloud/projects/{name}/files/content ─────────────────────────────────


@pytest.fixture
async def project_client(tmp_path, monkeypatch):
    module = importlib.import_module("pocketpaw.api.v1.cloud_projects")
    adapter = LocalStorageAdapter(root=tmp_path)
    monkeypatch.setattr(module, "_ADAPTER", adapter)

    async def put(name: str, data: bytes) -> None:
        async def body():
            yield data

        await adapter.put(f"projects/ws-1/local/proj/{name}", body(), "application/octet-stream")

    app = FastAPI()
    app.include_router(module.router)
    app.dependency_overrides[module.resolve_project_scope] = lambda: ("ws-1", "local")
    return TestClient(app), put


@pytest.mark.parametrize("name", sorted(ACTIVE))
async def test_project_file_serves_active_types_as_downloads(project_client, name):
    client, put = project_client
    await put(name, ACTIVE[name])
    resp = client.get("/cloud/projects/proj/files/content", params={"path": name})
    _assert_download(resp, name)
    assert resp.content == ACTIVE[name]


async def test_project_file_with_a_non_latin1_name(project_client):
    client, put = project_client
    await put(NON_LATIN1, b"<p>hi</p>")
    resp = client.get("/cloud/projects/proj/files/content", params={"path": NON_LATIN1})
    _assert_download(resp, NON_LATIN1)


async def test_project_text_file_still_reads_inline(project_client):
    client, put = project_client
    await put("src/readme.txt", b"hello")
    resp = client.get("/cloud/projects/proj/files/content", params={"path": "src/readme.txt"})
    assert resp.status_code == 200 and resp.text == "hello"
    assert resp.headers["content-disposition"] == 'inline; filename="readme.txt"'
    assert resp.headers["x-content-type-options"] == "nosniff"
