# OAuth2 router: authorize, consent, token, revoke (under /api/v1), plus the
# RFC 8414 discovery document at the host root (``well_known_router``).
#
# The issuer is POCKETPAW_PUBLIC_BASE_URL with the same default and trimming as
# ee's ``pocketpaw_ee.cloud._core.public_url.public_base_url()`` (OSS core may not
# import ee), so it equals the base the /mcp protected-resource metadata names.
# The same ``_issuer()`` feeds the metadata ``issuer`` and the RFC 9207 ``iss`` on every
# authorize redirect, so the two always match. ``resource`` (RFC 8707) rides the
# consent form into the auth code; its hidden input only renders when set, so the
# desktop consent page is unchanged. Every reflected value on the consent page is
# HTML-escaped.
#
# Consent needs a signed-in principal: the instance owner (``full_access``: the
# dashboard session, master token or genuine localhost) or a cloud user resolved
# by the EE auth bridge. API keys and OAuth tokens cannot consent. Only a
# full-access principal (the owner, or an EE platform superuser, which the bridge
# marks full_access) may grant an unbound token or any non-``sites:*`` scope;
# anyone else may only grant ``sites:*`` scopes bound to ``<issuer>/mcp`` and
# gets a 403 page otherwise. The page
# carries a CSRF token (HMAC over the principal and every form field, 10 min
# TTL, single use) that the POST must return. Unknown client or unregistered
# redirect_uri never redirects; it renders an error page. The consenting user's
# id and active workspace are stamped on the code and from there on the tokens.
#
# /oauth/token and /oauth/revoke take JSON (the desktop client) or
# application/x-www-form-urlencoded (RFC 6749 clients such as MCP hosts). A
# request that is form-encoded or carries ``resource`` gets RFC 6749 errors
# (``{"error", "error_description"}``); plain JSON keeps ``{"detail": ...}``.
# Repeated form parameters are ``invalid_request``; every grant failure shares
# one generic ``invalid_grant`` description. RFC refreshes must name the client.

from __future__ import annotations

import hashlib
import hmac
import html
import logging
import os
import secrets
import time
from typing import NamedTuple
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import ValidationError

from pocketpaw.api.oauth2.models import SITES_SCOPES
from pocketpaw.api.v1.schemas.oauth2 import RevokeRequest, TokenRequest

logger = logging.getLogger(__name__)

router = APIRouter(tags=["OAuth2"])
# Mounted at the host root (no /api/v1 prefix) by mount_v1_routers.
well_known_router = APIRouter(tags=["OAuth2"])


def _issuer(request: Request) -> str:
    """The authorization server's issuer: the public origin, no trailing slash."""
    # Mirrors public_base_url(); keep the default in step with it.
    base = os.environ.get("POCKETPAW_PUBLIC_BASE_URL", "http://localhost:8888").strip().rstrip("/")
    # ponytail: an explicitly blank env var falls back to the request origin.
    return base or str(request.base_url).rstrip("/")


@well_known_router.get("/.well-known/oauth-authorization-server")
async def authorization_server_metadata(request: Request):
    """RFC 8414 authorization server metadata."""
    issuer = _issuer(request)
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/api/v1/oauth/authorize",
        "token_endpoint": f"{issuer}/api/v1/oauth/token",
        "revocation_endpoint": f"{issuer}/api/v1/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": list(SITES_SCOPES),
        "authorization_response_iss_parameter_supported": True,
    }


_CONSENT_HTML = """<!DOCTYPE html>
<html><head><title>PocketPaw Authorization</title>
<style>
body {{ font-family: system-ui; max-width: 480px; margin: 40px auto; padding: 20px; }}
.btn {{ padding: 10px 24px; border: none; border-radius: 6px; cursor: pointer; font-size: 16px; }}
.allow {{ background: #2563eb; color: white; }} .allow:hover {{ background: #1d4ed8; }}
.deny {{ background: #e5e7eb; color: #374151; margin-left: 12px; }}
h2 {{ margin-bottom: 8px; }}
.scopes {{ background: #f3f4f6; padding: 12px; border-radius: 8px; margin: 16px 0; }}
.scope {{ display: inline-block; background: #dbeafe; padding: 4px 8px;
  border-radius: 4px; margin: 2px; font-size: 14px; }}
</style></head><body>
<h2>Authorize {client_name}</h2>
<p>This app wants to access your PocketPaw instance.</p>
<div class="scopes"><strong>Requested permissions:</strong><br>{scope_badges}</div>
<form method="POST" action="/api/v1/oauth/authorize/consent">
<input type="hidden" name="csrf_token" value="{csrf_token}">
<input type="hidden" name="client_id" value="{client_id}">
<input type="hidden" name="redirect_uri" value="{redirect_uri}">
<input type="hidden" name="scope" value="{scope}">
<input type="hidden" name="code_challenge" value="{code_challenge}">
<input type="hidden" name="code_challenge_method" value="{code_challenge_method}">
<input type="hidden" name="state" value="{state}">{resource_input}
<button type="submit" name="action" value="allow" class="btn allow">Allow</button>
<button type="submit" name="action" value="deny" class="btn deny">Deny</button>
</form></body></html>"""


