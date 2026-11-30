"""
Claude Agent SDK backend: runs a turn on the Claude Code CLI through
``claude_agent_sdk``, keeping one warm CLI subprocess per backend.

Per-turn state. Options (system prompt, MCP servers, cwd, plugins) apply only at
``connect()``, so the system prompt holds session-stable layers and per-turn
context rides the query text in a ``<turn-context>`` block (``compose_turn_message``).
A ``_HistoryWatermark`` per client sends only unseen history; a diverged history
evicts the client. Stateless launches get the full history, native-resume none.

Warm-client key (``_client_cache_key``): session, cwd, model, allowed and denied
tools, the prompt's ``stable_digest`` (else its behavioural prefix), the skills
digest, tenant scope, a ``max_turns`` override and surface-scoped MCP servers. Any
change forces a fresh subprocess; the key also gates supervisor-leased clients.
Skill plugin dirs are content-addressed and reference-counted; a client whose
plugin dir vanished is rebuilt.

Side completions: an ``isolated`` run with tools off (a site's AI API) never
touches the warm client. It takes a pre-connected, never-queried standby
(``claude_sdk_standby.SideStandbys``, keyed like the warm client minus the
session), sends its one conversation and drops the client; a replacement connects
in the background. No client ever serves two conversations.

Lifecycle invariants:
  * Only the run holding ``_client_in_use`` + ``_lease_token`` releases it and
    tears down only the client it drove; ``cleanup()`` never releases a lease.
  * ``prewarm`` never evicts a client in use or one that already served the
    session, and takes the turn's ``model_override`` / ``tools_enabled``.
  * Every ``connect()`` is bounded by ``claude_sdk_connect_timeout`` (the stateless
    path bounds its first event the same way); a failed connect is never cached.
  * A stream that ends without its ResultMessage tears down the backend's own
    client, or interrupts and retires a supervisor-leased one.
  * ``stop(session_key)`` stops only that session's runs; the Bun-crash retry
    replays every ``run`` parameter except ``warm_client``.
  * API errors become one error event (a too-old CLI names
    ``POCKETPAW_CLAUDE_SDK_CLI_PATH``); a max-turns stop names the limit.

Options: ``max_turns`` is ``claude_sdk_max_turns`` unless a run overrides it (0
lifts the cap, N raises it, never lowers); the override is part of the key.
Permissions are bypassed (headless); ``cli_path`` comes from ``claude_sdk_cli_path``
(else the bundled CLI); ``max_buffer_size`` is 32 MiB. The env always carries
``MAX_MCP_OUTPUT_TOKENS`` (unless set) and ``ENABLE_CLAUDEAI_MCP_SERVERS=false``;
``ENABLE_TOOL_SEARCH`` is an operator opt-in. The turn's allowed tool set is
enforced by a PreToolUse gate (``_tool_gate_hook``, deny first), a pinned
``tools=`` list (plus ``_INFRA_TOOLS``) and ``disallowed_tools``; a scoped turn
starts only the MCP servers owning an allowed tool. Images ride every persistent
send (the stateless ``query()`` cannot carry them). Persistent turns are read via
``receive_response()`` (logfire's patched method); stateless ones open a span.

Tool-result media (``tool_media.py``): a PostToolUse hook on ``MEDIA_TOOL_IDS``
strips the ``__paw_media`` tag from what the model reads and parks the list by
``tool_use_id``; ``_tool_result_event`` puts it on the ``tool_result`` event's
``metadata["media"]`` (stripping the tag itself when the hook did not run).
"""

import asyncio
import base64
import hashlib
import logging
import os
import re
import sys
from collections.abc import AsyncIterator, Callable, Iterable
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from pocketpaw.agents.backend import (
    BackendInfo,
    BaseAgentBackend,
    Capability,
    ImageAttachment,
    LeasedClient,
    SessionHandle,
)
from pocketpaw.agents.claude_sdk_standby import SideStandbys
from pocketpaw.agents.protocol import AgentEvent
from pocketpaw.agents.tool_media import MEDIA_TOOL_IDS, split_media
from pocketpaw.config import Settings
from pocketpaw.observability import detached_span
from pocketpaw.security.rails import is_substring_blocked
from pocketpaw.tools.policy import (
    OPT_IN_MCP_SERVERS,
    SURFACE_SCOPED_MCP_SERVERS,
    ToolPolicy,
    ungranted_surface_servers,
)

logger = logging.getLogger(__name__)


def _scrub_nul_chars(options_kwargs: dict[str, Any]) -> list[str]:
    """Strip NUL characters out of the assembled options, IN PLACE.

    Returns the dotted/indexed paths that carried one, most useful field first as
    encountered, so the caller can log WHERE it came from.

    Why this exists: Windows ``CreateProcess`` refuses a command line, an
    environment block, or a cwd containing a NUL, and the SDK passes all three
    through untouched. One NUL anywhere in the option set therefore kills the spawn
    before the agent exists, with an error that names nothing:

        CLIConnectionError: Failed to start Claude Code: embedded null character

    Every turn on that path then fails identically and there is no way to tell from
    the message whether the offender was the system prompt, a tool id, an env value,
    or the working directory. POSIX is not immune either — ``execve`` takes
    NUL-terminated strings, so a NUL truncates the argument silently instead of
    failing loudly, which is worse.

    Stripping is always safe: a NUL is not valid in a prompt, a tool id, a model
    name, a path, or an env value, so there is no case where preserving one is
    correct. Reporting the path is the part that earns this function's keep — it
    turns an un-debuggable spawn failure into a working run plus a breadcrumb
    naming the source.
    """
    offenders: list[str] = []

    def walk(value: Any, path: str) -> Any:
        if isinstance(value, str):
            if "\0" in value:
                offenders.append(path)
                # Log the TEXT AROUND the NUL, not just the field name. The field
                # alone is not actionable: ``system_prompt`` is tens of thousands of
                # characters assembled from a surface preamble, the soul, the
                # about-member block, KB context and history, so "it was in
                # system_prompt" narrows nothing. The surrounding text names the
                # actual producer — that is how the first instance of this was
                # traced to a `.tgz` workspace snapshot the KB had indexed as text
                # and was injecting as raw gzip.
                #
                # ``env`` values are REDACTED to a length + offset: that is where
                # API keys and tokens live, and a log line is the wrong place for
                # them. The variable NAME is already in ``path``, which is the part
                # that identifies the source.
                i = value.index("\0")
                if path.startswith("env["):
                    logger.error(
                        "SDK: NUL in %s — value length %d, first NUL at offset %d "
                        "(value redacted: env carries credentials)",
                        path,
                        len(value),
                        i,
                    )
                else:
                    logger.error(
                        "SDK: NUL in %s at offset %d of %d — context: %r",
                        path,
                        i,
                        len(value),
                        value[max(0, i - 120) : i + 120],
                    )
                return value.replace("\0", "")
            return value
        # dict / list are rebuilt in place so the caller's object is the cleaned one.
        # Anything else (numbers, bools, None, hooks, session_store, transports) is
        # returned untouched — the guard must never coerce an opaque collaborator.
        if isinstance(value, dict):
            for key, item in list(value.items()):
                value[key] = walk(item, f"{path}[{key!r}]")
            return value
        if isinstance(value, list):
            for i, item in enumerate(value):
                value[i] = walk(item, f"{path}[{i}]")
            return value
        return value

    for key, item in list(options_kwargs.items()):
        options_kwargs[key] = walk(item, key)
    return offenders


class _RunState:
    """Per-run stop state: which session the run serves and whether ``stop``
    reached it. Replaces a single backend-wide flag that any new run reset."""

    __slots__ = ("session_key", "stopped")

    def __init__(self, session_key: str | None) -> None:
        self.session_key = session_key
        self.stopped = False


class _BuiltOptions(NamedTuple):
    """The product of ``ClaudeSDKBackend._build_options`` (feat/claude-sdk-prewarm).

    Bundles the assembled ``ClaudeAgentOptions`` plus everything ``run``'s
    dispatch + finally still need after option assembly was extracted into a
    shared helper so ``prewarm`` can build the IDENTICAL options the first turn
    will (same cache key → the prewarmed warm client is reused, not evicted):

      * ``options`` — the ``ClaudeAgentOptions`` instance to connect / query with.
      * ``options_kwargs`` — the raw kwargs dict; the token-usage event reads
        ``model`` off it.
      * ``llm`` — the resolved LLM client; ``run`` uses it to format API errors.
      * ``run_skills_root`` — the materialized skills plugin dir (or None). The
        build took ONE reference to it for the caller, who must release it
        with ``cleanup_run_skills`` when its run (or prewarm) ends.
      * ``plugin_digest`` — the plugin identity hash for the cache key: the
        skill set, the bundled flag and the dir's content fingerprint.
    """

    options: Any
    options_kwargs: dict[str, Any]
    llm: Any
    run_skills_root: Path | None
    plugin_digest: str


# Per-message read buffer handed to the SDK (``ClaudeAgentOptions.max_buffer_size``).
# The SDK default is 1 MB, and a tool result carrying screenshot tiles (the site
# preview / reference image tools) can exceed that in one JSON message, which
# kills the turn. 32 MiB leaves headroom without being unbounded.
_SDK_MAX_BUFFER_BYTES = 32 * 1024 * 1024

# Fallback for ``claude_sdk_max_mcp_output_tokens`` when settings carry no usable
# int (they are sometimes mocks). Mirrors the config default.
_DEFAULT_MAX_MCP_OUTPUT_TOKENS = 200_000

# The ENABLE_TOOL_SEARCH values Claude Code documents (N is 0-100):
# https://code.claude.com/docs/en/mcp#configure-tool-search
_TOOL_SEARCH_VALUES = re.compile(r"true|false|auto(?::(?:100|[1-9]?\d))?")

# Keys ``_log_once`` has already logged in this process.
_logged_once: set[str] = set()


def _log_once(key: str, level: int, msg: str, *args: object) -> None:
    """Log ``msg`` the first time ``key`` comes up in this process; drop repeats."""
    if key not in _logged_once:
        _logged_once.add(key)
        logger.log(level, msg, *args)


def _apply_tool_search(
    sdk_env: dict[str, str], setting: object, provider: str, *, claude_route: bool
) -> None:
    """Pass ``claude_sdk_tool_search`` to the CLI as ENABLE_TOOL_SEARCH, or say it is off.

    Claude Code turns MCP tool search off when ANTHROPIC_BASE_URL is not
    api.anthropic.com (most gateways drop ``tool_reference`` blocks) and then sends
    every MCP tool schema upfront. The SDK layers ``options.env`` over ``os.environ``,
    so a value written here would beat the operator's own. Like
    ``MAX_MCP_OUTPUT_TOKENS``, the setting is written only when the process env has
    no non-empty ENABLE_TOOL_SEARCH (the CLI reads an empty one as unset); with one,
    nothing is written and the CLI inherits it. A bool (a setattr skips the Settings
    validator) reads as "true"/"false"; any other non-``str`` (settings are
    sometimes mocks) reads as unset. With neither set, behind a gateway, one INFO
    line per process names the provider and the cost. ``claude_route`` is False for
    providers that never reach a Claude model (ollama, gemini): tool search cannot
    work there, so the setting is skipped with one WARNING per provider and there
    is no notice.
    """
    if isinstance(setting, bool):
        setting = "true" if setting else "false"
    value = setting.strip() if isinstance(setting, str) else ""
    if value and not _TOOL_SEARCH_VALUES.fullmatch(value):
        _log_once(
            f"tool-search-invalid:{value}",
            logging.WARNING,
            "Ignoring claude_sdk_tool_search=%r: expected true, false, auto or auto:N (N 0-100)",
            value,
        )
        value = ""
    if not claude_route:
        if value:
            _log_once(
                f"tool-search-unsupported:{provider}",
                logging.WARNING,
                "Ignoring claude_sdk_tool_search=%r: provider %s never reaches a Claude "
                "model, and MCP tool search needs one",
                value,
                provider,
            )
        return
    operator_value = os.environ.get("ENABLE_TOOL_SEARCH")
    if value and not operator_value:
        sdk_env["ENABLE_TOOL_SEARCH"] = value
    elif value and value != operator_value:
        _log_once(
            "tool-search-shadowed",
            logging.WARNING,
            "Ignoring claude_sdk_tool_search=%r: ENABLE_TOOL_SEARCH=%r in the process "
            "environment wins",
            value,
            operator_value,
        )
    if value or operator_value:
        return
    # The CLI's own test: an unset or empty base URL is first party, otherwise the
    # URL's host must be api.anthropic.com. Log the host only, never the URL (userinfo).
    base_url = sdk_env.get("ANTHROPIC_BASE_URL", os.environ.get("ANTHROPIC_BASE_URL"))
    if not base_url:
        return
    try:
        host = urlsplit(base_url).hostname
    except ValueError:
        host = None
    if host == "api.anthropic.com":
        return
    _log_once(
        "tool-search-off",
        logging.INFO,
        "Claude SDK: provider %s points the Claude Code CLI at %s, not api.anthropic.com, so "
        "the CLI turns MCP tool search off and sends every MCP tool schema upfront (measured "
        "with 37 MCP servers: ~105k input tokens per fresh request, ~19k with tool search). "
        "If the gateway forwards anthropic-beta headers and tool_reference blocks, set "
        "POCKETPAW_CLAUDE_SDK_TOOL_SEARCH=true; scripts/check_gateway_tool_search.py tests it.",
        provider,
        host or "a base URL with no host",
    )


# Default identity fallback (used when AgentContextBuilder prompt is not available)
_DEFAULT_IDENTITY = (
    "You are PocketPaw, a helpful AI assistant running locally on the user's computer."
)

_HTTP_TRANSPORTS: frozenset[str] = frozenset({"http", "sse", "streamable-http"})

# Fail-closed sentinel scope minted by ``_tenant_scope_key`` when tenancy is
# attached with a BLANK workspace id (AT-5). Matches no connector rows and
# must never unlock per-workspace features (e.g. the AT-7 Fabric
# introspector) — a half-attached tenancy degrades to "nothing available".
_SENTINEL_TENANT_SCOPE = "ws:__missing-workspace-id__"

# Universal pocket-creation grant. When a surface imposes a restrictive MCP
# allow-list (``SurfaceProfile.allow_mcp_tool_ids``), these ids are always kept
# so "create a pocket" works from every chat mode — the core capability. The
# create-pocket SKILL is plugin-loaded (not an MCP tool), so it stays reachable
# regardless. Plain ids (no EE import): allow/deny sets cross the OSS boundary
# as bare ``frozenset[str]``.
POCKET_CREATION_GRANT: frozenset[str] = frozenset(
    {
        "mcp__pocketpaw_pocket_specialist__create",
        "mcp__pocketpaw_pocket_planner__plan_pocket",
    }
)

# MCP servers whose tools survive ANY restrictive allow-list — the "general
# tools everywhere" set: connectors (composio) + the pocket lifecycle (read /
# widget edit / create / edit / plan). A mode's allow-list only names its
# SPECIALIZED tools; these servers stay available so every mode can still use
# connectors and build/edit pockets. Server is ``<server>`` in
# ``mcp__<server>__<tool>``.
ALWAYS_ALLOWED_MCP_SERVERS: frozenset[str] = frozenset(
    {
        "composio",
        "pocketpaw_pocket",
        "pocketpaw_pocket_specialist",
        "pocketpaw_pocket_planner",
    }
)


def _mcp_server_of(tool_id: str) -> str:
    """Extract ``<server>`` from an ``mcp__<server>__<tool>`` id (else "")."""
    parts = tool_id.split("__")
    return parts[1] if len(parts) >= 2 and parts[0] == "mcp" else ""


# The opening line of the scope block every pocket prompt starts with
# (``_SCOPE_BLOCK`` in ``pocketpaw.ripple._pockets``): the tag alone on its line.
# The bare tag also turns up mid-sentence (soul knowledge, agent instructions),
# and that must not lock a turn down to the pocket tool surface.
_POCKET_SCOPE_OPENING = re.compile(r"^<pocket-scope>[ \t]*$", re.MULTILINE)


# Tools the CLI calls on its own behalf (loading deferred MCP schemas, waiting for
# servers to connect). Plumbing, not capabilities: the tool gate always passes them
# and every turn with tools pins them, in this order, after its built-ins. One
# constant for both, since the CLI refuses any base tool ``tools=`` does not name.
_INFRA_TOOLS: tuple[str, ...] = ("ToolSearch", "WaitForMcpServers")


