# ee/pocketpaw_ee/game/engine.py — the bridge to the paw-engine CLI (a separate
# TS repo, built to <PAW_ENGINE_DIR>/dist/cli.js). One subprocess per call:
# argv is a fixed list (runner, cli.js, command), the input is JSON on stdin,
# and the result is the LAST JSON line of stdout. No shell, ever.
#
# Contract of the CLI: exit 0 even for a world that fails its check (ok:false);
# 1 = unusable input, 2 = unknown command, 3 = the engine itself failed. stdin
# is capped at 8 MB on its side; callers here cap far lower (world_service).
#
# Errors are one typed ``EngineError`` whose ``code`` the HTTP layer maps:
# ``engine_missing`` (503: PAW_ENGINE_DIR unset, no dist/cli.js, no node/bun,
# or the spawn failed), ``timeout`` (504), ``bad_input`` (400, exit 1),
# ``engine_failed`` (502: any other non-zero exit or no JSON answer),
# ``engine_busy`` (503: all MAX_CONCURRENT slots taken past QUEUE_WAIT_SEC).
# The child gets a minimal env (PATH, HOME, NODE_OPTIONS) and is killed on
# timeout and on cancellation.
#
# Modelled on sites/project_tools.run_cli; a local copy because that one is
# bound to the sites generator's argv.

"""Subprocess bridge to the paw-engine CLI."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any

#: One engine call. ``check`` measures ~100 ms on the shipped worlds; a run past
#: this is killed by pid and reported.
ENGINE_TIMEOUT_SEC = 10.0
#: Engine processes allowed at once per web process, and how long a call waits
#: for a slot before it is ``engine_busy`` (503).
MAX_CONCURRENT = 4
QUEUE_WAIT_SEC = 5.0
_slots = asyncio.Semaphore(MAX_CONCURRENT)

# The subprocess seam. Tests replace it with a fake that plays the CLI.
_create_subprocess_exec = asyncio.create_subprocess_exec

logger = logging.getLogger(__name__)


class EngineError(Exception):
    """An engine call that produced no usable answer."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def cli_argv() -> list[str]:
    """``[node|bun, <PAW_ENGINE_DIR>/dist/cli.js]``. Raises ``engine_missing``
    when the engine is not installed: no PATH fallback, so an unset dir can never
    run some other ``cli.js``."""
    root = os.environ.get("PAW_ENGINE_DIR", "").strip()
    cli = Path(root) / "dist" / "cli.js" if root else None
    if cli is None or not cli.is_file():
        raise EngineError("engine_missing", "The game engine is not installed.")
    runner = shutil.which("node") or shutil.which("bun")
    if not runner:
        raise EngineError("engine_missing", "The game engine needs node or bun, found neither.")
    return [runner, str(cli)]


def _last_json(stdout: str) -> dict[str, Any] | None:
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _child_env() -> dict[str, str]:
    """The engine's environment: only what node needs, never the server's secrets."""
    return {k: os.environ[k] for k in ("PATH", "HOME", "NODE_OPTIONS") if k in os.environ}


def _kill(proc: Any) -> None:
    try:
        proc.kill()
    except ProcessLookupError:
        pass


async def run(
    command: str, payload: dict[str, Any], *, timeout: float = ENGINE_TIMEOUT_SEC
) -> dict[str, Any]:
    """Run one engine ``command`` with ``payload`` on stdin; the parsed result.

    At most ``MAX_CONCURRENT`` engine processes run at once; a call that waits
    past ``QUEUE_WAIT_SEC`` for a slot is ``engine_busy``."""
    argv = cli_argv()
    stdin = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    try:
        await asyncio.wait_for(_slots.acquire(), QUEUE_WAIT_SEC)
    except TimeoutError as exc:
        raise EngineError("engine_busy", "The game engine is busy. Try again shortly.") from exc
    try:
        return await _run_one(argv, command, stdin, timeout)
    finally:
        _slots.release()


async def _run_one(argv: list[str], command: str, stdin: bytes, timeout: float) -> dict[str, Any]:
    try:
        proc = await _create_subprocess_exec(
            *argv,
            command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_child_env(),
        )
    except OSError as exc:
        raise EngineError("engine_missing", f"The game engine could not start ({exc}).") from exc
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except TimeoutError as exc:
        _kill(proc)
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except TimeoutError:
            pass
        raise EngineError(
            "timeout", f"The game engine did not answer within {int(timeout)}s."
        ) from exc
    except BaseException:
        # Cancelled (client went away, shutdown): never leave the child running.
        _kill(proc)
        raise
    code = proc.returncode or 0
    result = _last_json((stdout or b"").decode("utf-8", "replace"))
    if code == 1:
        raise EngineError(
            "bad_input", (result or {}).get("error") or "The engine refused the input."
        )
    if code != 0 or result is None:
        # The tail can carry server paths (node stack traces): log it, never return it.
        logger.warning(
            "game engine %s failed (exit %s): %s",
            command,
            code,
            (stderr or b"").decode("utf-8", "replace")[-500:],
        )
        raise EngineError("engine_failed", f"The game engine failed (exit {code}).")
    return result


__all__ = ["ENGINE_TIMEOUT_SEC", "MAX_CONCURRENT", "EngineError", "cli_argv", "run"]
