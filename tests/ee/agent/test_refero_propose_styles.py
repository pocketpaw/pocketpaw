# tests/ee/agent/test_refero_propose_styles.py — the Refero server's
# ``propose_styles`` tool, the new-site style grid.
#
# Covers the shared ``style_proposal_payload`` validator (UUID ids, the Refero
# image-host allow-list on previews, title/why caps, dedupe, 2..4 styles), the
# handler (ack tells the agent to end its turn; refuses with no token or fewer
# than 2 usable styles) and the run_core frame contract: canned backend events
# through the real ``_drive_agent_loop`` yield exactly one ``style_proposal``
# frame per valid call, under the SDK id and pydantic_ai's bridged name, never
# for the ``input_pending`` placeholder, a rejected call or a deploy without a
# Refero token, and with no tool chip. The BUILT server (real SDK schema check)
# and the frame agree on every edge input, including styles whose preview the
# run never opened with ``view_reference`` (dropped; fewer than 2 opened is an
# error naming them, and no frame). Also: Cc/Cf stripping, the per-run
# stop that makes the sites create tools refuse after a proposal, and the deny
# that keeps the tool off every surface but a /sites create.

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


def _preview(n: int) -> str:
    return f"https://images.refero.design/styles/{n}.webp"


#: The previews every test run has "opened" unless it says otherwise: styles 0-9.
#: ``_style(99)`` and up are never viewed.
_VIEWED = frozenset(_preview(n) for n in range(10))


@pytest.fixture(autouse=True)
def run_flags(monkeypatch):
    """One run's flags with styles 0-9 already viewed, bound for direct handler
    and payload calls AND handed to run_core as the run's fresh dict, so the
    tool and the frame read the same viewed set."""
    from pocketpaw_ee.cloud.chat import agent_service
    from pocketpaw_ee.cloud.chat.runs import run_core

    flags: dict[str, Any] = {"viewed_previews": set(_VIEWED)}
    monkeypatch.setattr(run_core, "_new_run_flags", lambda: flags)
    token = agent_service.bind_run_flags(flags)
    yield flags
    agent_service.unbind_run_flags(token)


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
    ],
)
def test_an_invalid_item_is_dropped(bad):
    payload = refero_mcp.style_proposal_payload(
        {"styles": [_style(1, **bad), _style(2), _style(3)]}
    )

    assert payload is not None
    assert [s["id"] for s in payload["styles"]] == [_uuid(2), _uuid(3)]


def test_repeated_ids_collapse_and_text_is_trimmed():
    payload = refero_mcp.style_proposal_payload(
        {
            "styles": [
                _style(1, title="  Calm   Clinic  ", why=" Soft  and quiet "),
                _style(1),
                _style(2),
                _style(3),
            ]
        }
    )

    assert payload is not None
    assert [s["id"] for s in payload["styles"]] == [_uuid(1), _uuid(2), _uuid(3)]
    assert payload["styles"][0]["title"] == "Calm Clinic"
    assert payload["styles"][0]["why"] == "Soft and quiet"


@pytest.mark.parametrize(
    "args",
    [
        {"styles": [_style(n) for n in range(1, 6)]},
        {"styles": [_style(1, title="T" * 81), _style(2)]},
        {"styles": [_style(1, why="W" * 201), _style(2)]},
        {"styles": [_style(1, preview_url=None), _style(2), _style(3)]},
        {"styles": [_style(1), _style(2)], "unknown": 1},
    ],
)
def test_a_call_the_schema_refuses_is_none(args):
    # The SDK refuses these before the handler runs, so no grid may show either.
    assert refero_mcp.style_proposal_payload(args) is None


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
async def test_a_valid_call_emits_one_frame_and_no_chip(configured, monkeypatch, name):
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


async def test_a_rejected_call_emits_no_frame(configured, monkeypatch):
    bad = {"styles": [_style(1)]}
    frames = await _drive(monkeypatch, [_use(refero_mcp.PROPOSE_STYLES_TOOL_ID, bad), _DONE])

    assert _frames(frames, "style_proposal") == []
    assert _frames(frames, "tool_start") == []


