# tests/cloud/growth/test_gate.py — the /growth Instinct send gate (G-4).
#
# The security-critical suite. What it proves:
#
#   1. GATE INTEGRITY — no code path flips a draft to approved/sent without an
#      approved ``_growth_send`` proposal: the PUBLIC status route refuses the
#      gate-owned edges (403 ``draft.gate_required``) even though they are
#      legal per the transition table, and the dispatch STUB marks nothing
#      sent.
#   2. Propose files the Instinct proposal (blob carries draft/prospect/
#      channel/preview + tenancy) and flips the draft to ``proposed``.
#   3. Single-approve AND bulk-approve both flip the draft to ``approved`` and
#      enqueue the ``growth.dispatch`` job on the ``growth`` arq queue (fake
#      pool records the call).
#   4. A cross-tenant approve/reject is a 403 from ``_assert_growth_workspace``
#      BEFORE any mutation (single + bulk).
#   5. Reject (single + bulk) flips the draft to ``rejected`` and enqueues
#      NOTHING.
#   6. Enqueue failure → ``store.mark_failed(error=...)`` (Action terminal
#      ``failed``); a since-demoted proposer fails closed with no enqueue.
#
# Security-review regressions (F1 / F2 / F3) live in the last three classes:
#   F1 — approve-with-edits can no longer re-point a gated blob. The tenancy
#        sweep ran on the PRE-edit Action while the executor reads the
#        POST-edit blob, so a permitted ``parameters`` edit let a cleared
#        approver aim the operation at another tenant's draft. Identity fields
#        (tenancy, proposer, target, verb, chain) are now pinned back from the
#        stored proposal for EVERY reserved gated kind, and an edit can neither
#        add nor delete a gated blob. Content stays editable.
#   F2 — the generic ``POST /instinct/actions`` route (MEMBER-tier) can no
#        longer mint a gated blob at all, AND the executor resolves the
#        proposer from the ACTION's trigger instead of the blob's
#        ``requested_by`` — so a forged blob can't nominate whose role gets
#        re-checked.
#   F3 — the growth routes carry real RBAC: reads MEMBER, writes MEMBER,
#        the outbound propose verb ADMIN. The guard sweep covers the
#        Growth › Social router too, and checks it carries the license gate.
#
# Harness: the growth router (RequestContext override per workspace, mongomock
# Beanie via ``mongo_db``) and the REAL instinct router (fake admin user +
# workspace overrides) mounted in separate ASGI apps sharing ONE tmp
# InstinctStore — ``pocketpaw.stores.get_instinct_store`` is monkeypatched so
# the propose path, the router's ``_store`` and the executor all hit it. The
# arq pool and the proposer-RBAC re-check are patched at the executor seams
# (``_get_pool`` / ``_proposer_still_authorized``), mirroring the ship gate
# tests.
#
# Created 2026-07-27 (feat/growth-g4): new module.

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind, request_context
from pocketpaw_ee.cloud._core.deps import current_workspace_id
from pocketpaw_ee.cloud._core.http import add_error_handler
from pocketpaw_ee.cloud.auth import current_active_user
from pocketpaw_ee.cloud.growth import executor as growth_executor
from pocketpaw_ee.cloud.growth.router import router as growth_router
from pocketpaw_ee.cloud.license import require_license
from pocketpaw_ee.instinct.router import router as instinct_router

from pocketpaw.instinct.models import ActionTrigger
from pocketpaw.instinct.store import InstinctStore

# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class _FakeMembership:
    def __init__(self, workspace: str, role: str = "admin") -> None:
        self.workspace = workspace
        self.role = role


class _FakeUser:
    def __init__(
        self, user_id: str = "approver-1", workspace_id: str = "w1", role: str = "admin"
    ) -> None:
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


def _build_growth_app(workspace_id: str, *, role: str = "admin", user_id: str = "u1") -> FastAPI:
    app = FastAPI()
    add_error_handler(app)
    app.include_router(growth_router, prefix="/api/v1")

    async def _ctx() -> RequestContext:
        return _make_ctx(workspace_id, user_id)

    # G-4 / F3 — the growth routes carry real RBAC guards now, so the app has
    # to supply a user the guard can resolve. ``role`` lets a test drive an
    # under-privileged caller (member vs admin).
    user = _FakeUser(user_id, workspace_id, role=role)
    app.dependency_overrides[request_context] = _ctx
    app.dependency_overrides[require_license] = lambda: None
    app.dependency_overrides[current_active_user] = lambda: user
    app.dependency_overrides[current_workspace_id] = lambda: user.active_workspace
    return app


def _build_instinct_app(user: _FakeUser) -> FastAPI:
    app = FastAPI()
    add_error_handler(app)
    app.include_router(instinct_router)
    app.dependency_overrides[require_license] = lambda: None
    app.dependency_overrides[current_active_user] = lambda: user
    app.dependency_overrides[current_workspace_id] = lambda: user.active_workspace
    return app


class FakePool:
    """Records ``enqueue_job`` calls; optionally raises to simulate Redis down."""

    def __init__(self, *, raises: Exception | None = None) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self._raises = raises

    async def enqueue_job(self, job_name: str, *args: Any, **kwargs: Any) -> None:
        if self._raises is not None:
            raise self._raises
        self.calls.append((job_name, args, kwargs))


@pytest.fixture
def gate_store(tmp_path: Path, monkeypatch) -> InstinctStore:
    """One shared InstinctStore behind every seam that resolves a store."""
    store = InstinctStore(tmp_path / "growth_gate.db")
    monkeypatch.setattr("pocketpaw.stores.get_instinct_store", lambda *a, **k: store)
    return store


@pytest.fixture
def pool(monkeypatch) -> FakePool:
    fake = FakePool()

    async def _pool() -> FakePool:
        return fake

    monkeypatch.setattr(growth_executor, "_get_pool", _pool)
    return fake


@pytest.fixture
def authorized(monkeypatch) -> None:
    """The proposer still holds ``growth.manage`` (mirrors the ship tests)."""

    async def _ok(_workspace_id: str, _user_id: str) -> bool:
        return True

    monkeypatch.setattr(growth_executor, "_proposer_still_authorized", _ok)


@pytest.fixture(autouse=True)
def _growth_worker_deployed(monkeypatch):
    """These tests model a deployment that runs a growth worker; without one the
    executor refuses to enqueue (see the refusal test below)."""
    monkeypatch.setenv(growth_executor.GROWTH_WORKER_ENV, "true")


@pytest.fixture(autouse=True)
def _clear_locks():
    """The executor's per-action locks are module state — reset between tests."""
    from pocketpaw_ee.cloud.growth import service as growth_service

    growth_executor._LOCKS.clear()
    growth_service._LEGACY_SCANNED.clear()  # the once-per-process legacy scan
    yield
    growth_executor._LOCKS.clear()
    growth_service._LEGACY_SCANNED.clear()


@pytest.fixture(autouse=True)
def _enterprise_plan(monkeypatch):
    """The instinct router is plan-gated; pretend enterprise everywhere."""
    import pocketpaw_ee.cloud.workspace.service as ws_svc

    monkeypatch.setattr(ws_svc, "get_workspace_plan", AsyncMock(return_value="enterprise"))


@pytest_asyncio.fixture
async def w1(mongo_db: Any) -> AsyncClient:
    transport = ASGITransport(app=_build_growth_app("w1"))
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


@pytest_asyncio.fixture
async def w2(mongo_db: Any) -> AsyncClient:
    transport = ASGITransport(app=_build_growth_app("w2"))
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


@pytest_asyncio.fixture
async def tray_w1() -> AsyncClient:
    """Instinct client for a w1 admin approver."""
    transport = ASGITransport(app=_build_instinct_app(_FakeUser("approver-1", "w1")))
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------


