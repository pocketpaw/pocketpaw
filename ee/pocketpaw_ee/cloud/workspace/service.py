"""Workspace domain — business logic service.

Paw Partners writes live here too: ``platform_set_partner_profile`` and two
``$set`` helpers only ``partners.service`` calls — ``set_partner_tier``
(compare-and-set of the volume tier plus review stamp) and
``set_partner_public_profile``.

Sole owner of writes to the ``Workspace`` and ``Invite`` Beanie documents.
Module-level ``async def`` API. Members are embedded ``WorkspaceMembership``
rows on User, so workspace-scoped User queries live here too.

Surface: workspace CRUD (``ensure_personal_workspace`` is the public MCP consent's
first-visit door and goes through ``create``; ``create`` also rejects reserved slugs via
``slug_reason``, which backs the live slug-available check), members, invites,
retention, branding, the instinct approval level, plan/seat/override helpers,
and the id lists the realtime audience resolver uses as function refs.
``get_settings`` / ``patch_settings`` expose the settings block alone, for a
feature that owns one setting and gates its own route (growth's
``growth_mock_delivery``); the patch merges.

Invariants a reader must not break:
- ``create`` seeds the default agent inline and mints the LiteLLM tenant key in
  a background task (``llm_provisioning.schedule_ensure_tenant_key``). Both are
  best-effort; neither may fail or stall workspace creation. The owner's
  one-time early access grant (``credits.service.grant_early_access_best_effort``)
  is best-effort too: a failure is logged and the next sign-in retries it.
- Only an owner actor may grant the owner role or remove an owner
  (``owner_grant_requires_owner`` / ``owner_removal_requires_owner``). The
  guard lives here so every caller inherits it.
- Seat gates use ``_effective_seat_limit``: the resolved plan's ``max_seats`` is
  authoritative (Free = 0 blocks all invites); only an uncapped plan defers to
  ``doc.seats``. Always on, not gated on ``billing_enforced``.
  ``raise_seats_for_plan`` is upgrade-only.
- ``update`` merges settings via ``_merge_settings``; a partial patch never
  wipes sibling settings. Branding assets must be owned (403) and a drawable
  image (400; a downgraded SVG is not). The instinct
  approval level is written only by the owner-gated
  ``set_instinct_approval_level``, never through ``update``.
- ``accept_invite`` self-heals an accepted invite that lost its membership
  (``_heal_or_conflict``). ``remove_member`` cascades ``purge_member_data``.
- ``get_workspace_plan`` and ``get_workspace_overrides`` stay separate calls:
  ``resolve_entitlements`` tests mock the former on non-ObjectId ids.
- ``platform_*`` helpers take no membership check and are listed in
  test_platform_boundary.py's ``_CROSS_TENANT_HELPERS``.
- ``get_default_workspace_id`` skips soft-deleted workspaces.
- ``delete`` releases a partner's public slug (and unlists it) so the partial
  unique index on ``partner.slug`` never keeps a dead workspace's slug.
- ``get_delete_preview``'s ``room_count`` leaves out hidden meeting rooms.
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from beanie import PydanticObjectId
from pydantic import ValidationError as PydanticValidationError
from pymongo.errors import DuplicateKeyError

from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind
from pocketpaw_ee.cloud._core.errors import (
    BadRequest,
    ConflictError,
    Forbidden,
    NotFound,
    SeatLimitError,
    ValidationError,
    WorkspaceLimitError,
)
from pocketpaw_ee.cloud._core.realtime.bus import get_resolver
from pocketpaw_ee.cloud._core.realtime.emit import emit
from pocketpaw_ee.cloud._core.realtime.events import (
    WorkspaceDeleted,
    WorkspaceInviteAccepted,
    WorkspaceInviteCreated,
    WorkspaceInviteRevoked,
    WorkspaceMemberAdded,
    WorkspaceMemberRemoved,
    WorkspaceMemberRole,
    WorkspaceUpdated,
)
from pocketpaw_ee.cloud.audit import service as audit_service
from pocketpaw_ee.cloud.auth import api_keys as _api_keys_service
from pocketpaw_ee.cloud.auth import sessions as _sessions_service
from pocketpaw_ee.cloud.models.agent import Agent as _AgentDoc
from pocketpaw_ee.cloud.models.group import Group as _GroupDoc
from pocketpaw_ee.cloud.models.invite import Invite as _InviteDoc
from pocketpaw_ee.cloud.models.invite import InviteContext as _InviteContextDoc
from pocketpaw_ee.cloud.models.invite import hash_token
from pocketpaw_ee.cloud.models.notification import NotificationSource
from pocketpaw_ee.cloud.models.user import User as _UserDoc
from pocketpaw_ee.cloud.models.user import WorkspaceMembership as _Membership
from pocketpaw_ee.cloud.models.workspace import Branding as _BrandingDoc
from pocketpaw_ee.cloud.models.workspace import (
    PartnerProfile,
    WorkspaceOverrides,
    WorkspaceSettings,
)
from pocketpaw_ee.cloud.models.workspace import Workspace as _WorkspaceDoc
from pocketpaw_ee.cloud.notifications import service as notifications_service
from pocketpaw_ee.cloud.people import service as people_service
from pocketpaw_ee.cloud.shared.events import event_bus
from pocketpaw_ee.cloud.uploads.models import FileUpload as _FileUploadDoc
from pocketpaw_ee.cloud.workspace.domain import (
    Branding,
    Invite,
    InviteContext,
    Workspace,
    WorkspaceMember,
)
from pocketpaw_ee.cloud.workspace.dto import (
    BrandingPatch,
    BulkInviteRequest,
    CreateInviteRequest,
    CreateWorkspaceRequest,
    InviteContextDTO,
    UpdateWorkspaceRequest,
)
from pocketpaw_ee.cloud.workspace.slug import SlugReason, static_slug_reason

if TYPE_CHECKING:
    from pocketpaw_ee.cloud.models.user import User


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Private mapping helpers
# ---------------------------------------------------------------------------


def _branding_doc_to_domain(b: _BrandingDoc | None) -> Branding | None:
    """Map the embedded persistence ``Branding`` to the domain value object.

    ``None`` (no custom branding) passes straight through — the frontend
    renders the Paw defaults."""
    if b is None:
        return None
    return Branding(
        logo_asset=b.logo_asset,
        favicon_asset=b.favicon_asset,
        display_name=b.display_name,
        tab_title=b.tab_title,
        accent_color=b.accent_color,
        show_paw_mark=b.show_paw_mark,
    )


def _workspace_to_domain(doc: _WorkspaceDoc, *, member_count: int = 0) -> Workspace:
    return Workspace(
        id=str(doc.id),
        name=doc.name,
        slug=doc.slug,
        owner=doc.owner,
        plan=doc.plan,
        seats=doc.seats,
        created_at=getattr(doc, "createdAt", None),  # type: ignore[arg-type]
        member_count=member_count,
        deleted_at=doc.deleted_at,
        branding=_branding_doc_to_domain(getattr(doc, "branding", None)),
    )


def _context_doc_to_domain(ctx: _InviteContextDoc | None) -> InviteContext | None:
    if ctx is None:
        return None
    return InviteContext(focus=ctx.focus, profile_pic=ctx.profile_pic)


def _invite_to_domain(doc: _InviteDoc, *, plaintext_token: str | None = None) -> Invite:
    return Invite(
        id=str(doc.id),
        workspace_id=doc.workspace,
        email=doc.email,
        role=doc.role,
        invited_by=doc.invited_by,
        token=plaintext_token,  # only populated on create; None on read
        group_id=doc.group,
        accepted=doc.accepted,
        revoked=doc.revoked,
        expired=doc.expired,
        expires_at=doc.expires_at,
        context=_context_doc_to_domain(doc.context),
    )


def legacy_ctx(user: User) -> RequestContext:
    """Build a RequestContext from a Beanie User doc — bridge for routers
    or tests that haven't migrated to ``Depends(request_context)``."""
    return RequestContext(
        user_id=str(user.id),
        workspace_id=user.active_workspace,
        request_id="legacy",
        scope=ScopeKind.NONE,
        started_at=datetime.now(UTC),
    )


async def _count_members(workspace_id: str) -> int:
    return await _UserDoc.find({"workspaces.workspace": workspace_id}).count()


async def _count_owners(workspace_id: str) -> int:
    """Count members whose role is ``owner`` in this workspace.

    Independent of the ``Workspace.owner`` singular field — once ownership
    transfers via update_member_role, that field can lag behind reality.
    Uses ``$elemMatch`` so a single ``find().count()`` does the work
    (aggregation cursors don't survive mongomock-motor in tests).
    """
    return await _UserDoc.find(
        {
            "workspaces": {
                "$elemMatch": {"workspace": workspace_id, "role": "owner"},
            }
        }
    ).count()


async def _count_members_bulk(workspace_ids: list[str]) -> dict[str, int]:
    """Aggregation: ``{workspace_id: member_count}`` in one round-trip."""
    if not workspace_ids:
        return {}
    pipeline: list[dict] = [
        {"$match": {"workspaces.workspace": {"$in": workspace_ids}}},
        {"$unwind": "$workspaces"},
        {"$match": {"workspaces.workspace": {"$in": workspace_ids}}},
        {"$group": {"_id": "$workspaces.workspace", "count": {"$sum": 1}}},
    ]
    results = await _UserDoc.aggregate(pipeline).to_list()
    return {row["_id"]: row["count"] for row in results}


async def _fetch_workspace(workspace_id: str) -> _WorkspaceDoc | None:
    """Fetch a workspace doc, treating soft-deleted as missing."""
    try:
        doc = await _WorkspaceDoc.get(PydanticObjectId(workspace_id))
    except Exception:
        return None
    if doc is None or doc.deleted_at is not None:
        return None
    return doc


async def _get_member_role(workspace_id: str, user_id: str) -> str | None:
    try:
        user = await _UserDoc.get(PydanticObjectId(user_id))
    except Exception:
        return None
    if user is None:
        return None
    for m in user.workspaces:
        if m.workspace == workspace_id:
            return m.role
    return None


async def _add_member(
    workspace_id: str,
    user_id: str,
    *,
    role: str,
    set_active: bool = False,
) -> None:
    user = await _UserDoc.get(PydanticObjectId(user_id))
    if user is None:
        raise NotFound("user", user_id)
    if any(m.workspace == workspace_id for m in user.workspaces):
        return  # idempotent
    user.workspaces.append(
        _Membership(
            workspace=workspace_id,
            role=role,
            joined_at=datetime.now(UTC),
        )
    )
    if set_active:
        user.active_workspace = workspace_id
    await user.save()


async def _find_user_id_by_email(email: str) -> str | None:
    user = await _UserDoc.find_one(_UserDoc.email == email)
    return str(user.id) if user else None


# ---------------------------------------------------------------------------
# Workspace CRUD
# ---------------------------------------------------------------------------


async def slug_reason(slug: str) -> SlugReason | None:
    """Why ``slug`` can't be claimed, or ``None`` if it's free.

    Layers the DB uniqueness check on top of the static format + reserved
    gates (``slug.static_slug_reason``). The uniqueness query mirrors
    ``create``'s exactly — soft-deleted workspaces don't hold their slug —
    so the live availability answer can't disagree with what create() does.
    """
    static = static_slug_reason(slug)
    if static is not None:
        return static
    existing = await _WorkspaceDoc.find_one(
        _WorkspaceDoc.slug == slug,
        _WorkspaceDoc.deleted_at == None,  # noqa: E711
    )
    return "taken" if existing is not None else None


#: How many workspaces one account may OWN (feat/abuse-budgets, 2026-09-11).
#:
#: Not a plan feature and not priced — an abuse ceiling. Every per-workspace
#: bound in the product (the daily upload and turn budgets, the plan storage
#: cap, the guest limits) is keyed on the workspace, so an account that can
#: mint workspaces in a loop has no bound at all: each new one arrives with a
#: fresh empty counter. This is what makes those ceilings mean something.
#:
#: ``0`` means uncapped, matching the budget modules and for the same reason —
#: an env typo must not stop people creating a workspace. Owning is what counts:
#: being INVITED to many workspaces is normal collaboration and is governed by
#: the inviter's seat limit, not by this.
_ENV_MAX_OWNED = "POCKETPAW_MAX_OWNED_WORKSPACES"
_DEFAULT_MAX_OWNED = 10


