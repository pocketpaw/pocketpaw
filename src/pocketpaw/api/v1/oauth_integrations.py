# OAuth Integration routes — authorize + callback + disconnect for Google,
# Spotify, etc. Core module: works in dashboard and serve modes with no
# Mongo/Redis. ``router`` is the /api/v1 surface; ``legacy_router`` serves the
# dashboard's old URLs (/api/oauth/authorize, /oauth/callback) with the same
# handlers, because existing Google console entries and the default agent
# prompt still point at them.
#
# Who may call: every route needs a signed-in cloud member or a caller with
# full access / the ``connectors`` scope (localhost owner, master token,
# dashboard session, scoped API key). /api/v1 is auth-optional in the
# middleware, so the dependency here is the only thing refusing anonymous
# callers off localhost.
#
# The OAuth ``state`` is an unguessable single-use nonce. authorize records
# {provider, service, user_id, principal, redirect_uri, created_at} under it in
# this process; the callback pops that record and takes the token bucket from
# it, never from the callback URL. Unknown, expired, replayed and old
# ``provider:service[:user]`` states are refused with 403 before any code
# exchange, as is a callback from anyone but the caller who started the flow or
# on the other callback URL.
#
# Whose bucket: a signed-in member without full access always gets their own
# bucket (``user_id`` omitted means "me"; naming someone else is refused), on
# connect and on disconnect. A full-access caller is the operator: ``user_id``
# is taken as given and omitting it means the shared bucket.
#
# After saving tokens the callback auto-connects the matching connector
# (OAUTH_TO_CONNECTOR) so it shows as connected. Nothing from the query string
# or an exception reaches the HTML responses unescaped.

from __future__ import annotations

import html
import logging
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from pocketpaw.api.deps import require_scope

logger = logging.getLogger(__name__)

_STATE_TTL = 600  # seconds a consent screen may stay open
_MAX_PENDING = 1000
_MAX_PENDING_PER_CALLER = 20
# ponytail: in-process map, one worker only; move to a shared store if serve runs multi-worker
_pending: dict[str, dict] = {}
_now = time.monotonic

_CALLBACK_PATH = "/api/v1/oauth/integrations/callback"
_LEGACY_CALLBACK_PATH = "/oauth/callback"

_connectors_scope = require_scope("connectors")


def _principal(request: Request) -> str | None:
    """The signed-in cloud member's id, or None (local owner, token, API key)."""
    state = request.state
    if getattr(state, "ee_user_authenticated", False) and getattr(state, "user_id", None):
        return str(state.user_id)
    return None


async def _require_caller(request: Request) -> None:
    """A signed-in member, or a caller with full access / the connectors scope."""
    if _principal(request) is None:
        await _connectors_scope(request)


def _own_bucket_only(request: Request) -> str | None:
    """The member id a caller is confined to, or None for an operator."""
    if getattr(request.state, "full_access", False):
        return None
    return _principal(request)


router = APIRouter(tags=["OAuth Integrations"], dependencies=[Depends(_require_caller)])
legacy_router = APIRouter(tags=["OAuth Integrations"], dependencies=[Depends(_require_caller)])


def _issue_state(record: dict) -> str:
    now = _now()
    for key in [k for k, v in _pending.items() if now - v["created_at"] > _STATE_TTL]:
        del _pending[key]
    # Per caller first, so one caller flooding authorize only evicts their own
    # flows. Dicts keep insertion order: the first match is the oldest.
    mine = [k for k, v in _pending.items() if v["principal"] == record["principal"]]
    for key in mine[: max(0, len(mine) - _MAX_PENDING_PER_CALLER + 1)]:
        del _pending[key]
    while len(_pending) >= _MAX_PENDING:
        del _pending[next(iter(_pending))]
    nonce = secrets.token_urlsafe(32)
    _pending[nonce] = {**record, "created_at": now}
    return nonce


def _consume_state(nonce: str, principal: str | None, callback_path: str) -> dict | None:
    """Pop the record for *nonce*; None if unknown, expired, or not this caller's."""
    record = _pending.pop(nonce, None)  # popped first: single-use even on refusal
    if record is None or _now() - record["created_at"] > _STATE_TTL:
        return None
    if record["principal"] != principal or not record["redirect_uri"].endswith(callback_path):
        return None
    return record


