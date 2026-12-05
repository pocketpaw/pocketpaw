# Tests for team mode's reviewer pass (agents/team.py: backend_family,
# pick_reviewer, collect_diff, the review step at the end of run_team) and the
# message-block separator. Fake backends registered with register_backend()
# stand in for lead and reviewer; no test spawns a real CLI or the network.

from __future__ import annotations

import asyncio
import json
import subprocess

import pytest

from pocketpaw.agents import registry, team
from pocketpaw.agents.protocol import AgentEvent
from pocketpaw.agents.team import collect_diff, pick_reviewer, run_member
from pocketpaw.cli.team import run_team_cmd
from pocketpaw.config import Settings

LEAD = "fake_lead"
REVIEWER = "fake_reviewer"
SAME_FAMILY = "claude_fake_member"


class Lead:
    script: list[AgentEvent] = []
    instances: list[Lead] = []
    action = None  # optional callable run mid-lead, e.g. to commit a change

    def __init__(self, settings):
        Lead.instances.append(self)

    async def run(self, message, **_kw):
        if Lead.action:
            Lead.action()
        for ev in Lead.script:
            yield ev

    async def stop(self):
        pass


class Reviewer:
    script: list[AgentEvent] = []
    hang = False
    prompts: list[str] = []
    settings: list[Settings] = []

    def __init__(self, settings):
        Reviewer.settings.append(settings)

    async def run(self, message, **_kw):
        Reviewer.prompts.append(message)
        if Reviewer.hang:
            await asyncio.sleep(3600)
        for ev in Reviewer.script:
            yield ev

    async def stop(self):
        pass


@pytest.fixture(autouse=True)
def _fake(monkeypatch):
    names = {LEAD: "Lead", REVIEWER: "Reviewer", SAME_FAMILY: "Reviewer", "claude_fake": "Lead"}
    for name, cls in names.items():
        registry.register_backend(name, __name__, cls)
    Lead.script = [AgentEvent("message", "lead done")]
    Lead.instances = []
    Lead.action = None
    Reviewer.script = [AgentEvent("message", "looks fine")]
    Reviewer.hang = False
    Reviewer.prompts = []
    Reviewer.settings = []
    for var in (
        "POCKETPAW_TEAM_MEMBERS",
        "POCKETPAW_TEAM_MEMBER_TIMEOUT_S",
        "POCKETPAW_TEAM_MEMBER",
    ):
        monkeypatch.setenv(var, "x")
        monkeypatch.delenv(var)
    monkeypatch.delenv("POCKETPAW_REQUIRE_WORKSPACE_SCOPE", raising=False)
    yield
    for name in names:
        registry._BACKEND_REGISTRY.pop(name, None)


def _run(path, reviewer, *, lead=LEAD, members=(REVIEWER,), **kw):
    settings = kw.pop("settings", None) or Settings()
    return run_team_cmd(
        "fix the bug",
        settings=settings,
        lead=lead,
        members=list(members),
        cwd=str(path),
        reviewer=reviewer,
        **kw,
    )


def _git_repo(path):
    git = ["git", "-C", str(path)]
    subprocess.run([*git, "init", "-q"], check=True)
    (path / "hello.py").write_text("print('hi')\n")
    subprocess.run([*git, "add", "hello.py"], check=True)
    (path / "hello.py").write_text("print('hello world')\n")


def test_pick_reviewer_auto_other_family():
    roster = ["claude_agent_sdk", "antigravity_cli"]
    assert pick_reviewer("auto", "claude_agent_sdk", roster) == "antigravity_cli"
    assert pick_reviewer("auto", "claude_agent_sdk", ["claude_code"]) is None
    assert pick_reviewer("", "claude_agent_sdk", roster) is None
    assert pick_reviewer("codex_cli", "claude_agent_sdk", roster) == "codex_cli"


def test_auto_same_family_skips_with_notice(tmp_path, capsys):
    assert _run(tmp_path, "auto", lead="claude_fake", members=[SAME_FAMILY]) == 0
    err = capsys.readouterr().err
    assert "skipped" in err.lower()
    assert Reviewer.prompts == []


def test_explicit_reviewer_off_roster_is_used(tmp_path, capsys):
    # The reviewer is not a member: the roster gate must still let it run.
    assert _run(tmp_path, REVIEWER, members=[SAME_FAMILY]) == 0
    assert len(Reviewer.prompts) == 1
    assert "looks fine" in capsys.readouterr().out


