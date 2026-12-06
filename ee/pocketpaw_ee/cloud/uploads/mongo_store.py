"""Mongo-backed metadata store for EE uploads, workspace-scoped.

This store is the only owner of ``FileUpload`` writes in the package
(``extracted_text`` and ``book_agent`` call its setters, never Beanie). Every
read and write pins ``workspace``, so no caller can cross tenants, and reads
skip soft-deleted rows unless they ask for tombstones (``include_deleted``).

Listings (``list_by_workspace``, ``iter_by_workspace``, ``iter_by_pocket``)
partition on a tri-state ``pocket_id`` (``LIST_WORKSPACE_ONLY`` means "rows
with no pocket"), and their dict rows carry the library fields (tags,
collections, hide_from_ai, summary, agent_id, kb_article_id, kb_scope) so
/files needs no second query. ``iter_link_rows`` feeds the links graph and
``get_many_scoped`` is the one ``$in`` batch read.

Setters touch only what they are given: ``set_library_metadata`` (``None``
leaves a field alone), ``set_kb_article`` (the article id + scope pair a later
hide-from-AI purge targets; ``None`` clears it), ``set_extracted_text`` (key and
content_version always written together) and ``set_book_agent``.
``reassign_kb_article`` moves tracking after a reingest renames an article;
``list_by_kb_articles`` is its reverse, mapping kb search hits back to rows and
dropping hidden-from-AI rows (``$ne: True``: legacy rows have no such key).

Folder operations share ``_under_prefix_filter``. ``soft_delete_under_prefix``
returns the rows it deleted so the upload service can emit FileDeleted for each.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, NamedTuple

from pocketpaw.uploads.file_store import FileRecord
from pocketpaw_ee.cloud.uploads.models import FileUpload


class _Sentinel:
    """Distinct type for the ``pocket_id IS None`` filter sentinel.

    Plain ``None`` already means "don't filter" on the legacy
    ``list_by_workspace`` API; we need a separate value so callers can
    explicitly ask for workspace-only rows (``pocket_id is None``) without
    overloading ``None`` to mean both.
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover — debugging only
        return "LIST_WORKSPACE_ONLY"


LIST_WORKSPACE_ONLY = _Sentinel()
"""Sentinel: pass as ``pocket_id`` to filter rows where ``pocket_id IS None``."""


class KbTrackedRecord(NamedTuple):
    """One file row plus the kb-go article it was ingested into (FL-11b).

    ``scope`` is the row's stored ``kb_scope`` and may be ``None`` on a row
    written before the column existed. The caller keeps the pair together
    because the same article id can legitimately exist in two scopes (kb-go
    slugs an article off its title), so the id alone does not identify a hit.
    """

    article_id: str
    scope: str | None
    record: FileRecord


def _under_prefix_filter(workspace: str, prefix: str) -> dict[str, Any]:
    """Live files in ``workspace`` whose folder is ``prefix`` or below it.

    Exactly the old Python test ``fp == prefix or (prefix != "/" and
    fp.startswith(prefix + "/"))`` with ``fp = folder_path or "/"``: a row with
    no folder reads as root. The descendant clause is an anchored regex on the
    ``re.escape``d prefix, so ``.``, ``(`` or ``+`` in a folder name match
    themselves and a sibling like ``/a.b`` never matches ``/a-b``.
    """
    clauses: list[dict[str, Any]] = [{"folder_path": prefix}]
    if prefix != "/":
        clauses.append({"folder_path": {"$regex": "^" + re.escape(prefix + "/")}})
    # A missing / null / empty folder_path reads as "/", which only "/" matches
    # (and "", whose descendant clause "/" prefixes everything).
    if prefix in ("/", ""):
        clauses.append({"folder_path": {"$in": [None, ""]}})
    return {"workspace": workspace, "deleted_at": None, "$or": clauses}


