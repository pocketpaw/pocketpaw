# Opening payments: runbook

How to turn on real money for Paw Sites and the credit wallet, what each switch
changes for people already on the product, how to check each step, and how to
back out. Env key names only; values live in the secret store.

## Contents

- What a purchase does once payments are open
- Keys and flags
- Decide before you flip
- Flip order
- Verify
- Roll back
- Known gaps

## What a purchase does once payments are open

1. Owner clicks a top-up on Settings, Billing. `POST /api/v1/billing/topup`
   (owner only) calls Dodo `payments.create` with a pay-what-you-want line on the
   credits product, `metadata.workspace_id`, and a return url through
   `/api/v1/billing/checkout/return/success`. The response is a Dodo checkout url.
2. Dodo posts `payment.succeeded` to `/api/v1/billing/webhooks/dodo`. The
   signature is checked against the webhook secret. If payments are open AND the
   environment is `live_mode`, the workspace gets `total_amount` credits (1 credit
   = 1 US cent), once per webhook id, and a `Payment` row is written.
3. Owner or admin buys a site plan by publishing with a tier (the site Billing
   tab's plan selector). The wallet is debited (`site` 700 credits, `staff` 1,900
   per month, ledger cause `site_plan`), the site gets `plan_tier`,
   `billing_rail=credits`, `subscription_status=active` and a renewal date, and
   it redeploys without the badge. A short wallet answers 402
   `credits.insufficient` and nothing moves.
4. Each month the renewal sweep debits the wallet again; a short wallet lapses
   the site to free.

Who can buy a site plan from the wallet: any workspace, free included. Every
workspace plan carries the `sites` feature (`guards/abac.py` `PLAN_FEATURES`).
A free workspace publishes free-tier sites with the badge and pays the full
price for a paid tier (`site` 700, `staff` 1,900 credits a month); it carries no
plan sites. Go, Pro and Pro Max pay only after using the sites their plan
carries (Go 1, Pro 3, Pro Max 10, all at `staff`, no charge).

Early-access grant credits cannot buy a paid tier. While a workspace is unpaid
early access (free plan, no applied `top_up` or `subscription_grant`), buying,
changing to or renewing `site`, `staff` or a partner rung answers 403
`early_access.not_available` before any debit, with no flag needed. A due
renewal on such a workspace lapses to the free floor; the site stays up. One
top-up lifts it. Go, Pro and Pro Max are never early access, so their wallets
pay as before, grant credits included.

`tests/cloud/billing/test_open_payments_e2e.py` runs steps 1 to 3 against the
real routers with only Dodo's HTTP mocked.

## Keys and flags

All read as `POCKETPAW_<NAME>` from the backend environment.

| Key | What it does |
|---|---|
| `DODO_PAYMENTS_API_KEY` | Dodo API key. Must belong to the same environment as `DODO_ENVIRONMENT`. |
| `DODO_ENVIRONMENT` | `test_mode` (default) or `live_mode`. Picks the Dodo host. Webhooks grant only in `live_mode`. |
| `DODO_WEBHOOK_SECRET` | Standard-Webhooks secret for the endpoint above. Per environment. |
| `DODO_CREDIT_PRODUCT_ID` | Pay-what-you-want USD credits product. |
| `DODO_CREDIT_PRODUCT_ID_INR` | Same, INR priced (partner INR top-ups). Optional. |
| `FX_INR_PER_USD` | INR to credits conversion fallback. |
| `DODO_PLAN_PRODUCTS` | JSON map plan key to recurring product id (`go`, `pro`, `pro_max`). Without it subscribe answers `billing.plan_product_unconfigured`. |
| `DODO_BILLING_COUNTRY` | Prefilled checkout country (default `US`). |
| `DODO_CHECKOUT_RETURN_BASE` | App origin to send buyers back to when the request had no Origin. |
| `PUBLIC_BASE_URL` | Backend origin. Builds the return hop url; must be the public https host. |
| `PAYMENTS_OPEN` | Master switch. Off: every checkout 403 `payments.closed`, webhooks grant nothing, client shows "Notify me". The platform settings route refuses writes; change it in the deploy env. |
| `CREDITS_ENFORCED` | Chat runs refused at 0 credits or at the monthly ceiling. Nothing else. The platform settings route refuses writes; change it in the deploy env. |
| `SITES_BILLING_ENFORCED` | Per-site paywall: custom domain gate and count cap, concierge, project download, badge removal toggle. |
| `BILLING_ENFORCED` | Everything `CREDITS_ENFORCED` and `SITES_BILLING_ENFORCED` do, plus seat, pocket, connector, upload, storage and call caps for every workspace. |
| `EARLY_ACCESS_GRANT_CREDITS` | One-time credits for new verified users (default 1,000). |

Treat every key here as a deploy env change followed by a redeploy, both ways.

## Decide before you flip

1. **Decided: early access keys on the ledger, not on `PAYMENTS_OPEN`.**
   `credits.guards.is_platform_funded_free` is true for a workspace on the free
   plan with no applied `top_up` or `subscription_grant`, with payments open or
   closed. Such a workspace keeps the early-access guards (free-model allowlist,
   free-run turn cap and token limit, daily early-access ceiling, one run at a
   time, the `free_usage_paused` kill switch) until it tops up or subscribes.
   `GET /api/v1/entitlements` reports it per workspace as `early_access`.
2. **The client still says "Notify me" when a paid workspace runs out of chat
   credits** (see Known gaps). Ship that client fix first or accept a dead end in
   chat for paying users.
3. **Decided: free carries `sites`.** A free workspace can buy the $7 `site`
   plan from its wallet without a subscription, once it has paid credits (see
   above: grant credits do not buy paid tiers).