async def _drafted_prospect(client: AsyncClient, **overrides: Any) -> tuple[dict, dict]:
    """Create a prospect + one email draft; returns (prospect, draft)."""
    payload = {
        "name": "Sam Founder",
        "company": "Acme Dental",
        "domain": "acme-dental.com",
        "source": "manual",
    }
    payload.update(overrides)
    resp = await client.post("/api/v1/growth/prospects", json=payload)
    assert resp.status_code == 200, resp.text
    prospect = resp.json()
    resp = await client.post(
        f"/api/v1/growth/prospects/{prospect['id']}/drafts",
        json={
            "channel": "email",
            "subject": "Quick idea for Acme Dental",
            "body": "Saw your booking flow — here's a live demo.",
        },
    )
    assert resp.status_code == 200, resp.text
    return prospect, resp.json()


async def _propose(client: AsyncClient, draft_id: str) -> dict:
    resp = await client.post(f"/api/v1/growth/drafts/{draft_id}/propose")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _draft_row(client: AsyncClient, draft_id: str) -> dict:
    resp = await client.get("/api/v1/growth/drafts")
    assert resp.status_code == 200
    for draft in resp.json():
        if draft["id"] == draft_id:
            return draft
    raise AssertionError(f"draft {draft_id} not found")


async def _draft_status(client: AsyncClient, draft_id: str) -> str:
    return (await _draft_row(client, draft_id))["status"]


# ---------------------------------------------------------------------------
# Propose — the blob + the flip
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_propose_files_gated_proposal_and_flips_draft(w1, gate_store):
    prospect, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])

    assert body["proposal_id"]
    assert body["draft"]["status"] == "proposed"
    assert await _draft_status(w1, draft["id"]) == "proposed"

    action = await gate_store.get_action(body["proposal_id"])
    assert action is not None
    status = getattr(action.status, "value", action.status)
    assert str(status) == "pending"
    blob = action.parameters["_growth_send"]
    assert blob["kind"] == "growth_send"
    assert blob["workspace_id"] == "w1"
    assert blob["draft_id"] == draft["id"]
    assert blob["prospect_id"] == prospect["id"]
    assert blob["channel"] == "email"
    assert blob["prospect_name"] == "Sam Founder"
    assert blob["prospect_company"] == "Acme Dental"
    assert blob["preview"] == {
        "subject": "Quick idea for Acme Dental",
        "body": "Saw your booking flow — here's a live demo.",
    }


@pytest.mark.asyncio
async def test_repropose_is_422_and_files_no_second_proposal(w1, gate_store):
    _, draft = await _drafted_prospect(w1)
    await _propose(w1, draft["id"])

    resp = await w1.post(f"/api/v1/growth/drafts/{draft['id']}/propose")
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "draft.illegal_transition"

    actions = await gate_store.list_actions(limit=50)
    assert len(actions) == 1


@pytest.mark.asyncio
async def test_propose_on_foreign_draft_is_404(w1, w2, gate_store):
    """Tenancy on the propose route itself: w2 cannot propose w1's draft."""
    _, draft = await _drafted_prospect(w1)
    resp = await w2.post(f"/api/v1/growth/drafts/{draft['id']}/propose")
    assert resp.status_code == 404
    assert await _draft_status(w1, draft["id"]) == "draft"
    assert await gate_store.list_actions(limit=50) == []


# ---------------------------------------------------------------------------
# Gate integrity — the public route can NEVER approve or mark sent
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_public_status_route_cannot_approve(w1, gate_store):
    """The gate owns proposed→approved: a direct transition via the public
    status route is refused even though the edge is legal per the table."""
    _, draft = await _drafted_prospect(w1)
    await _propose(w1, draft["id"])

    resp = await w1.post(f"/api/v1/growth/drafts/{draft['id']}/status", json={"status": "approved"})
    assert resp.status_code == 403, resp.text
    assert resp.json()["error"]["code"] == "draft.gate_required"
    assert await _draft_status(w1, draft["id"]) == "proposed"


@pytest.mark.asyncio
async def test_public_status_route_cannot_mark_sent(w1, tray_w1, gate_store, pool, authorized):
    """Even a legitimately gate-approved draft cannot be flipped to ``sent``
    over HTTP — that edge belongs to the dispatch worker (G-5/G-6)."""
    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])
    resp = await tray_w1.post(f"/instinct/actions/{body['proposal_id']}/approve")
    assert resp.status_code == 200, resp.text
    assert await _draft_status(w1, draft["id"]) == "approved"

    resp = await w1.post(f"/api/v1/growth/drafts/{draft['id']}/status", json={"status": "sent"})
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "draft.gate_required"
    assert await _draft_status(w1, draft["id"]) == "approved"


@pytest.mark.asyncio
async def test_dispatch_stub_sends_and_marks_nothing(w1, tray_w1, gate_store, pool, authorized):
    """Running the job for an email draft with no configured sender never
    marks it sent: the failed attempt sends it back to ``draft``."""
    from pocketpaw_ee.cloud.growth import worker as growth_worker

    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])
    await tray_w1.post(f"/instinct/actions/{body['proposal_id']}/approve")
    assert pool.calls, "dispatch job was not enqueued"

    job_name, args, _kwargs = pool.calls[0]
    await growth_worker.dispatch({}, *args)  # run the stub the worker would run

    assert await _draft_status(w1, draft["id"]) == "draft"  # NOT sent


# ---------------------------------------------------------------------------
# Approve — single AND bulk: draft→approved + job enqueued
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_single_approve_flips_draft_and_enqueues(w1, tray_w1, gate_store, pool, authorized):
    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])

    resp = await tray_w1.post(f"/instinct/actions/{body['proposal_id']}/approve")
    assert resp.status_code == 200, resp.text
    assert resp.json()["action"]["status"] == "approved"

    assert await _draft_status(w1, draft["id"]) == "approved"
    assert pool.calls == [
        (
            "growth.dispatch",
            (draft["id"], "email", body["proposal_id"]),
            {"_queue_name": "growth", "_job_id": f"growth-send:{body['proposal_id']}"},
        ),
    ]
    action = await gate_store.get_action(body["proposal_id"])
    assert str(getattr(action.status, "value", action.status)) == "executed"


@pytest.mark.asyncio
async def test_bulk_approve_flips_drafts_and_enqueues(w1, tray_w1, gate_store, pool, authorized):
    _, draft_a = await _drafted_prospect(w1)
    _, draft_b = await _drafted_prospect(w1, domain="beta.io", company="Beta")
    prop_a = await _propose(w1, draft_a["id"])
    prop_b = await _propose(w1, draft_b["id"])

    resp = await tray_w1.post(
        "/instinct/actions/bulk-approve",
        json={"ids": [prop_a["proposal_id"], prop_b["proposal_id"]]},
    )
    assert resp.status_code == 200, resp.text

    assert await _draft_status(w1, draft_a["id"]) == "approved"
    assert await _draft_status(w1, draft_b["id"]) == "approved"
    assert sorted(args[0] for _name, args, _kw in pool.calls) == sorted(
        [draft_a["id"], draft_b["id"]]
    )
    for job_name, args, kwargs in pool.calls:
        assert job_name == "growth.dispatch"
        assert args[1] == "email"
        assert kwargs == {"_queue_name": "growth", "_job_id": f"growth-send:{args[2]}"}


# ---------------------------------------------------------------------------
# Reject — single AND bulk: draft→rejected, nothing enqueued
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reject_flips_draft_rejected(w1, tray_w1, gate_store, pool, authorized):
    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])

    resp = await tray_w1.post(
        f"/instinct/actions/{body['proposal_id']}/reject", json={"reason": "tone is off"}
    )
    assert resp.status_code == 200, resp.text

    assert await _draft_status(w1, draft["id"]) == "rejected"
    assert pool.calls == []  # the executor never ran — nothing queued, nothing sends


