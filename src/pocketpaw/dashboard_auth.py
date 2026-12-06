"""Authentication middleware and token management for PocketPaw dashboard.

Extracted from dashboard.py — contains:
- ``_is_genuine_localhost()`` — checks for genuine localhost (not tunneled
  proxy); remote hosts are rejected before any settings are loaded
- ``_auth_dispatch()`` — the auth cascade; the per-IP ``api_limiter`` applies
  only to callers that are neither authenticated here nor resolved by the EE
  auth bridge (``request.state.ee_user_authenticated``, a limiter-only flag).
  Signed-in cloud users, guests included, are exempt; guest-JWT minting is
  capped separately by ``guest_mint_limiter`` (3/hr per IP)
- ``verify_token()`` — standalone token verification
- ``auth_middleware()`` — HTTP middleware (registered by dashboard.py)
- ``auth_router`` — APIRouter with session token, cookie login/logout, QR code,
  and token regeneration endpoints

Updated: 2026-10-03 — ``/api/v1/ws`` joins ``_WS_AUTH_OPTIONAL_PATHS`` so a
browser can authenticate the dashboard socket with a first-frame ws_ticket.
The route handler (``dashboard_ws.websocket_handler``) still runs the full
token/cookie/bearer/protocol/localhost check and refuses everything else.
"""

import hmac
import io
import json
import logging
import re

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from pocketpaw.config import Settings, get_access_token, regenerate_token
from pocketpaw.dashboard_state import _LOCALHOST_ADDRS, _PROXY_HEADERS
from pocketpaw.http_utils import is_request_secure
from pocketpaw.security.rate_limiter import api_limiter, auth_limiter, login_limiter
from pocketpaw.security.session_tokens import create_session_token, verify_session_token
from pocketpaw.tunnel import get_tunnel_manager
from pocketpaw.uploads.signing import verify_grant

# Matches `/api/v1/uploads/{file_id}` — not `/grant` and not root. Used to
# scope the signed-grant bypass so it can't be used to reach any other route.
_UPLOAD_GET_PATH = re.compile(r"^/api/v1/uploads/(?P<id>[A-Za-z0-9_-]+)$")


def _verify_upload_grant(request: Request, secret: str) -> bool:
    """True if ``request`` carries a valid ``?t=`` grant for its path's file."""
    m = _UPLOAD_GET_PATH.match(request.url.path)
    if not m:
        return False
    token = request.query_params.get("t")
    if not token:
        return False
    return verify_grant(m.group("id"), token, secret)


logger = logging.getLogger(__name__)

auth_router = APIRouter()


def _audit_auth_event(
    action: str,
    request: Request | None = None,
    status: str = "success",
) -> None:
    """Log an authentication event to the audit trail."""
    try:
        from pocketpaw.security.audit import AuditEvent, AuditSeverity, get_audit_logger

        severity = AuditSeverity.ALERT if status == "block" else AuditSeverity.INFO
        client_ip = ""
        if request:
            client_ip = request.client.host if request.client else "unknown"

        get_audit_logger().log(
            AuditEvent.create(
                severity=severity,
                actor="dashboard_user",
                action=action,
                target="auth",
                status=status,
                client_ip=client_ip,
            )
        )
    except Exception:
        pass  # Don't let audit failure break auth flow


# ---------------------------------------------------------------------------
# Localhost detection
# ---------------------------------------------------------------------------


