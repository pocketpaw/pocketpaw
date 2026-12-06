# The Paw OS public MCP server: a FastMCP tool registry served over stateless
# streamable HTTP, behind the bearer checks in ``auth``.
#
# ``PublicMcpDispatch`` is an outermost ASGI layer (installed by ``mount_cloud``
# through ``app.state.outermost_middleware``, like the preview host). It answers
# ``/mcp`` and the protected-resource metadata path itself, so the OSS
# AuthMiddleware's bare 401 never replaces the RFC 9728 challenge; every other
# request passes through untouched. Because it sits outside the core stack it
# carries its own limits, applied in this order after the bearer check:
#   * ``GET /mcp`` -> 405. Responses are stateless JSON, so there is no SSE stream.
#   * a per-caller rate limit (user, workspace, client),
#     ``POCKETPAW_PUBLIC_MCP_RATE_PER_MIN`` (default 60) -> 429;
#   * a request body cap, ``POCKETPAW_PUBLIC_MCP_MAX_BODY_BYTES`` (default 1 MB)
#     -> 413, enforced while reading, before the SDK sees the body;
#   * per-tool scopes: a ``tools/call`` of a tool without its ``TOOL_SCOPES``
#     scope -> 403 naming the scope. A client whose id starts with a prefix in
#     ``POCKETPAW_PUBLIC_MCP_TOOL_STEPUP_CLIENTS`` (comma-separated, default
#     none) skips this check and gets the in-call one instead: ``_call`` for
#     sites, ``run_command`` for catalog commands, answering with ``step_up``, an
#     error result whose ``_meta["mcp/www_authenticate"]`` carries the same
#     challenge. Two styles because clients honour one or the other.
# New clients get the read scopes only; the server ``instructions`` tell agents
# to ask for no more than a task needs.
# Two kinds of tool. The sites tools are hand-written (``tools/*.py``) and run
# through ``_call``: scope re-check, then ``limits.check`` for ``PRECHECKED``.
# Catalog commands (``cloud.catalog.for_door("public")``) are registered by
# ``_register_commands`` from their one declaration: the input schema is
# ``command_schema`` (FastMCP validates flat arguments against the command's
# request model), the hints come from the effect, and the call runs
# ``run_command`` with the token's scopes and ``limits.claim`` on the declared
# limit, so the limit is claimed once. ``tools/list`` is sorted by name.
# No CORS: callers are server-side MCP clients. Every ``tools/call`` (including
# an unknown tool or bad arguments) writes one audit record through
# ``agent.mcp_servers._audit`` in ``_AuditedMcp``, plus one audit-logger line;
# records carry tool, workspace, user, cleaned client id and ok/error, never
# arguments or tokens.

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections import deque
from collections.abc import Awaitable, Callable
from functools import lru_cache
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.tools.base import Tool
from mcp.server.fastmcp.utilities.func_metadata import ArgModelBase, FuncMetadata
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import CallToolResult, TextContent
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from pocketpaw_ee.cloud import catalog
from pocketpaw_ee.cloud._core.commands import Command, command_schema, hints, run_command
from pocketpaw_ee.cloud.public_mcp import limits
from pocketpaw_ee.cloud.public_mcp.auth import (
    PRM_PATH,
    PublicMcpContext,
    authenticate,
    forbidden,
    protected_resource_metadata,
    refuse,
    www_authenticate,
)
from pocketpaw_ee.cloud.public_mcp.results import clean, error_result, tool_result
from pocketpaw_ee.cloud.public_mcp.tools import (
    create_site,
    edit_site,
    get_site,
    list_sites,
    open_in_paw_os,
    publish_site,
)

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("pocketpaw_ee.cloud.public_mcp.audit")

MCP_PATHS = ("/mcp", "/mcp/")
# The scope each tool needs. The endpoint opens to any public scope
# (``auth.ENDPOINT_SCOPES``), so every tool names its own, reads included.
TOOL_SCOPES = {
    "list_sites": "sites:read",
    "get_site": "sites:read",
    "open_in_paw_os": "sites:read",
    "create_site": "sites:write",
    "edit_site": "sites:write",
    "publish_site": "sites:publish",
    **{cmd.name: cmd.scope for cmd in catalog.for_door("public")},
}
INSTRUCTIONS = (
    "Paw OS: the person's sites and Growth outreach. Ask only for the scopes the task "
    "needs; reads come first, and a write tool tells you which scope to request when "
    "the connection lacks it. Nothing here sends a message: outreach is only queued "
    "for the person to approve in Paw OS."
)
SCOPE_KEY = "public_mcp"
TOOL_SERVER = "public_mcp"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _env_list(name: str) -> list[str]:
    return [item.strip() for item in os.environ.get(name, "").split(",") if item.strip()]


def _steps_up_in_call(client_id: str) -> bool:
    """True for a client that only honours the in-call ``_meta`` challenge."""
    prefixes = _env_list("POCKETPAW_PUBLIC_MCP_TOOL_STEPUP_CLIENTS")
    return any(client_id.startswith(prefix) for prefix in prefixes)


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


def step_up(scope: str) -> CallToolResult:
    """An in-call missing-scope error carrying the step-up challenge."""
    return CallToolResult(
        content=[
            TextContent(type="text", text=f"This connection is missing the {scope} permission.")
        ],
        isError=True,
        _meta={"mcp/www_authenticate": www_authenticate(scope)},
    )