class MongoFileStore:
    """Workspace-scoped metadata store for EE uploads."""

    async def save_scoped(
        self,
        record: FileRecord,
        workspace: str,
        *,
        folder_path: str = "/",
        pocket_id: str | None = None,
    ) -> None:
        doc = FileUpload(
            file_id=record.id,
            storage_key=record.storage_key,
            filename=record.filename,
            mime=record.mime,
            size=record.size,
            workspace=workspace,
            owner=record.owner_id,
            chat_id=record.chat_id,
            folder_path=folder_path or "/",
            pocket_id=pocket_id,
        )
        await doc.insert()

    async def get_doc_scoped(
        self, file_id: str, workspace: str, *, include_deleted: bool = False
    ) -> FileUpload | None:
        """The workspace's row for ``file_id``. ``include_deleted`` also matches
        a tombstone: the FileDeleted subscriber reads the row after delete."""
        query = [FileUpload.file_id == file_id, FileUpload.workspace == workspace]
        if not include_deleted:
            query.append(FileUpload.deleted_at == None)  # noqa: E711
        return await FileUpload.find_one(*query)

    async def set_library_metadata(
        self,
        file_id: str,
        workspace: str,
        *,
        tags: list[str] | None = None,
        collections: list[str] | None = None,
        hide_from_ai: bool | None = None,
        summary: str | None = None,
        link_names: list[str] | None = None,
    ) -> FileUpload | None:
        """Set library metadata on one live row, workspace-scoped (FL-1, FC-1).

        Only the fields passed as non-``None`` are updated — omitted fields
        keep their current value. Returns the updated doc, or ``None`` if no
        live row matches ``(file_id, workspace)``. The workspace filter is
        always applied, so a caller cannot mutate another tenant's rows.

        ``summary`` (FC-1) follows the same rule, which means this setter
        cannot CLEAR a summary — ``None`` is "leave it alone", not "erase it".
        That is deliberate and matches the other fields; the only writer that
        would want to erase one is a human, and the PATCH route handles an
        explicit empty string by writing ``""``.
        """
        doc = await self.get_doc_scoped(file_id, workspace)
        if doc is None:
            return None
        if tags is not None:
            doc.tags = [str(t) for t in tags]
        if collections is not None:
            doc.collections = [str(c) for c in collections]
        if hide_from_ai is not None:
            doc.hide_from_ai = bool(hide_from_ai)
        if summary is not None:
            doc.summary = str(summary)
        if link_names is not None:
            doc.link_names = [str(n) for n in link_names]
        await doc.save()
        return doc

    async def set_kb_article(
        self,
        file_id: str,
        workspace: str,
        *,
        article_id: str | None,
        scope: str | None,
    ) -> FileUpload | None:
        """Record (or clear) the tracked kb-go article on one row (FL-11b).

        Workspace-scoped: the workspace filter is always applied, so a caller
        cannot mutate another tenant's rows. Pass a non-empty ``article_id`` +
        ``scope`` after a successful ingest to enable a later purge; pass
        ``None`` for both to clear the tracking after a purge (so a re-index
        re-populates it). Both fields are always written to the given values.
        Returns the updated doc, or ``None`` if no live row matches
        ``(file_id, workspace)``.
        """
        doc = await self.get_doc_scoped(file_id, workspace)
        if doc is None:
            return None
        doc.kb_article_id = article_id
        doc.kb_scope = scope
        await doc.save()
        return doc

    async def set_book_agent(
        self,
        file_id: str,
        workspace: str,
        *,
        agent_id: str | None,
    ) -> FileUpload | None:
        """Bind (or clear) this file's dedicated book agent (BA-1).

        Workspace-scoped like every other write here — the filter is applied on
        the read, so a caller cannot bind another tenant's row. Pass an agent id
        after the book's text has landed in that agent's KB scope; pass ``None``
        to clear a bind (e.g. the agent was deleted). Returns the updated doc,
        or ``None`` if no live row matches ``(file_id, workspace)``.
        """
        doc = await self.get_doc_scoped(file_id, workspace)
        if doc is None:
            return None
        doc.agent_id = agent_id
        await doc.save()
        return doc

    async def set_extracted_text(
        self,
        file_id: str,
        workspace: str,
        *,
        key: str | None,
        content_version: int | None,
    ) -> FileUpload | None:
        """Point a row at its persisted extraction blob (T0).

        Workspace-scoped like every other write here — the filter is applied on
        the read, so a caller cannot re-point another tenant's row. Pass the
        storage key plus the ``content_version`` the text was extracted FROM
        after a successful blob write; pass ``None`` for both to clear the
        pointer (the reader then falls back to a live extraction). Both fields
        are always written to the given values, the way ``set_kb_article``
        writes its pair — they only mean anything together, so a partial update
        would leave a key whose freshness cannot be judged.

        Returns the updated doc, or ``None`` if no live row matches
        ``(file_id, workspace)``.
        """
        doc = await self.get_doc_scoped(file_id, workspace)
        if doc is None:
            return None
        doc.extracted_text_key = key
        doc.extracted_text_version = content_version
        await doc.save()
        return doc

    async def reassign_kb_article(
        self,
        workspace: str,
        *,
        old_article_id: str,
        new_article_id: str,
        scope: str,
    ) -> int:
        """Move FL-11b tracking from one article id to another (living-wiki).

        A reingest can recompile an article under a NEW slug; any upload row
        still tracking the old id would purge a dead article on a later
        hide-from-AI toggle while the live copy survives. Workspace-scoped
        like every other write here. Returns the number of rows updated
        (usually 0 or 1). No-op when the ids are equal.
        """
        if old_article_id == new_article_id:
            return 0
        updated = 0
        docs = await FileUpload.find(
            FileUpload.workspace == workspace,
            FileUpload.kb_article_id == old_article_id,
        ).to_list()
        for doc in docs:
            doc.kb_article_id = new_article_id
            doc.kb_scope = scope
            await doc.save()
            updated += 1
        return updated

    async def rewrite_folder_prefix(
        self,
        workspace: str,
        old_prefix: str,
        new_prefix: str,
    ) -> int:
        """Rewrite ``folder_path`` on every live file under ``old_prefix``.

        Handles the row AT ``old_prefix`` (``folder_path == old_prefix``)
        plus strict descendants (``folder_path`` starts with ``old_prefix + "/"``).
        Returns count updated. Retry-safe: files already under ``new_prefix``
        are left alone.
        """
        if old_prefix == new_prefix:
            return 0
        count = 0
        # The query narrows to candidates; the loop below keeps the exact test.
        cursor = FileUpload.find(_under_prefix_filter(workspace, old_prefix))
        async for d in cursor:
            fp = d.folder_path or "/"
            if fp == old_prefix:
                d.folder_path = new_prefix
                await d.save()
                count += 1
            elif old_prefix != "/" and fp.startswith(old_prefix + "/"):
                d.folder_path = new_prefix + fp[len(old_prefix) :]
                await d.save()
                count += 1
        return count

    async def soft_delete_under_prefix(
        self, workspace: str, prefix: str
    ) -> list[tuple[str, str | None]]:
        """Soft-delete every live file under ``prefix`` (at or below).

        One projected read of the live rows, then one ``update_many`` that
        stamps ``deleted_at`` on exactly those ids, so a row inserted in
        between is never deleted unseen. Returns the ``(file_id, chat_id)``
        pairs it deleted; ``uploads.service.soft_delete_files_under_prefix``
        emits FileDeleted for each.
        """
        # no-event: the service helper emits FileDeleted per returned row.
        coll = FileUpload.get_pymongo_collection()
        flt = _under_prefix_filter(workspace, prefix)
        rows = [
            (d["file_id"], d.get("chat_id"))
            async for d in coll.find(flt, {"file_id": 1, "chat_id": 1, "_id": 0})
        ]
        if rows:
            await coll.update_many(
                {**flt, "file_id": {"$in": [fid for fid, _ in rows]}},
                {"$set": {"deleted_at": datetime.now(UTC)}},
            )
        return rows

    async def count_under_prefix(self, workspace: str, prefix: str) -> int:
        """Live files at or below ``prefix``, counted server-side."""
        return await FileUpload.find(_under_prefix_filter(workspace, prefix)).count()

    async def get_scoped(self, file_id: str, workspace: str) -> FileRecord | None:
        doc = await FileUpload.find_one(
            FileUpload.file_id == file_id,
            FileUpload.workspace == workspace,
            FileUpload.deleted_at == None,  # noqa: E711 beanie needs literal None
        )
        return self._to_record(doc)

    async def get_many_scoped(self, file_ids: list[str], workspace: str) -> dict[str, FileRecord]:
        """Batch counterpart to :meth:`get_scoped` — one query, keyed by file_id.

        Same filters as ``get_scoped`` (workspace pin, live rows only), so an id
        that belongs to another workspace is simply absent from the result.
        """
        ids = list({f for f in file_ids if f})
        if not ids or not workspace:
            return {}
        docs = await FileUpload.find(
            {"file_id": {"$in": ids}, "workspace": workspace, "deleted_at": None}
        ).to_list()
        out: dict[str, FileRecord] = {}
        for doc in docs:
            rec = self._to_record(doc)
            if rec is not None:
                out[rec.id] = rec
        return out

    async def get_unscoped(self, file_id: str) -> FileRecord | None:
        """Find a live record by file_id without workspace filter.

        Intended for call sites that lack tenant context (e.g. the OSS chat
        bridge in single-user self-hosted deployments). Multi-tenant cloud
        chat flows should use ``get_scoped`` with an authenticated workspace
        and never call this.
        """
        doc = await FileUpload.find_one(
            FileUpload.file_id == file_id,
            FileUpload.deleted_at == None,  # noqa: E711
        )
        return self._to_record(doc)

    @staticmethod
    def _to_record(doc: FileUpload | None) -> FileRecord | None:
        if doc is None:
            return None
        return FileRecord(
            id=doc.file_id,
            storage_key=doc.storage_key,
            filename=doc.filename,
            mime=doc.mime,
            size=doc.size,
            owner_id=doc.owner,
            chat_id=doc.chat_id,
            created=doc.createdAt or datetime.now(UTC),
            # Library metadata, read defensively: legacy rows predate every
            # one of these fields. This is the path the flat ``GET /files``
            # listing is built from, so a field missing HERE is a field the
            # Files panel can never render no matter what the DB holds.
            folder_path=getattr(doc, "folder_path", None) or "/",
            tags=list(getattr(doc, "tags", None) or []),
            collections=list(getattr(doc, "collections", None) or []),
            summary=getattr(doc, "summary", None),
            agent_id=getattr(doc, "agent_id", None),
        )

    async def iter_by_workspace(
        self,
        workspace: str,
        *,
        include_deleted: bool = False,
        limit: int = 500,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield upload docs for a workspace as plain dicts.

        Used by the unified files module (ee/cloud/files) to surface the
        chat-source slice. Keeps the shape minimal — callers convert to their
        own row types.
        """
        query: list[Any] = [FileUpload.workspace == workspace]
        if not include_deleted:
            query.append(FileUpload.deleted_at == None)  # noqa: E711
        cursor = FileUpload.find(*query).sort([("createdAt", -1)]).limit(limit)
        async for doc in cursor:
            created = doc.createdAt
            updated = getattr(doc, "updatedAt", None) or created
            yield {
                "file_id": doc.file_id,
                "filename": doc.filename,
                "mime": doc.mime,
                "size": doc.size,
                # Legacy keys (workspace/owner) retained for back-compat.
                "workspace": doc.workspace,
                "owner": doc.owner,
                # Canonical keys used by ee.cloud.files providers.
                "workspace_id": doc.workspace,
                "owner_id": doc.owner,
                "chat_id": doc.chat_id,
                "folder_path": getattr(doc, "folder_path", None) or "/",
                "created_at": created,
                "updated_at": updated,
                "tags": list(getattr(doc, "tags", []) or []),
                "collections": list(getattr(doc, "collections", []) or []),
                "hide_from_ai": bool(getattr(doc, "hide_from_ai", False)),
                # FC-1: read defensively — legacy rows predate the field.
                "summary": getattr(doc, "summary", None),
                # Living-wiki API: FL-11b ingest tracking, so /knowledge/uploads
                # can derive has_article without a second query; pocket_id so
                # workspace-level listings can exclude pocket-private rows.
                "kb_article_id": getattr(doc, "kb_article_id", None),
                "kb_scope": getattr(doc, "kb_scope", None),
                "pocket_id": getattr(doc, "pocket_id", None),
                # BA-1: the dedicated co-reader agent made from this file, so
                # the listing can offer "open" vs "make" without a second read.
                "agent_id": getattr(doc, "agent_id", None),
            }

    async def list_by_workspace(
        self,
        workspace: str,
        *,
        limit: int = 200,
        chat_id: str | None = None,
        pocket_id: str | None | _Sentinel = None,
        ai_visible_only: bool = False,
    ) -> list[FileRecord]:
        """Return live (non-deleted) file records in a workspace.

        Newest first. When ``chat_id`` is supplied, narrow further to the
        uploads that originated in that chat. The workspace filter always
        applies — cross-workspace bleed is not allowed through this API.

        ``pocket_id`` is tri-state:
        - ``None`` (default): no pocket filter applied (legacy behaviour;
          returns workspace-scoped + pocket-scoped rows alike).
        - A string id: filter to rows scoped to that pocket.
        - ``LIST_WORKSPACE_ONLY`` sentinel: filter to ``pocket_id IS None``
          rows (workspace-scoped uploads only — what the workspace Files
          panel surfaces).

        ``ai_visible_only`` excludes rows whose owner set ``hide_from_ai``.
        OFF by default so the Files panel keeps listing every file the user
        owns — hiding a file from the AI does not hide it from its owner.
        Pass it from any AI-facing caller (the ``pocketpaw_files`` MCP
        server does).
        """
        capped = max(1, min(limit, 500))
        query: dict = {
            "workspace": workspace,
            "deleted_at": None,
        }
        if ai_visible_only:
            # ``$ne: True``, NOT ``== False``. Rows created before FL-1 have
            # no ``hide_from_ai`` key at all, and an equality match does not
            # match a missing key — the equality form would silently return
            # nothing for every legacy row. Same reasoning, same spelling as
            # ``list_by_kb_articles``; see its docstring.
            query["hide_from_ai"] = {"$ne": True}
        if chat_id:
            query["chat_id"] = chat_id
        if pocket_id is LIST_WORKSPACE_ONLY:
            query["pocket_id"] = None
        elif isinstance(pocket_id, str):
            query["pocket_id"] = pocket_id
        docs = await FileUpload.find(query).sort([("createdAt", -1)]).limit(capped).to_list()
        return [r for r in (self._to_record(d) for d in docs) if r is not None]

    async def list_by_kb_articles(
        self,
        workspace: str,
        article_ids: list[str],
        *,
        pocket_id: str | None | _Sentinel = None,
        limit: int = 200,
    ) -> list[KbTrackedRecord]:
        """Resolve kb-go article ids back to the file rows ingested into them.

        The reverse of :meth:`set_kb_article`, and the join that turns a kb
        content search into a FILES answer. Returns one triple per matching
        live row; ordering is not meaningful here (the caller re-ranks by the
        search's own order), so no sort is applied.

        Filters, all deliberate:

        * ``workspace`` — always applied, like every other read here. Without
          it a shared article id would read another tenant's row.
        * ``deleted_at IS NULL`` — a soft-deleted file is gone from the panel
          and must be gone from search.
        * ``hide_from_ai`` — written as ``$ne: True`` rather than ``== False``.
          Rows created before FL-1 have NO ``hide_from_ai`` key in Mongo, and
          ``{"hide_from_ai": False}`` does not match a missing key, so the
          equality form would silently return nothing for every legacy row.
          The ``$ne`` form matches missing-and-False and excludes only rows the
          owner explicitly hid. This filter is defence in depth: hiding a file
          also purges its article, but a purge that failed leaves the tracking
          behind, and a hidden file resurfacing in search is exactly the leak
          the toggle exists to prevent.
        * ``pocket_id`` — the same tri-state as :meth:`list_by_workspace`
          (``None`` = no filter, a string = that pocket, ``LIST_WORKSPACE_ONLY``
          = workspace-scoped rows only), so search partitions pockets exactly
          the way the listing does.

        An empty ``article_ids`` short-circuits — an unbounded ``$in: []``
        query is a pointless round trip.
        """
        ids = [a for a in article_ids if a]
        if not ids:
            return []
        capped = max(1, min(limit, 500))
        query: dict = {
            "workspace": workspace,
            "deleted_at": None,
            "kb_article_id": {"$in": ids},
            "hide_from_ai": {"$ne": True},
        }
        if pocket_id is LIST_WORKSPACE_ONLY:
            query["pocket_id"] = None
        elif isinstance(pocket_id, str):
            query["pocket_id"] = pocket_id
        docs = await FileUpload.find(query).limit(capped).to_list()
        out: list[KbTrackedRecord] = []
        for doc in docs:
            rec = self._to_record(doc)
            if rec is None:
                continue
            article_id = getattr(doc, "kb_article_id", None)
            if not article_id:
                continue
            out.append(
                KbTrackedRecord(
                    article_id=article_id,
                    scope=getattr(doc, "kb_scope", None),
                    record=rec,
                )
            )
        return out

    async def iter_link_rows(
        self,
        workspace: str,
        *,
        pocket_id: str | None | _Sentinel = None,
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        """Live rows with the fields link resolution needs, newest first.

        Same tri-state ``pocket_id`` as :meth:`list_by_workspace`. The
        workspace filter always applies. Fetches ``limit + 1`` so a caller
        can tell whether the library was truncated.
        """
        query: dict = {"workspace": workspace, "deleted_at": None}
        if pocket_id is LIST_WORKSPACE_ONLY:
            query["pocket_id"] = None
        elif isinstance(pocket_id, str):
            query["pocket_id"] = pocket_id
        docs = await FileUpload.find(query).sort([("createdAt", -1)]).limit(limit + 1).to_list()
        return [
            {
                "file_id": d.file_id,
                "filename": d.filename,
                "mime": d.mime,
                "tags": list(d.tags or []),
                "collections": list(d.collections or []),
                "link_names": list(getattr(d, "link_names", None) or []),
                "created_at": d.createdAt,
            }
            for d in docs
        ]

    async def count_by_workspace(
        self,
        workspace: str,
        *,
        pocket_id: str | None | _Sentinel = None,
    ) -> int:
        """Count live (non-deleted) file records in a workspace.

        Mirrors ``list_by_workspace``'s tri-state ``pocket_id`` so the
        count always describes exactly the rows a matching list call would
        return:
        - ``None`` (default): no pocket filter applied.
        - A string id: rows scoped to that pocket.
        - ``LIST_WORKSPACE_ONLY`` sentinel: rows with ``pocket_id IS None``
          (workspace-scoped uploads only — what the workspace Files panel
          surfaces).
        """
        query: dict = {
            "workspace": workspace,
            "deleted_at": None,
        }
        if pocket_id is LIST_WORKSPACE_ONLY:
            query["pocket_id"] = None
        elif isinstance(pocket_id, str):
            query["pocket_id"] = pocket_id
        return await FileUpload.find(query).count()

    async def iter_by_pocket(
        self,
        workspace: str,
        pocket_id: str,
        *,
        include_deleted: bool = False,
        limit: int = 500,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield upload docs for a single pocket as plain dicts.

        Symmetric with :meth:`iter_by_workspace`. Used by the unified
        files endpoint when the FE asks for a pocket-scoped listing.
        Always includes a workspace filter so cross-workspace bleed is
        impossible via this API.
        """
        query: list[Any] = [
            FileUpload.workspace == workspace,
            FileUpload.pocket_id == pocket_id,
        ]
        if not include_deleted:
            query.append(FileUpload.deleted_at == None)  # noqa: E711
        cursor = FileUpload.find(*query).sort([("createdAt", -1)]).limit(limit)
        async for doc in cursor:
            created = doc.createdAt
            updated = getattr(doc, "updatedAt", None) or created
            yield {
                "file_id": doc.file_id,
                "filename": doc.filename,
                "mime": doc.mime,
                "size": doc.size,
                "workspace": doc.workspace,
                "owner": doc.owner,
                "workspace_id": doc.workspace,
                "owner_id": doc.owner,
                "chat_id": doc.chat_id,
                "pocket_id": doc.pocket_id,
                "folder_path": getattr(doc, "folder_path", None) or "/",
                "created_at": created,
                "updated_at": updated,
                "tags": list(getattr(doc, "tags", []) or []),
                "collections": list(getattr(doc, "collections", []) or []),
                "hide_from_ai": bool(getattr(doc, "hide_from_ai", False)),
                # FC-1: read defensively — legacy rows predate the field.
                "summary": getattr(doc, "summary", None),
                # BA-1: same bind the workspace listing carries — a pocket's
                # Files panel offers the book agent on the same terms.
                "agent_id": getattr(doc, "agent_id", None),
            }

    async def count_by_pocket(self, workspace: str, pocket_id: str) -> int:
        """Count live (non-deleted) files in a pocket. Cheap, one query."""
        return await FileUpload.find(
            FileUpload.workspace == workspace,
            FileUpload.pocket_id == pocket_id,
            FileUpload.deleted_at == None,  # noqa: E711
        ).count()

    async def soft_delete_scoped(self, file_id: str, workspace: str) -> None:
        doc = await FileUpload.find_one(
            FileUpload.file_id == file_id,
            FileUpload.workspace == workspace,
        )
        if doc is None:
            return
        doc.deleted_at = datetime.now(UTC)
        await doc.save()