# OAuth scopes per service (canonical source)
OAUTH_SCOPES: dict[str, list[str]] = {
    "google_gmail": ["https://mail.google.com/"],
    "google_calendar": ["https://www.googleapis.com/auth/calendar"],
    "google_drive": ["https://www.googleapis.com/auth/drive"],
    "google_docs": [
        "https://www.googleapis.com/auth/documents",
        "https://www.googleapis.com/auth/drive.readonly",
    ],
    "spotify": [
        "user-read-playback-state",
        "user-modify-playback-state",
        "user-read-currently-playing",
        "playlist-read-private",
        "playlist-modify-public",
        "playlist-modify-private",
    ],
}

# Map OAuth service names to connector names in the registry.
# When OAuth completes for a service, the corresponding connector is
# auto-connected so the registry knows it's active.
OAUTH_TO_CONNECTOR: dict[str, str] = {
    "google_gmail": "gmail",
    "google_calendar": "gcalendar",
    "google_drive": "google_drive",
    "google_docs": "gdocs",
    "spotify": "spotify",
}


async def _authorize(request: Request, service: str, user_id: str, callback_path: str):
    from fastapi.responses import RedirectResponse

    from pocketpaw.config import Settings

    principal = _principal(request)
    confined_to = _own_bucket_only(request)
    if confined_to is not None:
        if user_id and user_id != confined_to:
            raise HTTPException(status_code=403, detail="user_id does not match the signed-in user")
        user_id = confined_to

    settings = Settings.load()

    scopes = OAUTH_SCOPES.get(service)
    if not scopes:
        raise HTTPException(status_code=400, detail=f"Unknown service: {service}")

    if service == "spotify":
        provider = "spotify"
        client_id = settings.spotify_client_id
        if not client_id:
            raise HTTPException(
                status_code=400,
                detail="Spotify Client ID not configured. Set it in Settings first.",
            )
    else:
        provider = "google"
        client_id = settings.google_oauth_client_id
        if not client_id:
            raise HTTPException(
                status_code=400,
                detail="Google OAuth Client ID not configured. Set it in Settings first.",
            )

    from pocketpaw.clients.oauth import OAuthManager

    redirect_uri = f"http://localhost:{settings.web_port}{callback_path}"
    state = _issue_state(
        {
            "provider": provider,
            "service": service,
            "user_id": user_id or None,
            "principal": principal,
            "redirect_uri": redirect_uri,
        }
    )
    auth_url = OAuthManager().get_auth_url(
        provider=provider,
        client_id=client_id,
        redirect_uri=redirect_uri,
        scopes=scopes,
        state=state,
    )
    return RedirectResponse(auth_url)


async def _callback(request: Request, code: str, state: str, error: str, callback_path: str):
    from fastapi.responses import HTMLResponse

    if error:
        return HTMLResponse(
            f"<h2>OAuth Error</h2><p>{html.escape(error)}</p><p>You can close this window.</p>"
        )

    if not code:
        return HTMLResponse("<h2>Missing authorization code</h2>")

    record = _consume_state(state, _principal(request), callback_path)
    if record is None:
        return HTMLResponse(
            "<h2>OAuth Error</h2><p>This sign-in link is invalid or has expired. "
            "Close this window and start the connection again.</p>",
            status_code=403,
        )
    provider, service, user_id = record["provider"], record["service"], record["user_id"]

    try:
        from pocketpaw.clients.oauth import OAuthManager
        from pocketpaw.clients.token_store import TokenStore
        from pocketpaw.config import Settings

        settings = Settings.load()
        manager = OAuthManager(TokenStore())
        scopes = OAUTH_SCOPES.get(service, [])

        if provider == "spotify":
            client_id = settings.spotify_client_id or ""
            client_secret = settings.spotify_client_secret or ""
        else:
            client_id = settings.google_oauth_client_id or ""
            client_secret = settings.google_oauth_client_secret or ""

        await manager.exchange_code(
            provider=provider,
            service=service,
            code=code,
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=record["redirect_uri"],
            scopes=scopes,
            user_id=user_id,
        )

        # Auto-connect the corresponding connector in the registry so the
        # connector shows as "connected" without a separate /connectors/connect
        # call. The registry reads the shared bucket, so a member's own-bucket
        # connect does not flip it.
        connector_name = OAUTH_TO_CONNECTOR.get(service)
        if connector_name and user_id is None:
            try:
                from pocketpaw.api.v1.connectors import _get_registry

                reg = _get_registry()
                await reg.connect("default", connector_name, {"scope": " ".join(scopes)})
            except Exception as exc:
                logger.warning(
                    "Auto-connect failed for %s (connector %s): %s",
                    service,
                    connector_name,
                    exc,
                )

        return HTMLResponse(
            "<h2>Authorization Successful</h2>"
            "<p>Tokens saved. This window will close automatically.</p>"
            "<script>setTimeout(() => window.close(), 1500)</script>"
        )

    except Exception as e:
        logger.error("OAuth callback error: %s", e)
        return HTMLResponse(f"<h2>OAuth Error</h2><p>{html.escape(str(e))}</p>")