async def test_no_frame_without_a_refero_token(monkeypatch):
    # The tool refuses without a token, so no grid may show for the call.
    monkeypatch.setattr(refero_core, "is_configured", lambda: False)

    frames = await _drive(monkeypatch, [_use(refero_mcp.PROPOSE_STYLES_TOOL_ID, _ARGS), _DONE])

    assert _frames(frames, "style_proposal") == []


# ── one contract: the SDK's schema check, the tool's answer and the frame ────

_EDGE_CASES = [
    _ARGS,
    {"styles": [_style(1), _style(2)]},
    {"styles": [_style(1, title="T" * 80, why="W" * 200), _style(2)]},
    {"styles": [_style(1, title="T" * 81), _style(2)]},
    {"styles": [_style(1, why="W" * 201), _style(2)]},
    {"styles": [_style(n) for n in range(1, 6)]},
    {"styles": [_style(1)]},
    {"styles": [{k: v for k, v in _style(1).items() if k != "why"}, _style(2)]},
    {"styles": [_style(1), _style(2)], "extra": True},
    {"styles": [_style(1), _style(2)], "message": "M" * 301},
    {"styles": [_style(1), _style(2)], "message": 5},
    {"styles": [_style(1, id=123), _style(2), _style(3)]},
    {"styles": [_style(1, preview_url="https://evil.example/x.png"), _style(2)]},
    {"styles": [_style(1, preview_url="https://evil.example/x.png"), _style(2), _style(3)]},
    {"styles": [_style(1, extra_key="kept"), _style(2)]},
    {"styles": [_style(1), _style(99)]},
    {"styles": [_style(1), _style(2), _style(99)]},
    {"styles": [_style(98), _style(99)]},
    {"styles": "not a list"},
    {},
]


@pytest.mark.parametrize("args", _EDGE_CASES)
async def test_the_frame_shows_exactly_when_the_built_tool_accepts(configured, monkeypatch, args):
    """Drive the BUILT server's CallToolRequest handler, so the SDK's own
    ``jsonschema.validate`` runs before the handler, and compare its answer with
    whether run_core puts a grid on screen for the same arguments."""
    pytest.importorskip("claude_agent_sdk")
    from mcp import types

    built = refero_mcp.build_refero_server()
    assert built is not None
    _name, server = built
    call = server["instance"].request_handlers[types.CallToolRequest]
    req = types.CallToolRequest(
        method="tools/call",
        params=types.CallToolRequestParams(name="propose_styles", arguments=args),
    )
    result = (await call(req)).root

    frames = await _drive(monkeypatch, [_use(refero_mcp.PROPOSE_STYLES_TOOL_ID, args), _DONE])
    shown = _frames(frames, "style_proposal")

    assert bool(shown) is (not result.isError), result.content[0].text
    if shown:
        assert shown == [refero_mcp.style_proposal_payload(args)]


async def test_the_tool_declares_the_shared_schema():
    pytest.importorskip("claude_agent_sdk")
    from mcp import types

    built = refero_mcp.build_refero_server()
    assert built is not None
    listed = (
        await built[1]["instance"].request_handlers[types.ListToolsRequest](
            types.ListToolsRequest(method="tools/list")
        )
    ).root.tools
    [tool] = [t for t in listed if t.name == "propose_styles"]
    assert tool.inputSchema == refero_mcp.PROPOSE_STYLES_SCHEMA


# ── text hygiene ─────────────────────────────────────────────────────────────


def test_control_and_format_characters_are_stripped():
    payload = refero_mcp.style_proposal_payload(
        {
            "message": "Pick‮ one​\x07",
            "styles": [
                _style(1, title="Calm‮Clinic‍", why="Soft⁦ and\x00 quiet"),
                _style(2),
            ],
        }
    )

    assert payload is not None
    assert payload["message"] == "Pick one"
    assert payload["styles"][0]["title"] == "CalmClinic"
    assert payload["styles"][0]["why"] == "Soft and quiet"


def test_a_title_of_only_format_characters_drops_the_style():
    payload = refero_mcp.style_proposal_payload(
        {"styles": [_style(1, title="​‮"), _style(2), _style(3)]}
    )

    assert payload is not None
    assert [s["id"] for s in payload["styles"]] == [_uuid(2), _uuid(3)]


# ── the server-side stop ─────────────────────────────────────────────────────