@pytest.mark.asyncio
async def test_bulk_reject_flips_drafts_rejected(w1, tray_w1, gate_store, pool, authorized):
    _, draft_a = await _drafted_prospect(w1)
    _, draft_b = await _drafted_prospect(w1, domain="beta.io", company="Beta")
    prop_a = await _propose(w1, draft_a["id"])
    prop_b = await _propose(w1, draft_b["id"])

    resp = await tray_w1.post(
        "/instinct/actions/bulk-reject",
        json={"ids": [prop_a["proposal_id"], prop_b["proposal_id"]], "reason": "batch nope"},
    )
    assert resp.status_code == 200, resp.text

    assert await _draft_status(w1, draft_a["id"]) == "rejected"
    assert await _draft_status(w1, draft_b["id"]) == "rejected"
    assert pool.calls == []


# ---------------------------------------------------------------------------
# Cross-tenant — _assert_growth_workspace 403s BEFORE any mutation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cross_tenant_single_approve_is_403(w1, w2, tray_w1, gate_store, pool, authorized):
    """A w1 approver cannot approve a w2 growth send — 403 from
    ``_assert_growth_workspace``, draft and Action untouched, nothing queued."""
    _, draft = await _drafted_prospect(w2)
    body = await _propose(w2, draft["id"])

    resp = await tray_w1.post(f"/instinct/actions/{body['proposal_id']}/approve")
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "instinct.cross_workspace_approval"

    assert await _draft_status(w2, draft["id"]) == "proposed"
    action = await gate_store.get_action(body["proposal_id"])
    assert str(getattr(action.status, "value", action.status)) == "pending"
    assert pool.calls == []


@pytest.mark.asyncio
async def test_cross_tenant_bulk_approve_and_reject_are_403(
    w1, w2, tray_w1, gate_store, pool, authorized
):
    """Bulk paths: one foreign item fails the whole batch (a partial bulk that
    silently dropped it would hide the escalation attempt)."""
    _, own_draft = await _drafted_prospect(w1)
    _, foreign_draft = await _drafted_prospect(w2)
    own = await _propose(w1, own_draft["id"])
    foreign = await _propose(w2, foreign_draft["id"])
    ids = [own["proposal_id"], foreign["proposal_id"]]

    resp = await tray_w1.post("/instinct/actions/bulk-approve", json={"ids": ids})
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "instinct.cross_workspace_approval"

    resp = await tray_w1.post("/instinct/actions/bulk-reject", json={"ids": ids, "reason": "no"})
    assert resp.status_code == 403

    assert await _draft_status(w1, own_draft["id"]) == "proposed"
    assert await _draft_status(w2, foreign_draft["id"]) == "proposed"
    assert pool.calls == []


@pytest.mark.asyncio
async def test_cross_tenant_single_reject_is_403(w1, w2, tray_w1, gate_store, pool, authorized):
    _, draft = await _drafted_prospect(w2)
    body = await _propose(w2, draft["id"])

    resp = await tray_w1.post(
        f"/instinct/actions/{body['proposal_id']}/reject", json={"reason": "no"}
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "instinct.cross_workspace_approval"
    assert await _draft_status(w2, draft["id"]) == "proposed"


# ---------------------------------------------------------------------------
# Failure paths — enqueue failure + demoted proposer fail closed
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_enqueue_failure_marks_action_failed(
    w1, tray_w1, gate_store, authorized, monkeypatch
):
    """Redis down at enqueue → ``store.mark_failed(error=...)``; the approve
    response itself never breaks (best-effort contract)."""
    broken = FakePool(raises=ConnectionError("redis down"))

    async def _pool() -> FakePool:
        return broken

    monkeypatch.setattr(growth_executor, "_get_pool", _pool)

    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])

    resp = await tray_w1.post(f"/instinct/actions/{body['proposal_id']}/approve")
    assert resp.status_code == 200, resp.text  # never break the approve response

    action = await gate_store.get_action(body["proposal_id"])
    assert str(getattr(action.status, "value", action.status)) == "failed"
    assert "could not be queued" in (action.error or "")
    # Nothing was queued, so the draft goes back to draft with the reason.
    row = await _draft_row(w1, draft["id"])
    assert row["status"] == "draft"
    assert "could not be queued" in (row["send_error"] or "")


@pytest.mark.asyncio
async def test_no_growth_worker_refuses_to_enqueue(
    w1, tray_w1, gate_store, pool, authorized, monkeypatch
):
    """The deployed worker container runs no growth lane, so an enqueued send
    would sit in Redis forever while the Action read "executed". Without the
    opt-in env the approve fails the Action with a clear reason, enqueues
    nothing, and sends the draft back to ``draft`` with the reason as
    ``send_error`` rather than leaving it ``proposed`` behind a dead Action.

    Mutation: delete the ``_growth_worker_enabled`` guard and this fails on
    ``pool.calls``."""
    monkeypatch.delenv(growth_executor.GROWTH_WORKER_ENV, raising=False)

    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])

    resp = await tray_w1.post(f"/instinct/actions/{body['proposal_id']}/approve")
    assert resp.status_code == 200, resp.text

    assert pool.calls == []
    action = await gate_store.get_action(body["proposal_id"])
    assert str(getattr(action.status, "value", action.status)) == "failed"
    assert "no growth worker" in (action.error or "")
    row = await _draft_row(w1, draft["id"])
    assert row["status"] == "draft"
    assert row["send_error"] == growth_executor.NO_GROWTH_WORKER_REASON


@pytest.mark.asyncio
async def test_repropose_after_a_failed_send_clears_send_error(
    w1, tray_w1, gate_store, pool, authorized, monkeypatch
):
    """A failed send leaves the draft proposable; the next propose links the
    new Action and clears ``send_error``."""
    monkeypatch.delenv(growth_executor.GROWTH_WORKER_ENV, raising=False)
    _, draft = await _drafted_prospect(w1)
    first = await _propose(w1, draft["id"])
    await tray_w1.post(f"/instinct/actions/{first['proposal_id']}/approve")
    assert (await _draft_row(w1, draft["id"]))["send_error"]

    again = await _propose(w1, draft["id"])
    assert again["proposal_id"] != first["proposal_id"]
    assert again["draft"]["status"] == "proposed"
    assert again["draft"]["send_error"] is None
    assert again["draft"]["proposal_id"] == again["proposal_id"]
    row = await _draft_row(w1, draft["id"])
    assert (row["status"], row["send_error"]) == ("proposed", None)


async def _unlink(draft_id: str) -> None:
    """Make a draft look like one proposed before ``proposal_id`` existed."""
    from beanie import PydanticObjectId
    from pocketpaw_ee.cloud.models.draft import Draft as DraftDoc

    await DraftDoc.find_one({"_id": PydanticObjectId(draft_id)}).update(
        {"$unset": {"proposal_id": ""}}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("linked", [True, False])
async def test_list_heals_a_proposed_draft_whose_action_was_rejected(w1, gate_store, linked):
    """A rejection that never reached the draft (filed before the reject hook,
    or the hook failed) heals on the next read, linked or legacy."""
    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])
    if not linked:
        await _unlink(draft["id"])
    await gate_store.reject(body["proposal_id"], reason="not now")

    row = await _draft_row(w1, draft["id"])
    assert row["status"] == "rejected"
    assert row["proposal_id"] == body["proposal_id"]
    # Idempotent: a second read writes nothing more.
    again = await _draft_row(w1, draft["id"])
    assert (again["status"], again["proposal_id"]) == (row["status"], row["proposal_id"])


@pytest.mark.asyncio
@pytest.mark.parametrize("linked", [True, False])
async def test_list_heals_a_proposed_draft_whose_action_failed(w1, gate_store, linked):
    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])
    if not linked:
        await _unlink(draft["id"])
    await gate_store.approve(body["proposal_id"])
    await gate_store.mark_failed(body["proposal_id"], error="worker gone")

    row = await _draft_row(w1, draft["id"])
    assert (row["status"], row["send_error"]) == ("draft", "worker gone")
    # The status filter sees the healed status.
    resp = await w1.get("/api/v1/growth/drafts", params={"status": "proposed"})
    assert resp.json() == []


