# Agent-door adapter for catalog commands (``cloud/_core/commands.py``): turns
# each ``Command`` whose ``doors`` include "agent" into an in-process SDK tool.
#
# ``sdk_tools(commands, server_name)`` returns ``SdkMcpTool`` objects named
# ``cmd.name`` with ``cmd.description`` and ``command_schema(cmd)``, the same
# declaration the public door serves. A call resolves identity from the chat
# ContextVars (``cloud.chat.agent_service``; none means the "requires workspace
# and user context" error), runs ``run_command`` (no scopes, no limit: the
# agent door has neither), records exactly one ``_audit.record_tool_call`` with
# the outcome, and answers in the envelopes the hand-written tools used:
#   * ok -> the result as compact JSON text;
#   * denied -> ``{"ok": false, "denied": true, "code", "message"}`` as a
#     success, so the agent can explain the refusal;
#   * a service CloudError, NotFound included -> ``Error: could not run <tool>:
#     <code>: <message>`` (the code is what the agent quotes back);
#   * anything else -> ``Error: <message>`` with ``is_error``.
# ``claude_agent_sdk`` is imported lazily, so a missing SDK only disables tools.

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from pocketpaw_ee.cloud._core.commands import Command, command_schema, run_command

from ._audit import record_tool_call


def _text(body: str, *, error: bool = False) -> dict[str, Any]:
    response: dict[str, Any] = {"content": [{"type": "text", "text": body}]}
    if error:
        response["is_error"] = True
    return response


def _json(body: dict) -> dict[str, Any]:
    return _text(json.dumps(body, separators=(",", ":"), default=str))


def _identity() -> tuple[str | None, str | None]:
    try:
        from pocketpaw_ee.cloud.chat.agent_service import current_user_id, current_workspace_id

        return current_workspace_id(), current_user_id()
    except Exception:  # noqa: BLE001 — no cloud session context
        return None, None


def agent_ctx(workspace_id: str, user_id: str, surface: str) -> Any:
    """The ``RequestContext`` an agent-door call runs under."""
    from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind

    return RequestContext(
        user_id=user_id,
        workspace_id=workspace_id,
        request_id=f"mcp-{surface}",
        scope=ScopeKind.WORKSPACE,
        started_at=datetime.now(UTC),
    )


async def call_command(cmd: Command, server_name: str, args: Any) -> dict[str, Any]:
    """One agent-door call of ``cmd``."""
    workspace_id, user_id = _identity()
    if not workspace_id or not user_id:
        return _text(
            f"Error: {cmd.name} requires workspace and user context "
            "(call it from a cloud chat session).",
            error=True,
        )
    ctx = agent_ctx(workspace_id, user_id, cmd.surface)
    outcome = await run_command(cmd, ctx, args if isinstance(args, dict) else {})
    ok = outcome.kind == "ok"
    record_tool_call(
        workspace_id=workspace_id,
        user_id=user_id,
        tool_server=server_name,
        tool_name=cmd.name,
        status="ok" if ok else outcome.kind,
        ok=ok,
    )
    if ok:
        return _json(outcome.data or {})
    if outcome.kind == "denied":
        return _json(
            {"ok": False, "denied": True, "code": outcome.code, "message": outcome.message}
        )
    if outcome.kind in ("error", "not_found") and outcome.detail:
        return _text(f"Error: could not run {cmd.name}: {outcome.detail}", error=True)
    return _text(f"Error: {outcome.message}", error=True)


def sdk_tools(commands: Iterable[Command], server_name: str) -> list[Any]:
    """SDK tools for the agent-door ``commands``."""
    from claude_agent_sdk import tool

    def build(cmd: Command) -> Any:
        async def handler(args: Any) -> dict[str, Any]:
            return await call_command(cmd, server_name, args)

        return tool(cmd.name, cmd.description, command_schema(cmd))(handler)

    return [build(cmd) for cmd in commands if "agent" in cmd.doors]
