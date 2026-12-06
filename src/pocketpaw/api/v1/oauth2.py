# OAuth2 router: register, authorize, consent, token, revoke (under /api/v1),
# plus the RFC 8414 discovery document at the host root (``well_known_router``).
#
# The issuer is ``pocketpaw.public_url.public_base_url()`` (blank counts as
# unset); it feeds the metadata ``issuer`` and the RFC 9207 ``iss`` on every
# authorize redirect. ``resource`` (RFC 8707) rides the consent form into the code.
#
# Clients come from ``resolve_client``: built-in (desktop), self-registered via
# ``POST /oauth/register`` (RFC 7591, public, per-IP limited by
# POCKETPAW_OAUTH_DCR_PER_HOUR) or a CIMD https URL. DCR/CIMD clients are
# untrusted: ``resource`` must be ``<issuer>/mcp``, only ``sites:*`` and
# ``growth:*`` scopes (``MCP_SCOPES``), a missing scope means the read scopes
# (``MCP_READ_SCOPES``; writes only when asked for by name), and consent marks them unverified
# with the redirect host (DCR) or document domain (CIMD). Each registration is
# audited (client_id, IP bucket, name length), never the metadata itself.
#
# Consent needs a signed-in principal: the owner (``full_access``) or a cloud
# user from the EE auth bridge. Non-full-access users may only grant MCP scopes
# bound to ``<issuer>/mcp``. The page carries a single-use HMAC CSRF token
# over the principal and every field.
#
# MCP requests (``resource == <issuer>/mcp``) get three extras through optional
# ``pocketpaw.auth`` provider hooks (``_auth_hook``; core never imports EE):
#   * signed out: a redirect to ``sign_in_url`` with the authorize URL as a
#     relative return-to (``safe_return_to``), instead of the 401 page;
#   * a workspace picker over ``member_workspaces``. The offered set is in the CSRF
#     fields, the chosen one must be in it and is re-checked for membership on
#     POST, then bound into the code (``workspace_id``). A user with none is
#     offered "new", which on Allow calls ``ensure_personal_workspace``;
#   * plain-words scope lines (``SCOPE_WORDS``).
# Without the hooks (OSS) the consent keeps the session's workspace as before; a
# failed lookup is a 503 "try again" page. A control character in any bound field
# is a 400 at both routes. Desktop and other non-MCP flows are unchanged.
# An unknown client or redirect_uri renders an error page, never a redirect.
# Every reflected value is HTML-escaped.
#
# /oauth/token and /oauth/revoke take JSON (desktop) or form-encoded RFC 6749
# requests; form or ``resource``-carrying requests get RFC errors. Grant failures
# share one generic ``invalid_grant``; codes and tokens are bound to their client.

from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import logging
import os
import re
import secrets
import time
from typing import NamedTuple
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import ValidationError

from pocketpaw.api.oauth2.clients import InvalidMetadata, resolve_client, validate_metadata
from pocketpaw.api.oauth2.models import MCP_READ_SCOPES, MCP_SCOPES, OAuthClient
from pocketpaw.api.v1.schemas.oauth2 import RevokeRequest, TokenRequest
from pocketpaw.public_url import DEFAULT_PUBLIC_BASE_URL, public_base_url

logger = logging.getLogger(__name__)

router = APIRouter(tags=["OAuth2"])
# Mounted at the host root (no /api/v1 prefix) by mount_v1_routers.
well_known_router = APIRouter(tags=["OAuth2"])


def _issuer(request: Request) -> str:
    """The authorization server's issuer: the public origin, no trailing slash."""
    # A blank value counts as unset: never fall back to the Host header, which the
    # caller picks.
    base = public_base_url()
    return base or DEFAULT_PUBLIC_BASE_URL


