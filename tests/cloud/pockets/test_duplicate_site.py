# tests/cloud/pockets/test_duplicate_site.py — duplicating a site pocket.
#
# ``pockets.service.duplicate_pocket`` copies exactly the authored fields
# (engine, pattern, rippleSpec, source, keeps_client_bundle, and the project part
# of site_meta) into a new site pocket the caller owns, through
# ``copy_site_snapshot``. These tests pin, per site track, that the copy is
# faithful and independent, that only ``site_meta.project``'s template, framework
# and recipes cross, that the copy gets its
# own draft Site row and nothing else rides along (no sharing, no connectors),
# that a private site stays private, that the copy is never less source-gated
# than a new pocket (source stamp OR create-time stamp), that a successful copy
# writes one ``pocket.duplicated`` audit row, and the refusals: cross-tenant
# (404), unreadable private (403), not a site (422), plan cap (402), no Sites on
# the plan (403). The pocket and its Site land together or not at all.
# Mutation plan: tests/mutations/pocket_duplicate.json.
from __future__ import annotations

from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud._core.errors import PocketLimitError
from pocketpaw_ee.cloud.models.audit_event import AuditEvent
from pocketpaw_ee.cloud.models.pocket import Pocket as PocketDoc
from pocketpaw_ee.cloud.models.site import Site
from pocketpaw_ee.cloud.pockets import service as pockets_service
from pocketpaw_ee.cloud.pockets.dto import DuplicatePocketRequest
from pocketpaw_ee.cloud.shared.errors import Forbidden, NotFound, ValidationError

pytestmark = pytest.mark.usefixtures("mongo_db")

WS = "w1"
OTHER_WS = "w2"
OWNER = "u1"
STRANGER = "u2"

SNAPSHOT_FIELDS = ("engine", "pattern", "rippleSpec", "source", "keeps_client_bundle", "site_meta")

SVELTE_SOURCE = {
    "src/routes/+page.svelte": "<h1>Bakery</h1>\n",
    "src/routes/+page.ts": "export const prerender = true;\n",
}
REACT_SOURCE = {
    "src/App.tsx": "export default function App() { return <h1>Hi</h1>; }\n",
    "paw.dependencies.json": '{"dependencies": {"gsap": "3.12.5"}}',
}
DYNAMIC_SOURCE: dict[str, Any] = {
    "src/routes/+page.svelte": "<ul>{#each rows as r}<li>{r.name}</li>{/each}</ul>\n",
    "objects": [{"name": "guest", "fields": [{"name": "name", "type": "text"}]}],
    "sources": [{"id": "guests", "object": "guest"}],
    "actions": [{"id": "sign", "object": "guest", "op": "insert"}],
    "auth": False,
}
RIPPLE_SPEC: dict[str, Any] = {
    "ui": {"type": "flex", "id": "root", "children": [{"type": "text", "id": "t1"}]},
    "state": {"n": 1},
}

SITES = {
    "svelte": dict(engine="svelte", pattern="landing", source=SVELTE_SOURCE),
    "react": dict(engine="react", pattern="landing", source=REACT_SOURCE, keeps_client_bundle=True),
    "dynamic": dict(engine="svelte", pattern="dynamic", source=DYNAMIC_SOURCE),
    "ripple": dict(engine="ripple", pattern="landing", rippleSpec=RIPPLE_SPEC),
    "project": dict(
        engine="project",
        pattern="landing",
        source={"package.json": "{}", "src/index.ts": "export default {};\n"},
        site_meta={
            "project": {"template": "astro", "framework": "astro", "recipes": ["d1-drizzle"]}
        },
    ),
}


async def _site(workspace: str = WS, **fields: Any) -> PocketDoc:
    fields.setdefault("type", "site")
    fields.setdefault("owner", OWNER)
    fields.setdefault("name", "Bakery")
    doc = PocketDoc(workspace=workspace, **fields)
    await doc.insert()
    return doc


@pytest.fixture(autouse=True)
def sites_plan(monkeypatch) -> dict[str, str]:
    """The workspaces here are synthetic ids with no Workspace doc, so answer the
    real ``require_sites_plan`` gate with a plan that has Sites ("go"). Set
    ``["plan"]`` to a plan outside the catalog ("retired") to make it deny."""
    from pocketpaw_ee.cloud.workspace import service as workspace_service

    state = {"plan": "go"}

    async def _plan(workspace_id: str) -> str:
        return state["plan"]

    monkeypatch.setattr(workspace_service, "get_workspace_plan", _plan)
    return state