@pytest.mark.asyncio
async def test_list_ignores_a_tamper_refusal(w1, gate_store):
    """An Action failed for a malformed or untrusted blob says nothing about
    the draft, so the heal leaves the draft as it is."""
    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])
    await gate_store.approve(body["proposal_id"])
    await gate_store.mark_failed(
        body["proposal_id"], error=growth_executor.UNTRUSTED_PROPOSER_REASON
    )
    assert await _draft_status(w1, draft["id"]) == "proposed"


@pytest.mark.asyncio
async def test_legacy_scan_runs_once_per_workspace(w1, gate_store, monkeypatch):
    """The 500-Action scan for unlinked drafts runs once per workspace per
    process; a draft it can't link is marked so it is never rescanned."""
    from pocketpaw_ee.cloud.growth import service as growth_service

    _, draft = await _drafted_prospect(w1)
    await _propose(w1, draft["id"])
    await _unlink(draft["id"])
    growth_service._LEGACY_SCANNED.clear()
    calls = []
    real = gate_store.list_actions

    async def _spy(*args, **kwargs):
        calls.append(kwargs)
        return []  # nothing links: the draft is marked unlinkable

    monkeypatch.setattr(gate_store, "list_actions", _spy)
    await _draft_row(w1, draft["id"])
    await _draft_row(w1, draft["id"])
    growth_service._LEGACY_SCANNED.clear()  # even a fresh process skips a marked row
    await _draft_row(w1, draft["id"])
    assert len(calls) == 1
    monkeypatch.setattr(gate_store, "list_actions", real)


@pytest.mark.asyncio
async def test_list_leaves_a_pending_proposal_alone(w1, gate_store):
    _, draft = await _drafted_prospect(w1)
    await _propose(w1, draft["id"])
    row = await _draft_row(w1, draft["id"])
    assert (row["status"], row["send_error"]) == ("proposed", None)


@pytest.mark.asyncio
async def test_demoted_proposer_fails_closed_and_enqueues_nothing(
    w1, tray_w1, gate_store, pool, monkeypatch
):
    """The proposer lost ``growth.manage`` while the send sat in the tray —
    the approved send must NOT dispatch (execute-time RBAC re-check)."""

    async def _denied(_workspace_id: str, _user_id: str) -> bool:
        return False

    monkeypatch.setattr(growth_executor, "_proposer_still_authorized", _denied)

    _, draft = await _drafted_prospect(w1)
    body = await _propose(w1, draft["id"])

    resp = await tray_w1.post(f"/instinct/actions/{body['proposal_id']}/approve")
    assert resp.status_code == 200

    assert pool.calls == []
    action = await gate_store.get_action(body["proposal_id"])
    assert str(getattr(action.status, "value", action.status)) == "failed"
    assert "no longer authorized" in (action.error or "")
    # The RBAC guard runs BEFORE the draft flip — the draft never approved,
    # and it goes back to draft with the reason.
    row = await _draft_row(w1, draft["id"])
    assert row["status"] == "draft"
    assert "no longer authorized" in (row["send_error"] or "")


# ---------------------------------------------------------------------------
# F1 — approve-with-edits cannot rewrite a gated blob
# ---------------------------------------------------------------------------


