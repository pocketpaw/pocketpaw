from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi import UploadFile

from pocketpaw.uploads.adapter import StorageAdapter, StoredObject
from pocketpaw.uploads.config import (
    DEFAULT_ALLOWED_MIMES,
    INLINE_MIMES,
    UploadSettings,
    mime_allowed,
)
from pocketpaw.uploads.errors import (
    EmptyFile,
    NotFound,
    TooLarge,
    UnsupportedMime,
)
from pocketpaw.uploads.file_store import JSONLFileStore
from pocketpaw.uploads.service import UploadService

# --- Fake adapter --------------------------------------------------------


class _FakeAdapter(StorageAdapter):
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def put(self, key, stream, mime):
        data = b""
        async for chunk in stream:
            data += chunk
        self.blobs[key] = data
        return StoredObject(key=key, size=len(data), mime=mime)

    async def open(self, key):
        if key not in self.blobs:
            raise NotFound()
        yield self.blobs[key]

    async def delete(self, key):
        self.blobs.pop(key, None)

    async def exists(self, key):
        return key in self.blobs


# --- Helpers -------------------------------------------------------------

PNG_MAGIC = b"\x89PNG\r\n\x1a\n" + b"rest"
JPEG_MAGIC = b"\xff\xd8\xff\xe0" + b"rest"


def _upload(content: bytes, filename: str, content_type: str) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(content),
        filename=filename,
        headers={"content-type": content_type},  # type: ignore[arg-type]
    )


@pytest.fixture()
def service(tmp_path: Path):
    adapter = _FakeAdapter()
    meta = JSONLFileStore(path=tmp_path / "idx.jsonl")
    cfg = UploadSettings(local_root=tmp_path)
    return UploadService(adapter=adapter, meta=meta, cfg=cfg), adapter, meta


# --- Tests ---------------------------------------------------------------


class TestUploadServiceSingle:
    async def test_happy_path_returns_record(self, service):
        svc, _, _ = service
        file = _upload(PNG_MAGIC, "cat.png", "image/png")
        rec = await svc.upload(file, owner_id="u1", chat_id="c1")
        assert rec.filename == "cat.png"
        assert rec.mime == "image/png"
        assert rec.size == len(PNG_MAGIC)
        assert rec.owner_id == "u1"
        assert rec.chat_id == "c1"
        assert rec.id

    async def test_rejects_oversize(self, service):
        svc, _, _ = service
        svc._cfg = UploadSettings(max_file_bytes=10, local_root=svc._cfg.local_root)
        file = _upload(b"x" * 100, "big.bin", "application/octet-stream")
        with pytest.raises(TooLarge):
            await svc.upload(file, owner_id="u1", chat_id=None)

    async def test_accepts_any_type_by_default(self, service):
        """The default policy is ``*/*``: a .blend used to be unsupported_mime.

        It also keeps a real mime and extension — the client sends
        octet-stream for a format it cannot name, so the filename supplies it.
        """
        svc, adapter, _ = service
        file = _upload(b"BLENDER-v303\x00", "spaceship.blend", "application/octet-stream")
        rec = await svc.upload(file, owner_id="u1", chat_id=None)
        assert rec.filename == "spaceship.blend"
        assert rec.mime == "application/x-blender"
        assert rec.storage_key.endswith(".blend")
        assert adapter.blobs[rec.storage_key] == b"BLENDER-v303\x00"

    async def test_rejects_disallowed_mime_when_narrowed(self, service):
        """The gate still fires against a policy a deployment narrowed with
        POCKETPAW_UPLOAD_ALLOWED_MIMES. Exact, family (``image/*``) and ``*/*``
        all parse; an unnamed type passes only under ``*/*``."""
        svc, _, _ = service
        svc._cfg = UploadSettings(
            allowed_mimes=frozenset({"image/*"}),
            local_root=svc._cfg.local_root,
        )
        ok = await svc.upload(_upload(PNG_MAGIC, "a.png", "image/png"), "u1", None)
        assert ok.mime == "image/png"
        with pytest.raises(UnsupportedMime):
            await svc.upload(_upload(b"%PDF-1.7", "a.pdf", "application/pdf"), "u1", None)

    async def test_accepting_a_type_does_not_make_it_inline(self):
        """An uploaded .html/.svg is storable but still downloads: INLINE_MIMES,
        not the type policy, is what keeps active content off our origin, and
        it did not grow when the policy opened up."""
        assert mime_allowed("text/html", UploadSettings().allowed_mimes)
        assert "text/html" not in INLINE_MIMES
        assert "image/svg+xml" not in INLINE_MIMES

    async def test_rejects_empty_file(self, service):
        svc, _, _ = service
        file = _upload(b"", "empty.txt", "text/plain")
        with pytest.raises(EmptyFile):
            await svc.upload(file, owner_id="u1", chat_id=None)

    async def test_magic_byte_sniff_overrides_content_type(self, service):
        # Client claims image/jpeg but bytes are PNG; saved mime should be image/png.
        svc, _, _ = service
        file = _upload(PNG_MAGIC, "x.jpg", "image/jpeg")
        rec = await svc.upload(file, owner_id="u1", chat_id=None)
        assert rec.mime == "image/png"

    async def test_filename_with_path_separators_sanitized(self, service):
        svc, _, _ = service
        file = _upload(PNG_MAGIC, "../evil.png", "image/png")
        rec = await svc.upload(file, owner_id="u1", chat_id=None)
        assert rec.filename == "evil.png"


