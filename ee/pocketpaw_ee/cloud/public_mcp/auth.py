# Bearer-token checks for the public MCP endpoint (the resource-server side).
#
# A caller presents a ``ppat_`` access token from our OAuth server. It is accepted
# only when the stored record is live, was issued FOR this resource
# (``record.resource == mcp_resource_url()``), names a user, and carries the scope
# the endpoint needs (any read scope in ``ENDPOINT_SCOPES``; a 401 names the read
# scopes ``MCP_READ_SCOPES``). The scope lists are the sites scopes plus the catalog's
# (``catalog.public_scopes()``). Fields the OAuth server adds later (``resource``,
# ``scopes``, ``user_id``, ``workspace_id``) are read defensively in ``_claims``
# and nowhere else. The workspace is the token's ``workspace_id`` or the user's current one,
# and either way the user must be active and still a member (checked through the
# auth service on every request). Refusals are 401 (with the RFC 9728
# ``resource_metadata`` challenge) or 403 naming the missing scope, each logged to
# the audit logger with a fixed reason. ``www_authenticate`` builds the one
# ``insufficient_scope`` challenge both the 403 and an in-call step-up carry.
# Token values never reach a log line or a response.

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from starlette.responses import JSONResponse

from pocketpaw.api.oauth2.models import MCP_READ_SCOPES, MCP_SCOPES, SITES_SCOPES
from pocketpaw_ee.cloud import catalog
from pocketpaw_ee.cloud._core.public_url import public_base_url
from pocketpaw_ee.cloud.public_mcp.results import clean

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("pocketpaw_ee.cloud.public_mcp.audit")

SCOPE_READ = "sites:read"
# Any one of these opens the endpoint; each tool then needs its own (server.TOOL_SCOPES).
ENDPOINT_SCOPES = frozenset(
    {SCOPE_READ}
    | {cmd.scope for cmd in catalog.for_door("public") if cmd.effect == "read" and cmd.scope}
)
SCOPES_SUPPORTED = [s for s in MCP_SCOPES if s in {*SITES_SCOPES, *catalog.public_scopes()}]
PRM_PATH = "/.well-known/oauth-protected-resource/mcp"


def mcp_resource_url() -> str:
    """The canonical resource identifier tokens must be bound to."""
    return f"{public_base_url()}/mcp"


def resource_metadata_url() -> str:
    return f"{public_base_url()}{PRM_PATH}"


def protected_resource_metadata() -> dict[str, Any]:
    """RFC 9728 document. The issuer is assumed to be the public API origin."""
    return {
        "resource": mcp_resource_url(),
        "authorization_servers": [public_base_url()],
        "scopes_supported": SCOPES_SUPPORTED,
        "bearer_methods_supported": ["header"],
        "resource_name": "Paw OS",
    }


@dataclass(frozen=True)
class PublicMcpContext:
    user_id: str
    workspace_id: str
    client_id: str
    scopes: frozenset[str]


def refuse(status: int, reason: str, client_id: str = "") -> None:
    client = clean(client_id, 80) or "-"
    audit_logger.info("public_mcp refused status=%s reason=%s client=%s", status, reason, client)


def unauthorized(description: str = "A valid access token is required.") -> JSONResponse:
    return JSONResponse(
        {"error": "invalid_token", "error_description": description},
        status_code=401,
        headers={
            "WWW-Authenticate": (
                f'Bearer resource_metadata="{resource_metadata_url()}", '
                f'scope="{" ".join(MCP_READ_SCOPES)}"'
            )
        },
    )


def www_authenticate(scope: str) -> str:
    """The step-up challenge naming the scope a call needs (RFC 6750 section 3)."""
    return (
        f'Bearer error="insufficient_scope", scope="{scope}", '
        f'resource_metadata="{resource_metadata_url()}"'
    )


def forbidden(scope: str) -> JSONResponse:
    return JSONResponse(
        {
            "error": "insufficient_scope",
            "error_description": f"This token is missing the {scope} scope.",
            "scope": scope,
        },
        status_code=403,
        headers={"WWW-Authenticate": www_authenticate(scope)},
    )


def _claims(record: Any) -> tuple[str | None, str | None, str | None, frozenset[str]]:
    """(resource, user_id, workspace_id, scopes) off a token record, tolerating
    records that predate the fields."""
    resource = getattr(record, "resource", None)
    user_id = getattr(record, "user_id", None)
    workspace_id = getattr(record, "workspace_id", None)
    scopes = getattr(record, "scopes", None)
    if isinstance(scopes, str):
        scopes = scopes.split()
    if not scopes:
        scopes = (getattr(record, "scope", "") or "").split()
    return resource, user_id, workspace_id, frozenset(scopes)


async def _user_workspace(user_id: str, workspace_id: str | None) -> str | None:
    """The workspace this active user may read, or None (see ``auth.service``)."""
    from pocketpaw_ee.cloud.auth import service as auth_service

    try:
        return await auth_service.member_workspace(user_id, workspace_id)
    except Exception:
        logger.debug("public mcp: membership lookup failed", exc_info=True)
        return None


async def authenticate(
    authorization: str | None, needed_scope: str = SCOPE_READ
) -> PublicMcpContext | JSONResponse:
    """Resolve an ``Authorization`` header to a context, or the refusal to send.

    ``needed_scope`` is the scope a refusal names; for the endpoint default a
    token holding any of ``ENDPOINT_SCOPES`` passes."""
    if not authorization or not authorization.startswith("Bearer "):
        refuse(401, "no_token")
        return unauthorized()
    token = authorization.removeprefix("Bearer ").strip()
    if not token.startswith("ppat_"):
        refuse(401, "not_an_access_token")
        return unauthorized()

    from pocketpaw.api.oauth2.server import get_oauth_server

    try:
        record = get_oauth_server().verify_access_token(token)
    except Exception:
        logger.warning("public mcp: token verification raised", exc_info=True)
        record = None
    if record is None:
        refuse(401, "unknown_or_expired_token")
        return unauthorized()

    client_id = str(getattr(record, "client_id", "") or "")
    resource, user_id, workspace_id, scopes = _claims(record)
    if resource != mcp_resource_url():
        refuse(401, "wrong_resource", client_id)
        return unauthorized("This token was not issued for this resource.")
    if not user_id:
        refuse(401, "no_user", client_id)
        return unauthorized()
    allowed = ENDPOINT_SCOPES if needed_scope == SCOPE_READ else {needed_scope}
    if not allowed & scopes:
        refuse(403, "missing_scope", client_id)
        return forbidden(needed_scope)

    workspace = await _user_workspace(str(user_id), workspace_id)
    if not workspace:
        refuse(401, "not_an_active_member", client_id)
        return unauthorized("The token's user no longer has access to this workspace.")
    return PublicMcpContext(
        user_id=str(user_id), workspace_id=str(workspace), client_id=client_id, scopes=scopes
    )
