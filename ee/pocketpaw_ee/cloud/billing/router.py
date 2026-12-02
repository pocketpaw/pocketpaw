# ee/pocketpaw_ee/cloud/billing/router.py — the authenticated billing surface.
#
# Routes (all behind ``require_license``):
#   * POST /billing/topup     — buy credits; returns a Dodo hosted-checkout url.
#   * POST /billing/subscribe — open a recurring checkout for a plan tier.
#   * POST /billing/cancel    — cancel the workspace's active subscription.
#   * GET  /billing/usage     — daily usage by model, from the credit ledger.
#   * GET  /billing/plans, GET /billing/site-plans — the tenant-independent price
#     lists, deliberately ungated so members can read prices before asking.
#
# Thin adapter: logic lives in ``billing.service`` / ``plans`` / ``usage``.
# Credits and plan changes never land here; they land on the verified Dodo
# webhook (``billing.webhooks``, mounted separately with NO auth because the
# Standard-Webhooks signature is its trust boundary).
#
# WHO MAY SPEND: topup / subscribe / cancel need ``billing.manage`` (OWNER, the
# tier that governs money: a top-up can be $10,000 in one call); usage needs
# ``billing.view`` (ADMIN). The action guard is additive: ``current_workspace_id``
# answers "where", the guard answers "may they". Widening the top-up gate is not
# the fix for a member who wants credits; ``cloud/site_plan_requests/`` turns a
# refusal into a proposal an owner approves.
#
# RETURN URLS: topup and subscribe read the buyer's Origin (fallback Referer) and
# hand it to the service, which points Dodo's return url at the backend return
# hop so a buyer who paid on Dodo's page lands back on the app billing page.

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from pocketpaw_ee.cloud.billing import plans as plan_catalog
from pocketpaw_ee.cloud.billing import service as billing_service
from pocketpaw_ee.cloud.billing import site_plans as site_plan_catalog
from pocketpaw_ee.cloud.billing import usage as usage_service
from pocketpaw_ee.cloud.billing.dto import (
    CancelSubscriptionResponse,
    CreateSubscriptionRequest,
    CreateSubscriptionResponse,
    CreateTopupRequest,
    CreateTopupResponse,
    WorkspaceUsageResponse,
)
from pocketpaw_ee.cloud.entitlements.dto import (
    PlanCatalogResponse,
    SitePlanCatalogResponse,
    plan_tier_to_dto,
    site_plan_tier_to_dto,
)
from pocketpaw_ee.cloud.license import require_license
from pocketpaw_ee.cloud.shared.deps import (
    current_user_id,
    current_workspace_id,
    require_action_any_workspace,
)

router = APIRouter(prefix="/billing", tags=["Billing"], dependencies=[Depends(require_license)])

# WHO MAY SPEND, AND WHO MAY LOOK.
#
# ``require_license`` on the router answers "is this deployment entitled to
# billing at all". It does not answer "may THIS caller charge the company card",
# and neither do the handlers' ``current_workspace_id`` / ``current_user_id``:
# those establish WHICH workspace, never whether the caller may act on it. These
# two dependencies are the part that decides.
#
# ``require_action_any_workspace`` rather than plain ``require_action`` because no
# route here has a ``{workspace_id}`` path param — the workspace resolves from the
# caller's ``active_workspace``.
_require_billing_owner = Depends(require_action_any_workspace("billing.manage"))
_require_billing_admin = Depends(require_action_any_workspace("billing.view"))


@router.get("/plans", response_model=PlanCatalogResponse)
async def list_billing_plans() -> PlanCatalogResponse:
    """List the plan catalog — every tier with its allotment + features.

    Tenant-independent: the catalog is the same for every workspace (features
    come straight from ``PLAN_FEATURES``; allotments from the billing config
    constants). Cheapest tier first.
    """
    return PlanCatalogResponse(plans=[plan_tier_to_dto(t) for t in plan_catalog.list_plans()])


@router.get("/site-plans", response_model=SitePlanCatalogResponse)
async def list_billing_site_plans() -> SitePlanCatalogResponse:
    """List the PER-SITE plan catalog — every tier with its annual price + the
    Cloudflare features it resells (BC-10 provisions those when a domain is added).

    Tenant-independent: the per-site catalog is the same for every workspace, so
    no workspace scoping (mirrors GET /billing/plans). Cheapest tier first.
    """
    return SitePlanCatalogResponse(
        site_plans=[site_plan_tier_to_dto(t) for t in site_plan_catalog.list_site_plans()]
    )


# ``YYYY-MM-DD`` — a light date-shape guard at the edge so a malformed param 422s
# before the service is reached (the service re-validates + clamps the span).
_DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


