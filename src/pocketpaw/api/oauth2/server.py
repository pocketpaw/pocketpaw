# OAuth2 Authorization Server with PKCE support.
#
# Authorization code flow with PKCE S256 (RFC 7636) for the desktop app and
# third-party MCP clients. An optional ``resource`` (RFC 8707) binds the code,
# the access token and every refreshed token to one audience; a request for a
# different resource later is refused with ``invalid_target``.
# ``verify_access_token`` is the lookup for ``ppat_`` tokens: the returned
# ``OAuthToken`` exposes ``resource``, ``scopes``, ``user_id`` and ``workspace_id``.
# Core API auth must use ``verify_unbound_access_token``: a resource-bound token
# is valid only at its resource (``/mcp``, which checks it itself).
# Requested scopes are checked against ``MCP_SCOPES`` for untrusted (DCR/CIMD)
# clients, so a scope added after registration needs no re-registration, and
# against the stored ``allowed_scopes`` for static clients.

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from pocketpaw.api.oauth2.models import MCP_SCOPES, AuthorizationCode, OAuthClient, OAuthToken
from pocketpaw.api.oauth2.storage import OAuthStorage

logger = logging.getLogger(__name__)

# Token lifetimes
ACCESS_TOKEN_TTL = timedelta(hours=1)
REFRESH_TOKEN_TTL = timedelta(days=30)
CODE_TTL = timedelta(minutes=10)


_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
MAX_RESOURCE_LEN = 512


def _valid_resource(resource: str) -> bool:
    """RFC 8707 resource: absolute https URI (http only on loopback), no fragment."""
    if len(resource) > MAX_RESOURCE_LEN:
        return False
    parsed = urlparse(resource)
    if not parsed.netloc or parsed.fragment:
        return False
    return parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in _LOOPBACK)


