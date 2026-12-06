# OAuth client resolution for third-party MCP hosts: dynamic registration
# (RFC 7591) and Client ID Metadata Documents (CIMD).
#
# ``resolve_client`` is the one lookup authorize, consent and the RFC token
# endpoint use: a stored client (desktop or DCR) first, then, when the
# client_id is an https URL, its metadata document. DCR and CIMD clients are
# ``untrusted``: public (no secret, auth method ``none``), PKCE S256 only, and
# limited to the MCP scopes (``sites:*``, ``growth:*``); the route layer also requires their
# ``resource`` to be ``<issuer>/mcp``.
#
# CIMD documents are fetched only through ``pocketpaw.security``: the URL must
# pass ``validate_external_url_strict`` (https, no internal host), then
# ``safe_get_streamed`` (DNS-pinned public IP, 64 KB cap) with a 5 s total
# budget. ``safe_get_streamed`` has no no-redirect switch (it re-validates each
# hop), so the final URL must equal the client_id. Any redirect, non-200,
# non-JSON, oversized or mismatched document is refused. Good documents are
# cached per process for an hour. Documents and their contents are never logged.

from __future__ import annotations

import asyncio
import json
import time
from urllib.parse import urlsplit

from pocketpaw.api.oauth2.models import MCP_SCOPES, OAuthClient
from pocketpaw.api.oauth2.server import _valid_resource
from pocketpaw.security.safe_fetch import SafeFetchError, safe_get_streamed
from pocketpaw.security.url_validators import validate_external_url_strict

MAX_CLIENT_NAME = 100
MAX_REDIRECT_URIS = 10
MAX_URI_LEN = 512
CIMD_MAX_BYTES = 64 * 1024
CIMD_TIMEOUT = 5.0
CIMD_TTL = 3600.0
_CIMD_CACHE_MAX = 1000
_ALLOWED_GRANTS = {"authorization_code", "refresh_token"}

# client_id -> (expires_at, client)
_cimd_cache: dict[str, tuple[float, OAuthClient]] = {}


class InvalidMetadata(ValueError):
    """Client metadata refused; ``error`` is the RFC 7591 error code."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(description)
        self.error = error
        self.description = description


def _valid_redirect_uri(uri: object) -> bool:
    """https, or http on localhost/127.0.0.1/[::1]; no ``#`` at all, no userinfo."""
    if not isinstance(uri, str) or len(uri) > MAX_URI_LEN or "#" in uri:
        return False
    return _valid_resource(uri) and "@" not in urlsplit(uri).netloc


def validate_metadata(data: object) -> tuple[str, list[str]]:
    """Check RFC 7591 client metadata; return (client_name, redirect_uris)."""
    if not isinstance(data, dict):
        raise InvalidMetadata("invalid_client_metadata", "body must be a JSON object")
    uris = data.get("redirect_uris")
    if not isinstance(uris, list) or not uris or len(uris) > MAX_REDIRECT_URIS:
        raise InvalidMetadata("invalid_redirect_uri", "1 to 10 redirect_uris are required")
    if not all(_valid_redirect_uri(u) for u in uris):
        raise InvalidMetadata(
            "invalid_redirect_uri", "redirect_uris must be https (http only on localhost)"
        )
    name = data.get("client_name", "")
    if not isinstance(name, str) or len(name) > MAX_CLIENT_NAME:
        raise InvalidMetadata("invalid_client_metadata", "client_name must be <= 100 characters")
    grants = data.get("grant_types", ["authorization_code"])
    if not isinstance(grants, list) or not set(grants) <= _ALLOWED_GRANTS:
        raise InvalidMetadata("invalid_client_metadata", "unsupported grant_types")
    responses = data.get("response_types", ["code"])
    if not isinstance(responses, list) or not set(responses) <= {"code"}:
        raise InvalidMetadata("invalid_client_metadata", "unsupported response_types")
    if data.get("token_endpoint_auth_method", "none") != "none":
        raise InvalidMetadata("invalid_client_metadata", "only public clients are supported")
    scope = data.get("scope", "")
    if not isinstance(scope, str) or not set(scope.split()) <= set(MCP_SCOPES):
        raise InvalidMetadata(
            "invalid_client_metadata", "only sites:* and growth:* scopes are supported"
        )
    return name.strip(), list(dict.fromkeys(uris))


def _valid_cimd_url(url: str) -> bool:
    """The CIMD client_id shape: https, a real path, no query/fragment/userinfo."""
    if len(url) > MAX_URI_LEN:
        return False
    parts = urlsplit(url)
    segments = parts.path.split("/")
    return (
        parts.scheme == "https"
        and parts.path not in ("", "/")
        and not parts.query
        and not parts.fragment
        and "@" not in parts.netloc
        and "." not in segments
        and ".." not in segments
    )


async def _fetch_cimd(url: str) -> OAuthClient | None:
    if not _valid_cimd_url(url):
        return None
    try:
        validate_external_url_strict(url)
        result = await asyncio.wait_for(
            safe_get_streamed(
                url,
                max_bytes=CIMD_MAX_BYTES + 1,
                timeout=CIMD_TIMEOUT,
                allowed_content_types=("application/json",),
            ),
            CIMD_TIMEOUT,
        )
    except (SafeFetchError, ValueError, TimeoutError, OSError):
        return None
    except Exception:  # any transport failure (httpx errors) is a refusal
        return None
    if result.status_code != 200 or result.truncated or result.final_url != url:
        return None
    try:
        doc = json.loads(result.text)
        if not isinstance(doc, dict) or doc.get("client_id") != url:
            return None
        if "client_secret" in doc:
            return None
        name, uris = validate_metadata(doc)
    except (ValueError, InvalidMetadata):
        return None
    return OAuthClient(
        client_id=url,
        client_name=name or (urlsplit(url).hostname or url),
        redirect_uris=uris,
        allowed_scopes=list(MCP_SCOPES),
        registration="cimd",
    )


async def resolve_client(client_id: str, storage=None) -> OAuthClient | None:
    """A stored client (desktop or DCR), else the client a CIMD URL describes."""
    if storage is None:
        from pocketpaw.api.oauth2.server import get_oauth_server

        storage = get_oauth_server().storage
    client = storage.get_client(client_id)
    if client is not None or not client_id.startswith("https://"):
        return client
    now = time.monotonic()
    hit = _cimd_cache.get(client_id)
    if hit and hit[0] > now:
        return hit[1]
    client = await _fetch_cimd(client_id)
    if client is not None:
        if len(_cimd_cache) >= _CIMD_CACHE_MAX:
            _cimd_cache.pop(next(iter(_cimd_cache)))
        _cimd_cache[client_id] = (now + CIMD_TTL, client)
    return client