## Flip order

Do these in order. Each step is safe to stop after.

1. **Dodo live setup (Dodo dashboard, no deploy).** Create the live USD credits
   product (pay what you want), the Go, Pro and Pro Max recurring products, and a
   webhook endpoint at `https://<backend>/api/v1/billing/webhooks/dodo` for
   `payment.*`, `subscription.*`, `refund.*`, `dispute.*`. Copy the endpoint's
   secret.
2. **Put live credentials in place, payments still closed.** Set
   `DODO_PAYMENTS_API_KEY`, `DODO_WEBHOOK_SECRET`, `DODO_CREDIT_PRODUCT_ID`,
   `DODO_PLAN_PRODUCTS`, `DODO_CHECKOUT_RETURN_BASE`, then
   `DODO_ENVIRONMENT=live_mode`. Redeploy. Nothing changes for users: checkout is
   still refused.
3. **Open payments.** Set `PAYMENTS_OPEN=true`, redeploy. Buy buttons appear.
   Early access does not end: unpaid free workspaces keep its guards until they
   pay (see Decide, 1).
4. **One real purchase.** Top up the smallest amount on your own workspace, then
   buy a `site` plan on a site past the plan's carried slots.
5. **Enforce the site paywall.** Set `SITES_BILLING_ENFORCED=true`. Leave
   `BILLING_ENFORCED` off unless you also want seat, pocket, connector, upload and
   storage caps for every workspace. `CREDITS_ENFORCED` is independent; keep it
   as it is today.

Flipping `PAYMENTS_OPEN` before step 2 opens checkouts against whatever Dodo
environment is configured. In `test_mode` people can pay with a public test card
and get nothing, and in a half-configured `live_mode` real money arrives that the
webhook cannot verify.

### What `SITES_BILLING_ENFORCED` changes for existing sites

Today (off) every site gets every per-site capability whatever its tier. When on:

- **Paid sites with an active plan (the 18 on `site` or `staff`, plus
  plan-carried sites):** no change. They keep custom domains, concierge (`staff`),
  project download and badge removal.
- **Free sites:** keep the custom domain the free floor grants, stop serving a
  concierge at once (the public paw-bar seams refuse it; the bar leaves the page
  on next publish), lose project download, and cannot switch the badge off. The
  badge itself is stamped on free sites whatever the flag says, so pages do not
  change. A workspace already over the domain cap keeps what it has but cannot
  add more.
- **Paid sites that lapsed** (`subscription_status` not active) are treated as
  free.
- **Partner workspaces** were already enforced and see no change.

The badge only changes on a republish (#1940). A site bought or upgraded through
the publish path redeploys at once; a downgrade does not.

## Verify

| After step | Check | Expect |
|---|---|
| 2 | `GET /api/v1/entitlements` | `payments_open: false` |
| 2 | `POST /api/v1/billing/topup` as owner | 403 `payments.closed` |
| 2 | Dodo dashboard, webhook endpoint, send test event | 200 from our endpoint (a test event grants nothing) |
| 3 | `GET /api/v1/entitlements` | `payments_open: true`; `early_access: true` on an unpaid free workspace |
| 3 | Settings, Billing | Plans and Billing tabs, "Add $N" buttons |
| 4 | Top-up | Dodo live checkout opens; after paying you land on `/settings/billing?checkout=success` |
| 4 | Settings, Billing, Usage tab | balance up by the amount; a `top_up` ledger row; `early_access: false` |
| 4 | Backend logs | no `while payments are closed` error line |
| 4 | Site Billing tab, apply `site` | site shows Site plan, badge gone after redeploy, `site_plan -700` in the ledger |
| 5 | A free site's Domains and concierge | paywall copy, not the feature |

A test-mode rehearsal cannot prove the grant: in `test_mode` the webhook records
the payment with `credits_granted=0` on purpose, so a public test card never mints
credits. Test mode proves checkout creation and signature checks only. The first
real grant is step 4.

## Roll back

- **Close payments:** `PAYMENTS_OPEN=false`, redeploy. Checkouts stop. Credits
  already granted stay. Early access does not change: it reads the ledger, so
  unpaid free workspaces stay under the guards and anyone who paid stays paid.
- **Payments in flight when you close:** Dodo still delivers them; they are
  recorded with `credits_granted=0` and logged at ERROR
  (`billing.webhook: payment.succeeded while payments are closed`). Find them by
  that log line or `Payment` rows with `credits_granted: 0` since the close time.
  Either refund in Dodo, or grant by hand through
  `POST /api/v1/platform/workspaces/{id}/credits/adjust`.
- **Wrong Dodo environment or keys:** set `PAYMENTS_OPEN=false` first, fix, then
  reopen.
- **Site paywall:** `SITES_BILLING_ENFORCED=false` restores every capability to
  every site on the next request (badge on next publish). No data changes.
- Reversals (refunds, lost disputes) and subscription cancels keep running while
  closed, because they only take value back.

## Known gaps

- Client, out of credits in chat: `early-access-gate.ts` and
  `EarlyAccessGatePanel.svelte` map `credits.insufficient` to "You've used your
  early access credits. Plans open soon." with a "Notify me" button and never read
  `paymentsOpen`.
- Client, billing errors: the API client does not read the `{error: {code}}`
  envelope, so `payments.closed` or `billing.gateway_unconfigured` show as bare
  status text.
- Client, short wallet on a site plan: a toast says "Top up in Settings, Billing"
  with no button.
- Dodo marks `payments.create` (the top-up call) deprecated in favour of checkout
  sessions. It works today; move top-ups to checkout sessions before Dodo removes
  it.
