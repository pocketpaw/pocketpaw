# nginx-combined HTTP access-log middleware for ``pocketpaw serve``.
#
# A raw ASGI middleware (same pattern as AuthMiddleware in dashboard_auth.py,
# so WebSocket and lifespan scopes pass through untouched) that appends ONE
# nginx-combined line per HTTP request to ``Settings.access_log_path``.
# paw-shield's CrowdSec tails that file to detect probing and scanning, and an
# IP it sees there can end up banned. Two invariants follow:
#
#   * The logged IP is the ASGI peer, ``scope["client"]``. This file never reads
#     CF-Connecting-IP or X-Forwarded-For: a header any caller can set would let
#     them get an innocent address banned. Behind Traefik/Cloudflare the peer is
#     already the real client, because uvicorn's ProxyHeadersMiddleware rewrites
#     it from X-Forwarded-For, walking right to left past the hops listed in
#     FORWARDED_ALLOW_IPS (deploy/coolify sets it). A proxy missing from that
#     list gets logged as itself, which shield's allow-list never bans.
#   * Every request-controlled field (method, path, referer, user agent) is
#     escaped the way nginx does (``"``, ``\`` and non-printable bytes become
#     ``\xHH``), and the path comes from ``raw_path`` (still percent-encoded),
#     so no request can end its own line early and forge another.
#
# Rotation is by size: before a write that would push the file past
# ``max_bytes`` (default 50 MB), access.log becomes access.log.1 (older backups
# shift up, keeping ``backup_count``, default 3) and the next write creates a
# fresh access.log. Rename-then-reopen is safe for CrowdSec: its file datasource
# tails by file name and reopens the path when the file is renamed or
# truncated, the same way it follows logrotate. Single process only: two
# processes sharing one path would race the rename.
#
# Only added by create_api_app() when access_log_path is set. A write failure
# warns once and is swallowed: logging must never fail a request.

import logging
import os
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger(__name__)

# nginx "combined" log format:
#   $remote_addr - $remote_user [$time_local] "$request" $status
#   $body_bytes_sent "$http_referer" "$http_user_agent"
# remote_user is always "-" and the timestamp is UTC with a fixed +0000 so
# CrowdSec's nginx parser reads it cleanly.
_LOG_FORMAT = '{ip} - - [{ts}] "{method} {path} HTTP/{ver}" {status} {size} "{referer}" "{ua}"\n'
_TS_FORMAT = "%d/%b/%Y:%H:%M:%S +0000"

DEFAULT_MAX_BYTES = 50 * 1024 * 1024
DEFAULT_BACKUP_COUNT = 3


def _escape(raw: bytes) -> str:
    """nginx-style escaping: ``"``, ``\\`` and bytes outside 0x20-0x7e -> ``\\xHH``."""
    return "".join(
        chr(b) if 0x20 <= b < 0x7F and b not in (0x22, 0x5C) else f"\\x{b:02X}" for b in raw
    )


def _first_header(headers: list[tuple[bytes, bytes]], name: bytes) -> bytes | None:
    """Return the first raw value for ``name`` (lowercase) from ASGI headers."""
    for k, v in headers:
        if k.lower() == name:
            return v
    return None


class AccessLogMiddleware:
    """Pure ASGI middleware that appends nginx-combined access-log lines."""

    def __init__(
        self,
        app,
        log_path: str,
        max_bytes: int = DEFAULT_MAX_BYTES,
        backup_count: int = DEFAULT_BACKUP_COUNT,
    ):
        self.app = app
        self.log_path = Path(log_path)
        self.max_bytes = max(1, max_bytes)
        self.backup_count = max(1, backup_count)
        self._dir_ready = False
        self._warned = False

    def _backup(self, n: int) -> Path:
        return self.log_path.with_name(f"{self.log_path.name}.{n}")

    def _rotate_if_needed(self, incoming: int) -> None:
        try:
            size = self.log_path.stat().st_size
        except FileNotFoundError:
            return
        if size == 0 or size + incoming <= self.max_bytes:
            return
        # Same scheme as logging.handlers.RotatingFileHandler: drop the oldest,
        # shift the rest up by one, then move the live file to .1.
        for n in range(self.backup_count - 1, 0, -1):
            if self._backup(n).exists():
                os.replace(self._backup(n), self._backup(n + 1))
        os.replace(self.log_path, self._backup(1))

    def _write(self, line: str) -> None:
        """Append one line; swallow (and warn once on) any I/O failure."""
        try:
            if not self._dir_ready:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                self._dir_ready = True
            data = line.encode("utf-8")
            self._rotate_if_needed(len(data))
            with open(self.log_path, "ab") as fh:
                fh.write(data)
        except Exception:
            if not self._warned:
                self._warned = True
                logger.warning(
                    "access-log write to %s failed; further failures are silent",
                    self.log_path,
                    exc_info=True,
                )

    def _line(self, scope, status: int, size: int) -> str:
        headers: list[tuple[bytes, bytes]] = scope.get("headers", [])
        client = scope.get("client")
        ip = (client[0] if client else None) or "-"
        path = scope.get("raw_path") or scope.get("path", "-").encode("utf-8", "replace")
        qs = scope.get("query_string", b"")
        if qs:
            path = path + b"?" + qs
        return _LOG_FORMAT.format(
            ip=_escape(ip.encode("latin-1", "replace")),
            ts=datetime.now(UTC).strftime(_TS_FORMAT),
            method=_escape(scope.get("method", "-").encode("latin-1", "replace")),
            path=_escape(path),
            ver=_escape(scope.get("http_version", "1.1").encode("latin-1", "replace")),
            status=status,
            size=size,
            referer=_escape(_first_header(headers, b"referer") or b"-"),
            ua=_escape(_first_header(headers, b"user-agent") or b"-"),
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        state = {"status": 0, "size": 0}

        async def send_wrapper(message):
            mtype = message.get("type")
            if mtype == "http.response.start":
                state["status"] = message.get("status", 0)
            elif mtype == "http.response.body":
                state["size"] += len(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            # No response started means the app raised; the server answers 500.
            status = state["status"] or 500
            try:
                self._write(self._line(scope, status, state["size"]))
            except Exception:
                if not self._warned:
                    self._warned = True
                    logger.warning("access-log line build failed", exc_info=True)
