# CLI `pocketpaw team run`: runs a lead backend that can hand tasks to teammate
# backends through `ask_teammate` (see agents/team.py). Progress streams to
# stderr, the answer to stdout (or one JSON object under --json), followed by
# the reviewer's findings when a reviewer is set. Exit 0 ok, 1 lead error,
# 2 bad invocation; a reviewer failure never changes the exit code. One-shot
# process only: run_team mutates os.environ, so never call it from the server.

from __future__ import annotations

import asyncio
import json
import sys

from pocketpaw.agents.protocol import AgentEvent
from pocketpaw.config import Settings, get_settings

USAGE = (
    'Usage: pocketpaw team run "<task>" --member <backend> '
    "[--lead X] [--cwd DIR] [--reviewer auto|NAME]"
)


def _print_event(event: AgentEvent) -> None:
    if event.type == "message" and event.content:
        sys.stderr.write(str(event.content))
    elif event.type == "tool_use":
        meta = event.metadata or {}
        args = json.dumps(meta.get("input") or {})[:200]
        sys.stderr.write(f"\n  > {meta.get('name', 'tool')} {args}\n")
    sys.stderr.flush()


def run_team_cmd(
    task: str | None,
    *,
    subaction: str | None = "run",
    lead: str | None = None,
    members: list[str] | None = None,
    cwd: str | None = None,
    reviewer: str | None = None,
    as_json: bool = False,
    settings: Settings | None = None,
) -> int:
    if subaction != "run" or not task:
        print(USAGE, file=sys.stderr)
        return 2

    from pocketpaw.agents.team import run_team

    settings = settings or get_settings()
    if reviewer is not None:
        settings = settings.model_copy(update={"team_reviewer": reviewer})
    members = list(members or settings.team_members)
    on_event = None if as_json else _print_event
    try:
        coro = run_team(task, settings, lead=lead, members=members, cwd=cwd, on_event=on_event)
        team = asyncio.run(coro)
    except ValueError as exc:
        print(f"pocketpaw team: {exc}", file=sys.stderr)
        return 2

    result, rev = team.lead, team.review
    if team.review_skipped:
        print(f"pocketpaw team: review skipped: {team.review_skipped}", file=sys.stderr)
    if as_json:
        out = {"lead": result.agent, "members": members, "output": result.output}
        review = rev and {"reviewer": rev.agent, "output": rev.output, "error": rev.error}
        print(json.dumps({**out, "review": review, "error": result.error}))
    else:
        print(f"\n{result.output}")
        if result.error:
            print(f"pocketpaw team: lead error: {result.error}", file=sys.stderr)
        if rev:
            print(f"\n## Review ({rev.agent})\n{rev.output}")
            if rev.error:
                print(f"pocketpaw team: review error: {rev.error}", file=sys.stderr)
    return result.exit_code
