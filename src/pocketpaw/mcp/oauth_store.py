"""MCP OAuth Token Storage — file-based persistence for MCP OAuth tokens.

Implements the MCP SDK's ``TokenStorage`` protocol for persisting OAuth tokens
and client registration info to ``~/.pocketpaw/mcp_oauth/{server_name}.json``.
Also keeps when the tokens were saved (so a later process can tell an expired
access token from a live one and refresh it), small extra values such as
discovered OAuth metadata, and can delete the whole file.

Invariants: the directory is 0700 and every write is atomic and 0600 from the
first byte (a fresh temp file in the same directory, fsynced, then
``os.replace``d over the target, which replaces a symlink rather than writing
through it). Token values are never logged: parse failures log only the error
type and field locations, never pydantic's message (it quotes the input).
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import time
from pathlib import Path

from pocketpaw.config import get_config_dir

logger = logging.getLogger(__name__)


def _get_oauth_dir() -> Path:
    """Get/create the MCP OAuth token directory, owner-only (0700)."""
    d = get_config_dir() / "mcp_oauth"
    d.mkdir(mode=0o700, exist_ok=True)
    try:
        if d.stat().st_mode & 0o077:
            os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _safe_error(exc: Exception) -> str:
    """Error type plus field locations; never the message, which can quote a token."""
    errors = getattr(exc, "errors", None)
    if callable(errors):
        try:
            locs = ", ".join(
                ".".join(str(part) for part in err.get("loc", ())) or "?"
                for err in errors(include_input=False, include_url=False)
            )
            return f"{type(exc).__name__} at {locs}"
        except Exception:
            pass
    return type(exc).__name__


class MCPTokenStorage:
    """File-based token storage for MCP OAuth at ~/.pocketpaw/mcp_oauth/{name}.json.

    Stores both OAuth tokens and dynamic client registration info.
    Files are chmod 0600 (owner-only read/write).
    """

    def __init__(self, server_name: str) -> None:
        self._server_name = server_name
        self._path = _get_oauth_dir() / f"{server_name}.json"

    def _load(self) -> dict:
        if not self._path.exists():
            return {}
        try:
            return json.loads(self._path.read_text())
        except (json.JSONDecodeError, OSError) as e:
            logger.warning("Failed to load MCP OAuth data for %s: %s", self._server_name, e)
            return {}

    def _save(self, data: dict) -> None:
        # A fresh 0600 temp file, then an atomic replace: never readable by others,
        # never half-written, and a symlink at the path is replaced, not followed.
        tmp = self._path.with_name(f".{self._path.name}.{secrets.token_hex(8)}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w") as f:
                f.write(json.dumps(data, indent=2))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    async def get_tokens(self):
        """Get stored OAuth tokens."""
        from mcp.shared.auth import OAuthToken

        data = self._load()
        tokens_data = data.get("tokens")
        if not tokens_data:
            return None
        try:
            return OAuthToken.model_validate(tokens_data)
        except Exception as e:
            logger.warning(
                "Failed to parse MCP OAuth tokens for %s: %s", self._server_name, _safe_error(e)
            )
            return None

    async def set_tokens(self, tokens) -> None:
        """Store OAuth tokens."""
        data = self._load()
        data["tokens"] = tokens.model_dump()
        data["tokens_saved_at"] = time.time()
        self._save(data)
        logger.debug("Saved MCP OAuth tokens for %s", self._server_name)

    async def get_client_info(self):
        """Get stored client registration info."""
        from mcp.shared.auth import OAuthClientInformationFull

        data = self._load()
        client_data = data.get("client_info")
        if not client_data:
            return None
        try:
            client_info = OAuthClientInformationFull.model_validate(client_data)

            # Some OAuth servers return a client_secret but omit
            # token_endpoint_auth_method in registration responses.
            # In that case, default to client_secret_post so token exchange
            # includes the secret instead of failing with 4xx errors.
            if client_info.token_endpoint_auth_method is None:
                inferred_auth_method = "client_secret_post" if client_info.client_secret else "none"
                client_info = client_info.model_copy(
                    update={"token_endpoint_auth_method": inferred_auth_method}
                )

            return client_info
        except Exception as e:
            logger.warning(
                "Failed to parse MCP OAuth client info for %s: %s",
                self._server_name,
                _safe_error(e),
            )
            return None

    async def set_client_info(self, client_info) -> None:
        """Store client registration info."""
        data = self._load()
        data["client_info"] = client_info.model_dump(mode="json")
        self._save(data)
        logger.debug("Saved MCP OAuth client info for %s", self._server_name)

    def token_expiry_time(self) -> float | None:
        """Epoch seconds the stored access token expires, if known."""
        data = self._load()
        expires_in = (data.get("tokens") or {}).get("expires_in")
        saved_at = data.get("tokens_saved_at")
        if expires_in is None or saved_at is None:
            return None
        return float(saved_at) + float(expires_in)

    def get_value(self, key: str):
        """An extra value stored beside the tokens (e.g. discovered metadata)."""
        return self._load().get(key)

    def set_value(self, key: str, value) -> None:
        data = self._load()
        data[key] = value
        self._save(data)

    def clear(self) -> bool:
        """Delete everything stored for this server. True if a file was removed."""
        try:
            self._path.unlink()
            return True
        except FileNotFoundError:
            return False
