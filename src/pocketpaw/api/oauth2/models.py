# OAuth2 data models: clients, authorization codes, issued tokens.
#
# ``resource`` (RFC 8707) is the audience a code/token is bound to; None means an
# unbound token (the desktop client). Consumers such as the public MCP layer read
# ``OAuthToken.resource``, ``scopes``, ``user_id`` and ``workspace_id`` to decide
# whether to accept it. Consent stamps ``user_id`` and ``workspace_id`` from the
# signed-in cloud user (None when the instance owner consents on a self-hosted
# install). A consumer that needs a user must refuse None.
#
# ``grant_v`` marks records issued under the current consent rules. Storage
# treats any code or token without ``GRANT_VERSION`` as nonexistent, so tokens
# minted before a consent fix stop working and are dropped on the next save.
# Bump GRANT_VERSION to invalidate every outstanding grant.
#
# ``OAuthClient.registration`` says where a client came from: ``static``
# (built in, e.g. the desktop app), ``dcr`` (RFC 7591 self-registration) or
# ``cimd`` (a client ID metadata document URL). Only static clients are trusted.

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlparse

# Scopes for third-party (MCP) clients. A client that asks for no scope gets
# ``MCP_READ_SCOPES`` (every read, nothing that writes); writes are granted only
# when requested by name, and the MCP server asks for them (step-up) when a tool
# needs one.
SITES_SCOPES: tuple[str, ...] = ("sites:read", "sites:write", "sites:publish")
GROWTH_SCOPES: tuple[str, ...] = ("growth:read", "growth:write", "growth:propose")
MCP_SCOPES: tuple[str, ...] = SITES_SCOPES + GROWTH_SCOPES
MCP_READ_SCOPES: tuple[str, ...] = ("sites:read", "growth:read")

_LOOPBACK = ("localhost", "127.0.0.1", "::1")

# Version 2: consent requires a signed-in principal (codes/tokens before it are void).
GRANT_VERSION = 2


@dataclass
class OAuthClient:
    """Registered OAuth2 client."""

    client_id: str
    client_name: str
    redirect_uris: list[str] = field(default_factory=list)
    allowed_scopes: list[str] = field(default_factory=lambda: ["chat", "sessions"])
    registration: str = "static"  # "static" | "dcr" | "cimd"
    created_at: float = field(default_factory=time.time)  # epoch seconds
    token_issued: bool = False  # DCR: completed a token exchange, never pruned

    @property
    def untrusted(self) -> bool:
        """Self-registered (DCR) or metadata-document (CIMD) clients."""
        return self.registration != "static"

    def matches_redirect_uri(self, uri: str) -> bool:
        """Check if a redirect URI is allowed for this client.

        Per RFC 8252 Section 7.3, native apps using loopback redirects
        (http://localhost, http://127.0.0.1 or http://[::1]) may use any port. The port
        is excluded from the comparison; paths are normalized (empty → /).
        """
        if uri in self.redirect_uris:
            return True

        parsed = urlparse(uri)
        if parsed.scheme == "http" and parsed.hostname in _LOOPBACK:
            path = parsed.path or "/"
            for registered in self.redirect_uris:
                rp = urlparse(registered)
                if rp.scheme == "http" and rp.hostname in _LOOPBACK:
                    if path == (rp.path or "/"):
                        return True

        return False


@dataclass
class AuthorizationCode:
    """Short-lived authorization code for PKCE exchange."""

    code: str
    client_id: str
    redirect_uri: str
    scope: str
    code_challenge: str
    code_challenge_method: str  # "S256"
    resource: str | None = None  # RFC 8707 audience
    user_id: str | None = None  # who consented; None = the instance owner
    workspace_id: str | None = None  # the consenting user's active workspace
    grant_v: int | None = GRANT_VERSION
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    used: bool = False


@dataclass
class OAuthToken:
    """OAuth2 access + refresh token pair."""

    access_token: str
    refresh_token: str
    client_id: str
    scope: str
    token_type: str = "Bearer"
    expires_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    revoked: bool = False
    resource: str | None = None  # RFC 8707 audience; None = unbound
    user_id: str | None = None
    workspace_id: str | None = None
    grant_v: int | None = GRANT_VERSION

    @property
    def scopes(self) -> list[str]:
        return self.scope.split()
