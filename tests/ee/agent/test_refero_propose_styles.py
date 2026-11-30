# tests/ee/agent/test_refero_propose_styles.py — the Refero server's
# ``propose_styles`` tool, the new-site style grid.
#
# Covers the shared ``style_proposal_payload`` validator (UUID ids, the Refero
# image-host allow-list on previews, title/why caps, dedupe, 2..4 styles), the
# handler (ack tells the agent to end its turn; refuses with no token or fewer
# than 2 usable styles) and the run_core frame contract: canned backend events
# through the real ``_drive_agent_loop`` yield exactly one ``style_proposal``
# frame per valid call, under the SDK id and pydantic_ai's bridged name, never
# for the ``input_pending`` placeholder or a rejected call, and with no tool chip.

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from pocketpaw_ee.agent.mcp_servers import refero as refero_mcp

from pocketpaw.tools.builtin import refero as refero_core


def _uuid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def _style(n: int, **over: Any) -> dict[str, Any]:
    item = {
        "id": _uuid(n),
        "title": f"Style {n}",
        "preview_url": f"https://images.refero.design/styles/{n}.webp",
        "why": f"Fits because {n}",
    }
    item.update(over)
    return item


def _decode(envelope: dict) -> dict:
    return json.loads(envelope["content"][0]["text"])


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(refero_core, "is_configured", lambda: True)


# ── validator ────────────────────────────────────────────────────────────────


def test_a_valid_proposal_is_normalized():
    payload = refero_mcp.style_proposal_payload(
        {
            "message": "  Three   directions for the bakery  ",
            "styles": [_style(1, id=_uuid(1).upper()), _style(2), _style(3)],
        }
    )

    assert payload == {
        "message": "Three directions for the bakery",
        "styles": [_style(1), _style(2), _style(3)],
        "max_pick": 3,
    }


def test_message_is_optional():
    payload = refero_mcp.style_proposal_payload({"styles": [_style(1), _style(2)]})

    assert payload is not None and "message" not in payload


@pytest.mark.parametrize(
    "bad",
    [
        {"id": "not-a-uuid"},
        {"title": "   "},
        {"preview_url": "https://evil.example.com/x.png"},
        {"preview_url": "http://images.refero.design/x.png"},
        {"preview_url": "https://evil.com\\@images.refero.design/x.png"},
        {"preview_url": "https://user@images.refero.design/x.png"},
        {"preview_url": "javascript:alert(1)"},
        {"preview_url": None},
    ],
)
def test_an_invalid_item_is_dropped(bad):
    payload = refero_mcp.style_proposal_payload(
        {"styles": [_style(1, **bad), _style(2), _style(3)]}
    )

    assert payload is not None
    assert [s["id"] for s in payload["styles"]] == [_uuid(2), _uuid(3)]


def test_caps_dedupe_and_at_most_four():
    payload = refero_mcp.style_proposal_payload(
        {
            "styles": [
                _style(1, title="T" * 200, why="W" * 500),
                _style(1),
                *[_style(n) for n in range(2, 8)],
            ]
        }
    )

    assert payload is not None
    assert [s["id"] for s in payload["styles"]] == [_uuid(1), _uuid(2), _uuid(3), _uuid(4)]
    assert len(payload["styles"][0]["title"]) == 80
    assert len(payload["styles"][0]["why"]) == 200


@pytest.mark.parametrize(
    "args",
    [
        None,
        "styles",
        {},
        {"styles": "a,b"},
        {"styles": [_style(1)]},
        {"styles": [_style(1), _style(1)]},
        {"styles": [_style(1), _style(2, id="nope")]},
    ],
)
def test_fewer_than_two_usable_styles_is_none(args):
    assert refero_mcp.style_proposal_payload(args) is None


# ── handler ──────────────────────────────────────────────────────────────────


