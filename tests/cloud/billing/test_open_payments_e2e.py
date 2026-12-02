# tests/cloud/billing/test_open_payments_e2e.py — the buy path with payments
# OPEN, end to end: top-up checkout -> signed Dodo webhook -> credits granted ->
# a ``site`` plan bought from the wallet -> the site holds the tier and the debit.
#
# Mocked only at the boundary. The real Dodo SDK builds the checkout request and
# an ``httpx.MockTransport`` answers it, so the URL, body and metadata the SDK
# would put on the wire are what get asserted. The webhook is signed with the
# configured secret and POSTed to the real public webhook router. Settings are
# patched for EVERY module that bound ``get_settings``, so the router-built
# provider, the billing service and the entitlements read all see one posture.
#
# Test mode never grants: ``_webhook_grants_allowed`` needs ``live_mode`` so a
# public test card cannot mint real credits. A test-mode rehearsal therefore
# proves checkout creation and webhook verification, never the grant; the last
# test pins that. The workspace is on Go with its one carried site slot filled,
# because that is the only workspace the wallet sells a site plan to (the free
# workspace plan has no ``sites`` feature).

from __future__ import annotations

import base64
import json
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from pocketpaw_ee.cloud._core.errors import InsufficientCredits
from pocketpaw_ee.cloud.billing import service as billing_service
from pocketpaw_ee.cloud.billing.providers import dodo as dodo_provider
from pocketpaw_ee.cloud.credits import service as credits_service
from pocketpaw_ee.cloud.entitlements import service as entitlements_service
from pocketpaw_ee.cloud.models.payment import Payment
from pocketpaw_ee.cloud.models.site import Site
from pocketpaw_ee.sites import service as sites_service
from standardwebhooks import Webhook

pytestmark = pytest.mark.anyio

SECRET = "whsec_" + base64.b64encode(b"open-payments-e2e-secret-32byte!").decode()
CREDIT_PRODUCT = "prod_credits_e2e"
DODO_HOSTS = {"live_mode": "live.dodopayments.com", "test_mode": "test.dodopayments.com"}


def _posture(monkeypatch, env: str) -> None:
    """Open payments in ``env`` for every reader of ``pocketpaw.config.get_settings``."""
    import pocketpaw.config as config

    real = config.get_settings
    settings = real().model_copy(
        update={
            "payments_open": True,
            "dodo_environment": env,
            "dodo_payments_api_key": "dodo_e2e_fake_key",
            "dodo_webhook_secret": SECRET,
            "dodo_credit_product_id": CREDIT_PRODUCT,
        }
    )
    for mod in list(sys.modules.values()):
        if getattr(mod, "get_settings", None) is real:
            monkeypatch.setattr(mod, "get_settings", lambda *a, **k: settings)
    # The billing conftest wraps this one; replace the wrapper too.
    monkeypatch.setattr(billing_service, "get_settings", lambda *a, **k: settings)


