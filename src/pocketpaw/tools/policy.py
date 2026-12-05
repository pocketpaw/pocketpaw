"""Tool Policy System — controls which tools are available to agent backends.

Profiles define presets of allowed tools. Groups are shorthand for sets of tools.
Explicit allow/deny lists override profiles.

Precedence (highest to lowest):
  1. tools_deny — always wins, blocks even if explicitly allowed
  2. tools_allow — if non-empty, only these tools are available (union with profile)
  3. tool_profile — baseline set of allowed tools

Updated: 2026-05-21 — Added ``is_mcp_server_explicitly_allowed`` so built-in
  in-process MCP servers (e.g. the planner) can be gated as opt-in rather
  than ambient. The opt-in is driven by a dedicated ``mcp_servers_allow``
  frozenset, kept orthogonal to ``tools_allow``: putting an ``mcp:*`` entry
  in ``tools_allow`` would make ``_allowed_set`` non-empty and flip the
  policy into allow-list mode, silently disabling every other tool. Also
  added ``OPT_IN_MCP_SERVERS`` — the single source of truth for which
  in-process servers are opt-in, imported by AgentPool and ClaudeSDKBackend.
  ``SURFACE_SCOPED_MCP_SERVERS`` is the per-surface twin: servers registered
  only when the run's chat surface grants them.

Updated: 2026-08-15 (HTN-2) — a policy carries the ``ToolRegistry`` built under
  it (``_bridged_registry``), so a caller holding an agent can reach that
  agent's OWN live tool instances. Humanized tool narration reads a tool's
  declared phrase off the instance the registry holds rather than constructing
  the tool. The policy is the anchor because its lifetime is already the
  agent's; see the field's comment for why a module-level map would leak.

Inspired by OpenClaw's tool-policy.ts.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tool groups — named sets of related tools
# ---------------------------------------------------------------------------
TOOL_GROUPS: dict[str, list[str]] = {
    "group:fs": ["read_file", "write_file", "edit_file", "list_dir", "directory_tree"],
    "group:shell": ["shell", "run_python"],
    "group:packages": ["install_package"],
    "group:browser": ["browser"],
    "group:memory": ["remember", "recall", "forget"],
    "group:desktop": ["desktop", "system_info"],
    "group:search": ["web_search", "url_extract"],
    "group:skills": ["create_skill", "skill"],
    "group:gmail": ["gmail_search", "gmail_read", "gmail_send"],
    "group:calendar": ["calendar_list", "calendar_create", "calendar_prep"],
    "group:voice": ["text_to_speech", "speech_to_text"],
    "group:research": ["research"],
    "group:delegation": ["delegate_claude_code", "delegate_to_a2a_agent", "ask_teammate"],
    "group:drive": ["drive_list", "drive_download", "drive_upload", "drive_share"],
    "group:docs": ["docs_read", "docs_create", "docs_search"],
    "group:spotify": [
        "spotify_search",
        "spotify_now_playing",
        "spotify_playback",
        "spotify_playlist",
    ],
    "group:media": ["image_generate", "ocr", "deliver_artifact"],
    "group:translate": ["translate"],
    "group:reddit": ["reddit_search", "reddit_read", "reddit_trending"],
    # Zero-config capability tools — no API key required.
    "group:knowledge": ["weather", "wiki", "currency"],
    "group:sessions": [
        "new_session",
        "list_sessions",
        "switch_session",
        "clear_session",
        "rename_session",
        "delete_session",
    ],
    "group:explorer": ["open_in_explorer"],
    "group:discord": ["discord_cli"],
    "group:mcp": [],  # Placeholder — MCP tools are dynamic per server
}

# ---------------------------------------------------------------------------
# Built-in profiles — from minimal to full
# ---------------------------------------------------------------------------
TOOL_PROFILES: dict[str, dict] = {
    "minimal": {
        "allow": ["group:memory", "group:sessions", "group:explorer"],
    },
    "coding": {
        "allow": ["group:fs", "group:shell", "group:packages", "group:memory", "group:explorer"],
    },
    "full": {},  # No restrictions — everything allowed
}

# ---------------------------------------------------------------------------
# Opt-in in-process MCP servers
# ---------------------------------------------------------------------------
# Built-in in-process MCP servers that are opt-in, not ambient. Every other
# in-process server registers under allow-by-default policy; a server named
# here registers only when the agent's tool policy explicitly opts in via
# ``is_mcp_server_explicitly_allowed`` (backed by ``mcp_servers_allow``).
#
# Single source of truth for the opt-in set. ``AgentPool._build`` reads it to
# turn a cloud agent's ``tools`` entries into ``mcp_servers_allow``, and
# ``ClaudeSDKBackend`` reads it to gate both server registration and the tool
# allowlist. A new opt-in server is added here once.
#
# ``pocketpaw_planner`` hosts Mission Control's ``plan_project`` and stays
# opt-in — most cloud agents never plan a project and the schema is dead
# weight in their context. Cloud agents opt in by listing the bare token
# ``pocketpaw_planner`` in their ``config.tools`` field; ``AgentPool._build``
# turns that into a ``ToolPolicy.mcp_servers_allow`` entry.
#
# The sibling ``pocketpaw_pocket_planner`` server (hosting ``plan_pocket``,
# the pocket-create planning tool) is intentionally NOT in this set — it
# must be ambient so the bundled ``pocketpaw-pocket-planner`` skill can
# call it on a cloud agent that has never explicitly opted into anything.
# The two were briefly hosted on a single server during the
# feat/pocket-planner-skill MVP; PR #1223 R2 split them back apart so each
# tool gets the policy regime it actually needs. See
# ``ee/pocketpaw_ee/agent/mcp_servers/planner.py`` for the split.
OPT_IN_MCP_SERVERS: frozenset[str] = frozenset({"pocketpaw_planner"})

# In-process MCP servers registered ONLY on a run whose chat surface grants
# them: the run's ``allow_sdk_tools`` (``SurfaceProfile.allowed_sdk_tools``)
# names at least one of the server's tool ids. Per-SURFACE, where
# ``OPT_IN_MCP_SERVERS`` is per-AGENT. Every other run neither registers the
# server nor offers its tools, so a single-page toolset costs the other chats
# nothing. ``pocketpaw_lens`` (agent-health reads) is granted by the
# ``agent_health`` surface.
SURFACE_SCOPED_MCP_SERVERS: frozenset[str] = frozenset({"pocketpaw_lens"})


def _mcp_server_name(tool_id: str) -> str:
    parts = tool_id.split("__")
    return parts[1] if len(parts) >= 2 and parts[0] == "mcp" else ""


def ungranted_surface_servers(granted_tool_ids: frozenset[str]) -> frozenset[str]:
    """The surface-scoped servers ``granted_tool_ids`` does not grant."""
    granted = {_mcp_server_name(t) for t in granted_tool_ids}
    return SURFACE_SCOPED_MCP_SERVERS - granted


def surface_scoped_tool_deny(granted_tool_ids: frozenset[str]) -> frozenset[str]:
    """Tool ids of every surface-scoped server this run's surface does not grant.

    Read from the ``pocketpaw.mcp_servers`` providers' ``tool_ids()``, so a
    backend can subtract them through its existing deny path. Empty when every
    scoped server is granted or none is installed (OSS)."""
    off = ungranted_surface_servers(granted_tool_ids)
    if not off:
        return frozenset()
    from pocketpaw._registry import providers

    ids: set[str] = set()
    for provider in providers("pocketpaw.mcp_servers"):
        try:
            ids.update(t for t in provider.tool_ids() if _mcp_server_name(t) in off)
        except Exception:  # noqa: BLE001 — a broken provider is skipped, as in the backends
            continue
    return frozenset(ids)


class ToolPolicy:
    """Evaluates whether a tool is allowed based on profile + allow/deny lists."""

    def __init__(
        self,
        profile: str = "full",
        allow: Sequence[str] | None = None,
        deny: Sequence[str] | None = None,
        mcp_servers_allow: frozenset[str] | None = None,
    ):
        self.profile = profile
        self._allow_raw = list(allow) if allow else []
        self._deny_raw = list(deny) if deny else []

        # Built-in in-process MCP servers opted in for this policy. Kept
        # separate from ``allow`` on purpose: an ``mcp:*`` entry in
        # ``allow`` makes ``_allowed_set`` non-empty and flips the policy
        # into allow-list mode, silently disabling every other tool. This
        # frozenset is read only by ``is_mcp_server_explicitly_allowed``.
        self._mcp_servers_allow: frozenset[str] = mcp_servers_allow or frozenset()

        # Pre-resolve for fast lookups
        self._allowed_set = self._resolve()
        self._denied_set = self._expand_names(self._deny_raw)

        # The ToolRegistry built under this policy, attached by
        # ``agents.tool_bridge._build_tool_registry`` and read back through
        # ``agents.tool_bridge.narration_registry_for``. Declared here so it is
        # a field of the object rather than an attribute that appears from
        # another module, and typed loosely because ``ToolRegistry`` imports
        # this module — naming the type here would be a cycle.
        #
        # This is where the registry's LIFETIME comes from: it is exactly this
        # policy's, which is the agent's. The pool evicts an idle
        # ``AgentInstance``, the backend and its policy go, and the registry and
        # its tool instances go with them. Holding it in a module-level map
        # instead would leak — the registry references this policy, so a
        # weak-keyed entry would keep its own key alive forever.
        self._bridged_registry: Any = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def is_tool_allowed(self, tool_name: str) -> bool:
        """Return True if *tool_name* passes the policy."""
        # Deny always wins
        if tool_name in self._denied_set:
            logger.debug("Tool '%s' blocked by deny list", tool_name)
            return False

        # If the profile is 'full' and there's no explicit allow list,
        # everything not denied is allowed.
        if not self._allowed_set:
            return True

        allowed = tool_name in self._allowed_set
        if not allowed:
            logger.debug("Tool '%s' not in allowed set", tool_name)
        return allowed

    def filter_tool_names(self, names: Sequence[str]) -> list[str]:
        """Return only the names that pass the policy."""
        return [n for n in names if self.is_tool_allowed(n)]

    def is_mcp_server_allowed(self, server_name: str) -> bool:
        """Return True if an MCP server is allowed by the policy.

        MCP servers use the naming convention ``mcp:<server>:*``.
        A server is blocked if:
        - ``mcp:<server>:*`` or ``group:mcp`` is in the deny list
        A server is allowed if:
        - the profile is 'full' and there's no explicit allow list, OR
        - ``mcp:<server>:*`` or ``group:mcp`` is in the allow/profile set
        """
        wildcard = f"mcp:{server_name}:*"
        # Check deny
        if wildcard in self._denied_set or "group:mcp" in self._denied_set:
            logger.debug("MCP server '%s' blocked by deny list", server_name)
            return False
        # Full profile with no allow list → permit all
        if not self._allowed_set:
            return True
        # Check allow
        if wildcard in self._allowed_set or "group:mcp" in self._allowed_set:
            return True
        logger.debug("MCP server '%s' not in allowed set", server_name)
        return False

    def is_mcp_server_explicitly_allowed(self, server_name: str) -> bool:
        """Return True only when an MCP server is *explicitly* opted in.

        Unlike :meth:`is_mcp_server_allowed`, this does NOT treat the
        allow-by-default fallthrough as permission. It returns True only
        when ``server_name`` is in the dedicated ``mcp_servers_allow``
        frozenset passed to the constructor. ``tools_allow`` is never
        consulted here — see ``__init__`` for why the two are orthogonal.
        Deny still wins.

        Use this to gate built-in in-process MCP servers that must be
        opt-in rather than ambient on every agent run (e.g. the planner).
        """
        wildcard = f"mcp:{server_name}:*"
        # Deny always wins.
        if wildcard in self._denied_set or "group:mcp" in self._denied_set:
            return False
        return server_name in self._mcp_servers_allow

    def is_mcp_tool_allowed(self, server_name: str, tool_name: str) -> bool:
        """Return True if a specific MCP tool is allowed.

        Checks ``mcp:<server>:<tool>``, ``mcp:<server>:*``, and ``group:mcp``.
        """
        specific = f"mcp:{server_name}:{tool_name}"
        wildcard = f"mcp:{server_name}:*"
        # Check deny (specific first, then wildcard, then group)
        if (
            specific in self._denied_set
            or wildcard in self._denied_set
            or "group:mcp" in self._denied_set
        ):
            return False
        # Full profile with no allow list → permit all
        if not self._allowed_set:
            return True
        return (
            specific in self._allowed_set
            or wildcard in self._allowed_set
            or "group:mcp" in self._allowed_set
        )

    # ------------------------------------------------------------------
    # Resolution helpers
    # ------------------------------------------------------------------

    @staticmethod
    def resolve_profile(profile_name: str) -> set[str]:
        """Expand a profile name into a concrete set of tool names.

        Returns an empty set for the 'full' profile (meaning no restrictions).
        Raises ValueError for unknown profiles.
        """
        if profile_name not in TOOL_PROFILES:
            raise ValueError(
                f"Unknown tool profile '{profile_name}'. Available: {', '.join(TOOL_PROFILES)}"
            )
        cfg = TOOL_PROFILES[profile_name]
        raw = cfg.get("allow", [])
        return ToolPolicy._expand_names(raw)

    @staticmethod
    def _expand_names(raw: Sequence[str]) -> set[str]:
        """Expand a list that may contain group references into tool names.

        Dynamic groups (like ``group:mcp``) with empty tool lists are kept
        as sentinel values so that ``is_mcp_server_allowed`` can check them.
        """
        result: set[str] = set()
        for item in raw:
            if item.startswith("group:") and item in TOOL_GROUPS:
                members = TOOL_GROUPS[item]
                if members:
                    result.update(members)
                else:
                    # Keep the group sentinel (e.g. group:mcp with no static tools)
                    result.add(item)
            else:
                result.add(item)
        return result

    def _resolve(self) -> set[str]:
        """Build the final allowed set from profile + explicit allow list.

        Raises ValueError when the profile name is not recognised. The
        previous silent fallback to ``set()`` (equivalent to the ``full``
        profile) meant a typo in ``tool_profile`` lifted all restrictions —
        see issue #889.
        """
        profile_set = self.resolve_profile(self.profile)
        explicit = self._expand_names(self._allow_raw)
        return profile_set | explicit
