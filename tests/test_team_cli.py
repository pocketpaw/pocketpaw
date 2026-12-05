# Tests for `pocketpaw team run` (cli/team.py, agents/team.run_team and the
# __main__ parser wiring). A fake lead registered with register_backend()
# stands in for every backend, so no test spawns a real CLI or the network.

from __future__ import annotations

import json
import os
import sys

import pytest

from pocketpaw import __main__ as cli_main
from pocketpaw.agents import registry
from pocketpaw.agents.protocol import AgentEvent
from pocketpaw.agents.team import build_team_prompt
from pocketpaw.cli.team import run_team_cmd
from pocketpaw.config import Settings

LEAD = "fake_lead"
MEMBER = "fake_member"


class BrokenLead:
    def __init__(self, settings):
        raise RuntimeError("sdk missing")


class FakeLead:
    script: list[AgentEvent] = []
    instances: list[FakeLead] = []

    def __init__(self, settings):
        self.settings = settings
        self.env: dict[str, str] = {}
        self.calls: list[tuple[str, str | None]] = []
        self.stopped = False
        FakeLead.instances.append(self)

    def attach_subprocess_env(self, env):
        self.env = dict(env)

    async def run(self, message, *, system_prompt=None, **_kw):
        self.calls.append((message, system_prompt))
        for ev in FakeLead.script:
            yield ev

    async def stop(self):
        self.stopped = True


@pytest.fixture(autouse=True)
def _fake(monkeypatch):
    registry.register_backend(LEAD, __name__, "FakeLead")
    registry.register_backend(MEMBER, __name__, "FakeLead")
    registry.register_backend("broken_lead", __name__, "BrokenLead")
    FakeLead.script = [AgentEvent("message", "all "), AgentEvent("message", "done")]
    FakeLead.instances = []
    for var in ("POCKETPAW_TEAM_MEMBERS", "POCKETPAW_TEAM_MEMBER_TIMEOUT_S"):
        monkeypatch.setenv(var, "x")
        monkeypatch.delenv(var)  # teardown removes what run_team exports
    monkeypatch.delenv("POCKETPAW_REQUIRE_WORKSPACE_SCOPE", raising=False)
    yield
    registry._BACKEND_REGISTRY.pop(LEAD, None)
    registry._BACKEND_REGISTRY.pop(MEMBER, None)
    registry._BACKEND_REGISTRY.pop("broken_lead", None)


def _run(tmp_path, *, settings=None, **kw):
    kw.setdefault("lead", LEAD)
    kw.setdefault("members", [MEMBER])
    return run_team_cmd("do x", settings=settings or Settings(), cwd=str(tmp_path), **kw)


def _parse(monkeypatch, argv):
    monkeypatch.setattr("sys.argv", ["pocketpaw", *argv])
    args, _ = cli_main._build_parser().parse_known_args()
    cli_main._resolve_subargs(args)
    return args


def test_parser_team_run(monkeypatch):
    args = _parse(monkeypatch, ["team", "run", "do x", "--member", "a", "--member", "b"])
    assert args.command == "team" and args.subaction == "run" and args.query == "do x"
    assert args.member == ["a", "b"]
    assert args.lead is None and args.cwd is None and args.reviewer is None


def test_parser_other_commands_unchanged(monkeypatch):
    args = _parse(monkeypatch, ["memory", "search", "foo"])
    assert (args.subaction, args.query, args.member) == ("search", "foo", None)


def test_flags_override_settings(tmp_path):
    settings = Settings(team_members=["nope_backend"], team_lead_backend="nope_backend")
    assert _run(tmp_path, settings=settings) == 0
    (lead,) = FakeLead.instances
    assert json.loads(os.environ["POCKETPAW_TEAM_MEMBERS"]) == [MEMBER]


def test_settings_roster_used_without_flags(tmp_path):
    settings = Settings(team_members=[MEMBER], team_lead_backend=LEAD)
    assert _run(tmp_path, settings=settings, lead=None, members=None) == 0
    assert FakeLead.instances


def test_empty_roster_exit_2(tmp_path, capsys):
    assert _run(tmp_path, members=None) == 2
    assert "--member" in capsys.readouterr().err
    assert FakeLead.instances == []


@pytest.mark.parametrize("kw", [{"lead": "nope_backend"}, {"members": [MEMBER, "nope_backend"]}])
def test_unknown_name_exit_2(tmp_path, capsys, kw):
    assert _run(tmp_path, **kw) == 2
    assert "nope_backend" in capsys.readouterr().err
    assert FakeLead.instances == []


def test_missing_cwd_exit_2(tmp_path):
    assert _run(tmp_path / "missing") == 2
    assert FakeLead.instances == []


def test_team_prompt_contents():
    prompt = build_team_prompt(["a_cli", "b_cli"], "/repo")
    for needle in ("a_cli", "b_cli", sys.executable, "pocketpaw.tools.cli ask_teammate"):
        assert needle in prompt


def test_lead_built_in_cwd_with_env(tmp_path, capsys):
    settings = Settings(team_member_timeout_s=100)
    assert _run(tmp_path, settings=settings) == 0
    (lead,) = FakeLead.instances
    assert lead.settings.file_jail_path == tmp_path.resolve()
    assert lead.env == {"BASH_DEFAULT_TIMEOUT_MS": "160000", "BASH_MAX_TIMEOUT_MS": "160000"}
    assert os.environ["POCKETPAW_TEAM_MEMBER_TIMEOUT_S"] == "100"
    message, system_prompt = lead.calls[0]
    assert "do x" in message and MEMBER in system_prompt
    assert lead.stopped
    assert "all done" in capsys.readouterr().out


def test_pending_tool_use_not_printed(tmp_path, capsys):
    FakeLead.script = [
        AgentEvent("tool_use", "", {"name": "Bash", "input": {}, "input_pending": True}),
        AgentEvent("tool_use", "", {"name": "Bash", "input": {"command": "ls -la"}}),
        AgentEvent("message", "ok"),
    ]
    assert _run(tmp_path) == 0
    captured = capsys.readouterr()
    assert captured.err.count("Bash") == 1 and "ls -la" in captured.err
    assert captured.out.strip() == "ok"


def test_lead_error_exit_1_and_json(tmp_path, capsys):
    FakeLead.script = [AgentEvent("message", "partial"), AgentEvent("error", "boom")]
    assert _run(tmp_path, as_json=True) == 1
    data = json.loads(capsys.readouterr().out)
    assert data == {
        "lead": LEAD,
        "members": [MEMBER],
        "output": "partial",
        "review": None,
        "error": "boom",
    }


def test_workspace_scope_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("POCKETPAW_REQUIRE_WORKSPACE_SCOPE", "1")
    assert _run(tmp_path) == 2
    assert FakeLead.instances == []


def test_lead_that_cannot_start_exit_2(tmp_path, capsys):
    assert _run(tmp_path, lead="broken_lead") == 2
    assert "sdk missing" in capsys.readouterr().err
