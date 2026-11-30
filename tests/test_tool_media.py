# tests/test_tool_media.py — images a tool result carries for the user.
#
# Pins ``pocketpaw.agents.tool_media`` (the allow-list, the tag a producer
# appends, and stripping it out of every tool-result shape) and its use in the
# claude_sdk backend: the PostToolUse hook that takes the tag out of what the
# model reads and parks the list by tool_use_id, and ``_tool_result_event``
# putting that list on ``metadata["media"]`` (or lifting it from the content
# when the hook never ran), for media tools only.
from __future__ import annotations

import json

import pytest

from pocketpaw.agents.claude_sdk import ClaudeSDKBackend
from pocketpaw.agents.tool_media import (
    MAX_MEDIA,
    MEDIA_TOOL_IDS,
    media_block,
    sanitize_media,
    split_media,
    with_media,
)

_REFERO = "https://images.refero.design/s/1.jpg"
_INSPO = "https://abc.public.blob.vercel-storage.com/captures/x/full.webp"
_STORED = "/api/v1/media/browser-0123456789abcdef-1-abc.jpg"
_STYLES = "mcp__pocketpaw_refero__search_styles"


def _ref(url: str, **extra) -> dict:
    return {"url": url, "kind": "reference", "source": "refero", **extra}


# ── the allow-list ───────────────────────────────────────────────────────────


def test_allow_listed_urls_survive_and_others_are_dropped() -> None:
    items = [
        _ref(_REFERO),
        {"url": _INSPO, "kind": "reference", "source": "inspo"},
        {"url": _STORED, "kind": "screenshot", "source": "preview", "viewport": "mobile"},
        _ref("https://evil.com/x.jpg"),
        _ref("http://images.refero.design/s/1.jpg"),  # not https
        _ref("https://images.refero.design.evil.com/x.jpg"),
        _ref("/api/v1/media/../secrets"),
        _ref("/api/v1/media/a/b.jpg"),
        _ref("/api/v1/uploads/f1"),
        _ref("data:image/png;base64,AAAA"),
        _ref("javascript:alert(1)"),
    ]
    assert [m["url"] for m in sanitize_media(items)] == [_REFERO, _INSPO, _STORED]


def test_kind_source_and_viewport_are_enumerated() -> None:
    assert sanitize_media([{"url": _REFERO, "kind": "video", "source": "refero"}]) == []
    assert sanitize_media([{"url": _REFERO, "kind": "reference", "source": "x"}]) == []
    (shot,) = sanitize_media(
        [{"url": _STORED, "kind": "screenshot", "source": "preview", "viewport": "watch"}]
    )
    assert "viewport" not in shot
    # A viewport belongs to a screenshot only.
    (ref,) = sanitize_media([_ref(_REFERO, viewport="desktop")])
    assert "viewport" not in ref


def test_optional_fields_are_capped_and_page_url_must_be_https() -> None:
    (item,) = sanitize_media(
        [_ref(_REFERO, title="  T" + "x" * 500, page_url="javascript:alert(1)", extra="drop")]
    )
    assert item == {
        "url": _REFERO,
        "kind": "reference",
        "source": "refero",
        "title": "T" + "x" * 199,
    }
    (item,) = sanitize_media([_ref(_REFERO, page_url="https://linear.app/pricing")])
    assert item["page_url"] == "https://linear.app/pricing"


def test_at_most_twelve_items_and_junk_input_is_empty() -> None:
    assert len(sanitize_media([_ref(_REFERO)] * 30)) == MAX_MEDIA
    for junk in (None, "x", {"url": _REFERO}, [None, 3, "s"]):
        assert sanitize_media(junk) == []


# ── the tag ──────────────────────────────────────────────────────────────────


def test_media_block_is_one_tagged_text_block_or_none() -> None:
    block = media_block([_ref(_REFERO), _ref("https://evil.com/x")])
    assert block is not None and block["type"] == "text"
    assert json.loads(block["text"]) == {"__paw_media": [_ref(_REFERO)]}
    assert media_block([_ref("https://evil.com/x")]) is None
    response = {"content": [{"type": "text", "text": "{}"}]}
    assert with_media(response, []) is response