@router.get(
    "/usage",
    response_model=WorkspaceUsageResponse,
    dependencies=[_require_billing_admin],
)
async def get_usage(
    workspace_id: str = Depends(current_workspace_id),
    start_date: str | None = Query(
        default=None,
        pattern=_DATE_PATTERN,
        description="Start of the window, YYYY-MM-DD. Defaults to 30 days ago when omitted.",
    ),
    end_date: str | None = Query(
        default=None,
        pattern=_DATE_PATTERN,
        description="End of the window, YYYY-MM-DD. Defaults to today when omitted.",
    ),
) -> WorkspaceUsageResponse:
    """Return the caller's workspace's daily usage, broken down by model.

    Daily usage (spend in CREDITS and request count per model) over
    ``[start_date, end_date]``, sourced from the workspace's CREDIT LEDGER (the
    wallet's own meter) and scoped to that workspace — so the chart matches the
    wallet in every metering mode. When both dates are omitted the window defaults
    to the last 30 days. The response stays DAILY — the frontend aggregates to
    weekly / monthly and filters by model client-side, and it must aggregate the
    ``*_micro`` figures: a chat run costs about 375_000 micro-credits, so the
    whole-credit fields are 0 for a day of ordinary light usage. (``tokens`` is
    real volume — the metering path stamps ``total_tokens`` on each debit ref;
    only debits written before that contribute 0.)

    A workspace with no spend in the window returns an empty contract (no models,
    no buckets, total 0) at HTTP 200 — not an error.
    """
    return await usage_service.get_workspace_usage(
        workspace_id,
        start_date=start_date,
        end_date=end_date,
    )


@router.post(
    "/topup",
    response_model=CreateTopupResponse,
    dependencies=[_require_billing_owner],
)
async def create_topup(
    body: CreateTopupRequest,
    request: Request,
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
) -> CreateTopupResponse:
    """Buy ``amount_credits`` of credits for the caller's workspace.

    Returns the hosted-checkout url the buyer is redirected to. Credits are NOT
    granted here — they land when Dodo posts a verified ``payment.succeeded`` to
    the public webhook. ``amount_credits`` is integer credits (1 credit == $0.01)
    for USD, or the charge in paise when ``currency`` is INR (Paw Partners).
    The buyer's Origin rides into the checkout's return url, as on /subscribe.
    """
    result = await billing_service.create_topup(
        workspace_id=workspace_id,
        user_id=user_id,
        amount_credits=body.amount_credits,
        currency=body.currency,
        origin=_request_origin(request),
    )
    return CreateTopupResponse(checkout_url=result["checkout_url"])


def _request_origin(request: Request) -> str:
    """The buyer's app origin, for building the post-checkout return_url.

    Prefer the ``Origin`` header (sent by the browser on the fetch); fall back to
    deriving ``scheme://host`` from ``Referer`` when Origin is absent (some
    same-origin navigations omit Origin). Empty string when neither is usable —
    the service then falls back to the ``dodo_checkout_return_base`` config.
    """
    origin = (request.headers.get("origin") or "").strip()
    if origin:
        return origin
    referer = (request.headers.get("referer") or "").strip()
    if referer:
        from urllib.parse import urlsplit

        parts = urlsplit(referer)
        if parts.scheme and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return ""


@router.post(
    "/subscribe",
    response_model=CreateSubscriptionResponse,
    dependencies=[_require_billing_owner],
)
async def create_subscription(
    body: CreateSubscriptionRequest,
    request: Request,
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
) -> CreateSubscriptionResponse:
    """Subscribe the caller's workspace to ``plan_key`` — recurring checkout.

    Returns the hosted-checkout url the buyer is redirected to. The plan is NOT
    upgraded and credits are NOT granted here — both land when Dodo posts a
    verified ``subscription.active`` to the public webhook; each renewal then
    grants the tier's monthly allotment additively (unused credits roll over).

    The buyer's ``Origin`` (fallback ``Referer``) header is threaded into the
    checkout's return_url / cancel_url so Dodo returns them to the app's billing
    page after pay / cancel — without it the buyer is stranded on the gateway.
    """
    result = await billing_service.subscribe(
        workspace_id=workspace_id,
        user_id=user_id,
        plan_key=body.plan_key,
        origin=_request_origin(request),
    )
    return CreateSubscriptionResponse(checkout_url=result["checkout_url"])


@router.post(
    "/cancel",
    response_model=CancelSubscriptionResponse,
    dependencies=[_require_billing_owner],
)
async def cancel_subscription(
    workspace_id: str = Depends(current_workspace_id),
) -> CancelSubscriptionResponse:
    """Cancel the caller's workspace's ACTIVE recurring subscription. No body.

    Tells the gateway to stop billing the workspace's active subscription. The plan
    revert (``Workspace.plan`` -> free) is NOT applied here — it lands reactively
    when Dodo posts the verified ``subscription.cancelled`` webhook (mirroring how
    /subscribe defers the upgrade to ``subscription.active``). Returns 402
    ``billing.no_active_subscription`` when the workspace has no active subscription.
    """
    result = await billing_service.cancel(workspace_id=workspace_id)
    return CancelSubscriptionResponse(ok=result["ok"])
