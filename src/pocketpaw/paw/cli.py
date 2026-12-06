# Paw CLI — Click-based universal entry point for PocketPaw with soul-protocol.
# A console script (`paw` in [project.scripts]). Commands: init, ask, chat, serve,
# status, doctor, os, channels, fabric.
#   * `paw fabric ...` talks HTTP to a running PocketPaw server through the thin
#     PawClient (paw/client.py); base URL / API key from --base-url / --api-key or
#     PAW_BASE_URL / PAW_API_KEY.
#   * `paw os` with no subcommand launches the local dashboard; `paw os login |
#     logout | tools | call` is a thin MCP client of the Paw OS public door, wired
#     here and implemented in paw/os_client.py (base URL from --base-url or
#     PAW_OS_URL).

from __future__ import annotations

import asyncio
import logging
import os
import sys
from pathlib import Path

import click

logger = logging.getLogger(__name__)

# CLI exit commands recognised in the interactive chat loop
_EXIT_COMMANDS: frozenset[str] = frozenset({"exit", "quit", "bye"})


def _run_async(coro):
    """Bridge sync Click commands to async internals. When already inside a running event loop
    (e.g. pytest-asyncio), run the coro in a thread to avoid 'Runner.run() cannot be called
    from a running event loop'."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result()


def _get_console():
    """Lazy-import rich Console."""
    try:
        from rich.console import Console

        return Console()
    except ImportError:
        return None


def _print(message: str, style: str | None = None) -> None:
    """Print with rich if available, plain otherwise."""
    console = _get_console()
    if console and style:
        console.print(message, style=style)
    elif console:
        console.print(message)
    else:
        click.echo(message)


def _check_soul_protocol() -> bool:
    """Check if soul-protocol is installed."""
    try:
        import soul_protocol  # noqa: F401

        return True
    except ImportError:
        return False


# ---------------------------------------------------------------------------
# Main group
# ---------------------------------------------------------------------------


@click.group(invoke_without_command=True)
@click.pass_context
@click.version_option(package_name="pocketpaw", prog_name="paw")
def main(ctx: click.Context) -> None:
    """paw — your AI companion that lives in your project."""
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


# ---------------------------------------------------------------------------
# paw init
# ---------------------------------------------------------------------------


@main.command()
@click.option("--name", "-n", default=None, help="Name for the soul (default: Paw)")
@click.option("--provider", "-p", default=None, help="LLM provider: claude, openai, ollama, none")
@click.option("--scan/--no-scan", default=True, help="Scan project on init (default: yes)")
def init(name: str | None, provider: str | None, scan: bool) -> None:
    """Initialize paw in the current project directory."""
    if not _check_soul_protocol():
        _print(
            "soul-protocol is not installed. Install with:\n  pip install pocketpaw[soul]",
            style="bold red",
        )
        raise SystemExit(1)

    _run_async(_init_async(name, provider, scan))


async def _init_async(name: str | None, provider: str | None, scan: bool) -> None:
    """Async implementation of paw init."""

    from pocketpaw.paw.config import PawConfig

    project_root = Path.cwd()
    config = PawConfig.load(project_root)

    if name:
        config.soul_name = name
    if provider:
        config.provider = provider

    # Ensure .paw directory
    config.paw_dir.mkdir(parents=True, exist_ok=True)

    _print(f"\nInitializing paw in {project_root}", style="bold cyan")
    _print(f"  Soul name: {config.soul_name}", style="dim")
    _print(f"  Provider:  {config.provider}", style="dim")

    # Birth the soul
    from soul_protocol import Soul

    soul_path = config.soul_path or config.default_soul_path
    if soul_path.exists():
        _print(f"\n  Soul already exists at {soul_path}", style="yellow")
        soul = await Soul.awaken(soul_path)
    else:
        _print(f"\n  Birthing soul: {config.soul_name}...", style="green")
        soul = await Soul.birth(
            name=config.soul_name,
            archetype="Project Assistant",
            persona=f"I am {config.soul_name}, the resident AI for this project.",
        )
        soul_path.parent.mkdir(parents=True, exist_ok=True)
        await soul.save(soul_path)
        _print(f"  Soul saved to {soul_path}", style="green")

    # Write paw.yaml config
    yaml_path = project_root / "paw.yaml"
    if not yaml_path.exists():
        yaml_content = (
            f"# Paw configuration\n"
            f"soul_name: {config.soul_name}\n"
            f"provider: {config.provider}\n"
            f"soul_path: {soul_path}\n"
        )
        yaml_path.write_text(yaml_content)
        _print(f"  Config written to {yaml_path}", style="green")

    # Scan project
    if scan:
        _print("\n  Scanning project...", style="cyan")
        from pocketpaw.paw.scan import heuristic_scan

        await heuristic_scan(project_root, soul)
        await soul.save(soul_path)
        _print("  Scan complete. Soul updated with project knowledge.", style="green")

    _print("\n  paw is ready. Try: paw ask 'what is this project?'\n", style="bold green")


# ---------------------------------------------------------------------------
# paw ask
# ---------------------------------------------------------------------------


@main.command()
@click.argument("question")
def ask(question: str) -> None:
    """Ask paw a one-shot question about your project."""
    if not _check_soul_protocol():
        _print("soul-protocol is not installed. Run: pip install pocketpaw[soul]", style="red")
        raise SystemExit(1)

    _run_async(_ask_async(question))


async def _ask_async(question: str) -> None:
    """Async implementation of paw ask."""
    from pocketpaw.paw.agent import get_paw_agent

    try:
        agent = await get_paw_agent()
    except Exception as e:
        _print(f"Failed to initialize paw: {e}", style="red")
        _print("Run 'paw init' first to set up your project.", style="dim")
        raise SystemExit(1)

    # Recall relevant memories
    memories = await agent.bridge.recall(question, limit=5)
    context_parts = []
    if memories:
        context_parts.append("Relevant memories:\n" + "\n".join(f"- {m}" for m in memories))

    # Get bootstrap context
    bootstrap = await agent.bootstrap_provider.get_context()
    system_prompt = bootstrap.to_system_prompt()

    if context_parts:
        system_prompt += "\n\n" + "\n".join(context_parts)

    # For now, print the system prompt context and note that full agent routing
    # requires provider-specific wiring
    _print(f"\n[{agent.config.soul_name}]", style="bold cyan")

    if agent.config.provider == "none":
        _print(
            "Provider is set to 'none'. Showing recalled memories only:\n",
            style="dim",
        )
        if memories:
            for m in memories:
                _print(f"  - {m}")
        else:
            _print("  No relevant memories found. Run 'paw init --scan' first.", style="dim")
        return

    # Use PocketPaw's agent router for the actual query
    try:
        from pocketpaw.agents.router import AgentRouter
        from pocketpaw.config import get_settings

        settings = get_settings()
        router = AgentRouter(settings)

        response_parts: list[str] = []
        async for event in router.run(question, system_prompt=system_prompt):
            if event.type == "message":
                response_parts.append(event.content)
            elif event.type == "error":
                _print(f"Error: {event.content}", style="red")

        if response_parts:
            _print("".join(response_parts))

        # Observe the interaction
        full_response = "".join(response_parts)
        if full_response:
            await agent.bridge.observe(question, full_response)
            await agent.soul.save(agent.config.soul_path or agent.config.default_soul_path)
    except Exception as e:
        _print(f"Agent error: {e}", style="red")
        _print("Falling back to memory recall only.", style="dim")
        if memories:
            for m in memories:
                _print(f"  - {m}")


# ---------------------------------------------------------------------------
# paw chat
# ---------------------------------------------------------------------------


@main.command()
def chat() -> None:
    """Start an interactive chat session with paw."""
    if not _check_soul_protocol():
        _print("soul-protocol is not installed. Run: pip install pocketpaw[soul]", style="red")
        raise SystemExit(1)

    _run_async(_chat_async())


async def _chat_async() -> None:
    """Async implementation of paw chat REPL."""
    from pocketpaw.paw.agent import get_paw_agent

    try:
        agent = await get_paw_agent()
    except Exception as e:
        _print(f"Failed to initialize paw: {e}", style="red")
        _print("Run 'paw init' first.", style="dim")
        raise SystemExit(1)

    _print(
        f"\n  Chat with {agent.config.soul_name} (type 'exit' or Ctrl+C to quit)\n",
        style="bold cyan",
    )

    try:
        from pocketpaw.agents.router import AgentRouter
        from pocketpaw.config import get_settings

        settings = get_settings()
        router = AgentRouter(settings)
    except Exception:
        router = None

    soul_path = agent.config.soul_path or agent.config.default_soul_path

    while True:
        try:
            user_input = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            _print("\nGoodbye!", style="dim")
            break

        if not user_input:
            continue
        if user_input.lower() in _EXIT_COMMANDS:
            _print("Goodbye!", style="dim")
            break

        # Recall context
        memories = await agent.bridge.recall(user_input, limit=5)
        bootstrap = await agent.bootstrap_provider.get_context()
        system_prompt = bootstrap.to_system_prompt()

        if memories:
            system_prompt += "\n\nRelevant memories:\n" + "\n".join(f"- {m}" for m in memories)

        if router:
            response_parts: list[str] = []
            async for event in router.run(user_input, system_prompt=system_prompt):
                if event.type == "message":
                    response_parts.append(event.content)
                    # Stream to terminal
                    sys.stdout.write(event.content)
                    sys.stdout.flush()
                elif event.type == "error":
                    _print(f"\nError: {event.content}", style="red")

            print()  # newline after streamed response
            full_response = "".join(response_parts)
            if full_response:
                await agent.bridge.observe(user_input, full_response)
        else:
            _print("(No agent backend available — showing memories only)", style="dim")
            if memories:
                for m in memories:
                    _print(f"  - {m}")
            else:
                _print("  No relevant memories found.", style="dim")

    # Save soul state on exit
    try:
        await agent.soul.save(soul_path)
        _print("Soul state saved.", style="dim")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# paw serve
# ---------------------------------------------------------------------------


@main.command()
@click.option("--host", default="127.0.0.1", help="Host to bind (default: 127.0.0.1)")
@click.option("--port", "-p", default=8888, type=int, help="Port to bind (default: 8888)")
def serve(host: str, port: int) -> None:
    """Start MCP server (placeholder — full implementation coming soon)."""
    _print(f"MCP server placeholder — would bind to {host}:{port}", style="yellow")
    _print("Full MCP server integration coming in a future release.", style="dim")


# ---------------------------------------------------------------------------
# paw status
# ---------------------------------------------------------------------------


@main.command()
def status() -> None:
    """Show the soul's current state and project info."""
    if not _check_soul_protocol():
        _print("soul-protocol is not installed.", style="red")
        raise SystemExit(1)

    _run_async(_status_async())