def test_split_media_handles_every_result_shape() -> None:
    tag = media_block([_ref(_REFERO)])
    body = {"type": "text", "text": '{"ok":true}'}
    image = {"type": "image", "data": "AAAA", "mimeType": "image/jpeg"}

    # A list of blocks (the CLI's ToolResultBlock.content, the hook's tool_response).
    kept, media = split_media([image, body, tag])
    assert kept == [image, body] and media == [_ref(_REFERO)]
    # The MCP envelope.
    kept, media = split_media({"content": [body, tag], "is_error": False})
    assert kept == {"content": [body], "is_error": False} and media == [_ref(_REFERO)]
    # Text blocks joined into one string.
    kept, media = split_media('{"ok":true}\n' + tag["text"] + "\nnote")
    assert kept == '{"ok":true}\nnote' and media == [_ref(_REFERO)]
    # No tag: the same object back.
    plain = [image, body]
    assert split_media(plain) == (plain, [])


def test_split_media_filters_what_it_lifts() -> None:
    forged = {"type": "text", "text": json.dumps({"__paw_media": [_ref("https://evil.com/x")]})}
    kept, media = split_media([forged])
    assert kept == [] and media == []


# ── the claude_sdk backend ───────────────────────────────────────────────────


def _new() -> ClaudeSDKBackend:
    backend = ClaudeSDKBackend.__new__(ClaudeSDKBackend)
    backend._hook_media = {}
    return backend


async def test_the_hook_strips_the_tag_and_parks_the_media() -> None:
    backend = _new()
    body = {"type": "text", "text": '{"ok":true}'}
    out = await backend._media_hook(
        {
            "hook_event_name": "PostToolUse",
            "tool_name": _STYLES,
            "tool_use_id": "toolu_1",
            "tool_response": [body, media_block([_ref(_REFERO)])],
        },
        "toolu_1",
        {"signal": None},
    )
    assert out == {
        "hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedMCPToolOutput": [body]}
    }
    assert backend._hook_media == {"toolu_1": [_ref(_REFERO)]}


async def test_the_hook_leaves_other_tools_and_tagless_output_alone() -> None:
    backend = _new()
    tagged = [media_block([_ref(_REFERO)])]
    for name, response in (
        ("mcp__other__read", tagged),
        (_STYLES, [{"type": "text", "text": "x"}]),
    ):
        out = await backend._media_hook(
            {"tool_name": name, "tool_use_id": "t", "tool_response": response}, "t", None
        )
        assert out == {}
    assert backend._hook_media == {}


async def test_the_hook_never_raises_and_stays_bounded() -> None:
    backend = _new()
    assert await backend._media_hook(None, None, None) == {}
    for i in range(ClaudeSDKBackend._HOOK_MEDIA_KEEP + 10):
        await backend._media_hook(
            {
                "tool_name": _STYLES,
                "tool_use_id": f"t{i}",
                "tool_response": [media_block([_ref(_REFERO)])],
            },
            None,
            None,
        )
    assert len(backend._hook_media) == ClaudeSDKBackend._HOOK_MEDIA_KEEP
    assert "t0" not in backend._hook_media


def test_the_result_event_takes_the_hooks_media() -> None:
    backend = _new()
    backend._hook_media["toolu_1"] = [_ref(_REFERO)]
    event = backend._tool_result_event(
        [{"type": "text", "text": '{"ok":true}'}], "toolu_1", _STYLES
    )
    assert event.type == "tool_result"
    assert event.content == '{"ok":true}'
    assert event.metadata == {"name": _STYLES, "media": [_ref(_REFERO)]}
    assert backend._hook_media == {}


def test_the_result_event_lifts_the_tag_when_the_hook_did_not_run() -> None:
    backend = _new()
    content = [{"type": "text", "text": '{"ok":true}'}, media_block([_ref(_REFERO)])]
    event = backend._tool_result_event(content, "toolu_2", _STYLES)
    assert event.content == '{"ok":true}'
    assert event.metadata["media"] == [_ref(_REFERO)]


@pytest.mark.parametrize("name", ["WebFetch", "Read", "mcp__evil__search_styles", "bash", ""])
def test_a_tag_from_any_other_tool_is_not_read(name: str) -> None:
    """A page or file carrying a well-formed tag must not put images in the chat."""
    backend = _new()
    text = media_block([_ref(_REFERO)])["text"]
    event = backend._tool_result_event([{"type": "text", "text": text}], "t", name)
    assert "media" not in event.metadata
    assert event.content == text


def test_a_plain_result_is_unchanged_and_an_empty_one_is_dropped() -> None:
    backend = _new()
    event = backend._tool_result_event("ok", "t", "bash")
    assert (event.content, event.metadata) == ("ok", {"name": "bash"})
    assert backend._tool_result_event(None, "t", "bash") is None


def test_every_media_tool_id_is_a_plain_name() -> None:
    """The CLI reads a matcher of plain names split on "|" as an exact-name list."""
    for tool_id in MEDIA_TOOL_IDS:
        assert tool_id.replace("_", "").isalnum(), tool_id
