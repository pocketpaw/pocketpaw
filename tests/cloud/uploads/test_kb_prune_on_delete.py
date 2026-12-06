# test_kb_prune_on_delete.py — deleting an upload drops its kb article.
# Drives the real path: index_uploaded_file records the article on the row, a
# delete (one file through EEUploadService.delete, or a whole folder through
# the delete_folder route) tombstones rows and emits FileDeleted per file
# through a real InProcessBus wired by register_upload_listeners, and the
# subscriber removes the article. A delete that lands while kb ingest is still
# running is caught where the article id is recorded. kb-go is a dict-backed
# fake at the KnowledgeService seam, so "article gone" is checked directly;
# Mongo is the mongomock store fixture.
"""A deleted file's kb article must stop being searchable."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pocketpaw_ee.cloud._core.realtime import bus as bus_mod
from pocketpaw_ee.cloud._core.realtime.events import FileDeleted, FileReady
from pocketpaw_ee.cloud.extraction.adapter import ExtractionResult

from pocketpaw.uploads.file_store import FileRecord

pytestmark = pytest.mark.asyncio


class _NoAudience:
    async def audience(self, event):
        return []


class _FakeKB:
    """kb-go stand-in: ingest adds an article, remove_article drops it."""

    def __init__(self) -> None:
        self.articles: dict[tuple[str, str], str] = {}
        self._n = 0
        # Runs inside ingest, before the article exists: a delete here is a
        # delete that lands while the file is still being indexed.
        self.during_ingest = None

    async def ingest_text_to_scope(self, *, scope: str, text: str, source: str):
        if self.during_ingest is not None:
            await self.during_ingest()
        self._n += 1
        article_id = f"art-{self._n}"
        self.articles[(scope, article_id)] = text
        return {"id": article_id}

    async def remove_article(self, scope: str, article_id: str) -> bool:
        self.articles.pop((scope, article_id), None)
        return True


class _FakeChain:
    async def run(self, path: Path, mime: str) -> ExtractionResult:
        return ExtractionResult(text="salary review notes", backend="local")


@pytest.fixture
def kb(monkeypatch):
    from pocketpaw_ee.cloud.agents import knowledge as kn

    fake = _FakeKB()
    monkeypatch.setattr(kn.KnowledgeService, "ingest_text_to_scope", fake.ingest_text_to_scope)
    monkeypatch.setattr(kn.KnowledgeService, "remove_article", fake.remove_article)
    return fake


@pytest.fixture
def bus(monkeypatch):
    from pocketpaw_ee.cloud.uploads.listeners import register_upload_listeners

    live = bus_mod.InProcessBus(resolver=_NoAudience(), conn_manager=None)
    monkeypatch.setattr(bus_mod, "_bus", live)
    register_upload_listeners()
    return live


async def _upload_and_index(
    store, monkeypatch, tmp_path, *, fid: str, workspace: str, folder_path: str = "/"
):
    from pocketpaw_ee.cloud.uploads import listeners

    rec = FileRecord(
        id=fid,
        storage_key=f"chat/202612/{fid}.pdf",
        filename=f"{fid}.pdf",
        mime="application/pdf",
        size=1,
        owner_id="u1",
        chat_id=None,
        created=datetime.now(UTC),
    )
    await store.save_scoped(rec, workspace=workspace, folder_path=folder_path)
    local = tmp_path / f"{fid}.pdf"
    local.write_bytes(b"x")
    monkeypatch.setattr("pocketpaw_ee.cloud.extraction.build_chain", lambda settings: _FakeChain())
    monkeypatch.setattr(
        listeners,
        "_resolve_adapter",
        lambda: SimpleNamespace(local_path=lambda key: local, put=AsyncMock()),
    )
    await listeners.index_uploaded_file(
        FileReady(
            data={
                "workspace_id": workspace,
                "file_id": fid,
                "filename": rec.filename,
                "mime": rec.mime,
                "storage_key": rec.storage_key,
            }
        )
    )


def _service(store):
    from pocketpaw_ee.cloud.uploads.service import EEUploadService

    svc = EEUploadService.__new__(EEUploadService)
    svc._meta = store
    svc._adapter = SimpleNamespace(delete=AsyncMock())
    return svc


async def test_delete_removes_the_kb_article(store, kb, bus, monkeypatch, tmp_path):
    await _upload_and_index(store, monkeypatch, tmp_path, fid="f1", workspace="w1")
    doc = await store.get_doc_scoped("f1", "w1")
    assert doc.kb_article_id and (doc.kb_scope, doc.kb_article_id) in kb.articles

    await _service(store).delete("f1", requester_id="u1", workspace="w1")

    assert kb.articles == {}
    tomb = await store.get_doc_scoped("f1", "w1", include_deleted=True)
    assert tomb.deleted_at is not None
    assert (tomb.kb_article_id, tomb.kb_scope) == (None, None)


async def test_delete_of_never_indexed_file_is_a_no_op(store, kb, bus, monkeypatch):
    removed = AsyncMock(return_value=True)
    from pocketpaw_ee.cloud.agents import knowledge as kn

    monkeypatch.setattr(kn.KnowledgeService, "remove_article", removed)
    rec = FileRecord(
        id="f2",
        storage_key="chat/202612/f2.pdf",
        filename="f2.pdf",
        mime="application/pdf",
        size=1,
        owner_id="u1",
        chat_id=None,
        created=datetime.now(UTC),
    )
    await store.save_scoped(rec, workspace="w1")

    await _service(store).delete("f2", requester_id="u1", workspace="w1")

    removed.assert_not_awaited()


async def test_delete_event_from_another_workspace_leaves_article(
    store, kb, bus, monkeypatch, tmp_path
):
    await _upload_and_index(store, monkeypatch, tmp_path, fid="f3", workspace="w1")
    before = dict(kb.articles)

    await bus.publish(FileDeleted(data={"workspace_id": "w2", "file_id": "f3"}))

    assert kb.articles == before and before


async def test_folder_delete_removes_every_files_kb_article(store, kb, bus, monkeypatch, tmp_path):
    from pocketpaw_ee.cloud.uploads.folder_store import FolderStore
    from pocketpaw_ee.cloud.uploads.router import delete_folder

    await _upload_and_index(
        store, monkeypatch, tmp_path, fid="in-a", workspace="w1", folder_path="/a"
    )
    await _upload_and_index(
        store, monkeypatch, tmp_path, fid="in-a-b", workspace="w1", folder_path="/a/b"
    )
    await _upload_and_index(
        store, monkeypatch, tmp_path, fid="in-ab", workspace="w1", folder_path="/ab"
    )
    survivor = (await store.get_doc_scoped("in-ab", "w1")).kb_article_id
    assert len(kb.articles) == 3
    folder = await FolderStore().create("w1", "u1", "/a")

    await delete_folder(folder.folder_id, cascade=True, workspace="w1", user_id="u1")

    assert list(kb.articles) == [("workspace:w1", survivor)]
    for fid in ("in-a", "in-a-b"):
        tomb = await store.get_doc_scoped(fid, "w1", include_deleted=True)
        assert tomb.deleted_at is not None
        assert (tomb.kb_article_id, tomb.kb_scope) == (None, None)


async def test_delete_while_indexing_leaves_no_article(store, kb, bus, monkeypatch, tmp_path):
    async def _delete_mid_ingest():
        await _service(store).delete("f4", requester_id="u1", workspace="w1")

    kb.during_ingest = _delete_mid_ingest

    await _upload_and_index(store, monkeypatch, tmp_path, fid="f4", workspace="w1")

    assert kb.articles == {}
    tomb = await store.get_doc_scoped("f4", "w1", include_deleted=True)
    assert tomb.deleted_at is not None and tomb.kb_article_id is None