class AuthorizationServer:
    """OAuth2 authorization server with PKCE."""

    def __init__(self, storage: OAuthStorage | None = None):
        self.storage = storage or OAuthStorage()

    def authorize(
        self,
        client_id: str,
        redirect_uri: str,
        scope: str,
        code_challenge: str,
        code_challenge_method: str = "S256",
        resource: str | None = None,
        user_id: str | None = None,
        workspace_id: str | None = None,
        client: OAuthClient | None = None,
    ) -> tuple[str | None, str | None]:
        """Create an authorization code for the PKCE flow.

        ``client`` is the already resolved client (a CIMD client is not in
        storage); without it the stored client is used.
        Returns (code, error). If error is not None, code is None.
        """
        if client is None or client.client_id != client_id:
            client = self.storage.get_client(client_id)
        if client is None:
            return None, "invalid_client"

        if not client.matches_redirect_uri(redirect_uri):
            return None, "invalid_redirect_uri"

        if code_challenge_method != "S256":
            return None, "invalid_code_challenge_method"

        if not code_challenge:
            return None, "missing_code_challenge"

        # Validate scopes. A DCR/CIMD client may ask for any MCP scope, whatever
        # list was stored when it registered; static clients keep their own list.
        requested = set(scope.split()) if scope else set()
        allowed = set(MCP_SCOPES if client.untrusted else client.allowed_scopes)
        if not requested.issubset(allowed):
            return None, "invalid_scope"

        if resource is not None and not _valid_resource(resource):
            return None, "invalid_target"
        if client.untrusted and resource is None:
            return None, "invalid_target"

        code = secrets.token_urlsafe(32)
        auth_code = AuthorizationCode(
            code=code,
            client_id=client_id,
            redirect_uri=redirect_uri,
            scope=scope,
            code_challenge=code_challenge,
            code_challenge_method=code_challenge_method,
            resource=resource,
            user_id=user_id,
            workspace_id=workspace_id,
        )
        self.storage.store_code(auth_code)
        return code, None

    def exchange(
        self,
        code: str,
        client_id: str,
        code_verifier: str,
        redirect_uri: str = "",
        resource: str | None = None,
    ) -> tuple[dict | None, str | None]:
        """Exchange an authorization code + verifier for tokens.

        Returns (token_dict, error).
        """
        auth_code = self.storage.get_code(code)
        if auth_code is None:
            return None, "invalid_code"

        if auth_code.used:
            return None, "code_already_used"

        # Check expiry
        now = datetime.now(UTC)
        if (now - auth_code.created_at) > CODE_TTL:
            return None, "code_expired"

        if auth_code.client_id != client_id:
            return None, "client_mismatch"

        if redirect_uri and auth_code.redirect_uri != redirect_uri:
            return None, "redirect_uri_mismatch"

        # PKCE verification: S256 = BASE64URL(SHA256(code_verifier))
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        if challenge != auth_code.code_challenge:
            return None, "invalid_code_verifier"

        if resource is not None and resource != auth_code.resource:
            return None, "invalid_target"

        # Mark code as used
        self.storage.mark_code_used(code)

        # Generate tokens
        access_token = f"ppat_{secrets.token_urlsafe(32)}"
        refresh_token = f"pprt_{secrets.token_urlsafe(32)}"

        token = OAuthToken(
            access_token=access_token,
            refresh_token=refresh_token,
            client_id=client_id,
            scope=auth_code.scope,
            expires_at=now + ACCESS_TOKEN_TTL,
            resource=auth_code.resource,
            user_id=auth_code.user_id,
            workspace_id=auth_code.workspace_id,
        )
        self.storage.store_token(token)
        self.storage.mark_client_used(client_id)

        try:
            from pocketpaw.security.audit import get_audit_logger

            get_audit_logger().log_api_event(
                action="oauth_token",
                target=f"client:{client_id}",
                scope=auth_code.scope,
            )
        except Exception:
            logger.warning("Failed to write audit log for OAuth2 token exchange", exc_info=True)

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "Bearer",
            "expires_in": int(ACCESS_TOKEN_TTL.total_seconds()),
            "scope": auth_code.scope,
        }, None

    def refresh(
        self, refresh_token: str, resource: str | None = None, client_id: str | None = None
    ) -> tuple[dict | None, str | None]:
        """Refresh an access token using a refresh token.

        The new token keeps the original ``resource``; asking for another one
        is refused and leaves the old token pair intact. A refresh token expires
        REFRESH_TOKEN_TTL after it was issued (each refresh issues a new one).
        A ``client_id``, when given, must be the client the token was issued to.

        Returns (token_dict, error).
        """
        old_token = self.storage.get_token_by_refresh(refresh_token)
        if old_token is None or old_token.revoked:
            return None, "invalid_refresh_token"
        if datetime.now(UTC) - old_token.created_at > REFRESH_TOKEN_TTL:
            return None, "invalid_refresh_token"
        if client_id is not None and client_id != old_token.client_id:
            return None, "client_mismatch"

        if resource is not None and resource != old_token.resource:
            return None, "invalid_target"

        # Revoke old token and remove old refresh token from index
        self.storage.revoke_token(old_token.access_token)
        self.storage.remove_refresh_token(refresh_token)

        # Generate new token pair
        now = datetime.now(UTC)
        new_access = f"ppat_{secrets.token_urlsafe(32)}"
        new_refresh = f"pprt_{secrets.token_urlsafe(32)}"

        token = OAuthToken(
            access_token=new_access,
            refresh_token=new_refresh,
            client_id=old_token.client_id,
            scope=old_token.scope,
            expires_at=now + ACCESS_TOKEN_TTL,
            resource=old_token.resource,
            user_id=old_token.user_id,
            workspace_id=old_token.workspace_id,
        )
        self.storage.store_token(token)

        try:
            from pocketpaw.security.audit import get_audit_logger

            get_audit_logger().log_api_event(
                action="oauth_token_refreshed",
                target=f"client:{old_token.client_id}",
                scope=old_token.scope,
            )
        except Exception:
            logger.warning("Failed to write audit log for OAuth2 token refresh", exc_info=True)

        return {
            "access_token": new_access,
            "refresh_token": new_refresh,
            "token_type": "Bearer",
            "expires_in": int(ACCESS_TOKEN_TTL.total_seconds()),
            "scope": old_token.scope,
        }, None

    def revoke(self, token: str) -> bool:
        """Revoke an access or refresh token."""
        revoked = self.storage.revoke_token(token)
        if not revoked:
            revoked = self.storage.revoke_by_refresh(token)

        if revoked:
            try:
                from pocketpaw.security.audit import AuditSeverity, get_audit_logger

                get_audit_logger().log_api_event(
                    action="oauth_token_revoked",
                    target="oauth_token",
                    severity=AuditSeverity.WARNING,
                )
            except Exception:
                logger.warning(
                    "Failed to write audit log for OAuth2 token revocation", exc_info=True
                )

        return revoked

    def verify_access_token(self, access_token: str) -> OAuthToken | None:
        """Verify an access token and return the token record if valid."""
        token = self.storage.get_token(access_token)
        if token is None or token.revoked:
            return None
        if token.expires_at and datetime.now(UTC) > token.expires_at:
            return None
        return token

    def verify_unbound_access_token(self, access_token: str) -> OAuthToken | None:
        """Like ``verify_access_token`` but refuses resource-bound tokens."""
        token = self.verify_access_token(access_token)
        if token is None or token.resource is not None:
            return None
        return token


# Singleton
_server: AuthorizationServer | None = None


def get_oauth_server() -> AuthorizationServer:
    global _server
    if _server is None:
        _server = AuthorizationServer()
    return _server


def reset_oauth_server() -> None:
    global _server
    _server = None
