# tests/cloud/growth/test_router.py — HTTP-layer tests for
# ``ee/cloud/growth/router.py``. Follows the cycles-router test pattern: build
# a FastAPI app with the growth router + a fixed RequestContext override per
# workspace (w1/w2 clients), mongomock-backed Beanie via the shared
# ``mongo_db`` fixture. Covers create/get/list/update wiring, list filters,
# the duplicate-domain 409, and — parametrized across get/update/list —
# cross-tenant isolation (foreign ids 404, foreign rows never listed).
#
# Created 2026-07-27 (feat/growth-g1): first slice of /growth.
# Updated 2026-07-28 (feat/growth-api-scale): the list route returns the
# {items, next_cursor, total} page envelope, so every list assertion here reads
# ``.json()["items"]``. The scale surface itself (q / sort / cursor / facets)
# is covered in test_list_query.py.
# Updated 2026-07-27 (feat/growth-g2): bulk-ingestion coverage — POST /bulk
# idempotency (20 rows twice → second run all-updated), mixed-validity payloads
# (bad rows become indexed error entries, good rows land), the 501-row 422 cap,
# and cross-tenant scoping (bulk rows land only in the caller's workspace).

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind, request_context
from pocketpaw_ee.cloud._core.deps import current_workspace_id
from pocketpaw_ee.cloud._core.http import add_error_handler
from pocketpaw_ee.cloud.auth import current_active_user
from pocketpaw_ee.cloud.growth.router import router as growth_router
from pocketpaw_ee.cloud.license import require_license


# G-4 — the growth routes now carry real RBAC guards
# (``growth.read`` / ``growth.write`` / ``growth.manage``), so the test app has
# to supply an authenticated user + active workspace the guard can resolve.
# ``role`` drives the guard's verdict, so a test can drive an under-privileged
# caller by building the app at a lower tier.
class _FakeMembership:
    def __init__(self, workspace: str, role: str = "admin") -> None:
        self.workspace = workspace
        self.role = role


class _FakeUser:
    def __init__(self, user_id: str, workspace_id: str, role: str = "admin") -> None:
        self.id = user_id
        self.active_workspace = workspace_id
        self.workspaces = [_FakeMembership(workspace=workspace_id, role=role)]


def _make_ctx(workspace_id: str | None, user_id: str = "u1") -> RequestContext:
    return RequestContext(
        user_id=user_id,
        workspace_id=workspace_id,
        request_id="test",
        scope=ScopeKind.WORKSPACE,
        started_at=datetime.now(UTC),
    )


def _build_app(
    workspace_id: str | None = "w1", user_id: str = "u1", role: str = "admin"
) -> FastAPI:
    app = FastAPI()
    add_error_handler(app)
    app.include_router(growth_router, prefix="/api/v1")

    async def _ctx() -> RequestContext:
        return _make_ctx(workspace_id, user_id)

    user = _FakeUser(user_id, workspace_id or "w1", role=role)
    app.dependency_overrides[request_context] = _ctx
    app.dependency_overrides[require_license] = lambda: None
    app.dependency_overrides[current_active_user] = lambda: user
    app.dependency_overrides[current_workspace_id] = lambda: user.active_workspace
    return app


@pytest_asyncio.fixture
async def w1_client(mongo_db: Any) -> AsyncClient:
    app = _build_app(workspace_id="w1")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


@pytest_asyncio.fixture
async def w2_client(mongo_db: Any) -> AsyncClient:
    app = _build_app(workspace_id="w2")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


