# ask_teammate tool: hands one task to another local backend on the team roster
# and returns its final text (see pocketpaw.agents.team).
#
# Reached only through the tools CLI (`python -m pocketpaw.tools.cli
# ask_teammate`), which imports it directly. It must stay out of
# tools/builtin/__init__._LAZY_IMPORTS so the cloud tool bridge never offers it.

from __future__ import annotations

from typing import Any

from pocketpaw.tools.output_budget import cap_tool_output
from pocketpaw.tools.protocol import BaseTool

OUTPUT_CAP = 20_000


class AskTeammateTool(BaseTool):
    """Ask a teammate backend (another local agent CLI) to do one task."""

    @property
    def name(self) -> str:
        return "ask_teammate"

    @property
    def description(self) -> str:
        return (
            "Ask a teammate (another local coding agent on the team roster) to do one "
            "task in a working directory and return its final answer. The teammate "
            "has full access to that directory."
        )

    @property
    def trust_level(self) -> str:
        return "critical"

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "member": {"type": "string", "description": "Backend name on the roster"},
                "task": {"type": "string", "description": "Self-contained task to hand over"},
                "cwd": {
                    "type": "string",
                    "description": "Working directory (defaults to the current one)",
                },
            },
            "required": ["member", "task"],
        }

    async def execute(self, member: str, task: str, cwd: str | None = None) -> str:
        from pocketpaw import config
        from pocketpaw.agents.team import run_member

        result = await run_member(
            member, task, config.get_settings(), cwd=cwd, as_member_process=True
        )
        if result.error:
            return self._error(result.error)
        return cap_tool_output(result.output, cap=OUTPUT_CAP, tool_name=self.name)