def _snapshot(doc: PocketDoc) -> dict[str, Any]:
    return {f: getattr(doc, f) for f in SNAPSHOT_FIELDS}


@pytest.mark.asyncio
@pytest.mark.parametrize("track", sorted(SITES))
async def test_copy_is_faithful_per_track(track: str) -> None:
    src = await _site(
        source_gated=True,
        shared_with=["u9"],
        team=["u8"],
        tool_specs=[{"id": "t"}],
        share_link_token="tok",
        **SITES[track],
    )

    wire = await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})

    assert wire["_id"] != str(src.id)
    copy = await PocketDoc.get(wire["_id"])
    assert copy is not None
    assert _snapshot(copy) == _snapshot(src)
    assert copy.type == "site"
    assert copy.source_gated is True
    assert copy.name == "Bakery (copy)"
    assert copy.owner == OWNER
    assert copy.workspace == WS
    assert copy.template_id is None and copy.template_version is None
    # Nothing outside the snapshot rides along.
    assert copy.shared_with == [] and copy.team == [] and copy.tool_specs == []
    assert copy.share_link_token is None
    assert copy.allowed_connectors == []
    # The copy lists in the gallery through a fresh DRAFT Site of its own.
    sites = await Site.find_all().to_list()
    assert len(sites) == 1
    assert sites[0].pocket_id == wire["_id"]
    assert sites[0].deployed is False


@pytest.mark.asyncio
async def test_copy_carries_only_the_project_part_of_site_meta() -> None:
    """A project copy keeps its starter and recipes; anything else stored under
    ``site_meta`` (a site-specific id, a secret) never crosses."""
    src = await _site(
        engine="project",
        source={"package.json": "{}"},
        site_meta={
            "project": {
                "template": "next",
                "framework": "next",
                "recipes": ["better-auth", 7],
                "d1_database_id": "db-of-the-original",
            },
            "secret_ref": "sk_live_original",
        },
    )

    wire = await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})

    copy = await PocketDoc.get(wire["_id"])
    assert copy.site_meta == {
        "project": {"template": "next", "framework": "next", "recipes": ["better-auth"]}
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("site_meta", [None, {}, {"other": 1}, {"project": "astro"}])
async def test_a_site_without_a_project_part_copies_no_site_meta(site_meta: Any) -> None:
    src = await _site(engine="svelte", source=SVELTE_SOURCE, site_meta=site_meta)

    wire = await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})

    assert (await PocketDoc.get(wire["_id"])).site_meta is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("gate_on", "source_gated", "expected"),
    [
        (True, True, True),
        (True, False, True),  # an SF-2-exempt source does not pass its exemption on
        (False, True, True),  # a gated source stays gated with the gate off
        (False, False, False),
    ],
)
async def test_copy_is_never_less_gated_than_a_new_pocket(
    monkeypatch, gate_on: bool, source_gated: bool, expected: bool
) -> None:
    from pocketpaw.config import get_settings

    monkeypatch.setattr(get_settings(), "sites_source_gate_enabled", gate_on)
    src = await _site(source_gated=source_gated, **SITES["svelte"])
    wire = await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})
    assert (await PocketDoc.get(wire["_id"])).source_gated is expected


@pytest.mark.asyncio
async def test_duplicate_writes_one_audit_row() -> None:
    src = await _site(visibility="private", shared_with=[STRANGER], **SITES["svelte"])
    wire = await pockets_service.duplicate_pocket(WS, STRANGER, str(src.id), {})

    rows = await AuditEvent.find_all().to_list()
    assert len(rows) == 1
    row = rows[0]
    assert row.action == "pocket.duplicated"
    assert row.workspace == WS
    assert row.actor_id == STRANGER
    assert row.target_type == "pocket"
    assert row.target_id == wire["_id"]
    assert row.metadata == {"source_pocket_id": str(src.id), "source_visibility": "private"}


