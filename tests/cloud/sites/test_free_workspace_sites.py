# tests/cloud/sites/test_free_workspace_sites.py: a workspace on the free plan
# carries the ``sites`` feature, so it can publish a free-tier site and buy the
# paid ``site`` / ``staff`` tiers from its credit wallet. The free plan carries no
# plan sites (``_INCLUDED_SITES["free"]`` is 0), so every paid tier goes down the
# credits rail at its full monthly price.
#
# Early-access grant credits cannot buy a paid tier: while the workspace is unpaid
# early access (``credits.guards.is_platform_funded_free``) the purchase is refused
# with 403 ``early_access.not_available`` before any debit, and a due renewal
# lapses to the free floor. A top-up lifts it. A Go workspace is never early
# access, so its grant credits still pay.
#
# Real Workspace, Site and ledger docs (mongomock); only the generator and the
# local deploy are faked, through the helpers ``test_credits_publish`` owns.
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pocketpaw_ee.cloud._core.errors import EarlyAccessNotAvailable
from pocketpaw_ee.cloud.billing import plans
from pocketpaw_ee.cloud.credits import service as credits_service
from pocketpaw_ee.cloud.entitlements import service as entitlements_service
from pocketpaw_ee.cloud.models.site import Site
from pocketpaw_ee.sites import service as sites_service
from pocketpaw_ee.sites.renewal_sweeper import sweep_site_renewals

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


async def _grant_early_access(workspace_id: str, credits: int = 1000) -> None:
    """The one-time early-access grant: platform money, not a payment."""
    await credits_service.grant(
        workspace_id,
        credits,
        cause="early_access",
        idempotency_key=f"early_access:{workspace_id}",
        kind="genesis",
    )


async def _publish(ws: str, pocket_id: str, tier: str | None = None):
    kw = {"site_plan_key": tier, "purchase_authorized": True} if tier else {}
    return await sites_service.publish_pocket(
        workspace_id=ws, user_id="u1", pocket_id=pocket_id, _bundle_reader=lambda d: b"x", **kw
    )


async def test_grant_credits_cannot_buy_a_paid_tier(mongo_db, monkeypatch):  # noqa: ARG001
    """An unpaid free workspace keeps its free site and its grant: the purchase is
    refused before the wallet moves."""
    _local_deploy(monkeypatch)
    ws = await _make_workspace("free", fill_slots=False)
    await _grant_early_access(ws)
    pocket_id = await _make_pocket(workspace_id=ws)
    live = await _publish(ws, pocket_id)
    assert live.deployed is True and live.plan_tier == "free"

    with pytest.raises(EarlyAccessNotAvailable) as exc:
        await _publish(ws, pocket_id, "site")

    assert exc.value.code == "early_access.not_available"
    assert await credits_service.balance(ws) == 1000, "a refused purchase moves no money"
    after = await Site.get(live.id)
    assert after.plan_tier == "free"
    assert after.subscription_status != "active"
    assert after.deployed is True, "the free site stays up"


async def test_a_top_up_lets_the_same_workspace_buy(mongo_db, monkeypatch):  # noqa: ARG001
    _local_deploy(monkeypatch)
    ws = await _make_workspace("free", fill_slots=False)
    await _grant_early_access(ws)
    await _fund(ws, 500)
    pocket_id = await _make_pocket(workspace_id=ws)

    doc = await _publish(ws, pocket_id, "site")

    assert doc.plan_tier == "site" and doc.subscription_status == "active"
    assert await credits_service.balance(ws) == 1500 - 700


async def test_go_workspace_still_pays_with_grant_credits(mongo_db, monkeypatch):  # noqa: ARG001
    """Go is not early access, so the rule leaves its wallet purchases alone, grant
    credits included, once its carried site is used."""
    _local_deploy(monkeypatch)
    ws = await _make_workspace("go")  # its one carried slot is already filled
    await _grant_early_access(ws)
    pocket_id = await _make_pocket(workspace_id=ws)

    doc = await _publish(ws, pocket_id, "site")

    assert doc.billing_rail == "credits" and doc.subscription_status == "active"
    assert await credits_service.balance(ws) == 1000 - 700


async def _due_credits_site(workspace_id: str) -> Site:
    doc = Site(
        workspace=workspace_id,
        pocket_id=f"pk-due-{workspace_id}",
        owner="u1",
        name="Due",
        deployed=True,
        url="http://local/due/",
        plan_tier="site",
        subscription_status="active",
        billing_rail="credits",
        renewal_date=datetime.now(UTC) - timedelta(days=1),
    )
    await doc.insert()
    return doc


async def test_renewal_on_an_early_access_workspace_lapses_without_a_debit(mongo_db):  # noqa: ARG001
    ws = await _make_workspace("free", fill_slots=False)
    await _grant_early_access(ws)
    doc = await _due_credits_site(ws)

    counts = await sweep_site_renewals()

    assert counts["lapsed"] == 1, counts
    assert await credits_service.balance(ws) == 1000
    after = await Site.get(doc.id)
    assert after.subscription_status == "cancelled" and after.renewal_date is None
    assert after.deployed is True


async def test_renewal_on_a_go_workspace_is_untouched_by_the_rule(mongo_db):  # noqa: ARG001
    """The check sits on the renewal path too, so pin that it cannot lapse a Go
    workspace: its paid site renews from grant credits and its plan-carried site
    (the filled slot) is never charged or lapsed."""
    ws = await _make_workspace("go")
    await _grant_early_access(ws)
    doc = await _due_credits_site(ws)

    counts = await sweep_site_renewals()

    assert counts["renewed"] == 1 and counts["lapsed"] == 0, counts
    assert await credits_service.balance(ws) == 1000 - 700
    assert (await Site.get(doc.id)).subscription_status == "active"
    carried = await Site.find(Site.workspace == ws, Site.billing_rail == "plan").to_list()
    assert [c.subscription_status for c in carried] == ["active"]