def max_owned_workspaces() -> int:
    """Workspaces one account may own. ``0`` means uncapped."""
    raw = (os.environ.get(_ENV_MAX_OWNED) or "").strip()
    if not raw:
        return _DEFAULT_MAX_OWNED
    try:
        return max(0, int(raw))
    except ValueError:
        logger.warning("%s is not an integer (%r) — using the default", _ENV_MAX_OWNED, raw)
        return _DEFAULT_MAX_OWNED


async def create(ctx: RequestContext, body: CreateWorkspaceRequest) -> Workspace:
    # Abuse ceiling on owned workspaces, checked BEFORE the slug work so a
    # capped account never claims a slug it cannot use. Soft-deleted rows are
    # excluded where the model carries the field, so deleting a workspace frees
    # its slot.
    cap = max_owned_workspaces()
    if cap > 0:
        owned = await _WorkspaceDoc.find({"owner": ctx.user_id, "deleted_at": None}).count()
        if owned >= cap:
            raise WorkspaceLimitError(cap)

    # Format is already enforced by the DTO validator; this catches reserved
    # handles and the uniqueness race so create() agrees with the live
    # slug-available check the UI runs first.
    reason = await slug_reason(body.slug)
    if reason == "taken":
        raise ConflictError("workspace.slug_taken", f"Slug '{body.slug}' is already in use")
    if reason == "reserved":
        raise ConflictError("workspace.slug_reserved", f"Slug '{body.slug}' is reserved")

    doc = _WorkspaceDoc(name=body.name, slug=body.slug, owner=ctx.user_id)
    await doc.insert()

    await _add_member(str(doc.id), ctx.user_id, role="owner", set_active=True)

    # One-time early access credits. Idempotent per user, so only the first
    # owned workspace of a verified user receives them; guests and unverified
    # users get nothing here (the guest social upgrade grants instead).
    from pocketpaw_ee.cloud.credits import service as credits_service

    if PydanticObjectId.is_valid(ctx.user_id):
        owner = await _UserDoc.get(PydanticObjectId(ctx.user_id))
        if owner is not None:
            await credits_service.grant_early_access_best_effort(owner)

    # Seed the default "pocketpaw" agent so the new workspace has a DM target
    # immediately. Idempotent; non-fatal — the boot-time back-fill is the
    # safety net if this raises. Mirrors auth/core.py:seed_workspace().
    from pocketpaw_ee.cloud.agents import service as agents_service

    try:
        await agents_service.seed_default_agent(str(doc.id), ctx.user_id)
    except Exception as exc:
        logger.warning("Failed to seed default agent for workspace %s (non-fatal): %s", doc.id, exc)

    # Mint the per-tenant LiteLLM virtual key in a BACKGROUND task, off the
    # request path: a mint is one proxy round trip, up to the admin client's 30 s
    # timeout when the proxy is down. Best-effort — the task logs a failure and
    # never raises into this request. This is the only mint point and nothing
    # retries it; until a key exists, media/studio fall back to the master key.
    # Lazy import keeps the workspace service free of an llm_provisioning
    # dependency at module load.
    try:
        from pocketpaw_ee.cloud.llm_provisioning import service as llm_provisioning_service

        llm_provisioning_service.schedule_ensure_tenant_key(str(doc.id))
    except Exception as exc:  # noqa: BLE001 — provisioning is best-effort, never fatal
        logger.warning(
            "Failed to schedule LiteLLM tenant key mint for workspace %s (non-fatal): %s",
            doc.id,
            exc,
        )

    await emit(
        WorkspaceMemberAdded(
            data={"workspace_id": str(doc.id), "user_id": ctx.user_id, "role": "owner"}
        )
    )
    get_resolver().invalidate_workspace(str(doc.id))

    # Wave 2 Task 10: structured audit log. ip + user_agent threading is
    # deferred to Wave 3 (needs RequestContext changes).
    await audit_service.record(
        str(doc.id),
        ctx.user_id,
        "workspace.created",
        target_type="workspace",
        target_id=str(doc.id),
        metadata={"name": doc.name, "slug": doc.slug},
    )

    return _workspace_to_domain(doc, member_count=1)


async def get(ctx: RequestContext, workspace_id: str) -> Workspace:
    role = await _get_member_role(workspace_id, ctx.user_id)
    if role is None:
        raise NotFound("workspace", workspace_id)
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)
    count = await _count_members(workspace_id)
    return _workspace_to_domain(doc, member_count=count)


_BRANDING_IMAGE_MIMES = frozenset(
    {"image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml"}
)


async def _assert_asset_owned(workspace_id: str, file_id: str) -> None:
    """Reject a branding asset ref that doesn't belong to this workspace.

    Mirrors the chat-attachment ownership check (uploads' workspace-scoped
    lookup): the asset must exist as a non-deleted ``FileUpload`` whose
    ``workspace`` matches. A cross-workspace ref OR a non-existent id both
    fail the same way — neither is owned by this workspace. Raises ``Forbidden``
    so the route returns a 403, consistent with the rest of the workspace
    authorization surface. An owned asset that is not a drawable image (an SVG
    the upload validator downgraded, a PDF) is a 400.
    """
    owned = await _FileUploadDoc.find_one(
        {"file_id": file_id, "workspace": workspace_id, "deleted_at": None}
    )
    if owned is None:
        raise Forbidden(
            "workspace.branding_asset_not_owned",
            f"Asset '{file_id}' does not belong to this workspace",
        )
    if owned.mime not in _BRANDING_IMAGE_MIMES:
        # An SVG that failed the upload validator is stored as an opaque type;
        # say so here rather than saving a logo no browser will draw.
        raise BadRequest(
            "workspace.branding_asset_not_image",
            f"Asset '{file_id}' is not a usable image ({owned.mime}). Logos must be "
            "PNG, JPEG, GIF, WebP, or an SVG without scripts, event handlers, "
            "external links or embedded HTML.",
        )


async def _apply_branding_patch(
    doc: _WorkspaceDoc, workspace_id: str, patch: BrandingPatch
) -> None:
    """Validate + merge a branding patch onto the workspace doc.

    Asset refs (``logo_asset`` / ``favicon_asset``) are ownership-checked
    against this workspace before anything is written. The patch MERGES onto
    any existing branding so a partial patch (e.g. only ``display_name``)
    doesn't wipe previously set fields. ``accent_color`` format was already
    validated by ``BrandingPatch`` at the route boundary (422).
    """
    if patch.logo_asset is not None:
        await _assert_asset_owned(workspace_id, patch.logo_asset)
    if patch.favicon_asset is not None:
        await _assert_asset_owned(workspace_id, patch.favicon_asset)

    current = doc.branding or _BrandingDoc()
    merged = current.model_copy(update=patch.model_dump(exclude_unset=True))
    doc.branding = merged


async def update(
    ctx: RequestContext,
    workspace_id: str,
    body: UpdateWorkspaceRequest,
) -> Workspace:
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)
    if body.name is not None:
        doc.name = body.name
    if body.settings is not None:
        doc.settings = _merge_settings(doc.settings, body.settings)
    if body.branding is not None:
        await _apply_branding_patch(doc, workspace_id, body.branding)
    await doc.save()

    patched = body.model_dump(exclude_unset=True)
    await emit(WorkspaceUpdated(data={"workspace_id": workspace_id, **patched}))

    await audit_service.record(
        workspace_id,
        ctx.user_id,
        "workspace.updated",
        target_type="workspace",
        target_id=workspace_id,
        metadata={"patched": patched},
    )

    count = await _count_members(workspace_id)
    return _workspace_to_domain(doc, member_count=count)


def _merge_settings(current: WorkspaceSettings, patch: dict) -> WorkspaceSettings:
    """MERGE a partial settings dict onto the existing settings.

    The old code did ``WorkspaceSettings(**body.settings)`` — a destructive
    FULL-REPLACE that silently reset every field the caller didn't send (a
    ``{"retention_days": 30}`` patch wiped ``default_agent`` and
    ``allow_invites`` back to their defaults). Mirrors ``_apply_branding_patch``:
    dump the current settings, overlay only the keys the patch carries, and
    re-validate through the model (so ``retention_days`` bounds are enforced
    on this path too). A bad value raises ``ValidationError`` (422) rather than
    persisting junk.
    """
    merged = current.model_dump()
    merged.update(patch)
    try:
        return WorkspaceSettings(**merged)
    except PydanticValidationError as exc:
        raise ValidationError("workspace.invalid_settings", str(exc)) from exc


async def get_retention(ctx: RequestContext, workspace_id: str) -> int | None:
    """Read a workspace's data-retention policy (``retention_days``).

    ``None`` means "keep forever". Membership is enforced at the route layer;
    this is a plain read of the workspace document the service owns.
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)
    return doc.settings.retention_days


async def set_retention(
    ctx: RequestContext,
    workspace_id: str,
    retention_days: int | None,
) -> Workspace:
    """Set a workspace's data-retention policy without clobbering siblings.

    Writes ONLY ``settings.retention_days`` — the other settings fields are
    carried through the merge untouched. ``retention_days`` is re-validated
    through ``WorkspaceSettings`` (positive-or-null) so a direct service
    caller gets the same guarantee the route DTO enforces. ``None`` clears the
    policy (keep forever). Emits a workspace audit row so the compliance
    change is attributable.
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)

    old = doc.settings.retention_days
    doc.settings = _merge_settings(doc.settings, {"retention_days": retention_days})
    await doc.save()

    await audit_service.record(
        workspace_id,
        ctx.user_id,
        "workspace.retention_set",
        target_type="workspace",
        target_id=workspace_id,
        metadata={"old_retention_days": old, "new_retention_days": retention_days},
    )

    count = await _count_members(workspace_id)
    return _workspace_to_domain(doc, member_count=count)


async def get_settings(workspace_id: str) -> WorkspaceSettings:
    """Read a workspace's settings block. NotFound for a missing,
    soft-deleted or malformed id. Callers that own one setting (growth's
    mock-delivery toggle) read through here rather than the doc class."""
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)
    return doc.settings


async def patch_settings(ctx: RequestContext, workspace_id: str, patch: dict) -> WorkspaceSettings:
    """Merge a partial settings patch, preserving sibling fields.

    Same merge + re-validation as ``update`` (``_merge_settings``), without
    the rest of the workspace update surface, for a caller that owns one
    setting and gates its own route. Audited and emitted like ``update``.
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)
    doc.settings = _merge_settings(doc.settings, patch)
    await doc.save()

    await emit(WorkspaceUpdated(data={"workspace_id": workspace_id, "settings": patch}))
    await audit_service.record(
        workspace_id,
        ctx.user_id,
        "workspace.settings_updated",
        target_type="workspace",
        target_id=workspace_id,
        metadata={"patched": patch},
    )
    return doc.settings


async def enforce_retention(workspace_id: str) -> dict:
    """Purge records older than the workspace's ``retention_days`` policy.

    Idempotent / again-callable: it deletes everything older than
    ``now - retention_days`` for THIS workspace, so running it twice is safe
    and running it late just catches up. A ``None`` policy (keep forever) is a
    no-op. The audit-event store is the retention target — it is the durable,
    workspace-scoped compliance record store (the decision journal is a
    projection rebuilt from the immutable journal, so purging it would not
    stick; the soul journal itself is the event source-of-truth and is out of
    scope for a per-workspace age purge). Notifications + journal purge are
    tracked as a FOLLOW-UP.

    FOLLOW-UP (scheduler wiring): nothing calls this on a cadence yet. It is
    intentionally a pure, side-effect-scoped function so a periodic sweep can
    iterate workspaces with a non-null ``retention_days`` and call it — the
    natural home is a cloud background loop registered at ``mount_cloud`` /
    the temporal scheduler (``ee/pocketpaw_ee/cloud/temporal_sweeps``). Until
    that lands, an admin can trigger a purge by re-saving the retention policy
    and calling this from an ops shell.
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)

    retention_days = doc.settings.retention_days
    if retention_days is None:
        return {
            "workspace_id": workspace_id,
            "retention_days": None,
            "audit_deleted": 0,
            "skipped": "no_retention_policy",
        }

    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    audit_deleted = await audit_service.purge_workspace_audit(workspace_id, cutoff)

    logger.info(
        "retention: purged %d audit rows older than %s for workspace %s (retention_days=%d)",
        audit_deleted,
        cutoff.isoformat(),
        workspace_id,
        retention_days,
    )
    return {
        "workspace_id": workspace_id,
        "retention_days": retention_days,
        "cutoff": cutoff.isoformat(),
        "audit_deleted": audit_deleted,
    }