@pytest.mark.asyncio
async def test_refused_duplicate_writes_no_audit_row(sites_plan: dict[str, str]) -> None:
    src = await _site(**SITES["svelte"])
    sites_plan["plan"] = "retired"
    with pytest.raises(Forbidden):
        await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})
    private = await _site(visibility="private", **SITES["svelte"])
    sites_plan["plan"] = "go"
    with pytest.raises(Forbidden):
        await pockets_service.duplicate_pocket(WS, STRANGER, str(private.id), {})
    assert await AuditEvent.find_all().count() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source_visibility", "caller", "expected"),
    [
        ("private", OWNER, "private"),
        ("private", STRANGER, "private"),  # a shared_with collaborator
        ("workspace", OWNER, "workspace"),
        ("public", OWNER, "workspace"),  # never re-publicize
    ],
)
async def test_copy_visibility(source_visibility: str, caller: str, expected: str) -> None:
    src = await _site(visibility=source_visibility, shared_with=[STRANGER], **SITES["svelte"])
    wire = await pockets_service.duplicate_pocket(WS, caller, str(src.id), {})
    copy = await PocketDoc.get(wire["_id"])
    assert copy.visibility == expected
    assert copy.owner == caller


@pytest.mark.asyncio
async def test_default_name_fits_the_name_cap() -> None:
    src = await _site(**{**SITES["svelte"], "name": "x" * 100})
    wire = await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})
    assert wire["name"] == "x" * 93 + " (copy)"


@pytest.mark.asyncio
async def test_at_pocket_cap_writes_nothing(monkeypatch) -> None:
    src = await _site(**SITES["svelte"])

    async def _exceeded(workspace_id: str) -> tuple[bool, int, int | None]:
        return (True, 5, 5)

    monkeypatch.setattr(pockets_service, "_pocket_cap_exceeded", _exceeded)
    with pytest.raises(PocketLimitError):
        await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})
    assert await PocketDoc.find_all().count() == 1
    assert await Site.find_all().count() == 0


@pytest.mark.asyncio
async def test_plan_without_sites_writes_nothing(sites_plan: dict[str, str]) -> None:
    src = await _site(**SITES["svelte"])
    sites_plan["plan"] = "retired"
    with pytest.raises(Forbidden) as exc:
        await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})
    assert exc.value.code == "plan.feature_denied"
    assert await PocketDoc.find_all().count() == 1
    assert await Site.find_all().count() == 0


@pytest.mark.asyncio
async def test_template_copy_is_plan_gated_too(sites_plan: dict[str, str]) -> None:
    sites_plan["plan"] = "retired"
    with pytest.raises(Forbidden):
        await pockets_service.copy_site_snapshot(
            {"engine": "svelte", "source": SVELTE_SOURCE}, workspace_id=WS, owner=OWNER, name="T"
        )
    assert await PocketDoc.find_all().count() == 0


@pytest.mark.asyncio
async def test_failed_site_mint_leaves_no_orphan(monkeypatch, recording_bus) -> None:
    from pocketpaw_ee.sites import service as sites_service

    src = await _site(**SITES["svelte"])

    async def _boom(**_kw: Any) -> None:
        raise RuntimeError("site mint failed")

    monkeypatch.setattr(sites_service, "create_draft_site", _boom)
    with pytest.raises(RuntimeError, match="site mint failed"):
        await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})
    assert [p.id for p in await PocketDoc.find_all().to_list()] == [src.id]
    assert [e for e in recording_bus.events if e.type == "pocket.created"] == []


@pytest.mark.asyncio
async def test_copy_is_deep() -> None:
    src = await _site(**SITES["dynamic"])
    wire = await pockets_service.duplicate_pocket(
        WS, OWNER, str(src.id), DuplicatePocketRequest(name="Guestbook v2")
    )
    copy = await PocketDoc.get(wire["_id"])
    assert copy.name == "Guestbook v2"

    copy.source["objects"][0]["name"] = "changed"
    copy.source["src/routes/+page.svelte"] = "gone"
    await copy.save()

    original = await PocketDoc.get(src.id)
    assert original.source == DYNAMIC_SOURCE


