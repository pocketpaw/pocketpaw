# ee/pocketpaw_ee/cloud/billing/providers/base.py — the payment-provider port.
#
# ``IPaymentsProvider`` is the ABC every gateway implements: a one-time checkout
# (top-ups, partner pay links; ``currency`` USD or INR paise, ``pin_currency`` for
# pay links, ``return_url`` for the post-payment redirect), a recurring
# subscription checkout, plan change, cancel, and one ``verify_and_parse_webhook``
# that checks the signature first and returns the normalized event for the
# delivery's ``type``. The billing service depends only on this ABC, so swapping
# or adding a gateway never touches the service.
#
# Every method speaks in the framework-free ``domain`` value objects, never a
# vendor SDK type. A bad signature is ``BadRequest`` (400).

from __future__ import annotations

from abc import ABC, abstractmethod

from pocketpaw_ee.cloud.billing.domain import (
    GatewayEvent,
    OneTimeCheckout,
    ReversalEvent,
    SubscriptionCheckout,
    SubscriptionEvent,
)


class IPaymentsProvider(ABC):
    """Port for a one-time-payment gateway (Dodo in v1; Razorpay later).

    Implementations adapt their SDK to the normalized ``domain`` shapes so the
    rest of the billing subsystem stays gateway-agnostic.
    """

    @abstractmethod
    async def create_one_time(
        self,
        *,
        amount_credits: int,
        workspace_id: str,
        customer_email: str | None,
        metadata: dict,
        currency: str = "USD",
        pin_currency: bool = False,
        return_url: str | None = None,
    ) -> OneTimeCheckout:
        """Create a one-time payment and return its hosted checkout.

        ``return_url`` is where the gateway sends the buyer after paying (None:
        the gateway's own success page).

        ``amount_credits`` is the charge in ``currency``'s lowest denomination:
        integer credits for USD (1 credit == $0.01 == 1 cent), paise for INR.
        The provider charges it in ``currency``, attaches ``metadata`` (which MUST
        carry ``workspace_id`` so the webhook can route the grant), and returns
        the hosted ``checkout_url`` plus the ``gateway_ref``.
        """
        raise NotImplementedError

    @abstractmethod
    def verify_and_parse_webhook(
        self,
        *,
        payload: bytes,
        headers: dict[str, str],
    ) -> GatewayEvent | SubscriptionEvent | ReversalEvent:
        """VERIFY the webhook signature, then parse it into a normalized event.

        The signature is checked FIRST, against the RAW ``payload`` bytes. On a
        bad / missing signature (or malformed headers / stale timestamp) the
        implementation RAISES ``BadRequest`` (→ 400, an untrusted request — not
        ``ValidationError`` / 422) — it never returns an unverified event. Only
        after verification passes is the body parsed and normalized. ``event_id``
        is the gateway's unique delivery id (the idempotency key the grant uses).

        Returns a ``GatewayEvent`` for a one-time payment delivery (``payment.*``),
        a ``SubscriptionEvent`` for a recurring-subscription delivery
        (``subscription.*``), or a ``ReversalEvent`` for money going back out
        (``refund.*`` / ``dispute.*``). The service routes on the returned type.

        A reversal needs its own shape rather than a ``GatewayEvent`` because a
        dispute carries no metadata: there is no ``workspace_id`` on the wire, so
        the payment it is against is the only route back to a wallet.
        """
        raise NotImplementedError

    # ------------------------------------------------------------------ #
    # Subscriptions (BC-7)
    # ------------------------------------------------------------------ #

    @abstractmethod
    async def create_subscription(
        self,
        *,
        plan_key: str,
        product_id: str,
        workspace_id: str,
        customer_email: str | None,
        metadata: dict,
        return_url: str | None = None,
        cancel_url: str | None = None,
    ) -> SubscriptionCheckout:
        """Create a RECURRING subscription checkout and return its hosted url.

        ``product_id`` is the gateway's recurring-product id for the tier
        (resolved by the service from config). The provider attaches ``metadata``
        — which MUST carry ``workspace_id`` AND ``plan_key`` so the renewal
        webhook can route the grant back to the right wallet at the right tier —
        and returns the hosted ``checkout_url`` plus a gateway reference in
        ``SubscriptionCheckout.subscription_id``.

        ``return_url`` / ``cancel_url`` are where the buyer is sent back AFTER pay
        / cancel — without them the buyer is stranded on the gateway. They are
        OPTIONAL: a flow with no return base (e.g. server-side publish) passes
        neither, and the provider omits them. When the gateway models the checkout
        as a SESSION (the subscription is created at payment, not at create time),
        ``SubscriptionCheckout.subscription_id`` carries the SESSION id; the real
        gateway subscription id then arrives on the subscription.active webhook.
        """
        raise NotImplementedError

    @abstractmethod
    async def cancel_subscription(self, subscription_id: str) -> None:
        """Cancel the gateway subscription identified by ``subscription_id``.

        Idempotent from the caller's view — cancelling an already-cancelled
        subscription should not raise a hard error. The entitlement revert
        (``Workspace.plan`` → free) is driven by the resulting cancellation
        webhook, NOT here, so this method only tells the gateway to stop billing.
        """
        raise NotImplementedError

    @abstractmethod
    async def change_plan(
        self,
        *,
        subscription_id: str,
        product_id: str,
        plan_key: str,
        addons: list[dict],
    ) -> None:
        """Move an EXISTING gateway subscription onto a different product, and set
        its COMPLETE add-on cart.

        ``addons`` IS NOT OPTIONAL AND IS NOT A DELTA. The gateway treats the
        add-on list as declarative: what you send becomes the whole cart, and
        sending nothing REMOVES every add-on the subscription holds. Dodo's own
        wording is "leaving this empty would remove any existing addons". So a
        caller that only means to move the plan must still pass the full cart it
        wants preserved, and ``[]`` must be written deliberately rather than
        reached by omission. It is a required keyword for exactly that reason — a
        default would make the destructive case the quiet one, and the destruction
        is invisible until the next invoice.

        Each entry is ``{"addon_id": str, "quantity": int}``.

        The alternative — cancel the old subscription and create a new one — is
        wrong in both directions for a term subscription: the buyer forfeits the
        remainder of a period they already paid for, and if the new checkout is
        abandoned after the old sub is cancelled they are left on nothing. This is
        the atomic move, with the gateway handling proration.

        ``subscription_id`` MUST be the authoritative gateway subscription id, not
        a checkout SESSION id — a session id names a checkout, not a subscription,
        and the gateway will reject it.

        Returns None; success is the absence of an exception. Callers persist the
        new tier THEMSELVES on return — the resulting ``plan_changed`` webhook is
        acked without action, so nothing else will record it.
        """
        raise NotImplementedError