@well_known_router.get("/.well-known/oauth-authorization-server")
async def authorization_server_metadata(request: Request):
    """RFC 8414 authorization server metadata."""
    issuer = _issuer(request)
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/api/v1/oauth/authorize",
        "token_endpoint": f"{issuer}/api/v1/oauth/token",
        "revocation_endpoint": f"{issuer}/api/v1/oauth/revoke",
        "registration_endpoint": f"{issuer}/api/v1/oauth/register",
        "client_id_metadata_document_supported": True,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": list(MCP_SCOPES),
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
<h2>Authorize {client_name}</h2>{unverified}
<p>This app wants to access your PocketPaw instance.</p>
<div class="scopes"><strong>Requested permissions:</strong><br>{scope_badges}</div>
<form method="POST" action="/api/v1/oauth/authorize/consent">
<input type="hidden" name="csrf_token" value="{csrf_token}">
<input type="hidden" name="client_id" value="{client_id}">
<input type="hidden" name="redirect_uri" value="{redirect_uri}">
<input type="hidden" name="scope" value="{scope}">
<input type="hidden" name="code_challenge" value="{code_challenge}">
<input type="hidden" name="code_challenge_method" value="{code_challenge_method}">
<input type="hidden" name="state" value="{state}">{resource_input}{picker}
<button type="submit" name="action" value="allow" class="btn allow">Allow</button>
<button type="submit" name="action" value="deny" class="btn deny">Deny</button>
</form></body></html>"""


SCOPE_WORDS = {
    "sites:read": "See your sites",
    "sites:write": "Build and edit your sites",
    "sites:publish": "Publish sites to the web",
    "growth:read": "Read your Growth brands, prospects, drafts and reply cards",
    "growth:write": "Add prospects, drafts and reply cards, and edit who you watch",
    "growth:propose": "Queue outreach for you to approve in Paw OS (nothing sends until you do)",
}
_AUTHORIZE_PATH = "/api/v1/oauth/authorize"


def _auth_hook(name: str):
    """An optional method of the registered ``pocketpaw.auth`` provider, or None."""
    from pocketpaw import _registry

    return getattr(_registry.first("pocketpaw.auth"), name, None)


def safe_return_to(value: str) -> str | None:
    """``value`` when it is a relative URL of this authorize page, else None."""
    if (
        isinstance(value, str)
        and value.startswith(_AUTHORIZE_PATH + "?")
        and "\\" not in value
        and not any(c in value for c in "\r\n")
    ):
        return value
    return None


class _LookupFailed(Exception):
    """The workspace lookup errored: refuse, never guess the user has none."""


_CTL = re.compile(r"[\x00-\x1f\x7f]")


def _has_control(*values: object) -> bool:
    """True when any bound field carries a control character (the CSRF message
    joins fields with \\x1f, so one in a field could shift the others)."""
    return any(isinstance(v, str) and _CTL.search(v) for v in values)


async def _offered_workspaces(user_id: str) -> list[tuple[str, str]] | None:
    """The user's workspaces via the provider hook; None when there is no hook (the
    consent then keeps the session's workspace). Raises ``_LookupFailed`` on error."""
    hook = _auth_hook("member_workspaces")
    if hook is None:
        return None
    try:
        return [(str(i), str(n)) for i, n in await hook(user_id)]
    except Exception as exc:
        logger.warning("oauth consent: workspace lookup failed", exc_info=True)
        raise _LookupFailed from exc


def _picker(offered: list[tuple[str, str]], offered_key: str) -> str:
    esc = html.escape
    hidden = f'\n<input type="hidden" name="workspaces_offered" value="{esc(offered_key)}">'
    if not offered:
        return (
            hidden + '\n<input type="hidden" name="workspace_id" value="new">'
            "\n<p>A personal workspace will be created for your sites.</p>"
        )
    if len(offered) == 1:
        wid, name = offered[0]
        return (
            hidden + f'\n<input type="hidden" name="workspace_id" value="{esc(wid)}">'
            f"\n<p>Workspace: <strong>{esc(name)}</strong></p>"
        )
    options = "".join(f'<option value="{esc(wid)}">{esc(name)}</option>' for wid, name in offered)
    return (
        hidden + '\n<p><label>Workspace: <select name="workspace_id">'
        f"{options}</select></label></p>"
    )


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
    """Non-owners may only grant MCP (sites:*, growth:*) scopes bound to this server's /mcp."""
    if who.full_access:
        return True
    scopes = scope.split()
    return (
        resource == f"{_issuer(request)}/mcp"
        and bool(scopes)
        and all(s in MCP_SCOPES for s in scopes)
    )


def _untrusted_ok(request: Request, client: OAuthClient, scope: str, resource: str | None) -> bool:
    """DCR/CIMD clients: bound to <issuer>/mcp and MCP scopes only, owner or not."""
    if not client.untrusted:
        return True
    scopes = scope.split()
    return (
        resource == f"{_issuer(request)}/mcp"
        and bool(scopes)
        and all(s in MCP_SCOPES for s in scopes)
    )