class TestApproveWithEditsCannotRewriteGatedBlob:
    """The tenancy sweep runs on the PRE-edit Action while the executor reads
    the POST-edit blob, so a wholesale ``parameters`` replacement during approve
    would let an approver who had already cleared the gate for their OWN
    workspace re-point the blob at another tenant's draft. Identity fields are
    pinned back from the stored proposal; content stays editable."""

    @pytest.mark.asyncio
    async def test_cross_tenant_edit_cannot_repoint_the_send(
        self, w1, w2, tray_w1, gate_store, pool, authorized
    ):
        _, own_draft = await _drafted_prospect(w1)
        _, victim_draft = await _drafted_prospect(w2)
        own = await _propose(w1, own_draft["id"])
        victim = await _propose(w2, victim_draft["id"])

        # The attacker approves their OWN (w1) proposal, but rewrites the blob
        # to carry w2's tenancy + w2's draft.
        stolen = dict(
            (await gate_store.get_action(victim["proposal_id"])).parameters["_growth_send"]
        )

        resp = await tray_w1.post(
            f"/instinct/actions/{own['proposal_id']}/approve",
            json={"parameters": {"_growth_send": stolen}},
        )
        assert resp.status_code == 200, resp.text

        # The identity fields were pinned back — the dispatch went to the
        # attacker's OWN draft, and the victim's draft never moved.
        assert pool.calls == [
            (
                "growth.dispatch",
                (own_draft["id"], "email", own["proposal_id"]),
                {"_queue_name": "growth", "_job_id": f"growth-send:{own['proposal_id']}"},
            ),
        ]
        assert await _draft_status(w1, own_draft["id"]) == "approved"
        assert await _draft_status(w2, victim_draft["id"]) == "proposed"

        blob = (await gate_store.get_action(own["proposal_id"])).parameters["_growth_send"]
        assert blob["workspace_id"] == "w1"
        assert blob["draft_id"] == own_draft["id"]

    @pytest.mark.asyncio
    async def test_edit_cannot_forge_the_proposer(self, w1, tray_w1, gate_store, pool, monkeypatch):
        """``requested_by`` is an identity field: an approver cannot swap in
        someone else's id to satisfy the executor's RBAC re-check."""
        asked: list[str] = []

        async def _spy(workspace_id: str, user_id: str) -> bool:
            asked.append(user_id)
            return True

        monkeypatch.setattr(growth_executor, "_proposer_still_authorized", _spy)

        _, draft = await _drafted_prospect(w1)
        body = await _propose(w1, draft["id"])
        blob = dict((await gate_store.get_action(body["proposal_id"])).parameters["_growth_send"])
        blob["requested_by"] = "someone-else"

        resp = await tray_w1.post(
            f"/instinct/actions/{body['proposal_id']}/approve",
            json={"parameters": {"_growth_send": blob}},
        )
        assert resp.status_code == 200, resp.text
        assert "someone-else" not in asked
        assert asked == ["u1"]

    @pytest.mark.asyncio
    async def test_content_edits_survive_the_pinning(
        self, w1, tray_w1, gate_store, pool, authorized
    ):
        """Only identity is pinned — the legitimate approve-with-edits flow
        (the mandates plan resolution filters a ``_belt_plan``'s tasks this
        way) must keep working."""
        _, draft = await _drafted_prospect(w1)
        body = await _propose(w1, draft["id"])
        blob = dict((await gate_store.get_action(body["proposal_id"])).parameters["_growth_send"])
        blob["preview"] = {"subject": "tightened", "body": "tightened copy"}

        resp = await tray_w1.post(
            f"/instinct/actions/{body['proposal_id']}/approve",
            json={"parameters": {"_growth_send": blob}},
        )
        assert resp.status_code == 200, resp.text

        after = (await gate_store.get_action(body["proposal_id"])).parameters["_growth_send"]
        assert after["preview"] == {"subject": "tightened", "body": "tightened copy"}
        assert after["draft_id"] == draft["id"]  # identity untouched

    @pytest.mark.asyncio
    async def test_smuggling_a_gated_blob_onto_a_plain_action_is_dropped(
        self, w1, tray_w1, gate_store, pool, authorized
    ):
        """The mirror case: a PLAIN pending Action whose approve call tries to
        ADD a gated blob. An edit may never mint a dispatch out of an
        innocuous Tray card, so the reserved key is dropped entirely."""
        _, draft = await _drafted_prospect(w1)
        body = await _propose(w1, draft["id"])
        stolen = dict((await gate_store.get_action(body["proposal_id"])).parameters["_growth_send"])

        plain = await gate_store.propose(
            pocket_id="w1",
            title="looks harmless",
            description="",
            recommendation="",
            trigger=ActionTrigger(type="agent", source="u1", reason="test"),
            parameters={"note": "nothing to see"},
            workspace_id="w1",
        )

        resp = await tray_w1.post(
            f"/instinct/actions/{plain.id}/approve",
            json={"parameters": {"_growth_send": stolen, "note": "still nothing"}},
        )
        assert resp.status_code == 200, resp.text

        assert pool.calls == [], "an edit must not mint a dispatch"
        after = await gate_store.get_action(plain.id)
        assert "_growth_send" not in after.parameters
        assert await _draft_status(w1, draft["id"]) == "proposed"

    @pytest.mark.asyncio
    async def test_edit_cannot_delete_the_gated_blob(
        self, w1, tray_w1, gate_store, pool, authorized
    ):
        """Dropping the blob from the edit must not silently change the
        Action's kind — the stored blob is restored."""
        _, draft = await _drafted_prospect(w1)
        body = await _propose(w1, draft["id"])

        resp = await tray_w1.post(
            f"/instinct/actions/{body['proposal_id']}/approve",
            json={"parameters": {"note": "blob removed"}},
        )
        assert resp.status_code == 200, resp.text

        after = (await gate_store.get_action(body["proposal_id"])).parameters
        assert after["_growth_send"]["draft_id"] == draft["id"]

    @pytest.mark.asyncio
    async def test_plain_parameters_edit_still_works(self, w1, tray_w1, gate_store):
        """An ordinary Action keeps its approve-with-edits behaviour untouched
        (the correction flow depends on it)."""
        plain = await gate_store.propose(
            pocket_id="w1",
            title="ordinary action",
            description="",
            recommendation="",
            trigger=ActionTrigger(type="agent", source="u1", reason="test"),
            parameters={"quantity": 30},
            workspace_id="w1",
        )

        resp = await tray_w1.post(
            f"/instinct/actions/{plain.id}/approve",
            json={"parameters": {"quantity": 45}},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["action"]["status"] == "approved"
        after = await gate_store.get_action(plain.id)
        assert after.parameters == {"quantity": 45}


# ---------------------------------------------------------------------------
# F2 — the generic propose route cannot mint a gated blob, and the executor
#      does not trust a blob-supplied proposer
# ---------------------------------------------------------------------------


def _forged_blob(**overrides: Any) -> dict[str, Any]:
    blob: dict[str, Any] = {
        "kind": "growth_send",
        "schema": 1,
        "workspace_id": "w1",
        "draft_id": "some-draft",
        "prospect_id": "some-prospect",
        "channel": "email",
        "prospect_name": "Victim",
        "prospect_company": "Victim Co",
        "preview": {"subject": "s", "body": "b"},
        "idempotency_key": "k",
        "requested_by": "admin-1",
        "summary": "forged",
        "correlation_id": None,
        "proposed_event_id": None,
        "outcome": None,
    }
    blob.update(overrides)
    return blob


class TestGenericProposeRouteRefusesGatedBlobs:
    @pytest.mark.asyncio
    async def test_forged_growth_send_is_refused(self, tray_w1, gate_store):
        """A member (or anyone) filing a Tray card whose parameters carry a
        ``_growth_send`` blob would get an executor dispatch on approve. The
        route refuses the key outright."""
        resp = await tray_w1.post(
            "/instinct/actions",
            json={
                "pocket_id": "w1",
                "title": "Review Q3 numbers",
                "trigger": {"type": "agent", "source": "u1", "reason": "test"},
                "parameters": {"_growth_send": _forged_blob()},
            },
        )
        assert resp.status_code == 422, resp.text
        assert resp.json()["error"]["code"] == "instinct.reserved_parameter_key"
        assert await gate_store.list_actions(limit=50) == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "key", ["_ship_action", "_admin_action", "_pocket_write", "_artifact_change"]
    )
    async def test_every_reserved_kind_is_refused(self, tray_w1, gate_store, key):
        """The guard is generic — growth is not a special case."""
        resp = await tray_w1.post(
            "/instinct/actions",
            json={
                "pocket_id": "w1",
                "title": "innocuous",
                "trigger": {"type": "agent", "source": "u1", "reason": "test"},
                "parameters": {key: {"workspace_id": "w1"}},
            },
        )
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "instinct.reserved_parameter_key"
        assert await gate_store.list_actions(limit=50) == []

    @pytest.mark.asyncio
    async def test_plain_parameters_still_propose(self, tray_w1, gate_store):
        resp = await tray_w1.post(
            "/instinct/actions",
            json={
                "pocket_id": "w1",
                "title": "ordinary",
                "trigger": {"type": "agent", "source": "u1", "reason": "test"},
                "parameters": {"quantity": 30, "_triage": {"rule_flagged": False}},
            },
        )
        assert resp.status_code == 201, resp.text
        assert len(await gate_store.list_actions(limit=50)) == 1


class _FakeAction:
    """The minimal Action surface the growth executor reads (ship's shape)."""

    def __init__(self, blob: dict[str, Any], *, trigger_source: str, status: str = "approved"):
        self.id = "act-forged"
        self.parameters = {"_growth_send": blob}
        self.status = status
        self.trigger = ActionTrigger(type="agent", source=trigger_source, reason="test")


class TestExecutorIgnoresForgedProposer:
    """The blob's ``requested_by`` is data inside ``parameters``. Trusting it for
    the authorization re-check made the guard self-referential — whoever wrote
    the blob also chose whose role gets checked."""

    @pytest.mark.asyncio
    async def test_forged_requested_by_never_reaches_the_rbac_check(
        self, gate_store, pool, monkeypatch
    ):
        asked: list[str] = []

        async def _spy(workspace_id: str, user_id: str) -> bool:
            asked.append(user_id)
            return True

        monkeypatch.setattr(growth_executor, "_proposer_still_authorized", _spy)

        # Filed by member-9, but the blob names admin-1 as the proposer.
        action = _FakeAction(_forged_blob(requested_by="admin-1"), trigger_source="member-9")
        await growth_executor.execute_approved_growth_send(action)

        assert "admin-1" not in asked, "the forged proposer was used for the RBAC re-check"
        assert pool.calls == [], "a tampered blob must not dispatch"

    @pytest.mark.asyncio
    async def test_untriggered_action_fails_closed(self, gate_store, pool, monkeypatch):
        """No resolvable trigger source → no trustworthy proposer → no send."""
        checked: list[str] = []

        async def _spy(workspace_id: str, user_id: str) -> bool:
            checked.append(user_id)
            return True

        monkeypatch.setattr(growth_executor, "_proposer_still_authorized", _spy)
        action = _FakeAction(_forged_blob(), trigger_source="")

        await growth_executor.execute_approved_growth_send(action)

        assert checked == []
        assert pool.calls == []

    @pytest.mark.asyncio
    async def test_consistent_proposer_still_dispatches(
        self, w1, tray_w1, gate_store, pool, authorized
    ):
        """The honest path is unaffected: the propose helper writes the same id
        into the trigger and the blob, so the send dispatches normally."""
        _, draft = await _drafted_prospect(w1)
        body = await _propose(w1, draft["id"])
        action = await gate_store.get_action(body["proposal_id"])
        assert action.trigger.source == action.parameters["_growth_send"]["requested_by"]

        resp = await tray_w1.post(f"/instinct/actions/{body['proposal_id']}/approve")
        assert resp.status_code == 200
        assert len(pool.calls) == 1


# ---------------------------------------------------------------------------
# F3 — the growth routes enforce RBAC
# ---------------------------------------------------------------------------


