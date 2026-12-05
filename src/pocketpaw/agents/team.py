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
# - run_member(as_member_process=True), the tools-CLI path, refuses when
#   POCKETPAW_TEAM_MEMBER is set and then sets it in os.environ so whatever the
#   member spawns inherits the depth guard (depth is capped at 1). That mutation
#   is only safe in a one-shot process; never call run_member from the server.
#   run_team's reviewer call passes False: it runs in the parent process and
#   neither checks nor sets the guard.
# - Reviewer pass: after a successful lead run, if team_reviewer is set ("auto"
#   = first roster member of another model family, or a backend name), the
#   reviewer gets the task, the lead's text and the git diff (capped) and is
#   asked for findings only. A reviewer failure never changes the lead's result.
#   The reviewer runs read-only: agy in --mode plan with a read-only allow-list.
# - Message text is joined per block: streamed deltas concatenate, and a block
#   that follows any non-message event (a tool call) starts on a new line.
# - run_team (the `pocketpaw team run` driver) exports the roster into
#   os.environ for the lead's shell, so the same one-shot-process rule applies.

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pocketpaw.agents.delegation import DelegationResult
from pocketpaw.agents.protocol import AgentEvent
from pocketpaw.agents.registry import list_backends
from pocketpaw.config import Settings
from pocketpaw.stores import _require_workspace_scope

TEAM_MEMBER_ENV = "POCKETPAW_TEAM_MEMBER"
DIFF_CAP = 60_000
# Name prefix -> model family. Anything unmatched is its own family.
_FAMILIES = (
    ("claude", "anthropic"),
    ("antigravity", "google"),
    ("gemini", "google"),
    ("google", "google"),
    ("codex", "openai"),
    ("openai", "openai"),
)


@dataclass
class TeamResult:
    lead: DelegationResult
    review: DelegationResult | None = None  # None = no reviewer configured
    review_skipped: str = ""  # set when a reviewer was asked for but none qualified


def _add_text(parts: list[str], text: str, new_block: bool) -> None:
    """Append a message chunk; a new block starts on its own line."""
    if new_block and parts and not parts[-1].endswith("\n"):
        parts.append("\n")
    parts.append(text)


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
    as_member_process: bool = True,
) -> DelegationResult:
    """Run one task on a roster member's backend and return its joined text.
    as_member_process=False (the parent-process reviewer call) skips the depth
    guard check and does not set it."""

    def fail(msg: str) -> DelegationResult:
        return DelegationResult(agent=member, output="", exit_code=1, error=msg)

    if not team_allowed():
        return fail("Team mode is disabled in multi-tenant cloud mode.")
    if as_member_process and os.environ.get(TEAM_MEMBER_ENV):
        return fail("A teammate cannot ask another teammate (team depth is capped at 1).")
    if member not in settings.team_members:
        return fail(f"'{member}' is not on the team roster ({settings.team_members or 'empty'}).")

    work_dir = Path(cwd or os.getcwd()).expanduser().resolve()
    if not work_dir.is_dir():
        return fail(f"Working directory does not exist: {work_dir}")

    # Set before the backend is built: a backend may snapshot os.environ for
    # its subprocess in __init__, and the member must inherit the depth guard.
    if as_member_process:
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
    prev = "message"
    try:
        async with asyncio.timeout(limit):
            async for event in backend.run(f"Working directory: {work_dir}\n\n{task}"):
                if event.type == "message" and event.content:
                    _add_text(parts, str(event.content), prev != "message")
                elif event.type == "error":
                    error = str(event.content) or "member backend reported an error"
                prev = event.type
    except TimeoutError:
        error = f"'{member}' timed out after {limit}s"
    except Exception as exc:  # noqa: BLE001 - surface any backend crash as a result
        error = f"'{member}' failed: {exc}"
    finally:
        await backend.stop()

    return DelegationResult(
        agent=member, output="".join(parts), exit_code=1 if error else 0, error=error
    )


def build_team_prompt(members: list[str], cwd: str | Path) -> str:
    """System prompt telling the lead who its teammates are and how to ask them."""
    roster = "\n".join(f"- {m}" for m in members)
    example = json.dumps({"member": members[0], "task": "<self-contained task>", "cwd": str(cwd)})
    return (
        "You are the lead of a small team of local coding agents working in "
        f"{cwd}.\n\nTeammates you can ask:\n{roster}\n\n"
        "To hand a teammate one self-contained task, run this shell command and wait for "
        "its output (it can take several minutes):\n"
        f"echo '{example}' | {sys.executable} -m pocketpaw.tools.cli ask_teammate\n\n"
        "A teammate sees only the task text you send, so include every detail it needs. "
        "You share one working tree: do not edit files a teammate is working on until "
        "it has answered. Review what teammates return before relying on it, then give "
        "the final answer yourself."
    )


def backend_family(name: str) -> str:
    return next((fam for prefix, fam in _FAMILIES if name.startswith(prefix)), name)


def pick_reviewer(choice: str, lead: str, members: list[str]) -> str | None:
    """ "" -> None; "auto" -> first member of another family (or None); else the name."""
    if not choice:
        return None
    if choice != "auto":
        return choice
    lead_family = backend_family(lead)
    return next((m for m in members if backend_family(m) != lead_family), None)