class TestUploadServiceBulk:
    async def test_all_succeed(self, service):
        svc, _, _ = service
        files = [
            _upload(PNG_MAGIC, "a.png", "image/png"),
            _upload(JPEG_MAGIC, "b.jpg", "image/jpeg"),
            _upload(b"hi", "c.txt", "text/plain"),
        ]
        result = await svc.upload_many(files, owner_id="u1", chat_id=None)
        assert len(result.uploaded) == 3
        assert len(result.failed) == 0

    async def test_partial_failure(self, service):
        # Needs a narrowed policy for the mime failure to exist — the default
        # accepts the svg.
        svc, _, _ = service
        svc._cfg = UploadSettings(
            max_file_bytes=100,
            allowed_mimes=DEFAULT_ALLOWED_MIMES,
            local_root=svc._cfg.local_root,
        )
        files = [
            _upload(PNG_MAGIC, "good.png", "image/png"),
            _upload(b"x" * 500, "big.bin", "application/octet-stream"),
            _upload(b"<svg/>", "bad.svg", "image/svg+xml"),
        ]
        result = await svc.upload_many(files, owner_id="u1", chat_id=None)
        assert len(result.uploaded) == 1
        assert result.uploaded[0].filename == "good.png"
        assert len(result.failed) == 2
        codes = {f.code for f in result.failed}
        assert codes == {"too_large", "unsupported_mime"}

    async def test_empty_batch_raises(self, service):
        svc, _, _ = service
        with pytest.raises(ValueError, match="empty"):
            await svc.upload_many([], owner_id="u1", chat_id=None)

    async def test_batch_over_cap_raises(self, service):
        svc, _, _ = service
        svc._cfg = UploadSettings(max_files_per_batch=2, local_root=svc._cfg.local_root)
        files = [_upload(PNG_MAGIC, f"{i}.png", "image/png") for i in range(3)]
        with pytest.raises(ValueError, match="too many"):
            await svc.upload_many(files, owner_id="u1", chat_id=None)


class TestStreamAndDelete:
    async def test_stream_happy_path(self, service):
        svc, _, _ = service
        file = _upload(PNG_MAGIC, "cat.png", "image/png")
        rec = await svc.upload(file, owner_id="u1", chat_id=None)
        got_rec, it = await svc.stream(rec.id, requester_id="u1")
        chunks = [c async for c in it]
        assert b"".join(chunks) == PNG_MAGIC
        assert got_rec.id == rec.id

    async def test_stream_wrong_owner_returns_not_found(self, service):
        svc, _, _ = service
        file = _upload(PNG_MAGIC, "cat.png", "image/png")
        rec = await svc.upload(file, owner_id="u1", chat_id=None)
        with pytest.raises(NotFound):
            await svc.stream(rec.id, requester_id="someone-else")

    async def test_stream_missing_raises_not_found(self, service):
        svc, _, _ = service
        with pytest.raises(NotFound):
            await svc.stream("nope", requester_id="u1")

    async def test_delete_owner_succeeds_idempotent(self, service):
        svc, _, _ = service
        file = _upload(PNG_MAGIC, "cat.png", "image/png")
        rec = await svc.upload(file, owner_id="u1", chat_id=None)
        await svc.delete(rec.id, requester_id="u1")
        with pytest.raises(NotFound):
            await svc.stream(rec.id, requester_id="u1")
        with pytest.raises(NotFound):
            await svc.delete(rec.id, requester_id="u1")

    async def test_delete_non_owner_raises_not_found(self, service):
        svc, _, _ = service
        file = _upload(PNG_MAGIC, "cat.png", "image/png")
        rec = await svc.upload(file, owner_id="u1", chat_id=None)
        with pytest.raises(NotFound):
            await svc.delete(rec.id, requester_id="someone-else")


