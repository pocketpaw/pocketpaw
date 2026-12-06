# The command catalog core: one declaration per agent-facing action, served on
# every MCP door that lists it.
#
# A ``Command`` declares a tool once: name, title, description, a pydantic
# ``input`` model (``command_schema`` is the one input schema every door shows),
# the async ``run(ctx, body)`` that calls the entity service, the RBAC action, an
# ``effect`` (which sets the MCP hints via ``hints``), the scope and ``Limit`` a
# public door needs, which ``doors`` serve it, a ``summary`` of a result and the
# plain ``errors`` messages. ``__post_init__`` refuses the declarations the
# Global Constraints forbid: an external effect without Instinct approval, a
# ``workspace_id`` input (identity comes from the token or the run context only),
# a public command without a scope, a public write without a limit, a
# description past 600 characters, a name that is not snake_case.
#
# ``run_command`` is the one call path both door adapters use. Order: scope
# (public door only, ``scopes`` given), validate, limit (claimed once, after
# validation so a malformed call spends no quota), run, then CloudError mapping
# into a typed ``Outcome`` (``detail`` carries the CloudError text for the
# agent door only). RBAC is the service's own ``_require_action``; the
# ``rbac`` field is declarative and a test pins that each run reaches it.
#
# Pure on purpose: no claude_agent_sdk, no FastMCP server, no Beanie model, no
# entity import at runtime. ``RequestContext`` (its module loads the User doc)
# and ``DailyMeter`` are type-only imports. Door adapters: ``agent/mcp_servers/_commands.py`` and
# ``cloud/public_mcp/server.py``; the list of commands is ``cloud/catalog.py``.

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import BaseModel, ValidationError

from pocketpaw_ee.cloud._core.errors import CloudError, Forbidden, NotFound

if TYPE_CHECKING:
    from pocketpaw_ee.cloud._core.context import RequestContext
    from pocketpaw_ee.cloud.metering.domain import DailyMeter

logger = logging.getLogger(__name__)

Effect = Literal["read", "write", "destructive", "external"]
MAX_DESCRIPTION = 600
GENERIC_ERROR = "Something went wrong. Try again."
_SNAKE = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")


@dataclass(frozen=True)
class Limit:
    """A public-door abuse limit on the canonical daily meter. ``message`` is
    plain text and may use ``{cap}``; the door appends when to retry."""

    meter: DailyMeter
    cap: int
    window: Literal["hour", "day"]
    subject: Literal["caller", "person", "workspace"]
    message: str


@dataclass(frozen=True, kw_only=True)
class Command:
    name: str
    title: str
    description: str
    input: type[BaseModel]
    run: Callable[[RequestContext, Any], Awaitable[dict]]
    rbac: str
    effect: Effect
    approval: Literal["none", "instinct"] = "none"
    scope: str | None = None
    limit: Limit | None = None
    doors: frozenset[str] = field(default_factory=lambda: frozenset({"agent"}))
    surface: str
    summary: Callable[[dict], str]
    errors: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not _SNAKE.fullmatch(self.name):
            raise ValueError(f"{self.name}: a command name is snake_case")
        if self.effect == "external" and self.approval != "instinct":
            raise ValueError(f"{self.name}: an external effect needs approval='instinct'")
        if "workspace_id" in self.input.model_fields:
            raise ValueError(f"{self.name}: no command takes workspace_id")
        if "public" in self.doors and not self.scope:
            raise ValueError(f"{self.name}: a public command needs a scope")
        if "public" in self.doors and self.effect != "read" and self.limit is None:
            raise ValueError(f"{self.name}: a public write needs a limit")
        if len(self.description) > MAX_DESCRIPTION:
            raise ValueError(f"{self.name}: description over {MAX_DESCRIPTION} characters")


@dataclass(frozen=True)
class Outcome:
    kind: Literal["ok", "denied", "scope", "limited", "invalid", "not_found", "error"]
    data: dict | None = None
    message: str = ""
    code: str | None = None
    needed_scope: str | None = None
    # ``str(CloudError)`` ("code: message") for not_found / denied / error. Safe
    # for the in-process agent; the public door never shows it.
    detail: str | None = None


def hints(effect: Effect) -> ToolAnnotations:
    """All three MCP hints, explicit, from the command's effect."""
    return ToolAnnotations(
        readOnlyHint=effect == "read",
        destructiveHint=effect == "destructive",
        openWorldHint=effect == "external",
    )


def command_schema(cmd: Command) -> dict:
    """The input JSON schema every door shows for ``cmd``."""
    return cmd.input.model_json_schema()


def _invalid(exc: ValidationError) -> str:
    # Locations and messages only: pydantic's own text echoes the input values.
    parts = [
        f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}" for e in exc.errors()
    ]
    return "Invalid arguments: " + "; ".join(parts[:5])


def _message(cmd: Command, exc: CloudError, default: str) -> str:
    return cmd.errors.get(exc.code) or cmd.errors.get(type(exc).__name__) or default


async def run_command(
    cmd: Command,
    ctx: RequestContext,
    args: dict,
    *,
    scopes: frozenset[str] | None = None,
    limit_check: Callable[[Limit], Awaitable[str | None]] | None = None,
) -> Outcome:
    """Run ``cmd`` for ``ctx``: scope, validate, limit, run, map errors."""
    if scopes is not None and cmd.scope not in scopes:
        return Outcome(
            "scope",
            message=f"This connection is missing the {cmd.scope} permission.",
            needed_scope=cmd.scope,
        )
    try:
        body = cmd.input.model_validate(args)
    except ValidationError as exc:
        return Outcome("invalid", message=_invalid(exc))
    if cmd.limit is not None and limit_check is not None:
        refusal = await limit_check(cmd.limit)
        if refusal:
            return Outcome("limited", message=refusal)
    try:
        data = await cmd.run(ctx, body)
    except NotFound as exc:
        msg = _message(cmd, exc, "Not found.")
        return Outcome("not_found", message=msg, code=exc.code, detail=str(exc))
    except Forbidden as exc:
        msg = _message(cmd, exc, "You do not have permission to do that.")
        return Outcome("denied", message=msg, code=exc.code, detail=str(exc))
    except CloudError as exc:
        logger.info("command %s failed: %s", cmd.name, exc.code)
        msg = _message(cmd, exc, GENERIC_ERROR)
        return Outcome("error", message=msg, code=exc.code, detail=str(exc))
    except Exception:
        logger.warning("command %s failed", cmd.name, exc_info=True)
        return Outcome("error", message=GENERIC_ERROR)
    return Outcome("ok", data=data)