async def _status_async() -> None:
    """Async implementation of paw status."""
    from pocketpaw.paw.agent import get_paw_agent

    try:
        agent = await get_paw_agent()
    except Exception as e:
        _print(f"Not initialized: {e}", style="red")
        _print("Run 'paw init' first.", style="dim")
        raise SystemExit(1)

    config = agent.config
    soul = agent.soul
    state = soul.state

    _print("\n  paw status", style="bold cyan")
    _print(f"  {'─' * 40}")
    _print(f"  Soul:     {config.soul_name}")
    _print(f"  Provider: {config.provider}")
    _print(f"  Project:  {config.project_root}")

    if hasattr(state, "mood"):
        _print(f"  Mood:     {state.mood}")
    if hasattr(state, "energy"):
        _print(f"  Energy:   {state.energy}")
    if hasattr(state, "social_battery"):
        _print(f"  Social:   {state.social_battery}")

    # Show active domains
    if hasattr(soul, "self_model") and soul.self_model:
        try:
            images = soul.self_model.get_active_self_images(limit=5)
            if images:
                _print("\n  Active domains:")
                for img in images:
                    _print(f"    - {img.domain} (confidence: {img.confidence})")
        except Exception:
            pass

    _print()


# ---------------------------------------------------------------------------
# paw doctor
# ---------------------------------------------------------------------------


