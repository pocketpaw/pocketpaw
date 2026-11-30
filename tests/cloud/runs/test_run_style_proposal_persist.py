# tests/cloud/runs/test_run_style_proposal_persist.py — a new site's style
# proposal survives a reload, mirroring test_run_ask_user_persist.py.
#
# A run that emits a ``style_proposal`` frame stores it on its assistant Message
# (``Message.style_proposal``), the session history wire dict returns it as
# ``styleProposal``, and the user's next message in the same scope marks it
# answered. A proposal-only turn (no text) still writes a Message, with the
# proposal's message (or a fallback line) as its text.
#
# Persisted shape (``Message.style_proposal``):
#   {id, message, styles: [{id, title, preview_url, why}], max_pick, answered, answer}
# Wire shape (``styleProposal`` on the history dict):
#   {id, message, styles: [{id, title, preview_url, why}], maxPick, answered, answer}
from __future__ import annotations

import fakeredis.aioredis
import pytest
from pocketpaw_ee.cloud.chat import message_service
from pocketpaw_ee.cloud.chat.agent_service import (
    ScopeContext,
    ScopeKind,
    load_history_for_scope,
    session_key_for,
)
from pocketpaw_ee.cloud.chat.runs import run_core
from pocketpaw_ee.cloud.chat.runs import service as run_service
from pocketpaw_ee.cloud.chat.runs.domain import RunSpec
from pocketpaw_ee.cloud.chat.runs.redis_stream import RedisStreamTransport
from pocketpaw_ee.cloud.models.message import Message
from pocketpaw_ee.cloud.sessions import service as sessions_service

pytestmark = pytest.mark.asyncio

_STYLES = [
    {
        "id": f"00000000-0000-4000-8000-00000000000{n}",
        "title": f"Style {n}",
        "preview_url": f"https://images.refero.design/styles/{n}.webp",
        "why": f"Fits because {n}",
    }
    for n in (1, 2, 3)
]
_FRAME = {"message": "Pick a look for the bakery.", "styles": _STYLES, "max_pick": 3}


def _spec(run_id: str = "r1") -> RunSpec:
    return RunSpec(
        run_id=run_id,
        workspace_id="w1",
        context_type="session",
        scope_id="s1",
        session_key="session:s1",
        group=None,
        user_id="u1",
        agent_id="a1",
        client_message_id="c1",
        user_message_id="m1",
        content="build me a bakery site",
        history=[],
        intent=None,
    )


def _ctx() -> ScopeContext:
    return ScopeContext(
        kind=ScopeKind.SESSION,
        scope_id="s1",
        workspace_id="w1",
        user_id="u1",
        members=["u1"],
        target_agent_id="a1",
    )


async def _noop(*_a, **_k):
    return None


class _FakePool:
    async def observe(self, *_a, **_k):
        return None


async def _run(monkeypatch, events, *, run_id: str = "r1") -> ScopeContext:
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    transport = RedisStreamTransport(redis)
    ctx = _ctx()
    await run_service.create_run(_spec(run_id))

    async def fake_resolve_scope_context(**_):
        return ctx

    async def agent(_spec, _ctx):
        for name, data in events:
            yield (name, data)

    monkeypatch.setattr(run_core, "_iter_agent_events", agent)
    monkeypatch.setattr(run_core, "get_stream_transport", lambda: transport)
    monkeypatch.setattr(run_core, "_mark_running", _noop)
    monkeypatch.setattr(run_core, "_broadcast_agent_typing", _noop)
    monkeypatch.setattr(run_core, "_broadcast_message_new", _noop)
    monkeypatch.setattr(run_core, "get_agent_pool", lambda: _FakePool())
    monkeypatch.setattr(run_core, "resolve_scope_context", fake_resolve_scope_context)

    await run_core.execute_run(_spec(run_id))
    return ctx


async def _assistants(ctx: ScopeContext) -> list[Message]:
    rows = await Message.find(
        {"session_key": session_key_for(ctx), "role": "assistant", "workspace_id": "w1"}
    ).to_list()
    return sorted(rows, key=lambda m: m.createdAt)


async def _reply(ctx: ScopeContext, content: str) -> None:
    await message_service.persist_user_message_for_scope(
        kind=ctx.kind.value,
        scope_id=ctx.scope_id,
        user_id=ctx.user_id,
        workspace_id=ctx.workspace_id,
        session_key=session_key_for(ctx),
        content=content,
    )


async def test_a_run_that_proposes_stores_the_proposal(monkeypatch, mongo_db):  # noqa: ARG001
    ctx = await _run(
        monkeypatch,
        [
            ("style_proposal", _FRAME),
            ("chunk", {"content": "Here are three looks.", "type": "text"}),
        ],
    )
    [msg] = await _assistants(ctx)
    assert msg.content == "Here are three looks."
    assert msg.style_proposal is not None
    assert msg.style_proposal.model_dump() == {
        "id": "r1",
        "message": "Pick a look for the bakery.",
        "styles": _STYLES,
        "max_pick": 3,
        "answered": False,
        "answer": None,
    }
    assert msg.ask_user is None

    wire = sessions_service._message_to_dict(msg, "assistant")
    assert wire["styleProposal"] == {
        "id": "r1",
        "message": "Pick a look for the bakery.",
        "styles": _STYLES,
        "maxPick": 3,
        "answered": False,
        "answer": None,
    }
    assert message_service._message_response(msg)["styleProposal"] == wire["styleProposal"]


async def test_a_proposal_only_turn_still_writes_a_message(monkeypatch, mongo_db):  # noqa: ARG001
    ctx = await _run(monkeypatch, [("style_proposal", _FRAME)])
    [msg] = await _assistants(ctx)
    assert msg.content == "Pick a look for the bakery."
    assert msg.style_proposal is not None

    history = await load_history_for_scope(ctx)
    assert {"role": "assistant", "content": "Pick a look for the bakery."} in history


async def test_a_proposal_without_a_message_gets_a_fallback_line(monkeypatch, mongo_db):  # noqa: ARG001
    frame = {"styles": _STYLES, "max_pick": 3}
    ctx = await _run(monkeypatch, [("style_proposal", frame)])
    [msg] = await _assistants(ctx)
    assert msg.content == run_core._STYLE_PROPOSAL_FALLBACK_TEXT
    assert msg.style_proposal is not None and msg.style_proposal.message is None


async def test_the_users_next_message_marks_the_proposal_answered(monkeypatch, mongo_db):  # noqa: ARG001
    ctx = await _run(monkeypatch, [("style_proposal", _FRAME)])
    await _reply(ctx, "Use Style 1 + Style 3")

    [msg] = await _assistants(ctx)
    assert msg.style_proposal is not None
    assert msg.style_proposal.answered is True
    assert msg.style_proposal.answer == "Use Style 1 + Style 3"
    wire = sessions_service._message_to_dict(msg, "assistant")
    assert wire["styleProposal"]["answered"] is True


async def test_a_plain_run_has_no_proposal_on_the_message_or_the_wire(monkeypatch, mongo_db):  # noqa: ARG001
    ctx = await _run(monkeypatch, [("chunk", {"content": "Hi there.", "type": "text"})])
    [msg] = await _assistants(ctx)
    assert msg.style_proposal is None
    assert "styleProposal" not in sessions_service._message_to_dict(msg, "assistant")