def _audit_approval_level_change(
    *, actor: str, workspace_id: str, old_level: str, new_level: str
) -> None:
    """Append-only audit of the layered-gate activation switch (security FIX 1).

    Setting a non-ASK ``instinct_approval_level`` turns ON auto-approval of
    agent WRITE actions for the workspace — the single most security-sensitive
    governance switch in the gate. Emitted at WARNING severity (a
    state-changing, potentially-dangerous op, mirroring ``action_executor.
    _audit_action_run``) carrying actor + workspace_id + old→new level so the
    flip is loud and attributable. Audit failure must never break the write, so
    the whole call is wrapped.
    """
    try:
        from pocketpaw.security.audit import AuditEvent, AuditSeverity, get_audit_logger

        get_audit_logger().log(
            AuditEvent.create(
                severity=AuditSeverity.WARNING,
                actor=actor,
                action="instinct.approval_level.set",
                target=workspace_id,
                status="changed" if old_level != new_level else "unchanged",
                category="instinct_activation",
                workspace_id=workspace_id,
                old_level=old_level,
                new_level=new_level,
            )
        )
    except Exception:  # noqa: BLE001 — audit must never break the activation write
        logger.warning("instinct approval-level audit-log write failed", exc_info=True)


async def set_instinct_approval_level(
    ctx: RequestContext,
    workspace_id: str,
    level: str,
) -> Workspace:
    """Set a workspace's layered-Instinct-gate triager activation level.

    The DEDICATED writer for the activation switch (security-review FIX 1).
    Kept off the general ``UpdateWorkspaceRequest``/PATCH path on purpose: a
    non-ASK level enables AUTO-APPROVAL of agent WRITE actions workspace-wide,
    so it gets its own OWNER-only route (``instinct.activate``) and its own
    loud WARNING audit trail, never folded into the routine workspace patch.

    ``level`` is validated against the canonical ``ApprovalLevel`` enum here
    (defense in depth — the DTO already constrains it at the route boundary).
    An out-of-enum value raises ``ValidationError`` (422) and NOTHING is
    written: the level must fail loudly, never be coerced to a fallback that
    silently parks a typo on the document (the gate would then read it and
    route ASK, masking the misconfiguration). The write goes through this
    service per the import-linter contract (Beanie writes only from
    ``service.py``). Emits a WARNING audit event carrying old→new level.
    """
    from pocketpaw_ee.cloud.pockets.instinct_triage import ApprovalLevel

    valid = {lvl.value for lvl in ApprovalLevel}
    if level not in valid:
        raise ValidationError(
            "workspace.invalid_approval_level",
            f"approval level {level!r} must be one of {sorted(valid)}",
        )

    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)

    old_level = doc.instinct_approval_level or "ASK"
    doc.instinct_approval_level = level
    await doc.save()

    _audit_approval_level_change(
        actor=ctx.user_id,
        workspace_id=workspace_id,
        old_level=old_level,
        new_level=level,
    )

    await audit_service.record(
        workspace_id,
        ctx.user_id,
        "workspace.instinct_approval_level_set",
        target_type="workspace",
        target_id=workspace_id,
        metadata={"old_level": old_level, "new_level": level},
    )

    count = await _count_members(workspace_id)
    return _workspace_to_domain(doc, member_count=count)


async def delete(ctx: RequestContext, workspace_id: str) -> None:
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)

    doc.deleted_at = datetime.now(UTC)
    if doc.partner is not None and doc.partner.slug is not None:
        # The partial unique index on partner.slug ignores deleted_at, so a
        # soft-deleted partner would hold its public slug forever: the service
        # pre-check says free, the write raises, 409 every time. Release it.
        doc.partner.slug = None
        doc.partner.public = False
    await doc.save()

    # Cascade: strip workspace from every member's User.workspaces
    members = await _UserDoc.find({"workspaces.workspace": workspace_id}).to_list()
    for member in members:
        before = len(member.workspaces)
        member.workspaces = [m for m in member.workspaces if m.workspace != workspace_id]
        if len(member.workspaces) != before:
            if member.active_workspace == workspace_id:
                member.active_workspace = (
                    member.workspaces[0].workspace if member.workspaces else None
                )
            await member.save()

    await emit(WorkspaceDeleted(data={"workspace_id": workspace_id}))
    get_resolver().invalidate_workspace(workspace_id)

    await audit_service.record(
        workspace_id,
        ctx.user_id,
        "workspace.deleted",
        target_type="workspace",
        target_id=workspace_id,
    )