def _unverified_note(client: OAuthClient, redirect_uri: str) -> str:
    """Consent-page marker for DCR/CIMD clients, naming the host they point at."""
    if not client.untrusted:
        return ""
    if client.registration == "cimd":
        where = f"Its details come from {urlsplit(client.client_id).hostname}."
    else:
        where = f"Allowing sends you back to {urlsplit(redirect_uri).hostname}."
    return (
        "\n<p><strong>Unverified app.</strong> PocketPaw has not checked who runs it. "
        f"{html.escape(where)}</p>"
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
_BAD_REQUEST = (400, "Invalid authorization request", "The request has invalid characters.")
_TRY_AGAIN = (503, "Try again", "PocketPaw couldn't load your workspaces. Try again in a minute.")
_EXPIRED = (403, "Request expired", "Reload the authorization page and try again.")
_NOT_A_MEMBER = (403, "Not allowed", "You are not a member of that workspace.")
_NO_WORKSPACE = (
    403,
    "Could not set up your workspace",
    "Your account could not get a workspace right now. Try again later.",
)
_BAD_CLIENT = (400, "Invalid authorization request", "Unknown app or redirect address.")
_NOT_ALLOWED_CLIENT = (
    403,
    "Not allowed",
    "This app can only ask for Paw Sites access on this server's /mcp endpoint.",
)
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
    scope: str | None = Query(None),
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

    if _has_control(
        client_id, redirect_uri, scope, code_challenge, code_challenge_method, state, resource
    ):
        return _page(*_BAD_REQUEST)
    mcp = resource == f"{_issuer(request)}/mcp"
    who = _principal(request)
    if who is None:
        sign_in = _auth_hook("sign_in_url") if mcp else None
        return_to = safe_return_to(f"{request.url.path}?{request.url.query}")
        if sign_in is None or return_to is None:
            return _page(*_SIGNED_OUT)
        client = await resolve_client(client_id, get_oauth_server().storage)
        if client is None or not client.matches_redirect_uri(redirect_uri):
            raise HTTPException(status_code=400, detail="Invalid authorization request")
        return RedirectResponse(sign_in(return_to), status_code=302, headers=_NO_STORE)

    client = await resolve_client(client_id, get_oauth_server().storage)
    if client is None or not client.matches_redirect_uri(redirect_uri):
        raise HTTPException(status_code=400, detail="Invalid authorization request")
    if scope is None or (client.untrusted and not scope.strip()):
        scope = " ".join(MCP_READ_SCOPES) if client.untrusted else "chat sessions"
    if not _untrusted_ok(request, client, scope, resource):
        return _page(*_NOT_ALLOWED_CLIENT)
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
    picker = ""
    try:
        offered = await _offered_workspaces(who.user_id) if mcp and who.user_id else None
    except _LookupFailed:
        return _page(*_TRY_AGAIN)
    if offered is not None:
        offered_key = " ".join(sorted(w for w, _ in offered)) or "new"
        fields.append(offered_key)
        picker = _picker(offered, offered_key)
    csrf = _make_csrf(who.key, fields)

    esc = html.escape
    scope_badges = " ".join(
        f'<span class="scope">{esc(SCOPE_WORDS.get(s, s) if mcp else s)}</span>'
        for s in scope.split()
    )

    page = _CONSENT_HTML.format(
        client_name=esc(client.client_name),
        unverified=_unverified_note(client, redirect_uri),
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
        picker=picker,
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
    if _has_control(*(v for _, v in form.multi_items())):
        return _page(*_BAD_REQUEST)

    who = _principal(request)
    if who is None:
        return _page(*_SIGNED_OUT)
    server = get_oauth_server()
    client = await resolve_client(client_id, server.storage)
    if client is None or not client.matches_redirect_uri(redirect_uri):
        return _page(*_BAD_CLIENT)
    if not _untrusted_ok(request, client, scope, resource):
        return _page(*_NOT_ALLOWED_CLIENT)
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
    raw_offered = form.get("workspaces_offered")
    if raw_offered is not None:
        fields.append(str(raw_offered))
    if not _check_csrf(str(form.get("csrf_token", "")), who.key, fields):
        return _page(*_EXPIRED)

    if action != "allow":
        params = {"error": "access_denied"}
        if state:
            params["state"] = state
        params["iss"] = iss
        return RedirectResponse(f"{redirect_uri}?{urlencode(params)}", status_code=302)

    workspace_id = who.workspace_id
    if raw_offered is not None:
        chosen = str(form.get("workspace_id", ""))
        if not chosen or chosen not in str(raw_offered).split(" "):
            return _page(*_EXPIRED)
        if not who.user_id or resource != f"{iss}/mcp":
            return _page(*_NOT_ALLOWED)
        if chosen == "new":
            ensure = _auth_hook("ensure_personal_workspace")
            try:
                workspace_id = await ensure(who.user_id) if ensure else None
            except Exception:
                logger.warning("oauth consent: personal workspace setup failed", exc_info=True)
                workspace_id = None
            if not workspace_id:
                return _page(*_NO_WORKSPACE)
        else:
            try:
                current = await _offered_workspaces(who.user_id)
            except _LookupFailed:
                return _page(*_TRY_AGAIN)
            if current is None or chosen not in {w for w, _ in current}:
                return _page(*_NOT_A_MEMBER)
            workspace_id = chosen

    code, error = server.authorize(
        client_id=client_id,
        redirect_uri=redirect_uri,
        scope=scope,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
        resource=resource,
        user_id=who.user_id,
        workspace_id=workspace_id,
        client=client,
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


_dcr_limiter = None


def _dcr_allow(ip: str) -> bool:
    """Per-IP registration budget: POCKETPAW_OAUTH_DCR_PER_HOUR (default 20)."""
    global _dcr_limiter
    if _dcr_limiter is None:
        from pocketpaw.security.rate_limiter import RateLimiter

        try:
            per_hour = max(1, int(os.environ.get("POCKETPAW_OAUTH_DCR_PER_HOUR", "20")))
        except ValueError:
            per_hour = 20
        _dcr_limiter = RateLimiter(rate=per_hour / 3600.0, capacity=per_hour)
    return _dcr_limiter.allow(ip)


def _client_bucket(request: Request) -> str:
    """Rate-limit key: the caller's IPv4 address, or its IPv6 /64.

    The address is the RIGHTMOST X-Forwarded-For entry, else the peer (same
    rule as the cloud limiters: the one trusted proxy, Traefik, appends the
    address it saw). One IPv6 host usually holds a whole /64, so per-address
    buckets would let it register without limit.
    """
    peer = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for", "").rsplit(",", 1)[-1].strip()
    try:
        ip = ipaddress.ip_address(forwarded or peer)
    except ValueError:
        return peer
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def _dcr_error(error: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": error, "error_description": description},
        headers=_NO_STORE,
    )


@router.post("/oauth/register", status_code=201)
async def register_client(request: Request):
    """RFC 7591 dynamic client registration for public PKCE clients."""
    bucket = _client_bucket(request)
    if not _dcr_allow(bucket):
        return _dcr_error("too_many_requests", "registration limit reached", 429)
    try:
        data = await request.json()
    except ValueError:
        return _dcr_error("invalid_client_metadata", "body must be JSON")
    try:
        name, uris = validate_metadata(data)
    except InvalidMetadata as exc:
        return _dcr_error(exc.error, exc.description)

    from pocketpaw.api.oauth2.server import get_oauth_server

    client = OAuthClient(
        client_id=f"dcr_{secrets.token_urlsafe(24)}",
        client_name=name or "Unnamed app",
        redirect_uris=uris,
        allowed_scopes=list(MCP_SCOPES),
        registration="dcr",
    )
    if not await get_oauth_server().storage.register_client(client):
        return _dcr_error("temporarily_unavailable", "registration is closed", 503)
    try:
        from pocketpaw.security.audit import get_audit_logger

        get_audit_logger().log_api_event(
            action="oauth_client_registered",
            target=f"client:{client.client_id}",
            ip_bucket=bucket,
            client_name_len=len(name),
        )
    except Exception:
        logger.warning("Failed to write audit log for OAuth client registration", exc_info=True)
    return JSONResponse(
        status_code=201,
        headers=_NO_STORE,
        content={
            "client_id": client.client_id,
            "client_id_issued_at": int(time.time()),
            "client_name": client.client_name,
            "redirect_uris": client.redirect_uris,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": " ".join(MCP_READ_SCOPES),
        },
    )