def _cli_server_name(name: str) -> str:
    """Spell an MCP server name the way Claude Code does in a tool id
    (``mcp__<server>__<tool>``): every character outside ``[A-Za-z0-9_-]`` becomes
    ``_``. Runs are kept, so "Google Drive (work)" is ``Google_Drive__work_`` and a
    ``__`` inside a name survives."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", name)


def _spell_for_cli(token: str, raw_names: list[str]) -> str:
    """Rewrite ``mcp__<raw>`` or ``mcp__<raw>__<tool>`` to the CLI's spelling when
    ``<raw>`` is a configured external server in ``raw_names`` (longest first: a
    raw name may itself contain ``__``). Any other token comes back unchanged.

    The CLI spells the tool segment by the same rule as the server, so spelling the
    whole remainder char by char yields the exact id the CLI names the tool.
    """
    if not token.startswith("mcp__"):
        return token
    rest = token[len("mcp__") :]
    for raw in raw_names:
        if rest == raw or rest.startswith(f"{raw}__"):
            return f"mcp__{_cli_server_name(rest)}"
    return token


def _server_grant_prefixes(entries: Iterable[str], external: frozenset[str]) -> tuple[str, ...]:
    """``<entry>__`` for every entry that grants a whole MCP server.

    Such an entry is a configured external server's ``mcp__<cli name>`` (in
    ``external``: the name may contain ``__``, so the entry's shape cannot say),
    or any other bare ``mcp__<server>`` with no ``__`` in the server. Code-defined
    server names never contain ``__``, so that covers provider ids like
    ``mcp__composio`` and the bare allow-list entries the connector docs promise
    admit a whole server. A full ``mcp__<server>__<tool>`` id grants only itself.
    """
    return tuple(
        f"{entry}__"
        for entry in sorted(set(entries))
        if entry in external or (_mcp_server_of(entry) and entry.count("__") == 1)
    )


def _deny_prefixes(deny: frozenset[str]) -> tuple[str, ...]:
    """``<entry>__`` for every ``mcp__`` deny entry. A deny covers every name below
    it, so a bare ``mcp__<server>`` deny refuses that whole server."""
    return tuple(f"{entry}__" for entry in sorted(deny) if entry.startswith("mcp__"))


def _servers_of(entries: Iterable[str], external: frozenset[str]) -> frozenset[str]:
    """The CLI-spelled server of every ``mcp__`` entry in ``entries``.

    An entry that is, or sits below, a configured external server's
    ``mcp__<cli name>`` (in ``external``) belongs to that whole name, matched
    longest first: the name may contain ``__``, so splitting would cut it short.
    Every other server is code-defined, never contains ``__``, and is the entry's
    first segment (``_mcp_server_of``). Non-``mcp__`` entries contribute nothing.
    """
    by_length = sorted(external, key=len, reverse=True)
    servers: set[str] = set()
    for entry in entries:
        owner = next((e for e in by_length if entry == e or entry.startswith(f"{e}__")), "")
        servers.add(owner[len("mcp__") :] if owner else _mcp_server_of(entry))
    return frozenset(servers - {""})


def _tool_gate_allows(
    name: object,
    allowed: frozenset[str],
    *,
    grants: tuple[str, ...] = (),
    deny: frozenset[str] = frozenset(),
    deny_below: tuple[str, ...] = (),
) -> bool:
    """The tool gate's rule: may a call to ``name`` run under ``allowed``?

    A denied name is refused first: one in ``deny``, or below a deny entry
    (``deny_below``, from ``_deny_prefixes``). That holds even when a server grant
    would admit the name. Otherwise yes when ``name`` is in ``allowed``, is an
    infrastructure tool, or starts with one of ``grants`` (the ``mcp__<server>__``
    prefixes of the servers allowed wholesale, from ``_server_grant_prefixes``).
    Anything else is refused, including a name that is not a non-empty string.
    """
    if not isinstance(name, str) or not name:
        return False
    if name in deny or name.startswith(deny_below):
        return False
    return name in allowed or name in _INFRA_TOOLS or name.startswith(grants)


def _tool_gate_hook(
    allowed_tools: list[str],
    *,
    grants: tuple[str, ...] = (),
    deny: frozenset[str] = frozenset(),
) -> Callable[..., Any]:
    """Build the PreToolUse hook that holds a turn to ``allowed_tools`` minus ``deny``.

    The CLI runs under ``bypassPermissions``, where ``allowed_tools`` only
    auto-approves: a tool missing from it is still offered and still runs. This
    hook is the enforcement. It is registered with ``matcher=None`` so it sees
    every call, MCP tools included. Every set it reads is snapshotted here, once
    per turn, so a later edit cannot widen the gate. ``grants`` are the
    ``mcp__<server>__`` prefixes of the servers ``allowed_tools`` allows wholesale.
    It never raises (that tears down the CLI stream); an error denies the call.
    """
    allowed = frozenset(allowed_tools)
    grants = tuple(grants)
    deny = frozenset(deny)
    deny_below = _deny_prefixes(deny)

    async def gate(input_data: Any, tool_use_id: str | None, context: Any) -> dict:
        try:
            name = input_data.get("tool_name")
            if _tool_gate_allows(name, allowed, grants=grants, deny=deny, deny_below=deny_below):
                return {}
            logger.warning("Tool gate denied %r: not in this turn's allowed tools", name)
            reason = f"PocketPaw: the tool '{name}' is not enabled for this agent here."
        except Exception:  # noqa: BLE001 — a raising hook kills the CLI stream
            logger.exception("Tool gate failed; denying the call")
            reason = "PocketPaw tool gate error: the call was blocked as a precaution."
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }

    return gate


# ── the Windows prompt spill ────────────────────────────────────────────────
#
# Windows caps a whole command line at ~32,767 chars (CreateProcess), and the SDK
# passes a string ``system_prompt`` inline via ``--system-prompt``. A long
# identity/KB prompt blows that limit and surfaces as a misleading
# ``CLINotFoundError``, so since SDK 0.1.72 we hand it a
# ``{"type": "file", "path": ...}`` dict instead and the CLI reads
# ``--system-prompt-file``.
#
# THE FILENAME CARRIES A HASH OF THE CONTENT (PA-7b), where it used to be one
# fixed path, ``~/.pocketpaw/runtime/system_prompt.md``. That single path was two
# bugs wearing one coat:
#
# * A CROSS-RUN RACE. ``AgentPool`` holds one backend instance per agent, so two
#   concurrent large-prompt runs on one box both wrote that file and whichever
#   CLI subprocess started second read the other's prompt. Windows-only, so the
#   cloud never saw it — but the desktop app runs a pool.
# * A CACHE-KEY COLLAPSE. ``_behavior_prefix`` has no text to cut when the prompt
#   arrives as a dict, so it returns ``file:<path>`` — which was CONSTANT. Every
#   prompt over the threshold hashed identically, so the warm client stopped
#   rebuilding on prompt changes for exactly the prompts big enough to spill:
#   the staleness the behavioural-prefix key exists to prevent, restored at the
#   top of the size range.
#
# Content-addressing fixes both at once and adds no I/O to ``_client_cache_key``,
# which reads the path it is given and nothing else. What it costs: the name
# hashes the WHOLE prompt, volatile tail included, so a no-digest caller on
# Windows now rebuilds its warm client on every spilled turn instead of never.
# That is the right side of the trade — never rebuilding meant serving the wrong
# prompt — and it is close to free in practice, because the callers still without
# a digest (the pocket specialist, out-of-tree embedders) build an isolated
# backend per run and stop it in a ``finally``, so they have no warm client to
# lose. Hashing the STABLE PREFIX instead would keep the key still, and would be
# wrong: two prompts with the same prefix and different tails would share a
# filename, and the CLI would read one of them for both.
#
# NOT SCOPED PER AGENT, deliberately. A hash of the content already separates two
# tenants' prompts, because their prompts differ; two runs that land on one
# filename have byte-identical content, so there is nothing one could learn from
# the other. An agent/session directory would multiply the surface the pruner has
# to walk without changing what any process can read (same OS user, same home).
# Windows caps the WHOLE command line at ~32,767 chars (CreateProcess).
_WINDOWS_PROMPT_SPILL_BYTES = 24_000

# POSIX caps a SINGLE argv entry at MAX_ARG_STRLEN = PAGE_SIZE * 32 = 131,072
# bytes (linux/binfmts.h). This is NOT the familiar ARG_MAX (~2 MB, the whole
# vector): the per-argument ceiling is 16x smaller and much less known, which is
# how a prompt comfortably under ARG_MAX still fails to exec. Over it, execve
# returns E2BIG and the SDK surfaces it as
#
#   Failed to start Claude Code: [Errno 7] Argument list too long: .../claude
#
# 96,000 leaves ~35 KiB for the rest of the command line — the flag itself, the
# tool allow-list, the MCP server config. A threshold set AT the kernel limit
# would still fail to exec.
_POSIX_PROMPT_SPILL_BYTES = 96_000


def _prompt_spill_threshold(os_name: str = os.name) -> int:
    """Max BYTES this platform will carry as an inline ``--system-prompt``."""
    return _WINDOWS_PROMPT_SPILL_BYTES if os_name == "nt" else _POSIX_PROMPT_SPILL_BYTES


def _prompt_must_spill(prompt: str, os_name: str = os.name) -> bool:
    """Is this prompt too long to pass inline on this platform?

    EVERY platform has a ceiling, which this got wrong until 2026-09-15: the
    check read ``os.name == "nt" and ...``, so on POSIX it answered False for a
    prompt of any size and the spill was never armed where the product actually
    runs. A cloud turn carrying a large upload (``_ATTACHMENT_TOTAL_CHARS`` is
    100,000) cleared the per-argument limit and the CLI failed to exec at all.

    MEASURED IN BYTES, because the kernel counts bytes and ``len()`` counts code
    points. These prompts are full of em dashes and box drawing — 3 bytes each
    in UTF-8 — so a prompt that reads as "40,000 chars, half the limit" can be
    120,000 bytes and refuse to exec. ``errors="replace"`` keeps a lone
    surrogate from raising here: this is a size check, and the same replacement
    is what the spill write and the SDK would do with it anyway.

    ``os_name`` is a parameter rather than a read of the global so a test can
    exercise the OTHER platform's branch without patching ``os.name``. Patching
    it looks equivalent and is not: ``pathlib`` decides at IMPORT time whether
    ``WindowsPath.__new__`` is real or a stub that raises, so a POSIX process
    with ``os.name`` forced to ``"nt"`` sends every ``Path(...)`` to the raising
    stub. The old spill test did exactly that and only CI could see it.
    """
    return len(prompt.encode("utf-8", "replace")) > _prompt_spill_threshold(os_name)


# How many spilled prompts survive a prune. They are 24k+ chars each and they
# accumulate in the user's HOME, so an unbounded pile is not an acceptable price
# for a cache key. 32 is chosen to be larger than any plausible count of live
# concurrent sessions on one desktop (a file is only load-bearing between the
# spill and the CLI's read at process start) while still bounding the directory
# at a few MB.
_SPILLED_PROMPT_KEEP = 32
_SPILLED_PROMPT_STEM = "system_prompt-"


def _spilled_prompt_path(prompt: str) -> Path:
    """The content-addressed path a given prompt spills to.

    32 hex chars (128 bits), wider than the 16 used by ``_client_cache_key`` and
    ``_plugin_digest``, because a collision means something different here. A
    collision in a CACHE key costs a wrong reuse of an in-memory object; a
    collision in this name means the write is skipped and the CLI reads ANOTHER
    prompt off disk. Cheap insurance for 16 characters of filename.
    """
    digest = hashlib.sha256(prompt.encode("utf-8", "replace")).hexdigest()[:32]
    return Path.home() / ".pocketpaw" / "runtime" / "prompts" / f"{_SPILLED_PROMPT_STEM}{digest}.md"


def _spill_prompt_to_file(prompt: str) -> Path:
    """Write ``prompt`` to its content-addressed path and return it.

    Skips the write when the file is already there: the name IS the content, so
    an existing file has the bytes we were about to write. That also removes the
    common concurrent case — two turns on the same prompt — from the race
    entirely, rather than relying on the write being atomic.

    For the uncommon case (two processes spilling the same NEW prompt at once)
    the write goes to a pid-suffixed temp and is moved into place. On Windows the
    move fails if the destination exists or is open; both mean somebody else
    landed the identical bytes first, so the failure is swallowed and their file
    is used.
    """
    path = _spilled_prompt_path(prompt)
    if path.exists():
        # Refresh the mtime: the prune keeps the NEWEST files, so a reused file
        # left at its original mtime could be pruned by a sibling's spill before
        # the CLI launched for this turn reads it.
        try:
            os.utime(path)
        except OSError:  # pragma: no cover - best effort
            pass
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    # Bytes, not write_text: text mode on Windows turns every "\n" into "\r\n",
    # so the CLI would read a prompt that differs from the one we hashed.
    tmp.write_bytes(prompt.encode("utf-8", "replace"))
    try:
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:  # pragma: no cover - best effort
            pass
        return path
    _prune_spilled_prompts(path.parent, protect=path)
    return path


def _prune_spilled_prompts(
    directory: Path, keep: int = _SPILLED_PROMPT_KEEP, *, protect: Path | None = None
) -> None:
    """Keep the ``keep`` newest spilled prompts in ``directory``; drop the rest.

    Runs only after a NEW file was created, which is the only moment the
    directory grows.

    ``protect`` is the file the caller is about to hand to the CLI, and it is
    excluded from the candidates rather than trusted to sort first. Newest-by-
    mtime would USUALLY put it at the head, but "usually" is not a property to
    hang a turn on: filesystem timestamp resolution is coarse enough that a burst
    of spills can tie, and a tie resolves to glob order. One slot of the budget is
    reserved for it so the total stays at ``keep``.

    Best-effort throughout: a prompt file that cannot be deleted (a live CLI
    holding it open on Windows) is left for the next prune and never fails the
    turn. The glob is deliberately wider than ``*.md`` so an orphaned ``.tmp``
    from a process that died mid-write is bounded too.
    """
    try:
        files = sorted(
            (p for p in directory.glob(f"{_SPILLED_PROMPT_STEM}*") if p.is_file()),
            key=lambda p: p.stat().st_mtime_ns,
            reverse=True,
        )
    except OSError:  # pragma: no cover - unreadable dir
        return
    budget = keep - 1 if protect is not None else keep
    survivors = 0
    for candidate in files:
        if candidate == protect:
            continue
        if survivors < budget:
            survivors += 1
            continue
        try:
            candidate.unlink()
        except OSError:
            logger.debug("could not prune spilled system prompt %s", candidate)


def _without_run_stderr(options: Any) -> Any:
    """``options`` for a standby client: the same, minus the calling run's stderr
    sink (a standby outlives that run). Options that are not a dataclass are
    returned as they are."""
    import dataclasses

    if dataclasses.is_dataclass(options) and not isinstance(options, type):
        try:
            return dataclasses.replace(options, stderr=_drop_stderr)
        except (TypeError, ValueError):
            return options
    return options


def _drop_stderr(line: str) -> None:
    logger.debug("Claude CLI stderr (standby): %s", line)


def _bundled_cli_path() -> Path | None:
    """The CLI shipped inside the ``claude-agent-sdk`` wheel, if there is one.

    The SDK prefers this binary over anything on PATH, so a machine with no
    ``claude`` installed still has a working CLI when the wheel bundles one.
    """
    try:
        import claude_agent_sdk
    except ImportError:
        return None
    name = "claude.exe" if os.name == "nt" else "claude"
    path = Path(claude_agent_sdk.__file__).parent / "_bundled" / name
    return path if path.is_file() else None


def _claude_cli_available(cli_path: str | None) -> bool:
    """Whether a CLI the SDK will actually spawn exists.

    Mirrors the SDK's own order: an explicit ``cli_path`` (the operator's
    ``claude_sdk_cli_path``) wins and must exist; otherwise the bundled CLI;
    otherwise ``claude`` on PATH.
    """
    import shutil

    if isinstance(cli_path, str) and cli_path.strip():
        return Path(cli_path).is_file()
    if _bundled_cli_path() is not None:
        return True
    return shutil.which("claude") is not None


# Upper bound on one ``connect()`` of the CLI subprocess when the setting is
# absent or unusable. ``CLAUDE_CODE_STREAM_CLOSE_TIMEOUT`` (24 h, see ``run``)
# also sets the SDK's own initialize timeout, so without this a CLI that hangs
# during start-up would hold the warm-client lock for a day.
_DEFAULT_CONNECT_TIMEOUT_S = 90.0


class _StatelessStreamCut:
    """Yielded by ``_resilient_query`` when a parse error killed the stateless
    stream, so ``run`` can tell the user the reply was cut off."""


_STATELESS_STREAM_CUT = _StatelessStreamCut()

_CLI_TOO_OLD_RE = re.compile(
    r"Claude Code (?P<version>[\d.]+) does not support this model"
    r"|version (?P<required>[\d.]+) or newer is required",
    re.IGNORECASE,
)


def _effective_max_turns(configured: int, requested: int | None) -> int | None:
    """The ``max_turns`` a run's options carry, None meaning unlimited.

    ``configured`` is ``claude_sdk_max_turns`` (0 = unlimited). ``requested`` is the
    run's override: None keeps ``configured``, 0 lifts the cap for this run, and
    N > 0 raises it to N. A request never lowers the cap or limits an unlimited one."""
    if not configured or requested == 0:
        return None
    if requested and requested > configured:
        return requested
    return configured


def _result_error_text(event: Any, *, max_turns: int | None) -> str:
    """The user-facing text for a ``ResultMessage`` with ``is_error`` set.

    ``result`` is None on the ``error_*`` subtypes (max turns, execution errors),
    which used to reach the user as the string "None". A CLI too old for the
    requested model gets one message naming the setting that fixes it.
    """
    result = getattr(event, "result", None)
    subtype = getattr(event, "subtype", "") or ""
    terminal = getattr(event, "terminal_reason", None) or ""
    if isinstance(result, str) and result.strip():
        text = result.strip()
    elif subtype == "error_max_turns" or terminal == "max_turns":
        limit = max_turns or getattr(event, "num_turns", None)
        if limit:
            return (
                f"Stopped after reaching the tool-turn limit ({limit}). "
                "Ask me to continue, or raise the limit in settings."
            )
        return "Stopped after reaching the tool-turn limit."
    else:
        errors = getattr(event, "errors", None) or []
        text = "; ".join(str(e) for e in errors if e) or (
            f"The agent run failed ({subtype})." if subtype else "The agent run failed."
        )
    return _cli_too_old_message(text) or text


def _cli_too_old_message(text: str) -> str | None:
    """One clear message for "this CLI is too old for this model", else None."""
    match = _CLI_TOO_OLD_RE.search(text or "")
    if not match:
        return None
    found = match.group("version")
    which = f"The Claude Code CLI in use ({found})" if found else "The Claude Code CLI in use"
    return (
        f"{which} is too old for the selected model. Set "
        "POCKETPAW_CLAUDE_SDK_CLI_PATH to a newer `claude` binary, or pick another model."
    )


def _mcp_result_text(content: object) -> str:
    """Extract the plain-text payload from a tool-result content envelope.

    Handles EVERY shape the CLI/SDK can put on a tool result, so a payload is
    never dropped for an unexpected wrapper:

    * a plain ``str`` (Bash ``tool_result`` content) — passes through unchanged;
    * a ``dict`` MCP envelope (``{"content": [{"type": "text", "text":
      "..."}], "is_error": bool}`` — what ``ServerToolResultBlock.content``
      carries for in-process SDK MCP tools like ``build_studio_flow``);
    * a BARE ``list`` of text blocks (``[{"type": "text", "text": ...}]`` —
      what the CLI emits for an MCP ``tool_result`` inside a ``user`` message,
      parsed by the SDK as ``ToolResultBlock.content``).

    Unwraps the text blocks so the loop's detector sees the bare payload
    (e.g. ``{"studio_flow": {...}}``) rather than the wrapper — which would
    otherwise win the brace-match and hide the marker.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        inner = content.get("content")
        if isinstance(inner, str):
            return inner
        if isinstance(inner, list):
            parts: list[str] = []
            for item in inner:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
                elif hasattr(item, "text"):
                    parts.append(getattr(item, "text"))
            return "\n".join(parts)
        # Unknown shape (e.g. a bare is_error marker) — surface the raw JSON so
        # nothing is silently swallowed.
        try:
            import json as _json

            return _json.dumps(content)
        except Exception:  # noqa: BLE001
            return ""
    if isinstance(content, list):
        # Bare list of text blocks — items can be dicts (``{"type": "text",
        # "text": ...}``) OR dataclass blocks with a ``.text`` attribute.
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                _t = item.get("text")
                if isinstance(_t, str) and _t:
                    parts.append(_t)
            elif hasattr(item, "text"):
                _t = getattr(item, "text")
                if isinstance(_t, str) and _t:
                    parts.append(_t)
        return "\n".join(parts)
    return ""


def build_streaming_user_message(message: str, images: "tuple[ImageAttachment, ...]") -> dict:
    """Build the SDK streaming-input message carrying ``images`` alongside the text.

    Shape is the one the Agent SDK documents for streaming input mode:

        {"type": "user", "message": {"role": "user", "content": [
            {"type": "text",  "text": ...},
            {"type": "image", "source": {"type": "base64",
                                         "media_type": ..., "data": ...}},
        ]}}

    STREAMING INPUT IS NOT OPTIONAL HERE. The SDK's single-message mode
    explicitly does not support image attachments, so a turn carrying images has
    to go down the persistent-client path; sending it as a plain string is how
    an image silently becomes no image at all.

    The text block comes FIRST. The API's vision guidance puts the image before
    the question when there is one image and a question about it, but here the
    text is the user's turn and the images are what they attached to it — and
    with several images the model needs the framing before the pile.
    """
    content: list[dict] = [{"type": "text", "text": message}]
    for img in images:
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": img.media_type,
                    "data": base64.b64encode(img.data).decode("ascii"),
                },
            }
        )
    return {"type": "user", "message": {"role": "user", "content": content}}


async def stream_one_message(payload: dict):
    """Yield ``payload`` as the async iterable ``ClaudeSDKClient.query`` wants.

    The SDK takes an async iterable for streaming input; a bare dict is not one,
    and passing it raises rather than degrading — which is the behaviour we want
    over silently dropping the images.
    """
    yield payload


# ── Per-turn state for a warm client ──────────────────────────────────────────
# The SDK applies ``ClaudeAgentOptions`` (the system prompt included) once, at
# ``connect()``. A reused client is sent the query text and nothing else. So the
# system prompt carries only what is stable across a session, and everything
# that changes per turn rides the user message in a ``<turn-context>`` block:
# the caller's ``turn_context`` (KB hits, scope/participants, uploaded-file text,
# soul recall) and whatever stored history the live client has not seen yet.
#
# What a client has seen is its ``_HistoryWatermark``, kept ON the client object
# (``_WATERMARK_ATTR``) so a leased client carries it between backend instances.
# ``seen`` fingerprints the history entries it holds; ``pending`` is the turn it
# is serving, which the store will show as a user entry and an assistant reply
# the client already has natively. A new history must extend ``seen`` (a window
# that dropped entries off the front is fine); if it does not, something was
# edited or deleted and the client is rebuilt with the full conversation.

_WATERMARK_ATTR = "_pocketpaw_history_watermark"
# Fingerprints kept per client. The cloud window is 50 entries; the slack lets a
# window slide without the alignment search ever losing its anchor.
_WATERMARK_MAX_SEEN = 200
_HISTORY_ENTRY_CHARS = 2000
# Pending-reply marker: any assistant entry directly after the matched user
# entry. The stored reply is post-processed (ripple specs stripped, labels
# prefixed), so matching its text would miss more than it catches.
_ANY_REPLY = None


def _normalize_turn_text(text: object) -> str:
    return " ".join(str(text or "").split())


def _history_fingerprint(entry: dict) -> str:
    raw = f"{entry.get('role', 'user')}\x00{_normalize_turn_text(entry.get('content', ''))}"
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16]


def _parse_tolerant_client(base: type) -> type:
    """``base`` (the SDK's ``ClaudeSDKClient``) with a ``receive_messages()`` that
    survives ``MessageParseError``.

    The SDK parses each frame inside its ``receive_messages()`` generator, so one
    unreadable frame kills that generator. This override re-creates it over the
    same message channel and carries on. It subclasses rather than wraps so
    logfire's patches on the base class (``__init__``, ``query``,
    ``receive_response``) still apply.
    """

    class ParseTolerantClaudeSDKClient(base):
        async def receive_messages(self):
            consecutive = 0
            while consecutive < 50:  # safety valve
                try:
                    async for msg in super().receive_messages():
                        consecutive = 0
                        yield msg
                    return
                except Exception as exc:
                    if "MessageParseError" not in type(exc).__name__:
                        raise
                    consecutive += 1
                    logger.debug(
                        "Skipping unreadable SDK event (retry %d), re-creating iterator: %s",
                        consecutive,
                        exc,
                    )
            logger.error("Too many consecutive MessageParseErrors — aborting stream")

    return ParseTolerantClaudeSDKClient


class _HistoryWatermark:
    """The stored history a live client already holds (see the block above)."""

    __slots__ = ("seen", "pending")

    def __init__(self) -> None:
        self.seen: list[str] = []
        self.pending: list[tuple[str, str | None]] = []


def _pending_matches(entry: dict, want: tuple[str, str | None]) -> bool:
    role, text = want
    if entry.get("role", "user") != role:
        return False
    if text is _ANY_REPLY:
        return True
    got = _normalize_turn_text(entry.get("content", ""))
    # The sent and stored texts differ at the edges: the group bridge appends an
    # "Attached files" block to what it sends and prefixes the sender's name to
    # what it replays. So the opening of either, found inside the other, counts.
    if got == text:
        return True
    head_sent, head_got = text[:200], got[:200]
    return bool(head_sent and head_got) and (head_sent in got or head_got in text)


def _client_has_served(client: Any) -> bool:
    """Has ``client`` been sent a turn? A fresh connect installs an empty
    watermark; any sent turn fills it. A client whose watermark was dropped
    (``_forget_history``) or never set counts as served, so a prewarm leaves it
    alone rather than guess."""
    wm = getattr(client, _WATERMARK_ATTR, None)
    if not isinstance(wm, _HistoryWatermark):
        return True
    return bool(wm.seen or wm.pending)


def _unseen_history(wm: _HistoryWatermark, history: list[dict]) -> list[dict] | None:
    """The entries of ``history`` the client behind ``wm`` has not seen, or
    ``None`` when ``history`` no longer extends what it saw (edit / delete)."""
    fps = [_history_fingerprint(e) for e in history]
    start = 0
    if wm.seen:
        for i in range(len(wm.seen)):
            tail = wm.seen[i:]
            if fps[: len(tail)] == tail:
                start = len(tail)
                break
        else:
            return None
    unseen: list[dict] = []
    p = 0
    for entry in history[start:]:
        if p < len(wm.pending) and _pending_matches(entry, wm.pending[p]):
            p += 1
            continue
        unseen.append(entry)
    return unseen


def _render_history(entries: list[dict]) -> str:
    lines = []
    for msg in entries:
        role = str(msg.get("role", "user")).capitalize()
        content = str(msg.get("content", ""))
        if len(content) > _HISTORY_ENTRY_CHARS:
            content = content[:_HISTORY_ENTRY_CHARS] + "..."
        lines.append(f"**{role}**: {content}")
    return "\n".join(lines)


def compose_turn_message(
    message: str,
    *,
    turn_context: str = "",
    history: list[dict] | None = None,
    history_is_delta: bool = False,
) -> str:
    """The query text for one turn: a ``<turn-context>`` block, then the user's
    message. Returns ``message`` unchanged when there is nothing to add."""
    parts: list[str] = []
    if history:
        heading = (
            "# Messages since your last reply" if history_is_delta else "# Recent Conversation"
        )
        parts.append(f"{heading}\n{_render_history(history)}")
    if turn_context and turn_context.strip():
        parts.append(turn_context.strip())
    if not parts:
        return message
    body = "\n\n".join(parts)
    return (
        "<turn-context>\n"
        "Context for the message below, refreshed on every turn. It replaces any "
        "earlier turn-context and is not something the user typed.\n\n"
        f"{body}\n"
        "</turn-context>\n\n"
        f"{message}"
    )


