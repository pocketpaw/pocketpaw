# Tests for team mode's ask_teammate core (agents/team.py, tools/builtin/team.py).
# A fake backend registered with register_backend() stands in for every member,
# so no test spawns a real CLI or touches the network.

from __future__ import annotations

import asyncio
import os

import pytest

from pocketpaw.agents import registry
from pocketpaw.agents.protocol import AgentEvent
from pocketpaw.agents.team import resolve_roster, run_member
from pocketpaw.config import Settings
from pocketpaw.tools.builtin.team import AskTeammateTool

FAKE = "fake_team"


class FakeBackend:
    script: list[AgentEvent] = []
    hang = False
    instances: list[FakeBackend] = []

    def __init__(self, settings):
        self.settings = settings
        self.stopped = False
        self.messages: list[str] = []
        FakeBackend.instances.append(self)

    async def run(self, message, **_kw):
        self.messages.append(message)
        if FakeBackend.hang:
            await asyncio.sleep(3600)
        for ev in FakeBackend.script:
            yield ev

    async def stop(self):
        self.stopped = True


@pytest.fixture(autouse=True)
def _fake(monkeypatch):
    registry.register_backend(FAKE, __name__, "FakeBackend")
    FakeBackend.script = [AgentEvent("message", "hello "), AgentEvent("message", "world")]
    FakeBackend.hang = False
    FakeBackend.instances = []
    monkeypatch.setenv("POCKETPAW_TEAM_MEMBER", "x")
    monkeypatch.delenv("POCKETPAW_TEAM_MEMBER")  # teardown removes what run_member sets
    monkeypatch.delenv("POCKETPAW_REQUIRE_WORKSPACE_SCOPE", raising=False)
    yield
    registry._BACKEND_REGISTRY.pop(FAKE, None)


def _settings(**kw):
    kw.setdefault("team_members", [FAKE])
    return Settings(**kw)


async def test_member_output_joined_and_stopped(tmp_path):
    res = await run_member(FAKE, "do x", _settings(), cwd=tmp_path)
    assert res.output == "hello world"
    assert res.exit_code == 0 and not res.error
    (b,) = FakeBackend.instances
    assert b.stopped
    assert "do x" in b.messages[0]
    assert os.environ["POCKETPAW_TEAM_MEMBER"] == "1"


@pytest.mark.parametrize("roster", [[], ["other"]])
async def test_member_not_on_roster(tmp_path, roster):
    res = await run_member(FAKE, "t", _settings(team_members=roster), cwd=tmp_path)
    assert res.exit_code == 1 and "roster" in res.error
    assert FakeBackend.instances == []


async def test_unknown_backend_named(tmp_path):
    res = await run_member(
        "nope_backend", "t", _settings(team_members=["nope_backend"]), cwd=tmp_path
    )
    assert res.exit_code == 1 and "nope_backend" in res.error
    with pytest.raises(ValueError, match="nope_backend"):
        resolve_roster(_settings(team_members=[FAKE, "nope_backend"]))
    assert resolve_roster(_settings()) == [FAKE]


async def test_error_event(tmp_path):
    FakeBackend.script = [AgentEvent("message", "partial"), AgentEvent("error", "boom")]
    res = await run_member(FAKE, "t", _settings(), cwd=tmp_path)
    assert res.exit_code == 1 and "boom" in res.error


async def test_timeout_uses_setting_and_stops(tmp_path):
    FakeBackend.hang = True
    s = _settings().model_copy(update={"team_member_timeout_s": 0.05})
    res = await run_member(FAKE, "t", s, cwd=tmp_path)
    assert res.exit_code == 1 and "timed out" in res.error
    assert FakeBackend.instances[0].stopped


async def test_cwd_reaches_backend_settings(tmp_path):
    await run_member(FAKE, "t", _settings(), cwd=tmp_path)
    s = FakeBackend.instances[0].settings
    assert s.file_jail_path == tmp_path.resolve()
    assert s.codex_cli_working_directory == str(tmp_path.resolve())
    res = await run_member(FAKE, "t", _settings(), cwd=tmp_path / "missing")
    assert res.exit_code == 1 and len(FakeBackend.instances) == 1


async def test_depth_guard(tmp_path, monkeypatch):
    monkeypatch.setenv("POCKETPAW_TEAM_MEMBER", "1")
    res = await run_member(FAKE, "t", _settings(), cwd=tmp_path)
    assert res.exit_code == 1 and FakeBackend.instances == []


async def test_workspace_scope_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("POCKETPAW_REQUIRE_WORKSPACE_SCOPE", "1")
    res = await run_member(FAKE, "t", _settings(), cwd=tmp_path)
    assert res.exit_code == 1 and FakeBackend.instances == []


async def test_tool_caps_at_20k_and_is_cli_only(tmp_path, monkeypatch, capsys):
    import pocketpaw.config as config
    from pocketpaw.tools import cli
    from pocketpaw.tools.builtin import _LAZY_IMPORTS

    monkeypatch.setattr(config, "get_settings", lambda *a, **k: _settings())
    tool = AskTeammateTool()
    FakeBackend.script = [AgentEvent("message", "a" * 15_000)]
    assert await tool.execute(member=FAKE, task="t", cwd=str(tmp_path)) == "a" * 15_000
    FakeBackend.script = [AgentEvent("message", "a" * 30_000)]
    assert len(await tool.execute(member=FAKE, task="t", cwd=str(tmp_path))) <= 20_000
    assert "ask_teammate" in cli._TOOLS
    assert "AskTeammateTool" not in _LAZY_IMPORTS
    assert all("ask_teammate" not in str(v) for v in _LAZY_IMPORTS.values())
    cli._print_tool_list()
    assert "ask_teammate" in capsys.readouterr().out


def test_roster_from_env(monkeypatch):
    monkeypatch.setenv("POCKETPAW_TEAM_MEMBERS", '["a","b"]')
    assert Settings().team_members == ["a", "b"]