class TestGrowthRouteRbac:
    """``require_license`` alone let any authenticated member of any workspace
    hit every /growth route. Reads and authoring writes are MEMBER; the
    OUTBOUND propose verb is ADMIN — the tier ``growth.executor`` re-checks at
    dispatch, so a member-filed proposal would always fail closed at approve."""

    @pytest_asyncio.fixture
    async def member(self, mongo_db: Any) -> AsyncClient:
        transport = ASGITransport(app=_build_growth_app("w1", role="member"))
        async with AsyncClient(transport=transport, base_url="http://t") as client:
            yield client

    @pytest.mark.asyncio
    async def test_member_cannot_propose_a_send(self, w1, member, gate_store):
        """The outbound verb is ADMIN-only."""
        _, draft = await _drafted_prospect(w1)

        resp = await member.post(f"/api/v1/growth/drafts/{draft['id']}/propose")

        assert resp.status_code == 403, resp.text
        assert resp.json()["error"]["code"] == "workspace.insufficient_role"
        assert await _draft_status(w1, draft["id"]) == "draft"
        assert await gate_store.list_actions(limit=50) == []

    @pytest.mark.asyncio
    async def test_member_can_read_and_author(self, member):
        """Staging outreach copy stays ordinary team work."""
        prospect, draft = await _drafted_prospect(member)
        assert prospect["id"] and draft["status"] == "draft"
        assert (await member.get("/api/v1/growth/prospects")).status_code == 200
        assert (await member.get("/api/v1/growth/drafts")).status_code == 200
        resp = await member.post(
            f"/api/v1/growth/drafts/{draft['id']}/status", json={"status": "proposed"}
        )
        assert resp.status_code == 200

    def test_every_route_carries_a_guard(self):
        """Pins the WIRING, not one route: a /growth route added later without
        an RBAC guard fails here rather than shipping open (F3 was exactly that
        — the actions were registered but no route enforced them)."""
        from pocketpaw_ee.cloud.growth.router import router as _growth_router
        from pocketpaw_ee.cloud.growth.social.router import router as _social_router
        from pocketpaw_ee.cloud.license import require_license as _require_license

        assert any(dep.dependency is _require_license for dep in _social_router.dependencies), (
            "the Growth › Social router must carry the license gate"
        )

        expected = {
            ("GET", "/growth/prospects"): "growth.read",
            ("GET", "/growth/prospects/facets"): "growth.read",
            ("GET", "/growth/prospects/{prospect_id}"): "growth.read",
            ("GET", "/growth/drafts"): "growth.read",
            ("POST", "/growth/prospects"): "growth.write",
            ("POST", "/growth/prospects/bulk"): "growth.write",
            ("POST", "/growth/prospects/{prospect_id}/drafts"): "growth.write",
            ("PATCH", "/growth/prospects/{prospect_id}"): "growth.write",
            ("POST", "/growth/prospects/bulk-delete"): "growth.write",
            ("POST", "/growth/prospects/research-batch"): "growth.write",
            ("DELETE", "/growth/prospects/{prospect_id}"): "growth.write",
            ("POST", "/growth/prospects/{prospect_id}/research"): "growth.write",
            ("POST", "/growth/prospects/{prospect_id}/draft"): "growth.write",
            ("POST", "/growth/drafts/{draft_id}/status"): "growth.write",
            # Editing a draft's COPY is authoring, not outbound — and the
            # service refuses it past ``draft`` anyway, so it can never touch
            # copy the gate has already been shown.
            ("PATCH", "/growth/drafts/{draft_id}"): "growth.write",
            # The outbound verb sits at the ADMIN tier the executor re-checks.
            ("POST", "/growth/drafts/{draft_id}/propose"): "growth.manage",
            # G-10a's batch propose is the same outbound verb over N ids, so
            # it sits at the same ADMIN tier — a lower tier here would be a
            # way to file proposals the executor then refuses at approve time.
            ("POST", "/growth/drafts/propose-batch"): "growth.manage",
            # G-8's manual LinkedIn surface. mark-sent is an OUTBOUND verb —
            # same ADMIN tier as propose — and it walks the gate seam, since
            # ``sent`` is gate-owned.
            ("GET", "/growth/linkedin/queue"): "growth.read",
            ("POST", "/growth/linkedin/{draft_id}/mark-sent"): "growth.manage",
            # The ICP surface (feat/growth-discovery). Describing who you want
            # is authoring work, so it sits at the same MEMBER tier as writing
            # a draft — an ICP cannot send anything, and the discovery run it
            # schedules files prospects at ``status="new"`` with no draft.
            ("GET", "/growth/icps"): "growth.read",
            ("GET", "/growth/icps/{icp_id}"): "growth.read",
            ("POST", "/growth/icps"): "growth.write",
            ("PATCH", "/growth/icps/{icp_id}"): "growth.write",
            ("DELETE", "/growth/icps/{icp_id}"): "growth.write",
            # Preview writes nothing, but it spends a real research pass — not
            # the outbound verb (it cannot reach a prospect), not free either.
            ("POST", "/growth/icps/{icp_id}/preview"): "growth.write",
            ("POST", "/growth/icps/{icp_id}/preview/file"): "growth.write",
            # Per-channel delivery queues. Reading one is ordinary; starting
            # deliveries and switching mock delivery on decide what an
            # approval does, so both sit at the outbound ADMIN tier.
            ("GET", "/growth/queue/{channel}"): "growth.read",
            ("POST", "/growth/queue/{channel}/deliver-approved"): "growth.manage",
            ("GET", "/growth/settings"): "growth.read",
            ("PATCH", "/growth/settings"): "growth.manage",
            # Growth › Social. Nothing here leaves the workspace (no posting,
            # no account connections), so reads are growth.read and every
            # write — analysis and idea generation included — growth.write.
            ("GET", "/growth/social/profiles"): "growth.read",
            ("POST", "/growth/social/profiles"): "growth.write",
            ("GET", "/growth/social/profile"): "growth.read",
            ("PUT", "/growth/social/profile"): "growth.write",
            ("PATCH", "/growth/social/profile"): "growth.manage",
            ("POST", "/growth/social/profile/archive"): "growth.manage",
            ("POST", "/growth/social/profile/analyze"): "growth.write",
            ("POST", "/growth/social/profile/complete"): "growth.write",
            ("POST", "/growth/social/ideas/generate"): "growth.write",
            ("POST", "/growth/social/ideas/daily"): "growth.write",
            ("POST", "/growth/social/experiments"): "growth.write",
            ("GET", "/growth/social/experiments"): "growth.read",
            ("POST", "/growth/social/experiments/{experiment_id}/close"): "growth.write",
            ("GET", "/growth/social/review"): "growth.read",
            ("GET", "/growth/social/learnings"): "growth.read",
            ("POST", "/growth/social/learnings/propose"): "growth.write",
            ("PATCH", "/growth/social/learnings/{learning_id}"): "growth.write",
            ("GET", "/growth/social/ideas"): "growth.read",
            ("PATCH", "/growth/social/ideas/{idea_id}"): "growth.write",
            ("POST", "/growth/social/ideas/schedule"): "growth.write",
            ("GET", "/growth/social/ideas/{idea_id}"): "growth.read",
            ("POST", "/growth/social/ideas/{idea_id}/media"): "growth.write",
            ("GET", "/growth/social/meme-formats"): "growth.read",
            ("POST", "/growth/social/characters"): "growth.write",
            ("DELETE", "/growth/social/characters/{character_id}"): "growth.write",
            ("POST", "/growth/social/memes"): "growth.write",
            ("GET", "/growth/icps/{icp_id}/pulse"): "growth.read",
            ("POST", "/growth/icps/{icp_id}/pulse/refresh"): "growth.write",
            ("POST", "/growth/icps/{icp_id}/pulse/prospects"): "growth.write",
            ("POST", "/growth/prospects/{prospect_id}/signals"): "growth.write",
            ("GET", "/growth/social/pulse"): "growth.read",
            ("GET", "/growth/social/format-refs"): "growth.read",
            ("POST", "/growth/social/pulse/refresh"): "growth.write",
            ("POST", "/growth/social/pulse/use"): "growth.write",
            ("POST", "/growth/social/ideas/{idea_id}/unschedule"): "growth.write",
            ("GET", "/growth/social/accounts"): "growth.read",
            ("POST", "/growth/social/accounts/connect"): "growth.manage",
            ("POST", "/growth/social/accounts/telegram/check"): "growth.manage",
            ("DELETE", "/growth/social/accounts/{account_id}"): "growth.manage",
            ("GET", "/growth/social/accounts/{account_id}/channels"): "growth.read",
            ("POST", "/growth/social/media"): "growth.manage",
            ("POST", "/growth/social/posts"): "growth.manage",
            ("GET", "/growth/social/posts"): "growth.read",
            ("GET", "/growth/social/metrics/summary"): "growth.read",
            ("GET", "/growth/social/replies"): "growth.read",
            ("POST", "/growth/social/replies/draft"): "growth.write",
            ("PATCH", "/growth/social/replies/{reply_id}"): "growth.write",
            ("GET", "/growth/social/blueprint"): "growth.read",
            ("GET", "/growth/social/blueprint/diff"): "growth.read",
            ("PUT", "/growth/social/blueprint/draft"): "growth.manage",
            ("POST", "/growth/social/blueprint/seed"): "growth.manage",
            ("POST", "/growth/social/blueprint/regenerate"): "growth.manage",
            ("POST", "/growth/social/blueprint/approve"): "growth.manage",
            ("GET", "/growth/social/blueprint/units"): "growth.read",
            ("PUT", "/growth/social/blueprint/units/{unit}/draft"): "growth.manage",
            ("DELETE", "/growth/social/blueprint/units/{unit}/draft"): "growth.manage",
            ("POST", "/growth/social/blueprint/units/{unit}/approve"): "growth.manage",
            ("POST", "/growth/social/blueprint/units/{unit}/formats/{name}/status"): (
                "growth.manage"
            ),
            ("GET", "/growth/social/blueprint/units/{unit}/diff"): "growth.read",
            ("GET", "/growth/social/blueprint/live"): "growth.read",
            ("GET", "/growth/social/setup-status"): "growth.read",
            ("POST", "/growth/social/setup-status/skip"): "growth.write",
            ("GET", "/growth/social/tasks"): "growth.read",
            ("POST", "/growth/social/tasks"): "growth.write",
            ("PATCH", "/growth/social/tasks/{task_id}"): "growth.write",
            ("DELETE", "/growth/social/tasks/{task_id}"): "growth.write",
            ("POST", "/growth/social/tasks/{task_id}/done"): "growth.write",
            ("GET", "/growth/social/plan"): "growth.read",
        }

        seen: dict[tuple[str, str], str] = {}
        for route in [*_growth_router.routes, *_social_router.routes]:
            names = [
                getattr(dep.dependency, "__name__", "")
                for dep in getattr(route, "dependencies", [])
            ]
            guards = [n for n in names if n.startswith("require_action_growth_")]
            for method in route.methods - {"HEAD", "OPTIONS"}:
                assert guards, f"{method} {route.path} has no growth RBAC guard"
                seen[(method, route.path)] = guards[0].replace("require_action_growth_", "growth.")

        assert seen == expected