_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_CSRF_TTL = 600
# ponytail: per-process single-use set; multiple workers need a shared store.
_used_csrf: dict[str, int] = {}


class _Who(NamedTuple):
    key: str  # CSRF binding
    user_id: str | None
    workspace_id: str | None
    full_access: bool


def _principal(request: Request) -> _Who | None:
    """Who may consent, or None when signed out (or only holding an API key/token)."""
    state = request.state
    full = bool(getattr(state, "full_access", False))
    user_id = getattr(state, "user_id", None)
    ws = getattr(state, "workspace_id", None)
    ws = str(ws) if ws else None
    if user_id and (getattr(state, "ee_user_authenticated", False) or full):
        return _Who(f"user:{user_id}", str(user_id), ws, full)
    if full:
        return _Who("owner", None, ws, True)
    return None


def _grant_allowed(request: Request, who: _Who, scope: str, resource: str | None) -> bool:
    """Non-owners may only grant sites:* scopes bound to this server's /mcp."""
    if who.full_access:
        return True
    scopes = scope.split()
    return (
        resource == f"{_issuer(request)}/mcp"
        and bool(scopes)
        and all(s in SITES_SCOPES for s in scopes)
    )


def _csrf_sig(principal: str, fields: list[str], exp: int, nonce: str) -> str:
    from pocketpaw.config import get_access_token

    msg = "\x1f".join(["oauth-consent", principal, *fields, str(exp), nonce]).encode()
    return hmac.new(get_access_token().encode(), msg, hashlib.sha256).hexdigest()


def _make_csrf(principal: str, fields: list[str]) -> str:
    exp, nonce = int(time.time()) + _CSRF_TTL, secrets.token_urlsafe(16)
    return f"{exp}.{nonce}.{_csrf_sig(principal, fields, exp, nonce)}"


def _check_csrf(token: str, principal: str, fields: list[str]) -> bool:
    try:
        exp_s, nonce, sig = token.split(".", 2)
        exp = int(exp_s)
    except ValueError:
        return False
    now = int(time.time())
    if exp < now or nonce in _used_csrf:
        return False
    if not hmac.compare_digest(sig, _csrf_sig(principal, fields, exp, nonce)):
        return False
    for k in [k for k, v in _used_csrf.items() if v < now]:
        del _used_csrf[k]
    _used_csrf[nonce] = exp
    return True


def _page(status: int, title: str, message: str) -> HTMLResponse:
    """A plain error page. Never a redirect: the redirect target is not trusted here."""
    body = (
        f"<!DOCTYPE html><html><head><title>{html.escape(title)}</title></head>"
        f'<body style="font-family: system-ui; max-width: 480px; margin: 40px auto">'
        f"<h2>{html.escape(title)}</h2><p>{html.escape(message)}</p></body></html>"
    )
    return HTMLResponse(body, status_code=status, headers=_NO_STORE)


_SIGNED_OUT = (
    401,
    "Sign in first",
    "Sign in to PocketPaw in this browser, then start the connection again from your app.",
)
_BAD_CLIENT = (400, "Invalid authorization request", "Unknown app or redirect address.")
_NOT_ALLOWED = (
    403,
    "Not allowed",
    "Your account can only connect apps to Paw Sites. Ask the workspace owner for anything else.",
)