async def get_delete_preview(workspace_id: str) -> dict:
    """Return counts + total bytes for the cascade ``delete()`` would perform.

    Mirrors the resources the workspace ``delete`` path (and its eventual
    cascades) reaches: members, chat groups, agents, file uploads, and
    pending invites. Used by the UI to show a blast-radius summary before
    the type-name-to-confirm step. Owner-only at the route layer.

    Uses ``find().count()`` rather than ``aggregate()`` because aggregation
    cursors don't survive mongomock-motor in tests (see
    reference_mongomock_quirks memory).
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)

    member_count = await _count_members(workspace_id)
    # Meeting rooms are hidden behind their meetings; not counted as rooms.
    room_count = await _GroupDoc.find(
        {"workspace": workspace_id, "type": {"$ne": "meeting"}}
    ).count()
    agent_count = await _AgentDoc.find({"workspace": workspace_id}).count()
    file_count = await _FileUploadDoc.find({"workspace": workspace_id, "deleted_at": None}).count()
    invite_count = await _InviteDoc.find(
        {"workspace": workspace_id, "accepted": False, "revoked": False}
    ).count()

    # Python-side reduction over the file rows; aggregate($sum) would be
    # cheaper but mongomock-motor doesn't honour it reliably.
    file_rows = await _FileUploadDoc.find({"workspace": workspace_id, "deleted_at": None}).to_list()
    total_bytes = sum(int(getattr(r, "size", 0) or 0) for r in file_rows)

    return {
        "member_count": member_count,
        "room_count": room_count,
        "agent_count": agent_count,
        "file_count": file_count,
        "invite_count": invite_count,
        "total_bytes": total_bytes,
    }


async def member_workspaces(user_id: str) -> list[tuple[str, str]]:
    """``(id, name)`` of the live workspaces an ACTIVE user belongs to; [] otherwise.
    A database error raises: the consent must not read it as "no workspaces"."""
    if not PydanticObjectId.is_valid(user_id):
        return []
    user = await _UserDoc.get(PydanticObjectId(user_id))
    if user is None or not user.is_active or not user.workspaces:
        return []
    ids = [
        PydanticObjectId(m.workspace)
        for m in user.workspaces
        if PydanticObjectId.is_valid(m.workspace)
    ]
    docs = await _WorkspaceDoc.find({"_id": {"$in": ids}, "deleted_at": None}).to_list()
    return [(str(d.id), d.name) for d in docs]


async def ensure_personal_workspace(user_id: str) -> str:
    """The id of a workspace ``user_id`` owns, creating a personal one through
    ``create`` (owned-workspace cap, Free plan default, early access grant) when
    there is none. A second call creates and grants nothing."""
    # ponytail: two concurrent first visits can each create one; the owned cap
    # still bounds it. A unique "personal" marker would close it if it matters.
    owned = await _WorkspaceDoc.find_one({"owner": user_id, "deleted_at": None})
    if owned is not None:
        return str(owned.id)
    ctx = RequestContext(
        user_id=user_id,
        workspace_id=None,
        request_id="personal-workspace",
        scope=ScopeKind.NONE,
        started_at=datetime.now(UTC),
    )
    body = CreateWorkspaceRequest(name="Personal", slug=f"personal-{secrets.token_hex(4)}")
    return (await create(ctx, body)).id


async def list_for_user(ctx: RequestContext) -> list[Workspace]:
    """List the user's non-deleted workspaces with member counts.

    Member counts loaded via a single aggregation rather than N count()
    round-trips (legacy O(N) was visible in user-with-many-workspaces).
    """
    try:
        user = await _UserDoc.get(PydanticObjectId(ctx.user_id))
    except Exception:
        return []
    if user is None or not user.workspaces:
        return []
    ws_ids = [m.workspace for m in user.workspaces]
    docs = await _WorkspaceDoc.find(
        {
            "_id": {"$in": [PydanticObjectId(wid) for wid in ws_ids]},
            "deleted_at": None,
        }
    ).to_list()

    counts = await _count_members_bulk(ws_ids)
    return [_workspace_to_domain(doc, member_count=counts.get(str(doc.id), 0)) for doc in docs]


# ---------------------------------------------------------------------------
# Members
# ---------------------------------------------------------------------------


async def list_members(ctx: RequestContext, workspace_id: str) -> list[WorkspaceMember]:
    role = await _get_member_role(workspace_id, ctx.user_id)
    if role is None:
        raise NotFound("workspace", workspace_id)

    members = await _UserDoc.find({"workspaces.workspace": workspace_id}).to_list()
    out: list[WorkspaceMember] = []
    for member in members:
        membership = next((m for m in member.workspaces if m.workspace == workspace_id), None)
        if membership is None:
            continue
        out.append(
            WorkspaceMember(
                user_id=str(member.id),
                email=member.email,
                name=member.full_name,
                avatar=member.avatar,
                role=membership.role,
                joined_at=membership.joined_at,
            )
        )
    return out


async def update_member_role(
    workspace_id: str,
    target_user_id: str,
    role: str,
    actor_user_id: str,
) -> None:
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)
    # FINDING A — privilege-escalation guard. Granting the ``owner`` role is
    # OWNER-only: the caller's RBAC action (workspace.member.role_change) is gated
    # at ADMIN, so without this an ADMIN could promote any member — themselves
    # included — to owner and it would land on approval. Mirror how an invite can
    # never mint an owner: only a sitting owner may create another. The check is
    # in the service so every path (admin tool, executor, route) inherits it.
    if role == "owner":
        actor_role = await _get_member_role(workspace_id, actor_user_id)
        if actor_role != "owner":
            raise Forbidden(
                "workspace.owner_grant_requires_owner",
                "Only an owner can grant the owner role.",
            )
    if doc.owner == target_user_id and role != "owner":
        raise Forbidden(
            "workspace.cannot_demote_owner",
            "Cannot demote the workspace owner",
        )
    # Independent last-owner guard: even if target is not doc.owner, if
    # they hold an owner ROLE and they're the only owner, blocking the
    # demotion keeps the workspace governable.
    if role != "owner":
        target_role = await _get_member_role(workspace_id, target_user_id)
        if target_role == "owner":
            owner_count = await _count_owners(workspace_id)
            if owner_count <= 1:
                raise Forbidden(
                    "workspace.last_owner",
                    "Cannot demote the last owner. Promote another member to owner first.",
                )
    user = await _UserDoc.get(PydanticObjectId(target_user_id))
    if user is None:
        raise NotFound("member", target_user_id)
    updated = False
    from_role: str | None = None
    for m in user.workspaces:
        if m.workspace == workspace_id:
            from_role = m.role
            m.role = role
            updated = True
            break
    if not updated:
        raise NotFound("member", target_user_id)
    await user.save()

    await emit(
        WorkspaceMemberRole(
            data={
                "workspace_id": workspace_id,
                "user_id": target_user_id,
                "role": role,
            }
        )
    )
    get_resolver().invalidate_workspace(workspace_id)

    await audit_service.record(
        workspace_id,
        actor_user_id,
        "workspace.member_role_changed",
        target_type="user",
        target_id=target_user_id,
        metadata={"from_role": from_role, "to_role": role},
    )


async def _revoke_invites_by_inviter(workspace_id: str, user_id: str) -> int:
    """Revoke pending invites issued by ``user_id`` for ``workspace_id``.

    Sets ``revoked=True`` + ``revoked_reason='inviter_removed'`` on every
    matching row. Returns the count of newly revoked invites.
    """
    rows = await _InviteDoc.find(
        {
            "workspace": workspace_id,
            "invited_by": user_id,
            "accepted": False,
            "revoked": False,
        }
    ).to_list()
    count = 0
    for invite in rows:
        invite.revoked = True
        invite.revoked_reason = "inviter_removed"
        await invite.save()
        count += 1
    return count


async def remove_member(
    workspace_id: str,
    target_user_id: str,
    actor_user_id: str,
) -> None:
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)
    if doc.owner == target_user_id:
        raise Forbidden("workspace.cannot_remove_owner", "Cannot remove the workspace owner")

    # Role-based last-owner guard (independent of doc.owner field).
    target_role = await _get_member_role(workspace_id, target_user_id)
    if target_role == "owner":
        # FINDING A — evicting an owner is OWNER-only. Same escalation class as
        # granting owner: an ADMIN (gated at workspace.member.role_change) must
        # not be able to remove a sitting owner. Checked before the last-owner
        # guard so an ADMIN gets the actor-role denial regardless of owner count.
        actor_role = await _get_member_role(workspace_id, actor_user_id)
        if actor_role != "owner":
            raise Forbidden(
                "workspace.owner_removal_requires_owner",
                "Only an owner can remove an owner.",
            )
        owner_count = await _count_owners(workspace_id)
        if owner_count <= 1:
            raise Forbidden(
                "workspace.last_owner",
                "Cannot remove the last owner. Promote another member to owner first.",
            )

    user = await _UserDoc.get(PydanticObjectId(target_user_id))
    if user is None:
        raise NotFound("member", target_user_id)
    before = len(user.workspaces)
    user.workspaces = [m for m in user.workspaces if m.workspace != workspace_id]
    if len(user.workspaces) == before:
        raise NotFound("member", target_user_id)
    if user.active_workspace == workspace_id:
        user.active_workspace = None
    await user.save()

    # Why: cascade revocations are best-effort — one failed step (e.g. Redis
    # blip on session revocation) shouldn't undo the membership flip or block
    # the other cascades. Each step logs + continues; the audit row captures
    # whatever counts we did manage.
    api_keys_revoked = 0
    try:
        api_keys_revoked = await _api_keys_service.revoke_keys_for_user_in_workspace(
            target_user_id, workspace_id
        )
    except Exception:
        logger.warning(
            "remove_member: api-key cascade failed for user=%s ws=%s",
            target_user_id,
            workspace_id,
            exc_info=True,
        )

    sessions_revoked = 0
    try:
        sessions_revoked = await _sessions_service.revoke_all_sessions_for_user(target_user_id)
    except Exception:
        logger.warning(
            "remove_member: session cascade failed for user=%s",
            target_user_id,
            exc_info=True,
        )

    invites_revoked = 0
    try:
        invites_revoked = await _revoke_invites_by_inviter(workspace_id, target_user_id)
    except Exception:
        logger.warning(
            "remove_member: invite cascade failed for user=%s ws=%s",
            target_user_id,
            workspace_id,
            exc_info=True,
        )

    # Phase B per-user data purge — an offboarded member's PERSONAL Gmail/
    # calendar (ingested into their private ``user:{id}`` KB scope), their
    # per-user OAuth tokens, connector rows, and ingest-state must be deleted:
    # it's their personal data; leaving the workspace must purge it. Lazy
    # import keeps the workspace service free of a member_ingest dependency at
    # module load. Best-effort like the cascades above — purge_member_data is
    # itself idempotent and isolates per-store failures, so a worst case here
    # is one logged warning, never a blocked offboard.
    member_data_purged: dict | None = None
    try:
        from pocketpaw_ee.cloud.member_ingest.purge import purge_member_data

        member_data_purged = await purge_member_data(workspace_id, target_user_id)
    except Exception:
        logger.warning(
            "remove_member: member-data purge failed for user=%s ws=%s",
            target_user_id,
            workspace_id,
            exc_info=True,
        )

    await event_bus.emit(
        "member.removed",
        {
            "workspace_id": workspace_id,
            "user_id": target_user_id,
            "removed_by": actor_user_id,
        },
    )
    await emit(
        WorkspaceMemberRemoved(data={"workspace_id": workspace_id, "user_id": target_user_id})
    )

    try:
        resolver = get_resolver()
        resolver.invalidate_workspace(workspace_id)
        # Drop the user's peer cache so they stop receiving presence pings from
        # this workspace's members on their next event tick.
        invalidate_peers = getattr(resolver, "invalidate_user_peers", None)
        if callable(invalidate_peers):
            invalidate_peers(target_user_id)
    except Exception:
        logger.warning("remove_member: realtime invalidation failed", exc_info=True)

    await audit_service.record(
        workspace_id,
        actor_user_id,
        "workspace.member_removed",
        target_type="user",
        target_id=target_user_id,
        metadata={
            "cascade": {
                "api_keys_revoked": api_keys_revoked,
                "sessions_revoked": sessions_revoked,
                "invites_revoked": invites_revoked,
                # Phase B: what the per-user data purge removed (None if the
                # purge step itself raised — the warning above has the detail).
                "member_data_purged": member_data_purged,
            },
        },
    )


# ---------------------------------------------------------------------------
# Invites
# ---------------------------------------------------------------------------


async def list_invites(workspace_id: str) -> list[Invite]:
    docs = await _InviteDoc.find(
        {"workspace": workspace_id, "accepted": False, "revoked": False}
    ).to_list()
    return [_invite_to_domain(d) for d in docs if not d.expired]


async def _mint_invite_for_email(
    ctx: RequestContext,
    workspace_id: str,
    email: str,
    role: str,
    group_id: str | None,
    context: InviteContextDTO | None = None,
) -> Invite:
    """Pre-clean expired/stale rows, reject duplicate pending, insert the
    hashed invite. Shared between ``create_invite`` (single) and
    ``bulk_create_invites`` (batch) so token hashing + pre-cleanup stay
    in lockstep. Does NOT emit or notify — the caller handles side-effects.

    ``context`` is the optional admin onboarding payload (pp#1365); persisted
    verbatim on the invite document and None when omitted.
    """
    # Mongo TTL is the long-term GC; this pre-cleanup makes the
    # collision check below honest about what's "still pending."
    await _InviteDoc.find(
        {
            "workspace": workspace_id,
            "email": email,
            "group": group_id,
            "$or": [
                {"revoked": True},
                {"accepted": True},
                {"expires_at": {"$lt": datetime.now(UTC)}},
            ],
        }
    ).delete()

    existing = await _InviteDoc.find_one(
        {
            "workspace": workspace_id,
            "email": email,
            "accepted": False,
            "revoked": False,
            "group": group_id,
        }
    )
    if existing is not None and not existing.expired:
        msg = f"A pending invite already exists for {email}" + (
            " in this group" if group_id else ""
        )
        raise ConflictError("invite.already_pending", msg)

    plaintext = secrets.token_urlsafe(32)
    invite_doc = _InviteDoc(
        workspace=workspace_id,
        email=email,
        role=role,
        invited_by=ctx.user_id,
        token=None,  # plaintext never persisted for new invites
        token_hash=hash_token(plaintext),
        group=group_id,
        context=(
            _InviteContextDoc(focus=context.focus, profile_pic=context.profile_pic)
            if context is not None
            else None
        ),
    )
    try:
        await invite_doc.insert()
    except DuplicateKeyError as exc:
        # An insert collision here is an EXPECTED failure, not a server fault,
        # so surface it as a CloudError (409) rather than letting it escape as
        # an unhandled 500 (which also drops the CORS header above the
        # middleware and shows up in the browser as a misleading CORS error).
        #
        # Two ways this fires:
        #   - A leftover unique index on the nullable legacy `token` column
        #     (token=null for every new invite). The startup reconciler in
        #     shared/db.py drops it; this guards the window before that runs
        #     (e.g. a multi-instance deploy mid-rollout).
        #   - A genuine token_hash collision (astronomically unlikely with a
        #     256-bit token, but still expected-failure semantics).
        raise ConflictError(
            "invite.create_conflict",
            "Could not create the invite due to a conflicting record. Please retry.",
        ) from exc
    return _invite_to_domain(invite_doc, plaintext_token=plaintext)


async def _effective_seat_limit(doc: _WorkspaceDoc) -> int:
    """The seat ceiling to enforce for this workspace — the PLAN cap, authoritatively.

    Sources the limit from the workspace's RESOLVED PLAN (``max_seats``) — the
    ABAC/RBAC member gate. The plan cap is AUTHORITATIVE (NOT ``max(doc.seats,
    plan)``): a workspace's stored ``doc.seats`` is a legacy/display ceiling that
    never overrides the plan, so the per-plan member limits hold on downgrade too.
    This is what makes Free (``max_seats=0``) block ALL new invitations — even a
    workspace that already has members (a downgraded Pro box) can invite nothing
    more; existing members are never removed, only new invites/acceptances are
    capped. An uncapped plan (Enterprise, ``max_seats=None``) imposes no plan
    ceiling: the workspace's own ``doc.seats`` stands (a negotiated contract).

    ALWAYS-ON (NOT gated on ``billing_enforced``), mirroring the pre-existing seat
    gate. Approved CONSUMER caps: Free = 0, Paw Go = 5, Paw Pro = 10, Paw Pro Max
    = 50 total workspace members (owner included).

    The entitlements resolver is imported LAZILY to keep this module off the
    resolver's import graph (the resolver itself imports this service lazily);
    there is no static cycle.
    """
    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    ent = await entitlements_service.resolve_entitlements(str(doc.id))
    if ent.max_seats is None:
        return doc.seats
    return ent.max_seats


async def create_invite(
    ctx: RequestContext,
    workspace_id: str,
    body: CreateInviteRequest,
) -> Invite:
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)

    member_count = await _count_members(workspace_id)
    seat_limit = await _effective_seat_limit(doc)
    if member_count >= seat_limit:
        raise SeatLimitError(seat_limit)

    invite = await _mint_invite_for_email(
        ctx, workspace_id, body.email, body.role, body.group_id, body.context
    )

    invited_user_id = await _find_user_id_by_email(body.email)

    event_data: dict = {
        "workspace_id": workspace_id,
        "invite_id": invite.id,
        "email": body.email,
    }
    if invited_user_id:
        event_data["user_id"] = invited_user_id

    await emit(WorkspaceInviteCreated(data=event_data))

    await audit_service.record(
        workspace_id,
        ctx.user_id,
        "workspace.invite_created",
        target_type="invite",
        target_id=invite.id,
        metadata={"invite_id": invite.id, "email": body.email, "role": body.role},
    )

    if invited_user_id:
        await notifications_service.create(
            workspace_id=workspace_id,
            recipient=invited_user_id,
            kind="invite",
            title=f"You were invited to join {doc.name}",
            body="",
            actor_id=ctx.user_id,
            source=NotificationSource(
                type="invite",
                id=invite.id,  # the invite document id, not the token
                room_id=invite.group_id,
            ),
        )

    return invite


async def bulk_create_invites(
    ctx: RequestContext,
    workspace_id: str,
    body: BulkInviteRequest,
) -> dict:
    """Create many invites in one call.

    Seat-limit is checked ONCE against the full batch size before any row
    is inserted, so callers don't get partial writes when the batch can't
    possibly fit. Per-email failures (already a member, already a pending
    invite) are returned in the ``skipped`` list — they don't abort the
    batch. Emits one WorkspaceInviteCreated event per created row, mirroring
    the single-invite path so downstream subscribers (search index, audit
    log, notifications) see no special bulk shape.
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace", workspace_id)

    current_count = await _count_members(workspace_id)
    seat_limit = await _effective_seat_limit(doc)
    if current_count + len(body.emails) > seat_limit:
        raise SeatLimitError(seat_limit)

    created: list[Invite] = []
    skipped: list[dict] = []

    for email in body.emails:
        existing_user_id = await _find_user_id_by_email(email)
        if existing_user_id is not None:
            existing_role = await _get_member_role(workspace_id, existing_user_id)
            if existing_role is not None:
                skipped.append({"email": email, "reason": "already_member"})
                continue

        try:
            invite = await _mint_invite_for_email(
                ctx, workspace_id, email, body.role, body.group_id
            )
        except ConflictError as exc:
            if exc.code == "invite.already_pending":
                skipped.append({"email": email, "reason": "already_pending"})
                continue
            raise

        event_data: dict = {
            "workspace_id": workspace_id,
            "invite_id": invite.id,
            "email": email,
        }
        if existing_user_id:
            event_data["user_id"] = existing_user_id
        await emit(WorkspaceInviteCreated(data=event_data))

        await audit_service.record(
            workspace_id,
            ctx.user_id,
            "workspace.invite_created",
            target_type="invite",
            target_id=invite.id,
            metadata={"invite_id": invite.id, "email": email, "role": body.role},
        )

        if existing_user_id:
            await notifications_service.create(
                workspace_id=workspace_id,
                recipient=existing_user_id,
                kind="invite",
                title=f"You were invited to join {doc.name}",
                body="",
                actor_id=ctx.user_id,
                source=NotificationSource(
                    type="invite",
                    id=invite.id,
                    room_id=invite.group_id,
                ),
            )

        created.append(invite)

    return {"created": created, "skipped": skipped}


async def validate_invite(token: str) -> tuple[Invite, str]:
    """Return ``(invite, workspace_name)``. Raises NotFound if unknown."""
    th = hash_token(token)
    invite_doc = await _InviteDoc.find_one(_InviteDoc.token_hash == th)
    if invite_doc is None:
        # Legacy: an invite created before hashing rollout. One-time
        # backfill so the row stops being plaintext-readable.
        invite_doc = await _InviteDoc.find_one(_InviteDoc.token == token)
        if invite_doc is None:
            raise NotFound("invite")
        invite_doc.token_hash = th
        invite_doc.token = None
        await invite_doc.save()
    invite = _invite_to_domain(invite_doc)
    ws_doc = await _fetch_workspace(invite.workspace_id)
    ws_name = ws_doc.name if ws_doc is not None else ""
    return invite, ws_name


async def preview_invite(token: str, viewer_user_id: str | None) -> dict:
    """Typed preview for the accept UI — never raises, returns a state dict."""
    th = hash_token(token)
    invite_doc = await _InviteDoc.find_one(_InviteDoc.token_hash == th)
    if invite_doc is None:
        invite_doc = await _InviteDoc.find_one(_InviteDoc.token == token)
    if invite_doc is None:
        return {"state": "not_found"}

    if invite_doc.accepted:
        return {"state": "already_accepted", "email": invite_doc.email}
    if invite_doc.revoked:
        return {"state": "revoked", "email": invite_doc.email}
    if invite_doc.expired:
        return {"state": "expired", "email": invite_doc.email}

    ws_doc = await _fetch_workspace(invite_doc.workspace)
    ws_name = ws_doc.name if ws_doc is not None else ""

    viewer_email: str | None = None
    state = "ready_new"
    if viewer_user_id:
        try:
            viewer = await _UserDoc.get(PydanticObjectId(viewer_user_id))
        except Exception:
            viewer = None
        if viewer is not None:
            viewer_email = viewer.email
            if (viewer.email or "").lower() == invite_doc.email.lower():
                state = "ready_existing"
            else:
                state = "ready_wrong_user"

    # Surface the admin onboarding context (pp#1365) so the member-facing
    # accept UI can carry the invitee's focus + profile_pic into the
    # downstream VIP-onboarding welcome. None when the invite has no context.
    context_domain = _context_doc_to_domain(invite_doc.context)
    context_wire = (
        InviteContextDTO(
            focus=context_domain.focus, profile_pic=context_domain.profile_pic
        ).model_dump()
        if context_domain is not None
        else None
    )

    return {
        "state": state,
        "email": invite_doc.email,
        "role": invite_doc.role,
        "workspace_name": ws_name,
        "group": invite_doc.group,
        "group_name": None,
        "viewer_email": viewer_email,
        "context": context_wire,
    }


async def _heal_or_conflict(ctx: RequestContext, existing: _InviteDoc) -> None:
    """Self-heal an accepted invite whose membership never landed.

    Reached only after the identity check passed, so ``ctx.user_id`` is the
    rightful, email-matched invitee. The accept flow is non-atomic: it
    atomically claims the invite (accepted=True), then several awaits later
    writes the membership. If the request dies between those steps (backend
    restart, handler abort), the invite is burned with no membership and the
    user is locked out of every workspace read with no recovery path.

    Converge instead of raising: if the invitee has no membership, add it
    (``_add_member`` is idempotent) and treat it as success. Only a genuine
    duplicate — the invitee is already a member — still raises 409.
    """
    workspace_id = existing.workspace
    already = await _get_member_role(workspace_id, ctx.user_id) is not None
    if not already:
        await _add_member(workspace_id, ctx.user_id, role=existing.role, set_active=True)
        return
    raise ConflictError("invite.already_accepted", "This invite has already been accepted")


async def accept_invite(ctx: RequestContext, token: str) -> None:
    """Accept a workspace invite for the logged-in user.

    Self-healing: the claim (accepted=True) and the membership write are not
    wrapped in a transaction, so a backend restart between them can burn an
    invite with no membership. Re-accepting by the rightful invitee adds the
    missing membership instead of raising — see ``_heal_or_conflict``. A
    genuine duplicate (already a member) still raises ``invite.already_accepted``.
    """
    th = hash_token(token)

    # Identity check: the logged-in user's email must match the invitee's.
    # Comparison is case-insensitive (emails are case-insensitive at the
    # mailbox level for all practical providers). The preview read does
    # NOT mutate the invite, so a mismatch leaves the token usable by the
    # rightful invitee.
    viewer = await _UserDoc.get(PydanticObjectId(ctx.user_id))
    if viewer is None:
        raise NotFound("user", ctx.user_id)
    preview = await _InviteDoc.find_one(_InviteDoc.token_hash == th)
    if preview is None:
        preview = await _InviteDoc.find_one(_InviteDoc.token == token)
    if preview is None:
        raise NotFound("invite")
    if preview.email.lower() != (viewer.email or "").lower():
        raise Forbidden(
            "invite.email_mismatch",
            "This invite was sent to a different email address. "
            "Sign in with the invited account to accept.",
        )

    # Atomic claim: set accepted=True only if it's currently False.
    # Returns the original (BEFORE) doc on success, None on lose.
    collection = _InviteDoc.get_pymongo_collection()
    claimed = await collection.find_one_and_update(
        {"token_hash": th, "accepted": False, "revoked": False},
        {"$set": {"accepted": True, "accepted_at": datetime.now(UTC)}},
        return_document=False,
    )

    if claimed is None:
        # Disambiguate: missing, revoked, expired, or already accepted?
        existing = await _InviteDoc.find_one(_InviteDoc.token_hash == th)
        if existing is None:
            existing = await _InviteDoc.find_one(_InviteDoc.token == token)
        if existing is None:
            raise NotFound("invite")
        if existing.accepted:
            # Already claimed. Either a genuine duplicate accept, or the
            # claim landed but the membership write never did (non-atomic
            # accept interrupted mid-flight). Self-heal the latter.
            return await _heal_or_conflict(ctx, existing)
        if existing.revoked:
            raise Forbidden("invite.revoked", "This invite has been revoked")
        if existing.expired:
            raise Forbidden("invite.expired", "This invite has expired")
        # Legacy plaintext row — backfill the hash field and retry the claim.
        existing.token_hash = th
        existing.token = None
        await existing.save()
        claimed = await collection.find_one_and_update(
            {"_id": existing.id, "accepted": False, "revoked": False},
            {"$set": {"accepted": True, "accepted_at": datetime.now(UTC)}},
            return_document=False,
        )
        if claimed is None:
            # Backfilled row was already accepted (duplicate or a burned
            # accept that never wrote the membership). Self-heal the burn;
            # ``existing`` carries the stable workspace + role for it.
            return await _heal_or_conflict(ctx, existing)

    # Rebuild the domain object from the BEFORE doc so downstream emit/
    # membership logic has the data it needs.
    invite = _invite_to_domain(_InviteDoc.model_validate(claimed))

    ws_doc = await _fetch_workspace(invite.workspace_id)
    if ws_doc is None:
        # Roll back the claim — the invite must stay usable.
        await collection.update_one(
            {"_id": claimed["_id"]},
            {"$set": {"accepted": False, "accepted_at": None}},
        )
        raise NotFound("workspace", invite.workspace_id)

    already_member = await _get_member_role(invite.workspace_id, ctx.user_id) is not None
    if not already_member:
        member_count = await _count_members(invite.workspace_id)
        seat_limit = await _effective_seat_limit(ws_doc)
        if member_count >= seat_limit:
            await collection.update_one(
                {"_id": claimed["_id"]},
                {"$set": {"accepted": False, "accepted_at": None}},
            )
            raise SeatLimitError(seat_limit)
        await _add_member(
            invite.workspace_id,
            ctx.user_id,
            role=invite.role,
            set_active=True,
        )

    # Materialize the member as a standalone Fabric ``Person`` — the
    # identity spine a later VIP-onboarding flow reads (pp#1366). Built
    # from the member's own profile + the invite's admin context, with
    # provenance (invited_by + source=admin_context). Idempotent on the
    # member's user id, so re-accepting updates rather than duplicating.
    # The journal ``fabric.object.*`` event is the emit-on-write here.
    # Wrapped defensively: membership is the source of truth, the Person
    # is a derived projection — a Fabric/journal hiccup must not roll back
    # an accepted invite.
    try:
        await people_service.materialize_person_from_invite(
            workspace_id=invite.workspace_id,
            user_id=ctx.user_id,
            name=viewer.full_name,
            email=viewer.email or invite.email,
            avatar=viewer.avatar,
            invite=invite,
        )
    except Exception:  # noqa: BLE001
        logger.warning(
            "Fabric Person materialization skipped for user=%s workspace=%s — "
            "invite accept proceeds; the Person can be re-materialized later",
            ctx.user_id,
            invite.workspace_id,
            exc_info=True,
        )

    await event_bus.emit(
        "invite.accepted",
        {
            "workspace_id": invite.workspace_id,
            "user_id": ctx.user_id,
            "invite_id": invite.id,
            "group_id": invite.group_id,
        },
    )

    wid = invite.workspace_id
    await emit(
        WorkspaceInviteAccepted(
            data={"workspace_id": wid, "invite_id": invite.id, "user_id": ctx.user_id}
        )
    )
    await emit(
        WorkspaceMemberAdded(
            data={"workspace_id": wid, "user_id": ctx.user_id, "role": invite.role}
        )
    )
    get_resolver().invalidate_workspace(wid)

    await audit_service.record(
        wid,
        ctx.user_id,
        "workspace.invite_accepted",
        target_type="invite",
        target_id=invite.id,
        metadata={"invite_id": invite.id, "email": invite.email},
    )


async def revoke_invite(
    workspace_id: str,
    invite_id: str,
    actor_user_id: str | None = None,
) -> None:
    try:
        invite_doc = await _InviteDoc.get(PydanticObjectId(invite_id))
    except Exception:
        invite_doc = None
    if invite_doc is None or invite_doc.workspace != workspace_id:
        raise NotFound("invite", invite_id)
    invite_doc.revoked = True
    await invite_doc.save()
    await emit(WorkspaceInviteRevoked(data={"workspace_id": workspace_id, "invite_id": invite_id}))

    if actor_user_id is not None:
        await audit_service.record(
            workspace_id,
            actor_user_id,
            "workspace.invite_revoked",
            target_type="invite",
            target_id=invite_id,
            metadata={"invite_id": invite_id, "reason": "revoked"},
        )


async def resend_invite(
    ctx: RequestContext,
    workspace_id: str,
    invite_id: str,
) -> dict:
    """Rotate the invite's token and reset the 7-day expiry.

    Mints a fresh plaintext, persists only the new hash, and returns the
    plaintext so the route can ship it to the inviter's clipboard — the
    original plaintext is gone (server only ever stored the hash). The
    invite_id, workspace_id, email, and group are unchanged.
    """
    try:
        invite_doc = await _InviteDoc.get(PydanticObjectId(invite_id))
    except Exception:
        invite_doc = None
    if invite_doc is None or invite_doc.workspace != workspace_id:
        raise NotFound("invite", invite_id)
    if invite_doc.accepted:
        raise ConflictError("invite.already_accepted", "This invite has already been accepted")
    if invite_doc.revoked:
        raise ConflictError("invite.revoked", "This invite has been revoked")

    plaintext = secrets.token_urlsafe(32)
    new_expiry = datetime.now(UTC) + timedelta(days=7)
    invite_doc.token = None
    invite_doc.token_hash = hash_token(plaintext)
    invite_doc.expires_at = new_expiry
    invite_doc.resend_count = (invite_doc.resend_count or 0) + 1
    await invite_doc.save()

    await emit(
        WorkspaceInviteCreated(
            data={
                "workspace_id": workspace_id,
                "invite_id": invite_id,
                "email": invite_doc.email,
                "resend": True,
            }
        )
    )

    await audit_service.record(
        workspace_id,
        ctx.user_id,
        "workspace.invite_resent",
        target_type="invite",
        target_id=invite_id,
        metadata={
            "invite_id": invite_id,
            "email": invite_doc.email,
            "resend_count": invite_doc.resend_count,
        },
    )

    return {
        "invite_id": invite_id,
        "token": plaintext,
        "expires_at": new_expiry.isoformat(),
    }


async def decline_invite(token: str) -> None:
    """Invitee-side decline. No auth — the invitee may not have an account.

    Atomically marks the invite revoked with ``revoked_reason="declined"`` so
    audit can later distinguish an inviter-revoke from an invitee-decline.
    Idempotent: declining an already-declined/revoked invite is a no-op (no
    duplicate event). Refuses to decline an accepted invite (409).
    """
    th = hash_token(token)

    invite_doc = await _InviteDoc.find_one(_InviteDoc.token_hash == th)
    if invite_doc is None:
        invite_doc = await _InviteDoc.find_one(_InviteDoc.token == token)
    if invite_doc is None:
        raise NotFound("invite")

    if invite_doc.accepted:
        raise ConflictError("invite.already_accepted", "This invite has already been accepted")
    if invite_doc.revoked:
        return  # idempotent — already declined or revoked

    collection = _InviteDoc.get_pymongo_collection()
    claimed = await collection.find_one_and_update(
        {"token_hash": th, "accepted": False, "revoked": False},
        {"$set": {"revoked": True, "revoked_reason": "declined"}},
        return_document=False,
    )

    if claimed is None:
        # Race: re-read and disambiguate. Mirror accept_invite's fallback,
        # including the legacy plaintext backfill path.
        existing = await _InviteDoc.find_one(_InviteDoc.token_hash == th)
        if existing is None:
            existing = await _InviteDoc.find_one(_InviteDoc.token == token)
        if existing is None:
            raise NotFound("invite")
        if existing.accepted:
            raise ConflictError("invite.already_accepted", "This invite has already been accepted")
        if existing.revoked:
            return  # somebody else just revoked/declined it — idempotent
        existing.token_hash = th
        existing.token = None
        await existing.save()
        claimed = await collection.find_one_and_update(
            {"_id": existing.id, "accepted": False, "revoked": False},
            {"$set": {"revoked": True, "revoked_reason": "declined"}},
            return_document=False,
        )
        if claimed is None:
            return  # raced again; treat as idempotent

    workspace_id = claimed["workspace"]
    invite_id = str(claimed["_id"])
    await emit(
        WorkspaceInviteRevoked(
            data={
                "workspace_id": workspace_id,
                "invite_id": invite_id,
                "reason": "declined",
            }
        )
    )

    # Decline is unauthed (the invitee may not have an account), so we
    # log the invitee's email as the actor identifier.
    await audit_service.record(
        workspace_id,
        f"email:{claimed.get('email', '')}",
        "workspace.invite_declined",
        target_type="invite",
        target_id=invite_id,
        metadata={"invite_id": invite_id, "email": claimed.get("email", "")},
    )


# ---------------------------------------------------------------------------
# Realtime audience helpers — used as function refs by realtime/audience.py
# ---------------------------------------------------------------------------


async def _user_ids_matching(query: dict) -> list[str]:
    """Ids of the users matching *query*, without hydrating a single document.

    These three helpers only ever return ``str(u.id)``, but they used to pull
    whole ``User`` documents to get there — every field, then a full
    BSON→pydantic construction per row, discarded one line later. On the
    realtime path that is the expensive half: ``list_member_ids`` backs
    ``AudienceResolver`` behind a 2-second cache, so it runs continuously
    while anyone is chatting, on the single event loop.

    ``get_pymongo_collection``, NOT ``get_motor_collection`` — the latter is
    beanie 1.x and this is on 2.1.0, where it does not exist. Same trap
    documented at pockets/service.py:3168, and deliberately NOT wrapped in a
    broad ``except`` here: a missing attribute must fail loudly rather than
    degrade to an empty audience, because an empty audience means the event
    silently reaches nobody.
    """
    cursor = _UserDoc.get_pymongo_collection().find(query, {"_id": 1})
    return [str(row["_id"]) async for row in cursor]


async def list_member_ids(workspace_id: str) -> list[str]:
    return await _user_ids_matching({"workspaces.workspace": workspace_id})


async def list_admin_ids(workspace_id: str) -> list[str]:
    return await _user_ids_matching(
        {
            "workspaces": {
                "$elemMatch": {
                    "workspace": workspace_id,
                    "role": {"$in": ["owner", "admin"]},
                }
            }
        }
    )


async def list_peer_ids(user_id: str) -> list[str]:
    try:
        me_oid = PydanticObjectId(user_id)
    except Exception:
        return []
    me = await _UserDoc.get(me_oid)
    if me is None or not getattr(me, "workspaces", None):
        return []
    ws_ids = [m.workspace for m in me.workspaces]
    return await _user_ids_matching(
        {"workspaces.workspace": {"$in": ws_ids}, "_id": {"$ne": me.id}}
    )


async def get_default_workspace_id() -> str | None:
    """Return the id of the instance's FIRST-CREATED workspace, or None.

    The first workspace is the one ``seed_default_workspace`` mints for
    the platform operator at first boot (ObjectIds sort by creation
    time, so ascending ``_id`` is creation order). Instance-scoped
    signals with no tenant attribution — today only the OSS
    operational-alert bridge — route to this workspace's admins rather
    than fanning out cross-tenant. Soft-deleted workspaces are skipped
    (the ``deleted_at`` contract every other fetch here honours), so the
    OLDEST LIVE workspace wins. Returns None on an empty instance.
    """
    # global-read: instance-level signal routing — alerts from the OSS
    # AlertManager have no workspace attribution, so this deliberately
    # resolves the instance's first (operator) workspace.
    doc = (
        await _WorkspaceDoc.find(
            _WorkspaceDoc.deleted_at == None,  # noqa: E711
        )
        .sort("+_id")
        .first_or_none()
    )
    return str(doc.id) if doc else None


async def seed_default_workspace(admin_id: str, *, name: str, slug: str) -> _WorkspaceDoc | None:
    """Insert a default workspace with enterprise plan + 50 seats and
    register ``admin_id`` as the owner. Skips silently if any workspace
    already exists or if the admin already has a workspace.

    Returns the inserted Beanie doc, or ``None`` if seed was skipped or
    the insert raised. Bootstrap-time analogue of ``create()`` — the
    enterprise plan / 50 seats / explicit ``WorkspaceSettings()`` only
    apply to first-boot seeding.
    """
    admin = await _UserDoc.get(PydanticObjectId(admin_id))
    if admin is None:
        logger.debug("Admin %s not found — skipping workspace seed", admin_id)
        return None
    if admin.workspaces:
        logger.debug("Admin already has workspace(s) — skipping seed")
        return None
    existing = await _WorkspaceDoc.find_one()
    if existing is not None:
        logger.debug("Workspace already exists — skipping seed")
        return None

    try:
        doc = _WorkspaceDoc(
            name=name,
            slug=slug,
            owner=admin_id,
            plan="enterprise",
            seats=50,
            settings=WorkspaceSettings(),
        )
        await doc.insert()
        await _add_member(str(doc.id), admin_id, role="owner", set_active=True)
        logger.info("Default workspace seeded: %s (slug: %s, id: %s)", name, slug, doc.id)
        return doc
    except Exception:
        logger.warning("Failed to seed default workspace", exc_info=True)
        return None


async def get_workspace_plan(workspace_id: str) -> str | None:
    """Return the plan tier string for a workspace, or None if missing.

    Used by the plan-feature gate dependency. Returns None when the
    workspace genuinely doesn't exist (invalid id, never created, or
    soft-deleted) so the caller can map that to a 404.

    Re-raises any DB-level exception rather than swallowing it. The
    previous implementation silently degraded to the most restrictive
    plan on transient Mongo errors, which 403'd paying customers during
    DB hiccups. Let the framework surface a 5xx instead.
    """
    try:
        oid = PydanticObjectId(workspace_id)
    except Exception:
        return None
    doc = await _WorkspaceDoc.get(oid)
    if doc is None or doc.deleted_at is not None:
        return None
    return doc.plan


async def get_workspace_overrides(workspace_id: str) -> WorkspaceOverrides | None:
    """Return a workspace's operator entitlement overrides, or None.

    Sibling to ``get_workspace_plan`` with the identical by-id / soft-delete
    contract — an invalid id or a soft-deleted workspace resolves to ``None``,
    same as "no override set". Added (corrected 2026-09-16, Paw Admin chunk 7)
    as the second half of ``entitlements.service.resolve_entitlements``'s
    override overlay, kept deliberately separate from ``get_workspace_plan``
    rather than combined into one fetch: every existing test that drives that
    resolver monkeypatches ``get_workspace_plan`` alone against a workspace id
    that is not a real Mongo id, and a combined fetch's own doc lookup would
    fail on that id and null out the mocked plan along with the overrides. Two
    independent calls cost one extra round trip but leave every such mock
    intact — this one simply answers "no override" for the same ids.
    """
    try:
        oid = PydanticObjectId(workspace_id)
    except Exception:
        return None
    doc = await _WorkspaceDoc.get(oid)
    if doc is None or doc.deleted_at is not None:
        return None
    return doc.overrides


async def get_workspace_plan_and_overrides(
    workspace_id: str,
) -> tuple[str | None, WorkspaceOverrides | None]:
    """Return (plan, overrides) for a workspace in one fetch.

    Sibling to ``get_workspace_plan`` with the identical by-id / soft-delete
    contract — an invalid id or a soft-deleted workspace resolves to
    ``(None, None)``. Added for the platform entitlements route
    (``cloud/platform/entitlements.py``, Paw Admin chunk 7), which always
    addresses a real workspace doc by path parameter and wants "does it exist"
    and "what overrides does it carry" off one round trip.

    NOT used by ``entitlements.service.resolve_entitlements`` — that resolver
    calls ``get_workspace_plan`` and ``get_workspace_overrides`` separately
    instead, because its callers monkeypatch ``get_workspace_plan`` alone
    against workspace ids that are not real Mongo ids, and this combined
    fetch's doc lookup would null out a plan the mock already answered. See
    ``entitlements.service``'s module changelog for the failure that taught
    this.
    """
    try:
        oid = PydanticObjectId(workspace_id)
    except Exception:
        return None, None
    doc = await _WorkspaceDoc.get(oid)
    if doc is None or doc.deleted_at is not None:
        return None, None
    return doc.plan, doc.overrides


async def set_workspace_plan(workspace_id: str, plan: str) -> bool:
    """Set a workspace's plan tier (BC-7 subscription lifecycle).

    The ONLY caller is the billing subscription webhook: a verified
    ``subscription.active`` upgrades the workspace to the subscribed tier, and a
    ``subscription.cancelled`` reverts it to ``free``. Idempotent — writing the
    same plan the workspace already holds is a harmless no-op write.

    Returns True when the plan was written, False when the workspace is missing /
    soft-deleted / has a malformed id (so the webhook can log-and-ack rather than
    500 on an unroutable event). Does NOT touch credits — the per-renewal grant is
    BC-1's job, keyed on the webhook event id; this only moves the entitlement.
    """
    if not plan:
        raise ValidationError("workspace.invalid_plan", "plan is required")
    try:
        oid = PydanticObjectId(workspace_id)
    except Exception:
        return False
    doc = await _WorkspaceDoc.get(oid)
    if doc is None or doc.deleted_at is not None:
        return False
    doc.plan = plan
    await doc.save()

    # THE PLAN CARRIES SITES NOW (2026-09-06), so moving it can strand them. Go
    # carries 1, Pro 3, Pro Max 10; a workspace dropping from Pro Max to Go has
    # nine sites riding a slot its plan no longer has, and nothing else would ever
    # ask again — they would stay free permanently. Not an overspend somebody sees
    # on a bill: hosting the customer stopped paying for, invisible both ways.
    #
    # Wired HERE rather than beside each caller, and that is the point. Four places
    # write a plan today (subscription.active, cancelled, the recovery path, the
    # grace sweep) and the admin MCP and proposal executor reach this function too.
    # A reconcile bolted onto the webhook would have covered the first four and
    # silently missed the rest, and the fifth writer somebody adds next.
    #
    # BEST-EFFORT, always. The plan move is the thing the customer paid for and it
    # has already landed; a failure to tidy sites must not undo it or 500 a webhook
    # that will never be redelivered. The renewal sweep re-runs this for every
    # workspace carrying a site (``reconcile_all_plan_carried_sites``) on each
    # tick, so a failure here costs a delay rather than the outcome.
    try:
        from pocketpaw_ee.sites import service as sites_service

        counts = await sites_service.reconcile_plan_carried_sites(workspace_id)
        if counts.get("released"):
            logger.info(
                "workspace.set_workspace_plan: workspace=%s moved to %s — released %d "
                "site(s) the new plan does not carry",
                workspace_id,
                plan,
                counts["released"],
            )
    except Exception:
        logger.exception(
            "workspace.set_workspace_plan: could not reconcile plan-carried sites for "
            "workspace=%s after moving to %s — the plan move STANDS; the sites sweep "
            "will converge it",
            workspace_id,
            plan,
        )
    return True


async def raise_seats_for_plan(workspace_id: str, plan_key: str) -> int | None:
    """Bump the stored ``Workspace.seats`` UP to the plan's ``max_seats`` (never down).

    Called by the billing subscription webhook on a ``subscription.active`` upgrade,
    right after ``set_workspace_plan``, so an upgrade actually lifts the stored seat
    cap (the seat gates also lift it live via ``_effective_seat_limit``, but keeping
    the persisted field in step means every direct ``doc.seats`` reader — dashboards,
    "X of Y seats" — sees the new ceiling too).

    UPGRADE-ONLY: writes ``max(doc.seats, plan.max_seats)`` so a downgrade / cancel
    (which reverts the plan to ``free``) can NEVER strip seats a workspace already
    has — a workspace on 100 seats that cancels to free keeps its 100. An uncapped
    plan (Enterprise, ``max_seats=None``) leaves the negotiated ``doc.seats``
    untouched. A same-or-lower target is a no-op write.

    Returns the resulting seat count, or ``None`` when the plan is unknown/uncapped
    or the workspace is missing / soft-deleted / malformed (the webhook logs-and-acks
    rather than 500-ing on an unroutable event). The plan catalog is imported lazily
    to keep this service off its import graph.
    """
    from pocketpaw_ee.cloud.billing import plans as plan_catalog

    tier = plan_catalog.get_plan(plan_key)
    if tier is None or tier.max_seats is None:
        return None
    try:
        oid = PydanticObjectId(workspace_id)
    except Exception:
        return None
    doc = await _WorkspaceDoc.get(oid)
    if doc is None or doc.deleted_at is not None:
        return None
    new_seats = max(doc.seats, tier.max_seats)
    if new_seats != doc.seats:
        doc.seats = new_seats
        await doc.save()
    return new_seats


# ---------------------------------------------------------------------------
# Route Permissions
# ---------------------------------------------------------------------------


async def get_route_permissions(
    ctx: RequestContext,
    workspace_id: str,
) -> dict[str, list[str]]:
    """Return the full route-permissions map for the workspace.

    Returns a dict of user_id → list of allowed route keys. An empty list
    or missing entry means full access (no restrictions).
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace.not_found")
    return dict(doc.route_permissions or {})


async def set_member_route_permissions(
    ctx: RequestContext,
    workspace_id: str,
    user_id: str,
    routes: list[str],
) -> None:
    """Set route permissions for a single member.

    An empty ``routes`` list clears restrictions (full access).
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace.not_found")

    perms = dict(doc.route_permissions or {})
    if routes:
        perms[user_id] = routes
    else:
        # Empty list = full access; remove the entry entirely
        perms.pop(user_id, None)

    await _WorkspaceDoc.find_one({"_id": doc.id}).update(
        {"$set": {"route_permissions": perms}},
    )

    logger.info(
        "route_permissions.set",
        extra={"workspace_id": workspace_id, "user_id": user_id, "routes": routes},
    )


async def clear_member_route_permissions(
    ctx: RequestContext,
    workspace_id: str,
    user_id: str,
) -> None:
    """Remove all route restrictions for a member (grants full access)."""
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace.not_found")

    perms = dict(doc.route_permissions or {})
    perms.pop(user_id, None)

    await _WorkspaceDoc.find_one({"_id": doc.id}).update(
        {"$set": {"route_permissions": perms}},
    )

    logger.info(
        "route_permissions.clear",
        extra={"workspace_id": workspace_id, "user_id": user_id},
    )


# ---------------------------------------------------------------------------
# Connector Permissions
# ---------------------------------------------------------------------------


async def get_connector_permissions(
    ctx: RequestContext,
    workspace_id: str,
) -> dict[str, list[str]]:
    """Return the full connector-permissions map for the workspace.

    Returns a dict of user_id → list of allowed connector names. An empty
    list or missing entry means full access (no restrictions).
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace.not_found")
    return dict(doc.connector_permissions or {})


async def set_member_connector_permissions(
    ctx: RequestContext,
    workspace_id: str,
    user_id: str,
    connectors: list[str],
) -> None:
    """Set connector permissions for a single member.

    An empty ``connectors`` list clears restrictions (full access).
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace.not_found")

    perms = dict(doc.connector_permissions or {})
    if connectors:
        perms[user_id] = connectors
    else:
        perms.pop(user_id, None)

    await _WorkspaceDoc.find_one({"_id": doc.id}).update(
        {"$set": {"connector_permissions": perms}},
    )

    logger.info(
        "connector_permissions.set",
        extra={"workspace_id": workspace_id, "user_id": user_id, "connectors": connectors},
    )


async def clear_member_connector_permissions(
    ctx: RequestContext,
    workspace_id: str,
    user_id: str,
) -> None:
    """Remove all connector restrictions for a member (grants full access)."""
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace.not_found")

    perms = dict(doc.connector_permissions or {})
    perms.pop(user_id, None)

    await _WorkspaceDoc.find_one({"_id": doc.id}).update(
        {"$set": {"connector_permissions": perms}},
    )

    logger.info(
        "connector_permissions.clear",
        extra={"workspace_id": workspace_id, "user_id": user_id},
    )


# ---------------------------------------------------------------------------
# Action Permissions (per-member granular overrides)
# ---------------------------------------------------------------------------


async def get_action_permissions(
    ctx: RequestContext,
    workspace_id: str,
) -> dict[str, list[str]]:
    """Return the full action-permissions map for the workspace.

    Returns a dict of user_id → list of action keys granted as overrides
    beyond the member's base workspace role.
    """
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace.not_found")
    return dict(doc.action_permissions or {})


async def set_member_action_permissions(
    ctx: RequestContext,
    workspace_id: str,
    user_id: str,
    actions: list[str],
) -> None:
    """Set granular action overrides for a single member.

    Only keys in ``OVERRIDABLE_ACTIONS`` are stored — others are silently
    dropped. An empty ``actions`` list clears all overrides.
    """
    from pocketpaw_ee.cloud.workspace.dto import OVERRIDABLE_ACTIONS

    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace.not_found")

    # Filter to only valid override keys
    clean = [a for a in actions if a in OVERRIDABLE_ACTIONS]

    perms = dict(doc.action_permissions or {})
    if clean:
        perms[user_id] = clean
    else:
        perms.pop(user_id, None)

    await _WorkspaceDoc.find_one({"_id": doc.id}).update(
        {"$set": {"action_permissions": perms}},
    )

    # The guard layer caches this read. Without invalidation an admin's change
    # would not take effect until the TTL expired, which is exactly the kind of
    # "I granted it and nothing happened" the broken lookup used to produce.
    from pocketpaw_ee.guards.deps import invalidate_action_overrides

    invalidate_action_overrides(workspace_id, user_id)

    logger.info(
        "action_permissions.set",
        extra={"workspace_id": workspace_id, "user_id": user_id, "actions": clean},
    )


async def clear_member_action_permissions(
    ctx: RequestContext,
    workspace_id: str,
    user_id: str,
) -> None:
    """Remove all action overrides for a member (back to role defaults)."""
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        raise NotFound("workspace.not_found")

    perms = dict(doc.action_permissions or {})
    perms.pop(user_id, None)

    await _WorkspaceDoc.find_one({"_id": doc.id}).update(
        {"$set": {"action_permissions": perms}},
    )

    # The guard layer caches this read. Without invalidation an admin's change
    # would not take effect until the TTL expired, which is exactly the kind of
    # "I granted it and nothing happened" the broken lookup used to produce.
    from pocketpaw_ee.guards.deps import invalidate_action_overrides

    invalidate_action_overrides(workspace_id, user_id)

    logger.info(
        "action_permissions.clear",
        extra={"workspace_id": workspace_id, "user_id": user_id},
    )


async def get_member_action_overrides(
    workspace_id: str,
    user_id: str,
) -> list[str]:
    """Return the set of action keys explicitly overridden for a user."""
    doc = await _fetch_workspace(workspace_id)
    if doc is None:
        return []
    perms: dict[str, list[str]] = dict(doc.action_permissions or {})
    return perms.get(user_id, [])


# ---------------------------------------------------------------------------
# Platform (cross-tenant) reads — Paw Admin only.
#
# EVERY function below deliberately ignores tenancy. They exist for the
# operator console and are the ONLY place in this module where a workspace is
# not derived from the caller's session. That inversion is the whole point of
# the /api/v1/platform namespace, and it is why these carry a `platform_`
# prefix: the name is the warning, and it is greppable.
#
# DO NOT call these from a tenant route. A test in
# tests/cloud/platform/test_tenant_directory.py asserts that nothing outside
# the platform package imports them, so a tenant route that reaches for one
# fails CI rather than quietly serving another customer's data.
#
# They take no RequestContext on purpose. Accepting one would invite the
# reading that they are scoped by it.
# ---------------------------------------------------------------------------


def _escape_regex(value: str) -> str:
    """Escape user input before it reaches a Mongo ``$regex``.

    An unescaped search box is a query-injection surface: a caller typing
    ``.*`` matches everything, and a pathological pattern makes the server do
    the backtracking. Operators are trusted, but "trusted" is not a reason to
    hand them a regex engine by accident.
    """
    import re

    return re.escape(value)


# Hard ceiling on the owner-email fan-out. Without one, `?q=a` loads every user
# whose address contains "a" into process memory and then builds an `$in` out of
# their ids — either exhausting the shared cloud process or blowing past Mongo's
# 16MB query-document limit. Reachable at the SUPPORT rung, which is the lowest
# one and the likeliest to be phished, so it is an availability hole rather than
# a theoretical one.
_PLATFORM_OWNER_MATCH_CAP = 500

# A member list is bounded by one tenant's size, which is not the same as small.
# The console paginates nothing here yet, so the cap is what stops a single
# enterprise row from being a memory event.
_PLATFORM_MEMBER_LIST_CAP = 1000


async def _platform_user_ids_matching_email(fragment: str) -> list[str]:
    """User ids whose email contains ``fragment``, for owner-email search.

    Capped. A fragment matching more owners than the cap returns only the first
    page of them, so the owner-email LIMB of a search is best-effort on a very
    broad query — slug and name matching are unaffected. That is the right
    trade: a broad query is a typo or a probe, and a precise one (a full address,
    which is what a support request carries) never approaches the cap.
    """
    pattern = _escape_regex(fragment)
    users = (
        await _UserDoc.find({"email": {"$regex": pattern, "$options": "i"}})
        .limit(_PLATFORM_OWNER_MATCH_CAP)
        .to_list()
    )
    return [str(u.id) for u in users]


async def _platform_count_members_bulk(workspace_ids: list[str]) -> dict[str, int]:
    """``{workspace_id: member_count}`` for a page, in one query.

    Does NOT reuse ``_count_members_bulk`` above, which does the same job with a
    ``$aggregate``. Two reasons, in order of weight:

      1. Aggregation cursors do not survive mongomock-motor, so every test that
         touched this path would have to be skipped — and this is the first
         cross-tenant read surface in the codebase, which is the last place that
         should ship with its query untested. ``_count_members_bulk``'s only
         other caller, ``list_for_user``, has no test at all for exactly this
         reason.
      2. The page here is bounded (``limit`` caps at 200), so the fan-out is
         bounded with it.

    The cost is real and worth naming: memberships live on the USER document, so
    counting members per workspace always means touching users. This fetches the
    users belonging to the page's workspaces and tallies in Python rather than
    asking the server to. If the tenant count grows enough for that to hurt, the
    fix is a denormalised counter on the workspace, not a cleverer query.
    """
    if not workspace_ids:
        return {}

    wanted = set(workspace_ids)
    counts: dict[str, int] = dict.fromkeys(workspace_ids, 0)

    users = await _UserDoc.find({"workspaces.workspace": {"$in": workspace_ids}}).to_list()
    for user in users:
        for membership in user.workspaces:
            if membership.workspace in wanted:
                counts[membership.workspace] += 1

    return counts


async def platform_search_workspaces(
    *,
    q: str | None = None,
    plan: str | None = None,
    include_deleted: bool = False,
    limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[Workspace], str | None]:
    """Search every workspace on the deployment. Returns (page, next_cursor).

    ``q`` matches slug, name, or the OWNER'S EMAIL — the three things a support
    request actually arrives with. Owner email costs a second query because
    email lives on the user document, not the workspace.

    Soft-deleted workspaces are excluded unless asked for. An operator
    investigating "my account vanished" needs to see them, so the switch
    exists; the default matches every other read in this module.

    PAGINATION IS BY ``_id``, not by a timestamp. ObjectIds are monotonic and
    unique, so a strict cursor can never skip a row or return one twice. A
    createdAt cursor would do both: two workspaces created inside the same
    clock tick share a timestamp, and on Windows that tick is ~15.6ms, which is
    wide enough to hold a bulk import.
    """
    query: dict = {}
    if not include_deleted:
        query["deleted_at"] = None
    if plan:
        query["plan"] = plan

    if q:
        pattern = _escape_regex(q)
        alternatives: list[dict] = [
            {"slug": {"$regex": pattern, "$options": "i"}},
            {"name": {"$regex": pattern, "$options": "i"}},
        ]
        owner_ids = await _platform_user_ids_matching_email(q)
        if owner_ids:
            alternatives.append({"owner": {"$in": owner_ids}})
        query["$or"] = alternatives

    if cursor:
        try:
            query["_id"] = {"$lt": PydanticObjectId(cursor)}
        except Exception as exc:
            # (code, message) — CloudError subclasses take both, and the
            # central handler renders the code onto the wire.
            raise ValidationError(
                "platform.malformed_cursor",
                "Cursor is not a valid workspace id.",
            ) from exc

    # One extra row tells us whether another page exists without a count().
    docs = await _WorkspaceDoc.find(query).sort("-_id").limit(limit + 1).to_list()

    has_more = len(docs) > limit
    page = docs[:limit]

    counts = await _platform_count_members_bulk([str(d.id) for d in page])
    workspaces = [_workspace_to_domain(d, member_count=counts.get(str(d.id), 0)) for d in page]

    next_cursor = str(page[-1].id) if has_more and page else None
    return workspaces, next_cursor


async def platform_get_workspace(workspace_id: str) -> Workspace:
    """One workspace, by id, with no membership check.

    Unlike ``_fetch_workspace`` this does NOT treat a soft-deleted workspace as
    missing. An operator looking at a deleted tenant is answering a question
    about why it is deleted, and hiding the row would make that unanswerable
    from the console — which is the situation this PRD exists to end.
    """
    try:
        doc = await _WorkspaceDoc.get(PydanticObjectId(workspace_id))
    except Exception:
        doc = None
    if doc is None:
        raise NotFound("workspace", workspace_id)

    member_count = await _count_members(workspace_id)
    return _workspace_to_domain(doc, member_count=member_count)


async def platform_set_workspace_overrides(
    workspace_id: str, overrides: WorkspaceOverrides | None
) -> _WorkspaceDoc:
    """Set (or clear, with ``overrides=None``) a workspace's entitlement overrides.

    Platform-only mutator (Paw Admin chunk 7) — no membership check, and
    ``workspace_id`` arrives as a caller-supplied path parameter rather than
    session context, same inversion as ``platform_get_workspace`` beside it.
    Listed in ``_CROSS_TENANT_HELPERS`` (test_platform_boundary.py) so nothing
    outside ``cloud/platform/`` can reach for it.

    Returns the raw document (not the domain object) so the route can build
    both the audit ``before``/``after`` dicts and the read-back response from
    the one write it already made, with no extra fetch.
    """
    try:
        oid = PydanticObjectId(workspace_id)
    except Exception as exc:
        raise NotFound("workspace", workspace_id) from exc
    doc = await _WorkspaceDoc.get(oid)
    if doc is None:
        raise NotFound("workspace", workspace_id)
    doc.overrides = overrides
    await doc.save()

    # An ``included_sites`` override moves the site allowance exactly like a plan
    # does, so clearing or lowering one must release the overflow the same way
    # ``set_workspace_plan`` does. Best-effort: the override write stands, and the
    # renewal sweep converges whatever this misses.
    try:
        from pocketpaw_ee.sites import service as sites_service

        reconciled = await sites_service.reconcile_plan_carried_sites(workspace_id)
        if reconciled.get("released"):
            logger.info(
                "workspace.platform_set_workspace_overrides: workspace=%s released %d "
                "site(s) the new allowance does not carry",
                workspace_id,
                reconciled["released"],
            )
    except Exception:
        logger.exception(
            "workspace.platform_set_workspace_overrides: could not reconcile plan-carried "
            "sites for workspace=%s — the override write STANDS; the sites sweep will "
            "converge it",
            workspace_id,
        )
    return doc


async def platform_set_partner_profile(
    workspace_id: str, profile: PartnerProfile | None
) -> _WorkspaceDoc:
    """Set (or clear, with ``profile=None``) a workspace's Paw Partners profile.

    Platform-only mutator (Paw Partners PH-1), same shape as
    ``platform_set_workspace_overrides`` above: no membership check, a
    caller-supplied ``workspace_id``, listed in ``_CROSS_TENANT_HELPERS``
    (test_platform_boundary.py). An ``active`` profile switches the per-site
    billing seams on for this workspace (``billing.enforcement``).
    """
    try:
        oid = PydanticObjectId(workspace_id)
    except Exception as exc:
        raise NotFound("workspace", workspace_id) from exc
    # global-read: platform operator write; workspace_id is the path target.
    doc = await _WorkspaceDoc.find_one({"_id": oid, "deleted_at": None})
    if doc is None:
        raise NotFound("workspace", workspace_id)
    doc.partner = profile
    await doc.save()
    # no-event: platform write, recorded by the platform audit row at the route.
    return doc


async def set_partner_tier(
    workspace_id: str, *, expected: str, tier: str, reviewed_at: datetime | None = None
) -> bool:
    """Set ``partner.tier`` (and ``partner.tier_reviewed_at`` when given) — PH-15.

    Compare-and-set on the tier as read (``expected``), so a concurrent operator
    PUT or another recompute is never stomped; False when nothing matched (the
    caller's next recompute re-reads). A targeted ``$set``, never a doc save, so
    the rest of the profile is untouched. Called by ``partners.service`` with the
    workspace of a sale / payment it is handling, or by the tier sweep.
    """
    try:
        oid = PydanticObjectId(workspace_id)
    except Exception:
        return False
    fields: dict = {"partner.tier": tier}
    if reviewed_at is not None:
        fields["partner.tier_reviewed_at"] = reviewed_at
    res = await _WorkspaceDoc.get_pymongo_collection().update_one(
        {"_id": oid, "deleted_at": None, "partner.tier": expected}, {"$set": fields}
    )
    # no-event: the tier is read on demand (/partners/me); nothing subscribes to it.
    return res.matched_count == 1


async def set_partner_public_profile(workspace_id: str, fields: dict[str, Any]) -> bool:
    """``$set`` the partner's public-profile fields (``partner.<name>``) in one write.

    Matches only a workspace that IS a partner, so a non-partner never gets a
    partial ``partner`` subdocument; False when nothing matched. Called only by
    ``partners.service.update_public_profile`` with the caller's own workspace.
    Raises ``DuplicateKeyError`` when the slug lost the unique-index race.
    """
    try:
        oid = PydanticObjectId(workspace_id)
    except Exception:
        return False
    res = await _WorkspaceDoc.get_pymongo_collection().update_one(
        {"_id": oid, "deleted_at": None, "partner": {"$ne": None}},
        {"$set": {f"partner.{k}": v for k, v in fields.items()}},
    )
    # no-event: partners.service emits PartnerProfileUpdated after this returns.
    return res.matched_count == 1


async def platform_list_members(workspace_id: str) -> list[WorkspaceMember]:
    """Members of any workspace, with no membership check on the caller.

    Mirrors ``list_members`` exactly apart from the dropped role lookup. It is
    a separate function rather than a flag on that one: a boolean that turns
    off a tenancy check is the kind of parameter that eventually gets passed
    ``True`` from somewhere it should not be.
    """
    members = (
        await _UserDoc.find({"workspaces.workspace": workspace_id})
        .limit(_PLATFORM_MEMBER_LIST_CAP)
        .to_list()
    )
    out: list[WorkspaceMember] = []
    for member in members:
        membership = next((m for m in member.workspaces if m.workspace == workspace_id), None)
        if membership is None:
            continue
        out.append(
            WorkspaceMember(
                user_id=str(member.id),
                email=member.email,
                name=member.full_name,
                avatar=member.avatar,
                role=membership.role,
                joined_at=membership.joined_at,
            )
        )
    return out


async def platform_find_users(
    *, email: str, limit: int = 25
) -> list[tuple[str, str, str, list[tuple[str, str]]]]:
    """Users whose email matches, with the workspaces each one belongs to.

    Returns ``(user_id, email, full_name, [(workspace_id, role), ...])``. The
    memberships come off the user document, so this is one query — and it
    answers the support question "which accounts does this person have" without
    knowing a workspace first.
    """
    pattern = _escape_regex(email)
    users = (
        await _UserDoc.find({"email": {"$regex": pattern, "$options": "i"}}).limit(limit).to_list()
    )
    return [
        (
            str(u.id),
            u.email,
            u.full_name,
            [(m.workspace, m.role) for m in u.workspaces],
        )
        for u in users
    ]


__all__ = [
    "accept_invite",
    "bulk_create_invites",
    "clear_member_action_permissions",
    "clear_member_connector_permissions",
    "clear_member_route_permissions",
    "create",
    "create_invite",
    "decline_invite",
    "delete",
    "get",
    "get_action_permissions",
    "get_connector_permissions",
    "get_default_workspace_id",
    "get_delete_preview",
    "get_member_action_overrides",
    "get_route_permissions",
    "get_workspace_plan",
    "legacy_ctx",
    "list_admin_ids",
    "list_for_user",
    "list_invites",
    "list_member_ids",
    "list_members",
    "list_peer_ids",
    "preview_invite",
    "raise_seats_for_plan",
    "remove_member",
    "resend_invite",
    "revoke_invite",
    "seed_default_workspace",
    "set_member_action_permissions",
    "set_member_connector_permissions",
    "set_member_route_permissions",
    "platform_find_users",
    "platform_get_workspace",
    "platform_list_members",
    "platform_search_workspaces",
    "set_instinct_approval_level",
    "update",
    "update_member_role",
    "validate_invite",
]