# --- SVG: only validated bytes are stored as image/svg+xml ----------------

CLEAN_SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="4"/></svg>'
ACTIVE_SVG = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><circle r="4"/></svg>'


class TestSvgUploads:
    async def test_clean_svg_is_stored_as_svg(self, service):
        svc, adapter, _ = service
        rec = await svc.upload(
            _upload(CLEAN_SVG, "logo.svg", "image/svg+xml"), owner_id="u1", chat_id=None
        )
        assert rec.mime == "image/svg+xml"
        assert adapter.blobs[rec.storage_key] == CLEAN_SVG

    @pytest.mark.parametrize("declared", ["image/svg+xml", "application/octet-stream", ""])
    async def test_active_svg_is_stored_download_only(self, service, declared):
        """Kept byte-for-byte (deliver_artifact relies on that), but never as
        a type a browser would render."""
        svc, adapter, _ = service
        rec = await svc.upload(
            _upload(ACTIVE_SVG, "logo.svg", declared), owner_id="u1", chat_id=None
        )
        assert rec.mime == "application/octet-stream"
        assert adapter.blobs[rec.storage_key] == ACTIVE_SVG

    async def test_svg_bigger_than_parse_cap_is_download_only(self, service):
        from pocketpaw.uploads.svg_safety import SVG_MAX_BYTES

        svc, adapter, _ = service
        big = CLEAN_SVG[:-6] + b"<!--" + b"x" * SVG_MAX_BYTES + b"-->" + CLEAN_SVG[-6:]
        rec = await svc.upload(
            _upload(big, "big.svg", "image/svg+xml"), owner_id="u1", chat_id=None
        )
        assert rec.mime == "application/octet-stream"
        assert adapter.blobs[rec.storage_key] == big

    async def test_presigned_get_forces_attachment_for_svg(self, tmp_path):
        seen: dict = {}

        class _PresignAdapter(_FakeAdapter):
            async def presigned_get(self, key, ttl_seconds, response_content_disposition=None):
                seen["disposition"] = response_content_disposition
                return "https://bucket.example/x"

        svc = UploadService(
            adapter=_PresignAdapter(),
            meta=JSONLFileStore(path=tmp_path / "idx.jsonl"),
            cfg=UploadSettings(local_root=tmp_path),
        )
        rec = await svc.upload(
            _upload(CLEAN_SVG, 'lo"go.svg', "image/svg+xml"), owner_id="u1", chat_id=None
        )
        await svc.presigned_get(rec.id, "u1", 60)
        assert seen["disposition"] == 'attachment; filename="logo.svg"'


class TestSvgUnderXmlTypes:
    @pytest.mark.parametrize(
        ("name", "declared"),
        [("logo.xml", "text/xml"), ("logo.xml", "application/xml"), ("x", "image/foo+xml")],
    )
    async def test_active_svg_under_an_xml_type_is_download_only(self, service, name, declared):
        svc, adapter, _ = service
        rec = await svc.upload(_upload(ACTIVE_SVG, name, declared), owner_id="u1", chat_id=None)
        assert rec.mime == "application/octet-stream"
        assert adapter.blobs[rec.storage_key] == ACTIVE_SVG

    async def test_non_svg_xml_keeps_its_type(self, service):
        svc, _, _ = service
        rec = await svc.upload(
            _upload(b"<feed><entry/></feed>", "f.xml", "application/xml"),
            owner_id="u1",
            chat_id=None,
        )
        assert rec.mime == "application/xml"


async def test_svg_validation_runs_off_the_event_loop(service, monkeypatch):
    """A large SVG parse must not block the loop serving other requests."""
    import threading

    import pocketpaw.uploads.service as service_module

    seen: list[bool] = []
    real = service_module.svg_problem

    def spy(data):
        seen.append(threading.current_thread() is threading.main_thread())
        return real(data)

    monkeypatch.setattr(service_module, "svg_problem", spy)
    svc, _, _ = service
    await svc.upload(_upload(CLEAN_SVG, "logo.svg", "image/svg+xml"), owner_id="u1", chat_id=None)
    assert seen == [False]