@router.get("/oauth/authorize")
async def authorize(
    request: Request,
    client_id: str = Query(...),
    redirect_uri: str = Query(...),
    scope: str = Query("chat sessions"),
    code_challenge: str = Query(...),
    code_challenge_method: str = Query("S256"),
    state: str = Query(""),
    resource: str | None = Query(None),
):
    """Show OAuth2 consent screen for PKCE flow."""
    from pocketpaw.security.rate_limiter import auth_limiter

    client_ip = request.client.host if request.client else "unknown"
    if not auth_limiter.allow(client_ip):
        return JSONResponse(status_code=429, content={"detail": "Too many requests"})

    from pocketpaw.api.oauth2.server import get_oauth_server

    who = _principal(request)
    if who is None:
        return _page(*_SIGNED_OUT)

    server = get_oauth_server()
    client = server.storage.get_client(client_id)
    if client is None or not client.matches_redirect_uri(redirect_uri):
        raise HTTPException(status_code=400, detail="Invalid authorization request")
    if not _grant_allowed(request, who, scope, resource):
        return _page(*_NOT_ALLOWED)
    csrf = _make_csrf(
        who.key,
        [
            client_id,
            redirect_uri,
            scope,
            code_challenge,
            code_challenge_method,
            state,
            resource or "",
        ],
    )

    esc = html.escape
    scope_badges = " ".join(f'<span class="scope">{esc(s)}</span>' for s in scope.split())

    page = _CONSENT_HTML.format(
        client_name=esc(client.client_name),
        client_id=esc(client_id),
        redirect_uri=esc(redirect_uri),
        scope=esc(scope),
        scope_badges=scope_badges,
        code_challenge=esc(code_challenge),
        code_challenge_method=esc(code_challenge_method),
        state=esc(state),
        csrf_token=esc(csrf),
        resource_input=(
            ""
            if resource is None
            else f'\n<input type="hidden" name="resource" value="{esc(resource)}">'
        ),
    )
    return HTMLResponse(page, headers=_NO_STORE)


@router.post("/oauth/authorize/consent")
async def authorize_consent(request: Request):
    """Process consent form submission."""
    from pocketpaw.security.rate_limiter import auth_limiter

    client_ip = request.client.host if request.client else "unknown"
    if not auth_limiter.allow(client_ip):
        return JSONResponse(status_code=429, content={"detail": "Too many requests"})

    from pocketpaw.api.oauth2.server import get_oauth_server

    form = await request.form()
    action = form.get("action", "deny")

    client_id = str(form.get("client_id", ""))
    redirect_uri = str(form.get("redirect_uri", ""))
    scope = str(form.get("scope", ""))
    code_challenge = str(form.get("code_challenge", ""))
    code_challenge_method = str(form.get("code_challenge_method", "S256"))
    state = str(form.get("state", ""))
    raw_resource = form.get("resource")
    resource = None if raw_resource is None else str(raw_resource)
    iss = _issuer(request)

    who = _principal(request)
    if who is None:
        return _page(*_SIGNED_OUT)
    server = get_oauth_server()
    client = server.storage.get_client(client_id)
    if client is None or not client.matches_redirect_uri(redirect_uri):
        return _page(*_BAD_CLIENT)
    if not _grant_allowed(request, who, scope, resource):
        return _page(*_NOT_ALLOWED)
    fields = [
        client_id,
        redirect_uri,
        scope,
        code_challenge,
        code_challenge_method,
        state,
        resource or "",
    ]
    if not _check_csrf(str(form.get("csrf_token", "")), who.key, fields):
        return _page(403, "Request expired", "Reload the authorization page and try again.")

    if action != "allow":
        params = {"error": "access_denied"}
        if state:
            params["state"] = state
        params["iss"] = iss
        return RedirectResponse(f"{redirect_uri}?{urlencode(params)}", status_code=302)

    code, error = server.authorize(
        client_id=client_id,
        redirect_uri=redirect_uri,
        scope=scope,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        resource=resource,
        user_id=who.user_id,
        workspace_id=who.workspace_id,
    )

    if error:
        params = {"error": error}
        if state:
            params["state"] = state
        params["iss"] = iss
        return RedirectResponse(f"{redirect_uri}?{urlencode(params)}", status_code=302)

    params = {"code": code}
    if state:
        params["state"] = state
    params["iss"] = iss
    return RedirectResponse(f"{redirect_uri}?{urlencode(params)}", status_code=302)


_FORM = "application/x-www-form-urlencoded"
# Internal error strings -> RFC 6749 section 5.2 codes.
_GRANT_DESCRIPTION = "The grant is invalid, expired, revoked, or was issued to another client."
_GRANT_ERRORS = {
    "invalid_code",
    "code_already_used",
    "code_expired",
    "client_mismatch",
    "redirect_uri_mismatch",
    "invalid_code_verifier",
    "invalid_refresh_token",
}


