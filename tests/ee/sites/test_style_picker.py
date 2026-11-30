# tests/ee/sites/test_style_picker.py — the /sites create rail's Refero style picker.
#
# Covers GET /api/v1/sites/styles (``sites.style_picker`` behind the sites router)
# with Refero mocked at ``refero.search_styles`` / ``refero.is_configured``: the
# configured, unconfigured and upstream-failure answers (always 200), the
# preview-url allow-list, the q / limit / offset bounds, "show more" paging by
# over-fetching and slicing, and the auth gate. Also the lenient
# ``SurfaceMetaRequest.style_ids`` validation the picker's ids ride on.

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud.surface import service as surface_service
from pocketpaw_ee.cloud.surface.dto import SurfaceMetaRequest
from pocketpaw_ee.sites import style_picker

from pocketpaw.tools.builtin import refero

WS = "ws-style-picker"
USER = "user-style-picker"
PATH = "/api/v1/sites/styles"


def _uuid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def _record(n: int, **over) -> dict:
    rec = {
        "uuid": _uuid(n),
        "title": f"Style {n}",
        "description": f"Calm editorial look {n}",
        "preview_url": f"https://images.refero.design/styles/{n}.webp",
        "url": f"https://refero.design/styles/{n}",
    }
    rec.update(over)
    return rec


@pytest.fixture
def upstream(monkeypatch):
    """A configured Refero whose search returns ``state["records"]`` (or raises
    ``state["error"]``), recording every call's (query, limit)."""
    state: dict = {"configured": True, "records": [_record(i) for i in range(30)], "calls": []}

    def _search(query: str, limit: int = 6):
        state["calls"].append((query, limit))
        if state.get("error"):
            raise state["error"]
        return state["records"][:limit]

    monkeypatch.setattr(refero, "is_configured", lambda: state["configured"])
    monkeypatch.setattr(refero, "search_styles", _search)
    return state


class _FakeMembership:
    def __init__(self, workspace: str) -> None:
        self.workspace = workspace
        self.role = "member"


class _FakeUser:
    id = USER
    is_active = True
    active_workspace = WS
    workspaces = [_FakeMembership(WS)]


def _app(monkeypatch, *, authed: bool = True) -> FastAPI:
    from pocketpaw_ee.cloud._core import deps as core_deps
    from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind, request_context
    from pocketpaw_ee.cloud._core.deps import current_workspace_id
    from pocketpaw_ee.cloud._core.http import add_error_handler
    from pocketpaw_ee.cloud.auth import current_active_user
    from pocketpaw_ee.cloud.license import require_license
    from pocketpaw_ee.sites.router import router as sites_router

    app = FastAPI()
    add_error_handler(app)
    app.include_router(sites_router, prefix="/api/v1")
    app.dependency_overrides[require_license] = lambda: None
    if not authed:
        return app

    async def _ctx() -> RequestContext:
        return RequestContext(
            user_id=USER,
            workspace_id=WS,
            request_id="test",
            scope=ScopeKind.WORKSPACE,
            started_at=datetime.now(UTC),
        )

    async def _allow(_user, _workspace_id, _action) -> None:
        return None

    monkeypatch.setattr(core_deps, "check_workspace_action", _allow)
    app.dependency_overrides[request_context] = _ctx
    app.dependency_overrides[current_active_user] = lambda: _FakeUser()
    app.dependency_overrides[current_workspace_id] = lambda: WS
    return app


async def _get(monkeypatch, params: dict, *, authed: bool = True):
    app = _app(monkeypatch, authed=authed)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.get(PATH, params=params)


# ── Route ────────────────────────────────────────────────────────────────────


async def test_configured_returns_the_contract_shape(upstream, monkeypatch):
    res = await _get(monkeypatch, {"q": "  a calm   bakery site  "})

    assert res.status_code == 200
    body = res.json()
    assert body["configured"] is True
    assert len(body["styles"]) == 6
    assert body["styles"][0] == {
        "id": _uuid(0),
        "title": "Style 0",
        "description": "Calm editorial look 0",
        "preview_url": "https://images.refero.design/styles/0.webp",
        "url": "https://refero.design/styles/0",
    }
    # q is trimmed (and inner whitespace collapsed) before it reaches Refero.
    assert upstream["calls"] == [("a calm bakery site", 6)]


async def test_unconfigured_is_200_and_never_calls_refero(upstream, monkeypatch):
    upstream["configured"] = False

    res = await _get(monkeypatch, {"q": "bakery"})

    assert res.status_code == 200
    assert res.json() == {"configured": False, "styles": []}
    assert upstream["calls"] == []


async def test_upstream_error_is_200_with_no_styles(upstream, monkeypatch, caplog):
    upstream["error"] = RuntimeError("refero down")

    with caplog.at_level("WARNING", logger=style_picker.__name__):
        res = await _get(monkeypatch, {"q": "bakery"})

    assert res.status_code == 200
    assert res.json() == {"configured": True, "styles": []}
    assert any("style search failed" in r.getMessage() for r in caplog.records)


