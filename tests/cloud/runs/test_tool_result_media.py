# tests/cloud/runs/test_tool_result_media.py — a tool result's ``media`` reaches the
# chat and survives a reload.
#
# The backend puts reference images and draft screenshots on a ``tool_result``
# event's ``metadata["media"]`` (``pocketpaw.agents.tool_media``). These tests pin
# the rest of the path: ``_drive_agent_loop`` forwards an allow-listed ``media``
# list on the SSE ``tool_result`` frame (absent when there is none); the step
# recorder stores it on the step, outside the 4096-char output cap; the persisted
# ``Message`` keeps it; and the UI history wire carries it (and only when present).
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import fakeredis.aioredis
import pytest
from pocketpaw_ee.cloud.chat.agent_service import ScopeContext, ScopeKind, session_key_for
from pocketpaw_ee.cloud.chat.runs import run_core
from pocketpaw_ee.cloud.chat.runs import service as run_service
from pocketpaw_ee.cloud.chat.runs.domain import RunSpec
from pocketpaw_ee.cloud.chat.runs.redis_stream import RedisStreamTransport
from pocketpaw_ee.cloud.chat.runs.steps import (
    MAX_OUTPUT_CHARS,
    StepRecorder,
    agent_event_frame,
    scrub_frame,
    steps_wire_fields,
)
from pocketpaw_ee.cloud.models.message import Message
from pocketpaw_ee.cloud.sessions import service as sessions_service

_REFERO = "https://images.refero.design/s/1.jpg"
_STORED = "/api/v1/media/browser-0123456789abcdef-1-abc.jpg"
_STYLES = "mcp__pocketpaw_refero__search_styles"
_REF = {"url": _REFERO, "kind": "reference", "source": "refero", "title": "Depot"}
_SHOT = {"url": _STORED, "kind": "screenshot", "source": "preview", "viewport": "mobile"}
_EVIL = {"url": "https://evil.com/x.jpg", "kind": "reference", "source": "refero"}


def _ctx() -> ScopeContext:
    return ScopeContext(
        kind=ScopeKind.SESSION,
        scope_id="s1",
        workspace_id="w1",
        user_id="u1",
        members=["u1"],
        target_agent_id="a1",
    )


# ── SSE: _drive_agent_loop ───────────────────────────────────────────────────


async def _result_frames(monkeypatch, events: list[Any]) -> list[dict]:
    class _FakePool:
        async def get(self, _agent_id):
            return SimpleNamespace(config={}, agent_name="A", backend=None)

        def run(self, *_a, **_k):
            async def _gen():
                for ev in events:
                    yield ev

            return _gen()

    async def _empty(*_a, **_k):
        return ""

    async def _never_cancelled():
        return False

    monkeypatch.setattr(run_core, "get_agent_pool", lambda: _FakePool())
    monkeypatch.setattr(run_core, "build_knowledge_context", _empty)
    monkeypatch.setattr(run_core, "build_behavior_instructions", lambda ctx, backend_name=None: "")
    monkeypatch.setattr(run_core, "attach_sse_event_sink", lambda q: None)
    monkeypatch.setattr(run_core, "attach_agent_identity", lambda **k: None)
    monkeypatch.setattr(run_core, "detach_sse_event_sink", lambda t: None)
    monkeypatch.setattr(run_core, "detach_agent_identity", lambda t: None)

    return [
        data
        async for name, data in run_core._drive_agent_loop(
            _ctx(),
            user_content="go",
            attachments_in=None,
            mentions_in=None,
            history=None,
            is_cancelled=_never_cancelled,
            emit_stream_start=False,
        )
        if name == "tool_result"
    ]


def _result(name: str, meta: dict) -> SimpleNamespace:
    return SimpleNamespace(
        type="tool_result", content='{"ok":true}', metadata={"name": name, **meta}
    )


@pytest.mark.asyncio
async def test_the_sse_tool_result_carries_allow_listed_media(monkeypatch):
    frames = await _result_frames(
        monkeypatch,
        [
            _result(_STYLES, {"media": [_REF, _EVIL, _SHOT]}),
            _result("web_search", {}),
            _result("web_search", {"media": [_EVIL]}),
            SimpleNamespace(type="done", content=""),
        ],
    )
    assert frames == [
        {"tool": _STYLES, "output": '{"ok":true}', "media": [_REF, _SHOT]},
        {"tool": "web_search", "output": '{"ok":true}'},
        {"tool": "web_search", "output": '{"ok":true}'},
    ]


# ── the recorder ─────────────────────────────────────────────────────────────


def test_media_is_stored_on_the_step_outside_the_output_cap():
    rec = StepRecorder()
    rec.observe("tool_start", {"tool": _STYLES, "input": {"query": "q"}})
    rec.observe(
        "tool_result",
        {"tool": _STYLES, "output": "x" * (MAX_OUTPUT_CHARS * 3), "media": [_REF, _EVIL] * 7},
    )
    rec.finalize()
    (step,) = rec.steps
    assert step["output_truncated"] is True and len(step["output"]) == MAX_OUTPUT_CHARS
    assert step["media"] == [_REF] * 7


