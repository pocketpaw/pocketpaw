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
#   {id, message, styles: [{id, title, preview_url, why}], max_pick, answered, answer,
#    answer_style_ids}
# Wire shape (``styleProposal`` on the history dict):
#   {id, message, styles: [{id, title, preview_url, why}], maxPick, answered, answer,
#    answerStyleIds}
#
# The agent's replayed history carries a "Proposed looks: Title (id), ..." line
# on the proposing reply, so a cold turn knows what it offered, and the ids the
# answering message picked (sites surface meta) are kept in pick order.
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
_NOTE = "Proposed looks: " + ", ".join(f"{s['title']} ({s['id']})" for s in _STYLES) + "."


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


async def _reply(ctx: ScopeContext, content: str, style_ids: list[str] | None = None) -> None:
    await message_service.persist_user_message_for_scope(
        kind=ctx.kind.value,
        scope_id=ctx.scope_id,
        user_id=ctx.user_id,
        workspace_id=ctx.workspace_id,
        session_key=session_key_for(ctx),
        content=content,
        style_ids=style_ids,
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
        "answer_style_ids": [],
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
        "answerStyleIds": [],
    }
    assert message_service._message_response(msg)["styleProposal"] == wire["styleProposal"]


async def test_a_proposal_only_turn_still_writes_a_message(monkeypatch, mongo_db):  # noqa: ARG001
    ctx = await _run(monkeypatch, [("style_proposal", _FRAME)])
    [msg] = await _assistants(ctx)
    assert msg.content == "Pick a look for the bakery."
    assert msg.style_proposal is not None

    history = await load_history_for_scope(ctx)
    assert {"role": "assistant", "content": "Pick a look for the bakery.\n\n" + _NOTE} in history


async def test_a_cold_turn_sees_what_was_proposed(monkeypatch, mongo_db):  # noqa: ARG001
    # Worker hops replay history from Mongo: without the note, "You choose" has
    # nothing to choose from and "don't propose again" cannot be followed.
    ctx = await _run(
        monkeypatch,
        [
            ("style_proposal", _FRAME),
            ("chunk", {"content": "Here are three looks.", "type": "text"}),
        ],
    )
    await _reply(ctx, "You choose")

    history = await load_history_for_scope(ctx)
    [proposing] = [e for e in history if e["role"] == "assistant"]
    assert proposing["content"] == "Here are three looks.\n\n" + _NOTE
    assert history[-1] == {"role": "user", "content": "You choose"}
    # The stored text itself is untouched; the note is added only on replay.
    [msg] = await _assistants(ctx)
    assert msg.content == "Here are three looks."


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
    assert wire["styleProposal"]["answerStyleIds"] == []


async def test_the_picked_ids_are_kept_in_pick_order(monkeypatch, mongo_db):  # noqa: ARG001
    ctx = await _run(monkeypatch, [("style_proposal", _FRAME)])
    first, _, third = (s["id"] for s in _STYLES)
    never_offered = "00000000-0000-4000-8000-000000000099"
    await _reply(ctx, "Use Style 3 + Style 1", [third, never_offered, first])

    [msg] = await _assistants(ctx)
    assert msg.style_proposal is not None
    assert msg.style_proposal.answer_style_ids == [third, first]
    wire = sessions_service._message_to_dict(msg, "assistant")
    assert wire["styleProposal"]["answerStyleIds"] == [third, first]


def test_the_router_reads_picks_only_from_a_sites_send():
    from pocketpaw_ee.cloud.chat import agent_router
    from pocketpaw_ee.cloud.chat.agent_schemas import CloudAgentChatRequest

    first, second, _ = (s["id"] for s in _STYLES)
    meta = {"style_ids": [second.upper(), "junk", first]}

    sites = CloudAgentChatRequest(content="Use them", surface="sites", surface_meta=meta)
    other = CloudAgentChatRequest(content="Use them", surface="chat", surface_meta=meta)

    assert agent_router._picked_style_ids(sites) == [second, first]
    assert agent_router._picked_style_ids(other) == []


async def test_a_plain_run_has_no_proposal_on_the_message_or_the_wire(monkeypatch, mongo_db):  # noqa: ARG001
    ctx = await _run(monkeypatch, [("chunk", {"content": "Hi there.", "type": "text"})])
    [msg] = await _assistants(ctx)
    assert msg.style_proposal is None
    assert "styleProposal" not in sessions_service._message_to_dict(msg, "assistant")
