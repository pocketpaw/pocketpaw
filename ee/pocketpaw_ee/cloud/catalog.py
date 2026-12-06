# The command catalog: every ``Command`` (``_core/commands.py``) the MCP doors
# serve, collected from an explicit tuple of entity command modules. No
# import-time registry: adding a module here is the one step that puts its
# commands on the doors. Door adapters ask ``for_door("agent" | "public")``;
# the public door's auth reads ``public_scopes()``. ``_core`` never imports this
# file, so the core stays free of entity imports.

from __future__ import annotations

from pocketpaw_ee.cloud._core.commands import Command
from pocketpaw_ee.cloud.growth import commands as growth
from pocketpaw_ee.cloud.growth.social import commands as growth_social

_MODULES = (growth_social, growth)


def all_commands() -> tuple[Command, ...]:
    return tuple(cmd for module in _MODULES for cmd in module.COMMANDS)


def for_door(door: str) -> tuple[Command, ...]:
    return tuple(cmd for cmd in all_commands() if door in cmd.doors)


def public_scopes() -> frozenset[str]:
    return frozenset(cmd.scope for cmd in for_door("public") if cmd.scope)