def _is_genuine_localhost(request_or_ws) -> bool:
    """Check if request originates from genuine localhost (not forwarded by any proxy).

    Proxy headers (``Cf-Connecting-Ip``, ``X-Forwarded-For``) are **always**
    inspected — regardless of whether a Cloudflare tunnel is active — because
    any reverse proxy (nginx, Caddy, ngrok, cloudflared, …) can forward these
    headers.  A remote client that spoofs ``X-Forwarded-For: 127.0.0.1`` must
    not be granted the localhost bypass (OWASP A01 — Broken Access Control).

    The ``localhost_auth_bypass`` setting (default True) controls whether genuine
    localhost connections skip auth.  Set to False to require tokens everywhere.

    The cheap checks (client host, proxy headers) run first so remote traffic
    never pays for ``Settings.load()`` (~5 ms: config.json + credential store).
    All three conditions must hold, so the order does not change the result.
    The setting is still read fresh (not via the cached ``get_settings()``)
    because out-of-process config edits do not clear that cache.
    """
    client_host = request_or_ws.client.host if request_or_ws.client else None
    if client_host not in _LOCALHOST_ADDRS:
        return False

    # Always check for proxy headers — regardless of whether a Cloudflare tunnel
    # is active.  Any reverse proxy (nginx, Caddy, ngrok, cloudflared, …) that
    # forwards requests will inject these headers.  A remote client that sets
    # X-Forwarded-For: 127.0.0.1 must NOT be granted the localhost bypass even
    # when the tunnel manager reports inactive (OWASP A01 — Broken Access Control,
    # see issue #871).
    headers = request_or_ws.headers
    for hdr in _PROXY_HEADERS:
        if headers.get(hdr):
            return False

    return bool(Settings.load().localhost_auth_bypass)


# ---------------------------------------------------------------------------
# Standalone token verifier (used by some REST endpoints)
# ---------------------------------------------------------------------------


async def verify_token(
    request: Request,
    token: str | None = Query(None),
):
    """
    Verify access token from query param or Authorization header.
    """
    from fastapi import HTTPException

    # SKIP AUTH for static files, agent avatars, and health checks (if any).
    #
    # Narrowed from "/uploads" alongside the StaticFiles mount and the
    # _auth_dispatch exemptions. This function is currently reachable from
    # nothing — dashboard.py re-exports it for backward compatibility only — so
    # the change is consistency rather than a live fix, and it means wiring it
    # up later cannot reintroduce the broad prefix.
    if (
        request.url.path.startswith("/static")
        or request.url.path.startswith("/uploads/avatars")
        or request.url.path.startswith("/pawbar-app")
        or request.url.path == "/favicon.ico"
    ):
        return True

    # Check query param
    current_token = get_access_token()

    if token == current_token:
        return True

    # Check header
    auth_header = request.headers.get("Authorization")
    if auth_header:
        if auth_header == f"Bearer {current_token}":
            return True

    # Allow genuine localhost
    if _is_genuine_localhost(request):
        return True

    raise HTTPException(status_code=401, detail="Unauthorized")


# ---------------------------------------------------------------------------
# WebSocket scope authentication (used by AuthMiddleware — issue #883)
# ---------------------------------------------------------------------------


_WS_AUTH_OPTIONAL_PATHS: tuple[str, ...] = ("/ws/cloud", "/api/v1/ws")
"""WebSocket paths whose route handler does its own auth.

The cloud EE router authenticates ``/ws/cloud`` via a short-lived
``ws_ticket`` JWT (aud=ws, type=ws_ticket) consumed atomically from
Redis, or via the ``paw_auth`` HttpOnly cookie, or via a long-lived
session JWT in ``?token=``. None of those formats are known to the OSS
scope gate below, so accepting them here would require duplicating the
EE verifier — instead we let the route handler reject with a typed
close code, matching the existing HTTP ``auth_optional_prefixes``
pattern for ``/api/v1/*``.

``/api/v1/ws`` (the dashboard socket) is listed because a first-frame
ws_ticket arrives only after the upgrade, so this pre-upgrade gate can't see
it. ``dashboard_ws.websocket_handler`` repeats every check below, refuses a
bad ``?token=`` with 4003 at the handshake, and otherwise demands the ticket
frame (close 4001 on failure). ``/ws`` and ``/v1/ws`` stay gated here, so
first-frame auth is only reachable on ``/api/v1/ws``.
"""


