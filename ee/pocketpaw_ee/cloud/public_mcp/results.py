# Result shapes shared by the public MCP tools: a plain-words text summary first,
# then structured content, the read-only annotation set every read tool uses, and
# ``clean`` for any caller- or user-written text that reaches a result or a log line.

from __future__ import annotations

from typing import Any

from mcp.types import CallToolResult, TextContent, ToolAnnotations

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


def clean(text: str | None, limit: int = 120) -> str:
    """One line of printable text: control characters and line breaks become
    spaces, runs of whitespace collapse, and the result is capped at ``limit``."""
    text = "".join(ch if ch.isprintable() else " " for ch in (text or ""))
    return " ".join(text.split())[:limit]


def tool_result(summary: str, data: dict[str, Any]) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=summary)], structuredContent=data)


def error_result(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=message)], isError=True)
