# Team mode core: lets a lead agent hand one task to another local backend
# (a "teammate") and get its final text back.
#
# Local only. Each member runs through its own official CLI/SDK with the
# operator's sign-in; nothing here is offered to cloud agents, and every entry
# point refuses when POCKETPAW_REQUIRE_WORKSPACE_SCOPE is truthy.
#
# Invariants:
# - The roster (settings.team_members) is the only gate on which backends may
#   be asked. An empty roster means team mode is off.
# - run_member never raises; every failure is a DelegationResult with exit_code 1.
# - run_member sets POCKETPAW_TEAM_MEMBER=1 in os.environ so whatever the member
#   spawns inherits the depth guard (depth is capped at 1). That mutation is only
#   safe in a one-shot process such as the tools CLI; never call run_member from
#   the long-lived server process.

from __future__ import annotations

import asyncio
import os
from pathlib import Path

from pocketpaw.agents.delegation import DelegationResult
from pocketpaw.agents.registry import list_backends
from pocketpaw.config import Settings
from pocketpaw.stores import _require_workspace_scope

TEAM_MEMBER_ENV = "POCKETPAW_TEAM_MEMBER"


def team_allowed() -> bool:
    """False in multi-tenant cloud mode, where team mode must never run."""
    return not _require_workspace_scope()


def resolve_roster(settings: Settings) -> list[str]:
    """Return settings.team_members, raising ValueError on any unregistered name."""
    known = set(list_backends())
    unknown = [m for m in settings.team_members if m not in known]
    if unknown:
        raise ValueError(f"Unknown team backend(s): {', '.join(unknown)}")
    return list(settings.team_members)


async def run_member(
    member: str,
    task: str,
    settings: Settings,
    *,
    cwd: str | Path | None = None,
    timeout: float | None = None,
) -> DelegationResult:
    """Run one task on a roster member's backend and return its joined text."""

    def fail(msg: str) -> DelegationResult:
        return DelegationResult(agent=member, output="", exit_code=1, error=msg)

    if not team_allowed():
        return fail("Team mode is disabled in multi-tenant cloud mode.")
    if os.environ.get(TEAM_MEMBER_ENV):
        return fail("A teammate cannot ask another teammate (team depth is capped at 1).")
    if member not in settings.team_members:
        return fail(f"'{member}' is not on the team roster ({settings.team_members or 'empty'}).")

    work_dir = Path(cwd or os.getcwd()).expanduser().resolve()
    if not work_dir.is_dir():
        return fail(f"Working directory does not exist: {work_dir}")

    # Set before the backend is built: a backend may snapshot os.environ for
    # its subprocess in __init__, and the member must inherit the depth guard.
    os.environ[TEAM_MEMBER_ENV] = "1"

    from pocketpaw.agents.router import AgentRouter

    try:
        backend = AgentRouter.create_isolated_backend(
            member,
            settings,
            settings_override={
                "file_jail_path": work_dir,
                "codex_cli_working_directory": str(work_dir),
            },
        )
    except Exception as exc:  # noqa: BLE001 - unknown or uninstallable backend
        return fail(f"Cannot start backend '{member}': {exc}")

    limit = timeout or settings.team_member_timeout_s
    parts: list[str] = []
    error = ""
    try:
        async with asyncio.timeout(limit):
            async for event in backend.run(f"Working directory: {work_dir}\n\n{task}"):
                if event.type == "message" and event.content:
                    parts.append(str(event.content))
                elif event.type == "error":
                    error = str(event.content) or "member backend reported an error"
    except TimeoutError:
        error = f"'{member}' timed out after {limit}s"
    except Exception as exc:  # noqa: BLE001 - surface any backend crash as a result
        error = f"'{member}' failed: {exc}"
    finally:
        await backend.stop()

    return DelegationResult(
        agent=member, output="".join(parts), exit_code=1 if error else 0, error=error
    )
