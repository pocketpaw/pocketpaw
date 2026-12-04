# The public MCP server: a FastMCP tool registry served over stateless
# streamable HTTP, behind the bearer checks in ``auth``.
#
# ``PublicMcpDispatch`` is an outermost ASGI layer (installed by ``mount_cloud``
# through ``app.state.outermost_middleware``, like the preview host). It answers
# ``/mcp`` and the protected-resource metadata path itself, so the OSS
# AuthMiddleware's bare 401 never replaces the RFC 9728 challenge; every other
# request passes through untouched. Tools read the caller's context from the
# request scope key ``public_mcp`` and write one audit line per call (tool,
# workspace, client, ok/error; never arguments or tokens).

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import CallToolResult
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from pocketpaw_ee.cloud.public_mcp.auth import (
    PRM_PATH,
    PublicMcpContext,
    authenticate,
    protected_resource_metadata,
)
from pocketpaw_ee.cloud.public_mcp.results import error_result
from pocketpaw_ee.cloud.public_mcp.tools import get_site, list_sites, open_in_paw_os

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("pocketpaw_ee.cloud.public_mcp.audit")

MCP_PATHS = ("/mcp", "/mcp/")
SCOPE_KEY = "public_mcp"


async def _call(
    name: str, ctx: Context, fn: Callable[[PublicMcpContext], Awaitable[CallToolResult]]
) -> CallToolResult:
    request = ctx.request_context.request
    pctx: PublicMcpContext | None = request.scope.get(SCOPE_KEY) if request is not None else None
    if pctx is None:
        audit_logger.info("public_mcp tool=%s workspace=- client=- result=error", name)
        return error_result("Not signed in.")
    try:
        result = await fn(pctx)
    except Exception:
        logger.warning("public mcp tool %s failed", name, exc_info=True)
        result = error_result("Something went wrong reading your sites. Try again.")
    audit_logger.info(
        "public_mcp tool=%s workspace=%s client=%s result=%s",
        name,
        pctx.workspace_id,
        pctx.client_id or "-",
        "error" if result.isError else "ok",
    )
    return result


@lru_cache(maxsize=1)
def build_mcp() -> FastMCP:
    mcp = FastMCP(name="Paw Sites")
    for tool in (list_sites, get_site, open_in_paw_os):
        tool.register(mcp, _call)
    return mcp


def build_app() -> ASGIApp:
    """The ``/mcp`` ASGI app: bearer check, then stateless streamable HTTP."""
    server = build_mcp()._mcp_server

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        result = await authenticate(Headers(scope=scope).get("authorization"))
        if isinstance(result, JSONResponse):
            await result(scope, receive, send)
            return
        # ponytail: one session manager per request keeps it off the host
        # lifespan; share one started in the lifespan if request volume matters.
        manager = StreamableHTTPSessionManager(app=server, stateless=True, json_response=True)
        async with manager.run():
            await manager.handle_request({**scope, SCOPE_KEY: result}, receive, send)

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