def _ws_scope_auth_ok(scope: dict) -> bool:
    """Return True if the raw ASGI WebSocket *scope* carries valid auth.

    Checks — in order — query-string ``token`` param, ``Cookie`` header
    (``pocketpaw_session``), ``Authorization: Bearer …`` header,
    ``Sec-WebSocket-Protocol`` header, and genuine-localhost bypass.

    This runs *before* the WebSocket upgrade completes so that
    unauthenticated connections are rejected immediately. Paths listed
    in ``_WS_AUTH_OPTIONAL_PATHS`` bypass this gate and rely on their
    route handler's own auth.
    """
    from urllib.parse import parse_qs

    path = scope.get("path", "")
    if path in _WS_AUTH_OPTIONAL_PATHS:
        return True

    current_token = get_access_token()

    # --- helpers -----------------------------------------------------------

    def _tok_ok(t: str | None) -> bool:
        if not t:
            return False
        if hmac.compare_digest(t, current_token):
            return True
        if ":" in t and verify_session_token(t, current_token):
            return True
        if t.startswith("pp_") and not t.startswith("ppat_"):
            try:
                from pocketpaw.api.api_keys import get_api_key_manager

                if get_api_key_manager().verify(t) is not None:
                    return True
            except Exception:
                pass
        if t.startswith("ppat_"):
            try:
                from pocketpaw.api.oauth2.server import get_oauth_server

                if get_oauth_server().verify_unbound_access_token(t) is not None:
                    return True
            except Exception:
                pass
        return False

    # --- extract headers as a dict (lower-cased keys) ----------------------
    headers: dict[str, str] = {}
    for raw_name, raw_val in scope.get("headers", []):
        headers[raw_name.decode("latin-1").lower()] = raw_val.decode("latin-1")

    # 1. Query-string token
    qs = scope.get("query_string", b"").decode("latin-1")
    params = parse_qs(qs)
    token_vals = params.get("token", [])
    if token_vals and _tok_ok(token_vals[0]):
        return True

    # 2. HTTP-only session cookie
    cookie_header = headers.get("cookie", "")
    for morsel in cookie_header.split(";"):
        morsel = morsel.strip()
        if morsel.startswith("pocketpaw_session="):
            cookie_token = morsel.split("=", 1)[1]
            if _tok_ok(cookie_token):
                return True

    # 3. Authorization header
    auth_header = headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        bearer = auth_header.removeprefix("Bearer ").strip()
        if _tok_ok(bearer):
            return True

    # 4. Sec-WebSocket-Protocol (browser clients)
    protocols = headers.get("sec-websocket-protocol", "")
    for proto in protocols.split(","):
        candidate = proto.strip()
        if candidate and _tok_ok(candidate):
            return True

    # 5. Genuine localhost bypass
    class _ScopeProxy:
        """Minimal object satisfying ``_is_genuine_localhost`` expectations."""

        def __init__(self, s, h):
            self.client = type("C", (), {"host": s.get("client", ("", 0))[0]})()
            self.headers = h

    if _is_genuine_localhost(_ScopeProxy(scope, headers)):
        return True

    return False


# ---------------------------------------------------------------------------
# Auth middleware (registered by dashboard.py via app.add_middleware)
# ---------------------------------------------------------------------------


