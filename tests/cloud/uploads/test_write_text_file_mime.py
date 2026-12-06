"""``write_text_file`` records ``image/svg+xml`` only for bytes that validate.

The programmatic writer takes the caller's ``mime`` as given. An SVG that fails
``svg_safety`` is kept, but under the opaque type the upload rail uses, both on
the stored object and on the Mongo row.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pocketpaw_ee.cloud.uploads import service as uploads_service

from pocketpaw.uploads.adapter import StoredObject

ACTIVE_SVG = '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>'
CLEAN_SVG = '<svg xmlns="http://www.w3.org/2000/svg"><circle r="4"/></svg>'


class _Adapter:
    def __init__(self) -> None:
        self.mimes: list[str] = []

    async def put(self, key, stream, mime):
        size = 0
        async for chunk in stream:
            size += len(chunk)
        self.mimes.append(mime)
        return StoredObject(key=key, size=size, mime=mime)

    async def delete(self, key):
        return None


@pytest.fixture
def adapter(tmp_path, monkeypatch):
    adapter = _Adapter()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(uploads_service, "build_adapter", lambda root: adapter)
    return adapter


async def _write(content: str, mime: str):
    return await uploads_service.write_text_file(
        workspace_id="ws-1",
        owner_id="u1",
        folder_path="/",
        filename="logo.svg",
        content=content,
        mime=mime,
    )


@pytest.mark.parametrize("mime", ["image/svg+xml", "application/xml", "text/xml"])
async def test_an_active_svg_is_stored_opaque(mongo_db, adapter, mime):
    rec = await _write(ACTIVE_SVG, mime)
    assert rec.mime == "application/octet-stream"
    assert adapter.mimes == ["application/octet-stream"]


async def test_a_clean_svg_keeps_its_type(mongo_db, adapter):
    rec = await _write(CLEAN_SVG, "image/svg+xml")
    assert rec.mime == "image/svg+xml"
    assert adapter.mimes == ["image/svg+xml"]


async def test_text_types_are_untouched(mongo_db, adapter):
    rec = await _write("# hi", "text/markdown")
    assert rec.mime == "text/markdown"
    assert adapter.mimes == ["text/markdown; charset=utf-8"]