def _dodo_transport(monkeypatch) -> list[httpx.Request]:
    """Answer the real SDK's HTTP calls; any call but ``POST /payments`` fails."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.method == "POST" and request.url.path == "/payments", request.url
        return httpx.Response(
            200,
            json={
                "payment_id": "pay_e2e_1",
                "payment_link": "https://checkout.dodopayments.com/buy/pay_e2e_1",
                "client_secret": "cs_e2e",
                "customer": {
                    "customer_id": "cus_e2e",
                    "email": "owner@example.com",
                    "name": "owner",
                },
                "metadata": json.loads(request.content)["metadata"],
                "total_amount": json.loads(request.content)["product_cart"][0]["amount"],
            },
        )

    real_client = dodo_provider.AsyncDodoPayments

    def _client(**kw):
        return real_client(
            **kw, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        )

    monkeypatch.setattr(dodo_provider, "AsyncDodoPayments", _client)
    return seen


def _app(monkeypatch, workspace_id: str) -> FastAPI:
    from pocketpaw_ee.cloud._core.http import add_error_handler
    from pocketpaw_ee.cloud.auth import current_active_user
    from pocketpaw_ee.cloud.billing.router import router as billing_router
    from pocketpaw_ee.cloud.billing.webhooks import router as webhook_router
    from pocketpaw_ee.cloud.entitlements.router import router as entitlements_router
    from pocketpaw_ee.cloud.license import require_license
    from pocketpaw_ee.guards import deps as guards_deps

    monkeypatch.setattr(guards_deps, "_has_action_override", AsyncMock(return_value=False))
    owner = SimpleNamespace(
        id="u1",
        active_workspace=workspace_id,
        workspaces=[SimpleNamespace(workspace=workspace_id, role="owner")],
    )

    async def _user():
        return owner

    app = FastAPI()
    add_error_handler(app)
    app.dependency_overrides[require_license] = lambda: None
    app.dependency_overrides[current_active_user] = _user
    app.include_router(billing_router)
    app.include_router(entitlements_router)
    app.include_router(webhook_router)  # public: no auth, the signature is the gate
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app")


def _signed_payment(metadata: dict, amount: int, msg_id: str) -> tuple[bytes, dict]:
    """The ``payment.succeeded`` Dodo sends for the checkout, signed like Dodo signs it."""
    body = json.dumps(
        {
            "business_id": "biz_e2e",
            "type": "payment.succeeded",
            "timestamp": datetime.now(UTC).isoformat(),
            "data": {
                "payment_id": "pay_e2e_1",
                "metadata": metadata,
                "total_amount": amount,
                "currency": "USD",
                "product_cart": [{"product_id": CREDIT_PRODUCT, "quantity": 1}],
            },
        }
    )
    ts = datetime.now(UTC)
    headers = {
        "webhook-id": msg_id,
        "webhook-timestamp": str(int(ts.timestamp())),
        "webhook-signature": Webhook(SECRET).sign(msg_id=msg_id, timestamp=ts, data=body),
        "content-type": "application/json",
    }
    return body.encode(), headers


async def _go_workspace_with_slot_used() -> str:
    from pocketpaw_ee.cloud.models.workspace import Workspace

    ws = Workspace(name="Acme", slug=f"acme-e2e-{datetime.now(UTC).timestamp()}", owner="u1")
    ws.plan = "go"
    await ws.insert()
    await Site(
        workspace=str(ws.id),
        pocket_id=f"decoy-{ws.id}",
        owner="u1",
        name="Carried",
        deployed=True,
        url="http://local/decoy/",
        plan_tier="staff",
        subscription_status="active",
        billing_rail="plan",
    ).insert()
    return str(ws.id)


async def _pocket(workspace_id: str, name: str) -> str:
    from pocketpaw_ee.cloud.models.pocket import Pocket

    doc = Pocket(workspace=workspace_id, name=name, owner="u1", type="site", pattern="landing")
    await doc.insert()
    return str(doc.id)


def _local_deploy(monkeypatch) -> None:
    from pocketpaw_ee.sites import local_server
    from pocketpaw_ee.sites.generator_client import BuildResult

    class _Gen:
        async def build(self, **kw):
            return BuildResult(project_dir="/tmp/site", ripple_version="0.2.0")

    monkeypatch.setenv("PAW_SITES_LOCAL", "1")
    monkeypatch.setattr(sites_service, "GeneratorClient", lambda *a, **k: _Gen())
    monkeypatch.setattr(local_server, "deploy_local", lambda sid, d, **kw: f"http://local/{sid}/")


async def _buy(workspace_id: str, pocket_id: str, plan: str):
    return await sites_service.publish_pocket(
        workspace_id=workspace_id,
        user_id="u1",
        pocket_id=pocket_id,
        site_plan_key=plan,
        purchase_authorized=True,
        _bundle_reader=lambda d: b"x",
    )


@pytest.mark.parametrize("env", ["live_mode", "test_mode"])
async def test_topup_checkout_hits_the_configured_dodo_environment(mongo_db, monkeypatch, env):
    _posture(monkeypatch, env)
    seen = _dodo_transport(monkeypatch)
    ws = await _go_workspace_with_slot_used()

    async with _client(_app(monkeypatch, ws)) as http:
        resp = await http.post("/billing/topup", json={"amount_credits": 2000})

    assert resp.status_code == 200, resp.text
    assert resp.json()["checkout_url"] == "https://checkout.dodopayments.com/buy/pay_e2e_1"
    assert len(seen) == 1
    assert seen[0].url.host == DODO_HOSTS[env]
    assert seen[0].headers["authorization"] == "Bearer dodo_e2e_fake_key"
    sent = json.loads(seen[0].content)
    assert sent["payment_link"] is True
    assert sent["product_cart"] == [{"product_id": CREDIT_PRODUCT, "quantity": 1, "amount": 2000}]
    assert sent["metadata"]["workspace_id"] == ws


async def test_open_payments_topup_then_buy_a_site_plan(mongo_db, monkeypatch):
    """The whole buy path in live mode, from checkout to the site's tier."""
    _posture(monkeypatch, "live_mode")
    seen = _dodo_transport(monkeypatch)
    _local_deploy(monkeypatch)
    ws = await _go_workspace_with_slot_used()

    async with _client(_app(monkeypatch, ws)) as http:
        ent = (await http.get("/entitlements")).json()
        assert ent["payments_open"] is True, "the client shows buy buttons off this field"

        resp = await http.post("/billing/topup", json={"amount_credits": 2000})
        assert resp.status_code == 200, resp.text

        # Dodo echoes the checkout's metadata back on the webhook; use what was sent.
        sent = json.loads(seen[0].content)
        body, headers = _signed_payment(sent["metadata"], 2000, "evt_e2e_topup")
        hook = await http.post("/billing/webhooks/dodo", content=body, headers=headers)
        assert hook.status_code == 200, hook.text
        assert hook.json() == {"ok": True, "granted": True}

        # A redelivery grants nothing more.
        again = await http.post("/billing/webhooks/dodo", content=body, headers=headers)
        assert again.json()["ok"] is True

        # A tampered body is refused before anything is trusted.
        bad = await http.post(
            "/billing/webhooks/dodo", content=body.replace(b"2000", b"9000"), headers=headers
        )
        assert bad.status_code == 400

    assert await credits_service.balance(ws) == 2000
    assert await credits_service.has_paid_credits(ws), "a top-up ends early-access status"
    payment = await Payment.find_one(Payment.workspace == ws)
    assert payment is not None and payment.credits_granted == 2000

    doc = await _buy(ws, await _pocket(ws, "Landing"), "site")

    assert doc.plan_tier == "site"
    assert doc.subscription_status == "active"
    assert doc.billing_rail == "credits"
    assert doc.deployed is True
    assert doc.renewal_date is not None
    assert await credits_service.balance(ws) == 2000 - 700
    debit = await credits_service.find_by_key(
        ws, billing_service.site_plan_debit_key(str(doc.id), "site", datetime.now(UTC))
    )
    assert debit is not None
    assert debit.cause == "site_plan" and debit.amount_delta == -700
    site_ent = entitlements_service.resolve_site_entitlements(
        site_id=str(doc.id),
        workspace_id=ws,
        plan_tier=doc.plan_tier,
        subscription_status=doc.subscription_status,
        concierge_enabled=False,
    )
    assert site_ent.subscription_active is True
    assert site_ent.badge_required is False, "a paid site drops the attribution badge"

    # Out of credits: 1,300 left cannot buy a $19 staff site. Nothing moves.
    with pytest.raises(InsufficientCredits):
        await _buy(ws, await _pocket(ws, "Second"), "staff")
    assert await credits_service.balance(ws) == 1300


