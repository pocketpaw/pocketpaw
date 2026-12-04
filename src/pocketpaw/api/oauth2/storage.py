# OAuth2 token and code storage.
#
# File-backed token persistence — tokens survive server restarts.
# Dynamically registered (RFC 7591) clients persist in a separate
# ``oauth_clients.json`` beside the tokens file (atomic rewrite, off the event
# loop), capped at MAX_DCR_CLIENTS. A DCR client with no token exchange after
# DCR_UNUSED_TTL is pruned on load and on register near the cap.
# Auth codes remain in-memory (short-lived, 10 min TTL).
# Fail closed on legacy grants: a code or token without the current grant_v is
# skipped on load (so the next save drops it) and invisible to every lookup.

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from pocketpaw.api.oauth2.models import (
    GRANT_VERSION,
    AuthorizationCode,
    OAuthClient,
    OAuthToken,
)

logger = logging.getLogger(__name__)

# Default desktop client — always registered
DEFAULT_DESKTOP_CLIENT = OAuthClient(
    client_id="pocketpaw-desktop",
    client_name="PocketPaw Desktop",
    redirect_uris=[
        "tauri://oauth-callback",
        "http://localhost:1420/oauth-callback",
        "http://localhost/",
    ],
    # Note: http://localhost/ with any port is accepted per RFC 8252 (loopback redirect).
    allowed_scopes=[
        "chat",
        "sessions",
        "settings:read",
        "settings:write",
        "channels",
        "memory",
        "admin",
    ],
)


MAX_DCR_CLIENTS = 10_000
DCR_UNUSED_TTL = 24 * 3600  # seconds a DCR client may sit without a token exchange


def _current(record: AuthorizationCode | OAuthToken | None) -> bool:
    """True only for a record issued under the current consent rules."""
    return record is not None and record.grant_v == GRANT_VERSION


def _default_persist_path() -> Path:
    from pocketpaw.config import get_config_dir

    return get_config_dir() / "oauth_tokens.json"


