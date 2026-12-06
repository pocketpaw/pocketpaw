# OAuth Integration routes — authorize + callback + disconnect for Google,
# Spotify, etc. Core module: works in dashboard and serve modes with no
# Mongo/Redis.
#
# The OAuth ``state`` is an unguessable single-use nonce. authorize records
# {provider, service, user_id, principal, created_at} under it in this process;
# the callback pops that record and takes the token bucket from it, never from
# the callback URL. Unknown, expired, replayed and old ``provider:service[:user]``
# states are refused with 403 before any code exchange.
#
# Whose bucket: a signed-in cloud member (``request.state.user_id`` set by the EE
# auth bridge) may only name themselves as ``user_id``, and only the member who
# started a flow may finish it. With no signed-in member (plain core, where the
# caller is the local owner) the ``user_id`` query value is trusted as given:
# that caller already has full access to every bucket. Omitting ``user_id``
# stores into the shared bucket, as it always has.
#
# After saving tokens the callback auto-connects the matching connector
# (OAUTH_TO_CONNECTOR) so it shows as connected. Nothing from the query string
# or an exception reaches the HTML responses unescaped.

from __future__ import annotations

import html
import logging
import secrets
import time

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

logger = logging.getLogger(__name__)

router = APIRouter(tags=["OAuth Integrations"])

_STATE_TTL = 600  # seconds a consent screen may stay open
_MAX_PENDING = 1000
# ponytail: in-process map, one worker only; move to a shared store if serve runs multi-worker
_pending: dict[str, dict] = {}
_now = time.monotonic


def _principal(request: Request) -> str | None:
    """The signed-in cloud member's id, or None (plain core / local owner)."""
    state = request.state
    if getattr(state, "ee_user_authenticated", False) and getattr(state, "user_id", None):
        return str(state.user_id)
    return None


def _issue_state(record: dict) -> str:
    now = _now()
    for key in [k for k, v in _pending.items() if now - v["created_at"] > _STATE_TTL]:
        del _pending[key]
    while len(_pending) >= _MAX_PENDING:
        del _pending[next(iter(_pending))]  # dicts keep insertion order: oldest first
    nonce = secrets.token_urlsafe(32)
    _pending[nonce] = {**record, "created_at": now}
    return nonce


def _consume_state(nonce: str, principal: str | None) -> dict | None:
    """Pop the record for *nonce*; None if unknown, expired, or not this caller's."""
    record = _pending.pop(nonce, None)  # popped first: single-use even on refusal
    if record is None or _now() - record["created_at"] > _STATE_TTL:
        return None
    if record["principal"] != principal:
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


@router.get("/oauth/integrations/authorize")
async def oauth_authorize(
    request: Request,
    service: str = Query("google_gmail"),
    user_id: str = Query(""),
):
    """Start OAuth flow — redirects user to provider consent screen.

    ``user_id`` (optional) scopes the resulting token to a single member so
    each person connects their own account. When omitted, tokens land in the
    shared single-user bucket. A signed-in member may only name themselves.
    """
    from fastapi.responses import RedirectResponse

    from pocketpaw.config import Settings

    principal = _principal(request)
    if user_id and principal is not None and user_id != principal:
        raise HTTPException(status_code=403, detail="user_id does not match the signed-in user")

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

    manager = OAuthManager()
    redirect_uri = f"http://localhost:{settings.web_port}/api/v1/oauth/integrations/callback"
    state = _issue_state(
        {
            "provider": provider,
            "service": service,
            "user_id": user_id or None,
            "principal": principal,
        }
    )

    auth_url = manager.get_auth_url(
        provider=provider,
        client_id=client_id,
        redirect_uri=redirect_uri,
        scopes=scopes,
        state=state,
    )
    return RedirectResponse(auth_url)


@router.get("/oauth/integrations/callback")
async def oauth_callback(
    request: Request,
    code: str = Query(""),
    state: str = Query(""),
    error: str = Query(""),
):
    """OAuth callback — exchanges auth code for tokens and auto-connects the connector.

    After saving tokens, the corresponding connector is registered in the
    connector registry (via ``registry.connect()``) so it shows as "connected"
    in the UI and the agent can use it without a separate connect step.
    """
    from fastapi.responses import HTMLResponse

    if error:
        return HTMLResponse(
            f"<h2>OAuth Error</h2><p>{html.escape(error)}</p><p>You can close this window.</p>"
        )

    if not code:
        return HTMLResponse("<h2>Missing authorization code</h2>")

    record = _consume_state(state, _principal(request))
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

        redirect_uri = f"http://localhost:{settings.web_port}/api/v1/oauth/integrations/callback"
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
            redirect_uri=redirect_uri,
            scopes=scopes,
            user_id=user_id,
        )

        # Auto-connect the corresponding connector in the registry so the
        # connector shows as "connected" without a separate /connectors/connect
        # call. This bridges the gap between the OAuth token store and the
        # connector registry's state store.
        connector_name = OAUTH_TO_CONNECTOR.get(service)
        if connector_name:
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


class OAuthDisconnectRequest(BaseModel):
    """Request to disconnect an OAuth service."""

    service: str
    pocket_id: str = "default"


@router.post("/oauth/integrations/disconnect")
async def oauth_disconnect(req: OAuthDisconnectRequest):
    """Disconnect an OAuth service — delete tokens + disconnect the connector.

    Returns the oauth_status dict so the frontend can update immediately.
    """
    if req.service not in OAUTH_SCOPES:
        raise HTTPException(status_code=400, detail=f"Unknown service: {req.service}")

    try:
        from pocketpaw.clients.token_store import TokenStore

        # Delete OAuth tokens.
        store = TokenStore()
        store.delete(req.service)

        # Disconnect the corresponding connector from the registry.
        connector_name = OAUTH_TO_CONNECTOR.get(req.service)
        if connector_name:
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