def head_commit(cwd: str | Path) -> str | None:
    """HEAD sha of cwd, or None outside a git repo or before the first commit."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), "rev-parse", "--verify", "-q", "HEAD"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout.strip() or None if proc.returncode == 0 else None


def collect_diff(cwd: str | Path, base: str | None = None) -> str:
    """git status + diff of cwd against base (default: the index), capped at
    DIFF_CAP; "" outside a git repo. A base catches what the lead committed or
    staged, not just unstaged edits."""
    out = []
    diff_args = ["diff", "--no-color", "--no-ext-diff", *([base] if base else [])]
    for args in (["status", "--short"], diff_args):
        try:
            proc = subprocess.run(
                ["git", "-C", str(cwd), "--no-pager", *args],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        if proc.returncode != 0:
            return ""
        out.append(proc.stdout)
    text = "\n".join(out).strip()
    if len(text) > DIFF_CAP:
        text = text[:DIFF_CAP] + f"\n[... diff truncated at {DIFF_CAP} characters]"
    return text


async def review(
    reviewer: str,
    task: str,
    lead_text: str,
    settings: Settings,
    cwd: Path,
    base: str | None = None,
) -> DelegationResult:
    """Ask the reviewer for findings on the lead's result. Never raises."""
    diff = collect_diff(cwd, base) or "(no git diff available)"
    prompt = (
        "Review another agent's work. Report findings only: bugs, risks, missed "
        "requirements, each with where it is. Do not edit, create or delete any file. "
        "You are read-only: read files freely, but run shell commands only to read "
        "(git status/diff/log/show, ls, cat, grep). Some tools refuse any other "
        "command and end the review with no output.\n\n"
        f"## Task\n{task}\n\n## The agent's final answer\n{lead_text}\n\n"
        f"## Changes in the working tree\n{diff}"
    )
    # The roster gate in run_member would refuse a reviewer that is not a member.
    # agy's plan mode is read-only (other backends ignore the key).
    reviewer_settings = settings.model_copy(
        update={"team_members": [reviewer], "antigravity_cli_mode": "plan"}
    )
    return await run_member(reviewer, prompt, reviewer_settings, cwd=cwd, as_member_process=False)


async def run_team(
    task: str,
    settings: Settings,
    *,
    lead: str | None = None,
    members: list[str] | None = None,
    cwd: str | Path | None = None,
    on_event: Callable[[AgentEvent], None] | None = None,
) -> TeamResult:
    """Run the lead with the team prompt, then the reviewer pass if one is set.
    ValueError for bad input; lead failures come back as exit_code 1 (and skip
    the review). lead/members override settings."""
    if not team_allowed():
        raise ValueError("Team mode is disabled in multi-tenant cloud mode.")
    lead = lead or settings.team_lead_backend
    members = list(members or settings.team_members)
    if not members:
        raise ValueError("No teammates: pass --member <backend> or set team_members.")
    reviewer = pick_reviewer(settings.team_reviewer, lead, members)
    known = set(list_backends())
    unknown = [n for n in [lead, *members, reviewer] if n and n not in known]
    if unknown:
        raise ValueError(f"Unknown backend(s): {', '.join(unknown)}")
    work_dir = Path(cwd or os.getcwd()).expanduser().resolve()
    if not work_dir.is_dir():
        raise ValueError(f"Working directory does not exist: {work_dir}")

    timeout_s = settings.team_member_timeout_s
    # The lead's shell runs `pocketpaw.tools.cli ask_teammate`, which reads the
    # roster from settings; the env carries this run's flags down to it.
    os.environ["POCKETPAW_TEAM_MEMBERS"] = json.dumps(members)
    os.environ["POCKETPAW_TEAM_MEMBER_TIMEOUT_S"] = str(timeout_s)

    from pocketpaw.agents.router import AgentRouter

    try:
        backend = AgentRouter.create_isolated_backend(
            lead,
            settings,
            settings_override={
                "file_jail_path": work_dir,
                "codex_cli_working_directory": str(work_dir),
                "team_members": members,
            },
        )
    except Exception as exc:  # noqa: BLE001 - uninstallable or misconfigured lead
        raise ValueError(f"Cannot start lead '{lead}': {exc}") from exc
    if hasattr(backend, "attach_subprocess_env"):
        # Claude Code cuts a Bash call off at 2 min by default; a teammate may
        # legitimately take up to the member timeout.
        bash_ms = str((timeout_s + 60) * 1000)
        backend.attach_subprocess_env(
            {"BASH_DEFAULT_TIMEOUT_MS": bash_ms, "BASH_MAX_TIMEOUT_MS": bash_ms}
        )

    base = head_commit(work_dir)  # before the lead runs; the reviewer diffs against it
    parts: list[str] = []
    error = ""
    prev = "message"
    try:
        async for event in backend.run(
            f"Working directory: {work_dir}\n\n{task}",
            system_prompt=build_team_prompt(members, work_dir),
        ):
            new_block = prev != "message"
            prev = event.type
            if event.type == "tool_use" and (event.metadata or {}).get("input_pending"):
                continue
            if event.type == "message" and event.content:
                _add_text(parts, str(event.content), new_block)
            elif event.type == "error":
                error = str(event.content) or "lead backend reported an error"
            if on_event:
                on_event(event)
    except Exception as exc:  # noqa: BLE001 - surface any backend crash as a result
        error = f"lead '{lead}' failed: {exc}"
    finally:
        await backend.stop()

    result = TeamResult(
        DelegationResult(
            agent=lead, output="".join(parts), exit_code=1 if error else 0, error=error
        )
    )
    if not settings.team_reviewer or error:
        return result
    if reviewer is None:
        result.review_skipped = (
            f"no teammate from a model family other than {lead}'s ({backend_family(lead)})"
        )
        return result
    result.review = await review(reviewer, task, result.lead.output, settings, work_dir, base)
    return result