class AuthMiddleware:
    """Pure ASGI middleware with auth checks for both HTTP and WebSocket scopes.

    Using a raw ASGI class instead of ``BaseHTTPMiddleware`` avoids known
    issues with Starlette's ``@app.middleware("http")`` blocking WebSocket
    connections in certain middleware stack configurations.

    WebSocket connections are authenticated at the middleware level as a
    defence-in-depth measure (see issue #883).  Individual WebSocket
    handlers may perform additional checks, but any *new* WebSocket route
    is now protected by default.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            if not _ws_scope_auth_ok(scope):
                # Reject before the upgrade completes.
                await receive()  # consume websocket.connect
                await send({"type": "websocket.close", "code": 4003})
                return
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            # lifespan — pass through immediately
            await self.app(scope, receive, send)
            return
        # HTTP — run the auth dispatch
        request = Request(scope, receive, send)
        rejection = await _auth_dispatch(request)
        if rejection is not None:
            await rejection(scope, receive, send)
            return
        # If the dispatch consumed the body for the login/register rate-limit
        # branch, replay it for the downstream auth handler. Without this,
        # fastapi-users sees an empty body and 422s every login.
        cached_body = getattr(request.state, "cached_body", None)
        downstream_receive = receive
        if cached_body is not None:
            body_sent = False

            async def replay_receive():
                nonlocal body_sent
                if not body_sent:
                    body_sent = True
                    return {
                        "type": "http.request",
                        "body": cached_body,
                        "more_body": False,
                    }
                # After the cached body, defer to the original receive for any
                # subsequent messages (e.g. disconnect).
                return await receive()

            downstream_receive = replay_receive

        # Allowed — inject rate-limit headers into the downstream response
        rl_headers = getattr(request.state, "rate_limit_headers", None)
        if rl_headers:

            async def send_with_headers(message):
                if message.get("type") == "http.response.start":
                    headers = list(message.get("headers", []))
                    for k, v in rl_headers.items():
                        headers.append((k.lower().encode(), v.encode()))
                    message = {**message, "headers": headers}
                await send(message)

            await self.app(scope, downstream_receive, send_with_headers)
        else:
            await self.app(scope, downstream_receive, send)


_LOGIN_RATE_LIMITED_PATHS = (
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/bearer/login",
)


async def _auth_dispatch(request: Request) -> Response | None:
    """Core HTTP auth logic.  Return a Response to reject, or None to allow through."""
    # CORS preflight — always let OPTIONS through so CORSMiddleware can respond.
    if request.method == "OPTIONS":
        return None

    path = request.url.path
    client_ip = request.client.host if request.client else "unknown"

    # Brute-force guard for login / register / bearer-login (OWASP A07).
    # These paths used to be unconditionally exempt from rate limiting, which
    # left an unbounded brute-force window. The bucket is per (ip, email), so
    # rotating the email behind one IP falls to the per-IP api_limiter, while
    # distinct signups from one office IP do not share a bucket. The email is
    # read by Content-Type: login posts an OAuth2 form ("username"), register
    # posts JSON ("email"). request.form() does not raise on a JSON body, it
    # returns an empty form, so JSON must be parsed explicitly. A missing or
    # unparseable email keys on "" (per-IP), the conservative fallback.
    # Downstream handlers read the body again, so we cache the bytes on
    # request.state and the ASGI wrapper in AuthMiddleware.__call__ replays
    # them via a wrapped `receive`.
    if request.method == "POST" and path in _LOGIN_RATE_LIMITED_PATHS:
        try:
            body_bytes = await request.body()
            request.state.cached_body = body_bytes
        except Exception:
            body_bytes = b""
            request.state.cached_body = body_bytes
        email = ""
        try:
            if "json" in request.headers.get("content-type", "").lower():
                payload = json.loads(body_bytes or b"{}")
                fields = payload if isinstance(payload, dict) else {}
            else:
                fields = await request.form()
            email = str(fields.get("username") or fields.get("email") or "").strip().lower()
        except Exception:
            email = ""
        key = f"login:{client_ip}:{email}"
        rl_info = login_limiter.check(key)
        if not rl_info.allowed:
            _audit_auth_event("login_rate_limited", request, status="block")
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many login attempts"},
                headers=rl_info.headers(),
            )
        # Allowed — fall through. The cached body is on request.state so the
        # ASGI wrapper can hand a replayed `receive` to the downstream auth
        # handler.

    # Rate-limit authentication endpoints BEFORE exempt-path processing.
    # Login and QR endpoints are intentionally exempt from token auth (the user
    # does not yet have a token), but they MUST still be rate-limited to prevent
    # unlimited brute-force / token-enumeration attacks (OWASP A07).
    _AUTH_RATE_LIMITED_PREFIXES = (
        "/api/auth/login",
        "/api/v1/auth/login",
        "/api/qr",
        "/api/v1/qr",
    )
    if any(path.startswith(p) for p in _AUTH_RATE_LIMITED_PREFIXES):
        rl_info = auth_limiter.check(client_ip)
        if not rl_info.allowed:
            _audit_auth_event("brute_force_blocked", request, status="block")
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests"},
                headers=rl_info.headers(),
            )
        request.state.rate_limit_headers = rl_info.headers()

    # Exempt routes — return None to let the request through without any
    # token verification. Used for genuinely-unauth endpoints (login, docs,
    # webhooks, OAuth callbacks).
    exempt_paths = [
        "/static",
        # NOT "/uploads" — that exempted the whole prefix while the StaticFiles
        # mount was rooted at the entire ~/.pocketpaw/uploads tree, so every
        # subsystem's files were served unauthenticated. The mount is now the
        # avatars directory alone (ee/pocketpaw_ee/cloud/__init__.py), and this
        # exemption is narrowed to match so re-widening the mount does not
        # silently inherit an unauthenticated prefix.
        "/uploads/avatars",
        "/favicon.ico",
        # Paw Bar glass app bundle (pawbar.js/css) — loaded by the public
        # concierge iframe on published sites; visitors have no session.
        # Read-only StaticFiles mount, same trust class as /static.
        "/pawbar-app",
        # NOTE: /ws, /v1/ws, /api/v1/ws are no longer exempted here — WebSocket
        # scopes are now authenticated at the middleware level (issue #883).
        # /api/v1/ws is in _WS_AUTH_OPTIONAL_PATHS for first-frame ws_ticket
        # auth; its handler does the full check itself.
        "/api/auth/login",
        "/api/v1/docs",
        "/api/v1/redoc",
        "/api/v1/openapi.json",
        "/webhook/whatsapp",
        "/webhook/inbound",
        "/api/v1/meetings/webhooks/",
        "/api/whatsapp/qr",
        "/api/v1/whatsapp/qr",
        # /oauth/callback (integration OAuth) is deliberately NOT exempt: it
        # stores provider tokens, and the browser that started the flow carries
        # the same credentials back on the provider's redirect.
        "/api/mcp/oauth/callback",
        "/api/v1/mcp/oauth/callback",
        "/api/v1/oauth/token",
        "/api/v1/oauth/register",
        "/.well-known/oauth-authorization-server",
        # NOTE: /api/v1/auth/login, /register, /bearer/login are NOT exempt.
        # They have no token (the user is acquiring one) but must still pass
        # through the login_limiter branch below — see the (ip, email) bucket
        # near the top of _auth_dispatch.
        "/api/v1/auth/me",
        "/api/v1/license",
        "/ws/cloud",
    ]

    # Shared-prefix routes — pocketpaw_ee.cloud mounts JWT-authed routers at
    # these paths, but the non-ee v1 routers (pocketpaw.api.v1.chat/sessions)
    # also mount there and rely on require_scope() reading
    # request.state.full_access.
    # We must run the token-verification cascade so dashboard session cookies
    # populate state, but skip the final 401 — ee routes authenticate at the
    # route level via fastapi-users (#888 follow-up).
    auth_optional_prefixes = ("/api/v1/",)

    for exempt in exempt_paths:
        if path.startswith(exempt):
            return None  # allow through

    is_auth_optional = any(path.startswith(p) for p in auth_optional_prefixes)

    # Rate limiting.
    #
    # /api/auth/session is a master-token-exchange endpoint — keep its per-IP
    # auth_limiter guard HERE, before auth, alongside the login / qr brute-force
    # buckets above. An attacker hitting it has no valid token yet, so a per-IP
    # cap is exactly right.
    #
    # The GENERAL per-IP api_limiter is deferred until AFTER the auth cascade
    # below (P1b). It used to fire here, keyed solely on client_ip, which meant
    # the paw-enterprise desktop editor — every /api/v1/* call coming from the
    # single localhost IP (127.0.0.1) — shared ONE 30-token bucket and tripped
    # 429 "Too many requests" under moderate editing. Authenticated full-access
    # traffic is already trusted; api-key traffic has its own per-key bucket;
    # only UNauthenticated /api callers still need the per-IP cap. So we run the
    # api_limiter once full_access / is_valid are known. See the deferred block
    # after step 6 below.
    client_ip = request.client.host if request.client else "unknown"
    if request.url.path == "/api/auth/session":
        rl_info = auth_limiter.check(client_ip)
        if not rl_info.allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests"},
                headers=rl_info.headers(),
            )
        # Stash rate limit info to add response headers later
        request.state.rate_limit_headers = rl_info.headers()

    # Check for token in query or header
    token = request.query_params.get("token")
    auth_header = request.headers.get("Authorization")
    current_token = get_access_token()

    is_valid = False
    # full_access means "bypass scope checks" (issue #888). Set by the
    # master/session/cookie/localhost paths — NOT by API key or OAuth auth.
    # Defensive default: preserve any upstream-set value so the EE auth
    # bridge middleware (mounted by ``mount_cloud()``) can mark admin/owner
    # cloud users as full-access before we get here.
    if getattr(request.state, "full_access", False):
        is_valid = True
    else:
        request.state.full_access = False

    # 1. Check Query Param (master token or session token)
    if token:
        if hmac.compare_digest(token, current_token):
            is_valid = True
            request.state.full_access = True
        elif ":" in token and verify_session_token(token, current_token):
            is_valid = True
            request.state.full_access = True

    # 2. Check Header
    elif auth_header:
        bearer_value = (
            auth_header.removeprefix("Bearer ").strip() if auth_header.startswith("Bearer ") else ""
        )
        if hmac.compare_digest(bearer_value, current_token):
            is_valid = True
            request.state.full_access = True
        elif ":" in bearer_value and verify_session_token(bearer_value, current_token):
            is_valid = True
            request.state.full_access = True

    # 3. Check HTTP-only session cookie
    if not is_valid:
        cookie_token = request.cookies.get("pocketpaw_session")
        if cookie_token:
            if hmac.compare_digest(cookie_token, current_token):
                is_valid = True
                request.state.full_access = True
            elif ":" in cookie_token and verify_session_token(cookie_token, current_token):
                is_valid = True
                request.state.full_access = True

    # 4. Check API key (pp_* prefix)
    if not is_valid:
        api_key_value = None
        if token and token.startswith("pp_"):
            api_key_value = token
        elif auth_header and "pp_" in auth_header:
            api_key_value = (
                auth_header.removeprefix("Bearer ").strip()
                if auth_header.startswith("Bearer ")
                else ""
            )
        if api_key_value and api_key_value.startswith("pp_"):
            try:
                from pocketpaw.api.api_keys import get_api_key_manager
                from pocketpaw.security.rate_limiter import get_api_key_limiter

                mgr = get_api_key_manager()
                record = mgr.verify(api_key_value)
                if record:
                    # Per-API-key rate limit
                    key_rl = get_api_key_limiter().check(f"apikey:{record.id}")
                    if not key_rl.allowed:
                        return JSONResponse(
                            status_code=429,
                            content={"detail": "API key rate limit exceeded"},
                            headers=key_rl.headers(),
                        )
                    request.state.rate_limit_headers = key_rl.headers()
                    is_valid = True
                    request.state.api_key = record
            except Exception:
                logger.warning("API key validation raised an unexpected error", exc_info=True)

    # 5. Check OAuth2 access token (ppat_* prefix)
    if not is_valid:
        oauth_value = None
        if token and token.startswith("ppat_"):
            oauth_value = token
        elif auth_header:
            bearer = (
                auth_header.removeprefix("Bearer ").strip()
                if auth_header.startswith("Bearer ")
                else ""
            )
            if bearer.startswith("ppat_"):
                oauth_value = bearer
        if oauth_value:
            try:
                from pocketpaw.api.oauth2.server import get_oauth_server

                server = get_oauth_server()
                oauth_token = server.verify_unbound_access_token(oauth_value)
                if oauth_token:
                    is_valid = True
                    request.state.oauth_token = oauth_token
            except Exception:
                logger.warning("OAuth2 token validation raised an unexpected error", exc_info=True)

    # 6. Allow genuine localhost (not tunneled proxies)
    if not is_valid and _is_genuine_localhost(request):
        is_valid = True
        request.state.full_access = True

    # 7. Short-lived signed grant for uploaded files.
    # Minted by the authed ``/uploads/{id}/grant`` endpoint; lets the bytes be
    # loaded from ``<img src>`` / ``<a href download>`` where a Bearer header
    # cannot be attached. Scope: GETs only, path-bound, 5-minute TTL by default.
    if not is_valid and request.method == "GET":
        if _verify_upload_grant(request, current_token):
            is_valid = True

    # Allow frontend assets (/, /static/*, /uploads/avatars/*) through for SPA
    # bootstrap. Narrowed from "/uploads/" for the reason given on exempt_paths.
    if (
        request.url.path == "/"
        or request.url.path.startswith("/static/")
        or request.url.path.startswith("/uploads/avatars/")
    ):
        return None  # allow through

    # Deferred general per-IP api_limiter (P1b).
    #
    # Runs now that the auth cascade above has set is_valid / full_access.
    # Authenticated callers are EXEMPT from this per-IP bucket:
    #   - full_access (master token / dashboard session / genuine localhost) is
    #     already fully trusted; the desktop editor fans many /api/v1/* calls
    #     out of the single localhost IP, which one 30-token bucket can't hold.
    #   - api-key callers already passed their own per-key limiter above
    #     (apikey:<id>); the per-IP bucket would only double-limit them.
    #   - oauth callers authenticated by token, not by IP.
    #   - cloud users whose fastapi-users JWT the EE auth bridge resolved to an
    #     active, non-revoked user (``ee_user_authenticated``), guests included.
    #     A static SPA reload fans out 20+ /api/v1/* calls, which a 30-token
    #     bucket cannot absorb. The flag only skips this bucket: it sets neither
    #     is_valid nor full_access, so it grants no route access (their routes
    #     authenticate the JWT themselves, and non-/api/v1/ paths still 401
    #     below). Minting a guest JWT is capped separately by
    #     ``guest_mint_limiter`` (3/hr per IP).
    # Everyone else (anonymous, garbage/revoked/inactive-user tokens) stays on
    # the per-IP api_limiter, so the brute-force / abuse cap is preserved. The
    # separate login / auth-session / qr buckets are untouched.
    if not is_valid and not getattr(request.state, "ee_user_authenticated", False):
        rl_info = api_limiter.check(client_ip)
        if not rl_info.allowed:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests"},
                headers=rl_info.headers(),
            )
        request.state.rate_limit_headers = rl_info.headers()

    # Require auth for ALL remaining paths — not only /api* and /ws*.
    # Previously only API/WS paths were gated here, meaning any non-exempt
    # path that didn't start with /api or /ws (e.g. /internal/*, /v1/agents)
    # would silently fall through unauthenticated.
    #
    # auth_optional_prefixes (ee.cloud shared paths) skip this 401 because
    # their routes authenticate at the route level via fastapi-users JWT.
    # State populated above (full_access from dashboard session cookies, etc.)
    # is still available to any non-ee router mounted at the same prefix.
    if not is_valid and not is_auth_optional:
        return JSONResponse(status_code=401, content={"detail": "Unauthorized"})

    return None  # allow through


# Backward-compat alias (was previously registered via app.middleware("http"))
auth_middleware = _auth_dispatch


# ---------------------------------------------------------------------------
# Session Token Exchange
# ---------------------------------------------------------------------------


@auth_router.post("/api/auth/session")
async def exchange_session_token(request: Request):
    """Exchange a master access token for a time-limited session token.

    The client sends the master token in the Authorization header;
    a short-lived HMAC session token is returned.
    """
    auth_header = request.headers.get("Authorization", "")
    bearer = (
        auth_header.removeprefix("Bearer ").strip() if auth_header.startswith("Bearer ") else ""
    )
    master = get_access_token()
    if bearer != master:
        return JSONResponse(status_code=401, content={"detail": "Invalid master token"})

    settings = Settings.load()
    session_token = create_session_token(master, ttl_hours=settings.session_token_ttl_hours)
    return {"session_token": session_token, "expires_in_hours": settings.session_token_ttl_hours}


# ---------------------------------------------------------------------------
# Cookie-Based Login
# ---------------------------------------------------------------------------


@auth_router.post("/api/auth/login")
async def cookie_login(request: Request):
    """Validate access token and set an HTTP-only session cookie.

    Expects JSON body ``{"token": "..."}`` with the master access token,
    an OAuth2 access token (``ppat_*``), or an API key (``pp_*``).
    Returns an HMAC session token in an HTTP-only cookie so the browser
    sends it automatically on all subsequent requests (including WebSocket
    handshakes). This is more secure than localStorage because JavaScript
    cannot read the cookie value.
    """
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"detail": "Invalid JSON body"})

    submitted = body.get("token", "").strip()
    master = get_access_token()

    is_valid = hmac.compare_digest(submitted, master)
    # Accept OAuth2 access tokens (ppat_*)
    if not is_valid and submitted.startswith("ppat_"):
        try:
            from pocketpaw.api.oauth2.server import get_oauth_server

            if get_oauth_server().verify_unbound_access_token(submitted) is not None:
                is_valid = True
        except Exception:
            logger.warning("OAuth2 token verification error during login", exc_info=True)
    # Accept API keys (pp_*)
    if not is_valid and submitted.startswith("pp_") and not submitted.startswith("ppat_"):
        try:
            from pocketpaw.api.api_keys import get_api_key_manager

            if get_api_key_manager().verify(submitted) is not None:
                is_valid = True
        except Exception:
            logger.warning("API key verification error during login", exc_info=True)

    if not is_valid:
        _audit_auth_event("login_failed", request, status="block")
        return JSONResponse(status_code=401, content={"detail": "Invalid access token"})

    settings = Settings.load()
    session_token = create_session_token(master, ttl_hours=settings.session_token_ttl_hours)
    max_age = settings.session_token_ttl_hours * 3600

    _audit_auth_event("login_success", request, status="success")

    response = JSONResponse(content={"ok": True})
    response.set_cookie(
        key="pocketpaw_session",
        value=session_token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=max_age,
        secure=is_request_secure(request),
    )
    return response


@auth_router.post("/api/auth/logout")
async def cookie_logout(request: Request):
    """Clear the session cookie."""
    _audit_auth_event("logout", request, status="success")
    response = JSONResponse(content={"ok": True})
    response.delete_cookie(key="pocketpaw_session", path="/")
    return response


# ---------------------------------------------------------------------------
# QR Code & Token API
# ---------------------------------------------------------------------------


@auth_router.get("/api/qr")
async def get_qr_code(request: Request):
    """Generate QR login code.

    Requires authentication — the caller must already have a valid session.
    Generates a short-lived (60 s) one-time pairing token embedded in the QR URL.
    """
    import qrcode

    # Logic: If tunnel is active, use tunnel URL. Else local IP.
    host = request.headers.get("host")

    # Check for ACTIVE tunnel first to prioritize it
    tunnel = get_tunnel_manager()
    status = tunnel.get_status()

    # Short-lived pairing token (60 seconds) — scoped to the QR pairing flow
    # so a leaked QR code cannot grant long-lived access.
    qr_token = create_session_token(get_access_token(), ttl_hours=0, ttl_seconds=60)

    if status.get("active") and status.get("url"):
        login_url = f"{status['url']}/?token={qr_token}"
    else:
        # Fallback to current request host (localhost or network IP)
        protocol = "https" if "trycloudflare" in str(host) else "http"
        login_url = f"{protocol}://{host}/?token={qr_token}"

    _audit_auth_event("qr_code_generated", request, status="success")

    img = qrcode.make(login_url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    return StreamingResponse(buf, media_type="image/png")


@auth_router.post("/api/token/regenerate")
async def regenerate_access_token(request: Request):
    """Regenerate access token (invalidates old sessions)."""
    # This endpoint implies you are already authorized (middleware checks it)
    new_token = regenerate_token()
    _audit_auth_event("token_regenerated", request, status="success")
    return {"token": new_token}