@pytest.mark.asyncio
async def test_copy_site_snapshot_does_not_alias_its_input() -> None:
    # Nested on purpose: pydantic re-builds the top-level dict on construction, so
    # only a nested value can show whether the snapshot was deep-copied.
    snap = {"engine": "svelte", "pattern": "dynamic", "source": {"objects": [{"name": "guest"}]}}
    wire = await pockets_service.copy_site_snapshot(
        snap, workspace_id=WS, owner=OWNER, name="T", template_id="tpl", template_version=3
    )
    snap["source"]["objects"][0]["name"] = "mutated"
    assert wire["source"] == {"objects": [{"name": "guest"}]}
    copy = await PocketDoc.get(wire["_id"])
    assert copy.source == {"objects": [{"name": "guest"}]}
    assert (copy.template_id, copy.template_version) == ("tpl", 3)


@pytest.mark.asyncio
async def test_emits_pocket_created(recording_bus) -> None:
    src = await _site(**SITES["svelte"])
    wire = await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})
    created = [e for e in recording_bus.events if e.type == "pocket.created"]
    assert [e.data["pocket_id"] for e in created] == [wire["_id"]]


@pytest.mark.asyncio
async def test_cross_workspace_is_not_found() -> None:
    # Workspace-visible and owned by the caller: only the tenant filter stops it.
    src = await _site(workspace=OTHER_WS, **SITES["svelte"])
    with pytest.raises(NotFound):
        await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})
    assert await PocketDoc.find(PocketDoc.workspace == WS).count() == 0


@pytest.mark.asyncio
async def test_malformed_id_is_not_found() -> None:
    with pytest.raises(NotFound):
        await pockets_service.duplicate_pocket(WS, OWNER, "not-an-id", {})


@pytest.mark.asyncio
async def test_unreadable_private_pocket_is_forbidden() -> None:
    src = await _site(visibility="private", **SITES["svelte"])
    with pytest.raises(Forbidden):
        await pockets_service.duplicate_pocket(WS, STRANGER, str(src.id), {})
    assert await PocketDoc.find_all().count() == 1


@pytest.mark.asyncio
async def test_shared_private_pocket_is_readable() -> None:
    src = await _site(visibility="private", shared_with=[STRANGER], **SITES["svelte"])
    wire = await pockets_service.duplicate_pocket(WS, STRANGER, str(src.id), {})
    assert wire["owner"] == STRANGER


@pytest.mark.asyncio
async def test_non_site_pocket_is_rejected() -> None:
    src = await _site(type="custom", rippleSpec=RIPPLE_SPEC)
    with pytest.raises(ValidationError):
        await pockets_service.duplicate_pocket(WS, OWNER, str(src.id), {})


@pytest_asyncio.fixture
async def pockets_client() -> AsyncClient:
    """The real pockets router with auth/license pinned to u1 / w1."""
    from fastapi import FastAPI
    from pocketpaw_ee.cloud._core.http import add_error_handler
    from pocketpaw_ee.cloud.license import require_license
    from pocketpaw_ee.cloud.pockets.router import router as pockets_router
    from pocketpaw_ee.cloud.shared.deps import current_user_id, current_workspace_id

    app = FastAPI()
    add_error_handler(app)
    app.include_router(pockets_router, prefix="/api/v1")
    app.dependency_overrides[current_user_id] = lambda: OWNER
    app.dependency_overrides[current_workspace_id] = lambda: WS
    app.dependency_overrides[require_license] = lambda: None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        yield client


@pytest.mark.asyncio
async def test_route_duplicates(pockets_client: AsyncClient) -> None:
    src = await _site(**SITES["react"])

    resp = await pockets_client.post(f"/api/v1/pockets/{src.id}/duplicate", json={"name": "B2"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "B2" and body["type"] == "site" and body["_id"] != str(src.id)

    resp = await pockets_client.post(f"/api/v1/pockets/{src.id}/duplicate")
    assert resp.status_code == 200, resp.text
    assert resp.json()["name"] == "Bakery (copy)"


@pytest.mark.asyncio
async def test_route_refusals(pockets_client: AsyncClient) -> None:
    other = await _site(workspace=OTHER_WS, **SITES["svelte"])
    resp = await pockets_client.post(f"/api/v1/pockets/{other.id}/duplicate")
    assert resp.status_code == 404, resp.text

    plain = await _site(type="custom")
    resp = await pockets_client.post(f"/api/v1/pockets/{plain.id}/duplicate")
    assert resp.status_code == 422, resp.text