@router.get("/oauth/integrations/authorize")
async def oauth_authorize(
    request: Request,
    service: str = Query("google_gmail"),
    user_id: str = Query(""),
):
    """Start OAuth flow — redirects user to provider consent screen.

    A signed-in member connects their own account into their own bucket. A
    full-access caller may pass ``user_id`` to pick a bucket; omitted, tokens
    land in the shared single-user bucket.
    """
    return await _authorize(request, service, user_id, _CALLBACK_PATH)


@router.get("/oauth/integrations/callback")
async def oauth_callback(
    request: Request,
    code: str = Query(""),
    state: str = Query(""),
    error: str = Query(""),
):
    """OAuth callback — exchanges the code for tokens for the flow ``state`` names."""
    return await _callback(request, code, state, error, _CALLBACK_PATH)


@legacy_router.get("/api/oauth/authorize")
async def legacy_oauth_authorize(request: Request, service: str = Query("google_gmail")):
    """The dashboard's original authorize URL; same flow, old redirect URI."""
    return await _authorize(request, service, "", _LEGACY_CALLBACK_PATH)


@legacy_router.get(_LEGACY_CALLBACK_PATH)
async def legacy_oauth_callback(
    request: Request,
    code: str = Query(""),
    state: str = Query(""),
    error: str = Query(""),
):
    """The dashboard's original callback URL; same checks as the v1 callback."""
    return await _callback(request, code, state, error, _LEGACY_CALLBACK_PATH)


class OAuthDisconnectRequest(BaseModel):
    """Request to disconnect an OAuth service."""

    service: str
    pocket_id: str = "default"


@router.post("/oauth/integrations/disconnect")
async def oauth_disconnect(req: OAuthDisconnectRequest, request: Request):
    """Disconnect an OAuth service — delete tokens + disconnect the connector.

    Returns the oauth_status dict so the frontend can update immediately.
    """
    if req.service not in OAUTH_SCOPES:
        raise HTTPException(status_code=400, detail=f"Unknown service: {req.service}")

    try:
        from pocketpaw.clients.token_store import TokenStore

        # A member only ever removes their own tokens; the shared bucket and
        # the registry entry that mirrors it belong to the operator.
        bucket = _own_bucket_only(request)
        store = TokenStore()
        store.delete(req.service, user_id=bucket)

        # Disconnect the corresponding connector from the registry.
        connector_name = OAUTH_TO_CONNECTOR.get(req.service)
        if connector_name and bucket is None:
            try:
                from pocketpaw.api.v1.connectors import _get_registry

                reg = _get_registry()
                await reg.disconnect(req.pocket_id, connector_name)
            except Exception as exc:
                logger.warning(
                    "OAuth disconnect: failed to disconnect connector %s: %s",
                    connector_name,
                    exc,
                )

        logger.info("Disconnected OAuth service %s", req.service)
        return {"success": True, "service": req.service}
    except Exception as e:
        logger.error("OAuth disconnect error: %s", e)
        raise HTTPException(status_code=500, detail=str(e)) from e