# ---------------------------------------------------------------------------
# Batch propose (G-10a) — N ids, N gated proposals, no shortcut
# ---------------------------------------------------------------------------


BATCH_URL = "/api/v1/growth/drafts/propose-batch"


async def _n_drafts(client: AsyncClient, n: int, *, prefix: str = "batch") -> list[dict]:
    """n prospects, one email draft each. Each gets its own domain — the
    (workspace, domain) index is unique, so two calls in one test need
    distinct prefixes or the second 409s."""
    drafts = []
    for i in range(n):
        _, draft = await _drafted_prospect(
            client, domain=f"{prefix}-{i:02d}.io", company=f"Co {prefix} {i:02d}"
        )
        drafts.append(draft)
    return drafts


class TestProposeBatch:
    """A batch is a UI convenience over N gated proposals, never a way around
    the gate: every id rides the same ``propose_send`` path, so each draft
    still needs its own human approval in the Tray."""

    @pytest.mark.asyncio
    async def test_twelve_valid_ids_file_twelve_gated_proposals(self, w1, gate_store):
        drafts = await _n_drafts(w1, 12)

        resp = await w1.post(BATCH_URL, json={"draft_ids": [d["id"] for d in drafts]})

        assert resp.status_code == 200, resp.text
        assert resp.json() == {"proposed": 12, "failed": []}

        # One gated proposal per draft — filed through the gate, not around it.
        actions = await gate_store.list_actions(limit=100)
        assert len(actions) == 12
        blobs = [a.parameters["_growth_send"] for a in actions]
        assert all(b["kind"] == "growth_send" for b in blobs)
        assert all(b["workspace_id"] == "w1" for b in blobs)
        assert {b["draft_id"] for b in blobs} == {d["id"] for d in drafts}
        # Every one is PENDING: nothing was approved, nothing was sent.
        assert all(str(getattr(a.status, "value", a.status)) == "pending" for a in actions)
        for draft in drafts:
            assert await _draft_status(w1, draft["id"]) == "proposed"

    @pytest.mark.asyncio
    async def test_mixed_validity_proposes_the_good_and_reports_the_bad(self, w1, gate_store):
        """A bad id becomes an indexed error entry; the ids around it still
        get proposed — same partial-success contract as bulk ingest."""
        good = await _n_drafts(w1, 2, prefix="good")
        already = (await _n_drafts(w1, 1, prefix="already"))[0]
        await _propose(w1, already["id"])  # now 'proposed' — can't move again

        ids = [good[0]["id"], "not-an-object-id", already["id"], good[1]["id"]]
        resp = await w1.post(BATCH_URL, json={"draft_ids": ids})

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["proposed"] == 2
        assert [e["index"] for e in body["failed"]] == [1, 2]
        assert body["failed"][0] == {
            "index": 1,
            "draft_id": "not-an-object-id",
            "code": "draft.not_found",
            "message": body["failed"][0]["message"],
        }
        assert body["failed"][1]["draft_id"] == already["id"]
        assert body["failed"][1]["code"] == "draft.illegal_transition"

        # The valid ones really landed.
        assert await _draft_status(w1, good[0]["id"]) == "proposed"
        assert await _draft_status(w1, good[1]["id"]) == "proposed"
        # 1 from the setup propose + 2 from the batch. The already-proposed
        # draft did NOT get a second proposal.
        assert len(await gate_store.list_actions(limit=100)) == 3

    @pytest.mark.asyncio
    async def test_over_one_hundred_ids_is_422_before_anything_is_filed(self, w1, gate_store):
        drafts = await _n_drafts(w1, 2)
        oversized = [drafts[0]["id"]] * 101

        resp = await w1.post(BATCH_URL, json={"draft_ids": oversized})

        assert resp.status_code == 422, resp.text
        # The cap is enforced at the DTO boundary — no proposal was filed.
        assert await gate_store.list_actions(limit=100) == []
        assert await _draft_status(w1, drafts[0]["id"]) == "draft"

    @pytest.mark.asyncio
    async def test_exactly_one_hundred_ids_is_accepted(self, w1):
        """The cap is 100, not 99 — pins the boundary."""
        draft = (await _n_drafts(w1, 1))[0]
        # 1 real id + 99 unknown ones: proves the payload passed validation
        # (a 422 would mean the cap fired) without creating 100 drafts.
        ids = [draft["id"]] + [f"missing-{i}" for i in range(99)]
        resp = await w1.post(BATCH_URL, json={"draft_ids": ids})
        assert resp.status_code == 200, resp.text
        assert resp.json()["proposed"] == 1
        assert len(resp.json()["failed"]) == 99

    @pytest.mark.asyncio
    async def test_a_member_cannot_batch_propose(self, w1, gate_store):
        """Same ADMIN tier as the single propose — batching must not be a
        cheaper route to the outbound verb."""
        drafts = await _n_drafts(w1, 2)
        transport = ASGITransport(app=_build_growth_app("w1", role="member"))
        async with AsyncClient(transport=transport, base_url="http://t") as member:
            resp = await member.post(BATCH_URL, json={"draft_ids": [d["id"] for d in drafts]})

        assert resp.status_code == 403, resp.text
        assert resp.json()["error"]["code"] == "workspace.insufficient_role"
        assert await gate_store.list_actions(limit=100) == []
        assert await _draft_status(w1, drafts[0]["id"]) == "draft"

    @pytest.mark.asyncio
    async def test_another_tenants_draft_ids_propose_nothing(self, w1, w2, gate_store):
        """Cross-tenant ids 404 into the failed list — existence never leaks
        and no proposal is filed against the other workspace's draft."""
        foreign = await _n_drafts(w2, 2)

        resp = await w1.post(BATCH_URL, json={"draft_ids": [d["id"] for d in foreign]})

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["proposed"] == 0
        assert [e["code"] for e in body["failed"]] == ["draft.not_found", "draft.not_found"]
        assert await gate_store.list_actions(limit=100) == []
        assert await _draft_status(w2, foreign[0]["id"]) == "draft"

    @pytest.mark.asyncio
    async def test_an_empty_batch_is_a_no_op(self, w1, gate_store):
        resp = await w1.post(BATCH_URL, json={"draft_ids": []})
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"proposed": 0, "failed": []}
        assert await gate_store.list_actions(limit=100) == []