async def test_the_ack_tells_the_agent_to_end_its_turn(configured):
    args = {"styles": [_style(1), _style(2), _style(3)]}

    out = await refero_mcp._propose_styles_handler(args)

    assert out.get("is_error") is not True
    body = _decode(out)
    assert body["ok"] is True
    assert body["styles"] == refero_mcp.style_proposal_payload(args)["styles"]
    assert "END your turn now and wait for their pick" in body["note"]


async def test_too_few_styles_is_an_error_that_says_build_without_proposing(configured):
    out = await refero_mcp._propose_styles_handler({"styles": [_style(1)]})

    assert out["is_error"] is True
    assert "do not propose" in out["content"][0]["text"]


async def test_without_a_token_the_tool_refuses(monkeypatch):
    monkeypatch.setattr(refero_core, "is_configured", lambda: False)

    out = await refero_mcp._propose_styles_handler({"styles": [_style(1), _style(2)]})

    assert out["is_error"] is True
    assert "not configured" in out["content"][0]["text"]


def test_both_backend_spellings_are_propose_names():
    assert refero_mcp.PROPOSE_STYLES_TOOL_ID in refero_mcp.PROPOSE_STYLES_TOOL_NAMES
    assert f"{refero_mcp.SERVER_NAME}_propose_styles" in refero_mcp.PROPOSE_STYLES_TOOL_NAMES
    assert refero_mcp.PROPOSE_STYLES_TOOL_ID in refero_mcp.REFERO_TOOL_IDS


# ── run_core: tool_use -> style_proposal frame ───────────────────────────────


async def _drive(monkeypatch, events: list[Any]) -> list[tuple[str, Any]]:
    """Run ``_drive_agent_loop`` over canned backend events (same harness as
    tests/ee/agent/test_ask_mcp_server/test_mcp_tool.py)."""
    from pocketpaw_ee.cloud.chat.agent_service import ScopeContext, ScopeKind
    from pocketpaw_ee.cloud.chat.runs import run_core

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

    ctx = ScopeContext(
        kind=ScopeKind.SESSION,
        scope_id="s1",
        workspace_id="w1",
        user_id="u1",
        members=["u1"],
        target_agent_id="a1",
    )
    return [
        (name, data)
        async for name, data in run_core._drive_agent_loop(
            ctx,
            user_content="build me a site",
            attachments_in=None,
            mentions_in=None,
            history=None,
            is_cancelled=_never_cancelled,
            emit_stream_start=False,
        )
    ]


def _use(name: str, tool_input: dict, *, pending: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        type="tool_use",
        content=f"Using {name}...",
        metadata={"name": name, "input": tool_input, "input_pending": pending},
    )


_DONE = SimpleNamespace(type="done", content="")
_ARGS = {"message": "Pick a look", "styles": [_style(1), _style(2), _style(3)]}


def _frames(frames: list[tuple[str, Any]], kind: str) -> list[Any]:
    return [d for n, d in frames if n == kind]


@pytest.mark.parametrize(
    "name",
    [refero_mcp.PROPOSE_STYLES_TOOL_ID, f"{refero_mcp.SERVER_NAME}_propose_styles"],
)
async def test_a_valid_call_emits_one_frame_and_no_chip(monkeypatch, name):
    frames = await _drive(
        monkeypatch,
        [
            _use(name, {}, pending=True),
            _use(name, _ARGS),
            SimpleNamespace(type="tool_result", content='{"ok": true}', metadata={"name": name}),
            _DONE,
        ],
    )

    assert _frames(frames, "style_proposal") == [refero_mcp.style_proposal_payload(_ARGS)]
    assert _frames(frames, "tool_start") == []
    assert _frames(frames, "tool_result") == []


async def test_a_rejected_call_emits_no_frame(monkeypatch):
    bad = {"styles": [_style(1)]}
    frames = await _drive(monkeypatch, [_use(refero_mcp.PROPOSE_STYLES_TOOL_ID, bad), _DONE])

    assert _frames(frames, "style_proposal") == []
    assert _frames(frames, "tool_start") == []
