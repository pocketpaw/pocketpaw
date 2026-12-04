# The public MCP server: a FastMCP tool registry served over stateless
# streamable HTTP, behind the bearer checks in ``auth``.
#
# ``PublicMcpDispatch`` is an outermost ASGI layer (installed by ``mount_cloud``
# through ``app.state.outermost_middleware``, like the preview host). It answers
# ``/mcp`` and the protected-resource metadata path itself, so the OSS
# AuthMiddleware's bare 401 never replaces the RFC 9728 challenge; every other
# request passes through untouched. Because it sits outside the core stack it
# carries its own limits, applied in this order after the bearer check:
#   * ``GET /mcp`` -> 405. Responses are stateless JSON, so there is no SSE stream
#     to open (the SDK would otherwise hold a stream that can never carry data).
#   * a per-token rate limit, ``POCKETPAW_PUBLIC_MCP_RATE_PER_MIN`` (default 60) -> 429;
#   * a request body cap, ``POCKETPAW_PUBLIC_MCP_MAX_BODY_BYTES`` (default 1 MB) -> 413,
#     enforced while reading, before the SDK sees the body.
# No CORS: callers are server-side MCP clients, so ``OPTIONS /mcp`` gets no
# ``Access-Control-*`` headers (a browser-based client cannot connect; deliberate).
#
# Every ``tools/call`` (including an unknown tool or bad arguments) writes one
# audit record through the canonical ``agent.mcp_servers._audit`` helper, so the
# workspace owner sees third-party reads, plus one audit-logger line. Records carry
# tool, workspace, user, cleaned client id and ok/error; never arguments or tokens.

from __future__ import annotations

import hashlib
import logging
import os
import time
from collections import deque
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import CallToolResult
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from pocketpaw_ee.cloud.public_mcp.auth import (
    PRM_PATH,
    PublicMcpContext,
    authenticate,
    protected_resource_metadata,
    refuse,
)
from pocketpaw_ee.cloud.public_mcp.results import clean, error_result
from pocketpaw_ee.cloud.public_mcp.tools import get_site, list_sites, open_in_paw_os

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("pocketpaw_ee.cloud.public_mcp.audit")

MCP_PATHS = ("/mcp", "/mcp/")
SCOPE_KEY = "public_mcp"
TOOL_SERVER = "public_mcp"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _context_of(ctx: Context) -> PublicMcpContext | None:
    try:
        request = ctx.request_context.request
    except (LookupError, ValueError):
        return None
    return request.scope.get(SCOPE_KEY) if request is not None else None


def _audit(tool: str, pctx: PublicMcpContext | None, ok: bool) -> None:
    result = "ok" if ok else "error"
    client = clean(pctx.client_id, 80) if pctx else ""
    audit_logger.info(
        "public_mcp tool=%s workspace=%s client=%s result=%s",
        tool,
        pctx.workspace_id if pctx else "-",
        client or "-",
        result,
    )
    if pctx is None:
        return
    from pocketpaw_ee.agent.mcp_servers import _audit as audit

    audit.record_tool_call(
        workspace_id=pctx.workspace_id,
        user_id=pctx.user_id,
        tool_server=TOOL_SERVER,
        tool_name=tool,
        status=result,
        ok=ok,
        metadata={"client_id": client, "source": "public_mcp"},
    )


class _AuditedMcp(FastMCP):
    """FastMCP whose every ``tools/call`` leaves one audit record, including
    calls the SDK rejects before a tool runs (unknown name, bad arguments)."""

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        pctx = _context_of(self.get_context())
        ok = False
        try:
            result = await super().call_tool(name, arguments)
            ok = not getattr(result, "isError", False)
            return result
        finally:
            _audit(name if self._tool_manager.get_tool(name) else "unknown", pctx, ok)


async def _call(
    name: str, ctx: Context, fn: Callable[[PublicMcpContext], Awaitable[CallToolResult]]
) -> CallToolResult:
    pctx = _context_of(ctx)
    if pctx is None:
        return error_result("Not signed in.")
    try:
        return await fn(pctx)
    except Exception:
        logger.warning("public mcp tool %s failed", name, exc_info=True)
        return error_result("Something went wrong reading your sites. Try again.")


@lru_cache(maxsize=1)
def build_mcp() -> FastMCP:
    mcp = _AuditedMcp(name="Paw Sites")
    for tool in (list_sites, get_site, open_in_paw_os):
        tool.register(mcp, _call)
    return mcp


# ponytail: in-process sliding window per token, so the real ceiling is this
# limit x web processes; move it to Redis (like paw_bar/admit.py) for one
# cluster-wide budget.
_hits: dict[str, deque[float]] = {}


def _rate_ok(token_key: str) -> bool:
    limit = _env_int("POCKETPAW_PUBLIC_MCP_RATE_PER_MIN", 60)
    if limit <= 0:
        return True
    now = time.monotonic()
    if len(_hits) > 10_000:
        for key in [k for k, q in _hits.items() if not q or now - q[-1] >= 60]:
            del _hits[key]
    window = _hits.setdefault(token_key, deque())
    while window and now - window[0] >= 60:
        window.popleft()
    if len(window) >= limit:
        return False
    window.append(now)
    return True


def _plain(status: int, message: str, **headers: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status, headers=headers or None)


async def _read_capped(receive: Receive, limit: int) -> bytes | None:
    """The whole request body, or None once it passes ``limit`` bytes."""
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            return None
        body += message.get("body", b"")
        if len(body) > limit:
            return None
        if not message.get("more_body", False):
            return bytes(body)


def build_app() -> ASGIApp:
    """The ``/mcp`` ASGI app: bearer check, limits, then stateless streamable HTTP."""
    server = build_mcp()._mcp_server

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        headers = Headers(scope=scope)
        authorization = headers.get("authorization")
        result = await authenticate(authorization)
        if isinstance(result, JSONResponse):
            await result(scope, receive, send)
            return
        if scope.get("method") == "GET":
            refuse(405, "get_not_supported", result.client_id)
            await _plain(405, "This endpoint takes POST only.", Allow="POST")(scope, receive, send)
            return
        if not _rate_ok(hashlib.sha256((authorization or "").encode()).hexdigest()):
            refuse(429, "rate_limited", result.client_id)
            await _plain(
                429, "Too many requests. Wait a minute and try again.", **{"Retry-After": "60"}
            )(scope, receive, send)
            return

        limit = _env_int("POCKETPAW_PUBLIC_MCP_MAX_BODY_BYTES", 1_000_000)
        declared = headers.get("content-length", "")
        body = (
            None
            if declared.isdigit() and int(declared) > limit
            else await _read_capped(receive, limit)
        )
        if body is None:
            refuse(413, "body_too_large", result.client_id)
            await _plain(413, "The request body is too large.")(scope, receive, send)
            return

        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        # ponytail: one session manager per request keeps it off the host
        # lifespan; share one started in the lifespan if request volume matters.
        manager = StreamableHTTPSessionManager(app=server, stateless=True, json_response=True)
        async with manager.run():
            await manager.handle_request({**scope, SCOPE_KEY: result}, replay, send)

    return app


class PublicMcpDispatch:
    """Serve ``/mcp`` and its protected-resource metadata; pass the rest on."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.mcp_app = build_app()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            path: Any = scope.get("path", "")
            if path == PRM_PATH and scope.get("method") in ("GET", "HEAD"):
                await JSONResponse(protected_resource_metadata())(scope, receive, send)
                return
            if path in MCP_PATHS:
                await self.mcp_app(scope, receive, send)
                return
        await self.app(scope, receive, send)