def _oauth_error(error: str, description: str = "") -> JSONResponse:
    """RFC 6749 error response. ``invalid_client`` is 401, the rest 400."""
    if error in _GRANT_ERRORS:
        # One generic text: distinct reasons would be a code/token validity oracle.
        error, description = "invalid_grant", _GRANT_DESCRIPTION
    content = {"error": error}
    if description:
        content["error_description"] = description
    return JSONResponse(
        status_code=401 if error == "invalid_client" else 400,
        content=content,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


class _DuplicateParam(Exception):
    """A form-encoded request repeated a parameter (RFC 6749 3.1: invalid_request)."""


async def _read_body(request: Request) -> tuple[dict, bool]:
    """Return (fields, is_form). JSON parse failures raise FastAPI's usual 422."""
    if request.headers.get("content-type", "").split(";")[0].strip() == _FORM:
        form = await request.form()
        items = form.multi_items()
        if len({k for k, _ in items}) != len(items):
            raise _DuplicateParam
        return {k: str(v) for k, v in items}, True
    try:
        data = await request.json()
    except ValueError:
        raise RequestValidationError(
            [{"type": "json_invalid", "loc": ("body", 0), "msg": "JSON decode error"}]
        )
    if not isinstance(data, dict):
        raise RequestValidationError(
            [{"type": "model_type", "loc": ("body",), "msg": "Input should be an object"}]
        )
    return data, False


def _validate(model, data: dict):
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        errors = exc.errors(include_url=False)
        for err in errors:
            err["loc"] = ("body", *err["loc"])
        raise RequestValidationError(errors)


@router.post(
    "/oauth/token",
    openapi_extra={
        "requestBody": {
            "content": {
                "application/json": {"schema": TokenRequest.model_json_schema()},
                _FORM: {"schema": TokenRequest.model_json_schema()},
            }
        }
    },
)
async def token_exchange(request: Request):
    """Exchange authorization code or refresh token for access token."""
    from pocketpaw.api.oauth2.server import get_oauth_server

    try:
        data, is_form = await _read_body(request)
    except _DuplicateParam:
        return _oauth_error("invalid_request", "duplicate parameter")
    if is_form or data.get("resource") is not None:
        return _oauth_token(data)
    body = _validate(TokenRequest, data)

    server = get_oauth_server()

    if body.grant_type == "authorization_code":
        if not body.code or not body.code_verifier or not body.client_id:
            raise HTTPException(
                status_code=400,
                detail="code, code_verifier, and client_id are required",
            )
        result, error = server.exchange(
            code=body.code,
            client_id=body.client_id,
            code_verifier=body.code_verifier,
            redirect_uri=body.redirect_uri or "",
            resource=body.resource,
        )
    elif body.grant_type == "refresh_token":
        if not body.refresh_token:
            raise HTTPException(status_code=400, detail="refresh_token is required")
        result, error = server.refresh(
            body.refresh_token, resource=body.resource, client_id=body.client_id
        )
    else:
        raise HTTPException(status_code=400, detail="Unsupported grant_type")

    if error:
        raise HTTPException(status_code=400, detail=error)

    return result


def _oauth_token(data: dict) -> JSONResponse:
    """The token endpoint for RFC 6749 clients: same grants, RFC error shape."""
    from pocketpaw.api.oauth2.server import get_oauth_server

    server = get_oauth_server()
    grant_type = data.get("grant_type")
    resource = data.get("resource")
    if grant_type == "authorization_code":
        missing = [k for k in ("code", "code_verifier", "client_id") if not data.get(k)]
        if missing:
            return _oauth_error("invalid_request", f"missing {', '.join(missing)}")
        result, error = server.exchange(
            code=str(data["code"]),
            client_id=str(data["client_id"]),
            code_verifier=str(data["code_verifier"]),
            redirect_uri=str(data.get("redirect_uri") or ""),
            resource=None if resource is None else str(resource),
        )
    elif grant_type == "refresh_token":
        missing = [k for k in ("refresh_token", "client_id") if not data.get(k)]
        if missing:
            return _oauth_error("invalid_request", f"missing {', '.join(missing)}")
        result, error = server.refresh(
            str(data["refresh_token"]),
            resource=None if resource is None else str(resource),
            client_id=str(data["client_id"]),
        )
    elif not grant_type:
        return _oauth_error("invalid_request", "missing grant_type")
    else:
        return _oauth_error("unsupported_grant_type")

    if error:
        return _oauth_error(error)
    return JSONResponse(result, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


@router.post(
    "/oauth/revoke",
    openapi_extra={
        "requestBody": {
            "content": {
                "application/json": {"schema": RevokeRequest.model_json_schema()},
                _FORM: {"schema": RevokeRequest.model_json_schema()},
            }
        }
    },
)
async def revoke_token(request: Request):
    """Revoke an access or refresh token (RFC 7009 for form-encoded requests)."""
    from pocketpaw.api.oauth2.server import get_oauth_server

    try:
        data, is_form = await _read_body(request)
    except _DuplicateParam:
        return _oauth_error("invalid_request", "duplicate parameter")
    if is_form:
        if not data.get("token"):
            return _oauth_error("invalid_request", "missing token")
        token = data["token"]
    else:
        token = _validate(RevokeRequest, data).token

    server = get_oauth_server()
    revoked = server.revoke(token)
    return {"revoked": revoked}
