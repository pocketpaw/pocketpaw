"""Tests for the Antigravity CLI (``agy``) backend.

Runs the backend against a real subprocess: a tiny fake ``agy`` script that
records its argv, cwd and stdin, then prints recorded ``--output-format
stream-json`` lines. The event shapes follow the official headless docs
(antigravity.google/docs/cli/headless): ``{"event": "<name>", "<name>": {...}}``
with ``init`` / ``step_update`` / ``result``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pocketpaw.agents.backend import Capability
from pocketpaw.config import Settings

CONV = "c3b66b04-872b-4fbe-a3a4-058a026ef20a"


def _step(index, step_type, state, **extra):
    payload = {
        "conversation_id": CONV,
        "step_index": index,
        "state": state,
        "step_type": step_type,
        **extra,
    }
    return {"event": "step_update", "step_update": payload}


HAPPY_STREAM = [
    {"event": "init", "conversation_id": CONV, "init": {"cwd": "/x", "model": "neon-x"}},
    _step(0, "user_input", "DONE", text_delta="the whole prompt echoed back"),
    _step(
        1,
        "tool",
        "ACTIVE",
        tool_name="run_command",
        tool_info={"name": "run_command", "parameters": {"command": "ls"}},
    ),
    _step(
        1,
        "tool",
        "DONE",
        tool_name="run_command",
        tool_info={"name": "run_command", "parameters": {"command": "ls"}, "output": "a.txt"},
    ),
    _step(2, "agent_response", "ACTIVE", text_delta="Hello "),
    _step(2, "agent_response", "ACTIVE", text_delta="there."),
    _step(3, "checkpoint", "DONE"),
    {
        "event": "result",
        "result": {
            "conversation_id": CONV,
            "status": "SUCCESS",
            "response": "Hello there.",
            "usage": {
                "input_tokens": 120,
                "output_tokens": 30,
                "thinking_tokens": 5,
                "cache_read_tokens": 40,
                "total_tokens": 155,
            },
        },
    },
]


def _fake_agy(tmp_path: Path, lines, *, exit_code=0, stderr="", noise="") -> Path:
    """Write an executable fake ``agy`` that records its call and prints ``lines``."""
    capture = tmp_path / "capture.json"
    script = tmp_path / "agy"
    out = noise + "".join(json.dumps(line) + "\n" for line in lines)
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "data = sys.stdin.read()\n"
        f"json.dump({{'argv': sys.argv[1:], 'cwd': os.getcwd(), 'stdin': data,"
        f" 'env_ws': os.environ.get('POCKETPAW_WORKSPACE_ID')}}, open({str(capture)!r}, 'w'))\n"
        f"sys.stdout.write({out!r})\n"
        f"sys.stderr.write({stderr!r})\n"
        f"sys.exit({exit_code})\n"
    )
    script.chmod(0o755)
    return script


def _backend(tmp_path: Path, script: Path, **overrides):
    from pocketpaw.agents.antigravity_cli import AntigravityCLIBackend

    jail = tmp_path / "jail"
    jail.mkdir(exist_ok=True)
    settings = Settings(file_jail_path=jail, **overrides)
    backend = AntigravityCLIBackend(settings)
    backend._binary = str(script)
    return backend


async def _collect(backend, message="hi", **kwargs):
    return [e async for e in backend.run(message, **kwargs)]


def _capture(tmp_path: Path) -> dict:
    return json.loads((tmp_path / "capture.json").read_text())


class TestInfo:
    def test_info(self):
        from pocketpaw.agents.antigravity_cli import AntigravityCLIBackend

        info = AntigravityCLIBackend.info()
        assert info.name == "antigravity_cli"
        assert info.display_name == "Antigravity CLI"
        assert Capability.STREAMING in info.capabilities
        assert info.required_keys == []
        assert "antigravity-cli" in info.install_hint["external_cmd"]

    async def test_missing_binary_yields_error_and_done(self, tmp_path):
        from pocketpaw.agents.antigravity_cli import AntigravityCLIBackend

        backend = AntigravityCLIBackend(Settings(file_jail_path=tmp_path))
        backend._binary = None
        events = await _collect(backend)
        assert [e.type for e in events] == ["error", "done"]
        assert "agy" in events[0].content


class TestRun:
    async def test_happy_path_maps_events(self, tmp_path):
        backend = _backend(tmp_path, _fake_agy(tmp_path, HAPPY_STREAM))
        events = await _collect(backend, "what files?", system_prompt="You are Paw.")

        types = [e.type for e in events]
        assert types[-1] == "done"
        assert "error" not in types

        # The echoed user_input step must never surface as assistant text.
        messages = [e.content for e in events if e.type == "message"]
        assert "".join(messages) == "Hello there."

        tool_uses = [e for e in events if e.type == "tool_use"]
        assert len(tool_uses) == 1
        assert tool_uses[0].metadata["name"] == "run_command"
        assert tool_uses[0].metadata["input"] == {"command": "ls"}

        tool_results = [e for e in events if e.type == "tool_result"]
        assert len(tool_results) == 1
        assert tool_results[0].content == "a.txt"
        assert tool_results[0].metadata["name"] == "run_command"

        usage = [e for e in events if e.type == "token_usage"]
        assert len(usage) == 1
        assert usage[0].metadata["input_tokens"] == 120
        assert usage[0].metadata["output_tokens"] == 30
        assert usage[0].metadata["cached_input_tokens"] == 40
        assert usage[0].metadata["model"] == "neon-x"
        assert usage[0].metadata["backend"] == "antigravity_cli"

    async def test_command_line_cwd_and_stdin(self, tmp_path):
        backend = _backend(tmp_path, _fake_agy(tmp_path, HAPPY_STREAM))
        await _collect(
            backend,
            "do the thing",
            system_prompt="SYSTEM-PROMPT-MARKER",
            history=[{"role": "user", "content": "earlier question"}],
        )
        cap = _capture(tmp_path)
        argv = cap["argv"]

        assert "-p" not in argv  # prompt goes over stdin, never argv
        assert argv[argv.index("--output-format") + 1] == "stream-json"
        assert argv[argv.index("--input-format") + 1] == "stream-json"
        assert argv[argv.index("--mode") + 1] == "accept-edits"
        assert "--dangerously-skip-permissions" not in argv
        assert "--model" not in argv  # empty setting = CLI default

        # cwd follows file_jail_path (team mode passes a repo path there).
        assert Path(cap["cwd"]).resolve() == (tmp_path / "jail").resolve()

        lines = [json.loads(line) for line in cap["stdin"].splitlines() if line.strip()]
        assert len(lines) == 1
        assert lines[0]["event"] == "user"
        content = lines[0]["message"]["content"]
        assert "SYSTEM-PROMPT-MARKER" in content
        assert "earlier question" in content
        assert content.rstrip().endswith("do the thing")

    async def test_model_and_permission_settings(self, tmp_path):
        backend = _backend(
            tmp_path,
            _fake_agy(tmp_path, HAPPY_STREAM),
            antigravity_cli_model="some-model",
            antigravity_cli_mode="auto",
            antigravity_cli_skip_permissions=True,
        )
        await _collect(backend)
        argv = _capture(tmp_path)["argv"]
        assert argv[argv.index("--model") + 1] == "some-model"
        assert argv[argv.index("--mode") + 1] == "auto"
        assert "--dangerously-skip-permissions" in argv

    async def test_subprocess_env_overlay(self, tmp_path):
        backend = _backend(tmp_path, _fake_agy(tmp_path, HAPPY_STREAM))
        backend.attach_subprocess_env({"POCKETPAW_WORKSPACE_ID": "ws-123"})
        await _collect(backend)
        assert _capture(tmp_path)["env_ws"] == "ws-123"

    async def test_non_json_stdout_is_skipped(self, tmp_path):
        backend = _backend(tmp_path, _fake_agy(tmp_path, HAPPY_STREAM, noise="some banner text\n"))
        events = await _collect(backend)
        assert "error" not in [e.type for e in events]
        assert "".join(e.content for e in events if e.type == "message") == "Hello there."

    async def test_done_state_repeating_full_text_is_not_doubled(self, tmp_path):
        stream = [
            _step(0, "agent_response", "ACTIVE", text_delta="Hi "),
            _step(0, "agent_response", "ACTIVE", text_delta="you"),
            _step(0, "agent_response", "DONE", text_delta="Hi you"),
            {"event": "result", "result": {"status": "SUCCESS", "response": "Hi you"}},
        ]
        backend = _backend(tmp_path, _fake_agy(tmp_path, stream))
        events = await _collect(backend)
        assert "".join(e.content for e in events if e.type == "message") == "Hi you"

    async def test_response_fallback_when_no_text_deltas(self, tmp_path):
        stream = [
            _step(0, "agent_response", "DONE"),
            {"event": "result", "result": {"status": "SUCCESS", "response": "Only here"}},
        ]
        backend = _backend(tmp_path, _fake_agy(tmp_path, stream))
        events = await _collect(backend)
        assert [e.content for e in events if e.type == "message"] == ["Only here"]

    async def test_tool_error(self, tmp_path):
        stream = [
            _step(
                0,
                "tool",
                "DONE",
                tool_name="run_command",
                tool_info={
                    "name": "run_command",
                    "parameters": {"command": "rm x"},
                    "error": {"type": "DENIED", "message": "needs approval"},
                },
            ),
            {"event": "result", "result": {"status": "SUCCESS", "response": "ok"}},
        ]
        backend = _backend(tmp_path, _fake_agy(tmp_path, stream))
        events = await _collect(backend)
        # A tool step seen only in DONE still gets its tool_use first.
        assert [e.type for e in events if e.type.startswith("tool")] == [
            "tool_use",
            "tool_result",
        ]
        result = next(e for e in events if e.type == "tool_result")
        assert "needs approval" in result.content

    async def test_result_error_status(self, tmp_path):
        stream = [
            {
                "event": "result",
                "result": {
                    "status": "ERROR",
                    "error": {"type": "MODEL", "message": "unknown model foo"},
                },
            }
        ]
        backend = _backend(tmp_path, _fake_agy(tmp_path, stream, exit_code=1))
        events = await _collect(backend)
        errors = [e for e in events if e.type == "error"]
        assert len(errors) == 1
        assert "unknown model foo" in errors[0].content
        assert events[-1].type == "done"

    async def test_nonzero_exit_without_result_reports_stderr(self, tmp_path):
        backend = _backend(
            tmp_path, _fake_agy(tmp_path, [], exit_code=1, stderr="not authenticated\n")
        )
        events = await _collect(backend)
        errors = [e for e in events if e.type == "error"]
        assert len(errors) == 1
        assert "not authenticated" in errors[0].content
        assert events[-1].type == "done"

    async def test_get_status(self, tmp_path):
        backend = _backend(tmp_path, _fake_agy(tmp_path, HAPPY_STREAM))
        status = await backend.get_status()
        assert status["backend"] == "antigravity_cli"
        assert status["cli_available"] is True


class TestRecordedLiveStream:
    """Parses real agy 1.5.25 output (``--mode plan``, trivial prompt, paths scrubbed)."""

    FIXTURE = Path(__file__).parent / "fixtures" / "agy_stream_json_plan_mode.ndjson"

    async def test_recorded_stream(self, tmp_path):
        lines = [json.loads(line) for line in self.FIXTURE.read_text().splitlines() if line]
        final = lines[-1]["result"]
        backend = _backend(tmp_path, _fake_agy(tmp_path, lines))
        events = await _collect(backend)

        assert "error" not in [e.type for e in events]
        assert events[-1].type == "done"
        text = "".join(e.content for e in events if e.type == "message")
        assert text == final["response"]

        assert [e.metadata["name"] for e in events if e.type == "tool_use"] == ["write_file"]
        results = [e for e in events if e.type == "tool_result"]
        assert len(results) == 1
        assert results[0].content == ""  # DONE tool step with no output field

        usage = [e for e in events if e.type == "token_usage"]
        assert len(usage) == 1
        assert usage[0].metadata["input_tokens"] == final["usage"]["input_tokens"]
        assert usage[0].metadata["cached_input_tokens"] == final["usage"]["cache_read_tokens"]
        # init carries no model when --model is unset
        assert usage[0].metadata["model"] == "(agy-default)"


class TestRecordedDeniedCommand:
    """Real agy 1.5.25 output from the team-mode reviewer (``--mode accept-edits``,
    toy repo, paths scrubbed). Headless agy ends the turn at the first denied
    action and still reports SUCCESS with an empty response."""

    FIXTURE = Path(__file__).parent / "fixtures" / "agy_stream_json_denied_command.ndjson"

    async def test_denied_action_with_no_text_is_an_error(self, tmp_path):
        lines = [json.loads(line) for line in self.FIXTURE.read_text().splitlines() if line]
        backend = _backend(tmp_path, _fake_agy(tmp_path, lines))
        events = await _collect(backend)

        assert not [e for e in events if e.type == "message"]
        # The ERROR-state tool step closes with a tool_result carrying the denial.
        results = [e for e in events if e.type == "tool_result"]
        assert len(results) == 1 and "denied permission" in results[0].content
        errors = [e for e in events if e.type == "error"]
        assert len(errors) == 1
        assert "denied" in errors[0].content and "command" in errors[0].content
        assert events[-1].type == "done"

    async def test_denied_action_after_text_keeps_text(self, tmp_path):
        stream = [
            _step(0, "agent_response", "DONE", text_delta="Found one bug."),
            {
                "event": "result",
                "result": {
                    "status": "SUCCESS",
                    "response": "Found one bug.",
                    "denied_actions": [{"action": "command", "display_name": "Bash"}],
                },
            },
        ]
        backend = _backend(tmp_path, _fake_agy(tmp_path, stream))
        events = await _collect(backend)
        assert "error" not in [e.type for e in events]
        assert "".join(e.content for e in events if e.type == "message") == "Found one bug."


async def test_plan_mode_allows_read_only_commands(tmp_path):
    backend = _backend(tmp_path, _fake_agy(tmp_path, HAPPY_STREAM), antigravity_cli_mode="plan")
    await _collect(backend)
    argv = _capture(tmp_path)["argv"]
    assert argv[argv.index("--mode") + 1] == "plan"
    allow = json.loads(argv[argv.index("--settings") + 1])["permissions"]["allow"]
    assert "command(git diff)" in allow
    assert not [r for r in allow if r in ("command(git)", "command(*)")]
    assert not [r for r in allow if "commit" in r or "push" in r]


async def test_accept_edits_mode_passes_no_settings(tmp_path):
    backend = _backend(tmp_path, _fake_agy(tmp_path, HAPPY_STREAM))
    await _collect(backend)
    assert "--settings" not in _capture(tmp_path)["argv"]
