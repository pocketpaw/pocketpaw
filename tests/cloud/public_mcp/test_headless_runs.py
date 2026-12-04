"""Runs started from the public Paw Sites tools run headless.

The tool set and preamble checks use the real surface resolver and profile. The
integration test drives the real ``public_mcp.agent_run.start_site_run`` through
the real ``agent_router.start_agent_turn`` against mongomock, with only the
executor (the agent run itself) and the stream transport replaced.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pocketpaw_ee.agent.mcp_servers.ask import ASK_USER_TOOL_ID
from pocketpaw_ee.agent.mcp_servers.sites import PUBLISH_TOOL_ID
from pocketpaw_ee.cloud._core.errors import DailyTurnLimitError
from pocketpaw_ee.cloud.chat.agent_service import ScopeContext, ScopeKind
from pocketpaw_ee.cloud.chat.runs import run_core
from pocketpaw_ee.cloud.chat.runs.domain import RunSpec
from pocketpaw_ee.cloud.surface.handlers import sites as sites_handler
from pocketpaw_ee.cloud.surface.service import HEADLESS_DENY_TOOL_IDS

PUBLISH_LINE = "Publish IN THIS SAME TURN"


def test_headless_deny_names_the_real_tools():
    assert {
        PUBLISH_TOOL_ID,
        ASK_USER_TOOL_ID,
        sites_handler._REFERO_PROPOSE_TOOL,
    } == HEADLESS_DENY_TOOL_IDS


def _spec(origin: str, meta: dict | None = None) -> RunSpec:
    return RunSpec(
        run_id="r1",
        workspace_id="ws-a",
        context_type="session",
        scope_id="sess-1",
        session_key="k",
        group=None,
        user_id="u1",
        agent_id="agent-1",
        client_message_id="c1",
        user_message_id="m1",
        history=[],
        intent=None,
        content="Build me a bakery site, and make it live",
        surface="sites",
        surface_meta=meta or {},
        origin=origin,
    )


def _ctx() -> ScopeContext:
    return ScopeContext(
        kind=ScopeKind.SESSION,
        scope_id="sess-1",
        workspace_id="ws-a",
        user_id="u1",
        members=["u1"],
        target_agent_id=None,
        agent_ids_in_scope=[],
    )


async def _resolve(origin: str, monkeypatch, meta: dict | None = None):
    monkeypatch.setattr(sites_handler, "_refero_configured", lambda: True)
    ctx = _ctx()
    await run_core._resolve_run_surface(ctx, _spec(origin, meta))
    return ctx


async def test_mcp_run_has_no_publish_ask_or_proposal_tools(monkeypatch):
    ctx = await _resolve("public_mcp", monkeypatch)
    profile = ctx.resolved_profile
    for tool in (PUBLISH_TOOL_ID, ASK_USER_TOOL_ID, sites_handler._REFERO_PROPOSE_TOOL):
        assert tool in profile.deny_mcp_tool_ids
        assert profile.allow_mcp_tool_ids is None or tool not in profile.allow_mcp_tool_ids
    assert ctx.surface_context.meta.headless is True


async def test_chat_run_keeps_publish_tool(monkeypatch):
    ctx = await _resolve("chat", monkeypatch)
    profile = ctx.resolved_profile
    assert PUBLISH_TOOL_ID not in profile.deny_mcp_tool_ids
    assert PUBLISH_TOOL_ID in profile.allow_mcp_tool_ids
    assert ctx.surface_context.meta.headless is False


async def test_client_cannot_turn_headless_off_or_on(monkeypatch):
    ctx = await _resolve("chat", monkeypatch, {"headless": True})
    assert ctx.surface_context.meta.headless is False
    assert PUBLISH_TOOL_ID not in ctx.resolved_profile.deny_mcp_tool_ids


async def test_mcp_create_preamble_never_publishes_asks_or_proposes(monkeypatch):
    mcp = (await _resolve("public_mcp", monkeypatch)).surface_context.preamble
    chat = (await _resolve("chat", monkeypatch)).surface_context.preamble
    assert PUBLISH_LINE in chat and PUBLISH_LINE not in mcp
    assert "Do NOT publish" in mcp
    assert "PROPOSE, THEN WAIT" in chat and "PROPOSE, THEN WAIT" not in mcp
    assert ASK_USER_TOOL_ID in chat and ASK_USER_TOOL_ID not in mcp


async def test_mcp_refine_preamble_never_publishes_or_asks(monkeypatch):
    async def engine(*_a):
        return "project"

    monkeypatch.setattr(sites_handler, "_refine_engine", engine)
    meta = {"pocket_id": "p1"}
    mcp = (await _resolve("public_mcp", monkeypatch, meta)).surface_context.preamble
    chat = (await _resolve("chat", monkeypatch, meta)).surface_context.preamble
    assert PUBLISH_TOOL_ID in chat and PUBLISH_TOOL_ID not in mcp
    assert ASK_USER_TOOL_ID in chat and ASK_USER_TOOL_ID not in mcp


# --- integration: the real start_agent_turn -----------------------------------------


@pytest.fixture
async def real_turn(mongo_db, monkeypatch):
    from pocketpaw_ee.cloud.chat.runs import executor as executor_mod
    from pocketpaw_ee.cloud.chat.runs import transport as transport_mod
    from pocketpaw_ee.cloud.models.user import User, WorkspaceMembership
    from pocketpaw_ee.cloud.public_mcp.auth import PublicMcpContext

    user = await User(
        email="mcp@example.test",
        hashed_password="x",
        is_active=True,
        active_workspace="ws-a",
        workspaces=[WorkspaceMembership(workspace="ws-a")],
    ).insert()
    from pocketpaw_ee.cloud.models.agent import Agent

    await Agent(workspace="ws-a", name="Paw", slug="pocketpaw", owner=str(user.id)).insert()
    submitted: list[RunSpec] = []

    class _Recorder:
        async def submit(self, spec):
            submitted.append(spec)

    class _Transport:
        async def request_cancel(self, run_id):
            return None

        async def scope_stop_token(self, key):
            return None

    monkeypatch.setattr(executor_mod, "get_executor", lambda: _Recorder())
    monkeypatch.setattr("pocketpaw_ee.cloud.chat.agent_router.get_executor", lambda: _Recorder())
    monkeypatch.setattr(transport_mod, "get_stream_transport", lambda: _Transport())
    monkeypatch.setattr(
        "pocketpaw_ee.cloud.chat.agent_router.get_stream_transport", lambda: _Transport()
    )
    ctx = PublicMcpContext(
        user_id=str(user.id), workspace_id="ws-a", client_id="claude", scopes=frozenset()
    )
    return SimpleNamespace(ctx=ctx, submitted=submitted)


async def test_mcp_run_goes_through_the_chat_chokepoint(real_turn, monkeypatch):
    from pocketpaw_ee.cloud.public_mcp import agent_run

    started = await agent_run.start_site_run(real_turn.ctx, "Build me a bakery site")
    (spec,) = real_turn.submitted
    assert spec.origin == "public_mcp" and spec.scope_id == started.build_id
    assert spec.surface == "sites" and spec.context_type == "session"
    assert started.site_id is None

    # What the executor makes of that spec: no publish tool.
    monkeypatch.setattr(sites_handler, "_refero_configured", lambda: True)
    ctx = _ctx()
    await run_core._resolve_run_surface(ctx, spec)
    assert PUBLISH_TOOL_ID in ctx.resolved_profile.deny_mcp_tool_ids


async def test_mcp_run_meets_the_same_daily_turn_gate_as_chat(real_turn, monkeypatch):
    from pocketpaw_ee.cloud.metering import service as metering
    from pocketpaw_ee.cloud.public_mcp import agent_run

    monkeypatch.setattr(metering, "workspace_turns_cap", lambda: 1)

    async def spent(**_kw):
        return 1

    monkeypatch.setattr(metering, "used", spent)
    with pytest.raises(DailyTurnLimitError):
        await agent_run.start_site_run(real_turn.ctx, "Build me a bakery site")
    assert real_turn.submitted == []