class _AuditedMcp(FastMCP):
    """FastMCP whose every ``tools/call`` leaves one audit record, including
    calls the SDK rejects before a tool runs (unknown name, bad arguments)."""

    async def list_tools(self) -> list[Any]:
        return sorted(await super().list_tools(), key=lambda t: t.name)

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
    needed = TOOL_SCOPES.get(name)
    if needed and needed not in pctx.scopes:  # the body pre-check is not the only gate
        return step_up(needed)
    refusal = await limits.check(pctx, name) if name in limits.PRECHECKED else None
    if refusal:
        return error_result(refusal)
    try:
        return await fn(pctx)
    except Exception:
        logger.warning("public mcp tool %s failed", name, exc_info=True)
        return error_result("Something went wrong. Try again.")


def _command_runner(cmd: Command) -> Callable[..., Awaitable[CallToolResult]]:
    async def run(ctx: Context, **arguments: Any) -> CallToolResult:
        from datetime import UTC, datetime

        from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind

        pctx = _context_of(ctx)
        if pctx is None:
            return error_result("Not signed in.")
        request = RequestContext(
            user_id=pctx.user_id,
            workspace_id=pctx.workspace_id,
            request_id=f"public-mcp-{cmd.surface}",
            scope=ScopeKind.WORKSPACE,
            started_at=datetime.now(UTC),
        )
        outcome = await run_command(
            cmd,
            request,
            arguments,
            scopes=pctx.scopes,
            limit_check=lambda limit: limits.claim(pctx, limit),
        )
        if outcome.kind == "scope" and outcome.needed_scope:
            return step_up(outcome.needed_scope)
        if outcome.kind != "ok":
            return error_result(outcome.message)
        try:
            return tool_result(cmd.summary(outcome.data or {}), outcome.data or {})
        except Exception:
            logger.warning("public mcp summary for %s failed", cmd.name, exc_info=True)
            return error_result("Something went wrong. Try again.")

    return run


def _register_commands(mcp: FastMCP, commands: tuple[Command, ...]) -> None:
    """Register catalog commands from their declarations. FastMCP's own
    ``mcp.tool`` builds the schema from a signature; here the arguments model IS
    the command's request model, so ``tools/list`` shows its flat fields and
    FastMCP validates against it."""
    for cmd in commands:
        args = type(f"{cmd.name}Arguments", (cmd.input, ArgModelBase), {})
        mcp._tool_manager._tools[cmd.name] = Tool(
            fn=_command_runner(cmd),
            name=cmd.name,
            title=cmd.title,
            description=cmd.description,
            parameters=command_schema(cmd),
            fn_metadata=FuncMetadata(arg_model=args),
            is_async=True,
            context_kwarg="ctx",
            annotations=hints(cmd.effect),
        )


@lru_cache(maxsize=1)
def build_mcp() -> FastMCP:
    mcp = _AuditedMcp(name="Paw OS", instructions=INSTRUCTIONS)
    for tool in (list_sites, get_site, open_in_paw_os, create_site, edit_site, publish_site):
        tool.register(mcp, _call)
    _register_commands(mcp, catalog.for_door("public"))
    return mcp


# ponytail: in-process sliding window per caller, so the real ceiling is the
# limit x web processes; move it to Redis (like paw_bar/admit.py) if that matters.
_hits: dict[str, deque[float]] = {}


def _window_ok(store: dict[str, deque[float]], key: str, limit: int, window_s: float) -> bool:
    if limit <= 0:
        return True
    now = time.monotonic()
    if len(store) > 10_000:
        for k in [k for k, q in store.items() if not q or now - q[-1] >= window_s]:
            del store[k]
    hits = store.setdefault(key, deque())
    while hits and now - hits[0] >= window_s:
        hits.popleft()
    if len(hits) >= limit:
        return False
    hits.append(now)
    return True


def _rate_ok(token_key: str) -> bool:
    return _window_ok(_hits, token_key, _env_int("POCKETPAW_PUBLIC_MCP_RATE_PER_MIN", 60), 60)


def _tool_calls(body: bytes) -> list[str]:
    """Names of the ``tools/call`` messages in a JSON-RPC body (or batch).
    Unparseable bodies yield none and are left to the SDK."""
    try:
        parsed = json.loads(body)
    except ValueError:
        return []
    names = []
    for msg in parsed if isinstance(parsed, list) else [parsed]:
        if isinstance(msg, dict) and msg.get("method") == "tools/call":
            params = msg.get("params")
            name = params.get("name") if isinstance(params, dict) else None
            if isinstance(name, str):
                names.append(name)
    return names


def _missing_tool_scope(names: list[str], scopes: frozenset[str]) -> str | None:
    """The scope one of the called tools needs and the token lacks, if any."""
    for name in names:
        needed = TOOL_SCOPES.get(name)
        if needed and needed not in scopes:
            return needed
    return None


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
        # Keyed on who is calling, not the header text: a re-spaced header or a
        # refreshed token for the same user, workspace and client shares one budget.
        token_key = hashlib.sha256(
            f"{result.user_id}|{result.workspace_id}|{result.client_id}".encode()
        ).hexdigest()
        if not _rate_ok(token_key):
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

        names = _tool_calls(body)
        needed = _missing_tool_scope(names, result.scopes)
        if needed and not _steps_up_in_call(result.client_id):
            refuse(403, "missing_scope", result.client_id)
            await forbidden(needed)(scope, receive, send)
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
