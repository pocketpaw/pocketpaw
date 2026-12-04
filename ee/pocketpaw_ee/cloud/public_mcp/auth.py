# Bearer-token checks for the public MCP endpoint (the resource-server side).
#
# A caller presents a ``ppat_`` access token from our OAuth server. It is accepted
# only when the stored record is live, was issued FOR this resource
# (``record.resource == mcp_resource_url()``), names a user, and carries the scope
# the endpoint needs. Fields the OAuth server adds later (``resource``, ``scopes``,
# ``user_id``, ``workspace_id``) are read defensively in ``_claims`` and nowhere
# else. Refusals are 401 (with the RFC 9728 ``resource_metadata`` challenge) or 403
# naming the missing scope. Token values never reach a log line or a response.

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from starlette.responses import JSONResponse

from pocketpaw_ee.cloud._core.public_url import public_base_url

logger = logging.getLogger(__name__)

SCOPE_READ = "sites:read"
SCOPES_SUPPORTED = ["sites:read", "sites:write", "sites:publish"]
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
        "resource_name": "Paw Sites",
    }


@dataclass(frozen=True)
class PublicMcpContext:
    user_id: str
    workspace_id: str
    client_id: str
    scopes: frozenset[str]


def unauthorized(description: str = "A valid access token is required.") -> JSONResponse:
    return JSONResponse(
        {"error": "invalid_token", "error_description": description},
        status_code=401,
        headers={
            "WWW-Authenticate": (
                f'Bearer resource_metadata="{resource_metadata_url()}", scope="{SCOPE_READ}"'
            )
        },
    )


def forbidden(scope: str) -> JSONResponse:
    return JSONResponse(
        {
            "error": "insufficient_scope",
            "error_description": f"This token is missing the {scope} scope.",
            "scope": scope,
        },
        status_code=403,
        headers={
            "WWW-Authenticate": (
                f'Bearer error="insufficient_scope", scope="{scope}", '
                f'resource_metadata="{resource_metadata_url()}"'
            )
        },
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


async def _user_workspace(user_id: str) -> str | None:
    """The active user's current workspace, or None."""
    from pocketpaw_ee.cloud.models.user import User

    try:
        user = await User.get(user_id)
    except Exception:
        logger.debug("public mcp: user lookup failed", exc_info=True)
        return None
    if user is None or not getattr(user, "is_active", False):
        return None
    return getattr(user, "active_workspace", None) or None


async def authenticate(
    authorization: str | None, needed_scope: str = SCOPE_READ
) -> PublicMcpContext | JSONResponse:
    """Resolve an ``Authorization`` header to a context, or the refusal to send."""
    if not authorization or not authorization.startswith("Bearer "):
        return unauthorized()
    token = authorization.removeprefix("Bearer ").strip()
    if not token.startswith("ppat_"):
        return unauthorized()

    from pocketpaw.api.oauth2.server import get_oauth_server

    try:
        record = get_oauth_server().verify_access_token(token)
    except Exception:
        logger.warning("public mcp: token verification raised", exc_info=True)
        record = None
    if record is None:
        return unauthorized()

    resource, user_id, workspace_id, scopes = _claims(record)
    if resource != mcp_resource_url():
        return unauthorized("This token was not issued for this resource.")
    if not user_id:
        return unauthorized()
    if needed_scope not in scopes:
        return forbidden(needed_scope)

    workspace_id = workspace_id or await _user_workspace(str(user_id))
    if not workspace_id:
        return unauthorized("The token's user has no workspace.")
    return PublicMcpContext(
        user_id=str(user_id),
        workspace_id=str(workspace_id),
        client_id=str(getattr(record, "client_id", "") or ""),
        scopes=scopes,
    )