async def test_the_handler_marks_the_run_as_proposed(configured, run_flags):
    from pocketpaw_ee.cloud.chat import agent_service

    await refero_mcp._propose_styles_handler(_ARGS)

    assert agent_service.styles_proposed() is True
    assert run_flags["styles_proposed"] is True


async def test_a_rejected_proposal_does_not_mark_the_run(configured, run_flags):
    await refero_mcp._propose_styles_handler({"styles": [_style(1)]})

    assert "styles_proposed" not in run_flags


@pytest.mark.parametrize(
    "tool",
    [
        "start_site_from_template",
        "create_html_site",
        "create_landing_site",
        "create_svelte_site",
        "create_react_site",
        "create_dynamic_site",
    ],
)
async def test_create_tools_refuse_after_a_proposal(monkeypatch, tool):
    from pocketpaw_ee.agent.mcp_servers import sites_create
    from pocketpaw_ee.cloud.chat import agent_service

    async def _plan_ok(_workspace_id):
        return None

    monkeypatch.setattr("pocketpaw_ee.sites.service.require_sites_plan", _plan_ok)
    flags: dict = {}
    token = agent_service.bind_run_flags(flags)
    try:
        assert await sites_create._require_sites_plan_or_error("w1", tool=tool) is None
        flags["styles_proposed"] = True
        refused = await sites_create._require_sites_plan_or_error("w1", tool=tool)
        # Edits and reads are not creates: the stop does not touch them.
        assert await sites_create._require_sites_plan_or_error("w1", tool="read_site_file") is None
    finally:
        agent_service.unbind_run_flags(token)

    assert refused is not None and refused["is_error"] is True
    assert "wait for the user's pick" in refused["content"][0]["text"]


async def test_start_site_from_template_refuses_before_creating(monkeypatch):
    """The real create handler stops at the gate: no template copy, no pocket."""
    from pocketpaw_ee.agent.mcp_servers import sites_project
    from pocketpaw_ee.cloud.chat import agent_service

    monkeypatch.setattr(sites_project, "_identity", lambda: ("w1", "u1"))
    monkeypatch.setattr(sites_project, "record_tool_call", lambda **_k: None)

    async def _boom(*_a, **_k):
        raise AssertionError("must not reach the template copy")

    monkeypatch.setattr("pocketpaw_ee.sites.project_tools.find_template", _boom)
    token = agent_service.bind_run_flags({"styles_proposed": True})
    try:
        out = await sites_project._start_site_from_template_handler(
            {"slug": "static", "brief": "A bakery site."}
        )
    finally:
        agent_service.unbind_run_flags(token)

    assert out["is_error"] is True
    assert "wait for the user's pick" in out["content"][0]["text"]


async def test_the_warm_clients_turn_binding_carries_the_flag():
    """A warm SDK client's tools read the turn slot, not their own context."""
    from pocketpaw_ee.cloud.chat import agent_service

    flags: dict = {}
    handle = agent_service.bind_turn("warm-key", agent_service.TurnBinding(run_flags=flags))
    try:
        agent_service.mark_styles_proposed()
        assert agent_service.styles_proposed() is True
    finally:
        agent_service.unbind_turn(handle)
    assert flags == {"styles_proposed": True}
    assert agent_service.styles_proposed() is False


# ── reachable only on a /sites create ────────────────────────────────────────


@pytest.mark.parametrize(
    ("kind", "meta_kwargs", "denied"),
    [
        ("SITES", {}, False),
        ("SITES", {"engine": "svelte"}, False),
        ("SITES", {"pocket_id": "p1"}, True),
        ("SITES", {"pocket_id": "p1", "mode": "chat"}, True),
        ("SITES", {"site_id": "s1"}, True),
        ("SITES", {"brief_id": "b1"}, True),
        ("CHAT", {}, True),
        ("POCKET", {"pocket_id": "p1"}, True),
        ("GENERIC", {}, True),
    ],
)
def test_propose_styles_is_denied_off_a_sites_create(kind, meta_kwargs, denied):
    from pocketpaw_ee.cloud.surface import SurfaceKind, SurfaceMeta, resolve_profile

    profile = resolve_profile(SurfaceKind[kind], SurfaceMeta(**meta_kwargs))

    for name in refero_mcp.PROPOSE_STYLES_TOOL_NAMES:
        assert (name in profile.deny_mcp_tool_ids) is denied, (kind, meta_kwargs, name)


