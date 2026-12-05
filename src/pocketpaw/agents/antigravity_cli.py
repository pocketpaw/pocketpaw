"""Antigravity CLI backend: runs Google's ``agy`` binary as a subprocess.

Antigravity CLI replaced Gemini CLI (Google stopped serving Gemini CLI for
AI Pro/Ultra logins in June 2026), so the legacy ``gemini_cli`` backend name
resolves here. Each turn spawns ``agy --input-format stream-json
--output-format stream-json`` and writes ONE user message on stdin, then
closes it; agy runs the turn and exits. The prompt rides on stdin, never
argv, because PocketPaw system prompts outgrow Windows' command-line cap.
agy has no system-prompt flag, and the cwd is the user's real directory, so
the system prompt and recent history are folded into that user message
rather than written to a GEMINI.md / AGENTS.md file there.

Event schema (antigravity.google/docs/cli/headless): every stdout line is
``{"event": "<name>", "<name>": {...}}``. ``init`` carries the model;
``step_update`` carries ``step_type`` (``user_input`` / ``agent_response`` /
``tool`` / ``checkpoint``), ``state`` (``ACTIVE`` / ``DONE``), ``text_delta``
and ``tool_info``; ``result`` carries ``status`` (``SUCCESS`` / ``ERROR`` /
...), ``response``, ``error`` and run-total ``usage``. The ``user_input`` step
echoes the prompt and must never surface as assistant text.

cwd is ``settings.file_jail_path`` (team mode points it at a repo). Auth is
agy's own cached login (run ``agy`` once interactively). Permissions default
to ``--mode accept-edits``; ``antigravity_cli_skip_permissions`` opts into
``--dangerously-skip-permissions``. ``--mode plan`` (the team reviewer) also
passes a ``--settings`` allow-list of read-only commands (_READ_ONLY_COMMANDS).
Headless agy cannot prompt for approval: the first denied action ends the turn
with ``result`` SUCCESS, an empty ``response`` and ``denied_actions``, so a
turn that produced no text and denied something is reported as an error.
Per-run state stays in locals: AgentPool shares one backend instance across
concurrent runs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from pocketpaw.agents.backend import (
    _DEFAULT_IDENTITY,
    BackendInfo,
    BaseAgentBackend,
    Capability,
)
from pocketpaw.agents.codex_cli import CodexCLIBackend, _build_subprocess_env
from pocketpaw.agents.protocol import AgentEvent
from pocketpaw.config import Settings
from pocketpaw.tools.policy import ToolPolicy

logger = logging.getLogger(__name__)

_INSTALL_CMD = "brew install --cask antigravity-cli"
# One stream-json line can hold a whole tool output; asyncio's 64 KiB default
# readline limit would crash the stream on it.
_STREAM_LIMIT = 16 * 1024 * 1024
_MAX_TOOL_OUTPUT = 65536
# Plan mode allow rules. agy matches each segment of a chained command against
# these prefixes, so list read-only subcommands only (never bare `git`).
_READ_ONLY_COMMANDS = (
    "git status",
    "git diff",
    "git log",
    "git show",
    "git blame",
    "git grep",
    "git ls-files",
    "git rev-parse",
    "git cat-file",
    "git describe",
    "git show-ref",
    "git branch -a",
    "git branch -v",
    "git branch --list",
    "git branch --show-current",
    "git tag -l",
    "git tag --list",
    "git remote -v",
    "git stash list",
    "ls",
    "cat",
    "head",
    "tail",
    "grep",
    "wc",
    "pwd",
)
_PLAN_MODE_SETTINGS = json.dumps(
    {"permissions": {"allow": ["read_file(*)", *(f"command({c})" for c in _READ_ONLY_COMMANDS)]}}
)


class _RunState:
    """Per-run parse state (never stored on the shared backend instance)."""

    def __init__(self, model: str | None) -> None:
        self.model = model
        self.text_by_step: dict[Any, str] = {}
        self.tools_started: set[Any] = set()
        self.saw_text = False
        self.got_result = False


def _map_event(ev: dict, st: _RunState) -> list[AgentEvent]:
    """Translate one agy stream-json event into PocketPaw AgentEvents."""
    kind = ev.get("event")
    body = ev.get(kind) if isinstance(kind, str) else None
    if not isinstance(body, dict):
        return []

    if kind == "init":
        st.model = body.get("model") or st.model
        return []

    if kind == "step_update":
        step_type = body.get("step_type")
        idx = body.get("step_index")
        done = body.get("state") in ("DONE", "ERROR")  # ERROR = denied or failed tool

        if step_type == "agent_response":
            delta = body.get("text_delta") or ""
            prev = st.text_by_step.get(idx, "")
            # Defensive: a DONE update that repeats the whole step text must
            # not double the reply.
            if not delta or (done and delta == prev):
                return []
            st.text_by_step[idx] = prev + delta
            st.saw_text = True
            return [AgentEvent(type="message", content=delta)]

        if step_type == "tool":
            info = body.get("tool_info") or {}
            name = info.get("name") or body.get("tool_name") or "tool"
            out: list[AgentEvent] = []
            if idx not in st.tools_started:
                st.tools_started.add(idx)
                params = info.get("parameters") or {}
                logger.info("agy tool: %s %s", name, str(params)[:500])
                out.append(
                    AgentEvent(
                        type="tool_use",
                        content=f"Running: {name}",
                        metadata={"name": name, "input": params},
                    )
                )
            if done:
                err = info.get("error")
                if err:
                    content = f"[error] {err.get('message') or err}"
                else:
                    output = info.get("output")
                    if output is None:
                        content = ""
                    elif isinstance(output, str):
                        content = output
                    else:
                        content = json.dumps(output, default=str)
                out.append(
                    AgentEvent(
                        type="tool_result",
                        content=content[:_MAX_TOOL_OUTPUT],
                        metadata={"name": name},
                    )
                )
            return out

        return []  # user_input echo, checkpoint, subagent steps

    if kind == "result":
        st.got_result = True
        out = []
        status = body.get("status")
        response = body.get("response")
        if status == "SUCCESS" and not st.saw_text and isinstance(response, str) and response:
            out.append(AgentEvent(type="message", content=response))
        usage = body.get("usage")
        if isinstance(usage, dict):
            out.append(
                AgentEvent(
                    type="token_usage",
                    content="",
                    metadata={
                        "input_tokens": int(usage.get("input_tokens") or 0),
                        "output_tokens": int(usage.get("output_tokens") or 0),
                        "cached_input_tokens": int(usage.get("cache_read_tokens") or 0),
                        "model": st.model or "(agy-default)",
                        "backend": "antigravity_cli",
                    },
                )
            )
        denied = body.get("denied_actions")
        if status == "SUCCESS" and not st.saw_text and not response and denied:
            names = ", ".join(
                str(d.get("display_name") or d.get("action")) if isinstance(d, dict) else str(d)
                for d in denied
            )
            out.append(
                AgentEvent(
                    type="error",
                    content=(
                        f"Antigravity CLI produced no answer: headless mode denied {names} "
                        "and agy ends the turn on the first denial. Allow it under "
                        "permissions.allow in agy's settings.json (e.g. command(<prefix>))."
                    ),
                )
            )
        if status and status != "SUCCESS":
            err = body.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            out.append(
                AgentEvent(
                    type="error",
                    content=f"Antigravity CLI error: {msg or f'run ended with status {status}'}",
                )
            )
        return out

    return []


class AntigravityCLIBackend(BaseAgentBackend):
    """Antigravity CLI (``agy``) backend: subprocess, stream-json events."""

    @staticmethod
    def info() -> BackendInfo:
        return BackendInfo(
            name="antigravity_cli",
            display_name="Antigravity CLI",
            capabilities=(
                Capability.STREAMING
                | Capability.TOOLS
                | Capability.MCP
                | Capability.MULTI_TURN
                | Capability.CUSTOM_SYSTEM_PROMPT
            ),
            builtin_tools=[],
            tool_policy_map={},
            required_keys=[],
            supported_providers=[],
            install_hint={
                "external_cmd": _INSTALL_CMD,
                "docs_url": "https://antigravity.google/docs/cli/headless/",
            },
            beta=True,
        )

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._binary: str | None = shutil.which("agy")
        self._stop_flag = False
        self._procs: set[asyncio.subprocess.Process] = set()
        self._extra_env: dict[str, str] = {}
        self._policy = ToolPolicy(
            profile=settings.tool_profile,
            allow=settings.tools_allow,
            deny=settings.tools_deny,
        )
        if not self._binary:
            logger.warning("Antigravity CLI (agy) not found. Install with: %s", _INSTALL_CMD)

    def get_tool_policy(self) -> ToolPolicy:
        return self._policy

    def set_tool_policy(self, policy: ToolPolicy) -> None:
        # Stored, not enforced: tools run inside the external agy process.
        self._policy = policy

    def attach_subprocess_env(self, env: dict[str, str]) -> None:
        self._extra_env.update(env)

    def _command(self) -> list[str]:
        mode = self.settings.antigravity_cli_mode or "accept-edits"
        cmd = [
            str(self._binary),
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--mode",
            mode,
        ]
        if mode == "plan":
            cmd += ["--settings", _PLAN_MODE_SETTINGS]
        if self.settings.antigravity_cli_model:
            cmd += ["--model", self.settings.antigravity_cli_model]
        if self.settings.antigravity_cli_skip_permissions:
            cmd.append("--dangerously-skip-permissions")
        return cmd

    @staticmethod
    def _compose_prompt(message: str, system_prompt: str | None, history: list[dict] | None) -> str:
        instructions = system_prompt or _DEFAULT_IDENTITY
        if history:
            instructions = CodexCLIBackend._inject_history(instructions, history)
        return f"<system-instructions>\n{instructions}\n</system-instructions>\n\n{message}"

    async def run(
        self,
        message: str,
        *,
        system_prompt: str | None = None,
        history: list[dict] | None = None,
        session_key: str | None = None,
    ) -> AsyncIterator[AgentEvent]:
        if not self._binary:
            yield AgentEvent(
                type="error",
                content=f"Antigravity CLI (agy) not found.\n\nInstall with: {_INSTALL_CMD}",
            )
            yield AgentEvent(type="done", content="")
            return

        self._stop_flag = False
        env = _build_subprocess_env(system_prompt or "")
        env.update(self._extra_env)
        jail = Path(self.settings.file_jail_path).expanduser()
        cwd = str(jail) if jail.is_dir() else None
        st = _RunState(self.settings.antigravity_cli_model or None)
        payload = json.dumps(
            {
                "event": "user",
                "message": {"content": self._compose_prompt(message, system_prompt, history)},
            }
        )

        proc: asyncio.subprocess.Process | None = None
        stderr_task: asyncio.Task | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._command(),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
                env=env,
                limit=_STREAM_LIMIT,
            )
            self._procs.add(proc)
            # Drain stderr concurrently so a chatty CLI can't fill the pipe and
            # deadlock; its tail feeds the error message.
            stderr_task = asyncio.create_task(proc.stderr.read())
            try:
                proc.stdin.write((payload + "\n").encode("utf-8"))
                await proc.stdin.drain()
                proc.stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass  # agy exited early; stderr + exit code explain why

            async for raw in proc.stdout:
                if self._stop_flag:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("{"):
                    if line:
                        logger.debug("agy non-JSON stdout: %r", line[:120])
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("agy unparseable line: %r", line[:120])
                    continue
                for out in _map_event(ev, st):
                    yield out

            if not self._stop_flag:
                code = await proc.wait()
                stderr = (await stderr_task).decode("utf-8", errors="replace").strip()
                if code != 0 and not st.got_result:
                    yield AgentEvent(
                        type="error",
                        content=(
                            f"Antigravity CLI exited with code {code}: "
                            f"{stderr[-2000:] or '(no stderr)'}\n\n"
                            "If it is not signed in, run `agy` once interactively."
                        ),
                    )
            yield AgentEvent(type="done", content="")
        except Exception as exc:  # noqa: BLE001 — surface to the agent loop
            logger.exception("Antigravity CLI run failed")
            yield AgentEvent(type="error", content=f"Antigravity CLI error: {exc}")
            yield AgentEvent(type="done", content="")
        finally:
            if proc is not None:
                self._procs.discard(proc)
                if proc.returncode is None:
                    try:
                        proc.kill()
                        await proc.wait()
                    except ProcessLookupError:
                        pass
            if stderr_task is not None and not stderr_task.done():
                stderr_task.cancel()

    async def stop(self) -> None:
        self._stop_flag = True
        for proc in list(self._procs):
            try:
                proc.kill()
            except ProcessLookupError:
                pass

    async def get_status(self) -> dict[str, Any]:
        return {
            "backend": "antigravity_cli",
            "cli_available": self._binary is not None,
            "running": bool(self._procs),
            "model": self.settings.antigravity_cli_model or "(agy-default)",
        }