def test_unknown_reviewer_exit_2_up_front(tmp_path, capsys):
    assert _run(tmp_path, "nope_backend") == 2
    assert "nope_backend" in capsys.readouterr().err
    assert Lead.instances == []


def test_prompt_has_diff_task_and_lead_text(tmp_path, capsys):
    _git_repo(tmp_path)
    assert _run(tmp_path, "auto", as_json=True) == 0
    (prompt,) = Reviewer.prompts
    assert "hello world" in prompt and "fix the bug" in prompt and "lead done" in prompt
    data = json.loads(capsys.readouterr().out)
    assert data["review"] == {"reviewer": REVIEWER, "output": "looks fine", "error": ""}


def _committed_repo(path):
    git = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (path / "hello.py").write_text("print('hi')\n")
    subprocess.run([*git, "add", "hello.py"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "init"], check=True)
    return git


def test_reviewer_sees_change_the_lead_committed(tmp_path):
    git = _committed_repo(tmp_path)

    def lead_commits():
        (tmp_path / "hello.py").write_text("print('committed by lead')\n")
        subprocess.run([*git, "commit", "-q", "-am", "lead"], check=True)

    Lead.action = lead_commits
    assert _run(tmp_path, "auto") == 0
    (prompt,) = Reviewer.prompts
    assert "committed by lead" in prompt


def test_reviewer_sees_change_the_lead_staged(tmp_path):
    git = _committed_repo(tmp_path)

    def lead_stages():
        (tmp_path / "hello.py").write_text("print('staged by lead')\n")
        subprocess.run([*git, "add", "hello.py"], check=True)

    Lead.action = lead_stages
    assert _run(tmp_path, "auto") == 0
    (prompt,) = Reviewer.prompts
    assert "staged by lead" in prompt


def test_large_diff_truncated(tmp_path):
    _git_repo(tmp_path)
    (tmp_path / "hello.py").write_text("x = 1\n" * 20_000)
    diff = collect_diff(tmp_path)
    assert len(diff) < 61_000 and "truncated" in diff


def test_outside_git_repo_reviews_text(tmp_path):
    assert collect_diff(tmp_path) == ""
    assert _run(tmp_path, "auto") == 0
    (prompt,) = Reviewer.prompts
    assert "lead done" in prompt


@pytest.mark.parametrize("mode", ["error", "timeout"])
def test_reviewer_failure_keeps_lead_output(tmp_path, capsys, mode):
    if mode == "error":
        Reviewer.script = [AgentEvent("error", "quota")]
    else:
        Reviewer.hang = True
    settings = Settings(team_member_timeout_s=1)
    assert _run(tmp_path, "auto", settings=settings, as_json=True) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["output"] == "lead done"
    assert data["review"]["error"]


def test_no_reviewer_never_calls_run_member(tmp_path, monkeypatch, capsys):
    async def boom(*a, **k):
        raise AssertionError("run_member called")

    monkeypatch.setattr(team, "run_member", boom)
    assert _run(tmp_path, None, as_json=True) == 0
    assert json.loads(capsys.readouterr().out)["review"] is None


async def test_parent_process_call_skips_depth_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("POCKETPAW_TEAM_MEMBER", "1")
    settings = Settings(team_members=[REVIEWER])
    res = await run_member(REVIEWER, "t", settings, cwd=tmp_path, as_member_process=False)
    assert res.exit_code == 0 and res.output == "looks fine"
    refused = await run_member(REVIEWER, "t", settings, cwd=tmp_path)
    assert refused.exit_code == 1 and "depth" in refused.error


def test_message_blocks_joined_with_newline(tmp_path, capsys):
    Lead.script = [
        AgentEvent("message", "Asking "),
        AgentEvent("message", "now."),
        AgentEvent("tool_use", "", {"name": "Bash", "input": {}, "input_pending": True}),
        AgentEvent("tool_use", "", {"name": "Bash", "input": {"command": "ls"}}),
        AgentEvent("tool_result", "ok", {"name": "Bash"}),
        AgentEvent("message", "The teammate "),
        AgentEvent("message", "answered."),
    ]
    assert _run(tmp_path, None, as_json=True) == 0
    assert json.loads(capsys.readouterr().out)["output"] == "Asking now.\nThe teammate answered."


def test_reviewer_runs_read_only(tmp_path):
    # agy's lead/teammate default is accept-edits; the reviewer only reads.
    assert _run(tmp_path, "auto") == 0
    (settings,) = Reviewer.settings
    assert settings.antigravity_cli_mode == "plan"
    (prompt,) = Reviewer.prompts
    assert "read-only" in prompt