class OAuthStorage:
    """File-backed OAuth2 storage.

    Auth codes are in-memory only (ephemeral, 10 min TTL).
    Tokens are persisted to disk so refresh tokens survive restarts.
    """

    def __init__(self, persist_path: Path | None = None):
        self._clients: dict[str, OAuthClient] = {
            DEFAULT_DESKTOP_CLIENT.client_id: DEFAULT_DESKTOP_CLIENT,
        }
        self._codes: dict[str, AuthorizationCode] = {}
        self._tokens: dict[str, OAuthToken] = {}  # keyed by access_token
        self._refresh_index: dict[str, str] = {}  # refresh_token → access_token
        self._persist_path = persist_path
        self._clients_lock = threading.Lock()
        self._load_tokens()
        self._load_clients()

    def _get_path(self) -> Path:
        if self._persist_path is not None:
            return self._persist_path
        return _default_persist_path()

    def _load_tokens(self) -> None:
        """Load tokens from disk on startup."""
        path = self._get_path()
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text())
            now = datetime.now(UTC)
            for entry in data:
                token = OAuthToken(
                    access_token=entry["access_token"],
                    refresh_token=entry["refresh_token"],
                    client_id=entry["client_id"],
                    scope=entry["scope"],
                    token_type=entry.get("token_type", "Bearer"),
                    expires_at=datetime.fromisoformat(entry["expires_at"])
                    if entry.get("expires_at")
                    else None,
                    created_at=datetime.fromisoformat(entry["created_at"])
                    if entry.get("created_at")
                    else now,
                    revoked=entry.get("revoked", False),
                    resource=entry.get("resource"),
                    user_id=entry.get("user_id"),
                    workspace_id=entry.get("workspace_id"),
                    grant_v=entry.get("grant_v"),
                )
                if not _current(token):
                    continue
                self._tokens[token.access_token] = token
                self._refresh_index[token.refresh_token] = token.access_token
            logger.debug("Loaded %d OAuth tokens from %s", len(self._tokens), path)
        except (json.JSONDecodeError, OSError, KeyError) as exc:
            logger.warning("Failed to load OAuth tokens from %s: %s", path, exc)

    def _save_tokens(self) -> None:
        """Persist tokens to disk."""
        path = self._get_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        data = []
        for token in self._tokens.values():
            data.append(
                {
                    "access_token": token.access_token,
                    "refresh_token": token.refresh_token,
                    "client_id": token.client_id,
                    "scope": token.scope,
                    "token_type": token.token_type,
                    "expires_at": token.expires_at.isoformat() if token.expires_at else None,
                    "created_at": token.created_at.isoformat(),
                    "revoked": token.revoked,
                    "resource": token.resource,
                    "user_id": token.user_id,
                    "workspace_id": token.workspace_id,
                    "grant_v": token.grant_v,
                }
            )
        path.write_text(json.dumps(data, indent=2))
        try:
            path.chmod(0o600)
        except OSError:
            pass

    def _clients_path(self) -> Path:
        return self._get_path().with_name("oauth_clients.json")

    def _load_clients(self) -> None:
        path = self._clients_path()
        if not path.exists():
            return
        issued = {t.client_id for t in self._tokens.values()}
        now = time.time()
        try:
            for entry in json.loads(path.read_text()):
                client = OAuthClient(
                    client_id=entry["client_id"],
                    client_name=entry["client_name"],
                    redirect_uris=list(entry["redirect_uris"]),
                    allowed_scopes=list(entry["allowed_scopes"]),
                    registration="dcr",
                    created_at=float(entry.get("created_at") or now),
                    token_issued=bool(entry.get("token_issued")),
                )
                client.token_issued = client.token_issued or client.client_id in issued
                self._clients.setdefault(client.client_id, client)
        except (json.JSONDecodeError, OSError, KeyError, TypeError, ValueError) as exc:
            logger.warning("Failed to load OAuth clients from %s: %s", path, exc)
        self._prune_dcr()

    def _prune_dcr(self) -> int:
        """Drop DCR clients that never got a token within DCR_UNUSED_TTL."""
        cutoff = time.time() - DCR_UNUSED_TTL
        stale = [
            cid
            for cid, c in self._clients.items()
            if c.registration == "dcr" and not c.token_issued and c.created_at < cutoff
        ]
        for cid in stale:
            del self._clients[cid]
        return len(stale)

    def _save_clients(self) -> None:
        """Atomically rewrite the DCR client file (temp file + os.replace). Blocking."""
        with self._clients_lock:
            rows = [
                {
                    "client_id": c.client_id,
                    "client_name": c.client_name,
                    "redirect_uris": c.redirect_uris,
                    "allowed_scopes": c.allowed_scopes,
                    "created_at": c.created_at,
                    "token_issued": c.token_issued,
                }
                for c in list(self._clients.values())
                if c.registration == "dcr"
            ]
            path = self._clients_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(rows, indent=2))
            try:
                tmp.chmod(0o600)
            except OSError:
                pass
            os.replace(tmp, path)

    def get_client(self, client_id: str) -> OAuthClient | None:
        return self._clients.get(client_id)

    async def register_client(self, client: OAuthClient) -> bool:
        """Store a dynamically registered client. False when the store is full.

        Near the cap, unused clients past DCR_UNUSED_TTL are pruned first. The
        file write runs in a worker thread.
        """
        if client.client_id in self._clients:
            return False
        dcr = sum(c.registration == "dcr" for c in self._clients.values())
        if dcr >= MAX_DCR_CLIENTS * 0.9:
            dcr -= self._prune_dcr()
        if dcr >= MAX_DCR_CLIENTS:
            return False
        self._clients[client.client_id] = client
        await asyncio.to_thread(self._save_clients)
        return True

    def mark_client_used(self, client_id: str) -> None:
        """Record that a DCR client completed a token exchange (it is kept from now on)."""
        client = self._clients.get(client_id)
        if client is None or client.registration != "dcr" or client.token_issued:
            return
        client.token_issued = True
        try:
            asyncio.get_running_loop().run_in_executor(None, self._save_clients)
        except RuntimeError:
            self._save_clients()

    def store_code(self, code: AuthorizationCode) -> None:
        self._codes[code.code] = code

    def get_code(self, code: str) -> AuthorizationCode | None:
        record = self._codes.get(code)
        return record if _current(record) else None

    def mark_code_used(self, code: str) -> None:
        if code in self._codes:
            self._codes[code].used = True

    def store_token(self, token: OAuthToken) -> None:
        self._tokens[token.access_token] = token
        self._refresh_index[token.refresh_token] = token.access_token
        self._save_tokens()

    def get_token(self, access_token: str) -> OAuthToken | None:
        record = self._tokens.get(access_token)
        return record if _current(record) else None

    def get_token_by_refresh(self, refresh_token: str) -> OAuthToken | None:
        access_token = self._refresh_index.get(refresh_token)
        if access_token:
            return self.get_token(access_token)
        return None

    def revoke_token(self, access_token: str) -> bool:
        token = self._tokens.get(access_token)
        if token and not token.revoked:
            token.revoked = True
            self._save_tokens()
            return True
        return False

    def remove_refresh_token(self, refresh_token: str) -> None:
        """Remove a refresh token from the index so it cannot be reused."""
        self._refresh_index.pop(refresh_token, None)

    def revoke_by_refresh(self, refresh_token: str) -> bool:
        access_token = self._refresh_index.get(refresh_token)
        if access_token:
            return self.revoke_token(access_token)
        return False

    def cleanup_expired(self) -> None:
        """Remove expired codes and tokens."""
        now = datetime.now(UTC)
        # Codes expire after 10 minutes
        expired_codes = [
            k
            for k, v in self._codes.items()
            if (now - v.created_at).total_seconds() > 600 or v.used
        ]
        for k in expired_codes:
            del self._codes[k]

        # Tokens expire based on expires_at
        expired_tokens = [k for k, v in self._tokens.items() if v.expires_at and now > v.expires_at]
        changed = bool(expired_tokens)
        for k in expired_tokens:
            token = self._tokens.pop(k)
            self._refresh_index.pop(token.refresh_token, None)

        if changed:
            self._save_tokens()