def test_a_step_without_media_has_no_media_key():
    rec = StepRecorder()
    rec.observe("tool_result", {"tool": "grep", "output": "3 hits", "media": [_EVIL]})
    rec.finalize()
    assert "media" not in rec.steps[0]
    assert "media" not in steps_wire_fields(rec.steps)["steps"][0]


def test_the_bridge_frame_and_the_belt_scrub_carry_media_too():
    event = SimpleNamespace(
        type="tool_result", content="ok", metadata={"name": _STYLES, "media": [_REF, _EVIL]}
    )
    assert agent_event_frame(event) == (
        "tool_result",
        {"tool": _STYLES, "output": "ok", "media": [_REF]},
    )
    scrubbed = scrub_frame("tool_result", {"tool": "t", "output": "ok", "media": [_EVIL]})
    assert "media" not in scrubbed
    assert scrub_frame("tool_result", {"tool": "t", "output": "ok", "media": [_SHOT]})["media"] == [
        _SHOT
    ]


# ── persisted: the Message and the reload wire ───────────────────────────────


def _spec() -> RunSpec:
    return RunSpec(
        run_id="r1",
        workspace_id="w1",
        context_type="session",
        scope_id="s1",
        session_key="session:s1",
        group=None,
        user_id="u1",
        agent_id="a1",
        client_message_id="c1",
        user_message_id="m1",
        content="build me a site",
        history=[],
        intent=None,
    )


async def _noop(*_a, **_k):
    return None


class _ObservePool:
    async def observe(self, *_a, **_k):
        return None


@pytest.mark.asyncio
async def test_media_survives_persist_and_reload(monkeypatch, mongo_db):  # noqa: ARG001
    transport = RedisStreamTransport(fakeredis.aioredis.FakeRedis(decode_responses=True))
    ctx = _ctx()
    await run_service.create_run(_spec())
    events = [
        ("tool_start", {"tool": _STYLES, "input": {"query": "dev tool"}}),
        ("tool_result", {"tool": _STYLES, "output": '{"ok":true}', "media": [_REF, _SHOT]}),
        ("tool_start", {"tool": "grep", "input": {}}),
        ("tool_result", {"tool": "grep", "output": "none"}),
        ("chunk", {"content": "Here is the direction.", "type": "text"}),
    ]

    async def fake_resolve_scope_context(**_):
        return ctx

    async def agent(_spec, _ctx):
        for frame in events:
            yield frame

    monkeypatch.setattr(run_core, "_iter_agent_events", agent)
    monkeypatch.setattr(run_core, "get_stream_transport", lambda: transport)
    monkeypatch.setattr(run_core, "_mark_running", _noop)
    monkeypatch.setattr(run_core, "_broadcast_agent_typing", _noop)
    monkeypatch.setattr(run_core, "_broadcast_message_new", _noop)
    monkeypatch.setattr(run_core, "get_agent_pool", lambda: _ObservePool())
    monkeypatch.setattr(run_core, "resolve_scope_context", fake_resolve_scope_context)

    await run_core.execute_run(_spec())

    (msg,) = await Message.find(
        {"session_key": session_key_for(ctx), "role": "assistant", "workspace_id": "w1"}
    ).to_list()
    styles, grep = msg.steps
    assert styles.media == [_REF, _SHOT]
    assert grep.media == []

    wire = sessions_service._message_to_dict(msg, "assistant")
    assert wire["steps"][0]["media"] == [_REF, _SHOT]
    assert "media" not in wire["steps"][1]


def test_media_does_not_spend_the_step_budget():
    """A research-heavy run (many searches of 12 images) must keep its trailing
    steps; past the media budget, later steps keep their record and lose only
    their images."""
    from pocketpaw_ee.cloud.chat.runs.steps import MAX_MEDIA_BYTES

    long_title = "t" * 190
    item = {**_REF, "title": long_title, "page_url": "https://depot.dev/" + "p" * 60}
    rec = StepRecorder()
    for _ in range(30):
        rec.observe("tool_start", {"tool": _STYLES, "input": {"query": "q"}})
        rec.observe("tool_result", {"tool": _STYLES, "output": "ok", "media": [item] * 12})
    rec.observe("tool_start", {"tool": "grep", "input": {}})
    rec.observe("tool_result", {"tool": "grep", "output": "last"})
    rec.finalize()

    assert rec.steps_omitted == 0 and len(rec.steps) == 31
    assert rec.steps[-1]["output"] == "last"
    with_media = [s for s in rec.steps if s.get("media")]
    assert 0 < len(with_media) < 30
    assert with_media == rec.steps[: len(with_media)], "the earliest steps keep their images"
    import json

    assert sum(len(json.dumps(s["media"])) for s in with_media) <= MAX_MEDIA_BYTES