@main.command()
def doctor() -> None:
    """Run health checks for paw and PocketPaw."""
    _print("\n  paw doctor", style="bold cyan")
    _print(f"  {'─' * 40}")

    # Check soul-protocol
    if _check_soul_protocol():
        _print("  [OK]   soul-protocol installed", style="green")
    else:
        _print("  [FAIL] soul-protocol not installed", style="red")
        _print("         pip install pocketpaw[soul]", style="dim")

    # Check click
    _print("  [OK]   click installed", style="green")

    # Check rich
    try:
        import rich  # noqa: F401

        _print("  [OK]   rich installed", style="green")
    except ImportError:
        _print("  [WARN] rich not installed (plain output)", style="yellow")

    # Check .paw directory
    paw_dir = Path.cwd() / ".paw"
    if paw_dir.exists():
        _print("  [OK]   .paw directory exists", style="green")
    else:
        _print("  [WARN] .paw directory not found — run 'paw init'", style="yellow")

    # Check paw.yaml
    yaml_path = Path.cwd() / "paw.yaml"
    if yaml_path.exists():
        _print("  [OK]   paw.yaml found", style="green")
    else:
        _print("  [WARN] paw.yaml not found — run 'paw init'", style="yellow")

    # Check soul file
    from pocketpaw.paw.config import PawConfig

    config = PawConfig.load()
    soul_path = config.soul_path or config.default_soul_path
    if soul_path.exists():
        _print(f"  [OK]   Soul file: {soul_path}", style="green")
    else:
        _print(f"  [WARN] No soul file at {soul_path}", style="yellow")

    # Delegate to PocketPaw's health engine
    try:
        from pocketpaw.health import get_health_engine

        engine = get_health_engine()
        results = engine.run_startup_checks()
        for r in results:
            if r.status == "ok":
                _print(f"  [OK]   {r.name}: {r.message}", style="green")
            elif r.status == "warning":
                _print(f"  [WARN] {r.name}: {r.message}", style="yellow")
            else:
                _print(f"  [FAIL] {r.name}: {r.message}", style="red")
    except Exception:
        _print("  [WARN] Could not run PocketPaw health checks", style="yellow")

    _print("")


