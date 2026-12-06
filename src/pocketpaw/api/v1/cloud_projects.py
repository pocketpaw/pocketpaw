"""Cloud projects router — create workspace-scoped project folders.

Each project is an S3 key prefix (folder) at::

    projects/{workspace_id}/{user_id}/{project_name}/

The project folder is created by writing a zero-byte marker object at
that prefix. S3-compatible stores (AWS S3, MinIO, Cloudflare R2) render
this as a folder in their UI; the local-disk adapter creates an empty
directory marker file.

Created: 2026-06-22
Updated: 2026-06-23 — added POST /cloud/projects/clone (git clone into project).
Updated: 2026-07-15 (fix/workspace-vm-map-to-db) — the workspace-VM store
    accessors are now async + Mongo-backed; ``await`` the VM lookups in
    ``_ensure_vm_project_dir`` / ``_clone_into_vm``.
Updated: 2026-09-04 — ``_upload_directory`` no longer walks the cloned tree on
    the event loop. The ``os.walk`` moved into ``_walk_repo_files`` and is
    reached through ``asyncio.to_thread``; the uploads themselves stay in the
    coroutine because each one awaits the storage adapter.
Updated: 2026-09-07 — the router had no auth dependency and took its tenant
    from an ``X-Workspace-Id`` header defaulting to ``"default"``, so an
    anonymous caller could read, write and enumerate any workspace's project
    storage by naming it. Every route now depends on ``resolve_project_scope``,
    which trusts the session the EE auth bridge resolved and otherwise refuses.
    See that function for why ``require_scope`` is the wrong gate here.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import re
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from pocketpaw.api.v1.schemas.files import (
    BrowseResponse,
    CreateFileRequest,
    FileActionResponse,
    FileEntry,
    MkdirRequest,
    RenameRequest,
    WriteFileRequest,
)
from pocketpaw.uploads.config import download_headers
from pocketpaw.uploads.factory import build_adapter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Cloud Projects"])

# ── Singleton adapter (same local root as the uploads module) ─────────────────
_ROOT = Path.home() / ".pocketpaw" / "uploads"
_ADAPTER = build_adapter(_ROOT)


class CreateCloudProjectRequest(BaseModel):
    """Request body for creating a new cloud project."""

    project_name: str


class CreateCloudProjectResponse(BaseModel):
    """Response after successfully creating a cloud project folder."""

    ok: bool
    project_name: str
    path: str
    local_path: str
    workspace_id: str
    user_id: str
    vm_project_path: str = ""


class CloneGitRepoRequest(BaseModel):
    """Request body for cloning a git repository into a new cloud project."""

    repo_url: str
    include_git: bool = False


async def _empty_stream() -> AsyncIterator[bytes]:
    """An async iterator that yields nothing (zero-byte marker)."""
    if False:
        yield b""


# The middle segment of the storage key. It has always been the constant
# "local" for every caller that reaches this router in practice — cloud callers
# authenticate with a session cookie, which set neither api_key nor oauth_token,
# so the old _resolve_ids fell through to its default on every cloud request.
# It is kept as a constant deliberately: the workspace segment is the tenancy
# boundary, and changing this one would orphan every project already stored
# under projects/<workspace>/local/. Treat it as a vestigial path component,
# not as an owner.
_USER_SEGMENT = "local"

# The workspace for a deployment with no cloud session — a local install, or an
# OSS caller holding a master token or an API key. Matches the value the old
# header default produced, so existing local projects keep resolving.
_LOCAL_WORKSPACE = "default"


async def resolve_project_scope(request: Request) -> tuple[str, str]:
    """Resolve (workspace_id, user_segment), or refuse the request.

    THIS IS THE TENANCY BOUNDARY OF THIS ROUTER. Every route stores and reads
    under ``projects/{workspace_id}/...``, so whatever this returns decides
    which tenant's files a caller reaches.

    It used to be ``http_request.headers.get("X-Workspace-Id", "default")``.
    A header is chosen by the caller, and the router carried no auth
    dependency, so an anonymous request could read, write and enumerate any
    tenant's project storage by naming the workspace — and workspace ids are
    not secret, the frontend sends one on every request.

    Two sources are trusted, in order, and nothing else is:

    1. ``request.state.workspace_id``, stamped by the EE auth bridge middleware
       from the caller's own JWT session. This is the cloud path. The OSS
       package cannot import pocketpaw_ee, so a plain request-state attribute
       is the seam; see ee/pocketpaw_ee/cloud/_core/ee_auth_bridge.py.
    2. An OSS-authenticated caller with no cloud session — master token,
       dashboard cookie, genuine localhost, a pp_ API key, or an OAuth token.
       That is a single-tenant install, and it gets the local workspace.

    Anything else is anonymous and gets a 401. Note this router cannot use
    require_scope: the cloud frontend calls it as an ordinary workspace member,
    and the EE bridge grants OSS full_access only to platform superusers, so a
    scope gate would 403 every legitimate cloud user.
    """
    workspace_id = getattr(request.state, "workspace_id", None)
    if workspace_id:
        return str(workspace_id), _USER_SEGMENT

    if (
        getattr(request.state, "full_access", False)
        or getattr(request.state, "api_key", None) is not None
        or getattr(request.state, "oauth_token", None) is not None
    ):
        return _LOCAL_WORKSPACE, _USER_SEGMENT

    raise HTTPException(status_code=401, detail="Unauthorized")


async def _require_project(workspace_id: str, user_id: str, project_name: str) -> str:
    """Return the project key prefix. Raises 404 if the project does not exist."""
    project_key = f"projects/{workspace_id}/{user_id}/{project_name}/"
    try:
        if not await _ADAPTER.exists(project_key):
            raise HTTPException(
                status_code=404,
                detail=f"Cloud project '{project_name}' not found",
            )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Could not verify project existence: {exc}",
        ) from exc
    return project_key


async def _project_filesystem_path(workspace_id: str, user_id: str, project_name: str) -> str:
    """Return the local filesystem path for a project, or empty string for
    remote-only adapters (S3)."""
    project_key = f"projects/{workspace_id}/{user_id}/{project_name}/"
    raw_local = _ADAPTER.local_path(project_key)
    if raw_local is not None:
        return f"~/{raw_local.relative_to(Path.home()).as_posix()}"
    return ""


# ── Git clone helpers ──────────────────────────────────────────────────────────


def _extract_project_name(repo_url: str) -> str:
    """Derive a safe project name from a git repository URL.

    Strips protocol/authentication and normalises the path into a
    single identifier — e.g. ``user/repo`` → ``user-repo``.

    Examples::

        https://github.com/user/repo.git        → user-repo
        git@github.com:user/repo.git             → user-repo
        https://github.com/user/repo             → user-repo
        https://github.com/user/repo.git         → user-repo
        https://gitlab.com/group/subgroup/repo   → subgroup-repo
    """
    url = repo_url.strip()

    # Strip trailing .git
    url = re.sub(r"\.git$", "", url)

    # Extract the path component: everything after the host.
    # Handles https://*, http://*, git@*, ssh://git@*
    if "://" in url:
        path_part = url.split("://", 1)[1]
    elif "@" in url:
        path_part = url.split("@", 1)[1]
    else:
        path_part = url

    # Remove the host:port portion (first segment before a slash)
    if "/" in path_part:
        # ``path_part`` is something like ``github.com/user/repo`` or
        # ``git@github.com:user/repo`` (but we already stripped the ``@`` part).
        # Split on the first slash and take everything after.
        segments = path_part.split("/", 1)
        if len(segments) > 1:
            path_part = segments[1]
        else:
            path_part = segments[0]

    # Normalise colon separators (git@ style) to slashes.
    path_part = path_part.replace(":", "/")

    # Split into parts, filter empties, take the last two meaningful segments.
    parts = [p for p in path_part.split("/") if p]
    if len(parts) >= 2:
        return f"{parts[-2]}-{parts[-1]}"
    return parts[-1] if parts else "cloned-repo"


def _walk_repo_files(base: Path, include_git: bool) -> list[Path]:
    """Materialise every file under ``base``, in ``os.walk`` order.

    Deliberately synchronous so ``_upload_directory`` can hand it to
    ``asyncio.to_thread``. The ``.git`` prune has to live in here with the walk:
    it works by mutating ``dirs`` in place, which only stops os.walk descending
    if it happens mid-traversal.
    """
    found: list[Path] = []
    for root, dirs, files in os.walk(base):
        # Skip the .git directory by default.
        if not include_git:
            dirs[:] = [d for d in dirs if d != ".git"]

        for file_name in files:
            found.append(Path(root) / file_name)
    return found


async def _upload_directory(local_dir: str, project_key: str, include_git: bool = False) -> None:
    """Recursively upload a local directory tree into the storage adapter.

    By default skips the ``.git`` directory. Pass ``include_git=True`` to
    preserve it (needed for git operations inside cloud projects).
    Small files are read in one shot; larger files stream through 64 KiB
    chunks so we don't buffer the whole repo in memory.
    """
    base = Path(local_dir)

    # The walk is done in a worker thread: os.walk stats every entry in the
    # tree, and a freshly cloned repo is thousands of syscalls. We serve from a
    # single uvicorn process with no --workers, so traversing inline held the
    # event loop — and every other in-flight request — until it finished. Only
    # the traversal moves; the upload loop stays in the coroutine because each
    # iteration awaits the storage adapter.
    for local_path in await asyncio.to_thread(_walk_repo_files, base, include_git):
        relative = local_path.relative_to(base).as_posix()
        full_key = f"{project_key}{relative}"

        mime, _ = mimetypes.guess_type(str(local_path))

        async def _stream(path: Path = local_path) -> AsyncIterator[bytes]:
            with open(path, "rb") as fh:
                while True:
                    chunk = fh.read(65536)
                    if not chunk:
                        break
                    yield chunk

        try:
            await _ADAPTER.put(
                full_key,
                _stream(),
                mime or "application/octet-stream",
            )
        except Exception as exc:
            logger.warning(
                "Failed to upload %s to cloud project: %s",
                relative,
                exc,
            )
            raise HTTPException(
                status_code=500,
                detail=f"Failed to upload {relative}: {exc}",
            ) from exc


# ── Workspace VM project subdirectory helpers (NEW) ────────────────────────


async def _ensure_vm_project_dir(workspace_id: str, project_name: str) -> str:
    """Create a project subdirectory inside the workspace VM.

    Returns the VM path (e.g. ``/workspace/my-project``) or empty string
    if the VM is not available.

    Handles the race where the VM is still provisioning when the project
    is created — waits up to 60 s for the VM to reach "started" state.
    """
    try:
        from pocketpaw_ee.cloud.daytona.store import (
            get_workspace_vm_config,
            get_workspace_vm_sandbox_id,
        )

        sandbox_id = await get_workspace_vm_sandbox_id(workspace_id)
        if not sandbox_id:
            logger.debug("_ensure_vm_project_dir: no VM for workspace %s", workspace_id)
            return ""

        from pocketpaw_ee.cloud.daytona.client import get_daytona_client

        client = get_daytona_client()
        if client is None:
            return ""

        # Wait for the VM to be started before creating directories.
        try:
            info = await client.get_sandbox_by_id(sandbox_id)
            if info.state != "started":
                logger.info(
                    "_ensure_vm_project_dir: VM %s is %s — waiting for started",
                    sandbox_id,
                    info.state,
                )
                await client.wait_for_sandbox(sandbox_id, target_state="started", timeout=60)
        except Exception as exc:
            logger.warning("_ensure_vm_project_dir: could not ensure VM is started: %s", exc)
            return ""

        config = await get_workspace_vm_config(workspace_id)
        root = config.get("root_dir", "/workspace")
        vm_path = f"{root}/{project_name}"

        await client.create_folder(sandbox_id, vm_path)
        logger.info("Created VM project dir %s in sandbox %s", vm_path, sandbox_id)
        return vm_path
    except Exception as exc:
        logger.warning("Failed to create VM project dir (non-fatal): %s", exc)
        return ""


async def _clone_into_vm(
    workspace_id: str,
    project_name: str,
    repo_url: str,
) -> None:
    """Clone a git repo into the workspace VM project subdirectory."""
    try:
        from pocketpaw_ee.cloud.daytona.store import (
            get_workspace_vm_config,
            get_workspace_vm_sandbox_id,
        )

        sandbox_id = await get_workspace_vm_sandbox_id(workspace_id)
        if not sandbox_id:
            return

        from pocketpaw_ee.cloud.daytona.client import get_daytona_client

        client = get_daytona_client()
        if client is None:
            return

        config = await get_workspace_vm_config(workspace_id)
        root = config.get("root_dir", "/workspace")
        vm_path = f"{root}/{project_name}"

        # First delete the empty dir created by _ensure_vm_project_dir
        try:
            await client.delete_file(sandbox_id, vm_path, recursive=True)
        except Exception:
            pass

        await client.git_clone(sandbox_id, repo_url, vm_path)
        logger.info("Cloned %s into VM at %s (sandbox=%s)", repo_url, vm_path, sandbox_id)
    except Exception as exc:
        logger.warning("Failed to clone into VM (non-fatal): %s", exc)


# ── Optional Daytona workspace provisioning (LEGACY) ───────────────────────


# ── Endpoints ────────────────────────────────────────────────────────────────


@router.post("/cloud/projects")
async def create_cloud_project(
    req: CreateCloudProjectRequest,
    scope: tuple[str, str] = Depends(resolve_project_scope),
) -> CreateCloudProjectResponse:
    """Create a new project folder in cloud storage.

    The folder is an empty key prefix at::

        projects/{workspace_id}/{user_id}/{project_name}/

    ``workspace_id`` comes from ``resolve_project_scope`` — the caller's own
    session, never a request header. ``user_id`` is the constant path segment
    described there.

    When ``provision_workspace`` is true and Daytona is configured, a
    sandbox VM is provisioned for the project and files are synced from
    S3 into it automatically.

    Returns 409 if a project with the same name already exists.
    """
    workspace_id, user_id = scope
    name = req.project_name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="project_name must not be empty")
    if "/" in name or "\\" in name:
        raise HTTPException(status_code=400, detail="project_name must not contain slashes")
    if len(name) > 128:
        raise HTTPException(status_code=400, detail="project_name too long (max 128 chars)")

    project_key = f"projects/{workspace_id}/{user_id}/{name}/"

    # Idempotency check — skip creation if the marker already exists.
    try:
        if await _ADAPTER.exists(project_key):
            raise HTTPException(
                status_code=409,
                detail=f"Project '{name}' already exists in this workspace",
            )
    except HTTPException:
        raise
    except Exception:
        pass

    try:
        await _ADAPTER.put(project_key, _empty_stream(), "application/x-directory")
    except Exception as exc:
        logger.exception("Failed to create cloud project folder")
        raise HTTPException(status_code=500, detail=f"Failed to create project: {exc}") from exc

    logger.info(
        "Created cloud project folder: key=%s workspace=%s user=%s",
        project_key,
        workspace_id,
        user_id,
    )

    filesystem_path = await _project_filesystem_path(workspace_id, user_id, name)

    # Create project subdirectory in workspace VM (if available).
    vm_project_path = await _ensure_vm_project_dir(workspace_id, name)

    return CreateCloudProjectResponse(
        ok=True,
        project_name=name,
        path=project_key,
        local_path=filesystem_path,
        workspace_id=workspace_id,
        user_id=user_id,
        vm_project_path=vm_project_path,
    )


@router.post("/cloud/projects/clone")
async def clone_git_repo(
    req: CloneGitRepoRequest,
    scope: tuple[str, str] = Depends(resolve_project_scope),
) -> CreateCloudProjectResponse:
    """Clone a git repository into a new cloud project.

    The repo is shallow-cloned (``--depth=1``) into a temporary directory,
    then every file is uploaded to the cloud project's storage prefix.
    The ``.git`` directory is excluded from the upload.

    The project name is derived from the repository URL
    (e.g. ``https://github.com/user/repo.git`` → ``user-repo``).
    Returns 409 if a project with the same derived name already exists.
    """
    workspace_id, user_id = scope
    url = req.repo_url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="repo_url must not be empty")

    project_name = _extract_project_name(url)

    project_key = f"projects/{workspace_id}/{user_id}/{project_name}/"

    # Idempotency check — reject if a project with this derived name exists.
    try:
        if await _ADAPTER.exists(project_key):
            raise HTTPException(
                status_code=409,
                detail="A project for this repository already exists",
            )
    except HTTPException:
        raise
    except Exception:
        pass

    # Create the project folder marker.
    try:
        await _ADAPTER.put(project_key, _empty_stream(), "application/x-directory")
    except Exception as exc:
        logger.exception("Failed to create cloud project folder for clone")
        raise HTTPException(status_code=500, detail=f"Failed to create project: {exc}") from exc

    # Shallow-clone into a temporary directory, then upload the tree.
    try:
        with tempfile.TemporaryDirectory(prefix="paw-clone-") as tmpdir:
            proc = await asyncio.create_subprocess_exec(
                "git",
                "clone",
                "--depth=1",
                url,
                tmpdir,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)
            if proc.returncode != 0:
                err = stderr.decode(errors="replace").strip()
                # Clean up the project marker so a retry is possible.
                await _ADAPTER.delete(project_key)
                logger.warning("Git clone failed: url=%s  err=%s", url, err)
                raise HTTPException(
                    status_code=502,
                    detail=f"Git clone failed: {err}",
                )

            await _upload_directory(tmpdir, project_key, include_git=req.include_git)
    except TimeoutError:
        await _ADAPTER.delete(project_key)
        raise HTTPException(status_code=504, detail="Git clone timed out (120s)")
    except HTTPException:
        raise
    except Exception as exc:
        # Best-effort cleanup on unexpected errors.
        try:
            await _ADAPTER.delete(project_key)
        except Exception:
            pass
        logger.exception("Unexpected error during git clone")
        raise HTTPException(status_code=500, detail=f"Clone failed: {exc}") from exc

    logger.info(
        "Cloned repo into cloud project: url=%s  key=%s  workspace=%s  user=%s",
        url,
        project_key,
        workspace_id,
        user_id,
    )

    filesystem_path = await _project_filesystem_path(workspace_id, user_id, project_name)

    # Create project subdirectory + clone into workspace VM (if available).
    vm_project_path = await _ensure_vm_project_dir(workspace_id, project_name)
    if vm_project_path:
        import asyncio as _asyncio

        _asyncio.create_task(_clone_into_vm(workspace_id, project_name, url))

    return CreateCloudProjectResponse(
        ok=True,
        project_name=project_name,
        path=project_key,
        local_path=filesystem_path,
        workspace_id=workspace_id,
        user_id=user_id,
        vm_project_path=vm_project_path,
    )


@router.get("/cloud/projects")
async def list_cloud_projects(
    scope: tuple[str, str] = Depends(resolve_project_scope),
) -> list[dict]:
    """List all cloud projects for the current workspace + user.

    Returns basic metadata (name, path) for each project folder found
    under ``projects/{workspace_id}/{user_id}/``.

    This is a best-effort listing — the adapter must support listing
    keys with a prefix. S3 adapters do; the local adapter implements
    ``local_path()`` and we fall back to filesystem ``iterdir``.
    """
    workspace_id, user_id = scope
    prefix = f"projects/{workspace_id}/{user_id}/"

    projects: list[dict] = []

    try:
        names = await _ADAPTER.list_prefix(prefix)
    except Exception:
        return projects

    for name in names:
        filesystem_path = await _project_filesystem_path(workspace_id, user_id, name)
        projects.append(
            {
                "project_name": name,
                "path": f"{prefix}{name}/",
                "local_path": filesystem_path,
            }
        )
    return projects


# ── Cloud project file operations ────────────────────────────────────────────
# These endpoints proxy file reads/writes/listing through the StorageAdapter so
# that cloud project files work regardless of the storage backend (local disk,
# S3, MinIO, R2, etc.). The frontend routes to these when the workspace is
# scoped to a cloud project.
#
# Each endpoint:
#   1. Resolves workspace_id + user_id from the request
#   2. Validates the named project exists
#   3. Translates the relative file path to an adapter key
#   4. Delegates to the StorageAdapter

_MAX_VIEWABLE_BYTES = 50 * 1024 * 1024  # 50 MB


def _adapter_key(project_key: str, relative_path: str) -> str:
    """Build the full adapter key for a file within a project.

    ``relative_path`` may be empty (root), ``"."`` (root), a filename, or
    a ``/``-delimited subpath. Leading slashes are stripped.
    """
    clean = relative_path.strip("/")
    if not clean or clean == ".":
        return project_key
    return f"{project_key}{clean}"


@router.get("/cloud/projects/{project_name}/files/browse")
async def browse_cloud_project_files(
    project_name: str,
    path: str = Query("", description="Relative path within the project"),
    scope: tuple[str, str] = Depends(resolve_project_scope),
) -> BrowseResponse:
    """List the contents of a directory within a cloud project.

    ``path`` is relative to the project root. Empty string or ``"."``
    lists the project root.
    """
    workspace_id, user_id = scope
    project_key = await _require_project(workspace_id, user_id, project_name)
    key = _adapter_key(project_key, path)

    try:
        items = await _ADAPTER.browse(key)
    except Exception as exc:
        logger.warning("cloud browse failed: key=%s  err=%s", key, exc)
        return BrowseResponse(path=path, error="Could not list directory")

    files = [
        FileEntry(
            name=item.name,
            isDir=item.is_dir,
            size=str(item.size) if not item.is_dir and item.size > 0 else "",
        )
        for item in items
    ]
    return BrowseResponse(path=path, files=files)


@router.get("/cloud/projects/{project_name}/files/content")
async def read_cloud_project_file(
    project_name: str,
    path: str = Query(..., description="Relative file path within the project"),
    scope: tuple[str, str] = Depends(resolve_project_scope),
):
    """Read a file from a cloud project and return its raw content.

    The path is relative to the project root. The editor reads this with
    ``fetch``; opened by URL, anything outside ``INLINE_MIMES`` is a download
    (``download_headers``), so project HTML or SVG never renders on this origin.
    """
    workspace_id, user_id = scope
    project_key = await _require_project(workspace_id, user_id, project_name)

    if not path or path.strip("/") == "":
        raise HTTPException(status_code=400, detail="Cannot read a directory")

    key = _adapter_key(project_key, path)

    # Stream the content through the adapter.
    try:
        chunks: list[bytes] = []
        async for chunk in _ADAPTER.open(key):
            chunks.append(chunk)
    except Exception as exc:
        from pocketpaw.uploads.errors import NotFound as AdapterNotFound

        if isinstance(exc, AdapterNotFound):
            raise HTTPException(status_code=404, detail="File not found") from exc
        logger.warning("cloud read failed: key=%s  err=%s", key, exc)
        raise HTTPException(status_code=500, detail="Could not read file") from exc

    body = b"".join(chunks)
    if len(body) > _MAX_VIEWABLE_BYTES:
        raise HTTPException(status_code=413, detail="File too large to view (max 50 MB)")

    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return Response(content=body, media_type=mime, headers=download_headers(mime, Path(path).name))


@router.post("/cloud/projects/{project_name}/files/write")
async def write_cloud_project_file(
    project_name: str,
    req: WriteFileRequest,
    scope: tuple[str, str] = Depends(resolve_project_scope),
) -> FileActionResponse:
    """Create or overwrite a file within a cloud project.

    The body ``path`` is relative to the project root. Parent directories
    are created automatically.
    """
    workspace_id, user_id = scope
    project_key = await _require_project(workspace_id, user_id, project_name)

    relative = req.path.strip("/")
    if not relative:
        raise HTTPException(status_code=400, detail="path must not be empty")

    key = _adapter_key(project_key, relative)

    try:
        content_bytes = req.content.encode("utf-8")

        async def _single_chunk() -> AsyncIterator[bytes]:
            yield content_bytes

        await _ADAPTER.put(key, _single_chunk(), "text/plain")
    except Exception as exc:
        logger.warning("cloud write failed: key=%s  err=%s", key, exc)
        raise HTTPException(status_code=500, detail=f"Write failed: {exc}") from exc

    return FileActionResponse(ok=True, path=relative)


@router.post("/cloud/projects/{project_name}/files/create")
async def create_cloud_project_file(
    project_name: str,
    req: CreateFileRequest,
    scope: tuple[str, str] = Depends(resolve_project_scope),
) -> FileActionResponse:
    """Create a new file within a cloud project.

    Returns 409 if the file already exists.
    """
    workspace_id, user_id = scope
    project_key = await _require_project(workspace_id, user_id, project_name)

    relative = req.path.strip("/")
    if not relative:
        raise HTTPException(status_code=400, detail="path must not be empty")

    key = _adapter_key(project_key, relative)

    # Check for existing file.
    try:
        if await _ADAPTER.exists(key):
            raise HTTPException(
                status_code=409,
                detail=f"File already exists: {relative}",
            )
    except HTTPException:
        raise
    except Exception:
        pass

    try:
        content_bytes = req.content.encode("utf-8")

        async def _file_chunk() -> AsyncIterator[bytes]:
            yield content_bytes

        await _ADAPTER.put(key, _file_chunk(), "text/plain")
    except Exception as exc:
        logger.warning("cloud create failed: key=%s  err=%s", key, exc)
        raise HTTPException(status_code=500, detail=f"Create failed: {exc}") from exc

    return FileActionResponse(ok=True, path=relative)


@router.post("/cloud/projects/{project_name}/files/mkdir")
async def mkdir_cloud_project(
    project_name: str,
    req: MkdirRequest,
    scope: tuple[str, str] = Depends(resolve_project_scope),
) -> FileActionResponse:
    """Create a directory within a cloud project.

    The directory is a zero-byte marker object at the corresponding key
    prefix. Returns 409 if the directory already exists.
    """
    workspace_id, user_id = scope
    project_key = await _require_project(workspace_id, user_id, project_name)

    relative = req.path.strip("/")
    if not relative:
        raise HTTPException(status_code=400, detail="path must not be empty")

    key = _adapter_key(project_key, relative) + "/"

    try:
        if await _ADAPTER.exists(key):
            raise HTTPException(
                status_code=409,
                detail=f"Directory already exists: {relative}",
            )
    except HTTPException:
        raise
    except Exception:
        pass

    try:
        await _ADAPTER.put(key, _empty_stream(), "application/x-directory")
    except Exception as exc:
        logger.warning("cloud mkdir failed: key=%s  err=%s", key, exc)
        raise HTTPException(status_code=500, detail=f"Mkdir failed: {exc}") from exc

    return FileActionResponse(ok=True, path=relative)


@router.patch("/cloud/projects/{project_name}/files/rename")
async def rename_cloud_project_item(
    project_name: str,
    req: RenameRequest,
    scope: tuple[str, str] = Depends(resolve_project_scope),
) -> FileActionResponse:
    """Rename or move a file/directory within a cloud project.

    Both ``path`` and ``new_path`` are relative to the project root.
    """
    workspace_id, user_id = scope
    project_key = await _require_project(workspace_id, user_id, project_name)

    old_relative = req.path.strip("/")
    new_relative = req.new_path.strip("/")
    if not old_relative:
        raise HTTPException(status_code=400, detail="path must not be empty")
    if not new_relative:
        raise HTTPException(status_code=400, detail="new_path must not be empty")

    old_key = _adapter_key(project_key, old_relative)
    new_key = _adapter_key(project_key, new_relative)

    try:
        await _ADAPTER.rename_key(old_key, new_key)
    except NotImplementedError:
        raise HTTPException(status_code=501, detail="Rename not supported by storage backend")
    except Exception as exc:
        logger.warning("cloud rename failed: old=%s new=%s  err=%s", old_key, new_key, exc)
        raise HTTPException(status_code=500, detail=f"Rename failed: {exc}") from exc

    return FileActionResponse(ok=True, path=new_relative)


@router.delete("/cloud/projects/{project_name}/files/delete")
async def delete_cloud_project_item(
    project_name: str,
    path: str = Query(..., description="Relative path to delete"),
    scope: tuple[str, str] = Depends(resolve_project_scope),
) -> FileActionResponse:
    """Delete a file or empty directory within a cloud project."""
    workspace_id, user_id = scope
    project_key = await _require_project(workspace_id, user_id, project_name)

    relative = path.strip("/")
    if not relative:
        raise HTTPException(status_code=400, detail="path must not be empty")

    key = _adapter_key(project_key, relative)

    try:
        await _ADAPTER.delete(key)
    except Exception as exc:
        logger.warning("cloud delete failed: key=%s  err=%s", key, exc)
        raise HTTPException(status_code=500, detail=f"Delete failed: {exc}") from exc

    return FileActionResponse(ok=True)