# ---------------------------------------------------------------------------
# The Approvals tray — Mission Control façade bulk approve / reject
# ---------------------------------------------------------------------------
#
# The tray calls ``/mission-control/items/bulk-*``, not the Instinct router. The
# façade must run the same growth hooks the router does: approve dispatches the
# send (draft leaves ``proposed``), reject flips the draft to ``rejected``. A
# single reject with no reason is accepted with a default reason.


@pytest.fixture
def mc_tray(monkeypatch, gate_store):
    """The Mission Control façade wired to the shared gate store."""
    from pocketpaw_ee.cloud.mission_control import service as mc_service

    monkeypatch.setattr(mc_service, "get_instinct_store", lambda *a, **k: gate_store)
    monkeypatch.setattr(
        mc_service.pockets_service, "visible_pocket_refs", AsyncMock(return_value=[])
    )
    return mc_service


class TestMissionControlTray:
    @pytest.mark.asyncio
    async def test_mc_bulk_approve_dispatches_send_and_draft_leaves_proposed(
        self, w1, mc_tray, gate_store, pool, authorized
    ):
        _, draft = await _drafted_prospect(w1)
        prop = await _propose(w1, draft["id"])

        result = await mc_tray.agent_bulk_approve(
            _make_ctx("w1", "approver-1"), {"ids": [f"nudge:{prop['proposal_id']}"]}
        )

        assert [row["id"] for row in result["approved"]] == [prop["proposal_id"]]
        assert result["executed"][0]["executed"] is True
        assert await _draft_status(w1, draft["id"]) == "approved"
        assert [(name, args[0]) for name, args, _kw in pool.calls] == [
            ("growth.dispatch", draft["id"])
        ]

    @pytest.mark.asyncio
    async def test_mc_bulk_reject_flips_draft_rejected(
        self, w1, mc_tray, gate_store, pool, authorized
    ):
        _, draft_a = await _drafted_prospect(w1)
        _, draft_b = await _drafted_prospect(w1, domain="beta.io", company="Beta")
        prop_a = await _propose(w1, draft_a["id"])
        prop_b = await _propose(w1, draft_b["id"])

        result = await mc_tray.agent_bulk_reject(
            _make_ctx("w1", "approver-1"),
            {"ids": [prop_a["proposal_id"], prop_b["proposal_id"]], "reason": "tone is off"},
        )

        assert len(result["rejected"]) == 2
        assert await _draft_status(w1, draft_a["id"]) == "rejected"
        assert await _draft_status(w1, draft_b["id"]) == "rejected"
        assert pool.calls == []

    @pytest.mark.asyncio
    async def test_mc_single_reject_without_reason_flips_draft(
        self, w1, mc_tray, gate_store, pool, authorized
    ):
        _, draft = await _drafted_prospect(w1)
        prop = await _propose(w1, draft["id"])

        result = await mc_tray.agent_bulk_reject(
            _make_ctx("w1", "approver-1"), {"ids": [prop["proposal_id"]], "reason": ""}
        )

        assert result["rejected"][0]["rejected_reason"] == "Rejected without a reason"
        assert await _draft_status(w1, draft["id"]) == "rejected"
        assert pool.calls == []

    @pytest.mark.asyncio
    async def test_blob_and_work_item_carry_the_recipient_and_copy(self, w1, mc_tray, gate_store):
        from pocketpaw_ee.cloud.mission_control.dto import ListWorkItemsRequest

        _, draft = await _drafted_prospect(w1, emails=["not-an-address", "sam@acme-dental.com"])
        prop = await _propose(w1, draft["id"])

        blob = (await gate_store.get_action(prop["proposal_id"])).parameters["_growth_send"]
        # The address the email dispatch will actually use (first one with an @).
        assert blob["recipient"] == "sam@acme-dental.com"

        items = await mc_tray.agent_list_work_items(
            _make_ctx("w1", "approver-1"), ListWorkItemsRequest()
        )
        item = next(it for it in items if it.source_id == prop["proposal_id"])
        assert item.preview.model_dump() == {
            "kind": "growth_send",
            "channel": "email",
            "recipient": "sam@acme-dental.com",
            "subject": "Quick idea for Acme Dental",
            "body": "Saw your booking flow — here's a live demo.",
        }


class TestRecipientDrift:
    """The human approves the address shown in the tray. If the prospect's
    address changed after the proposal was filed, the approval must not send to
    the new address: the executor refuses and nothing is queued."""

    @pytest.mark.asyncio
    async def test_changed_email_after_propose_is_refused(
        self, w1, tray_w1, gate_store, pool, authorized
    ):
        prospect, draft = await _drafted_prospect(w1, emails=["sam@acme-dental.com"])
        prop = await _propose(w1, draft["id"])

        resp = await w1.patch(
            f"/api/v1/growth/prospects/{prospect['id']}",
            json={"emails": ["someone-else@acme-dental.com"]},
        )
        assert resp.status_code == 200, resp.text

        resp = await tray_w1.post(f"/instinct/actions/{prop['proposal_id']}/approve")
        assert resp.status_code == 200, resp.text

        assert pool.calls == []
        action = await gate_store.get_action(prop["proposal_id"])
        assert str(getattr(action.status, "value", action.status)) == "failed"
        assert "address changed since this was proposed" in (action.error or "")
        assert await _draft_status(w1, draft["id"]) == "draft"

    @pytest.mark.asyncio
    async def test_unchanged_email_still_sends(self, w1, tray_w1, gate_store, pool, authorized):
        _, draft = await _drafted_prospect(w1, emails=["Sam@Acme-Dental.com"])
        prop = await _propose(w1, draft["id"])

        resp = await tray_w1.post(f"/instinct/actions/{prop['proposal_id']}/approve")
        assert resp.status_code == 200, resp.text

        assert [args[0] for _name, args, _kw in pool.calls] == [draft["id"]]
        assert await _draft_status(w1, draft["id"]) == "approved"