# ---------------------------------------------------------------------------
# paw os
# ---------------------------------------------------------------------------


@main.group(name="os", invoke_without_command=True)
@click.option("--port", "-p", default=8888, type=int, help="Dashboard port (default: 8888)")
@click.option("--dev", is_flag=True, help="Development mode with auto-reload")
@click.option(
    "--base-url",
    envvar="PAW_OS_URL",
    default=None,
    help="Paw OS server for login/tools/call (env PAW_OS_URL; default https://api.pocketpaw.xyz).",
)
@click.pass_context
def launch_os(ctx: click.Context, port: int, dev: bool, base_url: str | None) -> None:
    """Launch the PocketPaw dashboard, or use Paw OS tools (login, tools, call)."""
    ctx.obj = {"base_url": base_url}
    if ctx.invoked_subcommand is not None:
        return
    _print("Launching PocketPaw dashboard...", style="bold cyan")
    try:
        from pocketpaw.dashboard import run_dashboard

        run_dashboard(host="127.0.0.1", port=port, open_browser=True, dev=dev)
    except ImportError as e:
        _print(f"Dashboard unavailable: {e}", style="red")
    except KeyboardInterrupt:
        _print("Dashboard stopped.", style="dim")


def _os_run(ctx: click.Context, make_coro):
    """Resolve the base URL, run one os_client call, and turn its errors into exit 1."""
    from pocketpaw.paw import os_client

    # The SDK logs its own tracebacks for flows we stop on purpose; keep stderr clean.
    mcp_logger = logging.getLogger("mcp")
    level = mcp_logger.level
    mcp_logger.setLevel(logging.CRITICAL)
    try:
        base_url = os_client.normalize_base_url((ctx.obj or {}).get("base_url"))
        return _run_async(make_coro(os_client, base_url))
    except os_client.PawOsError as e:
        raise click.ClickException(str(e)) from None
    except Exception as e:  # unknown: a fixed line, never a raw traceback or message
        if os.environ.get("PAW_OS_DEBUG") == "1":
            raise
        name = type(os_client.first_cause(e)).__name__
        raise click.ClickException(f"{name}; run with PAW_OS_DEBUG=1 for details") from None
    finally:
        mcp_logger.setLevel(level)