async def test_test_mode_delivery_grants_nothing(mongo_db, monkeypatch):
    """Why a test-mode rehearsal cannot prove the grant: a verified test-mode
    payment is recorded for review and grants 0."""
    _posture(monkeypatch, "test_mode")
    ws = await _go_workspace_with_slot_used()
    body, headers = _signed_payment({"workspace_id": ws}, 2000, "evt_e2e_testmode")

    async with _client(_app(monkeypatch, ws)) as http:
        hook = await http.post("/billing/webhooks/dodo", content=body, headers=headers)

    assert hook.status_code == 200, hook.text
    assert hook.json() == {"ok": True, "granted": False}
    assert await credits_service.balance(ws) == 0
    payment = await Payment.find_one(Payment.workspace == ws)
    assert payment is not None and payment.credits_granted == 0


async def test_topup_checkout_returns_the_buyer_to_the_app(mongo_db, monkeypatch):
    """A top-up that falls back to a full-page redirect must bring the buyer back.

    The subscription checkout has carried a return url since the checkout-sessions
    fix; the top-up sent none, so a buyer who paid on Dodo's page stayed there.
    It goes through the same backend return hop, carrying the app origin."""
    from pocketpaw_ee.cloud._core.public_url import public_base_url

    _posture(monkeypatch, "live_mode")
    seen = _dodo_transport(monkeypatch)
    ws = await _go_workspace_with_slot_used()

    async with _client(_app(monkeypatch, ws)) as http:
        resp = await http.post(
            "/billing/topup",
            json={"amount_credits": 2000},
            headers={"origin": "https://os.example.com"},
        )

    assert resp.status_code == 200, resp.text
    sent = json.loads(seen[0].content)
    assert sent["return_url"] == (
        f"{public_base_url()}/api/v1/billing/checkout/return/success"
        "?to=https%3A%2F%2Fos.example.com"
    )