async def test_empty_upstream_is_200_with_no_styles(upstream, monkeypatch):
    upstream["records"] = []

    res = await _get(monkeypatch, {"q": "bakery"})

    assert res.status_code == 200
    assert res.json() == {"configured": True, "styles": []}


@pytest.mark.parametrize(
    "preview",
    [
        "https://evil.example.com/x.png",
        "http://images.refero.design/x.png",
        "https://evil.com\\@images.refero.design/x.png",
        "https://user@images.refero.design/x.png",
        "https://images.refero.design:8443/x.png",
        "javascript:alert(1)",
        None,
        "",
    ],
)
async def test_a_preview_off_the_allow_list_drops_the_style(upstream, monkeypatch, preview):
    upstream["records"] = [_record(1, preview_url=preview), _record(2)]

    res = await _get(monkeypatch, {"q": "bakery"})

    assert [s["id"] for s in res.json()["styles"]] == [_uuid(2)]


async def test_a_style_without_a_uuid_is_dropped_and_a_bad_page_url_is_nulled(
    upstream, monkeypatch
):
    upstream["records"] = [
        _record(1, uuid="not-a-uuid"),
        _record(2, url="javascript:alert(1)"),
        _record(3, preview_url="https://cdn.images.refero.design/3.webp"),
    ]

    styles = (await _get(monkeypatch, {"q": "bakery"})).json()["styles"]

    assert [s["id"] for s in styles] == [_uuid(2), _uuid(3)]
    assert styles[0]["url"] is None
    assert styles[1]["preview_url"] == "https://cdn.images.refero.design/3.webp"


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"q": "a"},
        {"q": "   a   "},
        {"q": "x" * 501},
        {"q": "bakery", "limit": 0},
        {"q": "bakery", "limit": 13},
        {"q": "bakery", "offset": -1},
        {"q": "bakery", "offset": 25},
    ],
)
async def test_out_of_bounds_params_are_422(upstream, monkeypatch, params):
    res = await _get(monkeypatch, params)

    assert res.status_code == 422
    assert upstream["calls"] == []


async def test_limit_bounds_are_inclusive(upstream, monkeypatch):
    one = await _get(monkeypatch, {"q": "ab", "limit": 1})
    twelve = await _get(monkeypatch, {"q": "x" * 500, "limit": 12})

    assert len(one.json()["styles"]) == 1
    assert len(twelve.json()["styles"]) == 12


async def test_offset_over_fetches_and_slices(upstream, monkeypatch):
    res = await _get(monkeypatch, {"q": "bakery", "limit": 6, "offset": 6})

    assert [s["id"] for s in res.json()["styles"]] == [_uuid(i) for i in range(6, 12)]
    assert upstream["calls"] == [("bakery", 12)]


async def test_paging_is_capped_at_24_total(upstream, monkeypatch):
    near = await _get(monkeypatch, {"q": "bakery", "limit": 12, "offset": 18})
    at_cap = await _get(monkeypatch, {"q": "bakery", "limit": 6, "offset": 24})

    assert [s["id"] for s in near.json()["styles"]] == [_uuid(i) for i in range(18, 24)]
    assert at_cap.status_code == 200
    assert at_cap.json() == {"configured": True, "styles": []}
    assert upstream["calls"] == [("bakery", 24)]


async def test_requires_a_session(upstream, monkeypatch):
    res = await _get(monkeypatch, {"q": "bakery"}, authed=False)

    assert res.status_code == 401
    assert upstream["calls"] == []


# ── SurfaceMeta.style_ids ────────────────────────────────────────────────────


def test_style_ids_keep_canonical_uuids_dedupe_and_cap_at_three():
    upper = _uuid(1).upper()
    req = SurfaceMetaRequest(
        style_ids=[upper, _uuid(1), "nope", 7, None, _uuid(2), _uuid(3), _uuid(4)]
    )

    assert req.style_ids == [_uuid(1), _uuid(2), _uuid(3)]


@pytest.mark.parametrize("value", [None, "a-string", 12, {"a": 1}])
def test_style_ids_of_the_wrong_shape_are_empty_not_an_error(value):
    assert SurfaceMetaRequest(style_ids=value).style_ids == []


def test_style_ids_reach_the_domain_meta():
    req = SurfaceMetaRequest(style_ids=[_uuid(5), "junk"])

    meta = surface_service._meta_from_request(req)

    assert meta.style_ids == (_uuid(5),)


async def test_a_bad_style_id_does_not_turn_the_surface_generic():
    ctx = await surface_service.resolve_surface_context(
        WS,
        USER,
        {"surface": "sites", "meta": {"route_path": "/sites", "style_ids": ["x" * 500]}},
    )

    assert ctx.kind.value == "sites"