@launch_os.command(name="login")
@click.option(
    "--scope",
    "scopes",
    multiple=True,
    help="Permission to ask for, e.g. growth:write (repeatable). Default: the server's.",
)
@click.pass_context
def os_login(ctx: click.Context, scopes: tuple[str, ...]) -> None:
    """Sign in to Paw OS in your browser."""
    granted = _os_run(ctx, lambda c, base: c.login(base, list(scopes)))
    click.echo(f"Signed in. Permissions: {' '.join(granted) or '(server default)'}")


@launch_os.command(name="logout")
@click.pass_context
def os_logout(ctx: click.Context) -> None:
    """Forget the stored Paw OS sign-in for this server."""

    async def run(c, base):
        return c.logout(base)

    removed = _os_run(ctx, run)
    click.echo("Signed out." if removed else "Was not signed in.")


@launch_os.command(name="tools")
@click.option("--json", "as_json", is_flag=True, help="Print the raw tool list as JSON.")
@click.pass_context
def os_tools(ctx: click.Context, as_json: bool) -> None:
    """List the tools Paw OS offers you."""
    tools = _os_run(ctx, lambda c, base: c.list_tools(base))
    if as_json:
        _echo_json([t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools])
        return
    for t in tools:
        read_only = bool(t.annotations and t.annotations.readOnlyHint)
        title = t.title or (t.annotations.title if t.annotations else None) or ""
        click.echo(f"{t.name:<32} {'read ' if read_only else 'write'}  {title}")


@launch_os.command(
    name="call",
    context_settings={"ignore_unknown_options": True},
)
@click.argument("tool_name")
@click.option("--json", "json_args", default=None, help="Tool arguments as a JSON object.")
@click.option("--json-output", is_flag=True, help="Print only the structured JSON result.")
@click.argument("tool_flags", nargs=-1, type=click.UNPROCESSED)
@click.pass_context
def os_call(
    ctx: click.Context,
    tool_name: str,
    json_args: str | None,
    json_output: bool,
    tool_flags: tuple[str, ...],
) -> None:
    """Call a Paw OS tool: paw os call NAME [--json '{...}'] [--<input> value ...]."""

    async def run(c, base):
        return await c.call_tool(base, tool_name, c.parse_json_object(json_args), list(tool_flags))

    result = _os_run(ctx, run)
    structured = result.structuredContent
    if json_output:
        if structured is None:
            structured = result.model_dump(mode="json", by_alias=True, exclude_none=True)
        _echo_json(structured)
    else:
        for item in result.content:
            if getattr(item, "type", None) == "text":
                click.echo(item.text)
        if structured is not None:
            _echo_json(structured)
    if result.isError:
        raise SystemExit(1)


# ---------------------------------------------------------------------------
# paw channels
# ---------------------------------------------------------------------------


