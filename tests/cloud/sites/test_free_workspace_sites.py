# tests/cloud/sites/test_free_workspace_sites.py: a workspace on the free plan
# carries the ``sites`` feature, so it can publish a free-tier site and buy the
# paid ``site`` / ``staff`` tiers from its credit wallet. The free plan carries no
# plan sites (``_INCLUDED_SITES["free"]`` is 0), so every paid tier goes down the
# credits rail at its full monthly price.
#
# Real Workspace, Site and ledger docs (mongomock); only the generator and the
# local deploy are faked, through the helpers ``test_credits_publish`` owns.
from __future__ import annotations

import pytest
from pocketpaw_ee.cloud.billing import plans
from pocketpaw_ee.cloud.credits import service as credits_service
from pocketpaw_ee.cloud.entitlements import service as entitlements_service
from pocketpaw_ee.sites import service as sites_service

from tests.cloud.sites.test_credits_publish import (
    _fund,
    _local_deploy,
    _make_pocket,
    _make_workspace,
)

pytestmark = pytest.mark.anyio


async def test_free_workspace_entitlements_include_sites(mongo_db):  # noqa: ARG001
    ws = await _make_workspace("free", fill_slots=False)
    ent = await entitlements_service.resolve_entitlements(ws)
    assert ent.plan == "free"
    assert "sites" in ent.features
    assert plans.get_plan("free").included_sites == 0, "free carries no plan sites"


async def test_free_workspace_publishes_a_free_tier_site(mongo_db, monkeypatch):  # noqa: ARG001
    deploys = _local_deploy(monkeypatch)
    ws = await _make_workspace("free", fill_slots=False)
    await _fund(ws, 1000)
    pocket_id = await _make_pocket(workspace_id=ws)

    doc = await sites_service.publish_pocket(
        workspace_id=ws,
        user_id="u1",
        pocket_id=pocket_id,
        _bundle_reader=lambda d: b"x",
    )

    assert doc.deployed is True
    assert doc.plan_tier == "free"
    assert deploys
    assert await credits_service.balance(ws) == 1000, "a free-tier site costs nothing"


@pytest.mark.parametrize(("tier", "price"), [("site", 700), ("staff", 1900)])
async def test_free_workspace_buys_a_paid_tier_from_its_wallet(mongo_db, monkeypatch, tier, price):  # noqa: ARG001
    deploys = _local_deploy(monkeypatch)
    ws = await _make_workspace("free", fill_slots=False)
    await _fund(ws, 2000)
    pocket_id = await _make_pocket(workspace_id=ws)

    doc = await sites_service.publish_pocket(
        workspace_id=ws,
        user_id="u1",
        pocket_id=pocket_id,
        site_plan_key=tier,
        purchase_authorized=True,
        _bundle_reader=lambda d: b"x",
    )

    assert doc.deployed is True
    assert doc.plan_tier == tier
    assert doc.billing_rail == "credits"
    assert doc.subscription_status == "active"
    assert deploys
    assert await credits_service.balance(ws) == 2000 - price