# ── propose only what was looked at ──────────────────────────────────────────


async def test_view_reference_records_the_canonical_preview(monkeypatch, run_flags):
    from pocketpaw.tools.builtin import reference_images

    async def _fetch(url, hosts):
        return b"img"

    monkeypatch.setattr(reference_images, "fetch_image", _fetch)
    monkeypatch.setattr(reference_images, "to_tiles", lambda data: [data])
    monkeypatch.setattr(reference_images, "image_blocks", lambda tiles: [])
    run_flags["viewed_previews"] = set()

    await refero_mcp._view_reference_handler(
        {"preview_url": "  https://IMAGES.refero.design/styles/7.webp#top  "}
    )

    assert run_flags["viewed_previews"] == {_preview(7)}


async def test_a_preview_that_fails_to_load_is_not_recorded(monkeypatch, run_flags):
    from pocketpaw.tools.builtin import reference_images

    async def _fail(url, hosts):
        raise reference_images.ReferenceImageError("nope")

    monkeypatch.setattr(reference_images, "fetch_image", _fail)
    run_flags["viewed_previews"] = set()

    out = await refero_mcp._view_reference_handler({"preview_url": _preview(7)})

    assert out["is_error"] is True
    assert run_flags["viewed_previews"] == set()


def test_unviewed_styles_are_dropped():
    payload = refero_mcp.style_proposal_payload({"styles": [_style(1), _style(99), _style(2)]})

    assert payload is not None
    assert [s["id"] for s in payload["styles"]] == [_uuid(1), _uuid(2)]


async def test_fewer_than_two_viewed_is_an_error_naming_them_and_no_frame(configured, monkeypatch):
    args = {"styles": [_style(1), _style(98, title="Calm Clinic"), _style(99, title="Mono")]}

    out = await refero_mcp._propose_styles_handler(args)
    frames = await _drive(monkeypatch, [_use(refero_mcp.PROPOSE_STYLES_TOOL_ID, args), _DONE])

    assert out["is_error"] is True
    text = out["content"][0]["text"]
    assert "Calm Clinic, Mono" in text
    assert "Open each with view_reference first, then propose again." in text
    assert "Style 1" not in text
    assert _frames(frames, "style_proposal") == []


def test_off_a_run_nothing_counts_as_viewed():
    from pocketpaw_ee.cloud.chat import agent_service

    token = agent_service.bind_run_flags(None)
    try:
        assert agent_service.viewed_previews() == frozenset()
        assert refero_mcp.style_proposal_payload(_ARGS) is None
    finally:
        agent_service.unbind_run_flags(token)


def test_each_run_starts_with_nothing_viewed(monkeypatch):
    from pocketpaw_ee.cloud.chat.runs import run_core

    monkeypatch.undo()  # the real factory, not the autouse fixture's shared dict
    first, second = run_core._new_run_flags(), run_core._new_run_flags()
    first.setdefault("viewed_previews", set()).add(_preview(1))

    assert first is not second
    assert second == {}


def test_views_do_not_leak_between_warm_client_turns():
    from pocketpaw_ee.cloud.chat import agent_service

    turn_a: dict = {}
    turn_b: dict = {}
    handle = agent_service.bind_turn("warm-a", agent_service.TurnBinding(run_flags=turn_a))
    try:
        agent_service.record_viewed_preview(_preview(1))
    finally:
        agent_service.unbind_turn(handle)
    handle = agent_service.bind_turn("warm-a", agent_service.TurnBinding(run_flags=turn_b))
    try:
        assert agent_service.viewed_previews() == frozenset()
    finally:
        agent_service.unbind_turn(handle)

    assert turn_a == {"viewed_previews": {_preview(1)}}
    assert turn_b == {}


def test_the_host_allow_list_holds_even_for_a_viewed_url(run_flags):
    # Defence in depth: view_reference only records on-host previews, but the
    # gate re-checks the host rather than trusting the viewed set alone.
    evil = "https://evil.example/x.png"
    run_flags["viewed_previews"].add(evil)

    payload = refero_mcp.style_proposal_payload(
        {"styles": [_style(1, preview_url=evil), _style(2), _style(3)]}
    )

    assert payload is not None
    assert [s["id"] for s in payload["styles"]] == [_uuid(2), _uuid(3)]
