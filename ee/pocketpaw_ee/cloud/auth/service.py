"""Auth service — profile, active-workspace, avatar, home pocket.

Sole owner of writes to the ``User`` Beanie document for the auth domain.
Note: fastapi-users manages registration / password / JWT lifecycle; this
service owns profile fields and active-workspace membership only.

Public API is module-level ``async def`` functions:
- ``get_profile(ctx)``
- ``update_profile(ctx, *, full_name?, avatar?, status?)``
- ``set_active_workspace(ctx, workspace_id)``
- ``set_avatar_path(ctx, avatar_path)``
- ``get_home_pocket_id(user_id)`` / ``claim_home_pocket_id(user_id, id, *, expected)``
- ``resolve_display_names(user_ids)`` / ``resolve_identities(user_ids)`` /
  ``resolve_public_identities(user_ids)``: batch id -> name lookups, one query
  each. ``resolve_identities`` adds the avatar (a separate function: a dozen
  callers read ``resolve_display_names`` as a plain ``dict[str, str]``).
  ``resolve_public_identities`` is for anonymous surfaces (a Discover card's
  opt-in creator): the full name only, never the email, and the avatar only
  when it is an absolute http(s) URL.

The pockets service owns home-pocket provisioning but stores the resolved id
here, so ``models.user`` writes stay inside the auth entity;
``claim_home_pocket_id`` is a compare-and-swap so a first-login provision race
resolves to a single home pocket.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from beanie import PydanticObjectId

from pocketpaw_ee.cloud._core.context import RequestContext
from pocketpaw_ee.cloud._core.errors import Forbidden, NotFound, ValidationError
from pocketpaw_ee.cloud.auth.domain import (
    AuthUser,
    PublicIdentity,
    UserIdentity,
    WorkspaceMembershipRef,
)
from pocketpaw_ee.cloud.models.user import User as _UserDoc

# ---------------------------------------------------------------------------
# Private mapping helpers
# ---------------------------------------------------------------------------


def _membership_to_domain(m) -> WorkspaceMembershipRef:
    return WorkspaceMembershipRef(workspace=m.workspace, role=m.role, joined_at=m.joined_at)


def _to_domain(doc: _UserDoc) -> AuthUser:
    return AuthUser(
        id=str(doc.id),
        email=doc.email,
        full_name=doc.full_name,
        avatar=doc.avatar,
        status=doc.status,
        active_workspace=doc.active_workspace,
        workspaces=tuple(_membership_to_domain(m) for m in doc.workspaces),
        is_verified=doc.is_verified,
        is_superuser=doc.is_superuser,
        mfa_enabled=doc.mfa_enabled,
        is_guest=bool(getattr(doc, "is_guest", False)),
        # Direct attribute access, not getattr-with-default: the field is
        # declared on the User document, so a missing one is a schema bug that
        # should raise here rather than read back as "no platform access" on
        # every request forever.
        platform_role=doc.platform_role,
        early_access_granted_at=doc.early_access_granted_at,
        notify_plans_at=doc.notify_plans_at,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def get_profile(ctx: RequestContext) -> AuthUser:
    doc = await _UserDoc.get(PydanticObjectId(ctx.user_id))
    if doc is None:
        raise NotFound("user", ctx.user_id)
    return _to_domain(doc)


async def update_profile(
    ctx: RequestContext,
    *,
    full_name: str | None = None,
    avatar: str | None = None,
    status: str | None = None,
) -> AuthUser:
    doc = await _UserDoc.get(PydanticObjectId(ctx.user_id))
    if doc is None:
        raise NotFound("user", ctx.user_id)
    if full_name is not None:
        doc.full_name = full_name
    if avatar is not None:
        doc.avatar = avatar
    if status is not None:
        doc.status = status
    await doc.save()
    return _to_domain(doc)


async def set_active_workspace(ctx: RequestContext, workspace_id: str) -> AuthUser:
    if not workspace_id:
        raise ValidationError("workspace_id.required", "workspace_id required")
    doc = await _UserDoc.get(PydanticObjectId(ctx.user_id))
    if doc is None:
        raise NotFound("user", ctx.user_id)
    if not any(m.workspace == workspace_id for m in doc.workspaces):
        raise Forbidden(
            "workspace.not_a_member",
            "You are not a member of that workspace.",
        )
    doc.active_workspace = workspace_id
    await doc.save()
    return _to_domain(doc)


async def set_avatar_path(ctx: RequestContext, avatar_path: str) -> AuthUser:
    """Persist the avatar URL after the router writes the file to disk."""
    return await update_profile(ctx, avatar=avatar_path)


async def get_home_pocket_id(user_id: str) -> str | None:
    """Return the user's persisted ``home_pocket_id``, or None if unset.

    Takes a plain ``user_id`` (not a ``RequestContext``) so the pockets
    service can resolve the home pocket without minting a context. Raises
    ``NotFound`` when the user record is missing.
    """
    doc = await _UserDoc.get(PydanticObjectId(user_id))
    if doc is None:
        raise NotFound("user", user_id)
    return doc.home_pocket_id


async def member_workspace(user_id: str, workspace_id: str | None = None) -> str | None:
    """The workspace an ACTIVE user may act in, or None.

    ``workspace_id`` when the user is still a member of it; with no
    ``workspace_id``, the user's ``active_workspace`` when they are a member of
    that. None for an unknown or inactive user, a malformed id, or no membership,
    so callers outside a request (the public MCP endpoint) fail closed.
    """
    try:
        doc = await _UserDoc.get(PydanticObjectId(user_id))
    except Exception:
        return None
    if doc is None or not doc.is_active:
        return None
    target = workspace_id or doc.active_workspace
    if target and any(m.workspace == target for m in doc.workspaces):
        return target
    return None


async def get_active_workspace(user_id: str) -> str | None:
    """Return the user's ``active_workspace`` id, or None if unset.

    Takes a plain ``user_id`` (not a ``RequestContext``) so callers outside the
    HTTP request cycle — notably the Web Cursor terminal WebSocket, which only
    holds the ``user_id`` decoded from a ws_ticket — can resolve the caller's
    workspace without minting a context. This is the same membership field the
    ``request_context`` dependency reads (``user.active_workspace``); exposing it
    here keeps ``models.user`` reads inside the auth entity (Rule 2). Returns
    None when the user has no active workspace so the caller can fail closed.
    """
    doc = await _UserDoc.get(PydanticObjectId(user_id))
    if doc is None:
        raise NotFound("user", user_id)
    return doc.active_workspace


async def claim_home_pocket_id(user_id: str, new_pocket_id: str, *, expected: str | None) -> bool:
    """Atomically set ``home_pocket_id`` to ``new_pocket_id`` — but only if
    it still holds ``expected``. Returns ``True`` when the swap took.

    This is a compare-and-swap, not a plain write. It closes the
    first-login provision race: two concurrent ``ensure_home_pocket`` calls
    for the same new user can both read ``home_pocket_id is None`` and both
    insert a pocket. The CAS lets exactly one of them commit its id — the
    loser sees ``False``, re-reads, and adopts the winner's pocket.

    ``expected`` is the value the caller read before provisioning:
    ``None`` for a genuine first provision (a Mongo ``{field: null}``
    filter matches both an explicit ``null`` and an absent field), or the
    stale id when re-provisioning after the previous home pocket was
    deleted. The single ``find_one_and_update`` mirrors the atomic-claim
    pattern in ``tasks/service.py``.

    Raises ``NotFound`` when the user record is missing entirely.
    """
    collection = _UserDoc.get_pymongo_collection()
    updated = await collection.find_one_and_update(
        {"_id": PydanticObjectId(user_id), "home_pocket_id": expected},
        {"$set": {"home_pocket_id": new_pocket_id}},
        return_document=True,  # mongomock + pymongo accept bool: True == AFTER
    )
    if updated is not None:
        return True
    # The CAS didn't match. Either the user is gone, or another writer
    # already moved home_pocket_id off ``expected`` — disambiguate so a
    # missing user still surfaces as NotFound.
    exists = await collection.find_one({"_id": PydanticObjectId(user_id)}, projection={"_id": 1})
    if exists is None:
        raise NotFound("user", user_id)
    return False


async def suggest_workspace_members(workspace_id: str, q: str, *, limit: int = 8) -> list[dict]:
    """Return up to ``limit`` workspace members matching ``q`` against
    full_name / email. Used by the chat ``/mentions/suggest`` endpoint."""
    query: dict = {"workspaces.workspace": workspace_id}
    if q:
        pattern = re.escape(q)  # literal substring: no injection, no ReDoS
        query["$or"] = [
            {"full_name": {"$regex": pattern, "$options": "i"}},
            {"email": {"$regex": pattern, "$options": "i"}},
        ]
    docs = await _UserDoc.find(query).limit(limit).to_list()
    return [
        {
            "type": "user",
            "id": str(u.id),
            "display_name": u.full_name or u.email,
        }
        for u in docs
    ]


async def resolve_display_names(user_ids: set[str]) -> dict[str, str]:
    """Batch-resolve a set of user ids → display names in one query.

    Name preference: ``full_name`` → ``email`` → the id. A non-ObjectId id
    (an agent name, or a sentinel like ``"external_action"`` /
    ``"admin_action"``) is skipped, and an id with no matching user simply
    isn't in the returned map — in both cases the caller's ``.get(id, id)``
    fallback keeps the raw id. Resolves across the whole user set, not just
    current members, so a proposer who has since left still renders as a
    name. Callers (e.g. the Mission Control façade) route through here so the
    façade layer never touches the Beanie user model directly.
    """
    object_ids: list[PydanticObjectId] = []
    for uid in user_ids:
        try:
            object_ids.append(PydanticObjectId(uid))
        except Exception:
            continue
    if not object_ids:
        return {}
    docs = await _UserDoc.find({"_id": {"$in": object_ids}}).to_list()
    return {
        str(u.id): ((u.full_name or "").strip() or (u.email or "").strip() or str(u.id))
        for u in docs
    }


#: Longest avatar URL an anonymous card carries; anything longer is dropped.
_MAX_PUBLIC_AVATAR_URL = 2048


def _public_avatar_url(raw: str | None) -> str | None:
    """``raw`` when it is an absolute http(s) URL with a host, else ``None``."""
    url = (raw or "").strip()
    if not url or len(url) > _MAX_PUBLIC_AVATAR_URL or any(c.isspace() for c in url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    return url


async def resolve_public_identities(user_ids: set[str]) -> dict[str, PublicIdentity]:
    """Batch-resolve user ids -> what an ANONYMOUS viewer may see, in one query:
    the trimmed ``full_name`` and, when it is an absolute http(s) URL, the
    avatar (see ``PublicIdentity``). A user with no name, a non-ObjectId id and
    an unknown id are all absent from the map; the email is never a fallback,
    because the caller puts this on a public page."""
    object_ids: list[PydanticObjectId] = []
    for uid in user_ids:
        try:
            object_ids.append(PydanticObjectId(uid))
        except Exception:
            continue
    if not object_ids:
        return {}
    docs = await _UserDoc.find({"_id": {"$in": object_ids}}).to_list()
    return {
        str(u.id): PublicIdentity(name=name, avatar_url=_public_avatar_url(u.avatar))
        for u in docs
        if (name := (u.full_name or "").strip())
    }


async def resolve_identities(user_ids: set[str]) -> dict[str, UserIdentity]:
    """Batch-resolve user ids → the name AND avatar a message header needs.

    :func:`resolve_display_names`' sibling, for the surfaces that put a face next
    to the name (the Paw Bar concierge thread attributes each takeover reply to
    the teammate who typed it). Kept separate rather than widening that function's
    return type, because a dozen callers already read it as a plain str map.

    Same tolerances: a non-ObjectId id is skipped, an id with no matching user is
    simply absent from the map, and the caller decides what an absence renders as.
    Unlike ``resolve_display_names`` the name here falls back to the EMPTY string
    rather than the raw id — an unresolvable author on a message header should
    read as anonymous, not as a 24-character hex string in the sender slot.

    ``avatar`` is stored as the app serves it (an ``/uploads/...`` path for an
    uploaded picture, an absolute URL for an OAuth one). Clients resolve it the
    same way they resolve their own profile picture; nothing here rewrites it.
    """
    object_ids: list[PydanticObjectId] = []
    for uid in user_ids:
        try:
            object_ids.append(PydanticObjectId(uid))
        except Exception:
            continue
    if not object_ids:
        return {}
    docs = await _UserDoc.find({"_id": {"$in": object_ids}}).to_list()
    return {
        str(u.id): UserIdentity(
            id=str(u.id),
            name=(u.full_name or "").strip() or (u.email or "").strip(),
            avatar=(u.avatar or "").strip(),
        )
        for u in docs
    }


__all__ = [
    "PublicIdentity",
    "UserIdentity",
    "claim_home_pocket_id",
    "get_home_pocket_id",
    "get_profile",
    "resolve_display_names",
    "resolve_public_identities",
    "set_active_workspace",
    "set_avatar_path",
    "suggest_workspace_members",
    "update_profile",
]