@main.command()
@click.option("--telegram", is_flag=True, help="Start Telegram adapter")
@click.option("--slack", is_flag=True, help="Start Slack adapter")
@click.option("--discord", is_flag=True, help="Start Discord adapter")
def channels(telegram: bool, slack: bool, discord: bool) -> None:
    """Run headless channel adapters."""
    if not any([telegram, slack, discord]):
        _print("Specify at least one channel: --telegram, --slack, --discord", style="yellow")
        raise SystemExit(1)

    _print("Starting headless channels...", style="bold cyan")

    try:
        from pocketpaw.config import get_settings

        settings = get_settings()

        # Build a mock args namespace for the headless runner
        class _Args:
            pass

        args = _Args()
        args.telegram = telegram
        args.slack = slack
        args.discord = discord
        args.whatsapp = False
        args.signal = False
        args.matrix = False
        args.teams = False
        args.gchat = False

        if telegram and not any([slack, discord]):
            from pocketpaw.headless import run_telegram_mode

            _run_async(run_telegram_mode(settings))
        else:
            from pocketpaw.headless import run_multi_channel_mode

            _run_async(run_multi_channel_mode(settings, args))
    except ImportError as e:
        _print(f"Missing dependency: {e}", style="red")
        _print("Install channel extras: pip install pocketpaw[telegram,discord,slack]", style="dim")
    except KeyboardInterrupt:
        _print("Channels stopped.", style="dim")


# ---------------------------------------------------------------------------
# paw fabric — remote ontology reads over HTTP (C1)
# ---------------------------------------------------------------------------

_BASE_URL_OPT = click.option(
    "--base-url",
    envvar="PAW_BASE_URL",
    default="http://127.0.0.1:8888",
    show_default=True,
    help="PocketPaw server origin (env: PAW_BASE_URL).",
)
_API_KEY_OPT = click.option(
    "--api-key",
    envvar="PAW_API_KEY",
    default=None,
    help="Bearer credential — a paw_... API key or JWT (env: PAW_API_KEY).",
)


def _make_client(base_url: str, api_key: str | None):
    """Build the PawClient for the remote commands. One seam — tests stub it."""
    from pocketpaw.paw.client import PawClient

    return PawClient(base_url, api_key)


def _echo_json(payload) -> None:
    """Render an API payload as pretty JSON (scripting-friendly)."""
    import json

    click.echo(json.dumps(payload, indent=2, default=str))


@main.group()
def fabric() -> None:
    """Read the Fabric ontology on a running PocketPaw server."""


@fabric.command(name="stats")
@_BASE_URL_OPT
@_API_KEY_OPT
def fabric_stats(base_url: str, api_key: str | None) -> None:
    """Show ontology counts for your workspace."""
    _fabric_call(base_url, api_key, lambda c: c.fabric_stats())


@fabric.command(name="types")
@_BASE_URL_OPT
@_API_KEY_OPT
def fabric_types(base_url: str, api_key: str | None) -> None:
    """List the object types visible to your workspace."""
    _fabric_call(base_url, api_key, lambda c: c.list_types())


@fabric.command(name="query")
@click.option("--type-name", "-t", default=None, help="Object type to search.")
@click.option("--linked-to", default=None, help="Find objects linked to this object id.")
@click.option("--link-type", default=None, help="Filter links by type.")
@click.option("--limit", default=20, show_default=True, type=int, help="Max results.")
@_BASE_URL_OPT
@_API_KEY_OPT
def fabric_query(
    type_name: str | None,
    linked_to: str | None,
    link_type: str | None,
    limit: int,
    base_url: str,
    api_key: str | None,
) -> None:
    """Run a Fabric query and print the matching objects as JSON."""
    _fabric_call(
        base_url,
        api_key,
        lambda c: c.query(
            type_name=type_name, linked_to=linked_to, link_type=link_type, limit=limit
        ),
    )


def _fabric_call(base_url: str, api_key: str | None, fn) -> None:
    """Run one client call with uniform connection/API error handling."""
    from pocketpaw.paw.client import PawAPIError

    client = _make_client(base_url, api_key)
    try:
        _echo_json(fn(client))
    except PawAPIError as e:
        _print(f"API error: {e}", style="red")
        raise SystemExit(1)
    except Exception as e:  # httpx.ConnectError etc. — no server at base_url
        _print(f"Could not reach {base_url}: {e}", style="red")
        _print("Is a PocketPaw server running? Try: pocketpaw serve", style="dim")
        raise SystemExit(1)
    finally:
        client.close()


if __name__ == "__main__":
    main()