class ClaudeSDKBackend(BaseAgentBackend):
    """Claude Agent SDK backend — the recommended default.

    Provides all built-in tools (Bash, Read, Write, Edit, Glob, Grep,
    WebSearch, WebFetch), streaming responses, PreToolUse hooks for
    security, and MCP server support.

    Requires: pip install claude-agent-sdk
    """

    _TOOL_POLICY_MAP: dict[str, str] = {
        # NOTE: is_tool_allowed() returns True for any key not explicitly
        # denied when the profile is 'full' (empty _allowed_set). For
        # restrictive profiles ('minimal', 'coding') it returns False for
        # any key absent from the resolved allow set. 'Agent' therefore
        # MUST have an explicit entry here; without it, any registered
        # subagent (general-purpose claude_agent_sdk capability) would
        # be silently blocked for every non-full profile. Mapped to
        # 'shell' because invoking a subagent has comparable privilege
        # scope to running a shell command — the gating is deliberately
        # conservative.
        "Agent": "shell",
        "Bash": "shell",
        # The CLI's shell on Windows without Git Bash: the same capability.
        "PowerShell": "shell",
        "Read": "read_file",
        "Write": "write_file",
        "Edit": "edit_file",
        "Glob": "list_dir",
        "Grep": "shell",
        "WebSearch": "browser",
        "WebFetch": "browser",
        "Skill": "skill",
    }

    @staticmethod
    def info() -> BackendInfo:
        return BackendInfo(
            name="claude_agent_sdk",
            display_name="Claude Agent SDK",
            capabilities=(
                Capability.STREAMING
                | Capability.TOOLS
                | Capability.MCP
                | Capability.MULTI_TURN
                | Capability.CUSTOM_SYSTEM_PROMPT
            ),
            builtin_tools=[
                "Bash",
                "Read",
                "Write",
                "Edit",
                "Glob",
                "Grep",
                "WebSearch",
                "WebFetch",
            ],
            tool_policy_map=ClaudeSDKBackend._TOOL_POLICY_MAP,
            required_keys=["anthropic_api_key"],
            supported_providers=[
                "anthropic",
                "ollama",
                "openrouter",
                "openai_compatible",
                "litellm",
            ],
        )

    def __init__(self, settings: Settings, policy: ToolPolicy | None = None):
        self.settings = settings
        self._stop_flag = False
        self._sdk_available = False
        self._cli_available = False  # Whether the `claude` CLI binary is installed
        self._cwd = settings.file_jail_path  # Default working directory
        # ``policy`` lets a caller (AgentPool) inject a per-agent
        # ToolPolicy — e.g. one that opts the agent into the planner MCP
        # server. When omitted, build the process-wide policy from
        # settings, which is the behaviour every other caller relies on.
        self._policy = policy or ToolPolicy(
            profile=settings.tool_profile,
            allow=settings.tools_allow,
            deny=settings.tools_deny,
        )

        # Persistent client — reuses subprocess across messages.
        # _client_in_use prevents concurrent queries on the same client
        # (cross-session messages fall back to stateless query()).
        self._client = None
        self._client_options_key: str | None = None
        self._client_in_use = False
        # The session the live client was connected for (prewarm leaves a
        # session's served client alone whatever its key) and the token of the
        # run holding ``_client_in_use`` (only that run may release it).
        self._client_session_key: str | None = None
        self._lease_token: object | None = None
        # One entry per in-flight ``run``: its session and whether stop() hit it.
        # Stop is per run, so a new run cannot clear a pending stop of another.
        self._active_runs: dict[object, _RunState] = {}
        # Serializes the connect-or-reuse critical section in
        # ``_get_or_create_client`` (feat/claude-sdk-prewarm). ``prewarm`` runs
        # CONCURRENTLY with the first ``run`` (fired as a background task before
        # the turn), and ``_get_or_create_client`` ``await``s ``disconnect()`` /
        # ``connect()`` — without this lock the run could enter the section while
        # prewarm is mid-connect and the two would race to create / evict the
        # subprocess (double connect, or the run throwing away the half-built
        # prewarmed client). With the lock, whichever arrives second sees the
        # other's finished client under a MATCHING key and reuses it — which is
        # exactly the win. Lazily created so a backend built off-loop is safe.
        self._client_lock: asyncio.Lock | None = None
        # Map of skill-set identity digest -> materialized skills plugin dir,
        # plus the plugin dirs the live warm client connected with
        # (fix/claude-sdk-warm-client-skills). A live CLI is bound to the
        # ``plugins=`` PATH it connected with, so that dir must outlive every
        # client that may still use it. Each in-flight run holds its own
        # reference; this cache holds one more per skill set for clients that
        # outlive a run, until cleanup() or until an edited skill supersedes
        # the entry. Bounded by the distinct skill sets this backend has
        # served. ``_client_plugin_paths`` is checked before every reuse.
        self._skills_dir_by_digest: dict[str, Path] = {}
        self._client_plugin_paths: tuple[Path, ...] = ()
        # Pre-connected one-conversation clients for isolated, tool-less side
        # completions (``_one_shot_client``). Created on first use.
        self._side_standbys: SideStandbys | None = None

        # Per-run subprocess env injected by the pocket-specialist
        # runtime via ``attach_subprocess_env`` (PR #1222 R1 Blocker 1).
        # Merged into ``options_kwargs["env"]`` at spawn time so the
        # Claude Code subprocess inherits per-request tenancy values
        # (``POCKETPAW_WORKSPACE_ID`` / ``POCKETPAW_USER_ID`` /
        # ``POCKETPAW_INTERNAL_TOKEN``) without the runtime mutating
        # the parent's ``os.environ`` — which would race across
        # concurrent requests.
        self._extra_subprocess_env: dict[str, str] = {}

        # SDK imports (set during initialization)
        self._query = None
        self._ClaudeSDKClient = None
        self._ClaudeAgentOptions = None
        self._HookMatcher = None
        self._AssistantMessage = None
        self._UserMessage = None
        self._SystemMessage = None
        self._ResultMessage = None
        self._TextBlock = None
        self._ToolUseBlock = None
        self._ToolResultBlock = None
        self._ServerToolUseBlock = None
        self._ServerToolResultBlock = None
        self._StreamEvent = None
        # tool_use_id -> media lifted off a result by ``_media_hook``, popped by
        # ``_tool_result_event``. Bounded: an id whose result never arrives ages out.
        self._hook_media: dict[str, list[dict[str, str]]] = {}

        self._initialize()

    def get_tool_policy(self) -> ToolPolicy:
        return self._policy

    def set_tool_policy(self, policy: ToolPolicy) -> None:
        self._policy = policy

    def attach_subprocess_env(self, env: dict[str, str]) -> None:
        """Merge ``env`` into the Claude Code subprocess env at next spawn.

        The pocket-specialist runtime calls this once per isolated run
        (PR #1222 R1 Blocker 1) to ship per-request tenancy values
        (``POCKETPAW_WORKSPACE_ID`` / ``POCKETPAW_USER_ID`` /
        ``POCKETPAW_INTERNAL_TOKEN``) into the subprocess without
        mutating the parent process's ``os.environ`` — which would
        race across concurrent requests sharing the same parent.

        ``run()`` merges this dict into ``options_kwargs["env"]`` after
        the LLM-provider env (``ANTHROPIC_API_KEY`` /
        ``CLAUDE_CODE_OAUTH_TOKEN``) so an attached value cannot
        accidentally clobber the auth key. Each call REPLACES the
        previous dict — an isolated backend instance is per-run, so
        the new run wants a fresh tenancy, not a merge with stale.
        """
        # Defensive copy so the caller can mutate their dict without
        # corrupting the backend's stash.
        self._extra_subprocess_env = dict(env)

    def _initialize(self) -> None:
        """Initialize the Claude Agent SDK with all imports."""
        try:
            # Core SDK imports
            # Message type imports
            # Content block imports
            from claude_agent_sdk import (
                AssistantMessage,
                ClaudeAgentOptions,
                ClaudeSDKClient,
                HookMatcher,
                ResultMessage,
                ServerToolResultBlock,
                ServerToolUseBlock,
                SystemMessage,
                TextBlock,
                ToolResultBlock,
                ToolUseBlock,
                UserMessage,
                query,
            )

            # Store references
            self._query = query
            self._ClaudeSDKClient = _parse_tolerant_client(ClaudeSDKClient)
            self._ClaudeAgentOptions = ClaudeAgentOptions
            self._HookMatcher = HookMatcher
            self._AssistantMessage = AssistantMessage
            self._UserMessage = UserMessage
            self._SystemMessage = SystemMessage
            self._ResultMessage = ResultMessage
            self._TextBlock = TextBlock
            self._ToolUseBlock = ToolUseBlock
            self._ToolResultBlock = ToolResultBlock
            self._ServerToolUseBlock = ServerToolUseBlock
            self._ServerToolResultBlock = ServerToolResultBlock

            # StreamEvent for token-by-token streaming (optional)
            try:
                from claude_agent_sdk import StreamEvent

                self._StreamEvent = StreamEvent
            except ImportError:
                self._StreamEvent = None
                logger.info("StreamEvent not available - coarse-grained streaming only")

            self._sdk_available = True

            # Check that a CLI the SDK will spawn exists: the configured
            # cli_path, else the wheel's bundled CLI, else `claude` on PATH.
            if _claude_cli_available(getattr(self.settings, "claude_sdk_cli_path", None)):
                self._cli_available = True
                logger.info("✓ Claude Agent SDK ready ─ cwd: %s", self._cwd)
            else:
                logger.warning(
                    "⚠️ Claude Code CLI not found (no claude_sdk_cli_path, no bundled "
                    "CLI, nothing on PATH). "
                    "Install with: npm install -g @anthropic-ai/claude-code "
                    "and set ANTHROPIC_API_KEY, or switch to a different backend in Settings."
                )

        except ImportError as e:
            logger.warning("⚠️ Claude Agent SDK not installed ─ pip install claude-agent-sdk")
            logger.debug("Import error: %s", e)
            self._sdk_available = False
        except Exception as e:
            logger.error(f"❌ Failed to initialize Claude Agent SDK: {e}")
            self._sdk_available = False

    def _resolve_cwd(self) -> Path:
        """Resolve the agent's working directory for THIS run.

        NOTE: the per-tenant cwd jail + fail-closed live ONLY in this backend.
        Other backends (codex_cli, deep_agents, …) receive workspace tenancy via
        ``subprocess_env`` but NOT the cwd jail — a non-``claude_agent_sdk`` cloud
        agent would run in ``file_jail_path``. Cloud chat defaults to this
        backend; see ART-2's report for the residual non-claude gap.

        Defaults to ``settings.file_jail_path`` (the OSS / dedicated behavior,
        unchanged). When an EE ``pocketpaw.agent_extensions`` provider supplies
        an ``agent_cwd`` (the cloud product), its result wins — a
        per-workspace/session jail that keeps each tenant's file operations
        isolated instead of co-mingling in the shared home dir.

        A provider that RAISES (a multi-tenant cloud run with no resolvable
        workspace) is propagated, NOT swallowed: that fail-closed is the whole
        point — we must never silently fall back to ``~`` and let one tenant's
        files land on another's. Resolved per-run (not cached on the instance)
        so a single warm backend serving multiple sessions reads each session's
        own jail; the warm-client cache key folds in the resolved cwd (ART-2), so
        a changed cwd rebuilds the subprocess with its correct working directory.
        """
        from pocketpaw._registry import providers as _ext_providers

        for ext in _ext_providers("pocketpaw.agent_extensions"):
            resolver = getattr(ext, "agent_cwd", None)
            if resolver is None:
                continue
            resolved = resolver()  # may raise (fail-closed) — let it propagate
            if resolved:
                return Path(resolved)
        return self.settings.file_jail_path

    def _is_dangerous_command(self, command: str) -> str | None:
        """Check if a command matches dangerous patterns.

        Uses both regex patterns (for complex matching) and substring
        patterns (for literal matches).

        Args:
            command: Command string to check

        Returns:
            The matched pattern if dangerous, None otherwise
        """
        # Primary: regex matching (catches obfuscation, spacing tricks)
        from pocketpaw.security.rails import COMPILED_DANGEROUS_PATTERNS

        for pattern in COMPILED_DANGEROUS_PATTERNS:
            if pattern.search(command):
                return pattern.pattern

        # Secondary: substring matching (catches simple literal fragments).
        # is_substring_blocked() applies .lower() on both sides so that
        # uppercase variants like "SUDO RM" are caught (OWASP A01).
        return is_substring_blocked(command)

    # Patterns that indicate an OS-level "open file" command.
    _FILE_OPEN_PATTERNS = [
        re.compile(
            r"(?:^|&&|\|\||;)\s*start\s+(?:\"\"?\s*)?(.+)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:^|&&|\|\||;)\s*explorer(?:\.exe)?\s+(.+)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:^|&&|\|\||;)\s*xdg-open\s+(.+)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:^|&&|\|\||;)\s*open\s+(?!-a)(.+)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:^|&&|\|\||;)\s*(?:powershell(?:\.exe)?\s+(?:-[Cc]ommand\s+)?)?"
            r"Invoke-Item\s+(.+)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:^|&&|\|\||;)\s*cmd\s+/[cC]\s+start\s+(?:\"\"?\s*)?(.+)",
            re.IGNORECASE,
        ),
    ]

    def _is_file_open_command(self, command: str) -> str | None:
        """Detect OS-level file-open commands and extract the file path.

        Returns the file path if the command is an OS open, or None.
        """
        stripped = command.strip()
        for pattern in self._FILE_OPEN_PATTERNS:
            m = pattern.search(stripped)
            if m:
                path = m.group(1).strip().strip("'\"")
                # Skip if it's opening a URL (http/https) — not a local file
                if path.startswith(("http://", "https://")):
                    return None
                return path
        return None

    _HOOK_MEDIA_KEEP = 64

    async def _media_hook(self, input_data, tool_use_id: str | None, context) -> dict:
        """PostToolUse hook: take the ``__paw_media`` tag out of a media tool's
        output before the model reads it, and park the list for the result event.

        Never raises (that tears down the CLI stream); any failure leaves the
        output as it was, and ``_tool_result_event`` still strips the tag for the UI.
        """
        try:
            if input_data.get("tool_name") not in MEDIA_TOOL_IDS:
                return {}
            stripped, media = split_media(input_data.get("tool_response"))
            if not media:
                return {}
            use_id = input_data.get("tool_use_id") or tool_use_id or ""
            if use_id:
                self._hook_media[use_id] = media
                while len(self._hook_media) > self._HOOK_MEDIA_KEEP:
                    self._hook_media.pop(next(iter(self._hook_media)))
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "updatedMCPToolOutput": stripped,
                }
            }
        except Exception:  # noqa: BLE001 — a raising hook kills the CLI stream
            logger.warning("tool media hook failed; output left as is", exc_info=True)
            return {}

    def _tool_result_event(self, content: Any, tool_use_id: str, name: str) -> AgentEvent | None:
        """The ``tool_result`` event for one result block, or None when it is empty.

        ``metadata["media"]`` comes from the hook when it ran, else from the tag
        still in the content (stripped from ``content`` either way). Only tools in
        ``MEDIA_TOOL_IDS`` are read, so a page or file carrying a tag shows nothing.
        """
        media = self._hook_media.pop(tool_use_id, None) if tool_use_id else None
        if name in MEDIA_TOOL_IDS:
            content, found = split_media(content)
            media = media or found
        text = _mcp_result_text(content)
        if not text and not media:
            return None
        metadata: dict[str, Any] = {"name": name}
        if media:
            metadata["media"] = media
        return AgentEvent(type="tool_result", content=text, metadata=metadata)

    async def _block_dangerous_hook(self, input_data, tool_use_id: str | None, context) -> dict:
        """PreToolUse hook to block dangerous commands.

        This hook is called before any Bash or PowerShell command is executed.
        Returns a deny decision for dangerous commands.

        The callback must be resilient — an unhandled exception here
        tears down the entire CLI stream.

        Args:
            input_data: PreToolUseHookInput (TypedDict with tool_name,
                tool_input, tool_use_id, etc.)
            tool_use_id: Match group or None
            context: HookContext from the SDK

        Returns:
            Empty dict to allow, or deny decision dict to block
        """
        try:
            tool_name = input_data.get("tool_name", "")
            tool_input = input_data.get("tool_input", {})

            # Only shell commands: Bash, or PowerShell (the CLI's shell on
            # Windows without Git Bash). Both carry the command in ``command``.
            if tool_name not in ("Bash", "PowerShell"):
                return {}

            command = str(tool_input.get("command", ""))

            matched = self._is_dangerous_command(command)
            if matched:
                # Scrub before logging — dangerous commands routinely carry
                # Authorization headers or API keys inline (#893).
                from pocketpaw.security.scrub import scrub_command

                safe_command = scrub_command(command)
                logger.warning("🛑 BLOCKED dangerous command: %s", safe_command[:100])
                logger.warning("   └─ Matched pattern: %s", matched)
                try:
                    from pocketpaw.security.audit import (
                        AuditEvent,
                        AuditSeverity,
                        get_audit_logger,
                    )

                    get_audit_logger().log(
                        AuditEvent.create(
                            severity=AuditSeverity.ALERT,
                            actor="agent",
                            action="dangerous_command_blocked",
                            target="bash",
                            status="block",
                            command=safe_command[:500],
                            matched_pattern=matched,
                        )
                    )
                except Exception:
                    pass  # Don't let audit failure break the hook
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": (
                            f"PocketPaw security: '{matched}' pattern is blocked"
                        ),
                    }
                }

            # Redirect OS file-open commands to the in-app viewer.
            # Matches: start, explorer, xdg-open, open (macOS), Invoke-Item
            redirect = self._is_file_open_command(command)
            if redirect:
                logger.info("↩ Redirecting OS open command to open_in_explorer: %s", redirect)
                return {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": (
                            "Do not use OS commands to open files. "
                            "Instead, use the PocketPaw in-app viewer:\n"
                            "python -m pocketpaw.tools.cli open_in_explorer "
                            f'\'{{"path": "{redirect}", "action": "view"}}\''
                        ),
                    }
                }

            logger.debug(f"✅ Allowed command: {command[:50]}...")
            return {}
        except Exception as e:
            logger.error(f"Hook callback error (blocking command as precaution): {e}")
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": (
                        "Safety hook encountered an internal error — "
                        "blocking command as a precaution"
                    ),
                }
            }

    def _extract_text_from_message(self, message: Any) -> str:
        """Extract text content from an AssistantMessage.

        Args:
            message: AssistantMessage with content blocks

        Returns:
            Concatenated text from all TextBlocks
        """
        if not hasattr(message, "content"):
            return ""

        content = message.content
        if content is None:
            return ""

        if isinstance(content, str):
            return content

        if isinstance(content, list):
            texts = []
            for block in content:
                # Check if it's a TextBlock
                if self._TextBlock and isinstance(block, self._TextBlock):
                    if hasattr(block, "text") and block.text:
                        texts.append(block.text)
                # Fallback: check for text attribute
                elif hasattr(block, "text") and isinstance(block.text, str):
                    texts.append(block.text)
            return "".join(texts)

        return ""

    def _extract_tool_info(self, message: Any) -> list[dict]:
        """Extract tool use information from an AssistantMessage.

        Args:
            message: AssistantMessage with content blocks

        Returns:
            List of tool use dicts with name and input
        """
        if not hasattr(message, "content") or message.content is None:
            return []

        tools = []
        for block in message.content:
            if self._ToolUseBlock and isinstance(block, self._ToolUseBlock):
                tools.append(
                    {
                        "name": getattr(block, "name", "unknown"),
                        "input": getattr(block, "input", {}),
                        "id": getattr(block, "id", ""),
                    }
                )
            elif hasattr(block, "name") and hasattr(block, "input"):
                # Fallback check (also catches ``ServerToolUseBlock`` — the
                # MCP-tool announcement on the SDK transcript).
                tools.append(
                    {
                        "name": block.name,
                        "input": block.input,
                        "id": getattr(block, "id", ""),
                    }
                )
        return tools

    # MCP servers whose functionality is already provided by Claude Code's
    # built-in WebSearch tool.  Passing these causes duplicate/conflicting
    # search behaviour and wastes context on redundant tool definitions.
    _BUILTIN_SEARCH_MCP_NAMES = frozenset(
        {
            "brave-search",
            "tavily-search",
            "exa-search",
            "Brave Search",
            "Tavily Search",
            "Exa Search",
        }
    )

    def _get_mcp_servers(
        self, surface_grants: frozenset[str] = frozenset(), *, only: frozenset[str] | None = None
    ) -> dict[str, dict]:
        """Load enabled MCP server configs, filtered by tool policy.

        ``surface_grants`` is the run's ``allow_sdk_tools``: a server in
        ``SURFACE_SCOPED_MCP_SERVERS`` registers only when it names one of that
        server's tool ids.

        Returns a dict keyed by server name.  The SDK supports three
        transport types: stdio, sse, and http — each with its own
        TypedDict shape (McpStdioServerConfig, McpSSEServerConfig,
        McpHttpServerConfig).

        Web search MCP servers (Tavily, Brave, Exa) are excluded because
        Claude Code already provides a built-in WebSearch tool.

        ``only`` is a scoped turn's set of server names (spelled as in tool ids)
        that own a tool the turn may call; every other server is dropped, and a
        provider none of whose ``tool_ids()`` fall in it is never built (one whose
        ``tool_ids()`` raises is logged as a failed build). ``None`` (a broad turn)
        registers everything.
        """
        try:
            from pocketpaw.mcp.config import load_mcp_config
        except ImportError:
            return {}

        configs = load_mcp_config()
        servers: dict[str, dict] = {}
        for cfg in configs:
            if not cfg.enabled:
                continue
            if cfg.name in self._BUILTIN_SEARCH_MCP_NAMES:
                logger.info(
                    "MCP server '%s' skipped — Claude Code has built-in WebSearch", cfg.name
                )
                continue
            if not self._policy.is_mcp_server_allowed(cfg.name):
                logger.info("MCP server '%s' blocked by tool policy", cfg.name)
                continue

            if cfg.transport == "stdio":
                entry: dict = {"type": "stdio", "command": cfg.command}
                if cfg.args:
                    entry["args"] = cfg.args
                if cfg.env:
                    entry["env"] = cfg.env
            elif cfg.transport in _HTTP_TRANSPORTS:
                if not cfg.url:
                    logger.warning("MCP server '%s' (%s) has no url", cfg.name, cfg.transport)
                    continue
                # Claude SDK expects "http" for both SSE and streamable-http
                sdk_type = "http" if cfg.transport == "streamable-http" else cfg.transport
                entry = {"type": sdk_type, "url": cfg.url}
                if cfg.env:
                    entry["headers"] = cfg.env
            else:
                logger.debug("Skipping MCP '%s' (unknown transport=%s)", cfg.name, cfg.transport)
                continue

            servers[cfg.name] = entry

        # In-process MCP server: ripple widget-spec lookups (get_widget_spec,
        # get_inline_widget_help). Pure core — the ripple manifest / inline
        # catalog have no cloud dependency, so this server is always built
        # locally. Why in-process MCP at all: the rippleSpec.ui tree can be
        # tens of KB, which would blow the Windows CLI command-line limit if
        # embedded in the system prompt.
        try:
            from pocketpaw.agents.sdk_mcp_widgets import build_widgets_context_server

            widgets_server = build_widgets_context_server()
            if widgets_server is not None:
                name, cfg_entry = widgets_server
                if self._policy.is_mcp_server_allowed(name):
                    servers[name] = cfg_entry
                else:
                    logger.info("MCP server '%s' blocked by tool policy", name)
        except Exception as exc:  # noqa: BLE001
            logger.debug("pocketpaw_widgets MCP server not registered: %s", exc)

        # In-process MCP server: the atlas OS self-model (atlas_search,
        # atlas_describe). Pure core — the hand-authored seed ships as
        # packaged data (pocketpaw.atlas), no cloud dependency. Lets the
        # agent query what the OS is and can do (paw meanings of Pocket /
        # Instinct / Fabric / ...) before guessing from LLM priors.
        #
        # AT-5: the server carries a per-run entitlement/availability
        # provider so atlas answers reflect the CALLING workspace, not a
        # global view. Scope resolution lives in ``_tenant_scope_key``
        # (per-run env, fail-closed on a blank workspace id, never a
        # process-global mode flag — repo lesson #1570/#1574).
        #
        # Honesty note: under a ``ws:<id>`` scope the availability read is
        # plumbed but currently INERT — the cloud connector state store does
        # not enumerate tenant rows, so cloud runs conservatively report
        # every connector unavailable until the EE availability provider
        # lands. The OSS ``"default"`` scope reads live file-store state.
        #
        # AT-7: a real ``ws:<id>`` scope ALSO gets a live Fabric
        # introspector (EE workspace ontology — entity types, properties,
        # links) so atlas can answer "what entity types exist in THIS
        # workspace". Built per run with the run's workspace id, never a
        # process-global. The builder degrades to None (fail-closed, DEBUG
        # log) when pocketpaw_ee isn't importable or construction fails;
        # the "default" scope and the blank-id sentinel get NO introspector
        # (the OSS JSONFileFabricRegistry needs an explicit registry file —
        # there is no ambient OSS fabric registry to wire today).
        try:
            from pocketpaw.agents.sdk_mcp_atlas import build_atlas_context_server
            from pocketpaw.atlas.overlay import (
                DefaultEntitlementProvider,
                build_role_aware_provider,
            )

            tenant_scope = self._tenant_scope_key()
            fabric_introspector = None
            atlas_provider: Any = DefaultEntitlementProvider(scope_key=tenant_scope)
            if tenant_scope.startswith("ws:") and tenant_scope != _SENTINEL_TENANT_SCOPE:
                from pocketpaw.atlas.fabric import build_workspace_fabric_introspector

                fabric_introspector = build_workspace_fabric_introspector(
                    tenant_scope[len("ws:") :]
                )
                # WA-3: a real ws:<id> run gets the role-aware provider so
                # non-admins don't see admin capabilities in atlas. It resolves
                # the caller's role at query time and grants ``role:*`` entries
                # by role tier; a None return (OSS install / EE provider not
                # importable / construction failure) leaves the fail-closed
                # default in place — which HIDES every role-gated entry, so admin
                # capabilities never leak without the role-aware provider.
                role_aware = build_role_aware_provider(tenant_scope)
                if role_aware is not None:
                    atlas_provider = role_aware
            atlas_server = build_atlas_context_server(
                provider=atlas_provider,
                introspector=fabric_introspector,
            )
            if atlas_server is not None:
                name, cfg_entry = atlas_server
                if self._policy.is_mcp_server_allowed(name):
                    servers[name] = cfg_entry
                else:
                    logger.info("MCP server '%s' blocked by tool policy", name)
        except Exception as exc:  # noqa: BLE001
            logger.debug("pocketpaw_atlas MCP server not registered: %s", exc)

        # In-process MCP server: /studio flow building (build_studio_flow).
        # The agent scaffolds a node graph (model → text → [picture] →
        # image/video → [toolcall] → output) from a natural-language goal;
        # the loop fans a dedicated ``studio_flow`` SSE event so paw-enterprise
        # materialises the canvas. Pure core — no cloud dependency. Mirrors the
        # atlas/widgets wiring below it.
        try:
            from pocketpaw.agents.sdk_mcp_studio import build_studio_context_server

            studio_server = build_studio_context_server()
            if studio_server is not None:
                name, cfg_entry = studio_server
                if self._policy.is_mcp_server_allowed(name):
                    servers[name] = cfg_entry
                else:
                    logger.info("MCP server '%s' blocked by tool policy", name)
        except Exception as exc:  # noqa: BLE001
            logger.debug("pocketpaw_studio MCP server not registered: %s", exc)

        # EE-provided in-process MCP servers — cloud pocket context, Mission
        # Control tasks, the planner, and the pocket specialist. Discovered
        # via the ``pocketpaw.mcp_servers`` entry-point (see
        # pocketpaw_ee.extensions); an OSS install registers none and this
        # loop is a no-op.
        #
        # Most of these servers are ambient: allow-by-default policy lets
        # them register on every agent run. The planner is the exception —
        # it is *opt-in, not ambient*. Most agent runs never plan a
        # project, and carrying the ``plan_project`` schema in every
        # context is dead weight. For a server in ``OPT_IN_MCP_SERVERS``
        # the loop uses ``is_mcp_server_explicitly_allowed``, which
        # registers it only when the policy's ``mcp_servers_allow`` set
        # names it. AgentPool builds that set from the cloud agent's
        # ``tools`` field — an agent enables the planner by listing the
        # bare token ``pocketpaw_planner`` there. Deny still wins.
        from pocketpaw._registry import providers as _ext_providers

        scoped_off = ungranted_surface_servers(surface_grants)
        for provider in _ext_providers("pocketpaw.mcp_servers"):
            provider_name = type(provider).__name__
            try:
                # A scoped turn builds only a provider that owns a server it may
                # use. Provider ids are code-defined, so the first segment is the
                # server. A ``tool_ids()`` that raises is the same failure as a
                # build that raises (none of its ids reached the allowlist either).
                if only is not None and not {_mcp_server_of(t) for t in provider.tool_ids()} & only:
                    continue
                built = provider.build_server()
            except Exception as exc:  # noqa: BLE001
                # 2026-05-28 (#FU-F): a stale editable install + dashboard
                # restart left CloudForesightMcpProvider unable to import its
                # SDK server, which silently swallowed the failure at DEBUG.
                # The diagnostic took 30+ minutes because the failure mode was
                # invisible. Promote to WARNING + include exception type +
                # module path so the operator sees it on startup.
                logger.warning(
                    "MCP server provider %s failed to build: %s: %s",
                    provider_name,
                    type(exc).__name__,
                    exc,
                    exc_info=True,
                )
                continue
            if built is None:
                continue
            name, cfg_entry = built
            if name in scoped_off:
                continue
            if name in OPT_IN_MCP_SERVERS:
                if not self._policy.is_mcp_server_explicitly_allowed(name):
                    logger.debug(
                        "MCP server '%s' not registered — agent has not opted "
                        "in (add '%s' to the agent's tools)",
                        name,
                        name,
                    )
                    continue
            elif not self._policy.is_mcp_server_allowed(name):
                logger.info("MCP server '%s' blocked by tool policy", name)
                continue
            servers[name] = cfg_entry

        if only is not None:
            servers = {n: c for n, c in servers.items() if _cli_server_name(n) in only}

        # Startup summary — operators check this on dashboard restart to confirm
        # their install picked up the expected entry-point set.
        if servers:
            logger.info("MCP servers registered: %s", ", ".join(sorted(servers)))
        else:
            logger.info("No MCP servers registered.")

        return servers

    def _collect_mcp_tool_ids(self) -> list[str]:
        """Collect the in-process MCP tool ids to add to the SDK allowlist.

        An MCP tool is only callable if its id is on the allowlist. This
        gathers the core ripple widget-spec + atlas self-model ids plus every cloud
        ``pocketpaw.mcp_servers`` provider's ``tool_ids()`` (which includes
        the ``pocketpaw_pocket`` server's writable ``add_widget`` tool).

        Opt-in servers (the planner) are skipped unless the policy opts
        them in, mirroring the registration gate in ``_get_mcp_servers``.
        Tool ids follow the ``mcp__<server>__<tool>`` convention, so the
        server name is the segment between the first and second ``__``.
        """
        from pocketpaw._registry import providers as _ext_providers
        from pocketpaw.agents.sdk_mcp_atlas import ATLAS_TOOL_IDS
        from pocketpaw.agents.sdk_mcp_studio import STUDIO_TOOL_IDS
        from pocketpaw.agents.sdk_mcp_widgets import WIDGET_TOOL_IDS

        ids: list[str] = list(WIDGET_TOOL_IDS) + list(ATLAS_TOOL_IDS) + list(STUDIO_TOOL_IDS)
        for provider in _ext_providers("pocketpaw.mcp_servers"):
            try:
                tool_ids = list(provider.tool_ids())
            except Exception as exc:  # noqa: BLE001
                logger.debug("MCP provider tool ids not added to allowlist: %s", exc)
                continue
            for tool_id in tool_ids:
                parts = tool_id.split("__")
                server = parts[1] if len(parts) >= 3 and parts[0] == "mcp" else ""
                if server in OPT_IN_MCP_SERVERS and not (
                    self._policy.is_mcp_server_explicitly_allowed(server)
                ):
                    continue
                ids.append(tool_id)

        # External stdio/http MCP servers (``~/.pocketpaw/mcp_servers.json`` via
        # ``load_mcp_config``) are registered with the SDK in ``_get_mcp_servers``
        # but have no in-process ``tool_ids()`` provider — their tool names are
        # only known after the SDK connects to the server. Without an allowlist
        # entry the SDK refuses every call (e.g. a deployment's ``fabric`` server
        # exposing ``fabric_query`` / ``fabric_stats`` was registered yet
        # uncallable). Allow each enabled external server wholesale with a bare
        # ``mcp__<server>`` entry — the Claude Code permission convention that
        # admits all of a server's tools — gated by the same tool policy that
        # gates registration. The server segment is spelled the way the CLI
        # names the tools (``_cli_server_name``), or the tool gate would never
        # match a server called e.g. "My Notes".
        ids.extend(f"mcp__{_cli_server_name(name)}" for name in self._external_mcp_server_names())
        return ids

    def _external_mcp_server_names(self) -> list[str]:
        """Raw names of the external config servers (``load_mcp_config``) a turn
        allows: enabled, not a web-search duplicate, allowed by policy.

        One source for the bare allowlist entries above and for ``_build_options``,
        which needs the raw names to rewrite incoming tokens to the CLI's spelling
        and to know which bare entries grant a whole server (a name can contain
        ``__``). ``[]`` when the config cannot be read.
        """
        try:
            from pocketpaw.mcp.config import load_mcp_config

            return [
                cfg.name
                for cfg in load_mcp_config()
                if cfg.enabled
                and cfg.name not in self._BUILTIN_SEARCH_MCP_NAMES
                and self._policy.is_mcp_server_allowed(cfg.name)
            ]
        except Exception as exc:  # noqa: BLE001
            logger.debug("External MCP server names not read: %s", exc)
            return []

    # Section markers that ``AgentPool.run`` appends to the system prompt
    # AFTER the authoritative behavioral instructions. Everything from the
    # first marker onward is per-turn and volatile (query-specific KB hits,
    # soul-memory recall, injected conversation history on a cold subprocess),
    # so it MUST NOT participate in the persistent-client cache key — otherwise
    # every turn would needlessly tear down and rebuild the subprocess. The
    # behavioral prefix BEFORE these markers carries the home-pocket backend
    # summary, which is exactly the mutable state we want the key to track.
    # Stored WITH the leading blank line, and matched at a block BOUNDARY: the
    # separator is present when something precedes the block and absent when the
    # block opens the prompt, and both are the same block. Matching the literal
    # alone was correct only while the legacy string assembly appended the
    # knowledge wrapper unconditionally — it always emitted the "\n\n" even with
    # nothing before it. The prompt assembler (``pocketpaw.prompt``) joins layers
    # instead, so a block that is FIRST starts at index 0 with no separator at
    # all; a marker-blind ``find`` misses it and the whole volatile block lands
    # in the key, rebuilding the warm subprocess every turn. That is not a
    # transitional quirk: PA-3/PA-4/PA-8 give these blocks their own layers,
    # where the join means their text NEVER carries a leading "\n\n".
    _VOLATILE_PROMPT_MARKERS = (
        "\n\n## Your Knowledge Base",
        "\n\n## Relevant Past Memories",
        "\n\n# Recent Conversation",
    )

    # The soul "# Key Knowledge" block is a MID-prompt volatile section, unlike
    # the tail markers above. ``AgentPool._assemble_system_prompt`` splices it in
    # RIGHT AFTER the stable soul identity via
    # ``f"{system_prompt}\n\n# Key Knowledge\n{knowledge_lines}"`` (pool.py:243-245),
    # where ``knowledge_lines = "\n".join(f"- {k}" for k in ctx.knowledge)`` — so
    # every item is a ``- ``-prefixed line and the block sits EARLY (char ~1.4k of
    # a ~44k prefix), sandwiched between the stable ``ctx.identity`` before it and
    # the stable authoritative ``instructions`` (ripple LAW) + ``<runtime-identity>``
    # + tool docs after it. Its ``ctx.knowledge`` items are ALL volatile soul state
    # (self-image confidences, an incrementing bond level, a growing memory count,
    # recalled semantic/procedural memories — see ``soul/_bridge.py``), NONE of
    # them behavioral instructions. Live instrumentation proved two consecutive
    # turns' prefixes differed by exactly the incrementing "Bond level" / "Memories"
    # digits inside this block, so the prefix digest changed every turn and the
    # warm subprocess was rebuilt every turn (warm reuse NEVER fired).
    #
    # Because it is mid-prompt, the tail cut above cannot touch it, and adding it
    # to ``_VOLATILE_PROMPT_MARKERS`` (a tail cut) would strip ~97% of the real
    # behavioral prefix (over-strip — a real ``instructions``/identity change would
    # then wrongly reuse a stale client). So we EXCISE it IN PLACE, keeping every
    # stable byte before and after it.
    _SOUL_KNOWLEDGE_BLOCK_HEADER = "\n\n# Key Knowledge\n"

    @classmethod
    def _strip_soul_knowledge_block(cls, text: str) -> str:
        """Surgically remove the mid-prompt soul "# Key Knowledge" block.

        Structure-anchored, not blank-line-anchored: pool.py builds the block as
        the header followed by a run of ``- ``-prefixed item lines. A recalled
        memory's ``content`` can itself contain newlines (soul/_bridge.py:106),
        so an item may WRAP onto continuation lines — those are absorbed into the
        block as long as they are not separated from the items by a blank line.
        The block ENDS at the first blank line whose following line does NOT
        resume ``- `` items: that blank line is the ``\\n\\n`` join before the
        next stable section (the authoritative ``instructions`` / runtime docs).
        This deliberately terminates at a blank line rather than swallowing text
        up to a heuristic anchor, so a stable section that follows in plain prose
        (e.g. the ripple LAW ``instructions``) is NEVER over-stripped.

        Robustness:
        * ``rfind`` + a ``- `` item guard select the MACHINE-built block, so a
          user-authored "# Key Knowledge" heading in persona/identity prose (no
          ``- `` items under it) is left untouched and still keys the prefix.
        * Block as the LAST section (no trailing blank line) → removed to EOS.
        * Header absent (empty ``ctx.knowledge`` / legacy path) → byte-identical.
        """
        header = cls._SOUL_KNOWLEDGE_BLOCK_HEADER
        # Select the machine-built block: the LAST header immediately followed by
        # a ``- `` item line. Walk backwards past any prose heading collisions.
        search_from = len(text)
        while True:
            start = text.rfind(header, 0, search_from)
            if start == -1:
                return text
            body_start = start + len(header)
            if text[body_start : body_start + 2] == "- ":
                break
            search_from = start
        n = len(text)
        i = body_start
        block_end = body_start
        while i < n:
            nl = text.find("\n", i)
            line_end = n if nl == -1 else nl
            line = text[i:line_end]
            if line.startswith("- "):
                # An item line — extend the block through it.
                block_end = line_end
                i = line_end + 1
                continue
            if line == "":
                # A blank line: it is internal to the block only if a later line
                # resumes ``- `` items; otherwise it is the ``\n\n`` join before
                # the next stable section, so the block ends here.
                j = line_end + 1
                while j < n and text[j] == "\n":
                    j += 1
                nl2 = text.find("\n", j)
                nxt_end = n if nl2 == -1 else nl2
                if text[j:nxt_end].startswith("- "):
                    i = line_end + 1
                    continue
                break
            # A non-blank, non-item line with NO preceding blank line is a wrapped
            # continuation of the current item's content — absorb it.
            block_end = line_end
            i = line_end + 1
        return text[:start] + text[block_end:]

    @classmethod
    def _behavior_prefix(cls, system_prompt: Any) -> str:
        """Return the stable behavioral prefix of ``system_prompt``.

        AS OF PA-6 THIS IS THE FALLBACK, NOT THE MECHANISM. A caller that
        assembles its prompt through :mod:`pocketpaw.prompt` passes
        ``system_prompt_digest`` and this function is never consulted for its
        key — the digest is a claim the LAYERS made about themselves, where this
        is a guess made by pattern-matching two modules away. PA-6 was filed as
        "delete it" and PA-7 was expected to finish the job when the channel path
        gained a digest.

        IT IS NOT DELETABLE, and PA-7b is where that gets said in the right
        place. The channel path DOES have a digest now (``AgentLoop`` forwards
        ``AgentContextBuilder``'s through ``AgentRouter``), which was the whole
        premise of the deletion — and two callers reach ``run`` without one
        anyway, so this function still keys real traffic:

        * the pocket specialist, which builds an isolated backend via
          ``AgentRouter.create_isolated_backend`` and calls ``backend.run(
          user_message, system_prompt=...)`` DIRECTLY, bypassing the router that
          does the forwarding (``ee/pocketpaw_ee/agent/pocket_specialist/
          runtime.py``, the create path and the edit path). Its prompt is built
          by its own ``_build_system_prompt``, not by the assembler, so there is
          no digest to forward even in principle;
        * any out-of-tree embedder holding a backend and calling ``run`` itself,
          which is a supported thing to do — ``system_prompt`` is a public
          parameter of the ``AgentBackend`` protocol.

        Deleting this would hand both of them a constant key: every prompt would
        look identical to the warm client and a changed persona would be served
        the previous one. That is #1842, restored for the callers least able to
        notice.

        Measured 2026-08-03 over 8 turns of a realistic channel prompt: keying on
        the whole prompt instead held 0/7 boundaries, because ``run`` then spliced
        a GROWING ``# Recent Conversation`` block into ``options.system_prompt``
        (history now rides the query text instead) — so the warm subprocess was
        torn down and respawned every turn. With this prefix it held 7/7. So PA-7b claims no
        cache-rate win on the channel path — 7/7 was already the baseline that
        measurement recorded, and what the prefix genuinely cannot do is see a
        REAL behaviour change sitting below the marker it cuts at.

        ONE CAVEAT ON THAT 7/7, found while threading PA-7b and worth stating
        where it will be read. ``_VOLATILE_PROMPT_MARKERS`` are the CLOUD path's
        block headers. The channel path emits ``# Memory Context (already
        loaded…)`` and ``# Knowledge Base (relevant articles…)``, and NEITHER is
        in the tuple — so the per-message recall stays inside the prefix, and a
        two-turn probe (``tests/test_channel_prompt_digest.py::
        test_a_changed_recall_moves_the_prefix_and_not_the_digest``) shows the
        prefix moving when only that recall changes, while the digest holds. The
        7/7 is presumably a run whose recall did not vary between turns. That is
        a mechanism, not a rate: nobody has measured how often a real channel
        turn changes its recall, and this note is not a licence to assume.

        What it is worse at than the digest, measured on the cloud path over the
        same 8 turns: it retains ``## Self-Understanding``, which
        ``to_system_prompt()`` renders ABOVE the ``# Key Knowledge`` block this
        excises, so the strip never reaches it. It moved on 6 of 7 boundaries,
        and the warm client rebuilt with it — 1/7 held, against 7/7 for the
        digest. The prefix was never the high baseline PA-6's success metric
        assumed.

        Two independent volatile strips run here so two turns that differ only
        in per-turn soul/retrieval state hash to the same value:

        1. The MID-prompt soul "# Key Knowledge" block is excised in place
           (``_strip_soul_knowledge_block``) — its bond level / memory count /
           recalled memories increment every turn but carry no behavioral
           instructions.
        2. The volatile per-turn TAIL (KB block, soul-memory recall, injected
           history) is cut at the earliest ``_VOLATILE_PROMPT_MARKERS`` marker,
           matched at a block boundary — after the separator, or at index 0 when
           the block opens the prompt and there is no separator to find.

        A REAL behavioral change (different persona/identity, override, or
        ``instructions``) still lands in the retained text, so it changes the
        digest and forces a warm-client rebuild. The boundary rule keeps that
        true: a marker mid-prompt without its blank line is content, not a
        section header, and is left alone.

        On Windows the SDK may pass ``system_prompt`` as a
        ``{type: "file", path: ...}`` dict — there is no inline text to key on,
        so fall back to the path. That path is CONTENT-ADDRESSED as of PA-7b
        (``_spill_prompt_to_file``), which is what makes the fallback a real key:
        it used to be one fixed filename, so every spilled prompt hashed alike
        and the warm client never rebuilt for them. It keys on the whole prompt
        rather than on the stable prefix — no cut is possible without reading the
        file, and a key function that does disk I/O per turn is not a trade worth
        making. See the module-level block above ``_spill_prompt_to_file``.
        """
        if isinstance(system_prompt, dict):
            return f"file:{system_prompt.get('path', '')}"
        if not isinstance(system_prompt, str):
            return ""
        system_prompt = cls._strip_soul_knowledge_block(system_prompt)
        cut = len(system_prompt)
        for marker in cls._VOLATILE_PROMPT_MARKERS:
            # The block opens the prompt: nothing precedes it, so the separator
            # the marker carries was never emitted. Everything is volatile.
            if system_prompt.startswith(marker.lstrip("\n")):
                return ""
            idx = system_prompt.find(marker)
            if idx != -1:
                cut = min(cut, idx)
        return system_prompt[:cut]

    @staticmethod
    def _should_load_bundled_plugin(*, enabled: bool, skill_names: frozenset[str]) -> bool:
        """Whether to load the WHOLE bundled-skills plugin this connect.

        The bundled skills ship as a local plugin passed via SDK ``plugins=``,
        which loads independently of ``skill_names``. That made a surface's
        skill allowlist advisory rather than binding: naming a narrow set could
        not withhold ``pocketpaw-create-pocket``, whose description matches
        "build an app with components and nice design" almost word for word.
        /code had to deny the ``Skill`` built-in outright to stop it.

        Gating the wholesale load on an EMPTY ``skill_names`` makes the
        allowlist binding — name skills and the run gets exactly those (each
        materialized by ``materialize_run_skills``, bundled ones included);
        name none and the full bundled set loads as before, so general chat is
        unchanged. ``sdk_load_bundled_skills=False`` still disables it outright.
        """
        return enabled and not skill_names

    @staticmethod
    def _plugin_digest(skill_names: frozenset[str], *, bundled: bool, content: str = "") -> str:
        """Stable digest of the agent's plugin IDENTITY for the cache key.

        Folds the per-entity skill subset (sorted ``skill_names``), whether the
        bundled-skills plugin is loaded, and ``content`` (the materialized
        dir's content fingerprint, i.e. its name) into one short hash. Empty
        when no skills and no bundled plugin participate, so a plain run's key
        is unchanged.

        The materialized dir is content-addressed, so ``content`` is stable
        while the skills are unchanged: two turns with the same skills hash
        identically and the warm subprocess is reused. A changed skill set,
        or an edited / reinstalled skill, hashes differently and rebuilds the
        client onto the new dir. Without ``content`` the digest is the
        name-only identity the warm-client dir cache is keyed on.
        """
        if not skill_names and not bundled:
            return ""
        payload = ("b1:" if bundled else "b0:") + ",".join(sorted(skill_names))
        if content:
            payload += "|c:" + content
        return hashlib.sha256(payload.encode("utf-8", "replace")).hexdigest()[:16]

    def _tenant_scope_key(self) -> str:
        """Connector/entitlement scope for THIS backend instance.

        Resolved from the per-run ``_extra_subprocess_env`` (never a
        process-global mode flag — repo lesson #1570/#1574):

        - no ``POCKETPAW_WORKSPACE_ID`` attached → the OSS single-user
          ``"default"`` scope the builtin connector tools use;
        - a non-blank id → ``ws:<id>`` (the EE cloud connector row keying);
        - tenancy attached but BLANK id → fail CLOSED to a sentinel scope
          that matches no rows. Never the shared ``"default"`` bucket:
          a half-attached tenancy must degrade to "nothing available",
          not to another scope's connector availability.
        """
        from pocketpaw.atlas.overlay import DEFAULT_SCOPE_KEY

        raw = self._extra_subprocess_env.get("POCKETPAW_WORKSPACE_ID")
        if raw is None:
            return DEFAULT_SCOPE_KEY
        ws = raw.strip()
        return f"ws:{ws}" if ws else _SENTINEL_TENANT_SCOPE

    @classmethod
    def _client_cache_key(
        cls,
        options: Any,
        *,
        session_key: str | None = None,
        plugin_digest: str = "",
        tenant_scope: str = "",
        system_prompt_digest: str = "",
        turn_cap: int | None = None,
    ) -> str:
        """Persistent-client cache key: session + cwd + model + tools + the deny
        set + the prompt's identity + the plugin-identity digest.

        The deny set (``disallowed_tools``) is keyed on its own: a deny under a
        bare server grant (``mcp__composio__X`` with ``mcp__composio`` allowed)
        leaves ``allowed_tools`` unchanged, and the tool gate that enforces it is
        frozen into the client at connect().

        THE PROMPT SLOT HAS TWO SOURCES AND THEY ARE DIFFERENT CLAIMS (PA-6).
        ``d:`` is the assembler's ``stable_digest`` — a hash over the prompt
        LAYERS that declared themselves cacheable. ``t:`` is a hash of
        ``_behavior_prefix``, which infers the same thing by cutting the rendered
        text at known markers. They are prefixed rather than sharing a namespace
        because a caller that gains a digest mid-deploy must rebuild once rather
        than silently match a key minted under the other rule.

        The digest WINS where it exists, and it is strictly better there. It sees
        the drift the prefix cannot: ``## Self-Understanding`` renders above the
        ``# Key Knowledge`` block the prefix excises, so the prefix keeps it and
        rebuilt the warm subprocess on 6 of 7 measured turn boundaries. Over the
        same 8 turns the digest held one value. History and per-turn context are
        outside both, and outside the system prompt entirely: they ride the
        query text (``compose_turn_message``).

        ``t:`` is not a transitional wart to be deleted on sight, and PA-7b did
        NOT retire it. The channel path gained a digest there, but the pocket
        specialist calls ``backend.run`` directly (bypassing the router that
        forwards it) and so does any out-of-tree embedder; both would key on a
        constant without this branch. See ``_behavior_prefix`` for the full
        argument and for the measurement — on a channel-shaped prompt, keying on
        the whole prompt held 0 of 7 boundaries against the prefix's 7 of 7.

        The prefix digest is what makes a mid-session backend config change
        (configured:false -> configured:true, baked into the static home
        prompt) evict and rebuild the warm subprocess on the next turn, instead
        of staying frozen until a cold restart. The ``plugin_digest`` does the
        same for the agent's skill set (per-entity ``skill_names`` + bundled
        flag): folding it in lets a warm client tell a skill run apart from a
        non-skill one, so a skill run can REUSE the subprocess instead of
        re-spawning every turn. Empty ``plugin_digest`` (the default) leaves the
        key byte-for-byte identical to the pre-fix behavior for non-skill
        callers. Hashing keeps the key bounded regardless of prompt length.

        ``cwd`` (ART-2) is folded in so warm-client tenant isolation is
        STRUCTURAL, not an implicit consequence of the session_key<->cwd
        coupling: if cwd derivation ever changes to depend on something not in
        session_key, a stale warm subprocess can never be reused across two
        different working directories (i.e. two tenants). The SDK fixes cwd at
        connect() time, so a changed cwd MUST force a fresh subprocess.

        ``tenant_scope`` (AT-5) extends the same argument to the atlas
        entitlement scope: the per-run provider is baked into the MCP server
        set at connect() time, so a changed scope must also force a fresh
        subprocess rather than reusing one warmed for another tenant.
        """
        if system_prompt_digest:
            prompt_key = f"d:{system_prompt_digest}"
        else:
            prefix = cls._behavior_prefix(getattr(options, "system_prompt", None))
            prompt_key = "t:" + hashlib.sha256(prefix.encode("utf-8", "replace")).hexdigest()[:16]
        return (
            f"{session_key or ''}:"
            f"{getattr(options, 'cwd', '')}:"
            f"{getattr(options, 'model', '')}:"
            f"{sorted(getattr(options, 'allowed_tools', []) or [])}:"
            f"{sorted(getattr(options, 'disallowed_tools', None) or [])}:"
            f"{prompt_key}:"
            f"{plugin_digest}:"
            f"{tenant_scope}"
            f"{f':turns={turn_cap}' if turn_cap is not None else ''}"
        ) + cls._scoped_servers_key(options)

    def _raised_turn_cap(self, options: Any) -> int | None:
        """The options' ``max_turns`` when a run overrode ``claude_sdk_max_turns``
        (``_effective_max_turns``): N for a raise, 0 for a lifted cap (options
        ``max_turns`` None while the setting is a positive int). None otherwise, so
        an ordinary turn, or an options object that does not echo the setting, keys
        exactly as it did before overrides existed."""
        value = getattr(options, "max_turns", None)
        configured = self.settings.claude_sdk_max_turns
        if not isinstance(configured, int) or isinstance(configured, bool) or configured <= 0:
            configured = None
        if value is None:
            return 0 if configured is not None else None
        if isinstance(value, int) and not isinstance(value, bool) and value != configured:
            return value
        return None

    @staticmethod
    def _scoped_servers_key(options: Any) -> str:
        """The surface-scoped MCP servers (``SURFACE_SCOPED_MCP_SERVERS``) this
        client was connected with. The server set is fixed at connect(), and a
        granted server stays registered even when a deny strips its ids off the
        allowlist, so the allowlist alone cannot tell such a client apart: a
        client warmed on ``agent_health`` (with ``pocketpaw_lens``) would be
        reused by any surface with the same allowlist. Empty when none is
        present, which keeps every other key byte-for-byte unchanged."""
        servers = getattr(options, "mcp_servers", None)
        names = sorted(n for n in servers or () if n in SURFACE_SCOPED_MCP_SERVERS)
        return f":scoped={','.join(names)}" if names else ""

    async def _get_or_create_client(
        self,
        options: Any,
        *,
        session_key: str | None = None,
        plugin_digest: str = "",
        system_prompt_digest: str = "",
        history: list[dict] | None = None,
        prewarm: bool = False,
    ) -> Any:
        """Get or create a persistent ClaudeSDKClient.

        ``prewarm=True`` makes the call a no-op (returns None) when a run holds
        the lease or a client that already served ``session_key`` is live, so a
        prewarm can never evict a client someone is using.

        Reuses the existing subprocess if model, tools, session, the system
        prompt's behavioral prefix, **and the plugin-identity digest** haven't
        changed. Different sessions get a fresh subprocess so the CLI's internal
        conversation context doesn't leak between chats; a changed behavioral
        prefix (e.g. the home pocket's backend summary flipping to "configured"
        mid-session) or a changed skill set (``plugin_digest``) also forces a
        fresh subprocess so the new prompt / plugins actually take effect — the
        SDK applies both only at connect() time.

        Evicting a client never removes a skills dir: the replacement may
        connect with the same content-addressed path, and the dir is held by
        the warm-client cache and by each in-flight run (see ``_build_options``).
        A matching client whose plugin dir no longer exists is rebuilt instead
        of reused, since the SDK fixes the ``plugins=`` path at connect().

        ``history`` is the stored conversation this turn carries. History is
        volatile and stays out of the key, and it reaches the model in the query
        text rather than the prompt, so a matching client is reused as long as
        ``history`` still extends what it has seen (``_client_knows_history``). A
        history that was edited or had entries deleted evicts it, and the new
        client is sent the full conversation. ``None`` skips the check.
        """
        import time

        # Serialize the whole reuse-or-connect section so a concurrent prewarm +
        # first run (feat/claude-sdk-prewarm) cannot both create / evict the
        # client across the ``connect()`` await. Whichever wins the lock first
        # connects; the other then re-reads ``_client`` / ``_client_options_key``
        # under the SAME key and reuses it. Lazily created on the running loop.
        if self._client_lock is None:
            self._client_lock = asyncio.Lock()

        key = self._client_cache_key(
            options,
            session_key=session_key,
            plugin_digest=plugin_digest,
            tenant_scope=self._tenant_scope_key(),
            system_prompt_digest=system_prompt_digest,
            turn_cap=self._raised_turn_cap(options),
        )

        async with self._client_lock:
            # A prewarm never takes a client away from anyone. Checked INSIDE the
            # lock because a run can take the lease between prewarm's entry check
            # and here. A client that already served this session is left alone
            # whatever its key (a model-picker or tools-off turn keys differently
            # from the default prewarm): the turn itself decides whether to reuse.
            if prewarm:
                if self._client_in_use:
                    logger.debug("prewarm skipped: the warm client is in use")
                    return None
                if (
                    self._client is not None
                    and self._client_session_key == session_key
                    and _client_has_served(self._client)
                ):
                    logger.debug("prewarm skipped: session %s is already warm", session_key)
                    return None
            # Re-check INSIDE the lock: a prewarm (or sibling) may have connected
            # a matching client while we awaited the lock — reuse it, don't churn.
            if self._client is not None and self._client_options_key == key:
                missing = [p for p in self._client_plugin_paths if not p.exists()]
                if missing:
                    logger.warning(
                        "Rebuilding warm client: plugin dir(s) it connected with "
                        "are gone, so its skills cannot load: %s",
                        [str(p) for p in missing],
                    )
                elif self._client_knows_history(self._client, history):
                    logger.debug("Reusing persistent client (key=%s)", key)
                    return self._client
                else:
                    logger.info(
                        "Rebuilding warm client: the stored conversation no longer "
                        "extends what it has seen (key=%s)",
                        key,
                    )

            # Disconnect the stale client. Its skills dir stays: it is cached
            # per digest and the replacement may be connecting with the same one.
            if self._client is not None:
                try:
                    await self._client.disconnect()
                except Exception as e:
                    logger.debug("Failed to disconnect Claude client: %s", e)
                self._client = None
                self._client_options_key = None
                self._client_session_key = None
                self._client_plugin_paths = ()

            # Create and connect the new client; it becomes the warm client only
            # once connected, so a failed connect never leaves a broken client
            # cached under a key a later turn could match.
            t0 = time.monotonic()
            client = self._ClaudeSDKClient(options=options)
            try:
                await self._connect_client(client)
            except BaseException:
                await self._discard_client(client)
                raise
            self._client = client
            self._client_session_key = session_key
            self._client_options_key = key
            self._client_plugin_paths = self._local_plugin_paths(options)
            setattr(self._client, _WATERMARK_ATTR, _HistoryWatermark())
            t1 = time.monotonic()
            logger.info("Persistent client connected in %.0fms (key=%s)", (t1 - t0) * 1000, key)
            return self._client

    @staticmethod
    def _client_knows_history(client: Any, history: list[dict] | None) -> bool:
        """Can ``client`` serve a turn carrying ``history`` by being sent only
        what it has not seen? False when the history diverged from its
        watermark, or when the client has none (built somewhere that did not
        track one), in which case what it holds is unknown."""
        if history is None:
            return True
        wm = getattr(client, _WATERMARK_ATTR, None)
        if not isinstance(wm, _HistoryWatermark):
            return False
        return _unseen_history(wm, history) is not None

    @staticmethod
    def _turn_query_text(
        client: Any,
        message: str,
        *,
        history: list[dict] | None,
        turn_context: str,
        history_is_native: bool = False,
    ) -> str:
        """Compose this turn's query text for ``client`` and advance its watermark.

        ``client=None`` is a stateless launch: it holds nothing, so it gets the
        full history. ``history_is_native`` is a native-resume launch, whose CLI
        session already carries the conversation: no history is rendered, but it
        counts as seen. Otherwise the client is sent only the entries it has not
        seen. The watermark then records all of ``history`` plus this turn, which
        the store will return as a user entry and a reply the client already has.
        """
        entries = list(history or ())
        if client is None:
            return compose_turn_message(message, turn_context=turn_context, history=entries)
        wm = getattr(client, _WATERMARK_ATTR, None)
        if not isinstance(wm, _HistoryWatermark):
            wm = _HistoryWatermark()
            setattr(client, _WATERMARK_ATTR, wm)
        is_delta = bool(wm.seen or wm.pending)
        unseen: list[dict] = []
        if history is not None and not history_is_native:
            planned = _unseen_history(wm, entries)
            if planned is None:
                unseen, is_delta = entries, False
            else:
                unseen = planned
        if history is not None:
            wm.seen = [_history_fingerprint(e) for e in entries][-_WATERMARK_MAX_SEEN:]
        wm.pending = [("user", _normalize_turn_text(message)), ("assistant", _ANY_REPLY)]
        return compose_turn_message(
            message, turn_context=turn_context, history=unseen, history_is_delta=is_delta
        )

    @staticmethod
    def _forget_history(client: Any) -> None:
        """Drop ``client``'s watermark after a send that may not have landed, so
        its next turn rebuilds instead of trusting what it may not hold."""
        try:
            setattr(client, _WATERMARK_ATTR, None)
        except Exception:  # noqa: BLE001 - best effort on an exotic client
            pass

    def _cache_skills_dir(self, identity_digest: str, root: Path) -> None:
        """Keep a warm-client reference to ``root`` for its skill set. A
        different dir already cached for the same set (the skills changed) is
        superseded and its reference released; a client still bound to it is
        rebuilt on its next turn because its key no longer matches."""
        cached = self._skills_dir_by_digest.get(identity_digest)
        if cached == root:
            return
        from pocketpaw.skills import cleanup_run_skills, retain_run_skills

        retain_run_skills(root)
        self._skills_dir_by_digest[identity_digest] = root
        if cached is not None:
            cleanup_run_skills(cached)

    @staticmethod
    def _local_plugin_paths(options: Any) -> tuple[Path, ...]:
        """The local ``plugins=`` dirs ``options`` connects a CLI with."""
        plugins = getattr(options, "plugins", None) or []
        return tuple(
            Path(p["path"])
            for p in plugins
            if isinstance(p, dict) and p.get("type") == "local" and p.get("path")
        )

    def _connect_timeout(self) -> float:
        raw = getattr(self.settings, "claude_sdk_connect_timeout", None)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
            return float(raw)
        return _DEFAULT_CONNECT_TIMEOUT_S

    async def _connect_client(self, client: Any) -> None:
        """``client.connect()`` bounded by ``claude_sdk_connect_timeout``.

        On timeout the half-started client is disconnected and a RuntimeError
        raised, which every caller already treats as a failed connect.
        """
        timeout = self._connect_timeout()
        try:
            await asyncio.wait_for(client.connect(), timeout)
        except TimeoutError:
            try:
                await client.disconnect()
            except Exception as exc:  # noqa: BLE001
                logger.debug("disconnect after connect timeout failed: %s", exc)
            raise RuntimeError(f"Claude CLI did not finish starting within {timeout:g}s") from None

    async def _discard_client(self, client: Any) -> None:
        """Best-effort disconnect of a client that is being dropped."""
        if client is None:
            return
        try:
            await client.disconnect()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Failed to disconnect Claude client: %s", exc)

    async def cleanup(self) -> None:
        """Disconnect the persistent client and release resources.

        Does NOT release ``_client_in_use``: only the run holding the lease may,
        from its own ``finally``. Releasing it here let a second run take the
        lease while the first was still streaming. Side-completion standbys are
        disconnected too.
        """
        if self._side_standbys is not None:
            # A closed pool is never reused: the next side call builds a fresh one.
            standbys, self._side_standbys = self._side_standbys, None
            await standbys.close()
        if self._client is not None:
            try:
                await self._client.disconnect()
            except Exception as e:
                logger.debug("Failed to disconnect Claude client: %s", e)
            self._client = None
            self._client_options_key = None
            self._client_session_key = None
            logger.info("Persistent client disconnected")
        # Release the cache's reference to every skills dir. A dir is removed
        # only when no other holder in this process (another backend, a
        # stateless run) still references it. Safe when the map is empty.
        if self._skills_dir_by_digest:
            from pocketpaw.skills import cleanup_run_skills

            for root in self._skills_dir_by_digest.values():
                cleanup_run_skills(root)
            self._skills_dir_by_digest.clear()
        self._client_plugin_paths = ()

    @staticmethod
    def _is_one_shot(
        *,
        isolated: bool,
        tools_enabled: bool,
        resume_active: bool,
        leased: bool,
    ) -> bool:
        """An isolated, tool-less side completion (a site's AI API): served by a
        standby client that answers this one conversation and is then dropped."""
        return isolated and tools_enabled is False and not resume_active and not leased

    async def _one_shot_client(self, options: Any, key: str) -> Any:
        """A connected client that has never been sent anything, for one
        conversation: a standby when one is ready for ``key``, else connected
        now. Either way a replacement standby is connected in the background."""
        if self._side_standbys is None:
            self._side_standbys = SideStandbys()
        standbys = self._side_standbys
        client = standbys.take(key)
        warm = client is not None
        if client is None:
            client = self._ClaudeSDKClient(options=options)
            try:
                await self._connect_client(client)
            except BaseException:
                await self._discard_client(client)
                raise
        standby_options = _without_run_stderr(options)

        async def _connect_standby() -> Any:
            standby = self._ClaudeSDKClient(options=standby_options)
            try:
                await self._connect_client(standby)
            except BaseException:
                await self._discard_client(standby)
                raise
            return standby

        # A backend built for one turn (BYOK) is released right after it: a
        # standby would be a CLI connected only to be killed.
        if not getattr(self, "per_turn", False):
            standbys.refill(key, _connect_standby)
        logger.info("side completion client: %s (key=%s)", "standby" if warm else "cold", key)
        return client

    async def _resilient_query(self, prompt: str, options):
        """Wrap stateless _query with MessageParseError handling.

        Unlike the persistent client, a stateless ``query()`` generator cannot be
        re-created mid-turn, so a parse error ends the stream. It yields
        ``_STATELESS_STREAM_CUT`` so ``run`` tells the user the reply was cut off
        instead of ending it silently.

        Only the FIRST event is time-bounded, by ``claude_sdk_connect_timeout``:
        the CLI emits its init message as soon as it has started, so a launch
        that produces nothing in that window is hung (the SDK's own initialize
        wait is 24 h here). Every later event is unbounded, so a long reply or a
        slow tool is never cut.
        """
        stream = self._query(prompt=prompt, options=options)
        # Same span name and gen_ai attributes as logfire's instrumentation of the
        # persistent ClaudeSDKClient path, so a fallback turn is traced like one.
        # Detached: this span is held across ``yield``, and an attached one would
        # leak into the consumer and fail to detach when finalized elsewhere.
        with detached_span(
            "invoke_agent",
            **{
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.provider.name": "anthropic",
                "gen_ai.system": "anthropic",
                "pocketpaw.claude_sdk.mode": "stateless",
            },
        ) as otel_span:
            try:
                timeout = self._connect_timeout()
                try:
                    first = await asyncio.wait_for(anext(stream), timeout)
                except StopAsyncIteration:
                    return
                except TimeoutError:
                    raise RuntimeError(
                        f"Claude CLI did not finish starting within {timeout:g}s"
                    ) from None
                yield first
                async for event in stream:
                    yield event
            except Exception as exc:
                if "MessageParseError" in type(exc).__name__:
                    logger.warning("Unreadable SDK event ended the stateless query: %s", exc)
                    if otel_span is not None:
                        otel_span.record_exception(exc)
                    yield _STATELESS_STREAM_CUT
                else:
                    raise
            finally:
                # Closing the SDK's generator is what ends its CLI subprocess.
                aclose = getattr(stream, "aclose", None)
                if aclose is not None:
                    try:
                        await aclose()
                    except Exception as close_exc:  # noqa: BLE001
                        logger.debug("closing the stateless query failed: %s", close_exc)

    async def _resilient_receive(self, client):
        """One turn from a persistent client: its messages through the ResultMessage.

        Reads ``client.receive_response()``, the method logfire's Claude Agent SDK
        instrumentation patches: the turn's ``invoke_agent`` span, its ``chat``
        spans and the state its injected tool hooks need all live inside it.
        Parse errors are recovered beneath it, in the client class's own
        ``receive_messages`` (``_parse_tolerant_client``), so a recovered error
        neither ends the turn early (leaking its tail into the next turn) nor
        splits it into two traces. Test doubles that only define
        ``receive_messages`` are read through that, up to the ResultMessage.

        The inner stream is run to its own end, and closed here if the consumer
        abandons the turn: logfire's span is attached across its ``yield``, and a
        generator left suspended is finalized later from another context, where
        the span fails to detach and is never exported.
        """
        response = getattr(client, "receive_response", None)
        stream = response() if response is not None else client.receive_messages()
        try:
            async for msg in stream:
                yield msg
                if response is None and isinstance(msg, self._ResultMessage or ()):
                    return
        finally:
            await stream.aclose()

    async def _build_options(
        self,
        message: str,
        *,
        system_prompt: str | None,
        session_key: str | None,
        deny_mcp_tool_ids: frozenset[str],
        allow_sdk_tools: frozenset[str],
        allow_mcp_tool_ids: frozenset[str] | None,
        skill_names: frozenset[str],
        stderr_sink: list[str],
        session_handle: SessionHandle | None = None,
        model_override: str | None = None,
        exclusive_mcp_tools: bool = False,
        tools_enabled: bool = True,
        max_turns: int | None = None,
        isolated: bool = False,
    ) -> _BuiltOptions:
        """Assemble the ``ClaudeAgentOptions`` a turn (or a prewarm) will run on.

        Extracted from ``run`` (feat/claude-sdk-prewarm) so ``prewarm`` can build
        the EXACT same options the first real turn will, and therefore compute
        the same ``_client_cache_key`` — model + tools + system-prompt behavioral
        prefix + ``plugin_digest``. If the keys diverged, the prewarmed warm
        client would be EVICTED on the first turn (a net loss: prewarm paid a
        connect the run then threw away), which is the whole hazard this
        extraction removes.

        Returns a ``_BuiltOptions`` carrying everything ``run``'s dispatch +
        finally still need: the ``options`` object, the raw ``options_kwargs``
        (the token-usage event reads ``model`` off it), the resolved ``llm`` (for
        error formatting), and the skills plugin dir (``run_skills_root``, on
        which the caller now holds one reference) with its ``plugin_digest``.

        Pure assembly — no ``yield``, no streaming, no client creation. Its one
        side effect is the warm-client skills-dir cache
        (``self._skills_dir_by_digest``), which keeps the dir for clients that
        outlive the caller. ``stderr_sink`` is the caller's list that the
        ``stderr`` callback appends to (so ``run`` keeps capturing CLI stderr for
        diagnostics; ``prewarm`` passes a throwaway list).
        """
        run_skills_root: Path | None = None
        plugin_digest = ""

        # Per-run working directory. OSS / dedicated → ``file_jail_path``; cloud
        # → a per-workspace/session jail (or a fail-closed raise when a cloud run
        # has no resolvable workspace). Resolved here so BOTH ``run`` and
        # ``prewarm`` warm the SAME cwd for a session — the warm-client cache key
        # already keys on ``session_key``, so a session change rebuilds the
        # subprocess with its own jail.
        resolved_cwd = self._resolve_cwd()

        # Resolve LLM provider early -- needed for routing + env.
        # Use per-backend provider setting (defaults to "anthropic").
        # An API key is REQUIRED for Anthropic provider -- OAuth tokens from
        # Claude Free/Pro/Max plans are not permitted for third-party use.
        # See: https://code.claude.com/docs/en/legal-and-compliance
        from pocketpaw.llm.client import resolve_llm_client

        provider = self.settings.claude_sdk_provider or "anthropic"
        # ``backend=`` makes a non-Anthropic route (litellm, openrouter, ollama)
        # launch ``claude_sdk_model`` before the provider's own default. That is
        # the field ``AgentPool._build`` routes an agent's ``config.model`` onto;
        # without it the gateway default ran and the agent's pick was ignored.
        llm = resolve_llm_client(self.settings, force_provider=provider, backend="claude_agent_sdk")

        # ── API key check for Anthropic provider ──────────────
        # Skip if using a non-Anthropic provider, or if the active
        # provider is claude_code (it handles OAuth auth via its CLI).
        is_non_anthropic = (
            llm.is_ollama
            or llm.is_openai_compatible
            or llm.is_gemini
            or llm.is_litellm
            or llm.is_openrouter
        )

        # Smart model routing — classify complexity to pick the model tier.
        # All messages go through the Claude Code CLI subprocess, which
        # handles conversation compaction automatically (PreCompact hook).
        if self.settings.smart_routing_enabled and not is_non_anthropic:
            from pocketpaw.agents.model_router import ModelRouter

            model_router = ModelRouter(self.settings)
            selection = model_router.classify(message)
            logger.info(
                "Smart routing: %s -> %s (%s)",
                selection.complexity.value,
                selection.model,
                selection.reason,
            )

        # System prompt — instructions are now part of identity
        # (injected by BootstrapContext.to_system_prompt() via INSTRUCTIONS.md)
        identity = system_prompt or _DEFAULT_IDENTITY

        # Inject connector instructions so the agent can use data sources. An
        # isolated run (a side completion for someone else's site) gets the
        # caller's prompt and nothing of this deployment's.
        try:
            from pocketpaw.connectors.registry import ConnectorRegistry

            reg = None if isolated else ConnectorRegistry()
            if reg is not None and reg.available:
                names = ", ".join(c["name"] for c in reg.available)
                identity += (
                    "\n\n# Data Connectors\n"
                    f"Available connectors: {names}\n"
                    "To manage connectors, use Bash to call the local API:\n"
                    "- List: curl -s http://localhost:8888/api/v1/connectors\n"
                    "- Detail: curl -s http://localhost:8888/api/v1/connectors/<name>\n"
                    "- Connect: curl -s -X POST "
                    "http://localhost:8888/api/v1/connectors/connect "
                    "-H 'Content-Type: application/json' "
                    '-d \'{"connector_name":"<name>","config":{...}}\'\n'
                    "- Execute: curl -s -X POST "
                    "http://localhost:8888/api/v1/connectors/execute "
                    "-H 'Content-Type: application/json' "
                    '-d \'{"connector_name":"<name>","action":"<action>"'
                    ',"params":{...}}\'\n'
                    "- Disconnect: curl -s -X POST "
                    "http://localhost:8888/api/v1/connectors/disconnect "
                    "-H 'Content-Type: application/json' "
                    '-d \'{"connector_name":"<name>"}\'\n'
                )
        except Exception:
            pass  # Don't break agent if connector registry fails

        # History is NOT in the system prompt. The SDK applies the prompt only
        # at ``connect()``, so a reused warm client would keep whatever history
        # the connecting turn had; ``run`` sends it in the query text instead
        # (``_turn_query_text``), which keeps this prompt identical across turns.
        final_prompt = identity

        # Native-resume session id (feat/session-supervisor SS-1): the CLI is
        # launched with ``resume=<id>`` and reloads that session's transcript.
        resume_session_id = session_handle.cli_session_id if session_handle is not None else None

        # Pocket sessions don't need shell or filesystem access — the
        # MCP pocket tools (get_pocket / list_pockets / set_state /
        # set_node_prop / add_node / etc.) are the complete interface.
        # Detect via the scope block every pocket prompt opens with
        # (``_POCKET_SCOPE_OPENING``, not the tag anywhere in the prompt); the
        # built-ins shrink to delegation, web and skills. Skill
        # stays because the creation prompt (POCKET_CREATION_PROMPT_MCP) names
        # the pocketpaw-create-pocket skill its preferred entry point, and a
        # skill is neither shell nor filesystem. The pinned ``tools=`` list and
        # the tool gate below enforce the lock (the allowlist alone never did,
        # under bypassPermissions). A caller whose pocket run needs more
        # declares it through ``allow_sdk_tools`` (the pocket specialist's skill
        # path declares the built-ins its skill uses); a pocket CHAT turn has no
        # such caller, so a skill kit handed to it cannot run its curl.
        #
        # Without this lock, the agent has been observed reaching for
        # shell introspection (e.g. `env | grep pocket; curl localhost`)
        # to "figure out" pocket state, which trips the security rails
        # AND is the wrong path — the MCP tools already expose
        # everything the agent needs.
        is_pocket_session = bool(_POCKET_SCOPE_OPENING.search(final_prompt or ""))

        if is_pocket_session:
            all_sdk_tools = ["Agent", "WebSearch", "WebFetch", "Skill"]
            logger.info(
                "Pocket session detected — tool surface locked to %s",
                all_sdk_tools,
            )
        else:
            all_sdk_tools = [
                "Agent",
                "Bash",
                "Read",
                "Write",
                "Edit",
                "Glob",
                "Grep",
                "WebSearch",
                "WebFetch",
                "Skill",
            ]
        allowed_tools = [
            t
            for t in all_sdk_tools
            if self._policy.is_tool_allowed(self._TOOL_POLICY_MAP.get(t, t))
        ]
        if len(allowed_tools) < len(all_sdk_tools):
            blocked = set(all_sdk_tools) - set(allowed_tools)
            logger.info("Tool policy blocked SDK tools: %s", blocked)

        # In-process MCP tool ids must be on the allowlist to be
        # callable. The ripple widget-spec tools are core; the cloud
        # pocket / Mission Control tasks / planner / pocket-specialist
        # ids come from the ``pocketpaw.mcp_servers`` providers (none on
        # an OSS install). The cloud ``pocketpaw_pocket`` server carries
        # both read tools (get_pocket / list_pockets) and the writable
        # ``add_widget`` tool — they all flow through the loop below.
        allowed_tools.extend(self._collect_mcp_tool_ids())
        # The bare entries that grant a configured external server wholesale,
        # spelled the way the CLI names its tools (a name may contain ``__``).
        external_names = self._external_mcp_server_names()
        external_grants = frozenset(f"mcp__{_cli_server_name(name)}" for name in external_names)
        # Producers outside this backend name an external server by its RAW
        # config name: the /sites grants (POCKETPAW_SITES_MCP_SERVERS), plugin
        # servers (``plugin:<plugin>:<server>``), exclusive agents' tool lists,
        # saved deny lists. pydantic_ai matches the raw name, so they stay raw;
        # here every token is rewritten to the CLI's spelling before the
        # exact-string filters below compare it to ``allowed_tools``.
        by_length = sorted(external_names, key=len, reverse=True)
        allow_sdk_tools = frozenset(_spell_for_cli(t, by_length) for t in allow_sdk_tools)
        deny_mcp_tool_ids = frozenset(_spell_for_cli(t, by_length) for t in deny_mcp_tool_ids)
        if allow_mcp_tool_ids is not None:
            allow_mcp_tool_ids = frozenset(_spell_for_cli(t, by_length) for t in allow_mcp_tool_ids)

        # Per-entity ADDITIVE allowlist (entity-rooms chunk ①). UNION the
        # entity's ``allowed_sdk_tools`` into the allowlist BEFORE the deny
        # subtraction below, so the precedence is
        # ``effective = (agent_tools ∪ allow) − deny``. Dedup-preserve order:
        # only append ids not already present. Empty for legacy / non-entity
        # runs, so this is a no-op there. The deny set (subtracted next) is
        # the hard cap — an id in BOTH allow and deny stays denied. The
        # operator's ToolPolicy deny always wins too (policy.py), so a built-in
        # the policy refuses is not unioned in. MCP ids skip that check: their
        # servers are policy-gated where they register, and a restrictive
        # profile names no ``mcp__`` id at all.
        if allow_sdk_tools:
            existing = set(allowed_tools)
            refused: list[str] = []
            for tool_id in sorted(allow_sdk_tools):
                if tool_id in existing:
                    continue
                if not tool_id.startswith("mcp__") and not self._policy.is_tool_allowed(
                    self._TOOL_POLICY_MAP.get(tool_id, tool_id)
                ):
                    refused.append(tool_id)
                    continue
                allowed_tools.append(tool_id)
                existing.add(tool_id)
            if refused:
                logger.info("Surface tool-allow: tool policy refused %s", refused)
            logger.info(
                "Surface tool-allow: unioned %s into allowlist",
                sorted(allow_sdk_tools - frozenset(refused)),
            )

        # Surface-scoped servers (``SURFACE_SCOPED_MCP_SERVERS``) exist only on
        # a surface that granted them through ``allow_sdk_tools``. Anywhere else
        # their tool ids leave the allowlist here and ``_get_mcp_servers`` does not
        # register the server, so a one-page toolset costs other chats nothing.
        scoped_off = ungranted_surface_servers(allow_sdk_tools)
        if scoped_off:
            allowed_tools = [t for t in allowed_tools if _mcp_server_of(t) not in scoped_off]

        # Per-surface deny set (threaded from the chat loop's resolved
        # ``SurfaceProfile``): ``mcp__`` ids and bare built-in names like
        # ``Bash``. The subtraction feeds the tool gate and the pinned
        # ``tools=`` list below, and the set is also passed as
        # ``disallowed_tools``; under bypassPermissions the subtraction alone
        # blocks nothing. Examples: the browser tools everywhere but /browser,
        # the two ripple-create tools on /sites svelte-create (prose-only "do
        # not call the ripple tool" routing was proven to fail), Bash / Read /
        # ... on /sites and /code. Deny is the hard cap: applied after the
        # ``allow_sdk_tools`` union and before the mode/exclusive filters. An
        # ``mcp__`` entry also covers every name below it (``_deny_prefixes``).
        deny_below = _deny_prefixes(deny_mcp_tool_ids)
        if deny_mcp_tool_ids:
            before_count = len(allowed_tools)
            allowed_tools = [
                t
                for t in allowed_tools
                if t not in deny_mcp_tool_ids and not t.startswith(deny_below)
            ]
            if len(allowed_tools) < before_count:
                logger.info(
                    "Surface tool-deny: excluded %s from allowlist",
                    sorted(deny_mcp_tool_ids),
                )

        # On Windows without Git Bash the CLI's only shell is the ``PowerShell``
        # tool. It is the shell under another name, so it rides on Bash: pinned
        # and allowed exactly when Bash survived policy, the allow union and the
        # deny (/sites and /code deny the shell by the bare name "Bash").
        if (
            sys.platform == "win32"
            and "Bash" in allowed_tools
            and "PowerShell" not in allowed_tools
            and "PowerShell" not in deny_mcp_tool_ids
            and self._policy.is_tool_allowed(self._TOOL_POLICY_MAP["PowerShell"])
        ):
            allowed_tools.append("PowerShell")

        # Per-MODE restrictive MCP allow-list (distinct from the additive
        # ``allow_sdk_tools`` above). ``None`` keeps every MCP tool (broad
        # surfaces like /chat). When set, keep only MCP tools that are in the
        # mode's set, in the pocket-creation grant, a ripple widget / atlas
        # tool, OR from an always-allowed server (connectors + pocket
        # lifecycle).
        # Built-in SDK tools (Read/Write/Bash/...) are NEVER filtered here —
        # only ``mcp__*`` ids — so scoping a mode can't strip core tools.
        # Applied AFTER deny so a denied id can't sneak back via the grant.
        #
        # ``exclusive_mcp_tools`` (CX-1) is the exact-toolset signal: an
        # EXCLUSIVE turn CAPS the MCP surface to ``allow_mcp_tool_ids`` alone —
        # no POCKET_CREATION_GRANT, no widget/atlas ids, and NOT the
        # ALWAYS_ALLOWED_MCP_SERVERS escape hatch — so a dedicated agent (e.g.
        # /code) gets EXACTLY the ids it declared and nothing the universal
        # grant would otherwise union back in. Precedence rule: an exclusive
        # turn with ``allow_mcp_tool_ids=None`` strips ALL ``mcp__`` ids (an
        # empty permitted set), which is how an exclusive agent wins even over a
        # broad surface. The default (signal off) path below is byte-for-byte
        # the legacy grant-union scoping.
        #
        # Composio and external config servers reach ``allowed_tools`` only as a
        # bare whole-server entry, so a full id declared under one (by the
        # exclusive set or the mode grant) is never literally there. Both filters
        # add such an id back, the id and not its server, when a bare entry
        # before the filter grants its server and the id is not denied.
        granted = _server_grant_prefixes(allowed_tools, external_grants)

        def declared_under_a_grant(declared: frozenset[str]) -> list[str]:
            return [
                t
                for t in sorted(declared)
                if t.startswith(granted)
                and t not in allowed_tools
                and t not in deny_mcp_tool_ids
                and not t.startswith(deny_below)
            ]

        if exclusive_mcp_tools:
            permitted = allow_mcp_tool_ids or frozenset()
            before_count = len(allowed_tools)
            added = declared_under_a_grant(permitted)
            allowed_tools = [
                t for t in allowed_tools if not t.startswith("mcp__") or t in permitted
            ]
            if len(allowed_tools) < before_count:
                logger.info(
                    "Exclusive MCP-allow: capped to exactly %s (no general grant)",
                    sorted(permitted),
                )
            allowed_tools += added
        elif allow_mcp_tool_ids is not None:
            from pocketpaw.agents.sdk_mcp_atlas import ATLAS_TOOL_IDS
            from pocketpaw.agents.sdk_mcp_studio import STUDIO_TOOL_IDS
            from pocketpaw.agents.sdk_mcp_widgets import WIDGET_TOOL_IDS

            grant = (
                allow_mcp_tool_ids
                | POCKET_CREATION_GRANT
                | frozenset(WIDGET_TOOL_IDS)
                | frozenset(ATLAS_TOOL_IDS)
                | frozenset(STUDIO_TOOL_IDS)
            )
            before_count = len(allowed_tools)
            added = declared_under_a_grant(grant)
            allowed_tools = [
                t
                for t in allowed_tools
                if not t.startswith("mcp__")
                or t in grant
                or _mcp_server_of(t) in ALWAYS_ALLOWED_MCP_SERVERS
            ]
            if len(allowed_tools) < before_count:
                logger.info(
                    "Mode MCP-allow: scoped to %s (+ general grant)",
                    sorted(allow_mcp_tool_ids),
                )
            allowed_tools += added

        # Build options
        #
        # Windows note: an oversized prompt is spilled to a file and passed as a
        # ``SystemPromptFile`` dict. The path is content-addressed and pruned —
        # see ``_spill_prompt_to_file`` and the block above it for why one fixed
        # path was both a cross-run race and a cache-key collapse.
        system_prompt_arg: Any = final_prompt
        if _prompt_must_spill(final_prompt):
            prompt_path = _spill_prompt_to_file(final_prompt)
            system_prompt_arg = {"type": "file", "path": str(prompt_path)}
            logger.info(
                "System prompt %d chars exceeds Windows CLI safe limit; "
                "passing via --system-prompt-file %s",
                len(final_prompt),
                prompt_path,
            )

        # ``setting_sources=[]`` keeps the agent on its OWN persona.
        # PocketPaw is not Claude Code: we pass a custom ``system_prompt``
        # string (never the ``claude_code`` preset), and an empty
        # setting-source list stops the SDK from injecting CLAUDE.md,
        # output styles, or filesystem settings as context. The repo
        # CLAUDE.md literally opens with "guidance to Claude Code
        # (claude.ai/code)" — loading it bled that identity into the
        # agent. Hooks, MCP servers, allowed_tools and permissions are
        # all passed explicitly below, so none of them depend on
        # setting sources. See
        # https://code.claude.com/docs/en/agent-sdk/modifying-system-prompts
        #
        # Tool scope. ``tools`` is the base set of built-ins the model is offered
        # (unset = every built-in the installed CLI ships: cron, messaging,
        # workflows, ...). ``allowed_tools`` is only the auto-approve list, and
        # under bypassPermissions it constrains nothing. So the final
        # ``allowed_tools`` is enforced three ways: the tool gate (a PreToolUse
        # hook on every tool), ``tools`` pinned to this turn's built-ins, and
        # ``disallowed_tools`` for the surface deny set. A per-send tools-off
        # turn sets ``tools=[]`` (the transport sends ``--tools ""``; an empty
        # allowlist alone just omits the flag). It empties the allowlist too,
        # which the warm-client cache key is built from, so it is never served
        # the client built WITH tools.
        if not tools_enabled:
            allowed_tools = []
        gate = _tool_gate_hook(
            allowed_tools,
            grants=_server_grant_prefixes(allowed_tools, external_grants),
            deny=deny_mcp_tool_ids,
        )
        hooks = {
            "PreToolUse": [
                self._HookMatcher(matcher=None, hooks=[gate]),
                # The CLI reads plain names split on "|" as an exact-name list.
                self._HookMatcher(matcher="Bash|PowerShell", hooks=[self._block_dangerous_hook]),
            ],
            # Only the media-producing tools, so no other result pays the round trip.
            "PostToolUse": [
                self._HookMatcher(matcher="|".join(MEDIA_TOOL_IDS), hooks=[self._media_hook]),
            ],
        }
        options_kwargs = {
            "system_prompt": system_prompt_arg,
            "allowed_tools": allowed_tools,
            "setting_sources": [],
            "hooks": hooks,
            "cwd": str(resolved_cwd),
            "max_turns": _effective_max_turns(self.settings.claude_sdk_max_turns, max_turns),
            "max_buffer_size": _SDK_MAX_BUFFER_BYTES,
        }
        if not tools_enabled:
            options_kwargs["tools"] = []
        else:
            # Built-ins = every non-``mcp__`` entry left after policy, the
            # ``allow_sdk_tools`` union and the deny. ``_INFRA_TOOLS`` are always
            # pinned: without ``ToolSearch`` the CLI turns tool search off and
            # loads every MCP schema up front, and an unnamed
            # ``WaitForMcpServers`` is refused. ``tools`` never filters MCP tools.
            builtins = [t for t in allowed_tools if not t.startswith("mcp__")]
            options_kwargs["tools"] = list(dict.fromkeys([*builtins, *_INFRA_TOOLS]))
        if deny_mcp_tool_ids:
            options_kwargs["disallowed_tools"] = sorted(deny_mcp_tool_ids)

        # Load PocketPaw's bundled skills as a Claude Code *local plugin*.
        # ``setting_sources=[]`` above disables the SDK's ~/.claude/skills
        # discovery, so the boot-time ~/.claude/skills mirror is invisible
        # to this backend and a local plugin is the ONLY way the bundled
        # skills reach it. Persona isolation is preserved — a plugin loads
        # only its own ``skills/`` directory, never the rest of ~/.claude
        # (CLAUDE.md, output styles). Empirically verified 2026-06-03: the
        # ``skills=`` option is also gated by setting_sources, but
        # ``plugins=`` is not. Toggle via ``sdk_load_bundled_skills``.
        bundled_loaded = False
        if not isolated and self._should_load_bundled_plugin(
            enabled=self.settings.sdk_load_bundled_skills, skill_names=skill_names
        ):
            from pocketpaw.bundled_skills import bundled_skills_plugin_dir

            plugin_dir = bundled_skills_plugin_dir()
            if plugin_dir is not None:
                options_kwargs["plugins"] = [{"type": "local", "path": str(plugin_dir)}]
                bundled_loaded = True
                # Enumerate the actual skill dirs so operators can confirm which
                # bundled skills reached the agent this connect (e.g. that a newly
                # added skill is picked up after a restart).
                try:
                    _skills_root = plugin_dir / "skills"
                    _skill_names = sorted(
                        p.name for p in _skills_root.iterdir() if (p / "SKILL.md").is_file()
                    )
                except Exception:  # noqa: BLE001 — logging must never break the run
                    _skill_names = []
                logger.info(
                    "SDK: loading bundled-skills plugin from %s — %d skills: %s",
                    plugin_dir,
                    len(_skill_names),
                    ", ".join(_skill_names) or "(none found)",
                )

        # Plugin-identity digest (fix/claude-sdk-warm-client-skills): folds
        # the requested skill set + the bundled flag (and, below, the skills
        # dir's content fingerprint) into the cache key so a skill run REUSES
        # the warm subprocess while nothing changed (see _plugin_digest).
        identity_digest = self._plugin_digest(skill_names, bundled=bundled_loaded)
        plugin_digest = identity_digest

        # Per-entity skill subset (entity-rooms A2). Materialize ONLY the
        # named skills into a local plugin and append it to the ``plugins=``
        # list (creating the list if the bundled plugin above was off). It
        # coexists with the bundled entry. Empty ``skill_names`` is a no-op.
        #
        # Materialized every build: the dir is content-addressed, so this is a
        # stat walk when nothing changed and returns the same path the warm
        # client connected with. The build takes ONE reference for its caller
        # (released in the finally of the run or prewarm), so an in-flight
        # run's dir survives a concurrent cleanup(). The warm-client cache
        # keeps one more reference per skill set for clients that outlive the
        # run (the backend's own and supervisor-leased ones); a new fingerprint
        # for the same skill set supersedes and releases the old entry.
        if skill_names:
            from pocketpaw.skills import materialize_run_skills

            run_skills_root = materialize_run_skills(skill_names, run_id=session_key)
            if run_skills_root is not None:
                plugin_digest = self._plugin_digest(
                    skill_names, bundled=bundled_loaded, content=run_skills_root.name
                )
                self._cache_skills_dir(identity_digest, run_skills_root)
                options_kwargs.setdefault("plugins", [])
                options_kwargs["plugins"].append({"type": "local", "path": str(run_skills_root)})
                logger.info(
                    "SDK: loading skill plugin (%d requested) from %s",
                    len(skill_names),
                    run_skills_root,
                )

        # Configure LLM provider for the Claude CLI subprocess.
        # Ollama/OpenAI-compat providers set their own env vars via to_sdk_env().
        sdk_env = llm.to_sdk_env()
        if not sdk_env:
            env_key = os.environ.get("ANTHROPIC_API_KEY")
            if env_key:
                sdk_env = {"ANTHROPIC_API_KEY": env_key}

        # Pass Claude Code OAuth token (Max/Pro subscription in Docker/headless)
        oauth_token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
        if oauth_token:
            sdk_env = sdk_env or {}
            sdk_env["CLAUDE_CODE_OAUTH_TOKEN"] = oauth_token

        # Strip nesting-detection env vars (set when launched from
        # a Claude Code terminal) so the subprocess starts cleanly.
        # These should already be removed by main(), but do it here
        # too as a safety net.
        for _strip_key in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
            os.environ.pop(_strip_key, None)
        # Merge per-run subprocess env (PR #1222 R1 Blocker 1) —
        # e.g. the pocket-specialist runtime attaches
        # ``POCKETPAW_WORKSPACE_ID`` / ``POCKETPAW_USER_ID`` /
        # ``POCKETPAW_INTERNAL_TOKEN`` here instead of writing to
        # the parent process's ``os.environ``. LLM-auth env wins:
        # we lay extras DOWN FIRST so anything the caller attaches
        # cannot accidentally clobber the auth key. An isolated
        # backend has its own ``_extra_subprocess_env`` so the
        # tenancy of one request cannot leak into another.
        if self._extra_subprocess_env:
            merged_env = dict(self._extra_subprocess_env)
            if sdk_env:
                merged_env.update(sdk_env)
            sdk_env = merged_env
        # Claude Code truncates any MCP tool result above MAX_MCP_OUTPUT_TOKENS
        # (its default: 25k) or diverts it to a file surfaces like /sites cannot
        # read, so a large ``read_site_source`` came back partial and the agent
        # re-read in a loop. Always raise it, unless the parent env (which the
        # SDK layers ``env`` over) or the per-run extras already set one.
        sdk_env = sdk_env or {}
        if "MAX_MCP_OUTPUT_TOKENS" not in os.environ:
            cap = getattr(self.settings, "claude_sdk_max_mcp_output_tokens", None)
            if not isinstance(cap, int) or isinstance(cap, bool) or cap <= 0:
                cap = _DEFAULT_MAX_MCP_OUTPUT_TOKENS
            sdk_env.setdefault("MAX_MCP_OUTPUT_TOKENS", str(cap))
        _apply_tool_search(
            sdk_env,
            getattr(self.settings, "claude_sdk_tool_search", None),
            provider,
            claude_route=not (llm.is_ollama or llm.is_gemini),
        )
        # On a claude.ai subscription login the CLI fetches the ACCOUNT's claude.ai
        # connectors into every session. They are not PocketPaw tools and must never
        # reach a tenant's agent, so this is a hard set: no parent env or per-run
        # extra can turn them back on.
        sdk_env["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
        options_kwargs["env"] = sdk_env
        if is_non_anthropic:
            options_kwargs["model"] = llm.model

        # An explicit Claude Code CLI. The SDK otherwise runs the CLI bundled in
        # its wheel and only falls back to PATH when none is bundled, so an
        # installed newer `claude` is never picked up on its own. That is how
        # "Claude Code 2.1.276 does not support this model" persisted with
        # 2.1.283 on PATH. ``isinstance`` because settings are sometimes mocks.
        cli_path = getattr(self.settings, "claude_sdk_cli_path", None)
        if isinstance(cli_path, str) and cli_path.strip():
            options_kwargs["cli_path"] = cli_path.strip()

        # ── Debug logging for troubleshooting SDK startup ──
        logger.info(
            "SDK launch: provider=%s, has_api_key=%s, "
            "CLAUDECODE=%s, CLAUDE_CODE_ENTRYPOINT=%s, "
            "ANTHROPIC_API_KEY=%s, sdk_env_keys=%s, "
            "cli_path=%s, cwd=%s",
            provider,
            bool(llm.api_key),
            os.environ.get("CLAUDECODE", "<unset>"),
            os.environ.get("CLAUDE_CODE_ENTRYPOINT", "<unset>"),
            "set" if os.environ.get("ANTHROPIC_API_KEY") else "<unset>",
            list(sdk_env.keys()) if sdk_env else "none",
            options_kwargs.get("cli_path") or "<bundled>",
            resolved_cwd,
        )

        # Wire in MCP servers (policy-filtered). Skipped entirely on a
        # tools-off turn: an MCP server is a tool source, and registering one
        # whose ids are not on the allowlist still pays its startup. For the
        # same reason a scoped turn (a deny set, a mode list or an exclusive
        # cap) starts only the servers that own an id in its final allowed set;
        # the rest would still be found through ToolSearch, only for the gate to
        # refuse every call. A broad turn starts every server, as before. An
        # external server's name may contain ``__``, so ``_servers_of`` maps an
        # entry on one to the whole name (``acme__crm``, not ``acme``).
        # Prewarm and dispatch each build the set and that is deliberate: steady
        # state it costs ~2 ms (composio's fetch is cached per user), and its
        # in-process servers carry per-user state (composio tools are bound to
        # the user at build), so handing one set to two clients is not free.
        scoped = bool(deny_mcp_tool_ids) or exclusive_mcp_tools or allow_mcp_tool_ids is not None
        live = _servers_of(allowed_tools, external_grants) if scoped else None
        mcp_servers = {} if not tools_enabled else self._get_mcp_servers(allow_sdk_tools, only=live)
        if mcp_servers:
            options_kwargs["mcp_servers"] = mcp_servers
            logger.info("MCP: passing %d servers to Claude SDK", len(mcp_servers))

        # Enable token-by-token streaming if StreamEvent is available
        if self._StreamEvent is not None:
            options_kwargs["include_partial_messages"] = True

        # Permission handling — PocketPaw always runs headless (web dashboard,
        # Telegram, Discord, Slack, etc.) with no terminal for interactive
        # permission prompts. Without bypassPermissions, tool calls that need
        # approval (like Bash — used by memory save, web search, etc.) hang
        # indefinitely on messaging channels.
        # Bypass approves EVERY tool call, so the tool gate (PreToolUse, all
        # tools) is what holds the turn to its allowed set; dangerous shell
        # commands are caught by the Bash / PowerShell PreToolUse hook.
        options_kwargs["permission_mode"] = "bypassPermissions"

        # Model selection for Anthropic providers:
        # 1. Smart routing (opt-in) — overrides with complexity-based model
        # 2. Explicit claude_sdk_model — user-chosen fixed model
        # 3. Neither set — let Claude Code CLI auto-select (recommended)
        # An agent that pins a model never reaches 1: ``AgentPool._build`` turns
        # smart routing off on that agent's settings clone.
        if not is_non_anthropic:
            if self.settings.smart_routing_enabled:
                from pocketpaw.agents.model_router import ModelRouter

                model_router = ModelRouter(self.settings)
                selection = model_router.classify(message)
                options_kwargs["model"] = selection.model
            elif self.settings.claude_sdk_model:
                options_kwargs["model"] = self.settings.claude_sdk_model

        # CS-13 — per-send model override. Applied LAST so it wins over ALL of the
        # above: the non-anthropic ``llm.model``, smart-routing's complexity pick,
        # and the configured ``claude_sdk_model``. It is the user's explicit choice
        # for THIS one turn (the composer's model picker), so nothing overrides it.
        # Already validated at the HTTP edge (``CloudAgentChatRequest.model`` —
        # ``max_length`` + a strict character pattern) before it ever reaches this
        # subprocess launch arg. Because ``_client_cache_key`` folds ``model`` in, a
        # turn carrying a different model naturally MISSES the warm client and gets a
        # fresh subprocess — no stale-model reuse. ``None`` (the default, and the
        # only value ``prewarm`` ever passes) leaves the selection above untouched.
        if model_override:
            options_kwargs["model"] = model_override

        # Capture stderr for better error diagnostics
        def _on_stderr(line: str) -> None:
            stderr_sink.append(line)
            logger.debug("Claude CLI stderr: %s", line)

        options_kwargs["stderr"] = _on_stderr

        # Native-resume (feat/session-supervisor SS-1). When the caller threads a
        # ``session_handle`` carrying a ``cli_session_id``, set the SDK's
        # ``resume`` field so the freshly-launched CLI subprocess loads that
        # session's transcript natively (the ``ClaudeAgentOptions.resume: str |
        # None`` field). ``run`` routes a resume-bearing turn down the stateless
        # ``query()`` path precisely so this fresh-launch option is honored (the
        # warm client applies options only at first ``connect()``). Absent /
        # ``None`` leaves ``resume`` unset — the unchanged legacy path.
        if resume_session_id:
            options_kwargs["resume"] = resume_session_id

        # Tenancy-keyed session store (feat/session-supervisor SS-2). When the
        # caller threads a ``session_handle`` carrying a ``session_store``, hand
        # it to the SDK opaquely (the ``ClaudeAgentOptions.session_store: SessionStore
        # | None`` field). On a resume turn the SDK materializes the conversation
        # from THIS store — tenancy-keyed by ``(workspace_id, project_key,
        # session_id)`` — instead of local disk, and mirrors new transcript
        # lines back via ``append``. The object satisfies the SDK's ``SessionStore``
        # protocol by duck typing; OSS never imports the concrete (possibly ee)
        # class, so it flows through as-is and the EE→OSS boundary stays clean.
        # Absent / ``None`` leaves ``session_store`` unset — the unchanged SS-1
        # (and legacy) behavior.
        if session_handle is not None and session_handle.session_store is not None:
            options_kwargs["session_store"] = session_handle.session_store

        # LAST gate before the options become a subprocess. A NUL anywhere in here
        # — an arg, an env value, the cwd — makes the CLI spawn fail with
        # "embedded null character" and names nothing, so every turn on the path
        # dies identically and undiagnosably. Strip it and say where it was; see
        # ``_scrub_nul_chars``. Must stay after EVERY kwarg is set (env and the
        # per-send model override are assigned above) and before
        # ``_ClaudeAgentOptions`` is constructed.
        nul_paths = _scrub_nul_chars(options_kwargs)
        if nul_paths:
            logger.error(
                "SDK: stripped NUL character(s) from options before spawn — "
                "fields: %s. The run proceeds with them removed; this is a BUG at "
                "whatever produced these values, please report the field list.",
                ", ".join(nul_paths),
            )

        # Create options (after all kwargs are set, including model). If that
        # fails the caller never receives the dir, so release its reference.
        try:
            options = self._ClaudeAgentOptions(**options_kwargs)
        except BaseException:
            if run_skills_root is not None:
                from pocketpaw.skills import cleanup_run_skills

                cleanup_run_skills(run_skills_root)
            raise

        return _BuiltOptions(
            options=options,
            options_kwargs=options_kwargs,
            llm=llm,
            run_skills_root=run_skills_root,
            plugin_digest=plugin_digest,
        )

    async def prewarm(
        self,
        *,
        session_key: str,
        system_prompt: str | None = None,
        deny_mcp_tool_ids: frozenset[str] = frozenset(),
        allow_sdk_tools: frozenset[str] = frozenset(),
        allow_mcp_tool_ids: frozenset[str] | None = None,
        skill_names: frozenset[str] = frozenset(),
        exclusive_mcp_tools: bool = False,
        system_prompt_digest: str = "",
        model_override: str | None = None,
        tools_enabled: bool = True,
        max_turns: int | None = None,
    ) -> None:
        """Eagerly ``connect()`` the warm CLI subprocess for a session before its
        first turn, so the first real ``run`` reuses it instead of paying the
        ~12s cold ``connect()`` (feat/claude-sdk-prewarm).

        ``model_override`` / ``tools_enabled`` are the turn's per-send model pick
        and tool switch. They change the model / ``allowed_tools`` and so the
        cache key; passing the turn's values is what lets a model-picker or
        tools-off turn reuse the prewarmed client instead of rebuilding it.

        Prewarm never evicts: it is a no-op while a run holds the lease (checked
        again under the client lock) and when a client that already served this
        session is live, whatever that client's key.

        Builds the SAME options the first turn will (via ``_build_options``) and
        hands them to ``_get_or_create_client`` with the SAME ``session_key`` +
        ``plugin_digest`` — so the cache key matches and the first turn finds the
        client already live. If the keys diverged the first turn would EVICT the
        prewarmed client (a net loss), which is why the caller must prewarm with
        the same model/tools/prefix/skills the first turn will use.

        ``system_prompt_digest`` (PA-6) joins that list, and it is the reason the
        prewarm still matches after the cutover. ``AgentPool.prewarm`` assembles
        with ``message=""`` and ``knowledge_context=""``, which changes the
        rendered TEXT — the old prefix survived that only because those two
        blocks sit below its cut. The digest survives it for a stronger reason:
        ``legacy_tail`` and ``retrieval`` are the layers those two fields feed and
        both declare ``cache_key=None``, so neither can reach the digest at all.

        It takes no history. History rides the first turn's query text, and a
        prewarmed client has seen none, so turn 1 sends it the whole
        conversation (``_turn_query_text``) and the prewarm is never rebuilt.

        FIRE-AND-FORGET, never-break-a-turn semantics:
          * ALL exceptions are logged and SWALLOWED — a failed prewarm must never
            propagate to (or poison) a later turn. On failure the half-built
            client is torn down and the lease released, so the next ``run`` starts
            clean and simply pays the cold connect it would have paid anyway (no
            regression).
          * If a run is already active (``_client_in_use``) prewarm is a NO-OP —
            it must not contend for the lease or disturb an in-flight stream.
          * If the SDK / CLI is unavailable it is a no-op (nothing to warm).

        The skills-dir lifecycle is identical to ``run``'s: ``_build_options``
        hands prewarm one reference to the plugin dir and caches another in
        ``self._skills_dir_by_digest`` (held until ``cleanup()``) for the client
        warmed here. Prewarm releases its own reference when it returns,
        whatever happened; the cached one keeps the dir for the warm client and
        for a run that raced this prewarm onto the same path.
        """
        if not self._sdk_available or not self._cli_available:
            return
        # A run holds the lease — never contend. The in-flight turn will create
        # (or already created) the warm client itself.
        if self._client_in_use:
            logger.debug("prewarm skipped: a run is active (_client_in_use)")
            return

        # Prewarm's own reference to the skills dir (the cache holds another).
        own_skills_root: Path | None = None
        try:
            built = await self._build_options(
                "",  # no real message yet — safe only when the model is
                # message-independent (smart routing OFF). The trigger gates on
                # this; see prewarm_session in run_core.
                system_prompt=system_prompt,
                session_key=session_key,
                deny_mcp_tool_ids=deny_mcp_tool_ids,
                allow_sdk_tools=allow_sdk_tools,
                allow_mcp_tool_ids=allow_mcp_tool_ids,
                skill_names=skill_names,
                exclusive_mcp_tools=exclusive_mcp_tools,
                model_override=model_override,
                tools_enabled=tools_enabled,
                max_turns=max_turns,
                stderr_sink=[],
            )
            own_skills_root = built.run_skills_root
            warmed = await self._get_or_create_client(
                built.options,
                session_key=session_key,
                plugin_digest=built.plugin_digest,
                system_prompt_digest=system_prompt_digest,
                prewarm=True,
            )
            if warmed is None:
                return
            logger.info(
                "Prewarmed Claude client for session_key=%s (skills=%d)",
                session_key,
                len(skill_names),
            )
        except Exception as exc:  # noqa: BLE001 — prewarm must NEVER raise
            # Nothing to tear down: ``_get_or_create_client`` already
            # disconnected a client whose connect failed and never cached it.
            # Prewarm never took the ``_client_in_use`` lease, so it must never
            # clear it, and the cached skills dir stays for the next run.
            logger.warning("Prewarm failed (swallowed, turn unaffected): %s", exc)
        finally:
            if own_skills_root is not None:
                from pocketpaw.skills import cleanup_run_skills

                cleanup_run_skills(own_skills_root)

    async def _leased_dispatch(
        self,
        *,
        message: str,
        options: Any,
        this_turn_key: str,
        resume_active: bool,
        warm_client: LeasedClient | None,
        on_client_built: Callable[[Any, str, Callable], None] | None,
        image_attachments: tuple[ImageAttachment, ...] = (),
        history: list[dict] | None = None,
        turn_context: str = "",
    ) -> tuple[Any, LeasedClient | None]:
        """feat/warm-reuse WH-1 — route a turn against a caller-LEASED warm client.

        Called by ``run`` only when ``warm_client`` or ``on_client_built`` is set.
        The backend's own ``self._client`` is NOT involved here — the supervisor
        owns the leased client's lifecycle, so this never touches ``self._client``,
        ``acquired_lease``, or ``self._client_in_use``.

        Returns ``(event_stream, warm_lease)``:
          * ``event_stream`` is the message iterator to stream, or ``None`` to make
            the caller fall through to a fresh stateless ``query()`` for this turn.
          * ``warm_lease`` is the ``LeasedClient`` whose ``busy`` flag THIS turn set
            (the caller clears it in its finally), or ``None`` when no lease is held.

        Three outcomes:
          1. WARM REUSE — ``warm_client`` key matches, not a resume turn, lease not
             ``busy``, and ``history`` still extends what the client has seen →
             drive ``warm_client.client.query`` directly (no connect, no resume)
             with this turn's context and only the history it has not seen, and
             return its receive iterator. The lease stays ``busy`` for the
             stream's duration and is NEVER disconnected. A diverged history
             (an edit or delete) skips reuse and takes step 2.
          2. SUPERVISED FRESH BUILD — ``on_client_built`` set and warm reuse did not
             apply → build + ``connect()`` a fresh client (``options`` already carry
             ``resume`` iff ``session_handle.cli_session_id`` was set), hand it to
             ``on_client_built(client, this_turn_key, teardown)`` for the supervisor
             to own, then query it.
          3. STATELESS FALLBACK — a busy matching lease, any connect/query failure,
             or a ``warm_client`` key mismatch with no ``on_client_built`` to rebind
             → return ``(None, None)`` so the caller runs a fresh stateless query.
        """
        # ── 1. Warm reuse ────────────────────────────────────────────────
        # A resume turn must take a fresh launch (the live client carries its OWN
        # conversation, not the requested on-disk session), so warm reuse is gated
        # on ``not resume_active`` as well as an exact key match.
        if (
            warm_client is not None
            and not resume_active
            and warm_client.options_key == this_turn_key
            and self._client_knows_history(warm_client.client, history)
            # A leased CLI bound to a plugin dir that is gone cannot load its
            # skills: build fresh instead (same rule as ``_get_or_create_client``).
            and all(
                p.exists()
                for p in self._local_plugin_paths(getattr(warm_client.client, "options", None))
            )
        ):
            # Busy detection: the lease's own ``busy`` flag. Single-threaded
            # asyncio means the check-then-set below has no ``await`` between it, so
            # it is atomic — a second concurrent turn can never both see "free" and
            # then both drive a query. A busy lease falls back to a fresh stateless
            # client for THIS turn (never blocks, never corrupts the shared client)
            # and does NOT rebind the slot.
            if warm_client.busy:
                logger.info(
                    "WH-1: leased warm client is busy (concurrent turn) — "
                    "fresh stateless fallback for this turn"
                )
                return None, None
            warm_client.busy = True
            try:
                logger.info("WH-1: reusing leased warm client (key match) — no connect, no resume")
                text = self._turn_query_text(
                    warm_client.client, message, history=history, turn_context=turn_context
                )
                await warm_client.client.query(
                    stream_one_message(build_streaming_user_message(text, image_attachments))
                    if image_attachments
                    else text
                )
                return self._resilient_receive(warm_client.client), warm_client
            except Exception as exc:  # noqa: BLE001
                # The leased client failed mid-send. Release its busy flag (we no
                # longer drive it) but do NOT disconnect — the supervisor owns it.
                # What it holds is now unknown, so its next turn rebuilds.
                self._forget_history(warm_client.client)
                warm_client.busy = False
                logger.warning("WH-1: leased warm client query failed, stateless fallback: %s", exc)
                return None, None

        # ── 2. Supervised fresh build ────────────────────────────────────
        if on_client_built is not None:
            try:
                fresh = self._ClaudeSDKClient(options=options)
                try:
                    await self._connect_client(fresh)
                except Exception:
                    await self._discard_client(fresh)
                    raise
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "WH-1: supervised fresh client connect failed, stateless fallback: %s",
                    exc,
                )
                return None, None

            async def _teardown() -> None:
                """Disconnect the client THIS run built. The supervisor calls this
                when it drops / replaces the slot — the backend never caches the
                client on ``self._client``."""
                try:
                    await fresh.disconnect()
                except Exception as disc_exc:  # noqa: BLE001
                    logger.debug(
                        "WH-1: leased fresh client teardown disconnect error (ignored): %s",
                        disc_exc,
                    )

            try:
                on_client_built(fresh, this_turn_key, _teardown)
            except Exception as exc:  # noqa: BLE001
                # The supervisor refused the slot — tear the client down so it
                # doesn't leak, then fall back to stateless so the turn completes.
                logger.warning(
                    "WH-1: on_client_built raised, tearing down + stateless fallback: %s",
                    exc,
                )
                await _teardown()
                return None, None

            try:
                logger.info(
                    "WH-1: supervised fresh client built + bound (resume=%s) — driving query",
                    bool(getattr(options, "resume", None)),
                )
                text = self._turn_query_text(
                    fresh,
                    message,
                    history=history,
                    turn_context=turn_context,
                    history_is_native=resume_active,
                )
                await fresh.query(
                    stream_one_message(build_streaming_user_message(text, image_attachments))
                    if image_attachments
                    else text
                )
                # The supervisor now OWNS the client; the backend does not tear it
                # down here even if the stream later aborts.
                return self._resilient_receive(fresh), None
            except Exception as exc:  # noqa: BLE001
                self._forget_history(fresh)
                logger.warning(
                    "WH-1: supervised fresh client query failed, stateless fallback: %s",
                    exc,
                )
                return None, None

        # ── 3. Stateless fallback ────────────────────────────────────────
        # ``warm_client`` provided but key-mismatched / resume / busy, and no
        # ``on_client_built`` to build + rebind → run a fresh stateless query.
        return None, None

    async def run(
        self,
        message: str,
        *,
        system_prompt: str | None = None,
        history: list[dict] | None = None,
        session_key: str | None = None,
        deny_mcp_tool_ids: frozenset[str] = frozenset(),
        allow_sdk_tools: frozenset[str] = frozenset(),
        allow_mcp_tool_ids: frozenset[str] | None = None,
        skill_names: frozenset[str] = frozenset(),
        session_handle: SessionHandle | None = None,
        warm_client: LeasedClient | None = None,
        on_client_built: Callable[[Any, str, Callable], None] | None = None,
        model_override: str | None = None,
        exclusive_mcp_tools: bool = False,
        system_prompt_digest: str = "",
        tools_enabled: bool = True,
        # Images the user attached to this turn. They ride the PERSISTENT-client
        # paths only: the SDK's single-message mode explicitly does not support
        # image attachments, so a stateless fresh-launch turn carrying images
        # would drop them silently. See where this is consumed below.
        image_attachments: tuple[ImageAttachment, ...] = (),
        # Per-turn volatile context (KB hits, scope/participants, uploaded-file
        # text, soul recall). Sent in the query text, never the system prompt.
        turn_context: str = "",
        # A surface's tool-turn override for this run (``_effective_max_turns``):
        # None = keep the setting, 0 = no cap, N = raise to N.
        max_turns: int | None = None,
        # A side completion run for a caller other than the agent's user (a site's
        # AI API): no connectors block and no bundled skills, so the system prompt
        # is exactly ``system_prompt``. ``AgentPool`` forwards it only when True.
        isolated: bool = False,
    ) -> AsyncIterator[AgentEvent]:
        """Process a message through Claude Agent SDK with streaming.

        Yields AgentEvent objects as the agent responds.

        ``turn_context`` and ``history`` reach the model in the QUERY TEXT
        (``compose_turn_message``), never in ``options.system_prompt``: the SDK
        applies the prompt only at ``connect()``, so on a reused warm client
        anything per-turn in it would stay whatever the connecting turn carried.
        A warm client is sent only the history it has not seen; a fresh or
        stateless one gets all of it; a native-resume launch gets none.

        ``system_prompt_digest`` (PA-6) is the assembler's ``stable_digest``, and
        it replaces ``_behavior_prefix`` in the warm-client cache key for every
        caller that has one. Declared rather than swallowed by ``**kwargs``:
        ``AgentPool._accepts_prompt_digest`` reads this signature to decide
        whether to pass it, and a backend that accepted it silently would look
        ported while keying on nothing. Empty = a caller outside the assembler,
        which keeps the prefix. As of PA-7b that is no longer the channel path
        (``AgentLoop`` forwards a digest through ``AgentRouter``); it is the
        pocket specialist calling ``backend.run`` directly and any out-of-tree
        embedder doing the same. See ``_client_cache_key``.

        ``session_handle`` (feat/session-supervisor SS-1) carries native-resume
        identity. When it holds a non-None ``cli_session_id``, the SDK options
        get ``resume=<cli_session_id>`` (so the CLI subprocess resumes that
        on-disk session natively instead of replaying Mongo history) and THIS
        run is routed down the FRESH stateless ``query()`` launch path — never
        the warm persistent client, whose options freeze at first ``connect()``
        and whose cache key omits ``resume`` (so a reused warm client would
        silently ignore a fresh ``resume``). The per-turn ``system_prompt`` is
        still passed on every turn, so a resumed session honors a rebuilt
        prompt. When a handle is present, the SDK's turn-1 init/system message
        ``session_id`` is extracted and surfaced once as a ``session_id``
        AgentEvent (for the controller to persist — SS-3). ``cli_session_id is
        None`` / no handle = the UNCHANGED legacy warm-client path. The
        ``session_store`` field is opaque here (SS-2 owns it).

        ``deny_mcp_tool_ids`` is a per-surface MCP-tool deny set threaded down
        from the chat loop (resolved from the request's ``SurfaceProfile``).
        Any id in it is subtracted from ``allowed_tools`` and passed as
        ``disallowed_tools``, and the tool gate refuses it at call time (see
        ``_build_options``). Empty by default (a no-op for legacy runs).

        ``allow_sdk_tools`` is the per-entity ADDITIVE SDK-tool allowlist
        (entity-rooms chunk ①), resolved from the entity pocket's
        ``surface_profile.allowed_sdk_tools``. It is UNIONed into
        ``allowed_tools`` BEFORE the deny subtraction — precedence
        ``effective = (agent_tools ∪ allow) − deny`` (the deny is the hard cap,
        so an allow can never re-enable a denied id). Empty by default (a no-op
        for legacy / non-entity runs).

        ``skill_names`` is the per-entity skill subset (entity-rooms A2), resolved
        from the entity pocket's ``surface_profile.skill_names``. When non-empty,
        the named skills are MATERIALIZED into a throwaway local-plugin directory
        and appended to the SDK ``plugins=`` list, so the agent sees ONLY those
        skills (coexisting with the bundled-skills plugin when that is enabled).
        ``setting_sources=[]`` disables both filesystem discovery and the SDK
        ``skills=`` option, so a local plugin is the only working channel — the
        same mechanism the bundled skills already use. CRITICAL: the persistent
        ("warm") client applies its options only at first ``connect()`` and the
        cache key does NOT include ``plugins=``, so a warm client connected
        WITHOUT these skills would silently ignore them. So when ``skill_names``
        is non-empty we BYPASS the warm client and run on a fresh stateless query
        whose options carry the materialized plugin. The temp dir is removed in a
        ``finally`` after the stream drains. Empty by default (a no-op).

        ``warm_client`` / ``on_client_built`` (feat/warm-reuse WH-1) let the
        SessionSupervisor drive the turn against a caller-LEASED warm client
        instead of the backend's own ``self._client``. When either is set, this
        turn's ``_client_cache_key`` is computed once and ``_leased_dispatch``
        routes the turn (warm reuse on a key match, else a supervised fresh build
        handed to ``on_client_built`` for the supervisor to own, with a busy lease
        falling back to a fresh stateless query). Neither set → the unchanged
        legacy ``self._client`` path. See the module docstring for the full table.
        """
        # Every parameter of this call, captured before anything else is bound,
        # so the crash retry below re-runs the SAME turn (tool caps, model, skills,
        # images…) and a parameter added later is forwarded without anyone
        # remembering to list it. MUST stay the first statement.
        _call_kwargs = {k: v for k, v in locals().items() if k not in ("self", "message")}
        if not self._sdk_available:
            yield AgentEvent(
                type="error",
                content=(
                    "❌ Claude Agent SDK Python package not found.\n\n"
                    "Install with: pip install claude-agent-sdk\n\n"
                    "Or switch to **PocketPaw Native** backend in **Settings → General**."
                ),
            )
            return

        if not self._cli_available:
            yield AgentEvent(
                type="error",
                content=(
                    "❌ Claude Code CLI not found on this machine.\n\n"
                    "The Claude Agent SDK backend requires the CLI. To fix this:\n\n"
                    "**Install Claude Code CLI:**\n"
                    "- Windows: `irm https://claude.ai/install.ps1 | iex`\n"
                    "- macOS/Linux: `curl -fsSL https://claude.ai/install.sh | bash`\n"
                    "- Or: `npm install -g @anthropic-ai/claude-code`\n\n"
                    "Then set your `ANTHROPIC_API_KEY` in **Settings → General**.\n\n"
                    "Or switch to a different backend in **Settings → General** "
                    "(OpenAI Agents, Google ADK, Codex, etc.) that doesn't need the CLI."
                ),
            )
            return

        # Status only (``get_status``). Whether THIS run was stopped lives in
        # ``_run_state``, which a later run cannot reset.
        self._stop_flag = False
        _run_token = object()
        _run_state = _RunState(session_key)
        self._active_runs[_run_token] = _run_state

        # ── Prevent the SDK from closing stdin too early ──────────
        # When hooks are present the SDK's stream_input() waits for
        # the first ResultMessage before closing stdin.  The default
        # timeout is 60 s which is far too short for long-running
        # tool use (file search, code analysis, etc.).  Set to 24 h
        # so the agent can work as long as it needs.
        os.environ.setdefault(
            "CLAUDE_CODE_STREAM_CLOSE_TIMEOUT",
            str(24 * 60 * 60 * 1000),  # 24 hours in ms
        )

        _stderr_lines: list[str] = []

        # Per-run materialized-skills plugin dir (entity-rooms A2). Declared
        # above the try so the finally can always clean it up, even if an
        # exception fires before/after materialization. None on every run that
        # doesn't pass a non-empty ``skill_names``.
        run_skills_root: Path | None = None

        # This run holds one reference to ``run_skills_root`` for its whole
        # duration (released in the finally), whichever client serves it, so a
        # concurrent cleanup() cannot remove the dir mid-turn. ``plugin_digest``
        # is the plugin identity hash threaded into the cache key.
        plugin_digest = ""

        # Ownership flag — True only if THIS run acquired the shared
        # _client_in_use lease. Declared above the try/except so it is always
        # in scope in the except handler (an exception can fire before the
        # dispatch block runs). Both the finally block and the except handler
        # gate the lease clear and the persistent-client teardown on this so a
        # non-owning run (stateless fallback, or a failure before acquisition)
        # can never release a sibling's lease or destroy its subprocess.
        acquired_lease = False
        # The warm client THIS run drives under the lease. Teardown is always of
        # this object, and the backend's slot is cleared only while it still
        # holds it: after a cleanup() the slot may belong to the next run.
        _persistent_client: Any = None
        # feat/warm-reuse WH-1: the ``LeasedClient`` whose ``busy`` flag THIS run
        # set on the warm-reuse path. Declared above the try so the finally /
        # except can always release it (set ``busy=False``) without ever
        # disconnecting it — the supervisor owns the leased client's lifecycle.
        # None on every legacy / supervised-fresh / stateless run.
        _warm_lease: LeasedClient | None = None
        # The one-conversation client of an isolated side completion; always
        # dropped (in the background) when this run ends.
        _one_shot: Any = None
        # Resolved LLM client — bound by ``_build_options`` below. Declared above
        # the try (feat/claude-sdk-prewarm) so the ``except`` handler's
        # ``llm.format_api_error`` call is safe even when ``_build_options`` itself
        # raises before returning (e.g. the provider resolves but options
        # construction fails); the handler guards ``llm is None`` for that case.
        llm: Any = None
        try:
            # Assemble the SDK options (feat/claude-sdk-prewarm). The whole
            # block that built ``options_kwargs`` -> ``options`` (LLM resolve,
            # model routing, system-prompt assembly, tool allow/deny, bundled +
            # per-run skills materialization, subprocess env, MCP wiring) now
            # lives in the shared ``_build_options`` helper so ``prewarm`` can
            # build the IDENTICAL options the first turn will — same cache key,
            # so a prewarmed warm client is REUSED here, not evicted. The
            # returned run_skills_root / plugin_digest drive the dispatch and
            # the finally; the
            # stderr sink is this run's ``_stderr_lines`` so CLI diagnostics still
            # flow to the error handlers below.
            _built = await self._build_options(
                message,
                system_prompt=system_prompt,
                session_key=session_key,
                deny_mcp_tool_ids=deny_mcp_tool_ids,
                allow_sdk_tools=allow_sdk_tools,
                allow_mcp_tool_ids=allow_mcp_tool_ids,
                skill_names=skill_names,
                session_handle=session_handle,
                model_override=model_override,
                exclusive_mcp_tools=exclusive_mcp_tools,
                tools_enabled=tools_enabled,
                max_turns=max_turns,
                stderr_sink=_stderr_lines,
                isolated=isolated,
            )
            options = _built.options
            options_kwargs = _built.options_kwargs
            llm = _built.llm
            run_skills_root = _built.run_skills_root
            plugin_digest = _built.plugin_digest

            logger.debug(f"🚀 Starting Claude Agent SDK query: {message[:100]}...")

            # Try persistent client first, fall back to stateless query.
            # _client_in_use guard prevents concurrent queries on the same
            # subprocess — cross-session messages fall back to stateless query.
            event_stream = None
            logger.info(
                "SDK dispatch: _client_in_use=%s, session_key=%s",
                self._client_in_use,
                session_key,
            )
            _persistent_client = None
            # Native-resume runs (feat/session-supervisor SS-1) MUST take the
            # fresh stateless ``query()`` launch path, never the warm persistent
            # client: the warm client applies its options (incl. ``resume``) only
            # at first ``connect()``, and ``_client_cache_key`` does NOT fold in
            # ``resume`` — so a reused warm client would silently ignore the fresh
            # ``resume`` and continue its OWN in-memory conversation instead of
            # the requested on-disk session. The stateless ``query()`` spawns a
            # fresh subprocess per call that honors ``options.resume`` directly.
            _resume_active = (
                session_handle is not None and session_handle.cli_session_id is not None
            )
            # feat/warm-reuse WH-1: when the caller LEASES a warm client
            # (``warm_client``) or wants to OWN the freshly-built one
            # (``on_client_built``), compute THIS turn's cache key ONCE and route
            # through ``_leased_dispatch`` instead of the backend's own
            # ``self._client`` path. The key is recomputed via the pure
            # ``_client_cache_key`` classmethod with the SAME
            # ``options``/``session_key``/``plugin_digest`` that
            # ``_get_or_create_client`` would hash internally — byte-identical, so
            # the legacy ``self._client`` branch below stays untouched. The
            # supervised paths never set ``acquired_lease`` / ``self._client_in_use``
            # (they don't own ``self._client``), so the finally / except teardown of
            # the per-agent warm client cannot misfire on a leased client.
            if warm_client is not None or on_client_built is not None:
                this_turn_key = self._client_cache_key(
                    options,
                    session_key=session_key,
                    plugin_digest=plugin_digest,
                    tenant_scope=self._tenant_scope_key(),
                    system_prompt_digest=system_prompt_digest,
                    turn_cap=self._raised_turn_cap(options),
                )
                event_stream, _warm_lease = await self._leased_dispatch(
                    message=message,
                    options=options,
                    this_turn_key=this_turn_key,
                    resume_active=_resume_active,
                    warm_client=warm_client,
                    on_client_built=on_client_built,
                    image_attachments=image_attachments,
                    history=history,
                    turn_context=turn_context,
                )
            # An isolated, tool-less side completion (a site's AI API) never
            # touches the chat warm client: it takes a pre-connected standby that
            # serves this one conversation and is dropped in the finally.
            elif self._is_one_shot(
                isolated=isolated,
                tools_enabled=tools_enabled,
                resume_active=_resume_active,
                leased=False,
            ):
                try:
                    _one_shot = await self._one_shot_client(
                        options,
                        self._client_cache_key(
                            options,
                            session_key="side",
                            plugin_digest=plugin_digest,
                            tenant_scope=self._tenant_scope_key(),
                            system_prompt_digest=system_prompt_digest,
                            turn_cap=self._raised_turn_cap(options),
                        ),
                    )
                    turn_text = self._turn_query_text(
                        None, message, history=history, turn_context=turn_context
                    )
                    await _one_shot.query(
                        stream_one_message(
                            build_streaming_user_message(turn_text, image_attachments)
                        )
                        if image_attachments
                        else turn_text
                    )
                    event_stream = self._resilient_receive(_one_shot)
                except Exception as client_err:
                    logger.warning(
                        "Side completion client failed, falling back to stateless query: %s",
                        client_err,
                    )
                    if _one_shot is not None and self._side_standbys is not None:
                        self._side_standbys.discard(_one_shot)
                    _one_shot = None
            # fix/claude-sdk-warm-client-skills: the warm-client bypass for skill
            # runs is REMOVED. ``_client_cache_key`` now folds in
            # ``plugin_digest`` (the skill-identity hash), so a warm client can
            # distinguish a skill run from a non-skill one — a same-skill turn
            # reuses the subprocess and a changed skill set rebuilds it. The
            # materialized plugin dir was cached above so the warm
            # subprocess keeps a valid path across turns. Fallbacks to the
            # stateless path: the original concurrency guard (a sibling run holds
            # the lease, ``_client_in_use``) OR a native-resume turn.
            elif not self._client_in_use and not _resume_active:
                try:
                    self._client_in_use = True
                    self._lease_token = _run_token
                    acquired_lease = True
                    _persistent_client = await self._get_or_create_client(
                        options,
                        session_key=session_key,
                        plugin_digest=plugin_digest,
                        system_prompt_digest=system_prompt_digest,
                        history=history,
                    )
                    turn_text = self._turn_query_text(
                        _persistent_client,
                        message,
                        history=history,
                        turn_context=turn_context,
                    )
                    logger.info(
                        "Persistent client: sending query (%d chars, %d image(s))",
                        len(message),
                        len(image_attachments),
                    )
                    # The images ride HERE too, not only on the two leased sends
                    # in ``_leased_dispatch``. This is the "unchanged legacy
                    # ``self._client``" route the module docstring names, and it
                    # is what runs whenever no SessionSupervisor is driving the
                    # turn — which is most turns. #2171 wired the payload into
                    # the leased sends only, so on this path an attached image
                    # was dropped and the model got the attachments NOTE with no
                    # pixels: "I can see screenshot-compare.jpg is attached, but
                    # the image itself isn't coming through to me on this turn."
                    #
                    # It is not a capability limit. ``_get_or_create_client``
                    # returns a persistent ``ClaudeSDKClient``, and the SDK docs
                    # list "Image uploads: attach images directly to messages"
                    # as a streaming-input capability. Only the stateless
                    # ``query()`` fallback below genuinely cannot carry one —
                    # the same docs say single-message input does NOT support
                    # direct image attachments.
                    #
                    # Withhold-when-empty, as on both leased sends: a turn with
                    # no attachment keeps sending the bare string every existing
                    # run sends, rather than a one-element parts list.
                    await _persistent_client.query(
                        stream_one_message(
                            build_streaming_user_message(turn_text, image_attachments)
                        )
                        if image_attachments
                        else turn_text
                    )
                    # _resilient_receive reads one turn through receive_response()
                    # (traced by logfire) and survives MessageParseError, so
                    # stale events cannot leak into the next turn.
                    event_stream = self._resilient_receive(_persistent_client)
                    logger.info("Persistent client: _resilient_receive() ready")
                except Exception as client_err:
                    logger.warning(
                        "Persistent client failed, falling back to stateless query: %s",
                        client_err,
                    )
                    # Log stderr lines captured so far
                    if _stderr_lines:
                        logger.warning(
                            "CLI stderr during persistent client failure:\n%s",
                            "\n".join(_stderr_lines),
                        )
                    # Disconnect the broken client (dropping it without that
                    # leaked its subprocess) so the next call creates a fresh
                    # one. A failed connect never reached the slot, so there is
                    # nothing more to drop then. This run is falling back to
                    # stateless: release the lease and the ownership flag so the
                    # finally/except teardown below cannot misfire.
                    if _persistent_client is not None and self._client is _persistent_client:
                        self._client = None
                        self._client_options_key = None
                        self._client_session_key = None
                        await self._discard_client(_persistent_client)
                    if self._lease_token is _run_token:
                        self._client_in_use = False
                        self._lease_token = None
                    acquired_lease = False
                    _persistent_client = None
                    # The stateless query below uses the same skills dir; this
                    # run still holds its reference until the finally.

            if event_stream is None:
                logger.info("Starting stateless query (reason: _client_in_use was True)")
                if image_attachments:
                    # The one place an attached image genuinely CANNOT ride. The
                    # SDK docs are explicit that single-message input "does NOT
                    # support: Direct image attachments in messages", so there is
                    # no payload shape that would work here — unlike the
                    # persistent send above, which was a wiring gap and is fixed.
                    #
                    # Logged rather than silent because the user-visible result is
                    # a model that says it can see the filename and not the
                    # pixels, and every other cause of that looks identical from
                    # the outside. The turn still runs: the attachments block
                    # names the file, so the model knows one arrived.
                    #
                    # Reachable on three routes, all of which force this path: a
                    # native-resume turn, a sibling run holding the client lease,
                    # and a turn carrying per-entity skills. A resume turn could
                    # in principle keep its images by driving a FRESH persistent
                    # client with ``resume`` in its options (what the supervised
                    # build does) instead of a stateless query — that is a
                    # dispatch change, not a payload one, and is left to its own
                    # PR.
                    logger.warning(
                        "stateless query cannot carry image attachments; "
                        "%d image(s) dropped for this turn "
                        "(resume_active=%s, client_in_use=%s, skills=%s)",
                        len(image_attachments),
                        _resume_active,
                        self._client_in_use,
                        bool(skill_names),
                    )
                # A stateless launch holds nothing, so it gets the full history
                # in the prompt text; a native-resume launch gets none (its CLI
                # session carries the conversation).
                event_stream = self._resilient_query(
                    prompt=self._turn_query_text(
                        None,
                        message,
                        history=None if _resume_active else history,
                        turn_context=turn_context,
                    ),
                    options=options,
                )

            # State tracking for StreamEvent deduplication
            _streamed_via_events = False
            _event_count = 0
            _saw_result = False  # Track if ResultMessage was consumed
            # The model that actually answered (from AssistantMessage.model) —
            # feeds token_usage's ``model`` when the CLI auto-selected.
            _last_seen_model: str | None = None
            # feat/session-supervisor SS-1: emit the native session id at most
            # once per run (from the SDK's turn-1 init/system message). Gated on
            # an opted-in ``session_handle`` so the legacy stream is byte-identical.
            _session_id_emitted = False
            # tool_use_id → MCP tool id. The SDK's ServerToolResultBlock carries
            # only ``tool_use_id`` (no name); the AssistantMessage's resolved
            # tool_use carries the id+name. Correlate so the loop's tool_result
            # name-match pops the right pending entry (and the UI shows the real
            # tool, not a fallback).
            _server_tool_names: dict[str, str] = {}
            # Text of an assistant message the CLI synthesized for an API error
            # (``AssistantMessage.error`` set). It is not a reply: it is held back
            # and reported once, as an error, with the result.
            _api_error_text: str | None = None
            _error_emitted = False

            # Stream responses — release the persistent client guard when done
            try:
                async for event in event_stream:
                    _event_count += 1
                    if _event_count <= 3:
                        logger.info(
                            "SDK event #%d: type=%s",
                            _event_count,
                            type(event).__name__,
                        )
                    if _run_state.stopped:
                        logger.info("🛑 Stop requested for this run, breaking stream")
                        break

                    if event is _STATELESS_STREAM_CUT:
                        yield AgentEvent(
                            type="error",
                            content=(
                                "The reply was cut off: the Claude CLI sent a message "
                                "this SDK could not read. Please try again."
                            ),
                        )
                        _error_emitted = True
                        continue

                    # Handle different message types using isinstance checks

                    # ========== StreamEvent - token-by-token streaming ==========
                    if self._StreamEvent and isinstance(event, self._StreamEvent):
                        raw = getattr(event, "event", None) or {}
                        event_type = raw.get("type", "")
                        delta = raw.get("delta", {})

                        if event_type == "content_block_delta":
                            if "text" in delta:
                                yield AgentEvent(type="message", content=delta["text"])
                                _streamed_via_events = True
                            elif "thinking" in delta:
                                yield AgentEvent(type="thinking", content=delta["thinking"])
                        elif event_type == "content_block_start":
                            cb = raw.get("content_block", {})
                            if cb.get("type") == "tool_use":
                                tool_name = cb.get("name", "unknown")
                                # PROVISIONAL announcement. ``content_block_start``
                                # opens the block before a single argument fragment
                                # has streamed, so the name is known here and the
                                # input is not. Emit anyway — a prompt "tool
                                # started" indicator is the whole reason this
                                # branch exists — and flag ``input_pending`` so a
                                # consumer can tell the empty ``input`` is a
                                # placeholder that the AssistantMessage branch
                                # below supersedes with the real arguments.
                                yield AgentEvent(
                                    type="tool_use",
                                    content=f"Using {tool_name}...",
                                    metadata={
                                        "name": tool_name,
                                        "input": {},
                                        "input_pending": True,
                                    },
                                )
                        elif event_type == "content_block_stop":
                            if getattr(event, "_block_type", None) == "thinking":
                                yield AgentEvent(type="thinking_done", content="")
                        continue

                    # ========== SystemMessage - metadata ==========
                    if self._SystemMessage and isinstance(event, self._SystemMessage):
                        subtype = getattr(event, "subtype", "")
                        # feat/session-supervisor SS-1: the SDK's init/system
                        # message carries the native ``session_id`` in its
                        # ``data`` dict. When the caller opted into a
                        # ``session_handle``, capture it on turn 1 and surface it
                        # ONCE as a ``session_id`` AgentEvent (mirroring the
                        # ``token_usage`` metadata event) so the controller can
                        # persist it for a later ``resume`` turn (SS-3). Gated on
                        # the handle so the legacy stream stays byte-identical.
                        if session_handle is not None and not _session_id_emitted:
                            _data = getattr(event, "data", None)
                            _sid = _data.get("session_id") if isinstance(_data, dict) else None
                            if _sid:
                                _session_id_emitted = True
                                logger.info(
                                    "session_id captured from init SystemMessage (id=%s)",
                                    _sid,
                                )
                                yield AgentEvent(
                                    type="session_id",
                                    content="",
                                    metadata={
                                        "session_id": _sid,
                                        "backend": "claude_agent_sdk",
                                    },
                                )
                        logger.debug(f"SystemMessage: {subtype}")
                        continue

                    # ========== UserMessage - extract media from tool results ==========
                    if self._UserMessage and isinstance(event, self._UserMessage):
                        # UserMessages in multi-turn SDK flow contain ToolResultBlocks
                        # with the raw output of tool calls. Bash results are a plain
                        # str; MCP-server tool results ride as a LIST OF DICTS
                        # (``[{"type": "text", "text": ...}]``) — the exact shape the
                        # CLI emits for ``mcp__pocketpaw_studio__build_studio_flow``.
                        # ``_mcp_result_text`` unwraps str/list/dict so a tool_result
                        # is NEVER dropped for an unexpected wrapper.
                        if hasattr(event, "content") and isinstance(event.content, list):
                            for block in event.content:
                                if self._ToolResultBlock and isinstance(
                                    block, self._ToolResultBlock
                                ):
                                    _use_id = getattr(block, "tool_use_id", "") or ""
                                    _t_event = self._tool_result_event(
                                        getattr(block, "content", None),
                                        _use_id,
                                        _server_tool_names.get(_use_id, "bash"),
                                    )
                                    if _t_event is not None:
                                        yield _t_event
                                    continue
                                # MCP-server tool results (SDK >= 0.1.5x surface
                                # these as ServerToolResultBlock, which is NOT a
                                # ToolResultBlock subclass and was previously
                                # dropped — so MCP tool calls never emitted a
                                # tool_result event and the loop could not fan
                                # the result to a dedicated SystemEvent. This is
                                # the pipeline that powers agent-built /studio
                                # flows (build_studio_flow) and pocket creation
                                # on the default claude_agent_sdk backend.)
                                if self._ServerToolResultBlock and isinstance(
                                    block, self._ServerToolResultBlock
                                ):
                                    _use_id = getattr(block, "tool_use_id", "") or ""
                                    _t_event = self._tool_result_event(
                                        getattr(block, "content", None),
                                        _use_id,
                                        _server_tool_names.get(_use_id, "mcp_server"),
                                    )
                                    if _t_event is not None:
                                        yield _t_event
                        logger.debug("UserMessage processed")
                        continue

                    # ========== AssistantMessage - main content ==========
                    if self._AssistantMessage and isinstance(event, self._AssistantMessage):
                        # Remember the model that actually answered — when the
                        # CLI auto-selects (no explicit model option), this is
                        # the only truthful source for token_usage's ``model``.
                        _msg_model = getattr(event, "model", None)
                        if isinstance(_msg_model, str) and _msg_model:
                            _last_seen_model = _msg_model
                        if getattr(event, "error", None):
                            # The CLI's stand-in reply for a failed API call
                            # ("API Error: 400 …"). Never the assistant's answer:
                            # emitting it put the raw error in the reply AND
                            # persisted it as the message.
                            _api_error_text = self._extract_text_from_message(event) or str(
                                event.error
                            )
                            logger.warning("SDK API error message: %s", _api_error_text)
                            _streamed_via_events = False
                            continue
                        if not _streamed_via_events:
                            text = self._extract_text_from_message(event)
                            if text:
                                yield AgentEvent(type="message", content=text)

                        # RESOLVED emission. The completed message carries the
                        # SDK's fully assembled ``input``, and this is the only
                        # place the real arguments exist — the streamed
                        # announcement above never has them. It is emitted
                        # UNCONDITIONALLY: it used to be skipped for any tool the
                        # streaming branch had already named, which on a streamed
                        # turn is every tool, so consumers only ever saw
                        # ``input={}``. A streamed call therefore surfaces twice
                        # (provisional, then resolved) — correct, because consumers
                        # REPLACE a tool's status line rather than append to it. On
                        # the non-streaming path (no ``_StreamEvent``, so no
                        # ``include_partial_messages``) this branch is the only
                        # emitter and one call still yields exactly one event.
                        tools = self._extract_tool_info(event)
                        for tool in tools:
                            logger.info(f"🔧 Tool: {tool['name']}")
                            # Correlate the MCP tool_use_id → tool id so the
                            # later ServerToolResultBlock (which carries only
                            # the id) resolves to its real name.
                            _tid = tool.get("id")
                            if _tid:
                                _server_tool_names[_tid] = tool["name"]
                            yield AgentEvent(
                                type="tool_use",
                                content=f"Using {tool['name']}...",
                                metadata={
                                    "name": tool["name"],
                                    "input": tool["input"],
                                    "input_pending": False,
                                },
                            )

                        # MCP (advisor) tool results ride INSIDE AssistantMessage
                        # content as ``ServerToolResultBlock`` (message_parser.py
                        # maps ``advisor_tool_result`` there). Emit a tool_result
                        # event so the loop's detector (``_publish_studio_flow_event``
                        # / ``_publish_pocket_event``) can fan the payload to a
                        # dedicated SystemEvent. Without this, an MCP tool call on
                        # the default SDK backend silently produced no result event
                        # — the canvas never materialised the graph.
                        _am_content = getattr(event, "content", None)
                        if _am_content and isinstance(_am_content, list):
                            for _srv_block in _am_content:
                                if not (
                                    self._ServerToolResultBlock
                                    and isinstance(_srv_block, self._ServerToolResultBlock)
                                ):
                                    continue
                                _use_id = getattr(_srv_block, "tool_use_id", "") or ""
                                _t_event = self._tool_result_event(
                                    getattr(_srv_block, "content", None),
                                    _use_id,
                                    _server_tool_names.get(_use_id, "mcp_server"),
                                )
                                if _t_event is not None:
                                    yield _t_event

                        _streamed_via_events = False
                        continue

                    # ========== ResultMessage - final result ==========
                    if self._ResultMessage and isinstance(event, self._ResultMessage):
                        _saw_result = True
                        # feat/warm-reuse fix: capture the native session_id from the
                        # ResultMessage as a ROBUST FALLBACK. SS-1 captured it from the
                        # init SystemMessage's ``data["session_id"]`` — that fired for
                        # the persistent v1 path but NOT for the leased supervised-fresh
                        # path (code-identical connect->query->receive, but the init's
                        # session_id doesn't surface at runtime on the fresh client), so
                        # ``owns_capture`` stayed True forever and WARM reuse / native
                        # resume never engaged. The ``ResultMessage`` ALWAYS carries the
                        # native ``session_id`` (types.py: a direct str field) and is the
                        # terminal message every completed run processes, so capturing it
                        # here guarantees turn-1 capture. Still gated on the handle +
                        # emit-once, so the legacy stream stays byte-identical and no
                        # double-emit if the SystemMessage already surfaced it.
                        if session_handle is not None and not _session_id_emitted:
                            _rsid = getattr(event, "session_id", None)
                            if _rsid:
                                _session_id_emitted = True
                                logger.info(
                                    "session_id captured from ResultMessage (fallback) (id=%s)",
                                    _rsid,
                                )
                                yield AgentEvent(
                                    type="session_id",
                                    content="",
                                    metadata={
                                        "session_id": _rsid,
                                        "backend": "claude_agent_sdk",
                                    },
                                )
                        is_error = getattr(event, "is_error", False)
                        result = getattr(event, "result", "")

                        # Extract token usage from ResultMessage
                        # Per SDK docs: ResultMessage has total_cost_usd and usage dict
                        total_cost = getattr(event, "total_cost_usd", None)
                        usage = getattr(event, "usage", None) or {}
                        if isinstance(usage, dict) and (usage or total_cost):
                            # Report the model that ACTUALLY ran, not the
                            # request option: prefer the ResultMessage's
                            # modelUsage keys (the CLI's own accounting),
                            # then the last AssistantMessage's model, then
                            # the explicit option. The old hard fallback
                            # "claude" hid the auto-selected model from the
                            # UI's response-meta line.
                            _model_usage = getattr(event, "modelUsage", None) or getattr(
                                event, "model_usage", None
                            )
                            if isinstance(_model_usage, dict) and _model_usage:
                                _model_name = next(iter(_model_usage.keys()))
                            else:
                                _model_name = (
                                    _last_seen_model or options_kwargs.get("model") or "claude"
                                )
                            # MCG-11 — read prompt-cache effectiveness off the
                            # SDK usage via the universal helper so the margin
                            # from the byte-stable cached prefix (site/pocket-gen)
                            # is MEASURABLE: hit-rate + est. input-token-equivalents
                            # saved, surfaced to metering alongside the raw counts.
                            from pocketpaw.llm.caching import report_savings

                            savings = report_savings(usage)
                            if savings.cache_read_tokens or savings.cache_write_tokens:
                                logger.info(
                                    "[claude_sdk] prompt-cache: read=%d write=%d "
                                    "hit_rate=%.1f%% est_saved=%.0f input-tok-equiv",
                                    savings.cache_read_tokens,
                                    savings.cache_write_tokens,
                                    savings.hit_rate * 100,
                                    savings.est_tokens_saved,
                                )
                            yield AgentEvent(
                                type="token_usage",
                                content="",
                                metadata={
                                    "input_tokens": usage.get("input_tokens", 0),
                                    "output_tokens": usage.get("output_tokens", 0),
                                    "cached_input_tokens": usage.get("cache_read_input_tokens", 0)
                                    + usage.get("cache_creation_input_tokens", 0),
                                    # Structured cache telemetry (MCG-11) — metering
                                    # can attribute the margin without re-parsing.
                                    "cache_read_tokens": savings.cache_read_tokens,
                                    "cache_write_tokens": savings.cache_write_tokens,
                                    "cache_hit_rate": savings.hit_rate,
                                    "cache_est_tokens_saved": savings.est_tokens_saved,
                                    "total_cost_usd": total_cost,
                                    "model": _model_name
                                    if isinstance(_model_name, str)
                                    else "claude",
                                    "backend": "claude_agent_sdk",
                                },
                            )

                        if is_error:
                            logger.error(
                                "ResultMessage error (subtype=%s): %s",
                                getattr(event, "subtype", ""),
                                result,
                            )
                            if not _error_emitted:
                                _error_emitted = True
                                yield AgentEvent(
                                    type="error",
                                    content=_result_error_text(
                                        event, max_turns=options_kwargs.get("max_turns")
                                    ),
                                )
                        elif _api_error_text and not _error_emitted:
                            _error_emitted = True
                            yield AgentEvent(
                                type="error",
                                content=_cli_too_old_message(_api_error_text) or _api_error_text,
                            )
                        else:
                            logger.debug(f"ResultMessage: {str(result)[:100]}...")
                        continue

                    # ========== Unknown event type - log it ==========
                    event_class = event.__class__.__name__
                    logger.debug(f"Unknown event type: {event_class}")
            finally:
                # ── Drain remaining events if the main loop exited
                # before consuming the ResultMessage.  For the persistent
                # client, _resilient_receive handles this.  For the
                # stateless path or early-break scenarios (stop flag),
                # we still need to ensure the pipe is clean. ──
                # Only a run that actually acquired the lease may tear down
                # the shared persistent client — a stateless-fallback run does
                # not own it and must leave a sibling's subprocess alone. It
                # tears down ITS client, and clears the backend's slot only if
                # the slot still holds it (after a cleanup() the slot may
                # already belong to the next run).
                if acquired_lease and _persistent_client is not None and not _saw_result:
                    logger.warning(
                        "Main loop exited without ResultMessage — "
                        "destroying persistent client to avoid stale data"
                    )
                    if self._client is _persistent_client:
                        self._client = None
                        self._client_options_key = None
                        self._client_session_key = None
                    await self._discard_client(_persistent_client)

                # A LEASED warm client (supervisor-owned) abandoned before its
                # ResultMessage still has the rest of this reply in its pipe, and
                # the next turn would read that tail as its own answer. The
                # backend may not disconnect it, so it interrupts it and poisons
                # the lease's key: no turn can match it again, and the next turn
                # builds fresh and rebinds the slot (which tears this one down).
                if _warm_lease is not None and not _saw_result:
                    logger.warning(
                        "Leased warm client abandoned mid-reply — interrupting "
                        "and retiring it so the next turn cannot read its tail"
                    )
                    _warm_lease.options_key = "retired:" + _warm_lease.options_key
                    try:
                        await asyncio.wait_for(_warm_lease.client.interrupt(), 5)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("leased client interrupt failed: %s", exc)

                # Only release the lease if this run acquired it. Clearing it
                # unconditionally would steal a sibling persistent run's lease.
                if acquired_lease and self._lease_token is _run_token:
                    self._client_in_use = False
                    self._lease_token = None
                logger.info(
                    "SDK stream finished: %d events, _client_in_use=%s",
                    _event_count,
                    self._client_in_use,
                )

                # ── Close the inner async generator LAST. ──
                # ``_resilient_receive`` / ``_resilient_query`` spawn
                # background ``asend`` tasks under the hood; without
                # ``aclose()`` those tasks linger in the loop's pending
                # set until GC, surfacing as
                # ``Task exception was never retrieved`` +
                # ``StopAsyncIteration`` log noise on every turn (most
                # visible right after the soul-mutation hook fires).
                #
                # Order matters: aclose runs AFTER the drain decision
                # has read ``_saw_result`` so closing the generator
                # cannot influence that branch. Idempotent + safe on a
                # generator that already exited cleanly.
                close = getattr(event_stream, "aclose", None)
                if close is not None:
                    try:
                        await close()
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("event_stream aclose error (non-fatal): %s", exc)

            yield AgentEvent(type="done", content="")

        except Exception as e:
            error_msg = str(e)

            # ── Detect Bun/subprocess crash and auto-retry once ──
            # The bundled claude.exe uses Bun, which can crash on Windows
            # with "switch on corrupt value" (exit code 3).
            stderr_text = "\n".join(_stderr_lines) if _stderr_lines else ""
            _is_bun_crash = "exit code" in error_msg.lower() and any(
                hint in stderr_text.lower()
                for hint in ["bun has crashed", "panic", "switch on corrupt value"]
            )

            # Clear client on any error — but only if THIS run owned it.
            # A non-owning run (stateless fallback, or a failure before
            # lease acquisition) must not destroy a sibling persistent run's
            # subprocess or release its lease on the error path.
            if acquired_lease:
                if _persistent_client is not None and self._client is _persistent_client:
                    self._client = None
                    self._client_options_key = None
                    self._client_session_key = None
                await self._discard_client(_persistent_client)
                if self._lease_token is _run_token:
                    self._client_in_use = False
                    self._lease_token = None

            if _is_bun_crash and not getattr(self, "_bun_retry_done", False):
                self._bun_retry_done = True
                logger.warning(
                    "Bun runtime crashed — retrying with fresh client (stderr: %s)",
                    stderr_text[:200],
                )
                yield AgentEvent(
                    type="status",
                    content="Runtime crashed, retrying with a fresh process...",
                )
                await asyncio.sleep(1)
                # Lease state is consistent before the recursive retry, on
                # both branches of the ownership gate above:
                #  - acquired_lease True  → this run owned the persistent
                #    client; the gate already cleared _client and set
                #    _client_in_use=False, so the retry starts on a clean
                #    lease and may take the persistent path itself.
                #  - acquired_lease False → this run never owned the lease
                #    (stateless fallback, or a failure before acquisition);
                #    the gate left _client_in_use untouched, so a sibling
                #    persistent run still holds it. The recursive run() will
                #    correctly see _client_in_use=True and fall back to
                #    stateless again — it cannot steal or double-release the
                #    sibling's lease.
                # The retry is the SAME turn: every parameter is forwarded
                # (``_call_kwargs``), so a turn with a narrowed tool surface,
                # skills, a picked model or images cannot retry wider or
                # different. The one exception is ``warm_client``: the crashed
                # lease is not driven again; with ``on_client_built`` the retry
                # builds fresh and rebinds the slot, otherwise it runs stateless.
                try:
                    async for retry_event in self.run(
                        message, **{**_call_kwargs, "warm_client": None}
                    ):
                        yield retry_event
                finally:
                    self._bun_retry_done = False
                return

            logger.error(f"Claude Agent SDK error: {error_msg}", exc_info=True)

            # Log any stderr captured from the CLI subprocess
            if _stderr_lines:
                logger.error("CLI stderr output:\n%s", "\n".join(_stderr_lines))

            # Provide helpful error messages
            if "CLINotFoundError" in error_msg:
                yield AgentEvent(
                    type="error",
                    content=(
                        "❌ Claude Code CLI not found.\n\n"
                        "**Install Claude Code CLI:**\n"
                        "- Windows: `irm https://claude.ai/install.ps1 | iex`\n"
                        "- macOS/Linux: `curl -fsSL https://claude.ai/install.sh | bash`\n"
                        "- Or: `npm install -g @anthropic-ai/claude-code`\n\n"
                        "Then set your `ANTHROPIC_API_KEY` in **Settings → General**.\n\n"
                        "Or switch to a different backend in **Settings → General** "
                        "(OpenAI Agents, Google ADK, Codex, etc.)."
                    ),
                )
            elif llm is not None:
                yield AgentEvent(
                    type="error",
                    content=llm.format_api_error(e, stderr=stderr_text),
                )
            else:
                # ``_build_options`` raised before binding ``llm`` — fall back to
                # a plain message so the error still surfaces (no UnboundLocalError).
                yield AgentEvent(
                    type="error",
                    content=f"❌ Claude Agent SDK error: {error_msg}",
                )
        finally:
            # feat/warm-reuse WH-1: release the leased warm client's ``busy`` flag
            # (set only on the warm-reuse path) so the supervisor's NEXT turn can
            # drive it again. Done in the OUTER finally so it runs on every exit
            # path — normal completion, error, and the Bun-crash retry ``return``
            # (the recursive retry never carries the lease, so it can't double-set
            # busy). NEVER disconnect the leased client here — the supervisor owns
            # its lifecycle and keeps it warm.
            if _warm_lease is not None:
                _warm_lease.busy = False
            if _one_shot is not None and self._side_standbys is not None:
                self._side_standbys.discard(_one_shot)
            self._active_runs.pop(_run_token, None)
            # Release this run's own reference to the skills plugin dir
            # (entity-rooms A2). The warm-client cache holds its own reference
            # for clients that outlive the run, and the dir is removed only
            # when nobody holds one.
            if run_skills_root is not None:
                from pocketpaw.skills import cleanup_run_skills

                cleanup_run_skills(run_skills_root)

    async def stop(self, session_key: str | None = None) -> None:
        """Stop in-flight runs and disconnect the persistent client.

        With ``session_key`` only that session's runs are stopped, and the warm
        client is interrupted and disconnected only if it belongs to that
        session; other sessions' streams on this backend are left alone. Without
        it (pool teardown, shutdown) every run is stopped and the client released.
        Each run carries its own stop flag, so a run started after this call
        cannot clear the stop for one already unwinding.
        """
        self._stop_flag = True
        for state in self._active_runs.values():
            if session_key is None or state.session_key == session_key:
                state.stopped = True
        if session_key is not None and self._client_session_key != session_key:
            logger.info("🛑 Claude Agent SDK stop requested for session %s", session_key)
            return
        if self._client is not None:
            try:
                await self._client.interrupt()
            except Exception as e:
                logger.debug("Failed to interrupt Claude client: %s", e)
        await self.cleanup()
        logger.info("🛑 Claude Agent SDK stop requested")

    async def get_status(self) -> dict:
        """Get current agent status."""
        ready = self._sdk_available and self._cli_available
        return {
            "backend": "claude_agent_sdk",
            "available": ready,
            "sdk_installed": self._sdk_available,
            "cli_installed": self._cli_available,
            "running": not self._stop_flag,
            # Base (OSS/default) working dir only. The ACTUAL per-run cwd is
            # resolved each turn by ``_resolve_cwd`` — in cloud it's a per-tenant
            # jail, not this base — so labelling it ``base_cwd`` keeps status
            # honest (and avoids resolving here, which would fail closed off-run).
            "base_cwd": str(self._cwd),
            "features": ["Bash", "Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch"]
            if ready
            else [],
        }


# Backward-compat aliases
ClaudeAgentSDK = ClaudeSDKBackend
ClaudeAgentSDKWrapper = ClaudeSDKBackend