def _payload(**overrides: Any) -> dict[str, Any]:
    base = {
        "name": "Sam Founder",
        "company": "Acme Dental",
        "domain": "acme-dental.com",
        "source": "manual",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# CRUD wiring
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_returns_prospect_with_defaults(w1_client):
    resp = await w1_client.post("/api/v1/growth/prospects", json=_payload())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["workspace_id"] == "w1"
    assert body["name"] == "Sam Founder"
    assert body["company"] == "Acme Dental"
    assert body["domain"] == "acme-dental.com"
    assert body["source"] == "manual"
    # Spec defaults.
    assert body["tier"] == "unqualified"
    assert body["status"] == "new"
    assert body["research_brief"] == ""
    assert body["emails"] == []
    assert body["linkedin_url"] is None
    assert body["whatsapp_number"] is None
    assert body["opted_in"] is False
    assert body["id"]
    assert body["created_at"]


@pytest.mark.asyncio
async def test_create_normalises_domain(w1_client):
    resp = await w1_client.post(
        "/api/v1/growth/prospects",
        json=_payload(domain="https://www.Acme-Dental.com/about"),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["domain"] == "acme-dental.com"


@pytest.mark.asyncio
async def test_create_duplicate_domain_is_409(w1_client):
    assert (await w1_client.post("/api/v1/growth/prospects", json=_payload())).status_code == 200
    resp = await w1_client.post("/api/v1/growth/prospects", json=_payload(name="Someone Else"))
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "prospect.domain_taken"


@pytest.mark.asyncio
async def test_create_rejects_bad_source(w1_client):
    resp = await w1_client.post("/api/v1/growth/prospects", json=_payload(source="scraped"))
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_get_roundtrips(w1_client):
    created = (await w1_client.post("/api/v1/growth/prospects", json=_payload())).json()
    resp = await w1_client.get(f"/api/v1/growth/prospects/{created['id']}")
    assert resp.status_code == 200
    fetched = resp.json()
    # Mongo truncates datetimes to milliseconds on persist, so the create
    # response (pre-persist, microsecond precision) differs in the timestamp
    # tail — compare everything else exactly.
    drop = {"created_at", "updated_at"}
    assert {k: v for k, v in fetched.items() if k not in drop} == {
        k: v for k, v in created.items() if k not in drop
    }


@pytest.mark.asyncio
async def test_update_patches_only_sent_fields(w1_client):
    created = (await w1_client.post("/api/v1/growth/prospects", json=_payload())).json()
    resp = await w1_client.patch(
        f"/api/v1/growth/prospects/{created['id']}",
        json={"tier": "a", "status": "qualified", "emails": ["sam@acme-dental.com"]},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["tier"] == "a"
    assert body["status"] == "qualified"
    assert body["emails"] == ["sam@acme-dental.com"]
    # Untouched fields survive.
    assert body["name"] == "Sam Founder"
    assert body["domain"] == "acme-dental.com"


@pytest.mark.asyncio
async def test_update_rejects_bad_tier(w1_client):
    created = (await w1_client.post("/api/v1/growth/prospects", json=_payload())).json()
    resp = await w1_client.patch(f"/api/v1/growth/prospects/{created['id']}", json={"tier": "s"})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_list_filters_by_tier_status_source(w1_client):
    await w1_client.post("/api/v1/growth/prospects", json=_payload())
    await w1_client.post(
        "/api/v1/growth/prospects",
        json=_payload(domain="beta.io", company="Beta", tier="a", source="clay"),
    )
    await w1_client.post(
        "/api/v1/growth/prospects",
        json=_payload(domain="gamma.io", company="Gamma", tier="a", source="directory"),
    )

    resp = await w1_client.get("/api/v1/growth/prospects")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 3

    resp = await w1_client.get("/api/v1/growth/prospects", params={"tier": "a"})
    assert {p["domain"] for p in resp.json()["items"]} == {"beta.io", "gamma.io"}

    resp = await w1_client.get("/api/v1/growth/prospects", params={"source": "clay"})
    assert [p["domain"] for p in resp.json()["items"]] == ["beta.io"]

    resp = await w1_client.get("/api/v1/growth/prospects", params={"status": "new"})
    assert len(resp.json()["items"]) == 3

    resp = await w1_client.get(
        "/api/v1/growth/prospects", params={"tier": "a", "source": "directory"}
    )
    assert [p["domain"] for p in resp.json()["items"]] == ["gamma.io"]


@pytest.mark.asyncio
async def test_list_rejects_unknown_filter_value(w1_client):
    resp = await w1_client.get("/api/v1/growth/prospects", params={"tier": "platinum"})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Bulk ingestion — POST /bulk
# ---------------------------------------------------------------------------


def _bulk_rows(n: int, source: str = "clay") -> list[dict[str, Any]]:
    return [
        {
            "name": f"Contact {i}",
            "company": f"Company {i}",
            "domain": f"company-{i}.com",
            "source": source,
        }
        for i in range(n)
    ]


@pytest.mark.asyncio
async def test_bulk_ingest_is_idempotent(w1_client):
    """POSTing the same 20 rows twice: first run creates all, second run
    updates all — never duplicates (upsert keyed on workspace+domain)."""
    rows = _bulk_rows(20)

    first = await w1_client.post("/api/v1/growth/prospects/bulk", json={"rows": rows})
    assert first.status_code == 200, first.text
    assert first.json() == {
        "created": 20,
        "updated": 0,
        "errors": [],
        "batch_id": None,
        "batch_capped": False,
    }

    second = await w1_client.post("/api/v1/growth/prospects/bulk", json={"rows": rows})
    assert second.status_code == 200, second.text
    assert second.json() == {
        "created": 0,
        "updated": 20,
        "errors": [],
        "batch_id": None,
        "batch_capped": False,
    }

    listed = await w1_client.get("/api/v1/growth/prospects", params={"limit": 500})
    assert len(listed.json()["items"]) == 20
    assert listed.json()["total"] == 20


@pytest.mark.asyncio
async def test_bulk_ingest_mixed_validity_records_errors_and_lands_good_rows(w1_client):
    """A bad row becomes an indexed error entry; the rows around it land."""
    rows = [
        _payload(domain="alpha.io", company="Alpha"),
        _payload(domain="bad.io", source="scraped"),  # invalid enum → error at index 1
        {"name": "No Domain", "company": "Ghost", "source": "manual"},  # missing domain → index 2
        _payload(domain="omega.io", company="Omega"),
    ]

    resp = await w1_client.post("/api/v1/growth/prospects/bulk", json={"rows": rows})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 2
    assert body["updated"] == 0
    assert [e["index"] for e in body["errors"]] == [1, 2]
    for err in body["errors"]:
        assert err["code"] == "prospect.invalid_row"
        assert err["message"]

    listed = await w1_client.get("/api/v1/growth/prospects")
    assert {p["domain"] for p in listed.json()["items"]} == {"alpha.io", "omega.io"}


@pytest.mark.asyncio
async def test_bulk_ingest_updates_existing_and_creates_new_in_one_call(w1_client):
    """A payload mixing known and new domains splits into updated + created."""
    await w1_client.post("/api/v1/growth/prospects", json=_payload(domain="alpha.io"))

    rows = [
        _payload(domain="alpha.io", name="Refreshed Contact", tier="a"),
        _payload(domain="brand-new.io", company="Brand New"),
    ]
    resp = await w1_client.post("/api/v1/growth/prospects/bulk", json={"rows": rows})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "created": 1,
        "updated": 1,
        "errors": [],
        "batch_id": None,
        "batch_capped": False,
    }

    listed = (await w1_client.get("/api/v1/growth/prospects")).json()["items"]
    by_domain = {p["domain"]: p for p in listed}
    assert by_domain["alpha.io"]["name"] == "Refreshed Contact"
    assert by_domain["alpha.io"]["tier"] == "a"


@pytest.mark.asyncio
async def test_bulk_ingest_rejects_more_than_500_rows(w1_client):
    resp = await w1_client.post("/api/v1/growth/prospects/bulk", json={"rows": _bulk_rows(501)})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_bulk_ingest_is_workspace_scoped(w1_client, w2_client):
    """Bulk rows land only in the caller's workspace: w2 sees none of w1's
    ingested rows, and the same domains ingested by w2 create fresh rows."""
    rows = _bulk_rows(3)
    resp = await w1_client.post("/api/v1/growth/prospects/bulk", json={"rows": rows})
    assert resp.json() == {
        "created": 3,
        "updated": 0,
        "errors": [],
        "batch_id": None,
        "batch_capped": False,
    }

    # w2 sees nothing from w1's ingest.
    assert (await w2_client.get("/api/v1/growth/prospects")).json()["items"] == []

    # The same domains in w2 are creates (fresh rows), not cross-tenant updates.
    resp = await w2_client.post("/api/v1/growth/prospects/bulk", json={"rows": rows})
    assert resp.json() == {
        "created": 3,
        "updated": 0,
        "errors": [],
        "batch_id": None,
        "batch_capped": False,
    }

    w1_listed = (await w1_client.get("/api/v1/growth/prospects")).json()["items"]
    w2_listed = (await w2_client.get("/api/v1/growth/prospects")).json()["items"]
    assert len(w1_listed) == 3 and len(w2_listed) == 3
    assert {p["id"] for p in w1_listed}.isdisjoint({p["id"] for p in w2_listed})


# ---------------------------------------------------------------------------
# Tenancy — a foreign workspace's ids 404, its rows never list.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("op", ["get", "update", "list"])
async def test_cross_tenant_access_is_isolated(w1_client, w2_client, op):
    """A prospect created in w1 is invisible to w2: GET and PATCH by id 404
    (existence never leaks), and w2's list never contains it."""
    created = (await w1_client.post("/api/v1/growth/prospects", json=_payload())).json()

    if op == "get":
        resp = await w2_client.get(f"/api/v1/growth/prospects/{created['id']}")
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "prospect.not_found"
    elif op == "update":
        resp = await w2_client.patch(
            f"/api/v1/growth/prospects/{created['id']}", json={"tier": "a"}
        )
        assert resp.status_code == 404
        # The cross-tenant PATCH must not have mutated the row.
        same = (await w1_client.get(f"/api/v1/growth/prospects/{created['id']}")).json()
        assert same["tier"] == "unqualified"
    else:  # list
        resp = await w2_client.get("/api/v1/growth/prospects")
        assert resp.status_code == 200
        assert resp.json()["items"] == []
        assert resp.json()["total"] == 0


# ---------------------------------------------------------------------------
# A prospect can be just a domain (feat/growth-projects)
#
# A pasted import arrives as bare domains. ``name`` / ``company`` mean "not yet
# known" when empty; ``domain`` stays required because it IS the identity.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_accepts_a_bare_domain(w1_client):
    resp = await w1_client.post(
        "/api/v1/growth/prospects",
        json={"domain": "northwinddental.com", "source": "directory"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["domain"] == "northwinddental.com"
    # Empty means "not yet known" — never a placeholder word.
    assert body["name"] == ""
    assert body["company"] == ""
    assert "unknown" not in resp.text.lower()


@pytest.mark.asyncio
async def test_create_still_requires_a_domain(w1_client):
    resp = await w1_client.post("/api/v1/growth/prospects", json={"source": "manual"})
    assert resp.status_code == 422
    blank = await w1_client.post(
        "/api/v1/growth/prospects", json={"domain": "  ", "source": "manual"}
    )
    assert blank.status_code == 422


@pytest.mark.asyncio
async def test_bulk_ingest_accepts_bare_domain_rows(w1_client):
    """The honest shape of an import: a list of domains, one per line."""
    rows = [{"domain": d, "source": "directory"} for d in ("a-co.com", "b-co.com", "c-co.com")]
    resp = await w1_client.post("/api/v1/growth/prospects/bulk", json={"rows": rows})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 3
    assert body["errors"] == []

    listed = (await w1_client.get("/api/v1/growth/prospects")).json()
    assert listed["total"] == 3
    assert {item["domain"] for item in listed["items"]} == {"a-co.com", "b-co.com", "c-co.com"}
    assert all(item["name"] == "" and item["company"] == "" for item in listed["items"])


@pytest.mark.asyncio
async def test_research_fills_in_a_bare_domain_later(w1_client):
    """The whole point of allowing the empty row: it gets enriched in place,
    on the same (workspace, domain) identity — no duplicate."""
    created = (
        await w1_client.post(
            "/api/v1/growth/prospects",
            json={"domain": "northwinddental.com", "source": "directory"},
        )
    ).json()
    patched = await w1_client.patch(
        f"/api/v1/growth/prospects/{created['id']}",
        json={"name": "Dr Nguyen", "company": "Northwind Dental", "tier": "b"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Dr Nguyen"
    assert patched.json()["company"] == "Northwind Dental"
    assert patched.json()["domain"] == "northwinddental.com"
    assert patched.json()["id"] == created["id"]


# ---------------------------------------------------------------------------
# Project scoping (feat/growth-projects)
#
# An agency runs one outbound pipeline per client, and ``cloud/projects`` is
# already that container. Growth consumes it the way tasks and cycles do:
# nullable, validated at entry, an optional filter on the reads.
# ---------------------------------------------------------------------------


async def _make_project(workspace_id: str, name: str = "Client A") -> str:
    from pocketpaw_ee.cloud.models.project import Project as _ProjectDoc

    doc = _ProjectDoc(
        workspace=workspace_id,
        name=name,
        description="",
        color="",
        lead_id=None,
        status="active",
        created_by="u1",
    )
    await doc.insert()
    return str(doc.id)


@pytest.mark.asyncio
async def test_create_assigns_a_project(w1_client, mongo_db):
    project_id = await _make_project("w1")
    resp = await w1_client.post("/api/v1/growth/prospects", json=_payload(project_id=project_id))
    assert resp.status_code == 200, resp.text
    assert resp.json()["project_id"] == project_id


@pytest.mark.asyncio
async def test_create_without_a_project_is_unchanged(w1_client):
    """A workspace that doesn't use projects sees exactly what it saw before."""
    resp = await w1_client.post("/api/v1/growth/prospects", json=_payload())
    assert resp.status_code == 200, resp.text
    assert resp.json()["project_id"] is None


@pytest.mark.asyncio
async def test_create_rejects_a_foreign_or_missing_project(w1_client, mongo_db):
    """Another tenant's project is a hard error, and indistinguishable from a
    project that never existed — existence must not leak either way."""
    foreign = await _make_project("w2")
    resp = await w1_client.post("/api/v1/growth/prospects", json=_payload(project_id=foreign))
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "project.not_found"

    ghost = await w1_client.post(
        "/api/v1/growth/prospects",
        json=_payload(domain="other.com", project_id="507f1f77bcf86cd799439011"),
    )
    assert ghost.status_code == 404
    assert ghost.json()["error"]["code"] == "project.not_found"

    # Nothing was written on either refusal.
    assert (await w1_client.get("/api/v1/growth/prospects")).json()["total"] == 0


@pytest.mark.asyncio
async def test_list_and_facets_scope_to_one_project(w1_client, mongo_db):
    a = await _make_project("w1", "Client A")
    b = await _make_project("w1", "Client B")
    await w1_client.post(
        "/api/v1/growth/prospects", json=_payload(domain="a1.com", project_id=a, tier="a")
    )
    await w1_client.post(
        "/api/v1/growth/prospects", json=_payload(domain="a2.com", project_id=a, tier="b")
    )
    await w1_client.post(
        "/api/v1/growth/prospects", json=_payload(domain="b1.com", project_id=b, tier="a")
    )
    await w1_client.post("/api/v1/growth/prospects", json=_payload(domain="loose.com"))

    everything = (await w1_client.get("/api/v1/growth/prospects")).json()
    assert everything["total"] == 4

    scoped = (await w1_client.get("/api/v1/growth/prospects", params={"project_id": a})).json()
    assert scoped["total"] == 2
    assert {i["domain"] for i in scoped["items"]} == {"a1.com", "a2.com"}

    # Empty string is the "no client assigned" bucket, not "every project".
    unassigned = (await w1_client.get("/api/v1/growth/prospects", params={"project_id": ""})).json()
    assert unassigned["total"] == 1
    assert unassigned["items"][0]["domain"] == "loose.com"

    # The chips describe the client being viewed, not the whole workspace.
    facets = (
        await w1_client.get("/api/v1/growth/prospects/facets", params={"project_id": a})
    ).json()
    assert facets["tier"]["a"] == 1
    assert facets["tier"]["b"] == 1
    assert facets["status"]["new"] == 2


@pytest.mark.asyncio
async def test_search_respects_the_project_scope(w1_client, mongo_db):
    a = await _make_project("w1", "Client A")
    await w1_client.post(
        "/api/v1/growth/prospects",
        json=_payload(domain="a1.com", company="Northwind Dental", project_id=a),
    )
    await w1_client.post(
        "/api/v1/growth/prospects",
        json=_payload(domain="b1.com", company="Northwind Dental"),
    )

    both = (await w1_client.get("/api/v1/growth/prospects", params={"q": "northwind"})).json()
    assert both["total"] == 2
    scoped = (
        await w1_client.get("/api/v1/growth/prospects", params={"q": "northwind", "project_id": a})
    ).json()
    assert scoped["total"] == 1
    assert scoped["items"][0]["domain"] == "a1.com"


@pytest.mark.asyncio
async def test_patch_reassigns_and_clears_the_project(w1_client, mongo_db):
    a = await _make_project("w1", "Client A")
    b = await _make_project("w1", "Client B")
    created = (await w1_client.post("/api/v1/growth/prospects", json=_payload(project_id=a))).json()

    moved = await w1_client.patch(
        f"/api/v1/growth/prospects/{created['id']}", json={"project_id": b}
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["project_id"] == b

    # Omitting the field leaves the assignment alone.
    untouched = await w1_client.patch(
        f"/api/v1/growth/prospects/{created['id']}", json={"tier": "a"}
    )
    assert untouched.json()["project_id"] == b

    # An empty string is the explicit un-assign.
    cleared = await w1_client.patch(
        f"/api/v1/growth/prospects/{created['id']}", json={"project_id": ""}
    )
    assert cleared.json()["project_id"] is None


@pytest.mark.asyncio
async def test_patch_rejects_a_foreign_project(w1_client, mongo_db):
    foreign = await _make_project("w2")
    created = (await w1_client.post("/api/v1/growth/prospects", json=_payload())).json()
    resp = await w1_client.patch(
        f"/api/v1/growth/prospects/{created['id']}", json={"project_id": foreign}
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "project.not_found"
    same = (await w1_client.get(f"/api/v1/growth/prospects/{created['id']}")).json()
    assert same["project_id"] is None


@pytest.mark.asyncio
async def test_bulk_import_assigns_a_project_and_a_re_import_never_orphans(w1_client, mongo_db):
    """An import lands in the selected client's pipeline. A later re-import
    that says nothing about projects — an enrichment pass, say — must not
    silently un-assign the rows."""
    a = await _make_project("w1", "Client A")
    rows = [{"domain": d, "source": "directory", "project_id": a} for d in ("x.com", "y.com")]
    first = await w1_client.post("/api/v1/growth/prospects/bulk", json={"rows": rows})
    assert first.status_code == 200, first.text
    assert first.json()["created"] == 2

    again = await w1_client.post(
        "/api/v1/growth/prospects/bulk",
        json={"rows": [{"domain": "x.com", "source": "directory", "name": "Ada"}]},
    )
    assert again.json()["updated"] == 1
    scoped = (await w1_client.get("/api/v1/growth/prospects", params={"project_id": a})).json()
    assert scoped["total"] == 2
    enriched = next(i for i in scoped["items"] if i["domain"] == "x.com")
    assert enriched["name"] == "Ada"
    assert enriched["project_id"] == a


@pytest.mark.asyncio
async def test_bulk_import_rejects_a_foreign_project_row(w1_client, mongo_db):
    foreign = await _make_project("w2")
    resp = await w1_client.post(
        "/api/v1/growth/prospects/bulk",
        json={"rows": [{"domain": "x.com", "source": "directory", "project_id": foreign}]},
    )
    # One bad row, not a bad payload: it becomes an indexed error entry and
    # the good rows in the same batch still land.
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 0
    assert [e["code"] for e in body["errors"]] == ["project.not_found"]
    assert body["errors"][0]["index"] == 0
    assert (await w1_client.get("/api/v1/growth/prospects")).json()["total"] == 0


@pytest.mark.asyncio
async def test_bulk_import_bad_project_row_does_not_abort_the_batch(w1_client, mongo_db):
    foreign = await _make_project("w2")
    resp = await w1_client.post(
        "/api/v1/growth/prospects/bulk",
        json={
            "rows": [
                {"domain": "bad.com", "source": "directory", "project_id": foreign},
                {"domain": "good.com", "source": "directory"},
            ]
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 1
    assert len(resp.json()["errors"]) == 1
    listed = (await w1_client.get("/api/v1/growth/prospects")).json()
    assert [i["domain"] for i in listed["items"]] == ["good.com"]


# ---------------------------------------------------------------------------
# POST /icps/{id}/preview/file
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_file_preview_files_new_rows_once(w1_client, w2_client):
    from beanie import PydanticObjectId
    from pocketpaw_ee.cloud.models.icp import Icp
    from pocketpaw_ee.cloud.models.prospect import Prospect

    created = await w1_client.post(
        "/api/v1/growth/icps", json={"name": "dev shops", "criteria": "dev shops"}
    )
    assert created.status_code == 200, created.text
    icp_id = created.json()["id"]
    await w1_client.post("/api/v1/growth/prospects", json=_payload(domain="known.dev"))

    def _row(domain: str, known: bool) -> dict[str, Any]:
        return {
            "domain": domain,
            "name": "",
            "company": "Co",
            "research_brief": "fit",
            "source_urls": [f"https://{domain}/"],
            "emails": [f"hi@{domain}"],
            "already_known": known,
        }

    doc = await Icp.get(PydanticObjectId(icp_id))
    doc.last_preview = {
        "items": [_row("new.dev", False), _row("known.dev", True)],
        "notes": "",
        "error": "",
    }
    await doc.save()

    first = await w1_client.post(f"/api/v1/growth/icps/{icp_id}/preview/file")
    again = await w1_client.post(f"/api/v1/growth/icps/{icp_id}/preview/file")
    other = await w2_client.post(f"/api/v1/growth/icps/{icp_id}/preview/file")

    assert first.status_code == 200, first.text
    assert first.json() == {"filed": 1, "skipped": 1, "capped": False}
    assert again.json() == {"filed": 0, "skipped": 2, "capped": False}
    assert other.status_code == 404
    filed = await Prospect.find_one({"domain": "new.dev"})
    assert filed is not None and filed.icp_id == icp_id
    assert list(filed.emails) == ["hi@new.dev"]
