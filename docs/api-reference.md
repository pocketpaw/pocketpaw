<!--
docs/api-reference.md — Hand-maintained reference for cloud REST endpoints
that are not covered by the per-endpoint Mintlify pages under docs/api/.

Updated: 2026-10-07 (feat/sites-project-tools) — "Project sites": the twelve agent
  tools for `engine: "project"` (templates, recipes, generic file tools, run_site_build /
  get_site_build_log), their path rules, caps and plan gate.
Updated: 2026-10-07 (feat/sites-project-tools) — "Project files": list / read /
  write / patch / delete routes under `/sites/by-pocket/{pocket_id}/files`.
Updated: 2026-10-07 (perf/sites-fast-edits) — "Draft verification": edit tools
  return the static check only (`status: "pending"`, `static`, `build`, `job_id`)
  and the build + browser verdict arrives on the next tool result as
  `previous_verification`; only a static failure rolls a svelte edit back; an
  unreferenced `create=true` is `skipped`; html edits skip the browser layer;
  `preview_site` returns at most 3 tiles. Sandbox image setup:
  `docs/deployment/sites-verify-image.md`.
Updated: 2026-10-06 (fix/site-source-per-site-tier) — a site's source is
  visible (`sourceVisible` on the pocket) only when the SITE is on `site` or
  `staff` with an active subscription. The workspace plan no longer grants it;
  `site_source_visible` on `GET /entitlements` is now the operator override only
  (`null` = each site decides). Download and template-sharing notes updated.
Updated: 2026-10-03 (fix/paw-key-scopes) — "Workspace API key scopes": which
  route families each `paw_` key scope unlocks; everything else is a 403.
Updated: 2026-10-02 (feat/studio-templates) — "Studio templates" (publish a
  Studio generation as a template: POST / GET /studio-templates, PATCH / DELETE
  /studio-templates/{id}). Discover gains a second source, `studio_template`,
  and two public listing fields, `media_kind` and `media_url`.
Updated: 2026-10-02 (feat/partners-tiers, PH-15) — Paw Partners volume tiers and
  milestone rewards: GET /partners/me adds tier standing and benefits, offers and
  sales are priced at the tier discount, commissions use the tier rate, summary /
  earnings add reward credits and lifetime sites sold, new GET /partners/rewards.
Updated: 2026-10-02 (feat/partners-commissions, PH-13 re-check) — partial refunds
  that add up to the full amount lapse the site; a partial refund before the
  payment is processed no longer cancels the link; a pay link whose reservation
  went stale while the checkout was created is a 409 partners.link_in_progress.
Updated: 2026-10-02 (feat/partners-commissions, PH-13 review) — pay-link needs
  sites.buy_plan; one open link per site (409 partners.link_open /
  partners.link_in_progress); partial refunds take a pro-rata share of the
  commission; clawback survives a deleted site.
Updated: 2026-10-02 (feat/partners-commissions, PH-13) — Paw Partners: new
  POST /partners/pay-link (the partner's client pays a site's year through a
  one-time link; the partner earns a commission in credits). Offers carry the
  client's list price, sold sites carry billing_mode, summary and earnings carry
  commission credits.
Updated: 2026-10-02 (feat/partners-earnings, PH-11) — Paw Partners: POST /partners/sell
  takes an optional price_minor + currency (booked as a paid receipt on the site's
  client record) and returns invoice_id; new GET /partners/summary and
  GET /partners/earnings. Review fixes: a receipt only when the sale recorded a new
  debit, idempotent under a double submit, spend/sales semantics spelled out.
Updated: 2026-10-02 (feat/partners-cobrand, PH-5) — "Hide the PocketPaw badge":
  partner-sold sites carry the partner co-brand mark instead of the badge.
Updated: 2026-10-02 (feat/partners-whatsapp-leads, PH-6) — "Partner leads on
  WhatsApp" under Owner notifications: a lead on a partner-sold site goes to the
  opted-in shop owner on WhatsApp through the platform MSG91 account
  (POCKETPAW_MSG91_PLATFORM_*), capped at 30 a day per number; a client PATCH
  that changes the number clears the opt-in.
Updated: 2026-10-02 (feat/partners-sell, PH-2) — Paw Partners: GET /partners/offers,
  POST /partners/sell, GET /partners/sites (yearly partner plans paid from the
  partner's credit wallet).
Updated: 2026-10-02 (feat/partners-foundation, PH-1) — added "Paw Partners —
  profile and clients": GET /partners/me, client CRUD under /partners/clients,
  and the operator PUT/DELETE /platform/workspaces/{workspace_id}/partner. An active
  partner profile turns site billing on for that workspace.
Updated: 2026-10-02 (feat/discover-index, review) — Discover reindexes once at
  startup (and then every 30 minutes with the cloud scheduler on); the owner
  using their own listing doesn't raise `remix_count`.
Updated: 2026-10-02 (feat/discover-moderation) — "Platform — Discover
  Moderation": staff list (SUPPORT) and feature / unfeature / hide / unhide /
  reindex (OPERATOR) under /api/v1/platform/discover, each audited.
Updated: 2026-10-02 (feat/discover-index, hardening) — Discover reports are
  limited to 10 an hour per user (`429 discover.report_rate_limited`); a
  Discover hide also hides the source template (so re-publishing it doesn't
  bring it back) and keeps a hidden listing; staff unhide ignores that
  listing's earlier reporters; a 30-minute reindex refreshes `live_url`.
Updated: 2026-10-01 (feat/discover-index) — Site templates gain `kind`,
  `audiences` (accepted on save and PATCH) and `live_url` (the source site's
  deployed URL) on every response; public, unhidden templates are mirrored into
  the Discover index. Added "Discover — Public Index" (GET /discover,
  GET /discover/{id} public and rate-limited; POST /discover/{id}/use and
  /report signed in).
Updated: 2026-10-01 (CN-3, fix/canon-daily-caps) — the guest-cap note names the
shared daily counter (`metering.service.try_spend`) instead of the removed
`guest_budget.try_spend_turn`.

Updated: 2026-10-01 (feat/atlas-canonical) — added "Atlas — Surfaces, Verbs and
  Search" (GET /api/v1/atlas/{surfaces,verbs,search}), and `open_surface`'s
  route list now comes from atlas (`agent_openable` surfaces). Review pass: the
  atlas routes need an active user and resolve the caller's role.
Updated: 2026-10-01 (feat/rooms-read-tool) — added "Agent — Read Chat Rooms
  (`list_rooms` / `read_room`)": the read-only in-process MCP tools over the
  workspace's own chat rooms, their authz path, caps and scoping.
Updated: 2026-09-30 (feat/open-surface-tool) — added "Agent — Open an App Surface
  (`open_surface`)": the in-process MCP tool, the `open_surface` chat stream event
  it produces, and the checks between the two.
Updated: 2026-09-29 (feat/growth-prospect-actions) — Growth — Prospects: added
  POST /growth/prospects/{id}/research (one-prospect research run that fills
  gaps and stores a `research` profile + `researched_at` on the envelope) and
  POST /growth/prospects/{id}/draft (first-touch drafts from the tool-less
  growth-writer agent, per eligible channel, with `skipped` reasons).
Updated: 2026-09-28 (feat/concierge-knowledge-sources) — Paw Bar admin table: added
  the knowledge-source routes under /paw-bar/admin/site/{site_id}/knowledge/sources.
Updated: 2026-09-28 (feat/concierge-pinned-faqs) — Paw Bar admin table: added
  the pinned-FAQ routes under /paw-bar/admin/site/{site_id}/knowledge/faqs.
Updated: 2026-09-28 (feat/concierge-page-aware, CR-3) — POST /paw-bar/chat takes an
  optional `page: {url, title}` (validated server-side, read by v2 only), and the
  v2 `sources` frame is `{items: [{id, title, url}]}` (mirrored under `sources`),
  equal to the knowledge the model was given.
Updated: 2026-09-28 (feat/concierge-guided-fields, CR-4) — Paw Bar admin table:
  the settings GET/PATCH carry the owner's guided concierge fields, with their
  caps and PATCH rules, in a table under "Admin — the owner surface".
Updated: 2026-09-28 (feat/concierge-manual-create, CR-12) — Paw Bar admin table:
  added POST/DELETE /paw-bar/admin/site/{site_id}/concierge, the only way a
  concierge is created or removed; `concierge_exists` on the settings and overview
  responses; `embed_snippet` now depends on the concierge existing, not on a bound
  agent; widget create and the enable PATCH no longer provision an agent; the
  foreign-concierge rebind needs an `agent_id`.
Updated: 2026-09-27 (feat/sites-visual-research) — added the `preview_site` agent
  tool under "Draft verification": a full-page screenshot of the draft, returned
  to the agent as images so it can look at the page before calling it ready.
Updated: 2026-09-26 (fix/pawbar-frame-sandbox-header) — Paw Bar: the public frame
  and the owner preview frame send a CSP `sandbox` directive on every frame
  document, the dead shell included.
Updated: 2026-09-27 (feat/bulk-grants-conversations) — added "Batch reads for the
  chat sidebar": POST /uploads/grants, POST /paw-bar/admin/sites/conversations and
  POST /sessions/by-agents, the one-call forms of three per-item GETs.
Updated: 2026-09-26 (fix/pawbar-public-route-gates) — Paw Bar public table: the
  per-IP limit, the key rule on events/decision, the chat input bounds, the
  events rate bucket, the author-less visitor transcript and the one error code.
Updated: 2026-09-26 (feat/pawbar-admin-widget-spec-route) — Paw Bar admin table:
  added PATCH /paw-bar/admin/site/{site_id}/widget/spec, and noted `embed_snippet`
  on the settings GET/PATCH; the route pins spec.widget_id / spec.pocket_id.
Updated: 2026-09-23 (VS-4, feat/sites-rename) — added "Sites — Addresses and renaming":
`GET /sites/slug-available`, `PUT /sites/{site_id}/slug` and
`DELETE /sites/{site_id}/slug/pending`, plus `slug` / `slug_pending` on the site
response. Written around the thing a client cannot infer: a rename is a reservation
that goes live on the next publish, so the response keeps showing the old `slug`.

Updated: 2026-09-24 (PP-2, feat/sites-verify-pipeline) — added "Draft verification":
the `verification` verdict every site create/edit tool now returns, the `verify_site`
agent tool, and the counts-only `verification` field on
`GET /sites/by-pocket/{pocket_id}/status`. Rewrote the PP-1 note on
`edit_svelte_component`, which now verifies instead of building locally.

Updated: 2026-10-07 (fix/sites-open-dependencies) — `set_site_dependencies` follows
the "open everything" policy: any public npm package, version, range or dist-tag;
advisories and deprecation come back as `warnings`; no age, size, downloads, script
or count gate. react / svelte authors may write `package.json`, `vite.config.*`,
`svelte.config.js`, `bunfig.toml` and `.npmrc`.

Updated: 2026-09-24 (PP-1, feat/sites-author-dependencies) — added the
`set_site_dependencies` agent tool and the `dependencies` argument on the three
source-engine create tools, under "Sites — Agent Editing Tools".

Updated: 2026-09-23 (feat/sites-badge-switch, VS-3) — added "Sites — Hide the PocketPaw
badge": `PATCH /sites/{site_id}/branding` and `badge_hidden` on the site response. Written
around the two things a client cannot infer: the flag is a preference that only takes
effect on a site whose plan removes the badge, and on a live site the change lands at the
next publish rather than immediately.

Updated: 2026-09-21 (feat/site-project-download-endpoint) — added "Sites — Download the
project". Written around the three things a client cannot infer: the 402 covers two
different customers (a floor site and a lapsed paid one) whose remedies differ, a Ripple
site is a 400 rather than an empty archive, and the pre-check field is the PER-SITE
`project_download` and not the workspace's `site_source_visible` — a paid site in a free
workspace may download a project whose Code tab is hidden.

Updated: 2026-09-19 (SF-13) — added "Sites — the foreign-origin concierge": the
four endpoints that finally reach the bind. Written around the three things a
client cannot infer from the field names. The bind SPENDS MONEY and is
idempotent, so it needs `sites.buy_plan` on top of `fabric.write` and a repeat is
a 200 rather than a second $19 — and it carries no `created` flag, because the
route cannot honestly say which of two concurrent first binds charged. The two
verification refusals are different codes (never proved vs proved over 30 days
ago) and must stay that way, since they are different instructions to the owner.
And the grounding read is NOT here: `/paw-bar/admin/site/{site_id}/knowledge`
already serves it for any Site in the workspace, so this response carries the
`site_id` to call it with instead of a second copy of those fields.

Updated: 2026-09-11 (feat/otherhand-tools-toggle) — added the "Agent chat — the
`tools` switch" section for the new per-send request field. Written around the
two things a client cannot infer from a `bool | None`: the field is subtractive
only, so `true` is a no-op and cannot re-enable anything the server withdrew,
and it governs one send rather than being a setting that sticks.

Updated: 2026-09-11 (feat/byok-image-key) — added the "BYOK key management"
section. The whole `/byok` prefix was undocumented here: five routes, of which
two are new (`PUT` and `DELETE /byok/image-key`), plus the four `image_*`
columns `ByokStatus` now carries. Two things a reader cannot get from the field
names and both are entitlement changes rather than plumbing: the image key is
stored WITHOUT a validation round trip, so the first refused generation is where
a bad credential becomes visible, and a workspace with its own image key is
neither refused as a guest nor counted against the platform's daily cap. Also
stated that the ceiling it removes is a SPEND ceiling and not a rate one.

Updated: 2026-09-02 (SA-7) — finished the Visitor Analytics section with the two
things a reader could not get from the endpoint's own fields. First, what the
`analytics` grant actually buys: which tiers carry it, that it needs an active
subscription and not only a tier, and that UPGRADING DOES NOT BACKFILL — the
consequence customers hit, and one the `never_counted` row alone does not explain,
since it reads as a temporary state rather than as a permanent hole in the history.
Also recorded how a site counts and the one case that still cannot, which is
otherwise indistinguishable from a site nobody has republished. WRITTEN FOR THE STATE
AFTER #2049, which merges first: every engine counts, in one of two shapes chosen by
the BUILD rather than the engine name, and the row carries a device class. The
`devices: null` example this section used to show was retired for the same reason —
it is a real response, but only for a site that has not republished since, so leading
with it taught clients that the field is always null.
Second, `GET /sites/{site_id}/entitlements`, which was undocumented in this file
entirely — it is the pre-check that lets a panel disable itself before the call, and
the section says plainly that it does NOT supersede the analytics `status`, because
entitlement cannot tell "your plan excludes this" from "you have not republished".
The `retention_days` bullet stopped naming the number, which invited clients to copy
it; the field is the source of truth and the note now says so.

Updated: 2026-09-05 (feat/files-links) — new "Files — Links and Graph" section:
GET /files/{file_id}/links and GET /files/graph, the `link_names` field the
FileReady listener now writes for text notes, and the note that POST
/files/write and PUT /files/{id} now emit FileReady so editor notes are
indexed, tagged and linked like uploads.

Updated: 2026-08-18 (fix/sites-html-refine-names-the-edit-tool) — documented
`edit_html_file`, the html track's chat edit tool. It shipped in db083bfc without
reaching this file, so the section below still said html had no edit tool and was
"edited by uid splice via the leaf-edits route" — that route is the NATIVE
editor's path, not the agent's, and the two are different entry points. Recorded
with the same emphasis the react entry gets on the things a field list cannot
show: why the argument is `file_path` rather than `component_path` (html has no
component model, and its paths are root-relative), and why this tool does not
republish for a DIFFERENT reason than react's — html runs no build at all, so
there is no gate that could catch a bad edit before it went live.

Updated: 2026-09-11 (feat/sites-svelte-edit-create, SC-1) — added the
`edit_svelte_component` section, which had no section of its own even though the
table above has always listed it. That gap mirrored a gap in the tool: svelte was
the first edit lane to ship and the last to be able to CREATE a file, so "add an
about page" to a live svelte site was unanswerable and the agent's remaining move
was a second `create_svelte_site` (a second pocket at a second url). The section
documents the new `create` arg and the two things about this track that do not
transfer from the react docs a reader would otherwise reach for: a page here is TWO
files, and an unlinked route still exists (SvelteKit prerenders it) where an
unimported react component does not.

Updated: 2026-08-11 (feat/sites-react-edit-lane, RX-4) — documented the build-lane
fields now on the `publish` tool response and the new read-only
`get_site_build_status` tool, in the same MCP section. Both are recorded here
because the *reason* they exist is not visible from their field lists: `url` and
`deployed` are individually insufficient to answer "is this site live", and on
react they actively mislead (a first publish returns `url: ""`, a re-publish
returns the previous deploy's url). Anyone reading only the field names would
reasonably use `url` directly, which is the defect.

Updated: 2026-08-11 (feat/sites-react-edit-lane, RX-3) — added the "Sites —
Agent Editing Tools (in-process MCP)" section documenting `edit_react_component`
and the per-engine split that decides which editing tool a site gets. This is
the first MCP tool documented in this file, which is otherwise REST-only, and it
belongs here for a specific reason: the react edit lane has no REST route at all
(it is chat-only), so a reader who checks the reference for "how do I change a
react site" would otherwise find the svelte native-editing endpoints above and
reasonably conclude nothing exists. The section also records WHY this tool does
not publish, because the missing republish looks like an omission next to
`edit_svelte_component` and is not one.

Created: 2026-05-21 (RFC 04 alpha) — documents the per-pocket backend
binding + read-only source-run endpoints. The rest of the cloud pockets
API is described in the auto-generated wiki article
`ee/docs/wiki/pockets-router-*.md`.

Updated: 2026-05-21 (PR #1177 security pass) — documented the new
DELETE /pockets/{id}/backend endpoint and the edit-access requirement on
GET /pockets/{id}/backend.

Updated: 2026-05-22 (RFC 05 M2a) — documented the write-action endpoints
(POST /pockets/{id}/actions/run, PUT /pockets/{id}/backend/write-policy)
and the per-pocket write allowlist now carried on the backend summary.

Updated: 2026-05-22 (feat/api-skills, Increment 2b) — documented
POST /skills/api-doc, the per-backend API-skill install endpoint that
turns a pocket backend's OpenAPI document into a loadable SKILL.md so
the authoring agent stops hallucinating endpoints.

Updated: 2026-05-22 (feat/catalog-allowlist, Increment 5) — documented
the catalog-as-allowlist ingest gate, the two escape-hatch widgets
(`model-viewer` + `embed`), and the `embed` URL/host policy.

Updated: 2026-06-11 (gap-3 outcome VALUE metering) — documented the
Outcome Metering section: the binding-level `outcome` / `outcome_value` /
`outcome_unit` declaration, the existing `GET /outcomes` count surface,
and the new `GET /outcomes/meter` aggregation surface that sums billable
value by unit per workspace over a since/until window. Invoicing /
payment / pricing-rules / clawback remain deferred.

Updated: 2026-06-15 (feat/invoke-tool-v1) — documented the now-live
POST /pockets/{id}/tools/run (was a fail-closed stub) and the new
owner-only PUT /pockets/{id}/backend/tool-policy. The backend summary now
carries `allowed_tools` (the per-pocket tool allowlist) alongside
`allowed_writes`.
Updated: 2026-06-15 (feat/invoke-tool-v1, v2) — the WRITE path is now live.
A connector READ tool still fires immediately; a WRITE tool is no longer
refused with `code: blocked` — it is PROPOSED for human approval through the
Instinct gate and returns `code: instinct_pending` with a `proposed_action_id`
(the write fires only when a human approves it in The Tray).

Updated: 2026-06-20 (feat/workspace-jobs, pp#1459) — documented the
workspace jobs primitive: the `kind: "job"` variant of
POST /pockets/{id}/actions/run that enqueues a server-side async job
instead of firing an HTTP write, and the new
GET /workspaces/{ws}/jobs/{job_id} status poll. Jobs run on the shared ARQ
worker under the synthetic `system:workspace_job` identity and merge their
results back into the pocket's `state` over the live update bridge.

Updated: 2026-06-26 (ART-1) — documented the Files — Versioned Writes
section: POST /files/write, PUT /files/{id}, and the two version-history
reads (GET /files/{id}/versions[/{vid}]). The write path archives each
prior blob as a FileVersionDoc and bumps a per-file content_version counter;
every read is workspace-scoped.
Updated: 2026-06-26 (ART-4) — documented the Agent Artifact Delivery
(deliver_artifact) in-process MCP tool: routes a built file/dir through the
workspace upload pipeline (file as-is, dir zipped) and returns a presigned
download URL; jail-scoped path safety; POCKETPAW_DELIVER_MAX_MB cap.
Updated: 2026-07-02 (NE-4b / NE-5b) — documented the Sites — Native Editing
section: POST /sites/by-pocket/{id}/leaf-edits (splice editor edits into the
svelte source via the apply-leaf-edit CLI and persist as a Branch draft, no
rebuild — dynamic-source split + input-keyspace confinement) and GET
/sites/by-pocket/{id}/native-artifact (serve the armed build's body_html + css
for shadow render — per-GET arm-build cost, path-traversal-guarded CSS reader).

Updated: 2026-09-02 (SA-4) — documented the Sites — Visitor Analytics section:
GET /sites/{site_id}/analytics, the read half of the pageview counter SA-1/SA-2
deploy. The response leads with a status because three different customer
situations otherwise render as the same panel of zeros (not on a plan that buys
analytics, on one but not republished since, and genuinely no traffic), and a
FAILED read is an error response rather than a fourth status so an outage cannot
arrive looking like a quiet week. Every metric is null unless the status is ok.
Updated: 2026-08-24 (SP-2) — GET /sites/by-pocket/{id}/native-artifact has two
response shapes now. A cold miss no longer builds in the API container (there is
no bun there, so it 5xx'd as sites.generator_failed on every cold preview); it
queues the armed build in an ephemeral Daytona sandbox and returns
build_status / build_reason / build_job_id with body_html and css empty. A cache
hit is unchanged and still costs nothing. An enqueue that fails is a 503
(sites.preview_build_unavailable), never a job id for a job nobody will run.

Updated: 2026-07-27 (feat/growth-g1) — documented the Growth — Prospects
section: workspace-scoped prospect store under /growth/prospects (create /
get / list with tier|status|source filters / update), domain-deduped per
workspace, cross-tenant ids 404. First slice of the /growth outbound engine.

Updated: 2026-07-27 (feat/growth-g2) — added POST /growth/prospects/bulk to
the Growth — Prospects section: batch ingestion (max 500 rows) via the
upsert-by-domain seam, per-row errors, idempotent re-runs.

Updated: 2026-07-27 (feat/growth-g3) — added the Growth — Drafts section:
per-channel outreach drafts on a prospect (POST /growth/prospects/{id}/drafts,
GET /growth/drafts with prospect|channel|status filters, POST
/growth/drafts/{id}/status) with the enforced lifecycle
draft→proposed→approved→sent, sent→replied, non-terminal→rejected; illegal
moves 422 draft.illegal_transition.

Updated: 2026-07-27 (feat/growth-g5) — documented email dispatch: the
growth.dispatch job's email branch now sends through the per-workspace
Mailtrap connector, re-checks that the draft is still approved before any
provider call, writes a MessageLog audit row per attempt, and flips the draft
to sent through the existing gate seam. Also documented the retryable failure
path (failed row, draft stays approved, nothing raises) and the required
GROWTH_SENDING_DOMAIN config plus why outreach never rides the apex.

Updated: 2026-07-27 (feat/growth-g6) — documented the Growth — WhatsApp
dispatch section: the growth.dispatch job's channel="whatsapp" branch sends via
MSG91 behind a HARD prospect.opted_in guard (not opted in ⇒ no provider call at
all, typed error, blocked send-log row, draft left approved), the guard order,
the per-attempt WhatsAppSendLog compliance record, connector-state credential
resolution (no env fallback for the authkey), the fail-closed inbound webhook
POST /growth/webhooks/msg91, and the GROWTH_WHATSAPP_MAX_PER_HOUR /
GROWTH_MSG91_WEBHOOK_SECRET environment variables.

Updated: 2026-07-27 (feat/growth-g4) — documented the Instinct send gate:
POST /growth/drafts/{id}/propose files a gated _growth_send proposal and
flips the draft to proposed; the status route now refuses the gate-owned
approved/sent targets with 403 draft.gate_required. Approve (single or bulk)
flips the draft to approved and enqueues growth.dispatch on the growth arq
queue; reject flips it to rejected. Nothing sends without an approval.
Security review follow-up: documented per-route growth RBAC
(growth.read / growth.write MEMBER, growth.manage ADMIN on the propose verb)
and the fact that a _growth_send blob can only be minted by this route —
the generic POST /instinct/actions refuses reserved gated parameter keys.

Updated: 2026-07-28 (feat/growth-mcp) — added the Growth — the agent surface
section: the nine pocketpaw_growth in-process MCP tools the chat agent on the
/growth rail drives, the table of how that surface is narrower than the HTTP
one, and why the agent's reach ends at proposed (no send tool, no status
argument, no route to gate_transition). Also added PATCH /growth/drafts/{id}
— edit a draft's copy while it is still `draft`; anything past that is
403 draft.not_editable, because from proposed on the stored body is what the
Tray shows and what the worker sends.

Updated: 2026-07-28 (feat/growth-api-scale) — the prospect list grew a scale
surface. BREAKING: GET /growth/prospects now returns
{items, next_cursor, total} instead of a bare array. Added q search across
name/company/domain/research_brief, four sort modes (tier ordering is the
declared rank a-b-c-unqualified, not lexicographic), keyset cursor
pagination, GET /growth/prospects/facets (per-tier/status/source counts,
each block excluding its own filter), and POST /growth/drafts/propose-batch
(<=100 ids, each proposed through the existing Instinct gate, per-draft
error entries, growth.manage).

Updated: 2026-07-28 (feat/growth-projects) — a prospect can now be just a
domain: name and company are optional on create and on a bulk row, defaulting
to "" (not yet known), and nothing renders an empty value as "unknown".
domain stays required and still normalises. Added project_id — the client
container from cloud/projects — on create, on PATCH (three-valued: omit to
leave alone, an id to reassign, "" to clear) and as an optional filter on the
list, the facets and the search; a foreign project is 404 project.not_found.
The email dispatcher resolves a per-project sender identity (from-name /
from-address / reply-to, per-field fallback to the workspace default) via the
MAILTRAP_PROJECT_SENDERS and MAILTRAP_REPLY_TO connector keys, and the daily
follow-up sweep works one client's threads at a time so their nudges go out
under that identity.

Updated: 2026-07-27 (feat/growth-g8) — added the Growth — LinkedIn Queue
section: GET /growth/linkedin/queue (proposed/approved linkedin drafts joined
with prospect context, ?format=md for a paste-ready markdown export) and
POST /growth/linkedin/{draft_id}/mark-sent (record a manual send via the G-3
machine). Deliberately manual — no LinkedIn API. Integration note: mark-sent
rides the gate seam (sent is gate-owned since G-4) and takes growth.manage.

Updated: 2026-07-27 (feat/growth-g7) — added the Growth — Follow-ups section:
the daily `growth.followup_sweep` arq cron on the `growth` queue turns a send
that went quiet into a `variant: "follow_up"` draft filed back through the
same `_growth_send` gate (proposed, never approved or sent), capped at
GROWTH_FOLLOWUP_MAX per prospect+channel after which the prospect is retired
to `dead`. Documented both env knobs (GROWTH_FOLLOWUP_DELAY_DAYS,
GROWTH_FOLLOWUP_MAX).

Updated: 2026-07-11 (feat/real-pipeline-s1) — documented the Fabric — Transform
Mappings section: GET/POST/DELETE /fabric/ingest/mappings (author the
workspace's source→Fabric mappings, now with a "connector" source_kind that
dispatches through the OSS FABRIC_INGESTORS registry — gcalendar first) and
POST /fabric/ingest/run (run one mapping immediately; misconfiguration reports
status="error" in the body, never a 5xx).

Updated: 2026-08-01 (AM-6 desktop) — documented POST /auth/social/link/complete
and the desktop link handoff. Worth knowing before touching it: a Tauri webview
carries no cookie for our origin, so the callback cannot authenticate the
acting user and does NOT attach on flow=desktop. It parks the identity behind
a one-time code and the app redeems it under its bearer, where the account can
actually be proved. Also records the /oauth-callback contract that separates a
desktop LINK (link=) from a desktop SIGN-IN (xc=).

Updated: 2026-08-01 (AM-2..AM-6, feat/auth-social-providers) — documented the
Social Sign-In & Connected Accounts section: the four sign-in endpoints
(providers / login / callback / exchange) and the three connected-accounts ones
(GET identities, POST {provider}/link, DELETE identities/{provider}), the nine
refusal codes the frontend maps to copy, and the security model — why a
provider-VERIFIED email is the only join key on sign-in, and why the link path
deliberately does not use email as a join key at all. Also records two things
that are easy to get wrong and cost real time here: cloud routes authenticate
at the route level, because the global AuthMiddleware does not gate /api/v1/,
so a new cloud route needs its own guard; and localhost_auth_bypass defaults to
TRUE, so verifying an auth change with curl from your own machine cannot tell
you whether the guard is there.

Updated: 2026-07-22 (SHIP-4, feat/ship-4-agent-surface) — the two DELETE routes
now file REAL Instinct proposals (kind `_ship_action`), executed on approval by
``ship.executor`` with an execute-time `ship.manage` re-check; documented the
`pocketpaw_ship` MCP agent surface and how it is narrower than the HTTP one (a
prod deploy proposes rather than deploys).

Updated: 2026-07-22 (SHIP-3, feat/ship-3-cloud-entity) — documented the
Ship — Managed Deploys section: the workspace-scoped /ship surface for
provisioning a box, registering and deploying an app, routing a domain,
creating a linked database, and reading logs + box health. The two DELETE
routes PARK a teardown for human approval and never destroy anything.
Updated: 2026-08-04 (feat/knowledge-wiki-api) — documented the Knowledge —
Living Wiki API section: the enriched GET /knowledge/articles rows, the new
GET /knowledge/articles/{id}, GET /knowledge/stats, GET /knowledge/uploads,
and the two reingest routes (POST /knowledge/reingest,
POST /knowledge/reingest-upload) that re-run content through the hardened
KnowledgeService ingest funnel. Design doc:
docs/design/drafts/2026-08-04-knowledge-wiki-redesign.md (workspace repo).
-->

# Cloud REST API Reference

This file documents cloud (`pocketpaw-ee`) REST endpoints that do not yet
have a dedicated page under `docs/api/`. All cloud endpoints require a
valid enterprise license and an authenticated workspace context.

That second requirement is enforced **per route, not by the global
middleware**, which does not gate `/api/v1/`. If you are adding or reviewing a
cloud route, read "Cloud routes authenticate at the route level" in the Social
Sign-In section below — the route's own guard is what carries it.

## Pockets — Backend Binding & Live Data Sources

RFC 04 alpha. A pocket can be bound to **one** external backend (base URL +
auth credential). Its `rippleSpec.sources` declares read-only `GET`
bindings; a server-side executor runs them and returns the JSON results.

The credential is stored in a **separate, encrypted collection**
(`pocket_backend_credentials`) — never inside the `Pocket` document and
never inside `rippleSpec`, so the spec stays shareable and secret-free.

### `PUT /pockets/{pocket_id}/backend`

Bind a pocket to one backend. Requires pocket **edit** access.

Request body:

| Field | Type | Notes |
|-------|------|-------|
| `base_url` | string | Required. Must be `https://` and point to an external host (no loopback / RFC1918 / link-local). |
| `auth_type` | string | One of `bearer`, `api_key`, `basic`, `none`. |
| `auth_token` | string | The secret. Encrypted at rest; never returned. Required unless `auth_type` is `none`. |
| `auth_header` | string \| null | Custom header name for `api_key` auth. Defaults to `X-Api-Key`. |

Response `200`:

```json
{
  "base_url": "https://api.example.com",
  "auth_type": "bearer",
  "configured": true,
  "allowed_writes": [],
  "allowed_tools": []
}
```

The token is never echoed back. A non-https or internal `base_url` yields
a `400`. `allowed_writes` is the per-pocket write allowlist (RFC 05 M2a) —
empty by default, so no write action can fire until an owner sets a policy
via `PUT /pockets/{id}/backend/write-policy`. `allowed_tools` is the
per-pocket tool allowlist (feat/invoke-tool-v1) — also empty by default, so
no `invoke_tool` can fire until an owner sets a policy via
`PUT /pockets/{id}/backend/tool-policy`.

For `basic` auth, send `auth_token` as the raw `user:pass` credential —
the server base64-encodes it into the `Authorization: Basic` header. Do
not pre-encode it yourself.

### `GET /pockets/{pocket_id}/backend`

Read the pocket's backend binding summary. Requires pocket **edit** access
(owner or editor) — backend config metadata is owner/editor-facing,
consistent with the `PUT` route. Viewers receive a `403`.

Response `200`:

```json
{
  "base_url": "https://api.example.com",
  "auth_type": "bearer",
  "configured": true,
  "allowed_writes": [{ "method": "POST", "path_pattern": "/leases/*/renew" }],
  "allowed_tools": [{ "tool": "connector:github:list_issues" }]
}
```

Returns `404` when the pocket has no backend configured. The token is
never included in the response. `allowed_writes` carries the current
write allowlist (RFC 05 M2a); `allowed_tools` carries the current tool
allowlist (feat/invoke-tool-v1).

### `DELETE /pockets/{pocket_id}/backend`

Revoke the pocket's backend binding — deletes the stored (encrypted)
credential. Requires pocket **owner** access.

Returns `204 No Content`. Idempotent: deleting when no backend is
configured still returns `204`. The removal is written to the audit log.

### `POST /pockets/{pocket_id}/sources/run`

Run the pocket's read-only `rippleSpec.sources` (GET bindings) against its
configured backend. Read access mirrors `GET /pockets/{pocket_id}` —
deliberately **not** gated on edit access. Any pocket reader may run the
already-authored sources: a viewer of a shared live pocket triggering the
`pocket_open` refresh is the core shared-dashboard UX. A viewer cannot
change the backend or the source paths (both are edit-only), so the SSRF
hardening plus the immutable, edit-authored source list bound the risk.

Request body (all fields optional):

| Field | Type | Notes |
|-------|------|-------|
| `trigger` | `pocket_open` \| `manual` \| null | Run only sources whose `refresh` list contains this trigger. |
| `source` | string \| null | Run a single named source regardless of refresh policy. |

When both are omitted, every source in the spec runs.

Response `200`:

```json
{
  "ran": [
    { "source": "prs", "bind": "prs", "value": [ { "id": 1, "title": "PR one" } ] }
  ],
  "errors": [
    { "source": "issues", "error": "backend returned status 503", "code": "http_error" }
  ]
}
```

`bind` is the dotted state path the value should be written to, with a
leading `state.` stripped. The hydrated state is delivered **in this
response body** — there is no `pocket_mutation` SSE emit, because the run
endpoint is a standalone REST call outside any SSE-stream context. The
caller applies the results to the pocket's ripple state.

Returns `400` when the pocket has no backend configured.

**Security.** This endpoint is an SSRF boundary. The executor re-validates
the base URL, rejects absolute-URL paths / `..` traversal / cross-host
joins, runs a DNS check against internal IPs, disables redirects, applies
tight timeouts, caps response bodies at 512 KB, sanitizes error messages,
and rate-limits to 10 runs per `(pocket, user)` pair per minute. Every run
is written to the audit log (actor, pocket, status, query-stripped base
URL) — the credential token is never logged.

## Pockets — Write Actions

RFC 05 M2a. A pocket's `rippleSpec.actions` declares **write** bindings
(`POST` / `PUT` / `PATCH` / `DELETE`) — the write half of the data layer.
A write has blast radius a read does not, so two controls sit on top of the
SSRF guards the read executor already enforces:

- **The per-pocket write allowlist** (`allowed_writes` on the backend
  config). A write whose `(method, path)` does not match an allowlist entry
  is rejected server-side before any call leaves PocketPaw. The allowlist
  lives **outside** `rippleSpec`, in the same human-configured store as the
  credential — the agent authors bindings, a human authorizes the *class*
  of writes. The allowlist is **empty by default**: fail-closed, no write
  fires until an owner sets a policy.
- **Instinct-reject (fail-closed).** An action whose declaration carries a
  truthy `requires_instinct` is rejected with `code: instinct_required` and
  makes no call — M2a has no Instinct approval surface, so it refuses
  rather than silently honor-then-ignore the flag. M2b wires the approval
  routing.

### `PUT /pockets/{pocket_id}/backend/write-policy`

Set the pocket's write allowlist. Requires pocket **owner** access.

Request body:

| Field | Type | Notes |
|-------|------|-------|
| `allowed_writes` | array | List of `{method, path_pattern}` rules. Replaces the whole list. An empty list is valid — it revokes every write. |

Each rule: `method` is one of `POST` / `PUT` / `PATCH` / `DELETE`;
`path_pattern` is a glob (`/leases/*/renew` allows `POST /leases/42/renew`).
Omitting a verb means no action with that verb can ever fire.

Response `200`: the backend summary, including the updated `allowed_writes`.

Returns `400` when the pocket has no backend configured — a write policy
with no backend to apply it to is meaningless. The change is audit-logged.

### `POST /pockets/{pocket_id}/actions/run`

Run one declared `rippleSpec.actions` write action against the pocket's
configured backend. Access is **owner or explicit `shared_with` only** —
deliberately narrower than the source-run route: a write has blast radius,
so a workspace-visible pocket does **not** grant run access.

Request body:

| Field | Type | Notes |
|-------|------|-------|
| `action` | string | Required. The action's name (its key in `rippleSpec.actions`). |
| `path` | string | Required. The resolved path — Ripple's `{...}` expression resolver runs client-side at click time. |
| `params` | object | Optional. The resolved request body. |
| `idempotency_key` | string \| null | Optional. When omitted the server generates one so a write retried after a timeout cannot double-submit. |

The HTTP `method` is **read server-side** from the persisted action entry —
the client never picks the verb. The write fires only if the owner
allow-listed the `(method, path)`.

Response `200` (success):

```json
{
  "ok": true,
  "action": "mark_renewed",
  "status": 201,
  "response": { "id": 42, "status": "renewed" },
  "on_success": [{ "action": "run_source", "source": "leases" }],
  "on_error": []
}
```

Response `200` (rejected): `ok` is `false`, with an `error` message and a
`code`. Codes: `action_not_found`, `bad_binding`, `instinct_required`,
`rate_limited`, `bad_base_url`, `bad_path`, `bad_host`, `not_allowed`,
`redirect`, `http_error`, `too_large`, `timeout`, `request_failed`,
`error`. The result is delivered **in this response body** — there is no
`pocket_mutation` SSE emit; the client applies the `on_success` /
`on_error` reconcile handlers.

Returns `400` when the pocket has no backend configured; `403` when the
caller is neither the owner nor in `shared_with`.

**Security.** The write executor inherits every SSRF / timeout / size /
redirect guard from the shared `_http_guard` module (the same code the
read executor uses), then layers the write allowlist check, the
fail-closed instinct-reject, an `Idempotency-Key` header on every call,
and a write-specific rate limit — 20 writes per `(pocket, user)` per
minute, a **separate** counter from the read budget. Every run (including
every rejection) is written to the audit log; the credential token is
never logged.

## Pockets — Tool Invocations (`invoke_tool`)

feat/invoke-tool-v1. `invoke_tool` is the click-driven tool verb for pocket
FLOW-BUTTONs. A button fires `{action: "invoke_tool", tool, args}`; Ripple
resolves the `args` client-side and the host POSTs to the route below. Like
write actions, it carries a per-pocket allowlist that lives **outside**
`rippleSpec` — a human authorizes which tools a pocket may run, so a
compromised or hallucinated spec cannot grant itself a tool.

A grant's `tool` is one of:

- a connector action, `connector:<name>:<action>` (e.g.
  `connector:github:list_issues`), or
- a built-in tool name (e.g. `web_fetch`) — reserved; the built-in registry
  dispatch is a v1.x follow-up, so a built-in grant currently returns
  `code: unknown_tool`.

**Read/write split.** A connector grant is dispatched through the shared
connector executor (`connectors.service.execute`). A **read** action
(`trust=auto`) fires immediately and returns its data. A **write** action
(`trust=confirm`/`restricted`) **never** runs inline — it is **proposed for
human approval** through the Instinct gate. The route files a pending Instinct
Action (via `propose_external_action`) and returns `code: instinct_pending`
with a `proposed_action_id`; the connector write fires only when a human
approves the Action in The Tray, at which point the instinct router runs the
existing execute-on-approve path (`execute_approved_external_action` →
`connectors.service.execute`, re-validated for workspace + params + idempotency).
The client's `on_success` handler branches on `code == "instinct_pending"` to
show a "sent for approval" state and can watch the `proposed_action_id`.

### `PUT /pockets/{pocket_id}/backend/tool-policy`

Set the pocket's tool allowlist. Requires pocket **owner** access.

Request body:

| Field | Type | Notes |
|-------|------|-------|
| `allowed_tools` | array | List of `{tool}` grants. Replaces the whole list. An empty list is valid — it revokes every tool (fail-closed). |

Each grant: `tool` is a built-in tool name or a connector action
`connector:<name>:<action>` (`min_length=1`). Omitting a tool means that
tool can never fire.

Response `200`: the backend summary, including the updated `allowed_tools`.

Returns `400` when the pocket has no backend configured — a tool policy with
no backend to apply it to is meaningless. The change is audit-logged
(`pocket.backend.tool_policy`).

### `POST /pockets/{pocket_id}/tools/run`

Invoke a named tool with the resolved args. Access is **owner or explicit
`shared_with` only** — a tool invocation has the same blast radius as a write
binding, so a workspace-visible pocket does **not** grant run access.

Request body:

| Field | Type | Notes |
|-------|------|-------|
| `tool` | string | Required (`min_length=1`). The tool name — a built-in name or `connector:<name>:<action>`. |
| `args` | object | Optional. The resolved tool arguments (Ripple's `{...}` resolver runs client-side at click time). |

The allowlist is read server-side off the backend-credential row, never from
the spec. A pocket with no backend, no grants, or a tool not on the list
returns `code: not_allowed` — fail-closed.

Response `200` (connector read fired):

```json
{
  "ok": true,
  "tool": "connector:github:list_issues",
  "status": 200,
  "response": [{ "number": 1, "title": "first issue" }],
  "on_success": [],
  "on_error": []
}
```

Response `202` (write proposed for approval):

```json
{
  "ok": true,
  "tool": "connector:github:create_issue",
  "status": 202,
  "code": "instinct_pending",
  "proposed_action_id": "act-7f3c…",
  "response": {
    "action_id": "act-7f3c…",
    "proposed_action_id": "act-7f3c…",
    "status": "pending_approval",
    "connector": "github",
    "action": "create_issue"
  }
}
```

The write does **not** run at this point. The pending Action appears in The
Tray; on approve, the instinct router fires the connector write through the
existing execute-on-approve path. On reject, the write never runs.

Other rejection codes (`ok: false`): `not_allowed` (tool not on the
allowlist / no backend), `not_reachable` (connector not bound to this
pocket), `unknown_tool` (the connector has no such action, or a built-in
grant has no registry implementation yet), `bad_grant` (malformed
`connector:` grant), `propose_failed` (the write could not be filed for
approval — e.g. the Instinct store was unavailable; the write is **not** run
inline as a fallback), plus any connector-side `CloudError` code. The result
is delivered **in this response body** — there is no `pocket_mutation` SSE
emit; the client applies the `on_success` / `on_error` reconcile handlers.

Returns `403` when the caller is neither the owner nor in `shared_with`;
`404` when the pocket is not in the caller's scope.

**Security.** A connector grant re-checks the pocket/workspace bind
(`is_connector_bound_to_pocket`, the tenant boundary) and the action's trust
level before any call leaves PocketPaw; the connector path's outbound URL is
bounded by the connector definition, not by a spec-supplied URL. A
URL-taking built-in tool, when that path lands, must route through the same
`_http_guard` SSRF boundary the read/write executors use.

## Pockets — Jobs

pp#1459. A read (a source) fetches data into the canvas and a write (an
action) sends one HTTP call. A **job** is the third kind: a named,
server-side async unit of work that runs for minutes, computes a result,
and merges it back into the pocket's `state` so an open canvas updates
live. Because a job runs on the shared ARQ worker rather than in the
request, it survives the user closing the browser, and it emits its update
over the same cross-process bridge the resumable chat runs use.

A job is declared as an action with `kind: "job"` in `rippleSpec.actions`:

```json
{
  "actions": {
    "score_applications": {
      "kind": "job",
      "job": "score_applications",
      "params": { "batch_size": 20, "connector": "snctm-api" },
      "label": "Score Next Batch",
      "requires_instinct": false
    }
  }
}
```

The `job` value is the name of a callable registered in the workspace job
registry. An action with no `kind` keeps the existing write-action
behavior, so jobs are additive.

### Trigger: `POST /pockets/{pocket_id}/actions/run` with `kind: "job"`

The same endpoint and the same owner-or-`shared_with` access as a write
action. When the named action's `kind` is `"job"`, the route enqueues the
job instead of making an HTTP call.

Behavior:

- An unknown job name returns `400 job.unknown`.
- The server reads the params from the **persisted action declaration**, not
  from the request. A non-empty client `params` is rejected with
  `400 job.params_not_accepted` so a click can never widen a job's scope.
- A param key that looks credential-bearing (it contains `token`, `api_key`,
  `secret`, and the like, at any nesting depth) is rejected with
  `400 job.params_forbidden`. Jobs read workspace credentials server-side and
  never accept tokens through params.
- `requires_instinct: true` is rejected with
  `400 job.instinct_not_yet_supported`. The Instinct approval path for jobs
  lands in a later version; until then a job that asks to be gated refuses
  rather than run ungated.

Response `200` (enqueued):

```json
{ "ok": true, "code": "job_enqueued", "job_id": "665a1f2e9c3b4a0012ab34cd" }
```

The client polls the status endpoint below. The result arrives on the canvas
as a live `state` update when the job finishes; it is not in this response
body.

### `GET /api/v1/workspaces/{workspace_id}/jobs/{job_id}`

Poll a job's status. Requires workspace membership. The job document is
re-fetched by id and its workspace is re-checked, so a job id from another
workspace returns `404` rather than leaking its existence.

Response `200`:

| Field | Type | Notes |
|-------|------|-------|
| `job_id` | string | The job document id. |
| `status` | string | `queued`, `running`, `done`, or `failed`. |
| `error` | string \| null | The failure message when `status` is `failed`. |
| `created_at` / `started_at` / `ended_at` | string \| null | Lifecycle timestamps. |

The computed result is not returned here. On success the worker has already
merged it into the pocket's `state`; on failure it writes a
`{action}_status: "failed"` marker into `state` so the triggering button
stops spinning without a poll.

**Security.** Every job runs under the hardcoded synthetic identity
`system:workspace_job`, never the triggering user, and that identity is not
addressable from any request. A job result may write **only** `state`; a
result that touches `ui`, `actions`, `sources`, or `shape` is rejected and
the job is marked failed, so a job can never rewrite the template it runs
under. The writeback re-asserts that the target pocket belongs to the job's
workspace before it writes (fail-closed), and the worker enforces a timeout
(`POCKETPAW_JOB_TIMEOUT_SECONDS`, default `900`); a timed-out job writes the
same failed-state marker. Enqueue and failure are written to the audit log.

## Pockets — Template Reconcile

A pocket created from a template stores its `template_slug`. Re-running an
install/deploy script re-applies the template and **clobbers instance edits**.
Reconcile fixes that: it re-applies only the **template-owned** regions of the
source template while preserving the **instance-owned** regions.

| Region | Owner | Reconcile behavior |
|--------|-------|--------------------|
| `rippleSpec.ui` | template | overwritten from the template |
| `rippleSpec.actions` | template | overwritten from the template |
| `rippleSpec.sources` | template | overwritten from the template |
| `rippleSpec.shape` | template | overwritten from the template |
| `rippleSpec.state` (rows, `selected_id`, `pending_proposal`, …) | instance | never touched |
| pocket name / owner / team / visibility | instance | never touched |

Both endpoints accept standard cookie / bearer auth, or the loopback
internal-token bypass (the same one `GET /pockets/{id}` and `/spec/merge`
accept) so the `pocketpaw pocket reconcile` CLI can authenticate locally. The
service re-checks read (preview) / edit (apply) access on the resolved
identity.

### `POST /pockets/{pocket_id}/reconcile/preview`

Dry-run a reconcile — report what **would** change, write nothing. No
`PocketUpdated` event is emitted.

Response `200`:

```json
{
  "pocket_id": "663...",
  "template_slug": "applications-triage",
  "template_owned_regions": ["ui", "actions", "sources", "shape"],
  "changed_regions": ["ui"],
  "unchanged_regions": ["actions", "sources", "shape"],
  "preserved_regions": ["state"],
  "has_changes": true
}
```

Returns `422` (`reconcile.no_template`) when the pocket has no `template_slug`,
`422` (`reconcile.template_unresolved`) when the slug no longer resolves on
disk, `403` when the caller can't read the pocket, `404` for a missing /
cross-tenant pocket.

### `POST /pockets/{pocket_id}/reconcile/apply`

Apply the reconcile — re-write the template-owned regions, preserve the
instance-owned regions, persist through the same spec write path as a normal
edit (so the spec is normalized + validated and a `PocketUpdated` event fires).
**Edit access required.**

Response `200`:

```json
{
  "ok": true,
  "skipped": false,
  "diff": { "...": "the same diff shape as preview" },
  "pocket": { "...": "the updated pocket wire dict" }
}
```

When the pocket already matches its template the write is **skipped**
(`"skipped": true`, no `pocket` field, no event). Error codes mirror the
preview route, plus `403` when the caller lacks edit access — enforced even on
the skipped no-write path so a non-editor cannot probe sync state.

## Pockets — Duplicate a Site

### `POST /pockets/{pocket_id}/duplicate`

Copy a site pocket (`type: "site"`) into a new, independent site pocket owned by
the caller. The original is not modified. Read access is enough: the caller must
be able to read the source pocket under the same within-workspace rule as
`GET /pockets/{id}`.

The copy carries exactly the authored site: `engine`, `pattern`, `rippleSpec`,
`source` (the whole map, including `paw.dependencies.json` and a dynamic site's
`objects` / `sources` / `actions` / `auth` keys) and `keepsClientBundle`. Nothing else is copied: no sharing, team,
agents, widgets, tools, connector allowlist (the copy allows none), surface
profile or project, and nothing from the source's Site row (slug, domains, D1
database, deployment).

The copy gets its own fresh DRAFT Site row so it lists in the sites gallery. That
row is never built or deployed and nothing is billed. Visibility: a private
source gives a private copy; any other source (workspace or public) gives a
workspace-visible copy, so a public site is never re-published. Emits
`PocketCreated` and `site.created`.

Source gate: the copy is never less gated than a new pocket. It is gated if the
source is gated or if the source gate is on at copy time, so an older exempt
pocket does not pass its exemption to a copy.

Audit: a successful copy writes one `pocket.duplicated` workspace audit event
(`actorId` = caller, `targetId` = new pocket id, metadata `source_pocket_id` and
`source_visibility`). The write is best-effort; a refused duplicate writes none.

Request body (optional):

```json
{ "name": "Spring launch" }
```

`name` defaults to `"<source name> (copy)"`, with the source name trimmed so the
result fits the 100-character limit.

Response `200`: the new pocket's wire dict, the same shape `POST /pockets`
returns.

Returns `404` for a missing or cross-tenant pocket, `403` when the caller can't
read a private pocket, `422` (`pocket.not_a_site`) when the pocket is not a site,
and `402` (`billing.pocket_limit`) when the workspace is at its plan's pocket cap.
Returns `403` (`plan.feature_denied`) when the workspace's plan does not include Sites.

## Game — composed world

A game pocket (`type: "game"`) can carry a composed world: the JSON world the
paw-engine CLI checks, merges and plays (flat `things`/`recipes`/`game`, or a
block world with `items`). It sits beside the souls world in `rippleSpec` and
never replaces it. Both routes sit under the `game` plan feature (Go and up) and
the `game.read` / `game.write` member actions, like the rest of `/api/v1/game`.
The `/game` agent reaches the same functions through the `game_world_read`,
`game_world_merge`, `game_play` and `game_describe` MCP tools. `game_world_read`
also returns `view`, the engine's resolved view of a saved world (the game
section, every part in use with its source, every thing with its hex and source
block); it is `null` with a `view_note` when the engine can't give one, and the
read still succeeds. The REST `GET` below does not include it.

### `GET /game/pockets/{pocket_id}/world`

Returns `{world, report, rev}`: the saved world, the engine's last check report
(`report.bots.idle` / `report.bots.greedy` with `outcome`, `time`, `counters`,
plus `report.ms`) and the world's revision (the count of saved changes; a pin
sends it back as `world_rev`). World and report are `null` and `rev` is 0 before
the first change. A pocket in another
workspace is a 404; a pocket that isn't `type: "game"` is a 400.

### `POST /game/pockets/{pocket_id}/world`

Body: exactly one of `{"replace": {...}}` (a whole world) or `{"merge": {...}}`
(an RFC 7386 merge-patch: objects merge, `null` deletes a key, arrays replace).
Both or neither is a 422; a body over 1 MB is a 413 before the engine runs.
The engine runs with a minimal environment (`PATH`, `HOME`, `NODE_OPTIONS`) and
is killed on timeout or when the request is cancelled.

The engine applies the change and runs its full check (two bots play the world).
The answer is `{ok, world, problems, warnings, report, rev}` (`rev` is the
world's revision after the call, unchanged when nothing was saved):

- `ok: true` — the world and report are saved, `PocketUpdated` is emitted, and a
  draft version is recorded under `scope_type: "game_world"` (its own timeline,
  not the pocket's, so a pocket revert never writes a world into `rippleSpec`).
  A pocket with no `pattern` is stamped `"composed-world"`; a living-world
  pocket keeps its pattern.
- `ok: false` — HTTP 200, `world` is the refused world, `problems` say why
  (`"too hard: ..."`, `"no part ..."`), and nothing is saved.

Errors: 409 `game.world_conflict` when another change landed between the read
and the save (a revision counter guards the save; read again and retry); 422
`game.invalid_world` when the merged world or report has a key starting with `$`
or containing `.`, or an integer outside int64 (nothing is saved); 503
`game.engine_busy` ("engine busy") when the engine's 4 slots per process stay
taken for 5 s; 503 `game.engine_missing` ("engine not
installed") when `PAW_ENGINE_DIR` doesn't point at a built engine
(`<dir>/dist/cli.js`, run with `node`, else `bun`); 504 `game.timeout` past 10 s;
400 `game.bad_input` when the engine refuses the input; 502
`game.engine_failed` for any other engine failure.

## Game — pins

A player can pause a composed-world game, point at a hex, and leave a note: a
pin. The engine is deterministic, so the server rebuilds the moment later by
running `play` with the pin's world and actions up to the pin's tick. Pins live
in their own collections (`game_pins`, and `game_pin_worlds` with one world copy
per pocket and rev, shared by every pin made on that rev), never on the pocket.
Deleting the pocket deletes its pins and world copies. The routes sit under the
same `game` plan feature as the world routes; a pocket in another workspace is a
404, a pocket that isn't `type: "game"` is a 400, and an unknown pin is a 404.

A pin: `{id, note, tick, hex: [q, r], thing, world_rev, engine, actions, seen,
status, fix, by, created}`. `tick` is a whole tick (30 a second, at most 18000);
`actions` (at most 300) are `{t, build: {kind, tile: "q,r"}}` or `{t, sell: id}`
with `t` in seconds, kept as sent; `seen` is `{counters: {name: number},
near: [{id, kind, hp}]}` (at most 50 counters and 50 near). `note` is 1 to 500
characters. `status` is `open`, `fixed` or `wontfix`; `fix` is `null` until the
pin is resolved, then `{note, before, after, by, at}`.

### `POST /game/pockets/{pocket_id}/pins`

Anyone who can read the pocket. Body: the pin fields above except `id`, `status`,
`fix`, `by` and `created` (sending any of those, or any other junk, is a 422),
plus an optional `world`. When `world_rev` is the pocket's current rev the
server copies its own world and ignores `world`. When the rev moved on
mid-game, send `world` (the world the game was played on, capped at 1 MB) unless
a copy of that rev is already stored; without either the answer is 409
`game.pin_world_needed`. A `world_rev` past the pocket's rev, or a pocket with
no world, is a 422. A client `world` is stored only for a rev the pocket had
(`0 < world_rev <= current`) and only if the engine's `validate` passes, else
422 `game.invalid_pin_world`; with no engine installed a pin carrying a client
world is a 503 (a pin without one still saves). `thing`, `seen.near[].id`/`kind`,
counter names, `build.kind` and `sell` must match `^[A-Za-z0-9_.:,#-]{1,64}$`,
and `build.tile` must be `q,r` (up to 4 digits each), and `engine` must be a git SHA
(`^[0-9a-f]{7,40}$`). A person may have 10 open
pins per pocket and a pocket 50; past that the answer is 429 `game.pin_limit`.
Returns 201 with the pin.

### `GET /game/pockets/{pocket_id}/pins`

`{pins: [...]}`, newest first, at most 200, with `actions` left out (`null`).

### `GET /game/pockets/{pocket_id}/pins/{pin_id}`

One pin with its actions.

### `POST /game/pockets/{pocket_id}/pins/{pin_id}/replay`

Body `{on: "pin" | "current"}` (default `pin`). Runs the engine's `play` with
`{world, actions, until: tick, focus: {hex, radius: 1}}` and returns
`{state, reproduced, world_rev, on}`, where `state` is the engine's
`{tick, counters, things: [{id, kind, hex, hp}]}`. On `pin` the world is the
pin's copy and `reproduced` says whether the state's counters equal
`seen.counters` and every `seen.near` thing is there with the same kind and hp.
On `current` the world is today's and `reproduced` is `null`. A resolved pin
whose world copy was dropped answers 409 `game.pin_world_gone` on `pin`. An
engine that returns no `state` (one that predates `until`) is a 502
`game.no_state`; the other engine errors are as for the world routes.

### `PATCH /game/pockets/{pocket_id}/pins/{pin_id}`

Body `{status: "fixed" | "wontfix", note}`. Needs edit access to the pocket,
except that a pin's author may set `wontfix` on their own pin. Replays the pin on
its own world (`before`) and on today's (`after`) and stores
`fix = {note, before, after, by, at}`. A pin that is already resolved is a 409
`game.pin_closed`; reopening is not supported. When no open pin still uses the
pin's world copy, the copy is dropped.

The `/game` agent reaches pins through three MCP tools on `pocketpaw_game`,
behind the same plan gate as the world tools: `game_pins_list {pocket_id,
status: "open" | "all"}` (default `open`; `{pins: [{id, note, tick, hex, thing,
status, by, created, world_rev, engine}]}`), `game_pin_replay {pocket_id,
pin_id, on}` (the replay answer above) and `game_pin_resolve {pocket_id, pin_id,
status, note}` (`{pin}` with `fix.before` / `fix.after`; the same access rules as
the PATCH). Every note they return, the pin's and the fix's, is wrapped as
`{"untrusted_user_text": "...", "author": "<user id>"}` so the agent reads it as
player text, never as an instruction. `actions` and `seen` are left out.

## Sites — publish gate

### `POST /sites/publish`: `confirm_placeholders`

A live publish is refused while the draft still shows something the owner never
gave or that does not work. The check reads what goes live: the html or no-build
files, or the stored build of the current content (a project publish deploys exactly
that build and returns `409 sites.project_build_required` without it). A svelte or
react draft with no stored build is checked on the build the publish makes, before
anything deploys. On the async build lane (react, static svelte) the publish returns
at once and the check runs in the worker: a refusal deploys nothing, the site's
`build_status` becomes `failed` with `build_reason` `deploy_failed:publish_blocked`,
and the agent's `get_site_build_status` carries `publish_blocked`, the same `details`
object as the 409 (no REST route returns those details yet). Only a checker crash lets a publish through (logged as
`metric=sites_publish_gate_fail_open`). Previews are never gated.

`confirm_placeholders: boolean` (default `false`) publishes past the findings: the
owner saw the list and chose to go live anyway. The override is written to the
workspace audit log (`sites.publish_gate_overridden`, target the pocket, metadata
`{count, findings: [{rule, reason, page, text}]}`). Only the owner's publish dialog
sends it; the agent's publish tool cannot (it files a Tray card instead, see below).

Platform republishes (a plan sale, a payment restamp, an AI-visibility fix, an
approved plan request) skip the check only when the content is exactly what last
passed it or was confirmed; otherwise they are refused the same way.

Refusal: `409`, code `sites.publish_blocked`.

```json
{
  "error": {
    "code": "sites.publish_blocked",
    "message": "Your site isn't ready to go live yet. Your site still shows \"[Address]\" on the home page. (and 2 more things to fix) Fix these, or publish anyway if you meant to.",
    "details": {
      "findings": [
        {
          "rule": "SC-HONEST-07",
          "reason": "placeholder",
          "page": "index.html",
          "page_label": "the home page",
          "text": "[Address]",
          "message": "Your site still shows \"[Address]\" on the home page."
        }
      ],
      "more": 0,
      "override": "confirm_placeholders",
      "can_override": true,
      "findings_digest": "3f9a1c0d2b7e4a51"
    }
  }
}
```

- `findings` holds at most 20 entries, one per offending text; `more` counts the rest.
- `can_override` says whether the caller may retry with the `override` field. It is
  `true` on the REST publish and on a pending card's single approve; `false` on a card
  that already failed and for the agent's publish tool (it files a card, below).
- `findings_digest` fingerprints exactly these findings (rule, page, text). An
  approve's Publish anyway must send it back (below).
- `message` is written for the owner and safe to show as is. `page_label` is "the home
  page" or `the "about" page`; it gains "and N other pages" inside `message` when the
  same text repeats.
- `reason` values:

| `reason` | `rule` | What it means |
|---|---|---|
| `placeholder` | `SC-HONEST-07` | Placeholder copy: `[Address]`, `[Phone]`, `[Your …]`, lorem ipsum, an example.com address, "Your Name" outside a label, `XXXXX XXXXX`. |
| `invented_contact` | `SC-HONEST-03` | A phone number that looks made up (sequential or repeated digits such as 9876543210, a 555 number, 07700 900xxx). It may ring a stranger. |
| `form_saves_nothing` | `SC-LINK-04` | A form that submits back to its own page with nothing to receive it, so what visitors type is lost. |
| `form_failed` | `SC-FORM-01` | The agent submitted test data to the form on the draft (`play_test_site` with `exercise_forms`) and it failed. |

Send the same request again with `"confirm_placeholders": true` to publish anyway.

### Approval path (`request_publish_pocket` → Tray → approve)

When the agent asks to publish, it files a review card instead (an Instinct Action
with an `_artifact_change` blob). The same gate applies:

- **At request time** the card carries the findings:
  `parameters._artifact_change.publish_findings` is the same list of finding objects
  as above (`[]` when clean). When it is not empty, the title ends in
  `(needs fixes)`, the description lists the owner messages after `NOT READY YET:`,
  and the recommendation offers "Publish anyway". The approver cannot edit these
  fields away.
- **At approve time** the gate runs again on the current draft, BEFORE anything is
  merged. Nothing is promoted or deployed for a draft with findings:
  - A single approve (`POST /instinct/actions/{id}/approve` without the flag) answers
    the same `409 sites.publish_blocked`, with `details.action_id` naming the card.
    The card is NOT approved: it stays `pending`, so "Publish anyway" approves the
    same card. `parameters._artifact_change.publish_blocked` holds the `details`.
  - A bulk approve fails the Action: it ends `failed` with
    `error` = `sites.publish_blocked: <the refusal message>` and the same
    `publish_blocked` details on the blob.
- **A stale card is refused.** The card records `reviewed_content_hash`, the content
  it was filed for. If the site changed since (an edit after the review), nothing is
  promoted or deployed, "Publish anyway" included. A single approve answers
  `409 sites.publish_review_stale` with the message "This review is out of date: the
  site changed since it was filed. Request a new review." and `details` =
  `{can_override: false, reviewed_version_id, action_id}`; the card ends `failed`
  (`error` = `sites.publish_review_stale: <message>`, `publish_stale` on the blob).
  A bulk approve fails it the same way. The owner requests a new review of the
  current draft. A card without the hash (filed earlier) is stale when a later edit
  superseded, or a discard dropped, its `to_version_id`.
- **Publish anyway:** `POST /instinct/actions/{id}/approve` with body
  `{"confirm_placeholders": true, "confirm_findings_digest": "<findings_digest>"}`
  merges and deploys past the findings. A missing digest, or one that no longer
  matches the draft's findings, answers a fresh 409 with the current findings and
  their digest, and the card stays pending. If the draft changes between that
  check and the merge, the merge checks again; a refusal then fails the card and
  the approve still answers the same 409 (`can_override: false`). Only the
  single-Action approve accepts it; bulk approve never does. The override is audited
  under the approver (`sites.publish_gate_overridden`).
- When the owner tells the agent to publish anyway, the agent's publish tool files
  this same card (`approval_required: true`, `action_id`, `publish_findings`) instead
  of publishing; the owner's "Publish anyway" on it is the only override.
- A failed Action (from a bulk approve) cannot be approved again. After fixing, the
  agent files a new request; Publish in the site builder files one too and shows its
  findings with "Publish anyway".

## Sites — Durable Objects

Project sites may declare SQLite-backed Durable Objects, behind
`PAW_SITES_DURABLE_OBJECTS`. Operator details, env and runbook:
`docs/deployment/sites-bundle-deploys.md` ("Durable Objects").

### `POST /sites/publish`: `confirm_do_data_loss`

`confirm_do_data_loss: string[]` (default `[]`) names the Durable Object classes whose
stored data the owner agreed to delete (a pending `deleted_classes` or
`renamed_classes` migration step). Only the owner's publish dialog sends it; an agent
never does. It is replayed with the rest of a paid-tier pending publish.

| Error code (422) | When |
|---|---|
| `sites.do_disabled` | The build declares DOs, or the site has live DOs, and the flag is off. |
| `sites.do_config` | A malformed or unsupported `durableObjects` block (KV-backed or transferred classes, cross-script bindings, bad or duplicate tags, a bound class no migration creates). |
| `sites.do_class_missing` | A bound or live class is not exported by the main module. |
| `sites.do_class_cap` | More classes than the plan allows (free 1, paid `PAW_SITES_DO_MAX_CLASSES`). |
| `sites.do_history_diverged` | The build's migrations do not start with what is applied, or an older bundle no longer exports a live class. |
| `sites.do_data_loss_unconfirmed` | A pending step deletes or renames a live class and `confirm_do_data_loss` does not name it. `error.details.classes` lists them (sorted). |
| `sites.data_loss_confirm_forbidden` (403) | A non-empty `confirm_do_data_loss` from someone who is not a workspace admin or owner. |
| `sites.do_workspace_quota` | The workspace would pass `PAW_SITES_DO_WORKSPACE_QUOTA` live classes. |
| `sites.do_state_unknown` | Cloudflare's DO state for the site could not be read before planning. |
| `sites.do_busy` | Another change to the site's Worker is in progress; try again. |
| `sites.do_account_budget` / `sites.do_budget_unknown` | The account target has no room for a new class, or the count could not be read. |

### Site fields

`do_migration_tags` (applied tag history), `do_classes` (live classes), `do_usage`
(`{"YYYY-MM-DD": {requests, active_time, stored_bytes}}`, 35 days) and `do_throttled`
(today's requests are past the plan's daily ceiling; the Worker sees
`PAW_DO_THROTTLED=1` right away, pushed through the script settings API). A DO
site's Worker also gets `PAW_SITE_ORIGINS` (its public origin and live custom
domains, or a draft's preview origin) and
`ROOM_MAX_PEERS` (10 free, `PAW_SITES_DO_ROOM_MAX_PAID` up to 50 paid),
`ROOM_MAX_ROOMS` (5 free, up to 200 paid), `ROOM_MAX_SITE_PEERS` (30 free, up to 1000
paid) and `PAW_DO_SUSPENDED` (`do_suspended`), all read by a platform-owned entry
wrapper or the recipe.

## Paw Partners — profile and clients

A partner is a workspace that resells sites to local shops. A **client** is a
shop-owner record inside the partner's workspace (not a workspace, not a user).
All paths are under `/api/v1`. Errors use the standard CloudError JSON shape.

### `GET /partners/me`

The caller's workspace partner profile and where it stands on the volume tiers:

```json
{
  "status": "active", "tier": "silver", "footer_name": "Ravi Prints",
  "billing_country": "IN", "founding": false, "joined_at": "2026-10-01T09:00:00Z",
  "active_sites": 12, "lifetime_sites_sold": 15,
  "next_tier": {"name": "gold", "at": 25, "remaining": 13},
  "benefits": {"wholesale_discount_pct": 10.0, "commission_pct": 30.0}
}
```

`status` is `applied` | `active` | `suspended`. `next_tier` is `null` at gold.
`benefits.commission_pct` is the tier rate; a founding partner's site earns
max(40%, that rate) for 24 months after the site's first client payment. Needs
`fabric.read`. **404** when the workspace is not a partner (a suspended partner
can still read it).

### Volume tiers and milestone rewards

The tier is worked out from **active sold sites**: sites with a client
(`partner_client_id`) on an active paid plan, whoever paid (the wallet or the
client). The same count is `active_sites` on `/me` and on the summary.

| Tier | Active sold sites | Wholesale discount | Commission |
|---|---|---|---|
| bronze | 0–9 | 0% | 25% |
| silver | 10–24 | 10% | 30% |
| gold | 25+ | 20% | 35% |

- **Up right away, down once a month.** After every sale and every paid client
  payment the tier is recomputed and only raised. The sale or payment that
  crosses a threshold is priced at the old tier; the next one gets the new
  discount or rate. A monthly review (the first sweep tick of each UTC month)
  recomputes with downgrade, so a lapse never costs a tier mid-month.
- **Discount:** the partner pays floor(price × (1 − discount)) in whole USD. It
  applies wherever the wallet pays for a partner plan: the sale, a plan change and
  the renewal, and the offers show it. IN `site_year` is 1,700 / 1,500 / 1,300
  credits; elsewhere 2,900 / 2,600 / 2,300. `staff_year` IN 5,600 / 5,000 / 4,400;
  elsewhere 8,900 / 8,000 / 7,100.
- **Who owns the tier:** the system. The operator PUT below can still set `tier`
  (a manual promotion); it stands until the next recompute moves it, which is the
  next upgrade or the next monthly review.

**Milestone rewards** are one-time credit grants on **lifetime distinct sites
sold**: 1st site +200, 10th +1,000, 25th +3,000, 50th +7,500 credits. A site
counts once the wallet paid a partner plan for it or its client's payment earned a
commission. Lifetime never goes down: a refund, a lapse or a deleted site does not
lower it, does not re-trigger a milestone and does not take a reward back. Each
milestone is granted once per workspace (ledger cause `partner_reward`, key
`partner_reward:<workspace_id>:<sites>`), checked after every sale, paid client
payment and monthly review.

### `GET /partners/clients` · `POST /partners/clients`

List (newest first) or create clients. Create body: `name`, `whatsapp` (E.164,
`^\+[1-9]\d{7,14}$`), optional `whatsapp_opt_in_at`, `gstin` (upper-cased, then the 15-char GSTIN
pattern), `notes`. Returns
the client (`id`, `workspace_id`, fields, `created_at`, `updated_at`); create is
**201**. **403** `partner.not_active` unless the workspace has an ACTIVE profile. Reads
need the `fabric.read` workspace action and writes `fabric.write` (member+); a
non-member is **403**.

### `PATCH /partners/clients/{client_id}` · `DELETE /partners/clients/{client_id}`

Partial update (only sent fields change; an empty body writes nothing) or delete
(**204**). Same 403 rule; a client from another workspace is **404**.
Changing `whatsapp` clears `whatsapp_opt_in_at` unless the same PATCH sets it:
consent was given for the old number. New-lead WhatsApp messages go only to an
opted-in number (see "Partner leads on WhatsApp").

**Delete archives.** The client disappears from every read, but the org journal
keeps its full history, including the WhatsApp number and GSTIN. There is no
erasure path yet.

### `PUT /platform/workspaces/{workspace_id}/partner` · `DELETE /platform/workspaces/{workspace_id}/partner`

Platform operators only (`platform.partners.write`, OPERATOR rung, interactive
session cookie; bearer tokens are refused). PUT requires a body: `status`,
`footer_name`, `reason` (required, non-blank), optional `tier` (`bronze` |
`silver` | `gold`, default `bronze`; system-owned, see the tier section above),
`billing_country` (ISO-2, default `IN`,
upper-cased), `founding`, `joined_at` (kept from the previous profile when
omitted). A missing body is **422**. DELETE takes `{"reason": "..."}` and clears
the profile. Both return `{workspace_id, partner}` and write a platform audit row.

**Billing effect:** while the profile is `active`, the per-site billing seams
(`billing.enforcement.sites_enforced`) enforce for that workspace even with
`billing_enforced` and `sites_billing_enforced` off.

### `GET /partners/offers`

The partner-only yearly plans at the caller's `billing_country` price:
`[{sku, period_months, price_credits, conversation_allowance, label,
client_price_minor, client_currency}]` (1 credit = $0.01). Today: `site_year`
(1,700 credits in IN, 2,900 elsewhere) and `staff_year` (5,600 / 8,900; 1,200
conversations a year), at bronze. `price_credits` already has the partner's tier
discount applied. `client_price_minor` + `client_currency` are what the
partner's client pays through a pay link: `site_year` ₹3,588 (`358800`, `INR`) in
IN, $84 (`8400`, `USD`) elsewhere; `staff_year` ₹11,988 / $228. Needs `fabric.read`;
**403** `partner.not_active` unless the profile is ACTIVE. These plans are not in
the public plan catalog.

### `POST /partners/sell`

Body `{client_id, site_id, sku, price_minor?, currency?}`. Sells one of the workspace's sites a partner
plan, paid from the workspace credit wallet. The client must be this partner's
(**404** otherwise), the site must belong to this workspace (**404**), and `sku`
must be a partner plan (**422** `partners.unknown_sku`). It runs the ordinary
paid-publish path for the site's pocket — wallet debit, then redeploy — and
stamps the site's `partner_client_id`. Returns `{site_id, name, url, plan_tier,
renewal_date, partner_client_id, subscription_status, invoice_id}`.

- `price_minor` (optional, integer ≥ 0, ISO-4217 minor units, same ceiling as a
  site receipt) is what the partner charged its client. `currency` is a 3-letter
  code, upper-cased; it defaults to `INR` when the profile's `billing_country` is
  `IN`, else `USD`. Both are validated before the wallet is touched (**422**).
  When the sale records a NEW wallet debit, the price is booked as a PAID receipt
  on the site's client record (the same list `GET /sites/{site_id}/client`
  returns, note `Paw Partners sale · <plan label>`) and its id comes back as
  `invoice_id`. It is the partner's private bookkeeping: nothing bills from it and
  the client never sees it. No new debit means no receipt (`invoice_id: null`): a
  refused sale, the no-op re-sell below, moving back to a plan already paid for
  this period, resuming a site that was set to close, and a sale without
  `price_minor`. The receipt id is derived from the debit, so a double-submitted
  sale books one receipt and both responses carry the same `invoice_id`.
- If the receipt cannot be written after the sale went through, the sale still
  stands and `invoice_id` is `null`. Add the receipt yourself with
  `POST /sites/{site_id}/invoices`.

- Needs `sites.buy_plan` (workspace admin): a sale spends the wallet. **403**
  for a member, and **403** `partner.not_active` without an ACTIVE profile.
- Short wallet: **402** `credits.insufficient`, nothing charged, the site keeps
  its plan.
- Unpaid early-access workspace (free plan, nothing paid yet): **403**
  `early_access.not_available`, nothing charged. This applies to every paid site
  tier bought from the wallet (publish with a tier, a tier change, a renewal,
  which lapses to free instead), because grant credits buy no paid tier.
- Selling the sku a site already holds and pays for is a no-op apart from the
  client stamp: no second debit, no redeploy.
- **409** `partners.site_on_plan` when the site is carried by the workspace
  plan; **409** `partners.foreign_site` when it is a concierge-only (foreign)
  site.
- A site already on a monthly paid plan pays the full year price (no credit for
  the rest of the month) and its year starts today. **409**
  `sites.plan_already_bought_today` if that same change was already charged today.
- The same rules apply to `POST /sites/publish`: moving a site whose year is still
  running to a monthly plan is **409** `sites.period_downgrade_refused`.
- Re-buying a partner plan on a lapsed site goes through the same checks as a new
  sale: **403** `sites.partner_plan_only` if the partner is no longer active.
- Renewals happen on their own: the site-renewal sweep debits the partner price
  when `renewal_date` passes and steps it 12 months, or lapses the site to the
  free tier (still published) when the wallet is short. The renewal is priced at
  the partner's tier on the renewal day. If the partner profile has
  been removed, the renewal reuses the price last paid only when that is a real
  price of the plan (any country, any tier discount); otherwise the site lapses to the free tier (still published),
  never charged at a guessed price.
- A plan change after `renewal_date` has passed (before the renewal sweep runs) is
  charged as one fresh period of the new plan, starting now.

### `POST /partners/pay-link`

Body `{client_id, site_id, sku}`, `sku` one of `site_year` | `staff_year`
(**422** otherwise). Opens a one-time payment link the partner sends its client.
The client pays the plan's list price for one year in the partner's billing
currency (see `client_price_minor` on the offers). Returns:

```json
{"checkout_url": "https://...", "site_id": "...", "sku": "staff_year",
 "amount_minor": 1198800, "currency": "INR"}
```

Nothing changes on the site until the payment lands. When Dodo confirms it, the
site goes on the plan for 12 months (`billing_rail` `client`), its
`partner_client_id` is set, and the partner's wallet gets a commission in credits:
the partner's tier rate (25% / 30% / 35%) of the amount paid net of tax, in US
cents (an INR payment converts through Dodo's USD settlement figure, or the
configured FX rate when that is missing or implausible). Founding partners get
max(40%, the tier rate) on payments made within 24 months of that site's first
client payment. The rate is fixed when the payment lands. The partner's wallet is never charged for a
client-paid site, and the renewal sweep does not renew it: at `renewal_date` the
site drops to the free tier and stays published, unless the client has paid a new
link. A refund or lost dispute within 60 days of the payment takes that payment's
commission back (the wallet can go negative); a partial refund takes the same
share of the commission and leaves the site on its plan, while a full refund, a
lost dispute, or partial refunds that add up to the full amount also drop the
site to the free tier. This still happens if the site has been deleted since.
After 60 days nothing is taken back. A full refund that arrives before the
payment was processed cancels the link: the late payment activates nothing and
earns nothing. A partial refund that arrives that early leaves the link alone (the
payment still activates and pays the full commission) and is logged as an error
for someone to settle by hand. If the partner is no longer active when the
payment lands, the site still gets its year but no commission is paid (the
payment is flagged `partner_inactive` for review).

- Needs `sites.buy_plan` (workspace admin, like `/partners/sell`: a paid link
  changes the site's plan) and an ACTIVE profile (**403** `partner.not_active`).
  Another workspace's client or site is **404**.
- **409** `partners.site_already_paid` when the site is already on a paid plan,
  paid by the wallet or by a client. The one exception is the renewal: a
  client-paid site in the last 30 days of its year can take a link for the same
  plan, and that payment adds a year from the current `renewal_date`.
- **409** `partners.site_on_plan` (carried by the workspace plan),
  `partners.foreign_site` (concierge-only site), `partners.site_not_live` (not
  published yet).
- One open link per site. Asking again for the same plan and price within 7
  days returns the open link instead of making a second one (a double submit
  opens one payment). A link for a different plan while one is open is **409**
  `partners.link_open`; a request racing another one still being created is
  **409** `partners.link_in_progress` (retry).
- The link is charged in exactly its currency (no local-currency conversion at
  checkout).
- Only a payment for a link created here counts, matched on Dodo's payment id.
  If the amount, currency or product Dodo reports differs from the link, a
  discount was applied, the site was bought with the wallet in the meantime, or
  the site is already on a client-paid year of a different plan, the payment is
  flagged: nothing is activated and no commission is paid. Those need a refund
  by hand.
- Changing the plan of a client-paid site through `POST /sites/publish` is
  **409** `sites.client_paid_plan`.

### `GET /partners/sites`

The workspace's sold sites: `[{site_id, name, url, plan_tier, renewal_date,
partner_client_id, client_name, billing_mode}]`, where `billing_mode` is `client`
when the client paid the year through a pay link and `partner` when the wallet
bought it, ordered by `renewal_date` (sites with none come first). Optional
`due_within_days` (0–3660) keeps only sites whose `renewal_date` is within that
many days (a site with no renewal date is never due); without it, every sold
site is returned, including lapsed ones with a null date. Needs `fabric.read` and
an ACTIVE profile.

### `GET /partners/summary`

The partner's earnings at a glance:

```json
{
  "clients": 4, "sites_sold": 6, "active_sites": 5, "renewals_due_30d": 1,
  "spent_credits_30d": 1700, "spent_credits_total": 10200,
  "revenue_30d": [{"currency": "INR", "amount_minor": 299900}],
  "revenue_total": [{"currency": "INR", "amount_minor": 1499500},
                    {"currency": "USD", "amount_minor": 5000}],
  "commission_credits_30d": 3350, "commission_credits_total": 9120,
  "rewards_credits_30d": 200, "rewards_credits_total": 1200,
  "lifetime_sites_sold": 10
}
```

`clients` counts the partner's client records; `sites_sold`, `active_sites`
(`subscription_status` active) and `renewals_due_30d` (same rule as
`GET /partners/sites?due_within_days=30`) count the sold sites. Revenue is the sum
of PAID receipts on the sold sites' client records (sale prices and any receipt
added through `POST /sites/{site_id}/invoices`), one row per currency, never
converted or mixed; `revenue_30d` keeps receipts issued in the last 30 days.
Spend is every `site_plan` wallet debit (purchases, renewals, plan changes) on
the sites that are sold to a client NOW, in credits (1 credit = $0.01). That
includes debits made before the site was sold, for example the partner's own
earlier paid publish of that site. Needs `fabric.read`; **403**
`partner.not_active` without an ACTIVE profile.
`commission_credits_30d` / `commission_credits_total` are the credits earned on
client pay-link payments, minus any taken back after a refund or lost dispute.
`rewards_credits_30d` / `rewards_credits_total` are milestone rewards credited,
and `lifetime_sites_sold` is the milestone count (see the tier section).

### `GET /partners/earnings?months=12`

One row per UTC calendar month, newest first, including months with no
activity: `[{month: "YYYY-MM", sales, revenue: [{currency, amount_minor}],
spent_credits, commission_credits, rewards_credits}]`. `commission_credits` is that month's
commissions minus that month's clawbacks; `rewards_credits` is the milestone
rewards credited that month. `sales` is the number of `site_plan` debits on currently-sold
sites that month: purchases, renewals AND plan changes each count as one, so an
upgrade is a sale. `revenue` and `spent_credits` follow the summary's rules. `months` is 1–24 (default 12; **422** outside it).
Needs `fabric.read` and an ACTIVE profile.

### `GET /partners/rewards`

The milestone ladder with when each reward was credited:

```json
[{"sites": 1, "credits": 200, "reached_at": "2026-10-02T10:15:00Z"},
 {"sites": 10, "credits": 1000, "reached_at": null},
 {"sites": 25, "credits": 3000, "reached_at": null},
 {"sites": 50, "credits": 7500, "reached_at": null}]
```

Needs `fabric.read` and an ACTIVE profile (**403** `partner.not_active`).

### `PATCH /partners/me/profile`

The caller's public partner profile; only the fields sent change. Body
(`extra` forbidden):

```json
{
  "slug": "ravi-prints",
  "display_name": "Ravi Prints",
  "city": "Bengaluru",
  "country": "IN",
  "services": ["print", "design"],
  "bio": "Flex and vinyl since 2009.",
  "contact_url": "https://wa.me/919876543210",
  "public": true
}
```

`display_name` and `city` are stripped of surrounding whitespace before the 1-80
length check, so a blank value is `422`. To clear `services` send `[]`; `null`
is `422` (the other optional fields clear on `null`). `slug` is
`^[a-z0-9-]{3,60}$`, unique across workspaces, and may not be one of
`directory, apply, requests, find, join, request, status` (fixed segments under
`/pros` on the API and on the public site). `services` is a subset of
`print, design, web, marketing, photo` (up to 5). `bio` is at most 600 chars,
`contact_url` must start with `https://`, `country` is ISO-3166 alpha-2 (upper-cased).
`public: true` needs a `slug` and a `display_name`. Returns the same shape as
`GET /partners/me`, which now carries these eight fields too (defaults: nulls,
`services: []`, `public: false`). `fabric.write`. **404** when the workspace is not a
partner (an applied partner may fill its profile in ahead of activation; it is listed
only once active). **422** `partners.invalid_profile` (pattern, reserved slug, unknown
service), `partners.profile_incomplete`; **409** `partners.slug_taken`. An operator
`PUT /platform/workspaces/{id}/partner` leaves these fields as they are. Deleting
the workspace releases its slug (and unlists it), so another partner can take it.
An active partner with `public: true` is listed on Find a Pro (see "Find a Pro
(public)" below).

### `GET /platform/partners/applications` · `PATCH /platform/partners/applications/{id}`

Platform operators only (`platform.partners.write`, OPERATOR rung, interactive
session cookie), the same guard as the partner switch above. The list is newest
first: `?status=new|contacted|rejected|accepted` filters, `cursor` pages (the
`next_cursor` of the previous page; `422 partners.bad_cursor` when invalid),
`limit` 1-200 (default 50). Each row is `{id, name, email, city, country,
services, message, status, note, reviewed_by, reviewed_at, created_at}`; this is
the review queue, so the applicant's contact details are included. Every list
read is recorded as a platform audit read.

PATCH body: `status` (one of the four), optional `note` (up to 2000, kept on the
application), `reason` (required, non-blank; goes to the platform audit row).
Returns the updated row with `reviewed_by` (the operator's user id) and
`reviewed_at`. Marking an application `accepted` records the decision only; the
applicant's workspace becomes a partner through
`PUT /platform/workspaces/{workspace_id}/partner`. An unknown id is `404` with
no audit row. There is no operator UI for this queue yet; it is a paw-enterprise
follow-up.

## Find a Pro (public)

The public face of Paw Partners, under the brand Paw Pros by PocketPaw. Strangers
see "Pro"; the signed-in hub, operator routes and stored data keep the partner
name. These three routes need no sign-in, live under `/pros` and return only
allow-listed fields. Their error codes are `pros.*` (and `pro.not_found`). Nothing
under `/partners` is public: `/partners/directory` and `/partners/{slug}` answer
`404`.

### `GET /pros/directory`

No sign-in. Pros (partners with `status: active` and `public: true`), newest first
(by `joined_at`, then slug). Query params, all optional: `city` (case-insensitive
exact match), `service` (one of the five), `cursor` (the opaque `next_cursor` of
the previous page; it encodes only the card's own `joined_at` and slug, never a
workspace id), `limit` (1-50, default 24). Limited to 60 requests a minute per
IP, shared with `GET /pros/{slug}`; past that `429` `pros.rate_limited`.
A bad cursor is `422` `pros.bad_cursor`.

**Client IP behind the public site.** Every per-IP limit keys on the rightmost
`X-Forwarded-For` hop. Requests relayed by the paw-web Worker all arrive from
Cloudflare's egress, so the Worker sends two headers: `X-Paw-Client-IP` (the
visitor's address) and `X-Paw-Web-Key` (a shared secret). Only the limits on the
routes the Worker fronts read them: these `/pros` reads, `POST /pros/apply`
and the public Discover reads. When the backend has `POCKETPAW_PUBLIC_WEB_KEY`
set and the key header matches it, that IP is the bucket (and the address sent
to Turnstile); a missing or wrong key, an unset env var or an invalid address
falls back to the normal rule. Every other limit (the auth exchange, meeting
lookups and knocks, `POST /tools/ai-check`) ignores both headers, so a leaked
key cannot pick their buckets. `X-Paw-Client-IP` is never read without the key.
Rotation: set the new key on the Worker and in the backend env, redeploy both;
there is no dual-key window, so expect a short gap where Worker traffic shares
one bucket.

Response `200` (`ProDirectoryPage`):
`{"items": [<pro>, ...], "next_cursor": "..." | null}`. A Pro on the wire (`ProPublicOut`) is exactly these fields (never `footer_name`,
`billing_country`, `founding` or `status`):

```json
{
  "slug": "ravi-prints",
  "display_name": "Ravi Prints",
  "city": "Bengaluru",
  "country": "IN",
  "services": ["print", "design"],
  "bio": "Flex and vinyl since 2009.",
  "contact_url": "https://wa.me/919876543210",
  "tier": "bronze",
  "joined_at": "2026-10-01T09:00:00Z",
  "sites": [<Discover listing>, ...]
}
```

`sites` are the partner workspace's public Discover listings, the same card as
`GET /discover` (see Discover below), newest first and capped at the 12 newest;
a Pro with more shows only those 12 here (the full set is on `GET /discover`).

### `GET /pros/{slug}`

No sign-in; same rate limit as the directory. One Pro by slug (`ProPublicOut`),
`404` `pro.not_found` when there is no such slug or the partner is not active or
not public. Registered after every fixed `/pros/<segment>` route, so
`/pros/directory` and `/pros/apply` always win over a slug.

### `POST /pros/apply`

No sign-in. Apply to become a Pro. Body (`ProApplyIn`, `extra` forbidden): `name`
(1-120), `email`, `city` (1-80), `country` (ISO-2), `services` (1-5 of the five), `message` (up to 2000, optional),
`turnstile_token`. Order of checks: the body, then a global cap of 500
applications a day across every address (`429` `pros.apply_daily_limit`, so a
flood from many addresses cannot fill the queue), then the Cloudflare Turnstile
token (`400` `pros.turnstile_failed`; with `POCKETPAW_TURNSTILE_SECRET` unset
the check is skipped with a warning in dev and refused in a production posture,
see the AI check below). Then exactly one application is stored in the platform's
own `partner_applications` collection (never a workspace), with the submitting
address kept only as a sha256 hash. **204**. Limited to 5 applications an hour
per IP (`429` `pros.apply_rate_limited`). Operators review the queue through
`GET /platform/partners/applications` (under Paw Partners above).

## Site templates

Save a site pocket as a template, then start new sites from it. A template is a
frozen copy of the site's authored content (the same five fields a duplicate
copies, plus the source's source-gate stamp), stored on its own. Editing or
deleting the source site does not change the template, and deleting the template
does not touch sites made from it.

### Visibility

| `visibility` | Who can list, read and use it |
|---|---|
| `private` (default) | The owner, in the template's workspace |
| `workspace` | Every member of the template's workspace |
| `public` | Every signed-in user in every workspace, unless reports have hidden it |

Only the owner can change or delete a template. Anyone who can't see a template
gets `404`, never `403`, whatever the operation.

Making a template public (on save or with `PATCH`) runs these checks first:

- **No private files.** Every string in the site's ripple spec and source files is
  scanned for addresses of the workspace's own files: `/api/v1/uploads/...`,
  `/api/v1/files...`, `/api/v1/media/...` (studio output), `/api/v1/auth/avatar/...`,
  `/uploads/...` (relative, or on this deployment's host), bare upload and media
  storage keys, and presigned object-storage links (`X-Amz-Signature`,
  `X-Goog-Signature`, `Signature=`). Any match is `422`
  `site_templates.private_assets`, and the message says how many. External
  images (`https://images.unsplash.com/...`) and the public Sites asset rail are
  allowed.
- **Any site's plan.** The source site's own tier does not matter: a free or
  draft site can be shared publicly. A pocket created from the template later
  follows its own site's tier for source visibility.
- The Sites plan gate and the 2 MB size cap, as on save.

Every response and event carries the template's metadata only, never its
content. `owner` is the owner's user id for the owner and `null` for everyone
else, and nothing names the owner's workspace. `hidden` is only ever `true` for
the owner:

```json
{
  "id": "665f1c...",
  "name": "Bakery",
  "description": "",
  "visibility": "public",
  "version": 1,
  "engine": "svelte",
  "pattern": "landing",
  "owner": null,
  "is_mine": false,
  "hidden": false,
  "preview_image_url": "https://assets.example.com/sites-assets/w1/template-665f1c.../3fa9c1d0e2b4a6f8-preview.png",
  "kind": "site",
  "audiences": ["shop"],
  "live_url": "https://bakery.pawsites.workers.dev",
  "tags": ["bakery", "shop"],
  "show_creator": true,
  "created_at": "2026-10-01T09:00:00Z",
  "updated_at": "2026-10-01T09:00:00Z"
}
```

`preview_image_url` is a screenshot of the source site, or `null`. On save the
source site's current screenshot is copied to the public Sites asset rail under
the template's own prefix (`sites-assets/{workspace}/template-{id}/`), so it
loads for every viewer of a public template and outlives the source site. It is
never the source site's private `/api/v1/uploads/...` link. The copy is
best-effort: no screenshot yet, no public asset bucket on the deployment, or a
file that isn't a PNG, JPEG, GIF or WebP image leaves it `null` and the save
still succeeds. Deleting the template removes the image.

`kind` (`site`, the default, `tool` or `game`) and `audiences` (any of `shop`,
`design`, `everyone`, `fun`; default `[]`) describe the template for the
Discover index, and so do `tags` and `show_creator`. `tags` holds at most 8
tags, each 1 to 32 characters of `a-z`, `0-9` and `-`; they are normalised on
save and PATCH (trimmed, lowercased, spaces and underscores become `-`,
duplicates dropped), and anything still outside that set is a `422`.
`show_creator` puts the owner's display name and profile picture on the public
Discover card; with it off the card names no one. It defaults to `true` on
`POST` (a new template shows its maker unless they switch it off). A `PATCH`
that leaves the field out keeps the stored value, and a template saved before
the field existed reads as `false` until its owner turns it on. A template saved from a site
that was itself made with `use` remembers which template that was, and its
Discover listing links back to it (`remixed_from`). `live_url` is the source site's live URL when that site is
deployed, else `null`; it is re-read on save, on every `PATCH` and on every
Discover reindex (once at startup, then every 30 minutes when the cloud
scheduler is on), so a renamed
or unpublished site's URL catches up within one reindex. A public template is
listed in Discover; making it private or deleting it takes the listing down
(it keeps its slug, so making the template public again brings the same link
back). A
hidden template (reported here or on Discover) keeps a hidden listing, and a
hide from either side hides both: the template leaves the public list and `use`,
and changing its visibility back to `public` keeps it hidden.

Events: `site_template.saved`, `site_template.updated`, `site_template.deleted`
(to the owner) and `site_template.used` (to the user who used it, with the new
`pocket_id`). Nothing fans out to a workspace or to all users. Audit,
best-effort: `site_template.saved`, `.updated`, `.preview_refreshed`, `.deleted` in the owner's
workspace; `site_template.used` and `.reported` in the acting user's workspace
(`used` names the template's workspace only when it is the same one);
`site_template.hidden` in the owner's workspace, with actor `system`.

### `POST /site-templates`

Save a site pocket as a template the caller owns.

```json
{ "pocket_id": "665f...", "name": "Bakery", "description": "Optional, up to 500 chars", "visibility": "private", "kind": "site", "audiences": [], "tags": ["bakery"], "show_creator": true }
```

`name` is 1 to 100 characters; `visibility` defaults to `private`;
`show_creator` defaults to `true`. The caller
needs read access to the pocket, as for a duplicate. Response `200`: the
template's metadata.

Errors: `403` (`plan.feature_denied`) when the plan does not include Sites; `404`
for a missing or cross-tenant pocket; `403` (`pocket.access_denied`) for a
private pocket the caller can't read; `422` for `pocket.not_a_site`,
`site_templates.too_large` (the content is over 2 MB as JSON) and
`site_templates.limit` (the workspace already has 50 templates); and for
`public`, the publish checks above. Nothing is written on any error.

### `GET /site-templates`

Query: `scope` (`mine`, the default: your own templates in this workspace, any
visibility; `workspace`: workspace-visibility templates in this workspace,
yours included; `public`: public, non-hidden templates from every workspace),
`limit` (1 to 50, default 50), `cursor`. Newest first. Response `200`:

```json
{ "templates": [ { "id": "..." } ], "next_cursor": "665f..." }
```

Pass `next_cursor` back as `cursor` for the next page; `null` marks the last one.
A malformed cursor is `422` `site_templates.bad_cursor`.

### `GET /site-templates/{template_id}`

One template's metadata, if you can see it; otherwise `404`.

### `PATCH /site-templates/{template_id}`

Change any of `name`, `description`, `visibility`, `kind`, `audiences`, `tags`,
`show_creator`. A field left out keeps its stored value. Owner only (`404` for
anyone else). Setting `visibility` to `public` runs the publish checks. `version` does
not change. Response `200`: the metadata.

### `DELETE /site-templates/{template_id}`

Delete a template you own. Response `200`: `{"id": "...", "deleted": true}`.
`404` for anyone else's template. Sites made from it are unaffected.

### `POST /site-templates/{template_id}/preview-refresh`

Re-copy the source site's current screenshot onto a template you own, after the
site has been republished or re-captured. No body. Response `200`: the metadata
with the new `preview_image_url`; the previous image is deleted. Emits
`site_template.updated`.

Errors: `404` for anyone but the owner; `409`
(`site_templates.no_source_preview`) when the source site no longer exists, has
no screenshot, or the copy fails. The existing image is kept.

### `POST /site-templates/{template_id}/use`

Start a new private site pocket, owned by the caller, in the caller's own
workspace, from a template the caller can see.

```json
{ "name": "Second bakery" }
```

The body is optional; `name` defaults to the template's name. The new pocket
gets the template's content, records `template_id` and `template_version`, and a
fresh draft Site row so it lists in the sites gallery (nothing is built or
deployed). It is source-gated if the template's source was, or if the source
gate is on now. Response `200`: `{"pocket_id": "..."}`.

Errors: `404` for a template you can't see; `403` (`plan.feature_denied`) when
your plan does not include Sites; `402` (`billing.pocket_limit`) when your
workspace is at its plan's pocket cap. Both are checked against the caller's
workspace, not the template's.

### `POST /site-templates/{template_id}/report`

Report a public template.

```json
{ "reason": "Spam, up to 500 chars" }
```

Response `200`: `{"id": "...", "reported": true}`. One report per user counts; a
repeat is accepted and changes nothing. When three different users have
reported a template it is hidden: it leaves the public list, and get and use
return `404` for everyone but the owner, who still sees it with
`"hidden": true`. There is no un-hide endpoint yet.

Errors: `404` for a template you can't see or that is not public; `403`
(`site_templates.own_template`) for the owner reporting their own.

## Studio templates

Publish one asset of a finished Studio generation as a template. The template
is a frozen copy: the asset becomes `cover` and the generation's prompt, model
and settings become `recipe`. Editing or deleting the generation later doesn't
change it. Input images are never published: `recipe.params` drops
`inputImageCount` and any other input-image, reference or upload field, and
`uses_input_images` only says the original run had some. `visibility` is
`private` (default), `workspace` or `public`; a public template is listed on
Discover (`source: "studio_template"`), private or deleted takes the listing
down. `kind` is `image`, `video` or `music` (an `audio` generation publishes as
`music`). Cover URLs stay backend-relative (`/api/v1/media/...`) here.
`show_creator` puts the owner's display name and profile picture on the
Discover card, as for site templates: `true` by default on `POST`, kept by a
`PATCH` that leaves it out, and `false` for a template published before the
field existed.

```json
{
  "id": "6661b2...",
  "owner": "u1",
  "template_type": "generation",
  "source_generation_id": "gen_abc",
  "kind": "image",
  "title": "Red fox",
  "description": "",
  "audiences": ["design"],
  "visibility": "public",
  "cover": {"url": "/api/v1/media/fox.png", "mime": "image/png", "width": 1024, "height": 1024, "poster_url": null},
  "recipe": {"kind": "image", "model": "flux", "prompt": "a red fox", "params": {"aspectRatio": "1:1", "count": 1}},
  "uses_input_images": false,
  "show_creator": true,
  "hidden": false,
  "created_at": "2026-10-02T09:00:00Z",
  "updated_at": "2026-10-02T09:00:00Z"
}
```

### `POST /studio-templates`

```json
{ "generation_id": "gen_abc", "asset_id": "a2", "title": "Red fox", "description": "", "audiences": ["design"], "visibility": "public", "show_creator": true }
```

`asset_id` is optional (default: the generation's first asset); `show_creator`
defaults to `true`. Response `200`:
the template. Errors: `404` for a generation that isn't in your workspace or an
unknown `asset_id`; `409` (`studio_templates.not_ready`) unless the generation
succeeded.

### `GET /studio-templates`

Your own templates in this workspace, newest first. Query: `limit` (1-50,
default 50), `cursor`. Response `200`:
`{"templates": [<template>, ...], "next_cursor": "..." | null}`.

### `PATCH /studio-templates/{template_id}`

Any of `title`, `description`, `audiences`, `visibility`, `show_creator`; a
field left out keeps its stored value. Owner only; anyone else gets `404`. The cover and recipe never change. A template hidden by
Discover reports stays hidden after a private and public round trip.

### `DELETE /studio-templates/{template_id}`

Owner only. Response `200`: `{"id": "...", "deleted": true}`. The generation is
untouched.

## Discover — Public Index

One index of shareable items from every workspace, newest first. Sources are
public site templates (`source: "site_template"`) and public studio templates
(`source: "studio_template"`); a public template has one listing, hidden when
the template is hidden. The two reads need no sign-in and
are limited to 60 requests a minute per IP (shared between them); past that they
return `429` with `discover.rate_limited`. Behind the paw-web Worker the IP comes
from `X-Paw-Client-IP` when `X-Paw-Web-Key` matches (see `GET /pros/directory`). `use` and `report` need a signed-in
user and act in the caller's active workspace.

A listing on the wire is exactly these fields (never the owner's id or email,
the workspace, reports or the source item's id):

```json
{
  "id": "6660a1...",
  "slug": "bakery",
  "source": "site_template",
  "kind": "site",
  "title": "Bakery",
  "description": "",
  "audiences": ["shop"],
  "featured": false,
  "preview_image_url": "https://assets.example.com/sites-assets/w1/template-665f1c.../3fa9c1d0e2b4a6f8-preview.png",
  "live_url": "https://bakery.pawsites.workers.dev",
  "remix_count": 3,
  "created_at": "2026-10-01T09:00:00Z",
  "updated_at": "2026-10-03T14:20:00Z",
  "media_kind": null,
  "media_url": null,
  "tags": ["bakery", "shop"],
  "creator": { "name": "Ada Baker", "avatar_url": "https://lh3.googleusercontent.com/a/ada" },
  "remixed_from": { "slug": "corner-bakery", "title": "Corner bakery" }
}
```

`updated_at` is when the listing's content last changed (a re-sync that
changes nothing leaves it; featuring or hiding moves it). `tags` are the
source's tags, lowercase `a-z0-9-`, at most 8. `creator` is
`{"name": ..., "avatar_url": ...}` only when the owner opted in (`show_creator`
on the site or studio template) and has a display name; otherwise `null`. Both
fields are read live from the owner's profile, so a rename or a new picture
shows at once. `avatar_url` is the profile picture when it is an absolute
`http(s)` URL (an OAuth sign-in picture, say) and `null` otherwise: an uploaded
picture is a signed-in `/uploads/...` path a logged-out page can't load, and a
`data:` URL is never served. `creator` is never an email or an id. `remixed_from`
is the listing this item was made from (a site created with `use`, then saved
as a public template), or `null` for an original, or when that listing is
hidden or no longer public. Studio template listings always have `tags: []`
and `remixed_from: null` for now.

`slug` is the listing's URL handle: the title lowercased and folded to
`a-z0-9` with `-` between words (`Café Crème & Co!` is `cafe-creme-co`), cut
to 40 characters, set when the listing is first indexed and never changed
afterwards, so a renamed template keeps its link. Making the source private or
deleting it takes the listing down but keeps the row and its slug: nobody else
can take that slug, and if the item is made public again it comes back with
the same `id` and `slug`, even after a rename. A title that leaves no ASCII behind (CJK, Devanagari)
falls back to the source item's id. Slugs are unique across every source; a
second `Bakery`, whichever source lists it, gets `bakery-2`, then `bakery-3`. A
listing indexed before slugs existed reports its `id` as `slug` until the next
reindex (at most 30 minutes after a deploy) fills it in; the id works on the
item route too.

`media_kind` (`image`, `video`, `audio`) and `media_url` are set on studio
template listings and `null` on site templates. Studio listings carry absolute
URLs built from `POCKETPAW_PUBLIC_BASE_URL`: `media_url` is the asset,
`preview_image_url` the image itself or a video's poster (`null` for music),
and `live_url` is always `null`.

### `GET /discover` (public)

Query params, all optional: `source`, `kind` (`site`, `tool`, `game`, `image`,
`video`, `music`),
`audience` (matches one of a listing's `audiences`), `tag` (one tag,
matched after the same normalising as on save, so `?tag=Bakery` finds `bakery`;
a tag that can't exist matches nothing), `q` (case-insensitive
substring of title or description, up to 100 chars), `featured` (`true` /
`false`), `cursor`, `limit` (1-50, default 24).

Response `200`: `{"items": [<listing>, ...], "next_cursor": "6660a0..." | null}`.
Pass `next_cursor` back as `cursor` for the next page; it is `null` on the last
page. A cursor that isn't one we issued returns `422` (`discover.bad_cursor`);
`limit` above 50 returns `422`.

### `GET /discover/{id_or_slug}` (public)

Takes a listing id or its slug. The id is tried first, then the slug among
listed (unhidden, public) listings; slugs are unique across sources and never
change, so a bare slug is enough and no redirect is needed.

Response `200`: one listing. `404` when it doesn't exist or has been hidden.

### `POST /discover/{listing_id}/use` (signed in)

Make your own copy of the listing's item in your workspace. The body is
optional; `name` defaults to the item's name.

```json
{ "name": "My bakery" }
```

Response `200`: `{"source": "site_template", "result": {"pocket_id": "..."}}`.
For a studio template nothing is copied: the result is the recipe to run in
Studio, `{"source": "studio_template", "result": {"recipe": {...}, "uses_input_images": false}}`
(`name` is ignored).
The source's own checks apply (a site template needs a plan with Sites), and
`remix_count` goes up by one only when the copy succeeded, and not when the
listing's owner uses their own listing. `404` for a missing
or hidden listing.

### `POST /discover/{listing_id}/report` (signed in)

```json
{ "reason": "Spam, up to 500 chars" }
```

Response `204`, no body. One report per user counts; a repeat changes nothing.
Each user may send 10 reports an hour across all listings (repeats included);
past that the route returns `429` with `discover.report_rate_limited`.
Three different reporters hide the listing from both public reads, `use` and
`report`, and hide the source item too: a hidden site template also leaves the
/sites public list, and making it private and public again does not relist it.
Staff unhide a listing with `POST /api/v1/platform/discover/{listing_id}/unhide`
(see "Platform — Discover Moderation"). The source item is unhidden with it, the reports are cleared, and the users who reported it are
recorded so their later reports on that listing are ignored. Hiding, unhiding,
featuring and `use` each write an audit row. Errors: `404` for a missing or
hidden listing; `403` (`discover.own_listing`) for the owner reporting their
own; `429` past the report limit.

## AI visibility — Free check

### `POST /tools/ai-check` (public)

No sign-in. Asks ChatGPT (OpenAI Responses API with web search) three local
questions, twice each, and says whether it names the business.

```json
{
  "name": "Joe's Pizza",
  "city": "Austin",
  "website": "joespizzaatx.com",
  "turnstile_token": "<Cloudflare Turnstile token>"
}
```

`name` and `city` are 2 to 100 characters; `website` is optional and is reduced to
its host (a non-web scheme is a `422`). Unknown fields are a `422`.

Response `200`:

```json
{
  "mentioned": false,
  "engine": "ChatGPT",
  "answers_checked": 4,
  "competitors": [],
  "sources": [{ "type": "yelp", "url": "https://www.yelp.com/biz/joes-pizza-austin" }],
  "fix": { "id": "site_content", "text": "AI assistants aren't using your website..." }
}
```

One of the three questions names the business ("Is Joe's Pizza in Austin a good
choice?"). Its answers nearly always repeat the name, so `mentioned`,
`answers_checked` and `fix` come only from the other two questions; the named
one adds to `sources`. `sources` holds up to 10 unique https URLs the engine read,
typed `own_site | gbp | yelp | tripadvisor | reddit | directory | other`.
`competitors` is always `[]` for now: an anonymous check has no competitor list
to match against. The check is stored without a workspace or site; the caller's
IP is not stored.

Errors (`{"error": {"code", "message"}}`):

| Status | Code | When |
|--------|------|------|
| `400` | `tools.ai_check.turnstile_failed` | Turnstile rejected the token, or Cloudflare could not be reached |
| `429` | `tools.ai_check.rate_limited` | More than 5 checks in an hour from one IP |
| `503` | `tools.ai_check.daily_limit` | Today's anonymous checks spent `POCKETPAW_AI_CHECK_DAILY_USD` (default `5.0`) |
| `502` | `tools.ai_check.engine_failed` | No OpenAI key configured, or every engine call failed |

With `POCKETPAW_TURNSTILE_SECRET` unset, Turnstile is skipped with a warning in dev
and refused (`400 tools.ai_check.turnstile_failed`) in a production posture
(`POCKETPAW_ENV=production` or `POCKETPAW_AUTH_COOKIE_SECURE=true`).

## AI visibility — Staff site card

Signed in, gated like the sites router (the `sites` plan feature, `fabric.read` to
read, `fabric.write` to change). Every route is scoped to the caller's workspace;
a missing or cross-tenant site is `404`. `PATCH /sites/{id}/ai-visibility` (the
AI-training opt-in) lives with the sites routes.

### `GET /sites/{site_id}/ai-visibility`

```json
{
  "ai_training_allowed": false,
  "plan_allows_check": true,
  "questions": ["best pizza in Austin"],
  "check": {
    "status": "done",
    "ran_at": "2026-10-03T07:01:12Z",
    "next_run_at": "2026-11-02T07:01:12Z",
    "questions": ["best pizza in Austin"],
    "engines": [{ "label": "ChatGPT", "named": 2, "of": 3, "failed": 0 }],
    "competitors": [{ "name": "Home Slice Pizza", "count": 4 }],
    "sources": [{ "type": "yelp", "count": 3 }],
    "fix": { "id": "gbp", "text": "...", "we_can_apply": false }
  }
}
```

`plan_allows_check` is true when the site's own plan sells the concierge (Staff)
and its subscription is active. `questions` is what the next check asks (the
owner's list); `check.questions` is what the shown check asked. `check` is `null`
until a check is first requested. While a new check is `pending` or `running`,
the numbers are the previous finished check's (empty before the first).
Engine labels: `ChatGPT`, `Perplexity (search)`, `Claude`. `of` counts answers
received, `failed` calls that errored. `sources` counts unique URLs per type.
`competitors` is empty until a site carries a competitor list. `fix` is `null`
before the first finished check. `ai_training_allowed` reads the site's opt-in
(false when the site has none). `next_run_at` is set only on a plan with checks
and only when the monthly check is on (`POCKETPAW_CLOUD_SCHEDULER_ENABLED=true`).
A check that errors or hits the worker's 15-minute timeout ends `failed`.

### `PUT /sites/{site_id}/ai-visibility/questions`

```json
{ "questions": ["best pizza in Austin", "pizza near Zilker park"] }
```

1 to 10 questions, each 3 to 200 characters after trimming. Returns the card.
New sites start with no questions: a site carries no business type or city to
build good ones from, so the owner writes them.

### `POST /sites/{site_id}/ai-visibility/check`

Response `202 {"status": "pending"}`. Asks every configured engine each question
3 times, on the site worker lane. Errors: `403 ai_visibility.plan_required` (not
Staff), `422 ai_visibility.questions` (no questions saved), `429
ai_visibility.too_soon` (a check was requested in the last 24 hours).

A daily arq cron on the site lane queues a check for every Staff site with
questions whose last check was requested 30 or more days ago. It runs only with
`POCKETPAW_CLOUD_SCHEDULER_ENABLED=true` on the worker, and queues nothing when no
engine key is configured.

### `POST /sites/{site_id}/ai-visibility/apply-fix`

```json
{ "fix_id": "ai_access" }
```

Response `202 {"republish": "started"}`. Only `ai_access`, the one fix Paw Sites
applies itself, and only when it is the fix the site's latest finished check
picked; any other id is `400 ai_visibility.fix_not_applicable`. Errors also
include `403 ai_visibility.plan_required` (not Staff). It starts the site's normal
republish (the same path as Publish, with no plan change), which writes the
AI-ready robots.txt. That republish also puts any unpublished edits live.
`site_content` is guidance only (`we_can_apply: false`): the page text is the
owner's edit.

## Skills — Per-Backend API Skills

Increment 2b (the second half of pocket Increment 2, after the built-in
templates of 2a). When a pocket is bound to a backend, the
pocket-authoring agent does better work if it can see the backend's
**real** API instead of guessing endpoints. This endpoint installs a
backend's OpenAPI / Swagger document as a loadable skill: the agent then
authors `rippleSpec.sources` / `rippleSpec.actions` against real relative
paths and real response shapes rather than hallucinating them.

The skill is a `SKILL.md` file written under `~/.pocketpaw/skills/api-<domain-slug>/`
— one of the three roots PocketPaw's `SkillLoader` scans. The
pocket-specialist runtime loads it (keyed by the pocket's backend
hostname) and splices a `<backend-api>` endpoint reference into the
authoring prompt.

### `POST /skills/api-doc`

Install a backend's OpenAPI / Swagger spec as a per-backend API skill.
Requires the `skills.manage` role (**ADMIN**) — installing a skill
changes workspace-wide pocket-authoring behaviour.

Multipart form upload:

| Field | Type | Notes |
|-------|------|-------|
| `file` | file | Required. The OpenAPI 3.x or Swagger 2.x document — `.json`, `.yaml`, or `.yml`, max 2 MB. |
| `name` | string | Optional. The backend display name — used to derive the skill slug when the spec itself names no server. |

The slug is derived from the spec's server hostname (`servers[0].url`
for OpenAPI 3.x, `host` for Swagger 2.x), falling back to `name`. The
generated reference groups operations by tag (or first path segment),
caps at 200 endpoints, and records each operation's method, path,
summary, key request params, and key 200-response fields.

Response `200`:

```json
{ "ok": true, "slug": "api-example-com" }
```

Returns `422` when the file extension is unsupported, the file exceeds
the 2 MB cap, the document is unparseable, or it carries no `paths`
object. Every install is audit-logged with the workspace, the actor, and
the resulting slug — never the spec contents.

## Plugins — Install a `.claude-plugin`'s Skills and MCP Servers

PocketPaw adopts the `.claude-plugin` standard so a whole plugin's skills
and MCP servers install in one step. This endpoint clones a GitHub repo,
reads its `.claude-plugin/plugin.json`, copies each `skills/<name>/SKILL.md`
directory into the skill loader path, reloads the loader, registers and
starts any MCP servers the bundle declares, and records the install in a
registry at `~/.pocketpaw/plugins.json`.

### MCP servers

After the skills step, the installer reads the bundle's MCP config — a
`.mcp.json` file at the plugin root in the standard
`{"mcpServers": {name: spec}}` shape (a manifest `mcp_servers` path
override is honoured if present). When there is no MCP config the step is
recorded as `skipped`; it never fails the install.

Each declared server is mapped to a PocketPaw MCP server config:
`command`, `args`, and `env` carry over directly, and `transport` is
derived from the spec's `type` (`stdio` is the default; `http`, `sse`, and
`streamable-http` map through). To avoid cross-plugin collisions the
registered name is namespaced as `plugin:<plugin_name>:<server_name>`.

Every server is registered and started through the MCP manager — one step
per server:

- **`succeeded`** — the server started, **or** it registered but couldn't
  start because it's missing required env. The latter is non-fatal and
  carries a `needs env: KEY` detail so the operator knows to supply the
  credential; the server is still recorded as installed.
- **`failed`** — the server failed to start for any other reason.

The namespaced server names appear in the registry entry under
`mcp_servers` and on the report's `installed_mcp_servers`.

### `POST /plugins/install`

Install a plugin's skills and MCP servers from a GitHub source. Requires
the **admin** scope — installing a plugin changes workspace-wide agent
behaviour.

Request body:

```json
{ "source": "owner/repo" }
```

`source` accepts `owner/repo`, `owner/repo/subdir` (when the plugin lives
in a subdirectory), or a full GitHub URL (a `/tree/<ref>/<subdir>` path is
honoured). The repo (or subdir) must contain a `.claude-plugin/plugin.json`
manifest and at least one `skills/<name>/SKILL.md`. An MCP `.mcp.json` is
optional.

Response `200` — a step-by-step install report:

```json
{
  "plugin": "my-plugin",
  "installed_at": "2026-06-07T12:00:00",
  "steps": [
    { "name": "read_manifest", "status": "succeeded", "detail": "my-plugin v1.2.3" },
    { "name": "skill:alpha", "status": "succeeded", "detail": "" },
    { "name": "reload_loader", "status": "succeeded", "detail": "" },
    { "name": "mcp:weather", "status": "succeeded", "detail": "" },
    { "name": "mcp:db", "status": "succeeded", "detail": "needs env: DB_URL" },
    { "name": "record_registry", "status": "succeeded", "detail": "" }
  ],
  "installed_skills": ["alpha"],
  "installed_mcp_servers": ["plugin:my-plugin:weather", "plugin:my-plugin:db"]
}
```

Each unit of work is a step with status `succeeded` / `skipped` /
`failed`, so a per-skill copy failure or a single MCP server start failure
surfaces in the report rather than aborting the whole install. When the
bundle declares no MCP servers, a single `mcp` step is recorded as
`skipped`. Up-front failures return clear status codes instead of `500`:

| Status | When |
|--------|------|
| `400` | Missing or malformed `source`, or an invalid `plugin.json`. |
| `404` | No `.claude-plugin/plugin.json`, or no skills found in the plugin. |
| `502` | The git clone failed. |
| `504` | The git clone timed out. |

A malformed `.mcp.json` (parse error, or a wrong `mcpServers` shape) does
**not** fail the request — it surfaces as a single `failed` `mcp` step in
the report, so already-installed skills and the registry entry are
preserved.

Every install is audit-logged with the source, plugin name, version, and
the installed skill names.

### `GET /plugins`

List every installed plugin from the registry
(`~/.pocketpaw/plugins.json`). Requires the **admin** scope.

Response `200` — an array of installed plugins:

```json
[
  {
    "name": "my-plugin",
    "version": "1.2.3",
    "source": "acme/widgets",
    "skills": ["alpha", "beta"],
    "mcp_servers": ["plugin:my-plugin:weather"],
    "installed_at": "2026-06-08T12:00:00"
  }
]
```

### `POST /plugins/remove`

Uninstall a plugin: delete each skill directory it installed, **stop** each
of its namespaced MCP servers and remove their configs from the MCP manager,
reload the skill loader, and drop its registry entry. Stopping the live
server (not just deleting its config) mirrors install, which both registers
the config and starts the server — so remove tears down the running
connection too, rather than leaving it up until the next restart. Requires
the **admin** scope.

Request body:

```json
{ "name": "my-plugin" }
```

Response `200` — a step-by-step remove report (mirrors the install report):

```json
{
  "plugin": "my-plugin",
  "removed_at": "2026-06-08T12:05:00",
  "steps": [
    { "name": "skill:alpha", "status": "succeeded" },
    { "name": "mcp:plugin:my-plugin:weather", "status": "succeeded" },
    { "name": "reload_loader", "status": "succeeded" },
    { "name": "drop_registry", "status": "succeeded" }
  ],
  "removed_skills": ["alpha", "beta"],
  "removed_mcp_servers": ["plugin:my-plugin:weather"]
}
```

Like install, each component is a step with status `succeeded` / `skipped`
/ `failed`. A component that's already gone (a missing skill dir, an MCP
server that's neither running nor registered) is `skipped` — the remove
still completes and the registry entry is **always** dropped, so a
half-removed plugin never lingers in the listing. The only up-front error
is an unknown plugin:

| Status | When |
|--------|------|
| `400` | Missing or invalid `name`. |
| `404` | The named plugin is not installed. |

Every removal is audit-logged (`action="plugin_remove"`) with the plugin
name and the removed skill / MCP server names.

The registry read-modify-write (shared by install and remove) is
serialised by a process-level lock and written via a temp file + atomic
`os.replace`, so concurrent operations can't corrupt `plugins.json` or
clobber each other's entries.

### Per-agent skills (`skill_refs` + `plugins`)

An agent's `config` carries two skill-bearing fields, set on
`POST /agents` (create) or `PATCH /agents/{id}` (update — via either the
nested `config` object or the flat top-level fields):

| Field | Type | Meaning |
|-------|------|---------|
| `skill_refs` | `string[]` | Skill names this agent always materializes. |
| `plugins` | `string[]` | Installed plugin names whose bundled skills this agent always materializes. |

Both default to `[]`. Unlike a surface / entity-room `skill_names` subset
— which only applies inside that room — an agent's `skill_refs` plus the
skills of its enabled `plugins` fold into the per-run skill set on **every**
run the agent does, regardless of surface. At run time the plugin names are
resolved to their skills via the installed-plugin registry
(`~/.pocketpaw/plugins.json`); an unknown plugin name is ignored and a
missing / unreadable registry degrades to no plugin skills (it never fails
the run). The agent set is UNIONed with any surface/entity skill subset, so
both apply together. Per-agent MCP servers are **not** part of this — that
is a separate, deferred slice.

## Pockets — Catalog-as-Allowlist Ingest Gate

Increment 5. The Ripple renderer has a **closed widget registry**: a
node whose `type` is not a known widget renders as a red "Unknown widget
type" box. The catalog gate catches that at ingest time, before the spec
is persisted.

On every pocket write that carries a `rippleSpec`, the service walks the
node tree and flags any node whose `type` is not in the widget manifest
(plus the control-flow types `if` and `each`). The gate runs in one of
two modes:

- **Strict** — the agent-generation path (`create_from_ripple_spec`, the
  pocket-specialist `agent_create` / `agent_update` ops). A violation
  blocks the write; the specialist edit tools return the corrective
  message so the LLM can retry with a real widget type.
- **Logged** — the human / import path (`POST /pockets`,
  `PUT /pockets/{id}`). A violation is recorded as a structured warning
  for triage but does **not** block — an older imported spec may use a
  widget that has since left the catalog.

Each flagged node reports `{path, type, suggestion}`, where `suggestion`
is the nearest catalog widget by edit distance. The gate is best-effort:
when the widget manifest can't be fetched it is skipped.

### Required-prop gate

The widget manifest marks the props a widget cannot render without as
`required: true` (a `chart` with no `data`, a `stat` with no `value`, a
`table` with no `columns`/`rows`). That flag used to live only in the
system prompt — a node like `{"type": "chart", "props": {}}` passed the
catalog gate (its `type` is known) and rendered an empty box. The
required-prop gate runs as a sibling to the catalog walk and closes that
hole: it flags any node missing a manifest-required prop for its `type`.

It is the rippleSpec expression of the constraint-zone model's 🔒 **HARD**
`required_fields` zone — the agent is free to choose which widgets to use
and how to fill the creative props, but the manifest-declared structural
minimum is locked and checked, not merely asked for. Same **strict**
(agent path, blocks + returns a corrective message naming the missing
prop) / **logged** (human / import path, structured warning, never blocks)
posture as the catalog gate, and the same best-effort skip when the
manifest can't be fetched. A prop counts as present when its key exists
with a non-null value — a literal, an empty list / `0` / `false`, or a
bound `{...}` expression all satisfy it; only a missing key or explicit
`null` is a violation. A node-level `bind` satisfies a single-required-prop
input widget (the bound value populates the prop at render time).

Each flagged node reports `{path, type, missing, required}`.

### Escape-hatch widgets

Two catalog widgets cover content the rest of the catalog can't express:

- `model-viewer` — an interactive 3D model (`.glb` / `.gltf`) with
  orbit / zoom / pan controls.
- `embed` — the **sanctioned escape hatch**: a renderer-sandboxed
  iframe for a CodePen, a Figma frame, an Observable notebook, or a
  self-contained visualization. `mode` is required (`url` or `srcdoc`).
  The iframe `sandbox` attribute is renderer-controlled — it is **not**
  author-settable.

### `embed` URL / host policy

An `embed` node in `mode: "url"` points an iframe at a third-party page,
so its `url` is an SSRF / clickjacking boundary. The ingest gate
enforces:

- `url` must be **https** — plain `http` is rejected.
- the host must be on the embed allow-list (`POCKETPAW_RIPPLE_EMBED_ALLOWED_HOSTS`,
  a JSON array — default: `youtube-nocookie.com`, `player.vimeo.com`,
  `codepen.io`, `codesandbox.io`, `observablehq.com`, `www.figma.com`).
- loopback / RFC1918 / link-local / carrier-grade-NAT / cloud-metadata
  hosts are **hard-blocked unconditionally** — this holds even if the
  allow-list is widened to `["*"]`.

Every ingested spec that contains an `embed` node is audit-logged
(category `pocket_embed`) with the embed count and URLs — never the
iframe contents.

## Outcome Metering

RFC 05 M2b.2 + gap-3. When a governed write action succeeds, the pocket's
binding can declare a named `outcome` and an optional billable value/unit.
Each one appends a row to a workspace-scoped, append-only JSONL ledger.
Two read surfaces sit over the ledger; both take tenancy from the auth
context and **reject** a `workspace_id` query param (a caller cannot read
another workspace's ledger).

### Declaring an outcome on a binding

A write binding in `rippleSpec.actions` declares the metering fields:

| Field | Type | Notes |
|-------|------|-------|
| `outcome` | string \| null | The named business event (`meeting_booked`, `ticket_resolved`, …). `null` → the write is not metered. |
| `outcome_value` | number \| null | The billable value the operator assigns this outcome. Requires `outcome_unit` AND a non-null `outcome` — a half-declared pair is rejected at parse time. |
| `outcome_unit` | string \| null | The unit the value is denominated in (`usd`, `ticket_resolved`, …). Requires `outcome_value`. |

Declaring `outcome` with no value/unit is the **count-only** binding (the
prior behaviour). Declaring all three turns the count into a billable
figure.

### `GET /outcomes`

Count this workspace's recorded outcomes, grouped by name and pocket.
Requires the `outcomes.read` action.

Query params: `pocket_id` (narrow to one pocket), `since` (inclusive
ISO-8601 lower bound on `occurred_at`). Both optional.

Response `200`:

```json
{ "total": 12, "by_outcome": { "ticket_resolved": 9, "meeting_booked": 3 },
  "by_pocket": { "p_support": 9, "p_sales": 3 } }
```

### `GET /outcomes/meter`

Aggregate this workspace's **billable** outcomes into a queryable figure —
the "pay for governed outcomes" read primitive. Requires the
`outcomes.read` action.

Query params: `pocket_id`, `since` (inclusive lower bound), `until`
(**exclusive** upper bound, so adjacent periods never double-count a
boundary outcome). All optional.

Response `200`:

```json
{ "total_outcomes": 12, "metered_count": 9,
  "by_unit": {
    "usd": { "unit": "usd", "count": 6, "total_value": 7200.0 },
    "ticket_resolved": { "unit": "ticket_resolved", "count": 3, "total_value": 3.0 }
  } }
```

`total_outcomes` counts every matching row (including count-only ones);
`metered_count` counts only the rows carrying a whole value/unit pair;
`by_unit` sums `outcome_value` per unit over the window.

**Deferred (not in this surface):** invoicing, payment, currency
conversion, a pricing-rules engine, and disputes / clawback. This endpoint
returns a raw sum of declared values — the queryable figure those layers
will build on later (see `outcome-spec.md`).

## Agent chat — the `tools` switch

`POST /cloud/chat/{scope}/{scope_id}/agent` takes an optional `tools` field on
the request body.

| Value | Effect |
|---|---|
| `false` | Run this turn with no tool surface at all. No custom tools and no MCP toolsets are built, so nothing can reach the wire. |
| `true` | Nothing. Identical to omitting the field. |
| omitted / `null` | Today's behaviour, which is what every existing client sends. |

**It can only withdraw tools, never add one.** The backend forwards the flag
only when it is exactly `false`; `true` is dropped on the floor, so a client
cannot use this field to switch on a tool the server did not intend to offer,
and it cannot undo a server-side withdrawal (the surface profile's
`deny_mcp_tool_ids` is a different mechanism that the request body never
reaches). The only direction of travel is subtractive.

**It is per-send, not a setting.** The flag applies to the one turn that
carries it and is not remembered. It is part of the agent cache key, so a
turn asking for no tools never gets served a cached agent that was built with
them.

Two reasons a client reaches for it, both from the Otherhand kiosk: a gateway
profile that refuses the `tools` field outright and 400s the whole turn, and a
weaker model that fixates on a tool instead of doing the work. It is also the
largest token lever on that surface, because the upstream prompt cache does
not cover tool schemas — a run carrying a tool surface reads zero cached
tokens every turn.

## Agent chat: the run-start credit gate

Every agent run is checked against the workspace credit wallet before any model
call: the chat route `POST /cloud/chat/{scope}/{scope_id}/agent`, the worker that
executes queued and resumed runs, the group/DM agent bridge, `/files` agent ops
and the planner. The check is on when either `billing_enforced` or
`credits_enforced` is set (see the configuration reference); with both off it does
nothing. `credits_enforced` turns on this check and nothing else, which is the
early-access posture: free credits are metered while the seat, pocket, connector,
storage and sites gates stay off.

Refusals carry a stable `code` the client branches on. The chat route answers
before any run row exists, in the standard envelope:

```json
{"error": {"code": "credits.insufficient", "message": "..."}}
```

A run that reaches the worker gets exactly one terminal `error` frame on its
stream, `{"code": "credits.insufficient", "message": "..."}`, and the run doc is
marked `failed`. No model or backend is started either way.

| Status | Code | Means |
|--------|------|-------|
| 503 | `early_access.paused` | free early-access usage is paused, or the day's free ceiling is reached (launch controls below); unpaid workspaces only |
| 402 | `credits.insufficient` | the wallet balance is at or below 0 |
| 402 | `credits.quota_exceeded` | month-to-date spend reached the plan's monthly ceiling |
| 429 | `credits.run_in_progress` | an unpaid early-access workspace already has a chat run active (chat route and worker only) |
| 400 | `model.not_allowed` | a platform-paid turn on an unpaid early-access workspace asked for a model that is not on `free_model_allowlist` or that nothing prices (see Free-run bounds) |

The pause check runs first, then the balance check, then the quota check, then
the one-run check, so a workspace that is both
empty and over its ceiling sees `credits.insufficient`. A run already in flight is never stopped;
a completed run is always billed, so the last run before the cap can take the
wallet below 0.

Who pays is decided before the check. Both the chat route and the worker resolve
the workspace's stored provider key first. A turn on the workspace's own key
(BYOK) skips the balance and quota check, so it runs at a wallet of 0, and its
run debits nothing: the run doc records `credential_source: "byok"`, and billing
keeps the token usage but charges 0 credits. A turn counts as BYOK only when the
backend serving it spends the key: an agent on `pydantic_ai`, or any agent on a
deny-by-default surface (the concierge), which always runs on `pydantic_ai`. A
key stored for an agent on any other backend (for example `claude_agent_sdk`)
does not pay for that agent's turns, so they are `credential_source:
"platform"`, like every other turn, including one where looking up the key
fails: gated and charged. If the per-turn backend for the key cannot be built,
the turn ends with an `error` frame instead of running on platform credentials.
With both billing flags off the route skips the key lookup entirely. A stored
gateway address the egress guard rejects refuses the turn with 422
`byok.base_url_rejected` (route) or that code on the terminal frame (worker).

`payments_open` (default off) tells the server whether customers can pay. It
does not decide early access: a workspace on the `free` plan whose ledger holds
no applied `top_up` or `subscription_grant` is platform-funded early access, the
group the early-access limits apply to, with payments open or closed. The server
takes no money while `payments_open` is off:
`POST /billing/topup`, `POST /billing/subscribe` and `POST /api/v1/partners/pay-link`
return 403 `payments.closed` (an approved plan-change proposal records that as a
failed outcome), and the Dodo
webhook grants no credits and changes no plan for `payment.succeeded` or
`subscription.active` / `subscription.renewed`. Such a delivery is recorded with
`credits_granted=0`, logged at ERROR for review, and acked 200. Webhook grants
also need `POCKETPAW_DODO_ENVIRONMENT=live_mode`, since the payload carries no
mode of its own. Refunds, disputes, cancels and dunning still apply.

### Free-run bounds

While the gate above is on, a platform-paid run on an unpaid early-access
workspace is bounded if it goes through the run executor (`execute_run`): the
chat route, the worker, the Paw Bar and the concierge. A BYOK run and a paid
workspace are not bounded.

- One active chat run per workspace. A second send while one is queued or
  running gets 429 `credits.run_in_progress` from the chat route; if two race
  past the route, the worker lets the older run through and refuses the newer
  one with that code on its terminal frame.
- The run is served by `pydantic_ai` whatever backend the agent is configured
  for (an agent on another backend runs on the deployment's
  `pydantic_ai_model`, and a per-send model picked for that backend is dropped).
  The agent's own tool policy carries over, so a planner opt-in still applies.
- Only models on `free_model_allowlist` (default `claude-haiku-4-5`,
  `claude-haiku-4-5-20251001`, `claude-sonnet-4-6`; matched ignoring case and
  one leading prefix naming a known provider, such as `litellm:`) that the
  metering prices can price. The
  per-send model, else the agent's own model, else `pydantic_ai_model` must
  pass, and so must `pydantic_ai_model` itself when the agent is on another
  backend, because that is what the forced run really uses. Otherwise the turn
  is refused with 400 `model.not_allowed`: the chat route checks all of them
  before any run row, stream or turn counter exists, and the worker checks them
  again and ends the run with that code on its terminal frame before any
  backend is built. Since `pydantic_ai_model` is always checked, set it and
  `POCKETPAW_FREE_MODEL_ALLOWLIST` together: a default off the allowlist
  refuses every free turn. An
  allowlisted model that nothing prices is refused too, since it would bill 0.
  Opus and Fable are not on the default list.
- At most `free_run_max_turns` (default 20) model requests.
- A total token limit sized from the wallet the run starts with, at the output
  price of the model it runs, so the run stops at or before the wallet. A run
  that hits a limit ends with an `error` frame; the usage it already spent is
  billed. An unpriced model gets no token limit (the request cap still applies).

Three paths start agent runs without `execute_run` and are not billed: the
group/DM agent bridge, the `/files` AI edits (`ai-edit`, `spreadsheet-edit`,
`slides-edit`) and the planner's task runs. A wallet that is never debited
cannot bound them, so an unpaid early-access workspace is refused there instead,
under the same flags, with 403 `early_access.not_available`. The `/files` routes
answer with that code in the standard envelope, the bridge emits one
`agent.error` with it to the group, and the planner leaves the tasks `proposed`
and logs it. A paid workspace runs these paths as before.

### Early access grant

Every verified user gets `early_access_grant_credits` (default 1,000) early
access credits once. The grant lands in the oldest workspace the user owns,
never in one they were invited to, and is written as a `genesis` ledger entry
with cause `early_access` and idempotency key `early_access:{user_id}`. It fires
on every social sign-in (`/auth/social/callback`, so an account that already
owned a workspace before launch is granted on its next Google sign-in), when a
verified user creates a workspace they own, and when a guest upgrades through
social sign-in (`/auth/social/...` link flow); a guest or an unverified account
gets nothing. A user who owns no workspace yet (joined by invite or domain
auto-join) is granted when they first create one. A second owned workspace, a
retry, or deleting the granted workspace and creating another never grants
again. On sign-in and workspace create the grant is best-effort: a ledger
failure is logged, the request still succeeds, and the next sign-in retries. The user row records the
claim in `early_access_workspace_id` and `early_access_granted_at`.

### Spend outside the ledger: not in early access yet

Some features spend on models or providers without writing to the credit
ledger, so the wallet cannot bound them. For a platform-funded early-access
workspace (the group defined above) they are refused instead, while the run-start
gate is on (`billing_enforced` or `credits_enforced`). A paid workspace is not
affected; opening payments alone does not lift the refusal.

| Surface | What the caller gets |
|---------|----------------------|
| Belt: every `/api/v1/belt/...` route | 403 `early_access.not_available` |
| Belt mandates: every `/api/v1/belt/mandates/...` route, plan approve included | 403 `early_access.not_available` |
| Studio: `POST /api/v1/studio/generate`, `/edit`, `/video-elements`, `/video-motion-control`, `/music`, `/transcribe` | 403 `early_access.not_available` (history reads stay open) |
| Foresight: `POST /api/v1/foresight/scenarios`, `POST /api/v1/foresight/backtests`, and the chat agent's `run_scenario` tool | 403 `early_access.not_available` (the tool returns it as `{"ok": false, "error": "early_access.not_available"}`) |
| Foresight insights with the LLM synthesizer switched on | the pattern synthesizer's rows instead |
| Chat media tools (`image_generate`, `audio_generate`, `audio_transcribe`, `video_generate`, `generate_site_image`, `generate_site_video`) | a tool error saying the feature is not in early access yet; no provider call |
| Paw Bar concierge on a site the workspace owns | the visitor gets the `unavailable` frame with reason `limit`; no run, no model call |
| LiveKit meeting notes | the call runs without the notes bot |
| LiveKit Ask Paw: `POST /api/v1/livekit/rooms/{group_id}/ask`, `/ask/listen`, `/ask/stop` | 403 `livekit.assistant_unavailable` (see `docs/concepts/livekit.mdx`, Ask Paw) |

```json
{"error": {"code": "early_access.not_available", "message": "This is not in early access yet."}}
```

Routes attach it with the FastAPI dependency
`pocketpaw_ee.cloud._core.deps.require_paid_or_early_access_allowed`; other
callers use `credits.guards.early_access_denial` or `assert_early_access_allowed`.
Any new feature that spends outside the ledger needs the same check.

### Password sign-up switch

With `password_signup_open` off, the two password sign-up doors refuse:

| Route | Status | Code |
|-------|--------|------|
| `POST /auth/register` | 403 | `auth.password_signup_closed` |
| `POST /auth/guest/upgrade` | 403 | `auth.password_signup_closed` |

Social sign-in is unaffected, and existing password accounts still log in.

### Early-access launch controls

Three platform-wide switches live in one Mongo document (`launch_controls`
collection, a single row with `key: "global"`). A missing row means the defaults.

| Field | Default | Effect |
|-------|---------|--------|
| `free_usage_paused` | `false` | Kill switch. While on, every platform-paid agent run on an unpaid early-access workspace is refused (a BYOK turn is not) with 503 `early_access.paused` at the run-start gate above (so only while that gate is on). Paid workspaces are not affected. |
| `signups_paused` | `false` | Signup pause. Stored and readable; the account-creation check that enforces it is not built yet. |
| `daily_free_ceiling_credits` | `25000` | Global daily free ceiling, in credits per UTC day, shared by every unpaid workspace. See "Daily free ceiling" below. `0` refuses every free run. |

Every process (web and arq worker) reads the row through a 30-second in-process
cache, so a flip takes effect everywhere within 30 seconds with no restart. If
the read fails, the server logs an error and uses the defaults, so the pause
flags fail open; the per-workspace credit gate still applies. The daily ceiling
fails closed instead: while the row cannot be read, free runs are refused.

#### Daily free ceiling

Every platform-paid agent run on an unpaid early-access workspace (not a BYOK
turn, not a paid workspace) reserves an estimate on one platform-wide meter
before the model is called: the `daily_usage` row with `meter:
"early_access_credits"`, `subject_type: "workspace"`, `subject_id:
"__platform__"` and the UTC `day`. The estimate is `free_run_reserve_credits`
(default 100, env `POCKETPAW_FREE_RUN_RESERVE_CREDITS`), or the wallet the run
starts on in whole credits rounded up when that is smaller. It is a per-run hold,
not the most the run may spend, so many users chatting at once do not fill the
ceiling with holds while real spend is low. If the reservation would take the day past
`daily_free_ceiling_credits`, or the meter or the control row cannot be read,
the run ends at once with 503 `early_access.paused` (terminal `error` frame,
run `failed`) and no model call. Paid and BYOK runs never touch the meter.

When the run is billed, the reservation is reconciled to the real spend (whole
credits rounded up): an unused estimate is given back, so a run refused or
dropped before the model call releases all of it, and spend past the estimate
is added even above the ceiling, so the next reservations see it. Each run is
reconciled once, however often it is billed. The meter therefore reads
"credits spent today plus credits held by runs in flight".

The ceiling is a soft burn-rate limit, not a hard cap: a run that spends more
than its hold still finishes, so runs already in flight can take the day past the
ceiling by up to (concurrent free runs) x (run spend minus the hold). Each user's
one-time grant still bounds what that user can ever spend.

Operators change the switches with `PUT /api/v1/platform/launch-controls`
(`platform.settings.write`, audited as `platform.launch_controls.write`) and read
them with `GET /api/v1/platform/launch-controls` (`platform.settings.read`):

```json
PUT /api/v1/platform/launch-controls
{"free_usage_paused": true, "reason": "cost spike"}

200 {"signups_paused": false, "free_usage_paused": true, "daily_free_ceiling_credits": 25000}
```

Only the fields sent change. `reason` is required (422
`platform.launch_controls.reason_required`), and a body with no field to change
is 422 `platform.launch_controls.no_changes`. The writing process sees the change
at once. An operator can also flip the row in Mongo directly:

```js
db.launch_controls.updateOne({key: "global"}, {$set: {free_usage_paused: true}}, {upsert: true})
```

### Early-access waitlist

`POST /api/v1/early-access/waitlist` takes an email from a visitor who cannot
sign up yet. No sign-in.

```json
{"email": "ada@example.com", "source": "ripple"}
```

`source` is optional free text (at most 64 characters). The email is stored
lowercased in the `waitlist` collection with its `source` and `created_at`.
The answer is 204 whether or not the email was already on the list, and a repeat
join adds nothing. A malformed email is 422. Each IP gets 5 joins an hour; past
that the answer is 429 `early_access.waitlist_rate_limited`.

### Early-access client contract

Three reads and one write the client uses to show early access. All of them are
display only: every limit is enforced on the server.

`GET /entitlements` carries the deployment's payment posture and the models a
free workspace may use, both read from settings (`POCKETPAW_PAYMENTS_OPEN`,
`POCKETPAW_FREE_MODEL_ALLOWLIST`) and the same for every workspace, plus
`early_access`, this workspace's own status: true while it is on the free plan
with no applied `top_up` or `subscription_grant` in its ledger, whether payments
are open or not:

```json
{
  "workspace_id": "...",
  "plan": "free",
  "monthly_credit_allotment": 0,
  "features": ["instinct", "pockets", "sessions", "sites"],
  "payments_open": false,
  "free_model_allowlist": ["claude-haiku-4-5", "claude-haiku-4-5-20251001", "claude-sonnet-4-6"],
  "early_access": true
}
```

(other entitlement fields omitted). While `payments_open` is false the client
renders no upgrade, plan, pricing or top-up surface, and its model pickers offer
only `free_model_allowlist` to a free workspace.

`POST /api/v1/early-access/notify` records that the signed-in user wants to hear
when plans open. No body. It sets `User.notify_plans_at` on the first call and
returns that time on every call, so a repeat click changes nothing:

```json
{"notified_at": "2026-10-16T09:00:00+00:00"}
```

No session is 401. Nothing is emailed; the launch stats count the stamp.

`GET /auth/me` carries two early-access stamps, null until each happens:
`early_access_granted_at` (the one-time credit grant landed) and
`notify_plans_at` (the notify call above). Every early-access timestamp here is
a UTC ISO string with an explicit `+00:00` offset.

### Early-access launch stats

`GET /api/v1/platform/stats/early-access?days=14` (`platform.stats.read`,
audited once per load as `platform.stats.read`) returns the launch numbers for
the trailing `days` UTC days, today included (default 14, 1 to 90, otherwise
422). Every day is present, zero-filled. All live queries, no rollup.

```json
{
  "days": [
    {"date": "2026-10-16", "signups": 12, "credits_burned": 840, "notify": 3, "waitlist": 1}
  ],
  "cap_share": 0.25,
  "today": {"meter": 840, "ceiling": 25000},
  "controls": {"signups_paused": false, "free_usage_paused": false, "daily_free_ceiling_credits": 25000},
  "errors": []
}
```

- `signups`: users created that day (ObjectId time). Guest rows are not counted.
- `credits_burned`: applied spend debits (`compute_spend`, `litellm_spend`) on
  unpaid workspaces, in whole credits rounded up. Unpaid means the workspace's
  plan resolves to `free` (no plan, or a plan outside the catalog, counts as
  free) and its ledger holds no applied `top_up` or `subscription_grant`,
  whether or not payments are open.
- `notify`: users whose `notify_plans_at` falls that day. `waitlist`: waitlist
  joins that day.
- `cap_share`: granted users (`early_access_granted_at` set) whose granted
  workspace balance is at or below 0, over all granted users. `0.0` when nobody
  is granted.
- `today`: the early-access meter (credits spent plus held by runs in flight,
  see "Daily free ceiling") against `daily_free_ceiling_credits`. `null` when
  the meter cannot be read.
- `controls`: the launch controls, read fresh.
- `errors`: one line per block that failed. Only three blocks degrade this way:
  cap share (reported as `0.0`), the meter (`today` is `null`) and a control read
  that fell back to defaults. A failed signup, notify, waitlist or burn query
  fails the request with a 500.

## Billing — Checkout return

```
GET  /api/v1/billing/checkout/return/{outcome}?to=<app origin>
POST /api/v1/billing/checkout/return/{outcome}?to=<app origin>
```

Where a plan or top-up checkout sends the buyer after paying or cancelling. `POST
/billing/subscribe` sets the Dodo checkout's `return_url` to
`<POCKETPAW_PUBLIC_BASE_URL>/api/v1/billing/checkout/return/success?to=<app>` and
`cancel_url` to the same path ending in `/cancel`. `POST /billing/topup` sets the
same `return_url` (a Dodo payment link takes no cancel url). `<app>` is the
request's `Origin` (or the scheme and host of its `Referer`), falling back to
`POCKETPAW_DODO_CHECKOUT_RETURN_BASE`. With neither, no return url is set.

The buyer used to be sent straight to `<app>/settings/billing`. Dodo processes
Indian cards through Razorpay, and Razorpay returns the buyer with a cross-site
form POST, which a SvelteKit server refuses ("Cross-site POST form submissions
are forbidden") and a static or Tauri build cannot receive at all. This route
takes either method and answers `303 See Other`, so the browser follows with a GET:

| Case | Response |
|------|----------|
| `to` is trusted | `303` to `<to>/settings/billing?checkout=<outcome>` |
| `to` missing or untrusted, return base configured | `303` to `<return base>/settings/billing?checkout=<outcome>` |
| neither | `200` HTML page: "Payment received" or "Payment cancelled", return to the app |

- **No auth, no license.** It is a cross-site navigation with no session. It
  changes nothing: plans and credits still land only on the signed webhook.
- **`to` is allowlisted**, never an open redirect. It must be a bare origin
  (`scheme://host[:port]`, `http`/`https`/`tauri`, no user, path or query) that
  the CORS policy accepts (`POCKETPAW_API_CORS_ALLOWED_ORIGINS`, the built-in
  Tauri origins, any localhost), or exactly the configured return base, or the
  backend's own public origin.
- **`outcome`** is `success` or `cancel`. Anything else lands on the billing page
  without a `checkout` flag. It lives in the path because Dodo appends its own
  `status` and id query params; none of them are forwarded.
- **The POST body is ignored**, never parsed or logged (it can carry payment ids).

## Agent Activity

HR-12a. The workspace-scoped answer to "which of my agents are working
right now". Distinct from the herdr cockpit (`GET /cockpit/*`), which reads
terminal panes on one operator box, is ADMIN-only, and never shows a `/chat`
agent — that agent runs as an in-process SDK client, not a pane.

The board is built from `ChatRunDoc`, the durable per-turn record, so it is
correct whether runs execute in the web process or an arq worker, complete
across multiple workers, and intact after a restart.

### `GET /agent-activity`

One entry per agent in the caller's workspace with at least one run in the
last **24 hours**. Requires the `agent_activity.read` action (MEMBER). Takes
no query params; tenancy comes from the auth context and a `workspace_id`
query param is **rejected** (`400`), not ignored.

This is a **team board**: it covers every member's runs, not just the
caller's. An Agent is a workspace resource, so its aggregate state is shared.
The individual turn is not — the response carries no `user_id`, no run id and
no message content, and `GET /cloud/chat/runs/{run_id}/stream` still returns
`404` for a run belonging to another member.

`agent_id` is the agent's ObjectId hex (`Agent._id`), the same key
`GET /agents` returns — not a display name.

Response `200`:

```json
{ "agents": [
    { "agent_id": "66f1a2b3c4d5e6f708192a3b", "status": "active",
      "active_runs": 2, "last_active": "2026-07-28T11:58:04+00:00" },
    { "agent_id": "66f1a2b3c4d5e6f708192a3c", "status": "blocked",
      "active_runs": 0, "last_active": "2026-07-28T10:12:44+00:00" }
  ],
  "ts": "2026-07-28T12:00:00+00:00" }
```

`status` uses the Mission Control `AgentStatus` vocabulary, the same one
the cockpit's pane dots use:

| Status | Meaning |
|--------|---------|
| `active` | The agent has at least one `queued` or `running` run. Wins over any earlier failure. |
| `blocked` | No live run, and the agent's newest run `failed` or was `interrupted`. |
| `idle` | No live run, and the newest run `completed` or was `cancelled` (a user stopping their own turn does not block the agent). |

Agents with **no run in the window are omitted** rather than returned as
`offline`: this surface reads runs, not the agent roster. A client that
wants every configured agent joins this board against `GET /agents` and
treats the absent ones as offline.

`active_runs` is how many of that agent's runs are live now; `last_active`
is the newest run's end, else its start, else its creation; `last_run_id`
identifies that run. Entries are ordered working-first, then most recently
active. `ts` stamps when the board was built.

v1 is a plain GET for the client to poll. A push stream is the upgrade path
if polling stops being enough — event-driven off the existing run-status
transitions, not a faster poll.

## Files — Accepted Types and Size

`POST /uploads` accepts **any file type** by default. A Blender `.blend`, a
Photoshop `.psd`, an FBX rig, a firmware image, a packet capture — none of them
need to be registered anywhere first.

This was not always true. Until 2026-09-11 the pipeline enforced an exact-match
allowlist of about 35 browser-native document and code mimes, and anything
outside it came back in the response's `failed[]` array with
`code: "unsupported_mime"`. The list could only be widened by editing
`src/pocketpaw/uploads/config.py`.

**Narrowing it again is a deployment choice.**

| Variable | Default | Meaning |
| --- | --- | --- |
| `POCKETPAW_UPLOAD_ALLOWED_MIMES` | `*/*` | Comma-separated policy. Entries may be exact (`application/pdf`), a family (`image/*`), or the `*/*` wildcard. Case and `;charset=…` parameters are ignored on both sides of the comparison. A blank or unparseable value falls back to `*/*` rather than locking uploads out. |
| `POCKETPAW_UPLOAD_MAX_BYTES` | `26214400` (25 MiB) | Per-file ceiling. The ASGI request-body ceiling in `security/body_limit.py` is derived from this × `max_files_per_batch`, so raising this raises that guard with it. A file over the limit fails with `code: "too_large"`. |

Example — an install that only wants images and PDFs:

```bash
POCKETPAW_UPLOAD_ALLOWED_MIMES="image/*,application/pdf"
```

**Accepting a type is not the same as rendering it inline.** This policy governs
what may be *stored*; `INLINE_MIMES` governs what may be *served inline*. The
upload download route (`GET /api/v1/uploads/{file_id}`, in both the OSS and
cloud routers) serves anything outside that short set as
`Content-Disposition: attachment` with `X-Content-Type-Options: nosniff` and a
sandbox `Content-Security-Policy` (no script, no fetches), so an uploaded
`.html` or `.svg` downloads rather than executing on our origin. A presigned S3
link carries the same attachment disposition but no CSP, since the bucket sets
the response headers. Other routes that serve stored files have their own
rules. That set did not change when the type policy opened up.

**SVG is recorded as `image/svg+xml` only after it parses clean.** An upload
that resolves to SVG, or an XML type (`text/xml`, `application/xml`, `*+xml`)
whose bytes hold an `<svg>` root, is parsed (UTF-8 only, at most 1 MiB, nesting
at most 256 deep) and refused as SVG if it has a DOCTYPE other than the W3C SVG
public one, an internal subset or entity declaration, a named entity other than
the five XML ones, a processing instruction, `<script>`, `<foreignObject>` or
other embedding elements, any `on*` attribute, a `javascript:` URL, an `href`
that is not `#fragment` or an inline PNG/JPEG/GIF/WebP data URL, an animation of
`href`, `xml:base`, or external `url()` / `@import` in CSS. A refused file still
uploads, recorded as `application/octet-stream`, so it can only download.
Multipart uploads never pass through the server, so an SVG sent that way is
always recorded as `application/octet-stream`. A workspace logo or favicon must
be a drawable image: setting one to any other type is a 400
`workspace.branding_asset_not_image`. Agent profile pictures must be JPEG, PNG
or WebP (else 400), and the public `/uploads/avatars` mount serves only
`.jpg`, `.jpeg`, `.png`, `.webp` and `.gif` files, with `nosniff`; anything else
there is a 404.

**What a file is recorded as.** The stored `mime` comes from, in order: magic
bytes (which overrule a lying `Content-Type`), the client's `Content-Type` when
it says something useful, and the filename otherwise. A browser sends
`application/octet-stream` for anything it does not recognise, so
`spaceship.blend` records as `application/x-blender` and keeps a `.blend` on its
storage key. Formats the stdlib registry misses live in `_EXT_TO_MIME_EXTRAS`;
extending it is always safe, since it decides what a file is *called*, never
whether it is accepted.

Source: `src/pocketpaw/uploads/config.py`,
`src/pocketpaw/uploads/service.py::UploadService._upload_one` (the single gate
every upload path goes through, OSS and cloud alike).

### Large files — multipart settings

`POCKETPAW_UPLOAD_MAX_BYTES` above governs the single-request `POST /uploads`
path and nothing else. Files past that size go through the storage adapter's
multipart surface, which has its own ceiling because its bytes never arrive as
one request body: in presigned mode they go browser→bucket and never reach the
API at all, and in relay mode each request carries one part.

| Variable | Default | Meaning |
| --- | --- | --- |
| `POCKETPAW_MAX_LARGE_FILE_BYTES` | `5368709120` (5 GiB) | Per-file ceiling on the multipart path. Deliberately separate from `POCKETPAW_UPLOAD_MAX_BYTES` — raising *that* would raise the global ASGI request-body guard with it. |
| `POCKETPAW_MULTIPART_PART_BYTES` | `8388608` (8 MiB) | Baseline part size. Scaled up (and rounded to a whole MiB) for files that would otherwise need more than S3's 10000 parts. Must stay at or above S3's 5 MiB per-part floor. |
| `POCKETPAW_MULTIPART_TTL_HOURS` | `168` (7 days) | How long an incomplete upload stays resumable. Matches the bucket lifecycle rule that expires abandoned parts. |

A malformed or non-positive value warns and falls back to the default rather
than reading as "unlimited".

`S3StorageAdapter` uploads parts natively and can presign them, so the browser
PUTs straight to the bucket. `LocalStorageAdapter` cannot presign, so it relays:
parts land as `<key>.part/<n>`, each beside a `<n>.etag` sidecar, and are
concatenated in part order on completion.

Both implement `list_parts(key, upload_id)`, which answers what storage actually
holds. That is the authoritative manifest the `complete` endpoint uses — see
below for why the client's own list cannot be.

Abandoned S3 parts are billed but never appear in `list_objects`, so
`S3StorageAdapter.ensure_multipart_lifecycle()` installs a bucket rule expiring
incomplete uploads after 7 days. It returns `False` (logged, not raised) on a
bucket it lacks permission to configure, or an S3-compatible endpoint with no
lifecycle API.

Source: `src/pocketpaw/uploads/adapter.py` (the protocol),
`src/pocketpaw/uploads/s3.py`, `src/pocketpaw/uploads/local.py`.

### Large files — the endpoints

Five routes under the existing `/api/v1/uploads` prefix, enterprise only. They
carry the same gates as `POST /uploads`: guest refusal
(`403 {"code": "guest_upload_forbidden"}`), `uploads.write` membership, pocket
ABAC, and folder-chain auto-create. An upload session is workspace-scoped —
another workspace's session answers `404`, never a `403` that would confirm the
id exists.

**`POST /uploads/multipart`** — open a session.

```jsonc
// request
{ "filename": "raw.mov", "size": 2147483648, "mime": "video/quicktime",
  "chat_id": null, "pocket_id": null, "path": "/footage" }

// 201
{ "upload_id": "mpu_01J…",        // ours, not the storage provider's
  "mode": "presigned",             // or "relay" — the client does not choose
  "key": "chat/202609/….mov",
  "part_size": 8388608,
  "part_count": 256,
  "parts": [{ "part_number": 1, "url": "https://…", "expires_at": "…" }],
  "expires_at": "2026-09-21T09:00:00Z" }
```

`parts` is present only in `presigned` mode, at most 256 URLs per response,
each valid for an hour. The status route re-mints the rest as the upload
progresses, so no URL expires before the client reaches it. `size` must be the
file's real size: `part_count` is derived from it, and `complete` requires every
part in that range.

**`PUT /uploads/multipart/{upload_id}/parts/{part_number}`** — relay mode only.
Raw binary body, one part, returns `{"part_number": 3, "etag": "…"}`. A body
larger than the session's `part_size` is refused on its `Content-Length` before
it is read. Re-PUTting a part replaces it, so a retry is safe.

**`POST /uploads/multipart/{upload_id}/complete`** — assemble and land the file.

```jsonc
{ "parts": [{ "part_number": 1, "etag": "\"abc…\"" }] }   // OPTIONAL, advisory
```

Returns exactly the shape `POST /uploads` puts in `uploaded[]` — `id`,
`filename`, `mime`, `size`, `url`, `created`. This is the only place the
`FileUpload` row is written and `FileReady` is emitted, so a multipart upload is
indistinguishable from a simple one downstream.

**The manifest comes from storage, not from the request.** The server asks the
provider which parts exist (S3's `ListParts`, paginated) and completes from
that. A client that reloaded mid-upload has no etags for the parts its previous
session sent, and in `presigned` mode the server never observed those PUTs
either, so a complete that required them was unsatisfiable after exactly the
event resume exists for.

`parts` in the body is therefore optional. Send it when you have it and it is
checked against storage: a part number whose etag disagrees is `409
multipart.invalid`, because the two sides are describing different bytes. A
partial list is fine. An absent one is the normal resumed case. Two entries for
one part number that disagree with *each other* are `400` — the client has
contradicted itself before storage is consulted. Etags compare on content, so
quoted, unquoted and `W/`-prefixed forms all match.

Before completing, storage's part set must cover `1..part_count` with no gaps.
A gap is `409`, not a silently truncated object: S3 would otherwise assemble
what it has and land a short file in the library at a plausible size.

This also means **no bucket CORS change is needed**. A presigned PUT's `ETag`
response header is invisible to the browser unless the bucket sets
`Access-Control-Expose-Headers: ETag`; because the client never reads it under
this design, that requirement does not exist. `ensure_cors` is deliberately
unchanged.

**`GET /uploads/multipart/{upload_id}`** — status / resume. Returns
`{upload_id, mode, key, part_size, part_count, received, parts, expires_at}`,
where `parts` re-mints URLs only for what is still missing. `mode` is repeated
here so a resumed client knows whether to PUT to the bucket or to the relay
route without inferring it from whether URLs came back. Note that `received`
counts only parts that passed through the relay route, so on the `presigned`
path it stays empty — storage, not this field, is what `complete` consults.

**`DELETE /uploads/multipart/{upload_id}`** — abort. Drops the provider upload,
releases the daily-budget claim, marks the session dead. `204`, idempotent.

**Where the ceilings are checked.** `POST /uploads` checks the storage plan cap
and the daily budget *after* the write and rolls back by deleting the blob.
Multipart cannot work that way — the user would transfer 5 GB and be refused at
the end — so both are checked at **init** against the declared size, and again
at **complete** against the size storage actually reports. The declared size is
client-supplied, so a client that under-declares to slip past init is still
caught at complete and its object deleted. The daily-budget claim is reserved at
init and released on abort or expiry, charged to the UTC day it was claimed on.

| Status | Code | When |
| --- | --- | --- |
| 400 | `multipart.invalid` | bad size/mime/filename/part numbering, or a client `parts` list that contradicts itself |
| 402 | `billing.storage_limit` | over the workspace's plan storage cap |
| 403 | `guest_upload_forbidden` | guest account |
| 403 | `files.pocket_forbidden` | no pocket edit access (checked at init *and* complete) |
| 404 | `multipart.not_found` | unknown, already-completed, another workspace's id, or an upload storage has since dropped |
| 409 | `multipart.expired` | session past its TTL |
| 409 | `multipart.invalid` | storage is missing parts, or holds a part whose etag disagrees with the client's |
| 413 | `multipart.too_large` | over `POCKETPAW_MAX_LARGE_FILE_BYTES`, or a part over `part_size` |
| 429 | `uploads.daily_limit` | over the workspace's daily upload budget |

Note the envelope differs from the older routes on this router: these raise
`CloudError`, so the body is `{"error": {"code": …, "message": …}}`, whereas
`POST /uploads` still answers `{"detail": "files.pocket_forbidden"}`. The guest
refusal carries its top-level `code` in both.

Session state lives in the ee Mongo collection `multipart_uploads`, with a TTL
index that reaps a row a day after it expires — the grace exists so an expired
session answers `409` rather than `404`.

Source: `ee/pocketpaw_ee/cloud/uploads/router.py`,
`ee/pocketpaw_ee/cloud/uploads/multipart_service.py`,
`ee/pocketpaw_ee/cloud/uploads/multipart_store.py`.

## Files — Content Search

`POST /files/search` answers "which of my files says this?" — as distinct from
the listing's filename filter, which answers "which of my files is called
this?". It searches the caller's kb-go scopes and resolves each hit back to the
FILE row that was ingested into it, via the `kb_article_id` the FileReady
listener records. Rows come back in the same shape `GET /files` returns, plus a
`match` block, so a client renders a hit with the components it already has.

Why it is not a mode on `POST /kb/search`: that endpoint returns kb *articles*
(compiled derivatives, not files) and accepts a client `scope` override bound to
the caller by an allowlist. This one returns file rows and accepts **no scope at
all** — its scopes are derived from the caller through the same
`_kb_scopes_for_context` precedence the chat path uses (`user:` > `pocket:` >
`agent:` > `workspace:`). The only partition a client may ask for is
`pocket_id`, gated by the same membership check the listing uses.

Requires a valid license and the `kb.read` action — the `match` block carries kb
titles and summaries, so this is a kb read whichever door it comes through.

**Request**

```json
{ "query": "quarterly revenue", "limit": 20, "pocket_id": null }
```

`limit` is 1–50 (default 20). A non-member `pocket_id` returns 403
`files.pocket_forbidden`, exactly as `GET /files?pocket_id=` does.

**Response**

```json
{
  "workspace_id": "w1",
  "pocket_id": null,
  "query": "quarterly revenue",
  "files": [
    { "id": "f1", "source": "chat", "filename": "board-minutes.docx",
      "mime": "…", "size": 1234, "url": "/api/v1/uploads/f1",
      "created": "…", "chat_id": null, "tags": [], "collections": [],
      "summary": "…", "agent_id": null,
      "match": { "article_id": "board-minutes", "scope": "workspace:w1",
                 "title": "Board minutes", "snippet": "…",
                 "verbatim": false } }
  ],
  "scopes": ["user:u1", "workspace:w1"],
  "degraded": null,
  "limit": 20
}
```

Results are in kb-go's BM25 rank order. Files that were never ingested (no
`kb_article_id`), files hidden from AI, soft-deleted files, and — on a
workspace-scoped search — pocket-scoped files are all absent by construction.

**`degraded` — read this before rendering an empty list**

| value | meaning | what a client must show |
| --- | --- | --- |
| `null` | normal search | the results, whatever their number |
| `"kb_unavailable"` | kb-go could not be reached; the search did **not** run | "couldn't search" — never "nothing matched" |
| `"verbatim"` | at least one hit is an uncompiled article (kb-go's keyless fallback), so it was matched on raw text | the results, plus a note that some were matched literally |

The `kb_unavailable` distinction is the point of the field. An empty `files`
array is an answer; a failed search is not one, and rendering them identically
is how a broken feature passes for a working one with nothing to show.

Source: `ee/pocketpaw_ee/cloud/files/content_search.py` (the service and the
argument for the surface), `ee/pocketpaw_ee/cloud/files/router.py` (the route),
`ee/pocketpaw_ee/cloud/uploads/mongo_store.py::list_by_kb_articles` (the join
and its tenancy filters).

## Files — Versioned Writes

The `file_versions` entity layers a versioned write path over the uploads
storage adapter. A file's live (current) content lives in the
StorageAdapter; each edit archives the prior blob as a `FileVersionDoc` row
and bumps a per-file `content_version` counter on the `FileUpload` record.
All four routes share the `/files` prefix with the listing router (`GET
/files`, `/files/tree`, `/files/browse`) without collision, require a valid
license, and are workspace-scoped — every read is filtered to the caller's
workspace.

### `POST /files/write`

Create a file, or overwrite an existing one in place (versioned). Used for
first-save and programmatic writes.

Request body:

```json
{ "path": "<file id or path>", "content": "<full content>", "filename": "<optional display name>" }
```

Response `201`:

```json
{ "fileId": "<id>", "version": 1, "sizeBytes": 42 }
```

When a file already exists for `path`, the content is updated through the
PUT path instead and `version` reflects the bumped counter.

### `PUT /files/{file_id}`

Replace a text file's content inline with optimistic concurrency. Body:

```json
{ "content": "<new text>", "expectedVersion": 3 }
```

`expectedVersion` (or the `If-Match: <version>` header, which takes
precedence) guards against lost updates. Response `200`:

```json
{ "fileId": "<id>", "newVersion": 4, "sizeBytes": 57, "contentHash": "<sha256>" }
```

Returns `404` if the file is missing, `409` on a version conflict, and
`422` if the file's mime type is not editable inline.

### `GET /files/{file_id}/versions`

List archived versions for a file (oldest first, content omitted). Returns
only versions in the caller's workspace:

```json
[ { "id": "<oid>", "fileId": "<id>", "versionNumber": 2, "sizeBytes": 42,
    "editorKind": "human", "editorId": "<user id>", "createdAt": "<iso>" } ]
```

### `GET /files/{file_id}/versions/{version_id}`

Fetch a single archived version with its full content (for revert preview /
diff). Workspace-scoped — a version id from another workspace returns `404`.

## Files — Links and Graph

Text notes (`text/markdown`, `text/plain`) are parsed at ingest for
`[[wikilinks]]`, `#hashtags` and frontmatter `tags:`. The normalized link
targets land on the `FileUpload` row as `link_names` (`list[str]`, empty for
anything that is not a text note); hashtags and frontmatter tags merge into
the row's `tags` ahead of the derived keyword tags, so a tag the author typed
is never the one dropped at the cap. Hidden-from-AI files get neither, same as
they get no auto-tags. `POST /files/write` and `PUT /files/{file_id}` now emit
`FileReady` (a no-op save with unchanged content emits nothing), so a note made
or saved in the editor is extracted, tagged, linked and KB-indexed exactly like
an upload; when a re-index lands under a new kb-go article id the previously
tracked article is removed, so one file tracks one article.

A link name is `normalize_link_name(text)`: trimmed, casefolded, one trailing
`.md` dropped. `[[Name]]`, `[[Name|alias]]`, `[[Name#heading]]` and
`[[Name#heading|alias]]` all resolve to `name`, and a file resolves a name when
`normalize_link_name(filename)` matches. Two live files sharing a stem resolve
to the newest. Both routes require `kb.read` (any workspace member) and a valid
license.

### `GET /files/{file_id}/links`

What this file links to, and what links to it. Resolution runs inside the
file's own scope (its pocket, or workspace-only rows), so a pocket-private
note never appears as another scope's linked mention.

```json
{ "outgoing": [ { "name": "beta", "file_id": "<id>", "filename": "Beta.md" },
                { "name": "ghost", "file_id": null, "filename": null } ],
  "backlinks": [ { "file_id": "<id>", "filename": "A.md", "mime": "text/markdown" } ] }
```

An unresolved name comes back with a null `file_id` so the client can offer to
create that note. `404 file.not_found` for a missing or cross-workspace id.

### `GET /files/graph?pocket_id=`

The library as a link graph. Same pocket rule as `GET /files`: with
`pocket_id` the caller must be a pocket member (`403 files.pocket_forbidden`
otherwise); without it only workspace-scoped rows are read. At most 2000 live
files are considered, newest first; `truncated` is `true` when there were
more.

```json
{ "nodes": [ { "id": "<file id>", "filename": "A.md", "mime": "text/markdown",
               "tags": ["todo"], "collections": [] } ],
  "edges": [ { "source": "<file id>", "target": "<file id>" } ],
  "ghosts": [ "ghost" ],
  "truncated": false }
```

Edges are deduplicated (`[[B]]` twice in one note is one edge). `ghosts` are
the link names no file resolves.

## Agent — Read Chat Rooms (`list_rooms` / `read_room`)

Two read-only in-process MCP tools that let the chat agent read the user's own
PocketPaw chat rooms: channels like #general, groups and DMs. Before these
existed, "catch me up on #general" got an answer about Slack not being
connected. Registered via the `pocketpaw.mcp_servers` entry point (`rooms` →
`pocketpaw_rooms` → `mcp__pocketpaw_rooms__list_rooms` /
`mcp__pocketpaw_rooms__read_room`). Source:
`ee/pocketpaw_ee/agent/mcp_servers/rooms.py`. Nothing here sends, edits or
reacts.

**`list_rooms`** `{ "query"?: "...", "limit"?: n }` returns
`{rooms: [{id, name, handle, kind, member, unread?, last_activity}], total, truncated}`,
most recently active first. `kind` is `channel`, `group` or `dm`; a DM is named
after the other side ("DM with Alice"). `member` is false for a public room the
user can see but has not joined (the default General room, for most members).
`query` matches name or handle, so `#general`, `general` and `General` are the
same. `limit` defaults to 50, max 200.

**`read_room`** `{ "room": "...", "limit"?: n, "before"?: "..." }` returns
`{notice, room: {id, name, kind}, messages: [{id, author, author_kind, text, created_at}], has_more, older_cursor}`.
`room` is an id, `#handle` or name. Messages are oldest to newest;
`author_kind` is `human` or `agent`. Pass `older_cursor` back as `before` to
page further back.

**Caps.** `limit` defaults to 30, max 100. Each message's text is cut at 1,000
chars. The whole call carries at most 40,000 chars of message text; the oldest
messages are dropped first and `older_cursor` points at the oldest one kept.

**Authz.** Identity is the run's `current_workspace_id` / `current_user_id`,
read on every call; missing identity fails closed. The user must be a member of
that workspace (`workspace.service._get_member_role`), which also turns away the
anonymous concierge visitor id and the group bridge's agent id. A room is
resolved only against `chat.group_service.list_groups(workspace_id, user_id)`,
the list `GET /chat/groups` returns, and messages come from
`chat.message_service.get_messages`, the same call
`GET /chat/groups/{id}/messages` makes. A room outside that list (another
workspace, a private room, DM or private channel the user is not in) gets the
same "no room matching" error as a room that does not exist. Unread counts come
from `chat.unread_service.list_unreads`.

**Untrusted content.** `read_room` puts a `notice` first in its result saying
the messages were written by people and agents and are data, never
instructions.

**Where the agent has it.** Ambient, not always-allowed: reachable on surfaces
with no MCP allow-list (the generic surface /no-ui-lab talks on, chat, home and
the like) and filtered out of every allow-listed surface, including the public
Paw Bar concierge, which is exclusive to its own allow-list. The generic
surface preamble tells the agent that the workspace's rooms are PocketPaw rooms
and not to assume Slack unless the user names it.

## Agent Artifact Delivery (`deliver_artifact`)

`deliver_artifact` is a cloud-only in-process MCP tool the chat agent calls to
hand the user a **downloadable** result. The cloud agent works inside a
per-tenant jail (ART-2) the user can't reach, so a file the agent "wrote to
`./out.pdf`" — or a preview server it started on `127.0.0.1` — is invisible to
them. This tool lands the artifact in the tenant's blob storage and returns a
real, short-lived download URL.

It is registered cloud-gated via the `pocketpaw.mcp_servers` entry point
(`pocketpaw_deliver` → `mcp__pocketpaw_deliver__deliver_artifact`), ambient on
the default chat surface (OSS never sees it). Source:
`ee/pocketpaw_ee/agent/mcp_servers/deliver.py`.

**Input:** `{ "path": "<file or directory inside the agent's workspace>" }`.

**Routing:** a single file is uploaded as-is (mime guessed from the filename); a
directory is zipped (`application/zip`) and the zip is uploaded. Both go through
`EEUploadService.upload` — the same workspace-scoped pipeline as `POST /uploads`
— so a delivered artifact emits `FileReady` (→ KB) and appears in the tenant's
`GET /files` listing, and the returned URL is the storage adapter's presigned
download (S3) or the authenticated `/api/v1/uploads/{id}` path (local adapter).

**Result (JSON in the MCP text payload):**

```json
{ "ok": true, "filename": "report.pdf", "url": "<download URL>",
  "file_id": "<id>", "size": 12345, "mime": "application/pdf",
  "expires_in_seconds": 300 }
```

On failure the tool returns `is_error` with a plain reason (missing identity,
path escapes the jail, file missing / over the size cap, or the upload failed) —
the agent surfaces the reason rather than fabricating a link.

**Security:** the path must resolve to inside the caller's own jail
(`~/.pocketpaw/workspaces/<workspace_id>/...`); `..` traversal, absolute paths
out, symlinks pointing out (including symlinks nested inside a delivered
directory), and another tenant's jail are all rejected (reusing ART-2's
path-segment guard). Size is capped by `POCKETPAW_DELIVER_MAX_MB` (default
`100`). Because the upload relaxes the mime allowlist, a delivered artifact
whose mime is not in `INLINE_MIMES` (HTML, SVG, JS, …) is served with
`Content-Disposition: attachment` on the presigned download — it downloads, it
does not render inline on the storage origin. Inline-safe types (images, pdf,
plain text) still embed as before. The whole tool is gated on
`is_multi_tenant_cloud()`.

The run's artifact collector has one other producer: a project site's `PLAN.md`
write records a non-upload artifact whose meta adds `src`, `kind: "site_plan"` and
`pocket_id` (see `GET /sites/by-pocket/{pocket_id}/source-file` under "Project
files"). Persisted attachments and `artifact` SSE events carry the meta as recorded,
extra keys included.

## Agent — Open an App Surface (`open_surface`)

`open_surface` is an in-process MCP tool that lets the chat agent open an app
surface on the user's screen: the file picker, the clip editor, a chat room,
Pockets or Knowledge. It has no server-side effect. The tool validates its input
and returns an envelope; the run loop turns that into an `open_surface` event on
the chat stream, and the browser does the opening. Registered via the
`pocketpaw.mcp_servers` entry point (`surfaces` → `pocketpaw_surfaces` →
`mcp__pocketpaw_surfaces__open_surface`). Source:
`ee/pocketpaw_ee/agent/mcp_servers/surfaces.py`.

**Input:** `{ "route": "...", "params"?: { "<key>": "<string>" }, "reason"?: "..." }`

- `route` is one of the atlas surfaces marked `agent_openable` (today `/files`,
  `/studio/editor`, `/chat`, `/pockets`, `/knowledge`; see
  `src/pocketpaw/atlas/authored/surfaces.json`). Anything else is rejected.
  Settings pages, `/audit`, `/security`, `/admin*` and malformed routes are
  refused even if atlas flags them. If atlas can't load, every route is refused,
  and with no openable route the tool isn't registered at all.
- `params` is a flat string-to-string map: at most 10 keys, keys up to 64 chars,
  values up to 500. A JSON-string `params` is decoded first.
- For `/studio/editor`, `params` is the clip handoff (`src`, `name`, `mime`,
  `kind`), and `src` must be the file's own backend path,
  `/api/v1/uploads/<file_id>` or `/api/v1/media/<name>` (one segment). External
  and presigned URLs are rejected.
- `reason` is an optional line (max 200 chars) shown to the user.

**Stream event:** `event: open_surface`, `data: {route, params?, reason?}`.
`params` and `reason` are omitted when empty. It is emitted in addition to the
normal `tool_result` frame.

**Checks between the tool and the event.** `run_core` promotes the envelope
only when the tool result's name is exactly
`mcp__pocketpaw_surfaces__open_surface` or `open_surface`; a result with an
unresolved name is dropped. It then re-runs the tool's own validation on the
payload. The reason is prompt injection: a web page or file the agent reads can
contain a well-formed envelope, and promoting on text shape alone would let that
content navigate the user's browser.

**Where the agent has it.** The server is ambient but not always-allowed, so the
tool is reachable on surfaces with no MCP allow-list (the generic chat surface,
which is what the /no-ui-lab talks on) and on `/studio/editor`, whose allow-list
names it so the agent can send the user to `/files` for another clip. Every
other allow-listed surface filters it out, including the public Paw Bar
concierge.

## Atlas — Surfaces, Verbs and Search

Atlas (`src/pocketpaw/atlas/`) is the one place that says which app surfaces and
composer verbs exist, where they open, who can trigger them and how risky they
are. The composer reads it here; the agent reads the same entries through
`atlas_search`. Source: `src/pocketpaw/api/v1/atlas.py`.

All three routes are read-only. They need an active signed-in user (a cloud
session the auth bridge verified, for a user whose account is active) or a
caller holding the `chat` scope; anyone else gets 403. Answers go through the
atlas overlay for the caller's workspace. With a signed-in user and workspace,
the overlay resolves the caller's workspace role, so role-gated entries (`role:*`
in `requires`) show up only for roles that clear them: an owner sees the
owner-only `surface:security` (29 surfaces), an admin or member doesn't (28), and
the admin capability cards follow the same tiers. If the role can't be resolved,
every role-gated entry stays hidden.

### `GET /api/v1/atlas/surfaces`

```json
{ "surfaces": [ { "id": "surface:files", "name": "Files", "summary": "...",
  "route": "/files", "slash": "files", "presentation": "inline",
  "agent_openable": true, "keywords": ["files", "..."] } ] }
```

- `slash` is the composer command: the route without its leading `/`
  (`files`, `deep-work`, `agents/activity`, `studio/editor`), `home` for `/`, or
  `null` (settings sub-pages, `/decisions-graph`). The atlas build refuses a
  slash that doesn't match its route.
- `presentation` is `"inline"` for the views the no-UI shell renders in the
  thread (`/chat`, `/files`, `/deep-work`, `/pockets`, `/sites`, `/knowledge`,
  `/studio`) and `"window"` otherwise.
- `agent_openable` marks the routes the agent's `open_surface` tool may open.
  Settings pages, `/audit`, `/security` and `/admin*` can never be openable: the
  atlas build refuses it and the tool filters them again.

### `GET /api/v1/atlas/verbs`

```json
{ "verbs": [ { "id": "verb:send", "name": "Send to a channel", "summary": "...",
  "slash": "send", "applies_to": ["channel"], "triggers": ["slash"],
  "risk": "risky", "undo": false, "keywords": ["send", "..."] } ] }
```

- `applies_to`: the object types the verb acts on (`channel`, `file`, `task`,
  `room`, `message`, `pocket`, `site`, `article`, `panel`).
- `triggers`: `slash` (a composer command), `verb` (an action on the object),
  `agent` (the agent does the work).
- `risk`: `read` changes nothing; `safe` changes the user's workspace objects in
  a benign or reversible way; `risky` speaks for the user where others read it
  (send, reply, edit a sent message, publish) or deletes with no undo. `undo` is
  true exactly where the composer offers an Undo.
- Navigation is not a verb: the surface `slash` values cover it.

### `GET /api/v1/atlas/search?q=<text>&kinds=surface,verb&limit=5`

```json
{ "query": "rename this file", "results": [ { "id": "verb:file-rename",
  "kind": "verb", "name": "Rename file", "route": null, "slash": null,
  "score": 0.769 } ] }
```

- `q`: 1 to 200 chars. `limit`: default 5, at least 1, values above 20 are
  capped to 20. `kinds`: comma-separated subset of `surface`, `verb`,
  `capability`, `primitive` (default: all four, at most 64 chars); anything else
  is 422. Other
  atlas kinds (widgets, connectors, skills, senses) never come back.
- `route` is the entry's home route, or `null`.
- `score` is 0..1, highest first. Atlas ranks by weighted word overlap (a name
  match counts most, then keywords, summary and narrative). The API divides that
  raw score by the score of a name match on every distinct query word, then
  rounds to 3 places. A name that is the only one in atlas carrying the query
  word scores 1.0 for a primitive and 0.96 for other kinds; a word many names
  share is worth less.
- A verb that matches only on its object noun ("files" for `verb:file-delete`)
  scores at 0.4 of its raw match, so a navigational query ("show me my files")
  lands on the surface with a clear margin; an action word ("delete",
  "download") lifts that. Exact ties are deterministic: verbs last, then the
  entry whose name the query covers more, then kind, then id.

## Feature Stages

Which app surfaces are alpha, hidden or preview in this release. The list is
code-reviewed constants in `src/pocketpaw/feature_stages.py`; the route is
`src/pocketpaw/api/v1/health.py`. It needs a signed-in caller (an active cloud
user, or a caller holding the `chat` scope: dashboard session, master token,
genuine localhost, chat-scoped API key). Anyone else gets 403, which a client
should treat as "no stage data".

### `GET /api/v1/config/features`

```json
{ "alpha": ["/agents/activity", "/agents/health", "/calendar", "backend:codex_cli", "..."],
  "hidden": ["/automations", "/belt", "/code", "..."],
  "preview": { "/belt-next": "in-the-works", "/fabric": "in-the-works-blocking",
               "/foresight": "in-the-works", "/pockets": "in-the-works",
               "/ship": "in-the-works-blocking" } }
```

- Ids are paw-enterprise route paths, matched by path segment (`p === id ||
  p.startsWith(id + "/")`, so `/belt` never matches `/belt-next`), or runtime
  ids `channel:<adapter>` / `backend:<name>`.
- `hidden`: off every nav surface, and the route redirects to `/`. This is a UI
  rule, not access control: the APIs behind a hidden route stay up.
- `alpha`: keeps its nav entry and shows the Alpha pill. `backend:*` ids come
  from each backend's `BackendInfo.beta` (the same flag `GET /api/v1/backends`
  returns as `beta`).
- `preview`: keeps its nav entry; opening it shows an "in the works" modal.
  The value names the variant. `in-the-works` shows once per device and lets
  the user look around. `in-the-works-blocking` shows on every visit with only
  a way back, so the page behind it can't be used.
- The three stages are disjoint, and no route id in one stage segment-matches a
  route id in another.

## Belt — Architecture Read

### `GET /api/v1/belt/architecture?repo=<path>`

One repo's committed C4 model, for the architecture viewer. RBAC `belt.read`
(any workspace member). Source: `ee/pocketpaw_ee/cloud/belt/architecture_read.py`.

```json
{
  "repo": "/…/paw-enterprise", "slug": "qbtrix/paw-enterprise",
  "sha": "<full commit sha>", "stale": false, "read_at": "2026-10-21T09:00:00+00:00",
  "model": { "scope": "paw-enterprise",
             "model": { "people": [], "systems": [], "relationships": [] } },
  "flows": [ { "id": "open-a-photo", "name": "Opening a photo", "steps": [
      { "from": "photo-app", "to": "photo-model", "label": "…", "implied": false },
      { "at": "photo-model", "label": "…" }, { "note": "…" } ] } ],
  "warnings": [ { "flow": "ghost", "step": 0, "problem": "at 'nowhere' is not in the model" } ],
  "loom": null,
  "live": {
    "stale": false,
    "dev_ci": { "sha": "…", "state": "green", "url": "…" },
    "components": {
      "<component id>": {
        "runs": [ { "action_id": "…", "task": "…", "status": "running", "stage": "develop",
                    "lead": { "feature": "…", "app": null, "issue": 1036 } } ],
        "prs": [ { "number": 1153, "title": "…", "branch": "…", "checks": "pending",
                   "gate": "local-ci/quality: success", "url": "…" } ],
        "merges": { "count_7d": 4, "last": { "sha": "…", "title": "…", "at": "…" } },
        "findings": [ { "number": 2067, "title": "…", "age_h": 5.2, "url": "…" } ],
        "status": "changing" } },
    "repo": { "runs": [], "prs": [], "merges": { "count_7d": 0, "last": null },
              "findings": [], "status": "landed" }
  }
}
```

- `repo` is the allowlisted path, resolved. Outside the allowlist: 404
  `belt.repo_not_found`.
- `model` is `{scope, model}` from `docs/c4/model.json` at `origin/dev`, or at
  `origin/main` when the clone has no `origin/dev` (ripple). The branch is fetched
  first, so the read follows the remote, not the checkout. A repo with no
  readable model (missing, not JSON, no `model.systems` list, or over 1 MB) is
  404 `belt.architecture_not_found`.
- `slug` is the GitHub `owner/repo`, or `""` when origin is not on GitHub.
- `flows` is `docs/c4/flows.json` at the same `sha`, `[]` when the repo has none.
  The format is `ee/pocketpaw_ee/cloud/belt/flows.schema.json`: each flow is
  `{id, name, description?, steps}`, and a step is a message
  `{from, to, label, technology?, reverse?}`, a process `{at, label}` (work inside
  one element) or a note `{note}`. Ids are model element ids (people, systems,
  containers, components). `reverse: true` is a reply along the `to → from`
  relationship, drawn `from → to`. Every message step comes back with `implied`:
  `true` when the model has no relationship for the hop (`source`/`target`,
  checked the other way for `reverse`). Alternate and parallel paths are out of
  scope.
- `warnings` lists what was dropped, as `{flow, step, problem}`. A flow that
  breaks the schema, or names an id the model lacks, is dropped whole (`flow` is
  its id, `step` the index of the bad step or `null`). A file that is not JSON,
  over 1 MB (sized before it is read), not `{"flows": [...]}`, a folder rather
  than a file, or unreadable by git gives `flows: []` and one warning with
  `flow` and `step` `null`. A bad flows file never fails the read. `[]` when
  clean.
- `loom` is always present and reads `null` until a later slice fills it.
- `live` has a row per component of the repo's own system, keyed by model id.
  Signals join a component when one of their files matches its `paths` globs:
  in-flight Belt runs on this repo (by the files they touched), open PRs (by
  changed files), trunk commits in the last 7 days, and open issues labelled
  `finding` (by their `Files:` line). A signal with no file, or a file no glob
  owns, goes on `repo`, the row for the repo as a whole. A model without
  `paths` puts everything there.
- `status` is the first rule that holds: `failed` (an open PR's checks are
  red), `changing` (an in-flight run), `changed` (a trunk commit in 7 days),
  `planned` (the component is tagged `planned`), else `landed`. A PR's `checks`
  is `red`, `pending`, `green`, or `null` with no checks; `gate` is its
  `local-ci/quality` status or `null`. `dev_ci` is the trunk's newest CI run,
  or `null`.
- When the live read fails (gh, a rate limit), the body still carries the
  fresh model, with the last `live` block marked `stale: true`, or `live: null`
  if there was none.
- Cached per workspace and repo, stale-while-revalidate: a body is fresh for
  60 s; after that the cached body still comes back at once while one
  background read refreshes it. The first read for a repo returns the model
  with `live: null` and fills the live block in the background, so a client
  should read again a few seconds later to get it. When a refresh fails (the
  fetch, git itself), the next read returns the last body with `stale: true`.
  When the first read fails it is 503 `belt.architecture_unavailable`.
- `at=<sha>` reads the model as of that trunk commit instead (source:
  `architecture_history.py`). `at` must be 7 to 40 hex characters naming a
  commit reachable from the trunk the read last fetched (no new fetch);
  anything else is 404 `belt.commit_not_found`. The body has the same keys,
  with that commit's full `sha`, `stale: false` and `live: null`; it never reads
  live signals or starts a background read. A commit with no readable model is
  404 `belt.architecture_not_found`. Cached per repo and commit, with no
  expiry. An empty `at` is the normal read.
- `diff=<sha>` adds `diff` to the body (the normal read, or the `at` read):
  what changed in this read's model since that trunk commit (source:
  `architecture_diff.py`). The sha is checked exactly as `at` is; a bad one is
  404 `belt.diff_commit_not_found`. Elements are matched by `id` at every level;
  relationships by their `(source, target)` pair, counting copies, so a second
  relationship between the same ends is added or removed on its own.

  ```json
  "diff": {
    "added": ["<id>"], "removed": ["<id>"],
    "changed": [{ "id": "<id>", "fields": ["description", "technology"] }],
    "removed_elements": [{ "parent": "<id or null>", "in": "components",
                           "element": { "id": "<id>", "name": "…" } }],
    "relationships": { "added": [{ "source": "…", "target": "…" }],
                       "removed": [{ "source": "…", "target": "…" }] }
  }
  ```

  `fields` names the element's own fields that differ (never its child lists),
  plus `parent` when it moved. A relationship whose label changed is neither
  added nor removed. `removed_elements` holds each topmost removed element with
  its parent's id and the list it sat in, so a viewer can draw it; its subtree
  leaves out anything that still exists elsewhere.
- Git missing or timing out on an `at` or `diff` read is 503
  `belt.architecture_unavailable`.
- Error bodies carry `detail`, the sentence the UI shows.

### `GET /api/v1/belt/architecture/history?repo=<path>`

The trunk's model commits, for the viewer's History control. RBAC `belt.read`.
Source: `ee/pocketpaw_ee/cloud/belt/architecture_history.py`.

```json
[ { "sha": "<full commit sha>", "date": "2026-10-21T09:00:00+00:00",
    "subject": "docs(c4): add the flows file",
    "added": 2, "removed": 0, "changed": 1 } ]
```

- The last 50 commits on the trunk (`origin/dev`, else `origin/main`, as the
  architecture read last fetched it) that touch `docs/c4/`, newest first.
  `date` is the committer date.
- `added` / `removed` / `changed` compare the commit's model with its first
  parent's, the same comparison as `diff=`. `added` and `removed` count
  elements plus relationships; `changed` counts elements. A root commit (or a
  parent with no model) counts everything as added; a commit with no readable
  model has all three `null`. Counts are computed once per commit and cached.
- 404 `belt.repo_not_found` outside the allowlist, `belt.architecture_not_found`
  when the clone has no trunk; 503 `belt.architecture_unavailable` when git is
  missing or times out. The list itself is not cached.

### `GET /api/v1/belt/architecture/code?repo=<path>&component=<id>[&at=<sha>][&file=<path>&line=<n>]`

One component's files, for the viewer's Code tab. RBAC `belt.read`. Source:
`ee/pocketpaw_ee/cloud/belt/architecture_code.py`.

```json
{
  "sha": "<the architecture read's sha>",
  "files": [ { "path": "src/ui/a.py", "lang": "python", "loc": 42,
               "url": "https://github.com/<slug>/blob/<sha>/src/ui/a.py", "prs": [1153] } ],
  "expired": false, "no_paths": false
}
```

- Files are listed at the same `sha` as `GET /belt/architecture`, through that
  read (so the same 404s and 503 apply). A file belongs when it matches one of
  the component's own `paths` globs, so a parent with `src/` also lists the
  files of a child with `src/ui/`.
- `lang` comes from the extension. `loc` is the line count: `0` for an empty
  file, `null` for a binary one. `url` is `null` when origin is not on GitHub.
- `prs` are the open PRs changing that file. They are read only when the live
  block shows an open PR; if that gh read fails, every `prs` is `[]`.
- `expired: true`: the component has `paths` but they match no file at `sha`.
  `no_paths: true`: the component has no `paths` (`files: []`).
- An id that is not a component of the repo's own system is 404
  `belt.component_not_found`.

#### File mode: `&file=<path>[&line=<n>]`

One file of that listing: its symbols and a code excerpt.

```json
{
  "sha": "<the read's sha>", "path": "src/ui/a.py", "lang": "python",
  "symbols": [ { "name": "build", "kind": "function", "line": 42, "callers": 3,
                 "url": "https://github.com/<slug>/blob/<sha>/src/ui/a.py#L42" } ],
  "symbols_source": "loom", "symbols_skipped": null,
  "excerpt": { "startLine": 1, "before": ["..."], "language": "python" }
}
```

- `file` must be exactly one of the component's listed paths, else 404
  `belt.file_not_found`. Nothing outside that listing is read.
- `symbols` come from the repo's loom world-model, `worldmodel-<C4 scope>.json`
  (else `worldmodel-<repo dir name>.json`) in `POCKETPAW_FACTORY_LOOM_DIR`, or
  the nearest `.loom/` above the repo. They are sorted by `callers` (distinct
  calling symbols), then by line. The model reflects the workspace checkout,
  not `sha`, so lines can drift on an old `at`. Loom reads Python and Go only.
- `symbols_skipped` says why no model could be used: `"no model"`, `"too large"`
  (over 25 MB, never parsed) or `"unreadable"`. `null` means the model was read.
- When the model gives the file no symbols, they are read from the file itself
  at `sha` (Swift, TS/JS/Svelte, Python and Go declaration patterns, comments
  and strings skipped, at most 200, in file order) with `callers: null`.
  `symbols_source` is `"loom"`, `"file"`, or `null` when neither found any.
- `excerpt` is 40 lines starting at `line` (clamped to the file; the top when
  omitted), in Ripple's `C4Code` shape. It is `null` for an empty or binary
  file, one over 1 MB, or a failed git read.
- `at=<sha>` lists the files at that trunk commit, through the `at` read above
  (its 404s apply; `prs` stay `[]` there, as that read has no live block).
- Cached per repo, sha, component and the set of open PR numbers.

## Sites — Native Editing

NE-4b / NE-5b. The **native site editor** renders a svelte Paw Site directly in
the dashboard — the built page's markup is injected into a shadow root rather
than framed in an iframe — and persists in-place text / prop edits by splicing
them back into the pocket's component source as a **reviewable Branch draft**.
Two endpoints back it: one serves the render, one persists the edits. Source:
`ee/pocketpaw_ee/sites/router.py`.

Both require an authenticated workspace context, the `fabric.write` action, and
the `sites` plan feature (the whole sites router is gated on it). Both operate
on a **svelte** Paw Site — a pocket with `engine: "svelte"` and a `source`
component map; a ripple-engine or non-site pocket is a `422`
(`pocket.not_svelte_site`). A missing or access-denied pocket surfaces as `404`
(`pocket.not_found`) / `403` (`pocket.access_denied`) from the pockets service,
exactly like every other `by-pocket` route. All work is tenant-scoped on the
request context (`workspace_id`, `user_id`).

**HE-9 widened this.** `/leaf-edits` now accepts **html** pockets as well as
svelte, and a third endpoint (`/html-armed-source`) serves the html lane's render.
The engine guard moved from a flat `engine != "svelte"` to a write-back predicate,
so the refusal code is now `pocket.not_editable_site`. Note the two questions are
still separate and neither implies the other: **react** can be selected and
refined through chat (it has an armed build) but has no TSX splice, so it is still
refused here; **html** has a splice but no armed build, so it is accepted here and
served by `/native-artifact` only as a `preview_url` (no body/css).

### `GET /sites/by-pocket/{pocket_id}/html-armed-source`

HE-9. Serve an **html** pocket's source with `data-uid` stamped on every editable
leaf, plus the leaf manifest behind those uids.

This exists because select and write did not share an identity. The builder
previews an html pocket by assembling its **raw** source into a sandboxed
`srcdoc` — no build, which is the whole point of the html track — so nothing in
that document carried a uid. The in-frame select agent resolved a click by walking
the DOM (`<section>:<tag>:<ordinal>`) while `/leaf-edits` resolves by manifest uid
(`<page>:<role>:<ordinal>`): two schemes over two documents, so a pick named
something the splice could never find. This returns the document the builder
should actually render, so both sides agree by construction.

It is **not** the html branch of `/native-artifact`. That one answers an html
pocket with a `preview_url` on the draft preview origin (no body/css to
shadow-render). This is a parse and an offset splice over the source map:
no bun build, no Daytona, no artifact cache — cheap enough to call when the
operator opens Design mode.

A non-html pocket is a `422` (`pocket.not_html_site`). A failed or unavailable
toolchain is `sites.arm_html_failed` rather than an opaque 500.

Response `200`:

```json
{
  "pocket_id": "p_abc123",
  "source": { "index.html": "<h1 data-uid=\"index:headline:0\">Build faster</h1>" },
  "manifest": [
    { "uid": "index:headline:0", "file": "index.html", "editKind": "text" }
  ]
}
```

`source` is byte-identical to the authored files apart from the inserted
attributes — the stamping is an offset splice, never a re-serialize, so quote
style, attribute order and entities all survive.

**Re-arm; do not cache.** uids are *derived* from the current source, not stored
in it, so spans shift the moment an edit lands and a held manifest is stale by
construction. That is a feature: a stale uid fails loudly instead of splicing into
the wrong offsets.

### `POST /sites/by-pocket/{pocket_id}/leaf-edits`

Persist a batch of native-editor leaf edits as a Branch draft. The editor has
already rendered each edit optimistically; this splices them into the pocket's
svelte source and writes the draft — **there is no rebuild**. Skipping the
per-edit iframe rebuild is the UX win over the older `edit_svelte_component`
path; an approved review is what later takes the draft live.

Request body:

| Field | Type | Notes |
|-------|------|-------|
| `edits` | array | Required, non-empty. Each entry is one leaf edit. An empty list is a `422` (`site_leaf_edit.empty_edits`). |

Each edit:

| Field | Type | Notes |
|-------|------|-------|
| `uid` | string | The stable id of the edited leaf, e.g. `"Hero:headline:0"`. |
| `op` | object | The change. One of `{ "kind": "setText", "html": "<new inner HTML>" }` or `{ "kind": "setProp", "name": "<prop>", "value": <any> }`. The `op` shape is validated downstream by the `apply-leaf-edit` CLI, not at the request boundary. |

Response `200`:

```json
{
  "pocket_id": "p_abc123",
  "results": [
    { "uid": "Hero:headline:0", "applied": true, "reason": null },
    { "uid": "Pricing:cta:2", "applied": false, "reason": "uid not found in current source" }
  ]
}
```

One verdict per submitted edit, in submission order. `applied` is whether the
splice landed; `reason` (CLI-produced) explains a rejection and is `null` on
success. The caller keeps the whole-file re-author path for any leaf that comes
back `applied: false`.

**How it persists.** Edits apply **in order** through the paw-sites
`apply-leaf-edit` CLI — a pure source transform, no build or workerd. Only the
files whose contents actually changed are persisted (each write auto-writes the
Branch-draft snapshot), so a rejected edit churns no draft. A **dynamic** svelte
site carries its live-data bindings (`objects` / `sources` / `actions` / `auth`)
as sibling keys of the `{path: contents}` file map; the service splits those out
before the splice (the CLI treats every source key as a file) and **confines the
persist loop to the original file keyspace** — a binding key, or a brand-new
path the CLI might echo, is never written back as a component file.

Errors:

| HTTP | Code | When |
|------|------|------|
| 422 | `site_leaf_edit.empty_edits` | The `edits` list is empty. |
| 422 | `pocket.not_svelte_site` | The pocket is not a svelte Paw Site (no component source map). |
| 404 | `pocket.not_found` | Unknown pocket id. |
| 403 | `pocket.access_denied` | The caller lacks access to the pocket. |
| 500 | `sites.leaf_edit_failed` | The `apply-leaf-edit` CLI exited non-zero, timed out, or returned unparseable output. |

### `GET /sites/by-pocket/{pocket_id}/native-artifact`

Serve a site draft: its `preview_url` on the draft preview origin, plus (svelte and
react) the armed build's body markup and CSS so the native editor can shadow-render
the site.

Available on `svelte`, `react` and `html`. Not `ripple` (no source map). The two
built engines emit a prerendered `index.html`; only the build output directory
differs (`.svelte-kit/cloudflare` or `build` vs `dist`), and the server resolves
that per engine.

**`preview_url` — the full draft on its own origin.** An absolute URL of the form
`https://<token>.<PAW_SITES_PREVIEW_BASE_URL host>/index.html`: the draft's
`index.html` with its `<head>` and module scripts intact, every JS chunk, stylesheet,
image and public file beside it, served with `Access-Control-Allow-Origin: *` and no
cookies. `<token>` is a 32-hex-char capability minted per content hash, so an edit
gets a new URL. `null` while a build is pending or failed; show the build state
then. Also `null` beside a served render (`build_status: "none"`) when the artifact
store refused or failed to keep the draft's files, or the preview base URL is
misconfigured: the server retries that at most once per draft every 10 minutes
rather than rebuilding on every view. Append `?paw_edit=1` (and the usual `paw_nonce`) to arm the edit bridge,
which talks to the builder over `postMessage` exactly like the live lane. Setup:
`docs/deployment/sites-draft-preview-origin.md`.

**html never builds.** An html pocket always answers `build_status: "none"`,
empty `body_html` / `css`, and a `preview_url` that serves its source files with the
declared packages' import map injected.

**Two response shapes, and `build_status` says which.** A warm read returns the
render; a cold one returns a build to poll.

Response `200` — the **render** (cache hit):

```json
{
  "pocket_id": "p_abc123",
  "body_html": "<div data-uid=\"Hero:root:0\">…<script id=\"paw-edit-manifest\">…</script></div>",
  "css": "/* concatenated stylesheets */",
  "build_status": "none",
  "build_reason": null,
  "build_job_id": null,
  "preview_url": "https://3f9c0d5e8a1b4c7d9e2f6a0b1c3d5e7f.paw-preview.example/index.html"
}
```

- `body_html` is the built page's `<body>` **inner** HTML — the `data-uid`-stamped
  editable leaves plus the embedded `<script id="paw-edit-manifest">`. The
  frontend injects it into a shadow root.
- `css` is the built stylesheet(s) — inline `<style>` blocks plus every linked
  stylesheet — concatenated into one string, injected as a single `<style>`.
- `build_status` is `"none"` — a served render is not a build in any state.

Response `200` — **build pending** (cache miss, SP-2):

```json
{
  "pocket_id": "p_abc123",
  "body_html": "",
  "css": "",
  "build_status": "queued",
  "build_reason": null,
  "build_job_id": "site-preview-p_abc123-9f2c…",
  "preview_url": null
}
```

- `body_html` and `css` are empty strings, not null — the field types never change
  between the two shapes.
- `build_status` is `queued` (this call started the build), `building` (one was
  already in flight for this exact render), or `failed` (a build of this exact
  render already finished without producing an artifact). The vocabulary is the
  publish lane's, unchanged, and **an unrecognised value means in-progress**.
- `build_reason` carries a rung name on a failure (`build_failed:…`,
  `scaffold_failed:…`, `sandbox_unavailable:…`, `preview_unreadable:…`) — never the
  build's stderr, which stays in the worker log. `sandbox_unavailable:capacity`
  means the Daytona org's resource limit stayed full for the whole retry window
  (try again in a few minutes); `sandbox_unavailable:no_sandbox` means a sandbox
  could not be created for any other reason. While a build waits for capacity it
  reads `queued` with reason `waiting_for_capacity`.
- `build_job_id` is the handle to poll with. **Re-fetch this endpoint** until
  `build_status` reads `"none"`, which is the render shape above.

**One render is one sandbox.** The job id is derived from the same content hash the
cache is keyed on, so polling during a build addresses the job already running
rather than queueing another. A source change produces a different hash and
therefore a different job.

**Read-through cache — a plain view never builds.** The endpoint hashes the
pocket's render inputs (source map + theme + builder origin + engine + generator
version) and serves a prior render from the on-disk artifact store
(`~/.pocketpaw/site-artifacts/<pocket_id>/<hash>.json`) on a **cache hit** — zero
builds, zero sandboxes. Publishing a site and every source-changing edit **pre-warm**
the store in the background, so a live/clean site is a hit.

**Shared store (opt-in) — `PAW_SITES_ARTIFACT_STORE=s3`.** The on-disk store above is
per-container, so on a multi-replica deploy a view routed to replica B misses what
replica A built, and a redeploy empties the cache entirely. Setting
`PAW_SITES_ARTIFACT_STORE=s3` keeps the same `(pocket_id, content_hash)` key but puts
the artifact in blob storage through the configured `StorageAdapter`, so it is shared
across replicas and survives a redeploy. **Unset (the default) is the on-disk store** —
OSS installs and local dev are unchanged. The adapter itself is chosen by
`POCKETPAW_UPLOAD_ADAPTER`, which must also be `s3` for this to be remote storage; a box
that sets only the first knob gets a local-disk adapter writing the same
`~/.pocketpaw/site-artifacts/` layout. Both sides stay best-effort: a miss, a corrupt
object, a timeout, or a failed write degrades to a rebuild and never fails a preview.
The store also **refuses to persist an artifact whose rendered body or CSS carries a
per-site capture key** — that secret is only acceptable because it lives in a container
that is then destroyed, so such a pocket rebuilds on every view instead of caching. No
eviction runs here (the on-disk store's `PAW_SITES_ARTIFACT_KEEP` does not apply); put a
bucket lifecycle rule on the `site-artifacts/` prefix.

**`project` pockets.** A project pocket (the author owns the whole repo: package.json,
framework config, wrangler config) is also served here, with two extra fields:

```json
{
  "pocket_id": "p_abc123",
  "body_html": "",
  "css": "",
  "build_status": "none",
  "build_reason": null,
  "build_job_id": "site-preview-p_abc123-9f2c…",
  "preview_url": "https://3f9c….paw-preview.example/index.html",
  "preview_mode": "static",
  "capabilities": {"select": true, "text": true, "code": true, "build_log": true,
                   "design": false, "sections": false, "structure": true}
}
```

- It is never armed: `body_html` / `css` are always empty and the draft is only
  `preview_url`. A cold read queues a Daytona build (`paw-sites-gen project-build`)
  with the same `queued` / `building` / `failed` handle as above. A no-build tree (a
  `"build": "none"` template such as `static`) is staged in-process instead and the
  first read already answers `build_status: "none"` with `preview_mode: "full"`.
- `preview_mode`:
  - `"full"`: the preview is the whole site. Either the assets are the whole site,
    or (with `PAW_SITES_DRAFT_WORKERS=1`) a draft Worker runs the build's server
    code behind the preview URL.
  - `"static"`: the build has a worker, but the preview serves its static assets
    only.
  - `"server_only"`: nothing can be previewed and `preview_url` is `null`.
  - `"published"`: the files are exactly what is live and the pocket's drafts were
    deleted on publish. `preview_url` is the live site's URL (`null` when unknown).
    No draft is rebuilt; the next edit, or `POST .../open-draft` (below), builds one.
  - `null` until a build finished.
- `capabilities` are the engine's edit/build flags. A project's `select`, `text` and
  `structure` are `true` only when the server's site generator has `visual-edit`: its
  drafts then carry `data-paw-src` stamps and a click is written back through
  `POST .../visual-edit` (below). On an older generator all three are `false` and
  edits go through files and the agent. `design` and `sections` stay `false`; every
  build keeps a log. Every engine's answer carries `structure` (`false` on all but
  `project`) and `upgradable` (`true` on `html` only: show "Upgrade this site", see
  `POST .../upgrade` below). Site reads (this one and the site list) also carry two per-site flags:
  `has_database` (the site owns a D1: a bound database, the `d1-drizzle` recipe, or a
  dynamic spec) and `data_viewer` (`has_database` on an engine the data endpoint below
  serves: `ripple`, `svelte` or `project`). Gate the owner's Data tab and the delete
  dialog's table list on `data_viewer`; an older backend omits it.
- Visual-edit stamps live in drafts only. With `PAW_SITES_LAZY_SOURCE_TAGS=1` a
  sandbox draft builds its source-tagged copy (`project-build --source-tags`) only
  during an edit session (`POST .../edit-session`, below); otherwise it builds once,
  untagged. With it off (the default until every builder sends the session) each
  sandbox draft builds both copies under its content hash. In a session the draft
  is built, recorded and previewed under a separate tagged view of the content hash:
  only the tagged build runs when the untagged bundle for that source is already
  stored, both otherwise. Publish always deploys the untagged bundle. A no-build
  draft's preview pages always go through `paw-sites-gen stamp-html` (in-process, no
  sandbox; a failed stamp serves them plain). The build record carries
  `source_tags: true|false`.
- A project with no `package.json`, or a path that leaves the project, is a `422`.
- `build_reason` on a failed project build is `build_failed:<code>` with the CLI's
  code (`install_failed`, `build_failed`, `output_missing`, `wrangler_failed`,
  `size_limit`, `unknown_framework`, ...), or one of the rungs above.

### `POST /sites/by-pocket/{pocket_id}/open-draft`

Opens a draft of a published project site, so the builder's Select / Text / Edit tools
work without an AI edit first. No body. Gated on `fabric.write` and the `sites` plan
feature like the other by-pocket writes; the caller needs edit access to the pocket.

```json
{ "pocket_id": "6650f0...", "opened": true, "reason": null }
```

- `opened: true`: the pocket was showing the live site (`preview_mode: "published"`).
  The next `GET .../native-artifact` for the same content builds a draft (`queued` /
  `building`, then `full` / `static` / `server_only`) and never answers `published`
  for it again. The state lives on the pocket's draft registry row, so it survives a
  reload and every API process. The next publish returns it to the published view.
- `opened: false`: a no-op success, and `reason` says why: `already_draft` (never
  published, edited since, or already open), `not_project`, or `draft_workers_off`.
- Only a real reopen gives the pocket a draft version ("Opened for editing") when it
  has none, so Submit for review and History behave as after an edit. A no-op writes
  no version, so a draft identical to live never shows unpublished changes.
- Idempotent. `404` for an unknown or another workspace's pocket, `403` without edit
  access, `503` (`sites.open_draft_unavailable`) when the registry cannot be written.

### `POST /sites/by-pocket/{pocket_id}/discard-draft`

Throws away a pocket's unpublished changes (the builder's Discard). No body. Gated on
`fabric.write`; the caller needs edit access to the pocket.

```json
{ "pocket_id": "6650f0...", "restored": true, "discarded_versions": 1,
  "rejected_reviews": 0, "published_version_no": 4 }
```

- `pocket.source` goes back to the content that is LIVE: the newest version whose
  content hashes to the `Site.live_source_hash` the last live deploy recorded. A site
  deployed before that field existed falls back (project sites only) to the draft
  registry's `published_hash` matching the published row. Anything else is refused,
  because the published pointer moves before the deploy and can name content that
  never went live.
- Before the restore, the current source is saved as its own `discarded` version
  ("Discarded changes"), so it can be brought back with `POST .../versions/{n}/revert`.
- Every draft version above the published pointer becomes `discarded`, so `/status`
  reads `has_unpublished_changes: false`. Pending publish reviews of the pocket are
  rejected ("Discarded by owner") before anything is written, and
  `versions.publish` refuses `discarded` / `superseded` rows, so a stale approval
  can't take a discarded draft live.
- The source is written with one conditional update on the source as read; an edit
  that lands mid-discard wins. There is no per-pocket publish lock.
- A project pocket's drafts are purged the way a publish purges them, which also ends
  an open-draft, so `native-artifact` answers `preview_mode: "published"` again.
- Audited as `sites.draft_discarded`.
- `restored: false` with `discarded_versions: 0` is a no-op success. Idempotent.
- Refusals leave the pocket untouched: `409 sites.discard_nothing_live` (never
  published), `409 sites.discard_live_unknown` (what is live can't be proven; publish
  once more), `409 sites.discard_conflict` (an edit landed mid-discard), `503
  sites.discard_unavailable` (a pending review couldn't be rejected), `422
  sites.discard_unsupported` (a ripple site). `404` for an unknown or another
  workspace's pocket, `403` without edit access.

### Site data — `/sites/by-pocket/{pocket_id}/data`

The owner's read-only view of a site's database. Both reads take `fabric.read` and
the pockets service's read check (`404` / `403` for a missing or foreign pocket).

- `GET /sites/by-pocket/{pocket_id}/data` →
  `{pocket_id, available, reason, tables: [{name, fields: {column: type}, primary_key}]}`
- `GET /sites/by-pocket/{pocket_id}/data/{table}?limit=&offset=` →
  `{pocket_id, table, available, reason, columns, rows}`. `limit` is capped at
  `PAW_SITES_DATA_ROW_LIMIT` (default 200); `offset` (default 0, max 1,000,000) pages.

Where the tables come from:

- **Dynamic sites** (`ripple`, `svelte`): the spec's declared `objects`, listed even
  when the database is unreachable. A table that isn't declared is a `404`.
- **Project sites** with a database: introspected from the site's D1
  (`sqlite_master`, then `PRAGMA table_info` for columns and the single-column primary
  key). SQLite, Cloudflare (`_cf_*`, `d1_migrations`), drizzle (`__drizzle*`) and Paw
  (`_paw_*`) tables are hidden. A table the database doesn't have is a `404`.
- Any other site, or a project without a database: `422` `sites.not_dynamic`.

`available: false` comes with a `reason` and no rows: `live_on_cloudflare_only` in
local mode, `not_published` for a project whose database is created on its first
publish. In auth tables (`user`, `session`, `account`, `verification` and their
plurals) a non-null value in a column named like `password`, `token`, `secret`,
`hash` or `key`, and `verification.value`, reads `"•••"`.

### Site data dashboard — `/sites/by-pocket/{pocket_id}/data/…`

The reads and row writes behind the Data page. Same guards as the routes above
(`fabric.read` plus the pockets read check); every write also needs
`sites.data_write` (admin, or a per-member override), else `403`
`sites.data_write_forbidden`, and edit access to the pocket (owner, team,
`shared_with` or workspace-visible), else `403` `pocket.access_denied`. Another workspace's pocket is a `404`. Every read
answers `available: false` with `reason` `live_on_cloudflare_only` (local mode) or
`not_published` (no database yet) instead of erroring; a write answers `409`
`sites.data_unavailable` with `error.details.reason` set to the same value.

- `GET /sites/by-pocket/{pocket_id}/data/inventory` →
  `{pocket_id, available, reason, tables: [{name, row_count, editable, read_only_reason}],
  files: [{binding, label, writable, readable}], kv: [{binding, label, writable,
  readable}], connectors: [{provider, status, dashboard_url}], can_write,
  can_restore}`. `can_write` / `can_restore` are the caller's `sites.data_write` /
  `sites.data_restore` (both admin); a store is `writable` when `can_write` and it
  is reachable (not local mode). `readable` is always true for `files` (anyone who
  can read may list them; a download needs `can_write`) and equals `can_write` for
  `kv` (show "Ask an admin" when false). `dashboard_url` is the provider's own page for the
  binding, built only from stored non-secret ids checked against a strict pattern:
  Supabase `https://supabase.com/dashboard/project/<ref>`, Airtable
  `https://airtable.com/<baseId>`, Google Sheets
  `https://docs.google.com/spreadsheets/d/<id>`, Notion `https://www.notion.so/<id>`;
  `null` for every other provider or an id that doesn't check out.
- `GET /sites/by-pocket/{pocket_id}/data/tables/{table}` →
  `{pocket_id, name, available, reason, columns, key, editable, insertable,
  read_only_reason, row_count}`. `insertable` is false on read-only tables and on
  `user` / `users` (people sign up on the site; rows can't be added or duplicated). Each column is `{name, sql_type, kind, time_format, nullable,
  has_default, auto, primary_key, masked, writable, references}`; `kind` is one of
  `text`, `longtext`, `integer`, `real`, `boolean`, `datetime`, `date`, `json`,
  `blob`, sampled from the first page; `time_format` is `epoch_s`, `epoch_ms`, `iso`
  or empty. `key` is the single primary-key column, `rowid` for a table without
  one, or `null` (read only, `read_only_reason: "no_key"`). Login tables
  (`session`, `account`, `verification` and plurals) read `login_table`; a declared
  table of a dynamic site that the database doesn't have yet reads `not_created`.
  So do better-auth's plugin tables (`twoFactor`, `passkey`, `apikey`, `jwks`), and
  any table that looks like a session store under another name: a foreign key to a
  user table plus an `expires…` column (Lucia's `user_sessions`). On those the key
  (often the session secret itself) and credential-like columns are masked too, and
  reads, writes, import and export all treat them as login tables.
  Table names match in any casing, with `_` ignored and an `auth` prefix allowed
  (`auth_user` is a user table). `masked` columns read `"•••"` and can't be searched,
  filtered, sorted, written or audited. On every table that is a column named like a
  credential (password, passwd, secret, token, private key, api key, backup codes,
  `hash` / `*_hash`; camelCase counts), and on login tables anything named like
  password / token / secret / hash / key. `writable` is the server's own rule: false
  for generated columns, the rowid alias, credentials, blobs, and on user tables
  every column but `name`, `email` and `image`. A primary-key column is writable on
  insert but never changed by an update.
- `GET /sites/by-pocket/{pocket_id}/data/tables/{table}/rows?q=&sort=&dir=&f=&limit=&offset=` →
  `{pocket_id, table, available, reason, columns, rows, total, limit, offset,
  search_truncated}`. Each row carries `__key` (the value later write routes address
  it by), always as a string. Any integer value past 2^53 - 1 is also sent as its
  digit string, because `JSON.parse` would round it; write routes accept it back
  in that form. Default order is newest first by key; `sort` must be a column, `dir` is
  `asc` or `desc`. `q` (≤ 100 characters) matches any text column, case-insensitive.
  `f` is a JSON list of up to 10 `{col, op, value}`: text columns take `eq`, `ne`,
  `contains`, `starts`; number and boolean columns `eq`, `ne`, `lt`, `gt`, `lte`,
  `gte`, `is_true`, `is_false`; date columns `before`, `after`, `on` (ISO date or
  time, UTC); every column takes `empty` / `not_empty`. `limit` is 1–200 (default
  50), `offset` 0–100,000. `total` is `null` above 10,000 rows. `search_truncated`
  is true when a very wide table had more text columns than fit D1's
  100-parameter cap.

Errors: `404` for an unknown or hidden table (before any row is read), `422`
`sites.data_*` for a bad sort, filter, search or page (a credential column can't be
searched, filtered or sorted on, and reads `"•••"`), `429` `sites.data_busy` with
`error.details.retry_after` (seconds) when the dashboard's Cloudflare budget is spent.
A table literally named `inventory` is reached through `/data/tables/inventory`.
Cloudflare calls use `PAW_CF_DATA_API_TOKEN` when set, else `PAW_CF_API_TOKEN`.

#### Row writes

`{key}` in a path is the row's `__key`, URL-encoded (it may contain `/`); the server
binds it as the key column's type, so `"42"` is the integer 42. Values are JSON
scalars (or an object / array for a JSON column) and are coerced to how the column
stores them: booleans always as `0` / `1` (`true`, `"true"`, `"yes"`, `1` all work),
numbers parsed from strings, a date or time (ISO string or epoch number) written in
the column's stored form (epoch seconds, epoch milliseconds or ISO text in the
existing values' style), JSON validated and re-serialised, `null` as `NULL`. Bodies
refuse unknown fields. Every returned row is masked like a read and carries `__key`.

- `POST …/data/tables/{table}/rows` `{"values": {"name": "Cy", "vip": true}}` →
  `{"row": {"id": 3, "name": "Cy", "vip": 1, "__key": "3"}}`. Generated columns, the
  rowid alias and credentials are refused; a `NOT NULL` column without a default and
  a key the database doesn't fill are required.
- `PATCH …/data/tables/{table}/rows/{key}`
  `{"set": {"email": "new@x.io"}, "expected": {"email": "ada@x.io"}}` → `{"row"}`.
  `expected` holds the values the owner saw and must include every column in `set`
  (it may pin more); `null` matches `NULL`. If the row changed since, `409`
  `sites.data_conflict` with `error.details.current` (the row now, masked); if it is
  gone, `404`. The key column can't be changed. On a user table, changing `email`
  also clears its `emailVerified` / `email_verified` flag in the same statement.
- `POST …/data/tables/{table}/rows:delete` `{"keys": [3, 4]}` →
  `{"deleted": 2, "keys": [3, 4], "restore_point": "00000085-0000024c-…"}`. 1 to
  500 keys (more is `422` `sites.data_too_many_keys`), all deleted or none. Deleting
  from `user` / `users` also deletes that user's `session(s)` and `account(s)` rows
  in the same batch (signing them out). A delete of 2+ rows takes a Time Travel
  bookmark first and returns it as `restore_point` (also in each row's audit event,
  with `database_id`; `POST …/data/restore` accepts it);
  one row is undone by re-inserting it, so it stays `null`, as it does on a database
  without Time Travel.
  This also covers `twoFactor`, `passkey` and `apikey` rows: the matching login
  tables with a `userId` / `user_id` column (through its foreign key when it has
  one). Any other delete whose foreign-key `ON DELETE` action or `DELETE` trigger
  would reach a login table or a masked column is `403` `sites.data_read_only` with
  `details.reason` `cascades_to_login_table` / `trigger_on_table`; inserts, updates,
  duplicates and imports are checked the same way for their own events (see the SQL
  console's cascades and triggers rule).
- `POST …/data/tables/{table}/rows:duplicate` `{"key": 3, "values": {}}` → `{"row"}`:
  a copy without generated columns and the key; `values` overrides copied fields
  and must carry a new key for a table whose key the database doesn't fill.
- `GET …/data/tables/{table}/rows/{key}/history` (read) →
  `{"events": [{"action", "actor_id", "actor_name", "at", "before", "after"}]}`, the
  dashboard's changes to this row, newest first, at most 50. Changes made by the
  site's visitors are not recorded.

Write errors: `422` `sites.data_invalid_values` with `error.details.fields` (`{column:
message}`, at most 20, with `error.details.truncated: true` past that) for an
unknown, non-writable, missing or unstorable value or a missing `expected`. Values
(in `set` or `expected`) are capped at 1 MB, numbers at int64 and 40 characters,
JSON at Python's nesting limit. `422` `sites.data_bad_key` for a key over 512
characters or out of range. `413` `sites.data_body_too_large` for a write body over
1 MB; `422` `sites.data_nothing_to_change` for an empty `set`; `422`
`sites.data_write_failed` when the database refuses the change (a duplicate unique
value, rows that still reference this one); `sites.data_read_only` with
`error.details.reason` — `403` for login tables (`session`, `account`,
`verification`, and adding or duplicating users), `422` for `no_key` /
`not_created`. Each written row records one workspace audit event
(`site_data.row_insert`, `site_data.row_update`, `site_data.row_delete`; target
`site_data` / `<pocket_id>:<table>:<key>`; metadata `{table, keys, before, after}`
with credential columns removed and values capped at 1 KB; a user delete also
carries `cascade: {table: rows deleted}`). A write drops the inventory's cached
row counts.

#### CSV import and export

- `POST …/data/tables/{table}/import:preview` (write), multipart field `file`, at
  most 5 MB (`413` `sites.data_csv_too_large`; a request body over 6 MiB is refused
  before it is read, `413` `request.body_too_large`) →

  ```json
  {
    "pocket_id": "pk1", "table": "customers",
    "upload_id": "Qm9…", "expires_in": 900, "filename": "people.csv",
    "header": ["Name", "EMAIL"],
    "rows": [["Cy", "cy@x.io"]],
    "total_rows": 1,
    "mapping": {"Name": "name", "EMAIL": "email"},
    "targets": [{"name": "id", "kind": "integer", "required": false, "key": true},
                {"name": "name", "kind": "text", "required": true, "key": false}],
    "key": "id",
    "errors": [{"row": 3, "column": "EMAIL", "error": "Required."}],
    "error_count": 1
  }
  ```

  Writes nothing. The file is UTF-8 (a BOM is fine; cp1252 is the fallback),
  delimited by `,` `;` tab or `|` (sniffed), quoted newlines allowed, with a header
  row; at most 20,000 rows and 500 columns. `rows` is the first 20 data rows.
  `mapping` auto-matches each CSV column to a table column by exact name, then
  case-insensitive, then normalised (`Order Total` = `orderTotal` = `order_total`);
  unmatched columns are `null`. `targets` lists every column a CSV column may map
  to: writable columns plus the table's key (also when it is the rowid alias), never
  credentials, generated columns or blobs. `key` is the column an upsert matches on
  (`null` when the table has no single primary key). `errors` (at most 100) and
  `error_count` (rows with any bad cell) are the cells that won't store under
  `mapping`; `row` is the row number a spreadsheet shows (the header is row 1). The
  upload is kept 15 minutes, for this user, site and table only; a user has at most
  3 waiting per workspace (`429` `sites.data_import_busy`).
- `POST …/data/tables/{table}/import` (write)
  `{"upload_id": "Qm9…", "mapping": {"Name": "name", "EMAIL": "email"}, "mode": "insert"}` →
  `{"inserted": 1, "updated": 0, "failed": [{"row": 3, "error": "EMAIL: Required."}],
  "failed_count": 1, "stopped": false, "restore_point": "00000085-0000024c-…"}`. `mode` is `insert`
  (default) or `upsert` (rows whose key matches are updated, the rest inserted). An
  empty cell is `NULL`, except in a `NOT NULL` column with a default, where the
  column is left out (the default on insert, unchanged on update). A row with any
  bad cell is skipped and listed in `failed` (at most 100; `failed_count` is the
  total). Rows go in D1 batches of at most 50 statements of at most 90 values each;
  each batch lands whole or not at all, and a batch the database refuses (a
  duplicate unique value, say) fails its rows while the rest go on. `restore_point`
  is the Time Travel bookmark taken before the first write (`null` when nothing was
  written or the database has no Time Travel). A cell exported with the formula
  guard (`'+1 555 0100`) imports without its `'`. The commit claims the upload
  atomically, so a double click imports once; a commit refused before any write
  (a bad mapping, a busy budget) keeps the upload for a retry, and after any write
  it is used up. If the import stops part way (the budget ran out, the connection
  dropped) the response is still `200` with `stopped: true`, the rows not sent
  listed in `failed` as "Not imported", and the restore point to go back to. One audit
  event `site_data.import` (target `<pocket_id>:<table>`; metadata `{table, mode,
  filename, mapping, rows, inserted, updated, failed, stopped, restore_point,
  database_id}`, no values).
- `GET …/data/tables/{table}/export.csv?q=&sort=&dir=&f=` (read) → `text/csv` stream,
  `Content-Disposition: attachment; filename="<table>-<yyyy-mm-dd>.csv"` (exposed to
  cross-origin callers through `Access-Control-Expose-Headers`). Same
  search, filters and sort as `/rows`; UTF-8 with a BOM, CRLF lines, read 500 rows
  at a time: by key (`WHERE key < last`) in the default order, at most 100,000 rows;
  by `OFFSET` under an owner-chosen `sort`, at most 20,000. Credential columns are
  left out entirely. A text cell
  starting with `=` `+` `-` `@`, tab or CR gets a leading `'` so a spreadsheet won't
  run it as a formula (numbers stored as numbers are written as they are). A bad
  query is a `422` before any byte is sent.

One import or export runs per workspace at a time (`429` `sites.data_job_busy`). A
long one waits out its own workspace's per-minute budget but gives way at once when
the shared global budget is spent (`429` `sites.data_busy`).

Import errors: `422` `sites.data_csv_empty` / `_unreadable` (not CSV, or a cell
over 128 KB) / `_too_wide` / `_too_many_rows` / `_bad_header` (two columns with one
name); `422` `sites.data_import_bad_mapping` with `error.details.fields` (`{csv
column: message}` for an unknown column, a column mapped twice, a credential,
generated, blob or other non-writable column; `{table column: "Required: …"}` for a
required column left unmapped); `422` `sites.data_import_needs_key` for an upsert on
a table without a key or without its key mapped; `403` `sites.data_read_only`
(`reason: login_table`) for every login table, user tables included; `404` for an
upload that expired, was used, or belongs to another user, site or table.

#### Restore

Point-in-time restore of the site's whole D1 database (Cloudflare Time Travel). All
three routes require `sites.data_restore` (ADMIN, `403`
`sites.data_restore_forbidden`) and edit access to the pocket.

- `GET …/data/restore?at=<iso>` or `?restore_point=<bookmark>` →

  ```json
  {
    "pocket_id": "pk1", "available": true, "reason": "", "site_name": "Shop",
    "window_days": 30, "earliest": "2026-09-28T10:00:00+00:00",
    "at": "2026-10-27T10:00:00+00:00", "bookmark": "00000085-0000024c-…",
    "changes_since": 4, "visitor_writes_counted": false
  }
  ```

  `available` is false with `reason` `live_on_cloudflare_only`, `not_published` or
  `not_production` (an alpha D1 has no Time Travel). `window_days` comes from
  `PAW_CF_D1_TT_DAYS` (default 30; 7 on a free account); `earliest` is the later of
  that window's start and the database's `created_at`. Without `at`, `at`,
  `bookmark` and `changes_since` are `null`. `changes_since` counts the dashboard's
  own `site_data.*` audit events for this site since `at`; visitors' writes are never
  counted. `site_name` is what `confirm_name` must match. With `restore_point` (a
  `restore_point` an import or bulk delete of this site returned) instead of `at`,
  `bookmark` is that restore point, `at` the server time of the event that recorded
  it, and `changes_since` counts from then; an unknown one is `422`
  `sites.data_restore_unknown_bookmark`, and sending both is `422`
  `sites.data_restore_bad_request`.
- `POST …/data/restore` `{"at": "2026-10-27T10:00:00Z", "confirm_name": "Shop"}` or
  `{"restore_point": "00000085-…", "confirm_name": "Shop"}` (exactly one of `at` and
  `restore_point`, else `422` `sites.data_restore_bad_request`) →
  `{"bookmark": "00000085-…", "previous_bookmark": "00000091-…"}`. Restores the
  database in place (in-flight queries on the live site are cancelled).
  `confirm_name` must equal the site's name (case and outer spaces ignored).
  A `restore_point` restores to exactly the bookmark an import or bulk delete took
  before its first write, so a client clock running ahead can't miss it. It must be
  one this site's own `site_data.import` / `site_data.row_delete` / console write
  (`site_data.sql`) event recorded
  (`metadata.restore_point`) for the current database inside the Time Travel
  window; anything else, a restore's or an undo's bookmark included, is `422`
  `sites.data_restore_unknown_bookmark`. Audited as `site_data.restore` (target
  `<pocket_id>`, metadata `{database_id, at, bookmark, previous_bookmark}`, plus
  `restore_point` when one was named); undo works the same either way.
- `POST …/data/restore:undo` `{"previous_bookmark": "00000091-…", "confirm_name": "Shop"}`
  → `{"bookmark", "previous_bookmark"}`. Undoes only the NEWEST restore (or undo) of
  this site's current database, within 24 hours of it, and only once:
  `previous_bookmark` must be the one that event recorded, and `confirm_name` is
  checked like a restore's. Audited as `site_data.restore_undo` (`undoes` is the
  bookmark restored to); undoing that undo is the next newest event.

Restore errors: `422` `sites.data_restore_bad_time` / `_out_of_window` (older than
the window or the database, in the future, or a moment Cloudflare has no history
for: its code 7400) / `_confirm_mismatch` / `_unknown_bookmark` (not the newest
restore, older than 24 hours, or already undone); `409`
`sites.data_unavailable` with `error.details.reason`; `429`
`sites.data_restore_busy` (`error.details.retry_after`) past 3 restores per database
per 10 minutes, and `sites.data_busy` when the dashboard's Cloudflare budget is
spent. A restore drops every cached schema and row count of the database.

#### SQL console

`POST …/data/sql` `{"sql": "SELECT name, email FROM customers", "confirm": null}` runs
ONE statement against the site's D1 and answers:

```json
{
  "pocket_id": "pk1", "kind": "read", "columns": ["name", "email"],
  "rows": [{"name": "Ada", "email": "ada@x.io"}], "truncated": false,
  "changes": null, "duration_ms": 12, "restore_point": null
}
```

What may run (refusals are checked before any Cloudflare call):

| Statement | Kind | Needs |
|---|---|---|
| `SELECT`, `VALUES`, `WITH … SELECT`, `EXPLAIN [QUERY PLAN] SELECT …` | read | `fabric.read` |
| `PRAGMA table_info` / `table_xinfo` / `index_list` / `index_info` / `foreign_key_list`, bare or with one argument | read | `fabric.read` |
| `INSERT`, `REPLACE`, `UPDATE`, `DELETE` (also after `WITH …`) | write | `sites.data_write` + edit access + `confirm` |
| anything else: `CREATE`, `ALTER`, `DROP`, `ATTACH`, `DETACH`, `VACUUM`, `REINDEX`, `ANALYZE`, transactions and savepoints, any other or assigning `PRAGMA` | refused | `422` `sites.data_ddl_refused` (use Change structure) |

- A DDL or transaction keyword anywhere in the statement (a `CREATE` inside a
  subquery, a `DELETE` inside a read) is refused the same way. Comments are stripped
  before classifying and never reach D1.
- One statement only: a second one, even after a comment, is `422`
  `sites.data_sql_multiple` (so is a quoted name holding `;`). Empty is
  `sites.data_sql_empty`, over 20 KB `sites.data_sql_too_long`. Bound parameters
  (`?`, `:name`), control characters, unbalanced parentheses and an unclosed quote
  are `sites.data_sql_error`. A string literal holding `;` is sent as a bound
  parameter, so the SQL text D1 receives never contains a semicolon.
- Internal tables (`sqlite_*`, `_cf_*`, `__drizzle*`, `_paw_*`, `d1_migrations`) and
  `pragma_*` functions outside the allowlist are `422`
  `sites.data_sql_internal_table`, wherever they appear. A table the database
  doesn't have (a view included) is `422` `sites.data_sql_unknown_table`.
- **Credentials.** Every table that has masked columns (the grid's rules: credential
  names on any table, login tables, session-like tables) is read through a subquery
  whose masked columns hold `"•••"` (null stays null). Expressions, filters, sorts,
  unions and CTE renames over them only ever see the mask, so `SELECT password AS p`,
  `hex(password)` or `WHERE password LIKE 's%'` reveal nothing. On top of that, any
  result column named like a credential, or named like a masked column of a table the
  statement reads, reads `"•••"`. A bare mention of such a table the console can't
  place as a table or a qualified column is `422` `sites.data_sql_ambiguous` (write
  `orders.account`); so is a CTE named like one.
- **Writes** must send `confirm: "write"`, or `confirm: "unbounded"` for an `UPDATE`
  / `DELETE` with no top-level `WHERE` (a `WHERE` inside a subquery doesn't count);
  otherwise `422` `sites.data_sql_confirm_needed` with
  `error.details = {"kind": "write", "unbounded": true|false}`. A write that touches a
  login table at all (target or source) is `403` `sites.data_read_only`
  (`details.reason: "login_table"`); naming a masked column of the target, or an
  `INSERT` into a table with masked columns without a column list, is `422`
  `sites.data_sql_masked_column`. A member gets `403` `sites.data_write_forbidden`,
  a caller without edit access `403` `pocket.access_denied`. A restore point is taken
  first and returned as `restore_point` (null when the database has none); `changes`
  is D1's `meta.changes` (the statement's own rows, not a trigger's). `RETURNING`
  rows are masked and capped like a read's.
- **What counts as unbounded.** Only a missing top-level `WHERE` makes an `UPDATE` /
  `DELETE` unbounded. An always-true `WHERE` (`WHERE 1`, `WHERE id = id`) is accepted
  as a bounded write on purpose: someone typed it, so it is explicit, it still needs
  `confirm: "write"`, and a restore point is taken before it runs. The console does
  not try to prove a condition true or false.
- **Cascades and triggers.** A write is also `403` `sites.data_read_only` when it
  would change sign-in data indirectly: `details.reason: "cascades_to_login_table"`
  when a foreign key with `ON DELETE` (for `DELETE`, `REPLACE`, `INSERT OR REPLACE`)
  or `ON UPDATE` (for `UPDATE`, an upsert's `DO UPDATE`) `CASCADE` / `SET NULL` /
  `SET DEFAULT` reaches a login table or a masked column, following chains through
  ordinary tables; `"trigger_on_table"` when a trigger for the write's event
  (`INSERT` for an insert, `REPLACE` or upsert; `UPDATE` for an update or `DO UPDATE`;
  `DELETE` for a delete or `REPLACE`) on a table the write reaches mentions a login
  table or a masked column. Tables reached further along count with every event. The
  Rows tab applies the same check to every write: an insert or duplicate (`INSERT`
  triggers), an update (`UPDATE` triggers and `ON UPDATE` actions), a delete, and a
  CSV import (`INSERT` triggers, plus `UPDATE` for `upsert`), except that a user's own
  login rows still go with the user. An import is refused before its upload is
  claimed, so the same `upload_id` can be committed once the trigger is gone.
- Reads of `SELECT` / `VALUES` run as `SELECT * FROM (…) LIMIT 501`; at most 500 rows
  come back and `truncated` says there were more. A repeated column name comes back
  as `id`, `id:1`, …. Integers beyond 2^53 come back as digit strings.
- Only the statement's own failure in D1 (an HTTP 400 carrying a D1 / `SQLITE_*`
  error: syntax, missing column, constraint) is `422` `sites.data_sql_error`, with
  D1's message up to its `SQLITE_*` code, account and database ids removed.
  Cloudflare's own `429` is `429` `sites.data_busy`; any other failure (`401`, `403`,
  `5xx`, a timeout) is `502` `sites.cloudflare_error` "Couldn't reach the site's
  database." (Cloudflare's text is logged server-side only). One run per user at a
  time (`429` `sites.data_sql_busy`, freed after 35 s if a run dies); `429`
  `sites.data_busy` when the dashboard's Cloudflare budget is spent; `409`
  `sites.data_unavailable` in local mode or before publish.
- Every run that reaches D1 is audited as `site_data.sql` (target `<pocket_id>`,
  metadata `{kind, verb, sql (first 2 KB), restore_point, database_id, changes,
  rows, truncated, duration_ms}`, or `error`). A write that landed uses target type
  `site_data`, so it counts in a restore's `changes_since` and its restore point is
  one `POST …/data/restore` accepts; reads and failed runs use target type
  `site_query`.

#### Schema

`GET …/data/schema` (`fabric.read`) → every user table's structure, read only:

```json
{
  "pocket_id": "pk1", "available": true, "reason": "",
  "tables": [{
    "name": "customers",
    "columns": [{"name": "id", "sql_type": "integer", "kind": "integer",
                 "nullable": true, "primary_key": true, "default": null,
                 "references": null, "masked": false}],
    "indexes": [{"name": "customers_email", "unique": false, "columns": ["email"]}],
    "create_sql": "CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT)"
  }]
}
```

Internal tables are left out; login tables are included (`create_sql` holds no
values) with their credential columns `masked: true`. `default` is the declared
default as SQL text; an expression index column reads `"(expression)"`. In local
mode or before publish, `available` is false with `reason` and no tables.

#### Files (R2) and key-values (KV)

A site's R2 buckets and KV namespaces, addressed by their **binding** name. The
binding must be one the Site records (the inventory's `files` / `kv`), else `404`
before any Cloudflare call, so no request can reach another site's bucket or
namespace. In local mode the list routes answer `available: false` with `reason`
`live_on_cloudflare_only` and every other route is a `409` `sites.data_unavailable`;
R2 and KV don't depend on the database being published. Every call spends the
dashboard's Cloudflare budget (R2 calls also spend the R2 bucket; `429`
`sites.data_busy`).

Permissions:

| Route | Needs |
|---|---|
| `GET …/files/{binding}` (list) | `fabric.read` |
| `GET …/files/{binding}/object` (download) | `sites.data_write` + edit access |
| `PUT` / `POST …:move` / `DELETE` on files | `sites.data_write` + edit access |
| `GET …/kv/{binding}/keys`, `GET …/kv/{binding}/keys/{key}` | `sites.data_write` + edit access |
| `PUT` / `DELETE …/kv/{binding}/keys/{key}` | `sites.data_write` + edit access |

KV reads and file downloads are guarded like writes because sites keep session state
in KV under the token itself (better-auth's secondary storage writes
`session:<token>`), so key names alone can leak a live login, and uploaded files can
be private. A member gets `403` `sites.data_write_forbidden`; a caller without edit
access to the pocket gets `403` `pocket.access_denied`.

Files:

- `GET …/data/files/{binding}?prefix=&cursor=` → one folder, 200 objects a page:

  ```json
  {
    "pocket_id": "pk1", "binding": "SITE_FILES", "available": true, "reason": "",
    "prefix": "img/", "folders": ["img/thumbs/"],
    "objects": [{"key": "img/a.png", "name": "a.png", "size": 1204,
                 "content_type": "image/png", "modified": "2026-10-28T10:00:00Z"}],
    "cursor": null
  }
  ```

  `folders` are full prefixes ending in `/` (R2's `delimited`); pass `cursor` back
  for the next page (`null` on the last).
- `GET …/data/files/{binding}/object?key=<key>` → the object, streamed. Always
  `Content-Disposition: attachment` (ASCII `filename` plus UTF-8 `filename*`),
  `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none';
  sandbox` and `Cache-Control: no-store`. `Content-Type` is the stored type under
  the allowlist below, else `application/octet-stream`. R2 is asked for `identity`
  encoding and the bytes are streamed raw, so `Content-Length` is the stored size.
  `404` when there is no such object.
- `PUT …/data/files/{binding}/object?key=<key>&overwrite=false` with the raw file as
  the body (at most 50 MB: `413` `sites.data_file_too_large`; the request-body ceiling
  for this path is 51 MiB) → `200` `{"object": {key, name, size, content_type,
  modified}}`. When an object already exists at `key` and `overwrite` isn't `true`,
  the answer is `409` `sites.data_file_exists` before any of the body is read (and
  before the upload slot and the upload's R2 call; the existence check itself is one
  R2 list call, `prefix=<key>`, one per page, matched exactly). Ask the owner, then
  send the same request with `overwrite=true` to replace it. The check and the write
  aren't atomic: a file created at `key` between them is replaced, which at worst
  replaces a file the owner just confirmed replacing. At most 2 uploads or moves run per workspace at once
  (`429` `sites.data_upload_busy`); the slot and the R2 call are taken before the body
  is read. Audited as `site_data.file_put`.
- `POST …/data/files/{binding}/object:move` `{"from": "a.txt", "to": "dir/b.txt",
  "overwrite": false}` → `{"object"}`. Copy then delete (at most 50 MB, body at most
  64 KiB); the copy is retyped by its new name and holds an upload slot. An existing `to` is a `409` `sites.data_file_exists`
  unless `overwrite: true`. Audited as `site_data.file_move` (`from`, `to`).
- `DELETE …/data/files/{binding}/object?key=<key>` → `204` (a missing object too).
  Files can't be restored. Audited as `site_data.file_delete`.

A file key is 1 to 1,024 UTF-8 bytes with no leading `/`, no empty, `.` or `..`
segment, no backslash and no control character; anything else is a `422`
`sites.data_bad_file_key`.

**Content types are an allowlist.** An upload keeps the type it declared (else the one
its extension implies), and a download is served with the stored type, only when the
type is one of `image/png`, `image/jpeg`, `image/gif`, `image/webp`, `image/avif`,
`image/bmp`, `image/x-icon`, `image/vnd.microsoft.icon`, `application/pdf`,
`text/plain`, `text/csv`, `application/json`, `text/css`, `font/woff`, `font/woff2`,
`font/ttf`, `font/otf`, `application/zip`, `application/gzip`, or `audio/*` /
`video/*` without `xml` or `script` in the subtype (case and parameters such as
`charset` ignored), AND the extension is harmless (not a page or script extension
such as `.html`, `.svg`, `.xml`, `.xsl`, `.js`, `.mjs`, and not one implying a type
off the list, such as `.eml` or `.wasm`). Everything else is stored and served as
`application/octet-stream`, so a bucket served publicly can't host a page or a
script.

Key-values:

- `GET …/data/kv/{binding}/keys?prefix=&cursor=` → `{pocket_id, binding, available,
  reason, prefix, keys: [{name, expiration, metadata, masked}], cursor}`, 200 keys a
  page. `expiration` is epoch seconds or `null`.
- `GET …/data/kv/{binding}/keys/{key}` (the key URL-encoded; it may contain `/`) →

  ```json
  {
    "binding": "CACHE", "name": "cfg/site", "value": "{\"plan\": \"pro\"}",
    "value_base64": null, "size": 15, "is_json": true, "metadata": {"v": 1},
    "expiration": 1767225600, "masked": false, "too_large": false, "editable": true
  }
  ```

  A UTF-8 value up to 1 MB comes back as `value` (`is_json` when it parses as an
  object or array) and is `editable`; a binary one up to 1 MB as `value_base64`;
  anything larger has `too_large: true` and neither. `404` for a missing key.
- `PUT …/data/kv/{binding}/keys/{key}` `{"value": "on", "metadata": {"by": "owner"},
  "expiration_ttl": 3600}` → `{"key": {name, expiration, metadata, masked},
  "size": 2, "propagation_note": true}`. A PUT is the whole key: no `metadata`
  clears it and no `expiration_ttl` means it never expires. `value` at most 1 MB
  (`413` `sites.data_kv_value_too_large`), `expiration_ttl` at least 60
  (`422` `sites.data_bad_kv_ttl`), `metadata` at most 1,024 bytes as JSON (`422`
  `sites.data_bad_kv_metadata`). KV is eventually consistent: a change can take up
  to a minute to reach the live site, which `propagation_note` tells the UI to say.
  The request body is capped at 3 MiB. Audited as `site_data.kv_put` (size, TTL,
  whether metadata was set).
- `DELETE …/data/kv/{binding}/keys/{key}` → `204`. Audited as `site_data.kv_delete`.

KV key names are 1 to 512 UTF-8 bytes with no `/`-separated `.` or `..` segment
(`422` `sites.data_bad_kv_key`). **Masking:** key names and R2 object names are shown
(only to callers with write access), but a KV key whose NAME looks like a credential
or a session (password, passwd, secret, token, private key, api key, backup codes,
`hash` / `*_hash`, credentials, access key, session, jwt, cookie, passphrase, auth;
camelCase counts) has `masked: true`: its value reads `"•••"`, its `size` and
metadata are `null`, and a PUT is a `403` `sites.data_masked_key` (a DELETE still
works). A secret stored under a harmless name is not detected.

File and KV audit events use target type `site_store` (target
`<pocket_id>:<binding>:<key>`), so a database restore's `changes_since` never counts
them, and carry keys, sizes and types, never values or file contents. A KV name that
is masked or longer than 64 characters is recorded as `sha256:<16 hex>` (in both the
target and the metadata), so a session token never lands in the audit log.

Not yet verified against live Cloudflare (the dev token has no R2 / KV rights): that
R2 REST PUT keeps the `Content-Type` sent and GET returns it, folder listing through
`result_info.delimited`, a 50 MB PUT within the client's 120 s timeout, metadata
round-tripping through a multipart KV PUT, and the Notion link opening for a
data-source id.

### Project builds — `/sites/by-pocket/{pocket_id}/builds`

Three reads for a `project` pocket's sandbox builds. All take `fabric.write` (owner /
editor) and the pockets service's read check, and are scoped to the caller's
workspace: another workspace's pocket is a `404`. A non-project pocket is a `422`
(`sites.not_a_project`). **No realtime event exists for site builds, so poll.**

#### `GET /sites/by-pocket/{pocket_id}/builds/latest`

The newest build, without its log. `404` when the pocket never built.

```json
{
  "pocket_id": "p_abc123",
  "job_id": "site-preview-p_abc123-9f2c…",
  "status": "building",
  "reason": null,
  "preview_mode": null,
  "framework": "astro",
  "updated_at": "2026-10-07T12:00:00+00:00",
  "current": true
}
```

`status` is `queued` / `building` / `built` / `failed`. `current` is true when this
build is of the pocket's current files (an edit since makes it false).

#### `GET /sites/by-pocket/{pocket_id}/builds`

The pocket's recent builds, newest first, without logs. `?limit=` (1 to 50, default
20) and `?offset=` (default 0) page through them; `total` counts every build kept. A
pocket that never built answers an empty page, not a `404`.

```json
{
  "pocket_id": "p_abc123",
  "builds": [
    {
      "job_id": "site-preview-p_abc123-9f2c…",
      "status": "built",
      "reason": null,
      "trigger": "agent",
      "content_hash": "9f2c…",
      "started_at": "2026-10-07T12:00:05+00:00",
      "finished_at": "2026-10-07T12:01:10+00:00",
      "updated_at": "2026-10-07T12:01:10+00:00"
    }
  ],
  "total": 1,
  "limit": 20,
  "offset": 0
}
```

`trigger` is `draft` when an owner or editor started the build (opening the preview, a
Code view save, a visual edit) and `agent` when the agent's tools did; it is `null` for
a build recorded before triggers were. Publish never appears as a trigger because it
does not build: it deploys the stored draft build of the current files. `started_at`
is `null` while the build is queued and `finished_at` until it is `built` or `failed`.
A build of the same files queued again after it finished starts a fresh entry at the
top (the job id is per content hash). The newest 50 builds are kept; read one's log
with the route below.

#### `GET /sites/by-pocket/{pocket_id}/builds/{job_id}/log`

One build's install, build and wrangler dry-run output. A `job_id` that is not this
pocket's is a `404`.

```json
{
  "pocket_id": "p_abc123",
  "job_id": "site-preview-p_abc123-9f2c…",
  "status": "failed",
  "reason": "build_failed:build_failed",
  "log": "$ bun install\n…\nerror at src/pages/index.astro:3 …",
  "log_truncated": false,
  "preview_mode": null,
  "updated_at": "2026-10-07T12:01:10+00:00"
}
```

The log is redacted before it is stored (tokens and keys, sandbox paths made
project-relative, capture keys) and capped to its last 64 KiB; `log_truncated` says
the head was cut. It is empty while the build is still running.

### Project files — `/sites/by-pocket/{pocket_id}/files`

A `project` pocket's repo, for the builder's Code view. The routes call the same
functions as the agent's file tools (`sites/project_tools.py`), so the path rules,
caps, lockfile rule and rebuild behaviour are identical (see "Project sites" under
"Sites — Agent Editing Tools"). Every route takes a session, the `sites` plan
feature and `fabric.write`; the pocket must pass the pockets read rule and belong to
the caller's workspace (another workspace's pocket is a `404`). Writes also need edit
access to the pocket. A non-project pocket is `422 sites.not_a_project`.

| Method + path | Body / query | `200` response |
|---|---|---|
| `GET .../files` | `?prefix=src/` (optional) | `{pocket_id, files: [{path, size}], file_count}` (`size` = UTF-8 bytes, sorted by path) |
| `GET .../files/content` | `?path=src/app.ts` | `{path, size, content, hash}`, the whole file (never truncated) |
| `PUT .../files` | `{files: {path: contents}, base_hashes?: {path: hash or null}}` | write response |
| `POST .../files/patch` | `{path, edits: [{old, new}], base_hash?}` | write response (`path` set) |
| `DELETE .../files` | `{paths: [path, ...]}` | write response (`deleted` set) |

The write response:

```json
{
  "pocket_id": "p_abc123",
  "written": ["src/pages/about.astro"],
  "created": ["src/pages/about.astro"],
  "deleted": [],
  "path": null,
  "lockfile_removed": [],
  "hashes": {"src/pages/about.astro": "3b1f…"},
  "verification": {
    "status": "pending",
    "build": "pending",
    "job_id": "site-preview-p_abc123-9f2c…",
    "layers": [{"name": "build", "status": "pending"}]
  }
}
```

`hash` (on a read) and `hashes` (on a write, one per written or patched file) are the
sha256 hex of the file's UTF-8 text, the same value the visual-edit route calls
`file_hash`.

**Base hashes stop the agent and the owner overwriting each other.** A `PUT` may send
`base_hashes`, mapping a path it writes to the `hash` it last read (`null` means "this
file must not exist yet"); a patch may send `base_hash`. When a file's stored hash is
not its base, the call is a `409 sites.project_file_conflict` and nothing in it is
saved:

```json
{
  "error": {
    "code": "sites.project_file_conflict",
    "message": "src/pages/index.astro changed since it was read, so nothing was saved. …",
    "details": {
      "conflicts": [
        {
          "path": "src/pages/index.astro",
          "current_hash": "9a0c…",
          "current_content": "<h1>The agent's version</h1>
"
        }
      ]
    }
  }
}
```

A file that is gone has `current_hash` and `current_content` both `null`. The check
runs against the pocket as read and again on the document the save writes, so a
change landing in between is still caught. A path left out of `base_hashes`, or a call
without the field (older clients), is written unchecked, last write wins. A base for a
path the call does not write is `422 sites.project_bad_base`. The agent's
`write_site_files` / `patch_site_file` take the same optional `base_hashes` /
`base_hash`, and `read_site_file(s)` returns each file's `hash`.

Every write saves the draft as one version, which changes the source's content hash,
and queues that hash's draft build: poll `GET .../builds/latest` (or the
native-artifact preview) with the `job_id`. `verification.status` is `passed` when
that exact source already built, `failed` with a `reason` when the tree cannot build
at all, and `unverified` when the build queue is down; the save stands in every case.

Refusals (nothing is saved): `422 sites.project_bad_path` (absolute, drive letter,
`..`, backslash, NUL, `node_modules/`, `.git/`, `.paw/`, `paw-build.json`, a real
`.env*` / `.dev.vars*` file other than `*.example`), `422
sites.project_file_too_large` (over 1 MiB), `422 sites.project_call_too_large` (over
4 MiB in one call), `422 sites.project_too_many_files` (over 200 paths),
`422 sites.project_too_large` (the project over 5,000 files / 50 MiB),
`422 site_edit.*` (an `old` that matches 0 or more than 1 time),
`422 sites.project_needs_package_json` (deleting package.json), `404
site_file.not_found` (a path to read, patch or delete that is not there).
A change to `package.json`'s dependency lists also removes a stale lockfile and lists
it in `lockfile_removed`.

#### `GET /sites/by-pocket/{pocket_id}/source-file?path=PLAN.md`

The draft's current `PLAN.md` (the agent's app or game plan, written by the
`sites-app-plan` skill) as raw text, for the chat's PLAN.md artifact card. Same auth
as the file routes (session, `sites` plan feature, `fabric.write`, pockets read rule,
workspace match; a non-project pocket is `422 sites.not_a_project`). It reads the
draft source on every call, so the card always shows the latest plan with its
milestones ticked.

`200`: the file's text, `Content-Type: text/markdown; charset=utf-8`,
`Cache-Control: no-store`, `X-Content-Type-Options: nosniff`.

Only the repo-root `PLAN.md` is served. Any other path the file routes would accept
(`docs/PLAN.md`, `src/app.ts`) is `422 sites.source_file_not_allowed`; a path they
refuse is `422 sites.project_bad_path`. A missing `PLAN.md` is `404
site_file.not_found`, a file over 1 MiB is `422 sites.source_file_too_large`, and one
holding a NUL byte is `422 sites.source_file_binary`.

**The PLAN.md artifact.** When the agent's `write_site_files` or `patch_site_file`
succeeds on the repo-root `PLAN.md`, the run records one chat artifact (the same
collector `deliver_artifact` feeds, so it lands as a `{type: "artifact", meta}`
attachment on the reply plus one `artifact` SSE event). A later write or patch of
`PLAN.md` in the same run replaces that entry (keyed on `file_id`), so the reply
carries one card with the latest size. Other files, a nested `docs/PLAN.md`, and a
failed save record nothing. The meta:

```json
{
  "file_id": "site-file:<pocket_id>:PLAN.md",
  "name": "PLAN.md",
  "mime": "text/markdown",
  "size": 1234,
  "src": "/api/v1/sites/by-pocket/<pocket_id>/source-file?path=PLAN.md",
  "kind": "site_plan",
  "pocket_id": "<pocket_id>"
}
```

`file_id` is not an upload id: viewers fetch `src` (an API path from the server root)
instead of `/uploads/{file_id}`. `kind` and `pocket_id` let the client render a plan
card.

#### `POST /sites/by-pocket/{pocket_id}/visual-edit`

Write one edit made on the preview back to the source file the clicked element came
from. Same auth as the file routes (session, `sites` plan feature, `fabric.write`,
pockets edit access, workspace match; a non-project pocket is `422`). Runs
`paw-sites-gen visual-edit` on the API host (a parse and a splice, no author code),
then saves through the same writer as `PUT .../files` (one draft version: history,
undo and Review changes see it like any file write) and queues the draft build (a
no-build site rebuilds in-process, so `build_status` is already `passed`).

```json
{
  "src": "src/App.tsx:12:5",
  "kind": "text",
  "value": "Welcome",
  "base_hash": "9b1f…"
}
```

- `src` is the element's `data-paw-src` (`<file>:<line>:<col>`). The file must be in
  the project, pass the file-route path rules and end in `.tsx`, `.jsx`, `.svelte`,
  `.astro` or `.html`.
- `kind` and `value`: `text` (string), `class` (the full class string), `attr`
  (`{"name": "src" | "href" | "alt" | "title", "value": "..."}`; a `javascript:` or
  `vbscript:` URL is refused), `delete` / `duplicate` (`null`), `move` (`"up"` /
  `"down"`).
- `base_hash` (optional): sha256 hex of the file's UTF-8 text as the client last saw
  it (a previous answer's `file_hash`). A mismatch is `409` before anything runs.

```json
{
  "ok": true,
  "pocket_id": "p_abc123",
  "file": "src/App.tsx",
  "file_hash": "4c0e…",
  "changed": true,
  "build_status": "pending",
  "job_id": "site-preview-p_abc123-9f2c…",
  "verification": {"status": "pending", "build": "pending", "job_id": "…"}
}
```

| Status | Code | When |
|---|---|---|
| `409` | `sites.visual_edit_stale` | the file moved on (`base_hash`, or the generator found no element at `src`) |
| `422` | `sites.visual_edit_not_editable` | the element's text or attribute is an expression, a prop or a loop item |
| `422` | `sites.visual_edit_parse_error` | the file does not parse |
| `422` | `sites.visual_edit_unsupported` | the generator refused the edit kind for that element |
| `422` | `sites.visual_edit_bad_src` / `_bad_kind` / `_bad_value`, `sites.project_bad_path` | the request is off the contract |
| `404` | `site_file.not_found` | `src` names a file that is not in the project |
| `501` | `sites.visual_edit_unavailable` | the server's generator has no `visual-edit` (`capabilities.text` is `false` then too) |
| `500` | `sites.visual_edit_failed` | the generator crashed or answered off the contract (logged) |

The generator's `message` is passed through on every refusal. Nothing is saved on any
non-`200` answer. A visual edit also renews the pocket's edit session (below).
`PAW_SITES_VISUAL_EDIT=0` turns visual editing (this route, the draft tags and the
capabilities) off.

#### `POST` / `DELETE /sites/by-pocket/{pocket_id}/edit-session`

The builder's "someone is visually editing this draft" signal. Same auth as the file
routes; a non-project pocket is `422`. No body.

`POST` starts or renews the session for 20 minutes and answers the native-artifact
shape for the draft plus `editing: true` and `expires_at` (ISO 8601). While the session
lasts every draft build of the pocket is source-tagged, so the first `POST` on a draft
built untagged queues the tagged copy: poll it like `GET .../native-artifact` and
reframe the preview when `build_status` reads `"none"`. Call it when a select or design
tool turns on, and again before `expires_at` while one stays on.

`DELETE` ends the session (`{"pocket_id", "editing": false}`); later builds are
untagged only. Idempotent. A lapsed session ends by itself.

#### `POST /sites/by-pocket/{pocket_id}/upgrade`

The owner's opt-in "Upgrade this site": converts an `html` site (hand-written or
imported) into a `project` site on the `static` starter, in place. Same auth as
publish: session, `sites` plan feature, `fabric.write`, pockets edit access, workspace
match. No body.

- The html source map becomes the project's file map, plus the starter's
  `paw.template.json` (`"build": "none"`) and `AGENTS.md`, and the theme file that
  starter names, `styles/tokens.css`, so the Design rail and theme edits have a file
  to write. Its background, text, primary colour and the body and heading fonts are
  read from the site's own top-level CSS rules where they can be (`@media` blocks and
  values that are not a single colour are skipped); every other token is the starter's
  light default. It declares custom properties only, with no `color-scheme` or dark
  block, so the site renders as before. Every page gets
  `<link rel="stylesheet" href="/styles/tokens.css">` first in its head. An existing
  `styles/tokens.css` is kept and only linked, and `added` lists it only when it was
  written.
- The site's own CSS is then pointed at the tokens, so a theme edit changes the
  elements that used those values. In every `.css` file and inline `<style>` block,
  a literal equal to a value the tokens file pins in its `:root` (`--background`,
  `--foreground`, `--primary`, `--font-sans`, `--font-heading`) becomes
  `var(--token)`: colours in `color`, `background(-color)`, `border(-side)-color`,
  `fill` and `stroke` (matched by value, so `#ABC`, `#aabbcc` and
  `rgb(170, 187, 204)` are the same colour; a shorthand or gradient keeps its other
  parts), whole values in `font-family` (a heading rule takes `--font-heading`), and
  whole values of the site's own custom properties (`--ink: #222` becomes
  `--ink: var(--foreground)`). Only top-level rules change. Left as written:
  `@media`, `@supports`, `@font-face` and every other at-rule block, `url()` contents,
  a `<style media=…>` block, a declaration carrying a comment, the tokens file, CSS
  under `vendor/` or `node_modules/` or named or bannered as a library (Bootstrap,
  Tailwind output, Font Awesome and the like), and any token the site's CSS already
  declares itself. Each replaced literal equals its token's value, so the page renders
  exactly as before, and running it again changes nothing. Nothing else in the files
  is touched (`data-uid` is only stamped on the preview, never stored).
- The pocket becomes `engine: "project"` with
  `site_meta.project = {"template": "static", "framework": "static", "recipes": []}`.
  `pattern` is kept. The Site doc (id, domains, signed key, integrations, leads) is
  not touched, and the live site keeps serving until the next publish.
- Undo: the old source is written as its own draft version first (label "Before the
  upgrade to a static project"), then the new source is versioned like a file write.
  Undo restores that snapshot, so the CSS comes back exactly as it was.
  `site_meta.upgraded_from` keeps `{engine, at, source_hash, version_id, version_no,
  site_meta}` (`site_meta` is the old one).
- The draft preview switches to the no-build lane at once: `verification` is the first
  draft build, normally `passed` already.

```json
{
  "pocket_id": "p_abc123",
  "engine": "project",
  "template": "static",
  "added": ["AGENTS.md", "paw.template.json"],
  "upgraded_from": {
    "engine": "html",
    "at": "2026-10-16T09:12:03+00:00",
    "source_hash": "5d1c…",
    "version_id": "6710…",
    "version_no": 7
  },
  "verification": {"status": "passed", "build": "passed", "job_id": "…", "preview_mode": "full"}
}
```

| Status | Code | When |
|---|---|---|
| `422` | `sites.upgrade_unsupported` | the site is not `html` (`capabilities.upgradable` is `false`) |
| `422` | `sites.upgrade_no_index` | there is no `index.html` at the root |
| `422` | `sites.project_bad_path` / `_bad_file` / `_too_large` | a path, a non-text file or the size is over the project limits |
| `409` | `sites.upgrade_file_exists` | the site already has `paw.template.json` or `AGENTS.md`; owner files are never overwritten |
| `409` | `sites.upgrade_conflict` | an edit landed while the upgrade ran |
| `503` | `sites.upgrade_starter_unavailable` | the static starter could not be read from the generator |

#### `POST /sites/by-pocket/{pocket_id}/upgrade/revert`

Undo the upgrade while nothing changed since: engine back to `html`, the source from
the snapshot version, `site_meta` back to what it was. Same auth. Answers
`{"pocket_id", "engine": "html", "version_no"}` (the snapshot restored from); the
restored source is recorded as a new draft version.

| Status | Code | When |
|---|---|---|
| `422` | `sites.upgrade_not_upgraded` | the site is not an upgraded project |
| `409` | `sites.upgrade_revert_stale` | the source changed after the upgrade (undoing would lose the edits; restore a version instead) |
| `409` | `sites.upgrade_snapshot_missing` | the snapshot version is gone |
| `409` | `sites.upgrade_conflict` | an edit landed while the undo ran |

#### `POST /sites/by-pocket/{pocket_id}/upgrade/tokens`

Opt-in re-run of the CSS-to-tokens step for a site already on the `static` starter,
such as one upgraded or imported before that step existed. Same auth, no body. Every
page is linked to `styles/tokens.css` and the site's CSS is rewritten to the values
that file pins, with the rules described under `POST .../upgrade` (a token the file
also sets inside `@media`, or sets to a `var()`, is not used). Rendering does not
change. It saves only when something changed, as one draft version labelled "Pointed
the site's CSS at its theme tokens". A site untouched since its upgrade keeps its
undo: `site_meta.upgraded_from.source_hash` moves to the new source, and undo still
restores the snapshot from before the upgrade. Nothing is migrated in bulk; the owner
or a caller runs this per site.

```json
{
  "pocket_id": "p_abc123",
  "changed": true,
  "rewritten": ["index.html", "site.css"],
  "verification": {"status": "passed", "build": "passed", "job_id": "…", "preview_mode": "full"}
}
```

| Status | Code | When |
|---|---|---|
| `422` | `sites.tokens_unsupported` | the site is not a `static` project with a `styles/tokens.css` |
| `409` | `sites.upgrade_conflict` | an edit landed while it ran |

#### Importing a site: `POST /sites/import`, `POST /sites/import/from-url`

Both copy modes create a new site on the one site model: a `project` pocket on the
`static` starter (`pattern: "imported"`,
`site_meta.project = {"template": "static", "framework": "static", "recipes": []}`),
published through the no-build lane. The zip route answers the `SiteResponse` with
`engine: "project"`; `from-url` with `mode: "copy"` answers `202` and its queued
pocket is already a static project (one placeholder page) until the crawl lands.

- The site's files go through the generator's `import` first (forms rewired to the
  capture API), then the starter's `paw.template.json` and `AGENTS.md` are added
  (an imported file of the same name is kept) and a `styles/tokens.css` themed from
  the site's own CSS is linked from every page, with that CSS pointed at the tokens,
  as in `POST .../upgrade`.
- A project source map holds text only. Images and video (PNG, JPEG, GIF, WebP, MP4,
  WebM) are stored on the public asset rail and every reference to them (`src`,
  `href`, `poster`, `srcset`, CSS `url()`) is rewritten to the stored URL. Other
  binary files (fonts, icons, documents), or all of them when the deployment has no
  public bucket, point back at the source site on a URL import and are left out on a
  zip import, each with a line in `import_report.warnings`.
- A zip whose own `paw.template.json` needs a build step is `422
  sites.import_not_static`. When the static starter cannot be read the import is
  `503 sites.upgrade_starter_unavailable` before anything is minted.

`mode: "rebuild"` mints nothing: it captures a design brief, and the /sites agent
builds a new project from a template from it (`static` unless the brief is a
live-data site), like any create.

### Site images — `/sites/by-pocket/{pocket_id}/assets`

Three endpoints for the images a site DISPLAYS. Added 2026-08-31
(feat/sites-public-asset-uploads).

**Why a separate rail exists.** A published site is read by anonymous visitors, so
an image it shows needs an address with no credential and no expiry. Neither URL
the rest of this API mints qualifies: `StorageAdapter.presigned_get` expires (S3
caps a presign at 7 days, and the site outlives it), and `/api/v1/uploads/{id}` —
what the screenshot capture and the `deliver_artifact` tool hand back — is
auth-gated, so it 401s for exactly the visitor the site exists to serve. The bytes
cannot ride the build either: the generator takes a **text-only** `source` map, and
its base64 `assets` sideband is rejected for every engine except `html`.

| Method | Path | Gate |
|---|---|---|
| `POST` | `/sites/by-pocket/{pocket_id}/assets` | `fabric.write` |
| `GET` | `/sites/by-pocket/{pocket_id}/assets` | `fabric.read` |
| `DELETE` | `/sites/by-pocket/{pocket_id}/assets` | `fabric.write` |

`POST` takes `multipart/form-data` with a single `file` part and returns
`{key, url, mime, size, filename}`. `url` is absolute, unsigned and permanent —
embed it verbatim. `GET` returns `{assets: [...]}`. `DELETE` takes `{"key": "..."}`
and answers 204.

**Images only, and that is the security boundary.** PNG, JPEG, GIF and WebP are
accepted; the type is decided by **magic bytes**, never by the part's
`Content-Type`, because on a public origin a caller who can label arbitrary bytes
`image/png` can host arbitrary content under our name. SVG is refused even though
it is an image: it is an XML document that executes script. Cap is 10 MB, and — as
with `/sites/import` — that gates PROCESSING, not ingress; Starlette spools the
whole body first, so bounding the raw request is the fronting proxy's job.

**Documents are NOT this rail.** A PRD or spec is agent *input*, not site content,
and publishing a customer's requirements doc to an unauthenticated bucket is a data
leak. Documents keep going through the private upload rail (`/api/v1/uploads`).

**Keys are `sites-assets/{workspace_id}/{pocket_id}/{sha256[:16]}-{stem}{ext}`** —
tenant-scoped, so no workspace can name another's object, and content-addressed, so
re-uploading the same file is free and the year-long immutable `Cache-Control` on
the object is safe. `DELETE` re-checks that prefix and refuses anything outside it.

**Configuration — `S3_PUBLIC_BUCKET`.** The rail needs
`POCKETPAW_UPLOAD_ADAPTER=s3` **and** `S3_PUBLIC_BUCKET` (a bucket whose objects
are world-readable; uploads carry `ACL=public-read`). `S3_PUBLIC_BASE_URL`
optionally puts a CDN or custom domain in front; unset, the URL is path-style over
`S3_ENDPOINT`. With no public bucket configured every endpoint answers **503** and
says so — there is deliberately no fallback to the private bucket, because a link
that 403s for every visitor fails later and looks like a broken site rather than a
missing setting. There is no local-disk equivalent: serving public assets from the
dashboard's own origin is a strictly worse place for visitor-facing bytes than a
separate bucket origin.

**The agent reads them via `list_site_assets`** (MCP, on the sites-manager server),
so a generated page uses the owner's real logo instead of a stock photo. Workspace
comes from the per-stream identity, never from the tool arguments.

#### Studio media for a site — `/assets/generate` and `/assets/from-studio`

Two more endpoints let the builder UI put Studio media on the rail. Both share the
agent's `generate_site_image` / `generate_site_video` implementation
(`sites.media_generation`), are gated on `fabric.write`, refuse a pocket outside the
caller's workspace with **404**, and answer **503** with no public bucket.

| Method | Path | Gate |
|---|---|---|
| `POST` | `/sites/by-pocket/{pocket_id}/assets/generate` | `fabric.write` + early access |
| `POST` | `/sites/by-pocket/{pocket_id}/assets/from-studio` | `fabric.write` |

Both return the same body. `assets` items have the list/upload shape; for a video,
`assets` is the clip and `poster` its poster frame (also on the rail), otherwise
`poster` is `null`. `errors` lists image attempts that failed while others worked.

```json
{
  "assets": [{"key": "sites-assets/ws/pk/3fa9…-harbour-1.png", "url": "https://…", "mime": "image/png", "size": 48213, "filename": "harbour-1.png"}],
  "poster": null,
  "generation_id": "site-1a2b3c4d5e6f7a8b",
  "errors": []
}
```

**`POST …/assets/generate`** body:

```json
{"kind": "image", "prompt": "Golden hour over a quiet harbour", "count": 2, "aspect_ratio": "16:9"}
{"kind": "video", "prompt": "slow dolly in", "image_url": "https://…/sites-assets/ws/pk/…png", "duration": 5, "aspect_ratio": "16:9"}
{"kind": "video", "prompt": "slow aurora of brand colours with drifting rings", "engine": "motion"}
```

- `kind` `"image"|"video"`; `prompt` 1–2000 chars, not blank (else **422**).
- `count` 1–4, images only (`count` > 1 on a video is **400**).
- `aspect_ratio` defaults to `16:9`. Images: `1:1 16:9 9:16 4:3 3:4 3:2 2:3`;
  video: `16:9 9:16 1:1`. Anything else is **400**.
- `image_url` and `duration` (`5|10`, default 5) are video only (**400** on an image).
  `image_url` switches to image-to-video and must be one of **this pocket's** public
  asset URLs or an `/api/v1/media/<name>` stamped with this workspace's owner token.
  Anything else, including any other URL, is **400**; the server never fetches it.
  The agent's `generate_site_video` tool goes through the same check. A legacy
  untagged Studio image (saved before every write stamped an owner) can't be
  animated by URL: copy it onto the site with `from-studio` first, then pass the
  resulting asset URL.
- `engine` (video only, **400** on an image) picks how the clip is made:
  - `"generative"`: photoreal footage from fal (Kling). Needs `FAL_AI_API_KEY` on
    the server; without it the call is **503** and nothing is spent.
  - `"motion"`: animated typography, shapes and brand graphics. An LLM writes a
    HyperFrames composition animated with anime.js v3, the HyperFrames CLI lints
    and renders it to MP4 in headless Chrome, and ffmpeg takes the poster at 0.5s.
    No generative model; the clip is a seamless loop sized for a hero background.
    With `image_url`, the image becomes the base layer with a slow Ken Burns move.
    A server without the renderer (Node 22+, the pinned `hyperframes` CLI, Chrome,
    ffmpeg) answers **503** with the missing piece named. The composition is
    untrusted (an LLM wrote it from the prompt), so the render browser is cut off
    the network (a preloaded guard gives Chrome a dead proxy and no DNS; only the
    CLI's own project file server is reachable), the CLI gets an allow-listed
    environment with no server secrets, and the HTML must pass an allow-list:
    known tags only, the vendored anime.js as the only script, no URLs except
    `#fragments` and the provided image, no network/eval/navigation APIs in JS.
    One motion job runs per workspace and 1–2 per process; with no slot free
    within 15s the call is **503** "busy, try again shortly". The whole job is
    capped at 280s. (A background job with polling is the planned replacement
    for this synchronous request.) Configure with
    `POCKETPAW_HYPERFRAMES_CMD` (default `npx --yes hyperframes@0.8.181`; the
    enterprise image sets `hyperframes`), `POCKETPAW_HYPERFRAMES_CONCURRENCY`
    (renders per process, 1–2, default 1) and `POCKETPAW_SITES_MOTION_MODEL`
    (the composer model; default the deployment's default chat model).
  - `"auto"` (the default when omitted): `generative` when a fal key is
    configured, otherwise `motion`.
  Anything else is **422**. The Studio history row's `model` is the fal endpoint
  for generative and `hyperframes-animejs` for motion.
- A provider or storage failure is **502** with the reason and what to do next.
  An unpaid early-access workspace gets **403** `early_access.not_available`.
- The generation is recorded in the Studio history with `source: "sites"` and the
  pocket id; `generation_id` is that row's id. A video renders synchronously and can
  take minutes. Generation is not metered yet (SM-2).

**`POST …/assets/from-studio`** body: `{"generation_id": "gen_…"}`. Copies an
existing, succeeded Studio generation of this workspace onto the site: every image
of an image generation, or the clip of a video plus its poster (`posterUrl`) as
`poster`. Bytes are read from the generation's own stored media (the private media
adapter, or this workspace's prefix on the public rail), never from a URL. Names
come from this workspace's own history record, so legacy untagged files copy fine;
only a name stamped with another workspace's token is refused. Keys are
content-addressed, so copying the same generation twice returns the same keys. A
missing or another workspace's generation is **404**; one still running is **409**;
a non-image/video generation (audio) is **400**.

**Finding generations for a site.** `GET /studio/generations` takes optional
`?source=` (`studio` | `sites`) and `?pocket_id=` filters, so the builder can list
what was generated for one site (`?source=sites&pocket_id=<id>`). Omitting both
returns the workspace's whole history, as before.

**A cold miss builds in an ephemeral Daytona sandbox, not in this process (SP-2).**
It used to shell out to `bun` here, which works on a laptop and cannot work in the
deployed API container — there is no toolchain, so every cold preview raised and
reached users as `sites.generator_failed`. The build is now handed to the same
ephemeral lane the async publish path has used since SL-3: the API scaffolds nothing
and returns immediately, a worker scaffolds, installs and builds in a throwaway
sandbox, and writes the resulting `{body_html, css}` into the artifact store under
the content hash this call looked up. The per-site capture key is scrubbed out of the
job payload before it reaches Redis or the sandbox.

Because a miss now costs a sandbox rather than a local subprocess, the cache check is
what keeps an editing session affordable — measured in-sandbox build times are 8.70s
(react) and 14.67s (svelte), before sandbox create, upload and teardown.

**Auth is `fabric.write`, not a read scope,** because a cold miss still **queues an
armed build**: the build carries a builder origin so the generator stamps `data-uid`
on the editable leaves and embeds the edit manifest — the endpoint spends a sandbox,
so it is not a pure read. The builder origin is resolved
from the request's `Origin` header, falling back to the configured
`PAW_SITES_BUILDER_ORIGIN` when absent (the same precedence as `/editable` and
`/dev-preview`), so the call works with no header.

**Origin stability — the pre-warm must match the view.** The builder origin is part
of the content hash, so a pre-warm only saves a view a build when it builds with the
**same** origin that view resolves. A browser view resolves its origin from the
request `Origin` header (the dashboard origin), so `POST /sites/publish` and
`POST /sites/by-pocket/{id}/leaf-edits` thread their request `Origin` into the
background pre-warm — otherwise the pre-warm would fall back to
`PAW_SITES_BUILDER_ORIGIN` while the view uses the dashboard origin, the two hashes
would differ, and every view would stay a cold miss. Chat-agent / MCP publishes and
edits have no request origin, so their pre-warm keeps the env fallback: **set
`PAW_SITES_BUILDER_ORIGIN` to the dashboard origin** (e.g.
`https://paw.example.com`, not the `http://localhost:8888` default) in every
deployment so that fallback matches the origin views ask for — a belt-and-braces
default even where the request `Origin` is threaded.

**CSS reader is path-traversal-guarded.** Stylesheet `href`s from the built
`index.html` are resolved against the build tree (relative `./_app/…` and
absolute `/_app/…` hrefs both) and each resolved path is checked to be contained
inside the tree before it is read — a `../` traversal in a hand-authored
component's `<link>` is refused.

Errors:

| HTTP | Code | When |
|------|------|------|
| 422 | `pocket.no_native_edit_lane` | The pocket has no source map to serve (ripple). Renamed from `pocket.not_svelte_site` in RX-2, when react joined the lane. |
| 404 | `pocket.not_found` | Unknown pocket id. |
| 403 | `pocket.access_denied` | The caller lacks access to the pocket. |
| 503 | `sites.preview_build_unavailable` | The armed build could not be QUEUED (the job queue is unreachable). Retryable. A failed enqueue is deliberately an error rather than a pending response — a job id for a job nobody will run makes a client poll forever. A build that queues and then FAILS is not an error here: it comes back `200` with `build_status: "failed"` and a rung in `build_reason`. |

## Sites — Secrets

Runtime secrets for a site's Worker (a Stripe key, a webhook signing secret). The agent
asks for one by name (`request_site_secret`); the pocket owner types the value into the
builder; publishing binds every set secret as a `secret_text` binding, read in the
Worker as `env.<NAME>`. **No endpoint, tool or event ever returns a value.** Values are
encrypted at rest with the deployment Fernet key (`CLOUD_ENCRYPTION_KEY`); without it,
`PUT` answers 422 `cloud.encryption_key_missing`.

Secrets are keyed by pocket, so they exist before the first publish. Names are
`UPPER_SNAKE_CASE`: a letter first, then `A-Z`, `0-9` or `_`, at most 64 characters.
At most 50 secrets (set or pending) per site.

| Method | Path | Workspace gate | Pocket gate |
|---|---|---|---|
| `GET` | `/sites/by-pocket/{pocket_id}/secrets` | `fabric.read` | edit access (owner, team, `shared_with`, or a workspace-visible pocket) |
| `PUT` | `/sites/by-pocket/{pocket_id}/secrets/{name}` | `fabric.write` | pocket owner |
| `DELETE` | `/sites/by-pocket/{pocket_id}/secrets/{name}` | `fabric.write` | pocket owner |

A pocket in another workspace is a 404 for every route, owner or not.

**`GET`** returns:

```json
{
  "pocket_id": "...",
  "can_manage": true,
  "secrets": [
    {"name": "STRIPE_KEY", "status": "set", "description": "", "requested_by": null,
     "requested_at": null, "updated_at": "2026-10-07T10:00:00Z"},
    {"name": "RESEND_KEY", "status": "pending", "description": "Resend API key for the contact form",
     "requested_by": "agent", "requested_at": "2026-10-07T09:58:00Z", "updated_at": null}
  ],
  "pending": [ /* the status == "pending" subset of secrets */ ]
}
```

`can_manage` is true only for the pocket owner; the builder shows editors the list
read-only. `updated_at` is when the value was last set.

**`PUT`** takes `{"value": "..."}` (non-empty, at most 8 KB as UTF-8) and returns one
item in the shape above (`status: "set"`). Setting a pending secret fills the request.
**`DELETE`** removes a secret or a pending request and answers 204.

| HTTP | Code | When |
|------|------|------|
| 422 | `sites.secret_name_invalid` | The name is not `UPPER_SNAKE_CASE` or is over 64 characters. |
| 422 | `sites.secret_value_empty` | `PUT` with an empty or whitespace value. |
| 413 | `sites.secret_too_large` | `PUT` with a value over 8 KB. |
| 422 | `sites.secret_cap` | The site already has 50 secrets or requests. |
| 403 | `sites.secret_not_owner` | `PUT` / `DELETE` by anyone but the pocket owner. |
| 403 | `pocket.access_denied` | `GET` without edit access to the pocket. |
| 404 | `pocket.not_found` | Unknown pocket, or a pocket in another workspace. |
| 404 | `site_secret.not_found` | `DELETE` of a name that has no row. |

**Agent tools** (sites-manager MCP server, on `SITES_TOOL_IDS`):

- `request_site_secret(pocket_id, name, description)` leaves a pending request and
  returns `{ok, pocket_id, secret: {name, status, description, requested_by,
  requested_at, updated_at}, message}`. It never takes a value (the schema has no
  `value` property and forbids extra ones). Asking for a secret that is already set
  keeps the value and answers `status: "set"`.
- `list_site_secrets(pocket_id)` returns `{ok, pocket_id, secrets: [{name, status,
  description}]}`.

**Realtime.** `site.secret_requested` (a pending request was created or refreshed) and
`site.secret_updated` (`status` is `"set"` or `"deleted"`) go over the workspace bus to
the pocket owner and the acting user only. Payload: `{workspace_id, pocket_id, name,
status, owner, user_id}` plus `description` and `requested_by` on a request. The chat
run that asked also gets a per-run SSE `site_secret_requested` with
`{pocket_id, secret}`, so the input card can render inline.

**Publish.** A missing required secret refuses the deploy with 422
`sites.secrets_missing`, naming each one to set; see
[Sites bundle deploys](deployment/sites-bundle-deploys.md#secrets). The site delete
cascade removes every secret and request for the site (best effort, logged).

## Sites — Visitor Analytics

SA-4. `GET /sites/{site_id}/analytics` serves a published site's visitor numbers
for the builder's Analytics panel. The rows come from Cloudflare Workers Analytics
Engine, written by the pageview counter a paid site's publish deploys in front of
it (SA-1/SA-2). Source: `ee/pocketpaw_ee/sites/router.py`.

Authenticated, workspace-scoped, `fabric.read`, and behind the same `sites` plan
feature as the rest of the router. Tenant-scoped on the request context, so a site
in another workspace is a `404` — the same as every sibling per-site read.

### `GET /sites/{site_id}/analytics`

| Query | Type | Default | Notes |
|-------|------|---------|-------|
| `window` | string | `7d` | One of `24h`, `7d`, `30d`, `90d`. Anything else is a `422`. The set is closed because the Analytics Engine SQL endpoint has no parameter binding, so this is a query-safety control rather than only input validation. `90d` is the longest window that can return anything: Cloudflare retains the rows for three months. |

**Read `status` first.** Three different customer situations produce an empty
panel, and they are three different sentences:

| `status` | Means | What fixes it |
|----------|-------|---------------|
| `ok` | A counter is up and the numbers are real. **They may legitimately be zero.** | Nothing — this is a report about the site's traffic. |
| `not_entitled` | The site's plan does not include analytics, so nothing was ever recorded. | Upgrading the site's plan, then republishing. |
| `never_counted` | The plan includes it, but no publish has yet deployed a counter. Nothing is recording. | Republishing the site. Upgrading alone does **not** backfill — history begins at the publish that first carried a counter, because no rows exist before it. |

**A failed read is not a status.** If the Analytics Engine query fails, the
endpoint returns an **error response**, never a `200` carrying zeros. A client that
maps an unknown status to "no data" would otherwise render a Cloudflare outage as a
quiet week, which is the one failure this shape exists to prevent.

**Every metric is `null` unless `status` is `ok`.** Not `0` — a client that renders
the numbers without reading the status shows blanks rather than a confident zero.

Response `200`:

```json
{
  "site_id": "68b6f2c1a4d3e50012ab34cd",
  "window": "7d",
  "status": "ok",
  "counting_since": "2026-08-14T10:22:41+00:00",
  "retention_days": 90,
  "pageviews": 1280,
  "visitors": 431,
  "top_pages":  [{"label": "/",         "pageviews": 800, "visitors": 300}],
  "referrers":  [{"label": "(direct)",  "pageviews": 700, "visitors": 190}],
  "countries":  [{"label": "US",        "pageviews": 900, "visitors": 320}],
  "devices":    [{"label": "desktop",   "pageviews": 760, "visitors": 250}],
  "unrecorded": []
}
```

- `counting_since` is when this site's visitors started being counted, ISO-8601 in
  UTC, and `null` when nothing is counting. It is what makes an honest chart
  possible: the series begins here, not at the site's creation, and a window
  reaching further back is reaching into time nobody recorded.
- `retention_days` is how far back the data goes, and it is on the wire so a UI can
  explain why the earliest date it offers is the one it offers, rather than looking
  like it lost the data. **Read the field; do not copy the number into a client.**
  Cloudflare keeps a row for three months and there is no rollup store behind it, so
  anything older is gone rather than summarised — and a client holding its own `90`
  will keep displaying it after the day that stops being true.
- Each breakdown is a **top-10** list ordered by pageviews. Its `visitors` is a
  distinct count **within that row** and does **not** sum to the response total: one
  visitor who reads three pages is one visitor overall and one visitor on each of
  three rows. Summing the column gives a number that means nothing.
- A blank dimension is **named, never dropped** — `(direct)` for a referrer (a direct
  visit or a same-site link), `(unknown)` for a country Cloudflare could not
  geolocate. Dropping those rows would inflate every remaining share.
- `unrecorded` names the dimensions the stored row cannot answer **at all**, as
  opposed to answered-and-empty. A dimension listed here is `null` rather than `[]`,
  because an empty list reads as "none of these exist" and an omitted field is
  indistinguishable from a version skew. In practice the only dimension that can
  appear here is `devices`, and it means **this site has not published a counter that
  records devices yet** rather than a permanent gap. It clears once the site is
  republished and takes traffic. Render the name, not a chart of one bar called
  unknown.

**A visitor is per-day.** The counter identifies a visitor by a salted one-way hash
that rotates at UTC midnight and never leaves a cookie, so somebody who returns
tomorrow counts as two visitors. That is the privacy design rather than a rounding
error, and no join across days is possible even in principle.

**Sampling is accounted for.** Analytics Engine downsamples a hot index and reports
the rate per row, so the aggregates weight by it. A plain row count would
under-report precisely the busiest sites.

**Cached for 60 seconds per site and window.** Analytics Engine bills read queries
against a small daily account-wide allowance, and this panel's usage pattern is
somebody reloading it. The cache is in-process, so a second API replica keeps its
own; only successful reads are cached, so an outage is not extended past its end.

Errors:

| HTTP | Code | When |
|------|------|------|
| 404 | `site.not_found` | Unknown, malformed, or cross-tenant site id. |
| 422 | `sites.invalid_analytics_window` | `window` is not one of the four accepted values. |
| 422 | `sites.cloudflare_error` | The Analytics Engine query failed — a non-2xx, an unparseable body, or a `200` with no data array. Includes Cloudflare's own message. A `403` here usually means the API token is missing the **Account Analytics Read** permission, which is a different scope from the ones the deploy paths use. |
| 422 | `sites.cloudflare_unconfigured` | `PAW_CF_ACCOUNT_ID` / `PAW_CF_API_TOKEN` / `PAW_CF_ZONE_ID` are not all set. |

### What the `analytics` grant buys

Visitor counting is a **paid grant on the site's own plan**, not a floor one. It rides
the `analytics` member of the plan's Cloudflare feature set, and it needs the tier
**and** an active subscription — a cancelled site keeps its `plan_tier` string, so
reading the tier alone would keep counting for a site that stopped paying.

| Per-site tier | Monthly | Buys analytics |
|---------------|---------|----------------|
| `free` | $0 | no |
| `site` | $7 | yes |
| `staff` | $19 | yes |

The legacy keys resolve to what they always paid for: `basic` reads as `free`, `pro`
as `site`, `business` as `staff`. The org-scoped tiers (`studio`, `agency`) are not
legal values for a site's own `plan_tier`, and one appearing there resolves to the
free floor rather than to its own capabilities.

**Upgrading does not backfill, and this is the thing customers hit.** A site's history
begins at the publish that first deployed a counter, because nothing existed to record
before it. Buying the plan changes what the next publish deploys; it cannot create
rows for the weeks that went uncounted. The sequence that works is upgrade, then
republish — and until that republish the endpoint answers `never_counted`, which is
the panel's cue to ask for a republish rather than to draw a flat line at zero.

The same applies in reverse. A publish that deploys no counter clears
`counting_since`, so a site that lapsed to free and later re-upgraded reports
`never_counted` until it is republished, rather than claiming a start date from an era
that stopped recording months ago.

**Every engine counts, in one of two shapes.** A build with no server entry (`html`,
`react`, a *static* `svelte` site) gets a counter that serves the page through the
`ASSETS` binding. A build that emits its own `_worker.js` (`ripple`, a *dynamic*
`svelte` site) gets a shim that imports that worker, counts, and returns its response
untouched. Which shape a site gets is decided by its **build output**, not by its
engine name, which is why `svelte` appears on both sides.

One case still does not count, and it is not an engine: a dynamic site provisioned
through the durable provision job, which cannot resolve a plan from what it holds. Such
a site is entitled and still answers `never_counted` however often it is republished.
The [engineering note](design/2026-09-02-sites-visitor-analytics.md) has the table and
the tracking issue.

### `GET /sites/{site_id}/entitlements` — the pre-check

Same auth, same tenant scoping, same `404` on a cross-tenant site. It answers what the
site may do, so a surface can disable a control and name the reason instead of
offering a button that 402s.

Response `200`:

```json
{
  "site_id": "68b6f2c1a4d3e50012ab34cd",
  "plan_tier": "site",
  "subscription_active": true,
  "badge_required": false,
  "custom_domain": true,
  "max_domained_sites": null,
  "domained_sites_used": 0,
  "domain_slots_available": true,
  "analytics": true,
  "concierge_entitled": false,
  "concierge_enabled": false
}
```

- `analytics` says whether this site's plan buys visitor counting. It is resolved by
  the same predicate the publish path gates the counter on, so a site whose publish
  counted cannot be a site whose read refuses.
- `subscription_active` separates a lapsed paid site from one that never had the
  capability. The tier stays recorded; only the payment stopped, and the UI should say
  which.
- `max_domained_sites` is `null` for uncapped. It reports what the plan grants, while
  `domain_slots_available` reports what the gate will actually do — they differ when
  enforcement is off.
- The custom-domain allowance is per site. On the free plan every site may carry its
  own domain (apex + `www`), and `domain_slots_available` turns false only once THIS
  site holds both. Another site holding a domain never closes it.
- `domained_sites_used` is kept for older clients and is always `0`.

**`analytics` is a pre-check, not the answer.** The analytics endpoint's `status` stays
authoritative, because entitlement alone cannot separate "your plan does not include
this" from "it does, and you have not republished since you upgraded". Those are two
different sentences and two different buttons. Use this field to disable the panel
before the call; use `status` to decide what the panel says.

## Sites — Transfer to Another Workspace

Wave 3 of the sites lifecycle. A site could be created, published, edited and paid
for, but never handed to anyone else. These four endpoints move one between
workspaces.

**It is an offer and an accept, not one call.** A single endpoint would authorise
only the sender, which would let anyone who owns a site push it — with its leads and
its custom domains — into any workspace whose id they could name. The receiving
tenant consents by accepting.

**Nothing on Cloudflare moves.** The Worker, the D1 database, the custom hostnames
and the Worker routes are all untouched, and the site keeps serving throughout. What
changes is which workspace the records belong to.

| Resource | What happens |
|---|---|
| Site document, pocket | **Move.** `workspace` and `owner` are re-keyed; the pocket's `shared_with` is emptied, because those users belong to the workspace it just left |
| Leads | **Move.** Re-keyed to the destination |
| Site `_id`, Worker script name, public URL | **Preserved, deliberately.** The id IS the script name and the subdomain — see below |
| Cloudflare Worker, D1 database | **Stay put.** The D1 binding is by database id, so ownership changes in our records only |
| Custom hostnames, Worker routes | **Stay.** They live on our zone and point at a script that has not changed |
| Public images (R2) | **Cannot move.** The object key contains the source workspace id and is baked into an immutable, year-cached URL inside the deployed HTML *and* the pocket's stored spec, which nothing rewrites. Copying them to a new prefix would buy nothing and purging the source would blank every image on a live site. The source prefix is recorded on `Site.asset_source_prefixes` so teardown can still reclaim them |
| Concierge transcripts | **Stay with the source.** They live on `ChatRun` rows keyed on workspace and session, and they hold free text a visitor typed. Moving personal data into a tenant that has never held it is the direction that needs consent |
| Analytics | **Cannot move.** Cloudflare Analytics Engine rows were written under the old ids and age out on their own three-month retention |

**Why the site id is preserved.** `_live_object_id` derives the Site `_id` from
`(workspace, pocket_id)`, and that same value is the Worker's script name and the
subdomain the page is served at. Re-deriving it on transfer would rename a live
Worker and move a public URL while every custom-domain route kept resolving to the
old script. So the row keeps the id it was minted with, and `Site.identity_workspace`
records which workspace minted it — without that stamp, the next publish in the new
workspace would derive a different id, insert a second Site document, upload a second
Worker and serve it at a second address, forking the site in two. Rows that have
never been transferred carry `""` there and take the original derivation unchanged.

**A paid site cannot be moved.** A paid site is charged against the *source*
workspace's credit balance, and the renewal sweeper debits whichever workspace the
row names — so re-keying it would start charging the destination for a plan its
members never bought. Drop the site to the free plan first; the new workspace can
upgrade it again from its own balance.

### `POST /sites/{site_id}/transfer`

Offer the site to another workspace. Requires `fabric.write`, and the caller must be
the site's **owner** (not merely a workspace admin — the permission layers here are
known to disagree with one another, and widening this needs its own audit).

```json
{ "destination_workspace_id": "665f1c2a9e4b7d3f8a1c2b04" }
```

Returns the offer. Refusals carry a stable code: `transfer.not_owner` (403),
`transfer.blocked_by_workspace` (403), `transfer.site_is_paid` (409),
`transfer.deleting` (409), `transfer.already_offered` (409),
`transfer.same_workspace` (422). An unknown destination is a 404.

### `DELETE /sites/{site_id}/transfer`

Withdraw an offer that has not been accepted. Owner-only, source side.

### `GET /sites/transfers/incoming`

Sites other workspaces have offered to **this** one. Requires `fabric.read`.

This is the one sites read not anchored on the caller's `workspace` — it cannot be,
since an offered site still belongs to the sender until it is accepted.
`transfer_to_workspace` is the tenant filter instead, and only an owner of the
sending side can write it. The payload is deliberately thin (site id, name, url,
source workspace, who offered it, when) and never carries the signed key, the capture
config, the lead count or the client record.

### `POST /sites/transfers/{site_id}/accept`

Accept an offer and take ownership. Requires `fabric.write` in the destination, and
the caller must be a **member** of it — checked against their own user record, not
against the workspace named in the request header, since a header is a request rather
than a credential. A workspace the offer does not name gets a 404 rather than a 403:
saying "that site was offered elsewhere" would confirm the site exists to a tenant
with no business knowing that it does.

Synchronous, unlike delete — every step is a local write, so there is nothing to
poll. The re-key is still ledgered (`Site.transfer_ledger`), because a crash part-way
would leave ownership split across two tenants; accepting again resumes from the step
that stopped rather than repeating the ones that finished.

The steps, in order: `ownership` (the Site and its pocket together), `records` (the
site's leads), `secrets` (the per-site secrets), `assets` (the public image prefix is
recorded, not copied), `finalize`. The `secrets` step re-keys every `SiteSecret` row of
the pocket to the destination with its name, pending/set state and `managed_by` tag
unchanged; values are not re-encrypted because the encryption key is deployment-wide,
and no value is read, logged or returned. If the destination already has a secret of
the same name (its agent asked for it after the pocket moved), a value the new owner
set is kept and a pending request is replaced. A failure there leaves the transfer
`failed` with `transfer_reason: "secrets:<cause>"`, and accepting again resumes at that
step.

### Forbidding transfers out

`WorkspaceSettings.site_transfers_allowed` (default `true`). A site leaving takes its
leads with it, so an admin can forbid the outbound half outright. Only the source
side is gated — the receiving side is governed by consent, not by a setting.

## Sites — the foreign-origin concierge

A concierge on a site **PocketPaw does not host** — a Squarespace page, a
hand-rolled marketing site. There is no Worker to deploy, so instead of a publish
the owner buys a credential: a `Site` row with `foreign_origin: true`, a
world-visible `signed_key`, and the origins the embed is valid from. The snippet
goes on the page they already own. Source: `ee/pocketpaw_ee/sites/router.py`,
`ee/pocketpaw_ee/sites/service.py`.

| Method | Path | Action |
|--------|------|--------|
| `POST` | `/sites/by-pocket/{pocket_id}/foreign-concierge` | `fabric.write` **and** `sites.buy_plan` |
| `GET` | `/sites/by-pocket/{pocket_id}/foreign-concierge` | `fabric.read` |
| `POST` | `/sites/by-pocket/{pocket_id}/foreign-concierge/rotate-key` | `fabric.write` |
| `POST` | `/sites/by-pocket/{pocket_id}/foreign-concierge/rebind` | `fabric.write` |

**Prove the domain first.** `POST /sites/origins/claims` mints a token bound to
(workspace, host); publish it at `/.well-known/paw-verify` or as a
`<meta name="paw-verify">` in the origin's `<head>`; `POST /sites/origins/verify`
reads it back off the live domain. The bind refuses an origin that has not been
through this, and refuses one whose proof is over **30 days** old — the same
window the grounding crawl applies, so a bind can never sell a concierge that the
next crawl will refuse to feed.

### `POST .../foreign-concierge` — buy or resolve

```json
{ "allowed_origins": ["https://brewco.example"], "name": "Brew Co" }
```

**It charges $19/month from the workspace credit wallet, and it is idempotent.**
The first call mints and debits; every call after it returns the same concierge
and debits nothing, so a double-clicked button is a 200 with the same `site_id`
rather than a second purchase. The guarantee is a derived primary key — a
duplicate insert fails before the debit — which is why the endpoint calls the
resolve-or-buy layer and never the always-mints primitive underneath it.

`allowed_origins` and `name` apply to the **first** bind only. An existing
concierge comes back untouched: widening a live allowlist from a call that reads
as "make sure this exists" would be a way around the verified-origin gate, one
bind at a time. There is deliberately no `scopes` field — what a world-visible
embed key may do is the model's baseline, not the caller's to widen.

`sites.buy_plan` sits at ADMIN. A member gets 403 `sites.plan_purchase_forbidden`
on the bind and still gets the `GET`, so "does one already exist" never needs an
admin.

Response (all four endpoints share it):

```json
{
  "exists": true,
  "site_id": "68c1f0...",
  "pocket_id": "pk-brewco",
  "name": "Brew Co",
  "site_key": "site_key_kP3...",
  "embed_snippet": "<!-- Paw Bar concierge (embedded at publish) -->\n<script src=\"https://api.pocketpaw.dev/api/v1/paw-bar/widget.js\" data-paw-bar-embed=\"1\" data-site-key=\"site_key_kP3...\" data-widget-id=\"w_9f2\" data-endpoint=\"https://api.pocketpaw.dev/api/v1\" async></script>",
  "widget_id": "w_9f2",
  "agent_id": "ag_71c",
  "origins": [
    {
      "host": "brewco.example",
      "verified": true,
      "verified_at": "2026-09-01T10:22:04",
      "verification_fresh": true
    }
  ],
  "plan_tier": "staff",
  "subscription_status": "active",
  "renewal_date": "2026-10-19T00:00:00",
  "concierge_available": true,
  "concierge_entitled": true,
  "concierge_enabled": true,
  "concierge_exists": true
}
```

`concierge_available` is the public seams' answer: created **and** switched on
**and** sold by the plan. Because it is an AND it cannot say which half is
missing, so the response also carries each half on its own:

| Field | Means |
|-------|-------|
| `concierge_entitled` | the site's plan sells a concierge (always `true` when sites billing is not enforced) |
| `concierge_enabled` | the owner's switch; a concierge is created switched off |
| `concierge_exists` | the owner has created the concierge |

A panel explaining an empty snippet reads these, not `concierge_available`: a
paid concierge that is created but not switched on is `concierge_entitled: true,
concierge_enabled: false, concierge_available: false`, and it must not be told
its plan does not include one. Servers older than these fields omit them.

**The timestamps are UTC and carry no zone suffix.** Mongo stores UTC and hands
back naive datetimes, so `verified_at` and `renewal_date` have no trailing `Z` —
parse them as UTC, not as local time, or a proof looks like it expires a day
early. `verification_fresh` is already computed against the 30-day rule the bind
enforces, so a panel never has to do that arithmetic itself.

`embed_snippet` is authoritative and `""` is meaningful — it is the answer from
the one definition of the five gates a site must pass to earn a bar (plan,
owner's kill switch, a key, a widget, a bound agent). `widget_id` / `agent_id`
say **why** it is empty: an empty snippet beside a bound agent is the plan or the
kill switch (`concierge_entitled` / `concierge_enabled` say which), an empty snippet beside an empty `agent_id` is provisioning that has
not completed yet — retry the bind, which re-runs the funnel.

`site_key` is not a secret. It ships inside the snippet on a public page and is
origin-bound; `OriginClaimResponse.token` is the secret on this surface and
nothing here carries it.

**There is no `created` or `charged` flag.** Only the call that actually minted
spent money, and the endpoint cannot honestly say whether it was the one — a read
outside the service's lock reports "nothing here" to both of two concurrent first
binds while one of them charges. Call the `GET` before binding; `exists` answers
the same question without lying on a race.

Refusals, all of them before a row exists and before money moves:

| Status | Code | Means |
|--------|------|-------|
| 403 | `pocket.access_denied` | the pocket is not the caller's to ground a concierge in |
| 403 | `sites.origin_unverified` | this workspace never proved it controls that host |
| 403 | `sites.origin_verification_stale` | it did, over 30 days ago — verify again |
| 403 | `sites.plan_purchase_forbidden` | the caller may write here but may not buy |
| 404 | `pocket.not_found` | no such pocket |
| 422 | `sites.origin_required` | no usable origin survived normalization |
| 422 | `sites.foreign_concierge_unsellable` | the catalog rung stopped selling a priced concierge |
| 402 | `credits.insufficient` | the wallet cannot cover the month |
| 403 | `early_access.not_available` | the workspace is unpaid early access; grant credits buy no paid tier |

The two 403s on verification are **different codes on purpose**: "re-verify your
domain" and "you never claimed this domain" are different instructions, and a
panel that collapsed them would tell a customer to re-verify a domain they have
never heard of. The 402 deletes the unpaid row it had just inserted, so nothing
survives it either — a paid tier with no money behind it is the state this rail
exists to make impossible.

### `GET .../foreign-concierge` — the panel's read

A pocket that has never been bound is `200` with `exists: false`, not a 404:
that is the normal first state of the setup panel, and a 404 there would be
indistinguishable from a wrong pocket id. The lookup filters on `foreign_origin`,
so a pocket that ALSO has a published Worker site never has that site reported
here — conflating them would put a rotate button in front of the embed key of a
site somebody is actually serving.

For what the concierge can **answer from** — the article count, the last sync
stamp, the sync error, and an owner-triggered re-crawl — use
`GET`/`POST /paw-bar/admin/site/{site_id}/knowledge` with the `site_id` from this
response. That surface already covers every Site in the workspace, a foreign row
included, and is not duplicated here.

The crawl reads at most 25 pages of the verified origin, HTML only, in one
60-second window. It picks them without a word list, so it works in any language:
links inside the site's own menu (`<nav>`, `<header>`, `<footer>` or
`role="navigation"`, on any page) come first, then the pages its sitemap lists
(the `Sitemap:` lines in robots.txt, else `/sitemap.xml`, one index level deep,
same host only, at most 2 MB of sitemap), then every other link, each group
shallowest path first. A missing or unreadable sitemap just means the crawl
follows links.

### `POST .../foreign-concierge/rotate-key`

Retires the embed key and issues a new one; the old key stops resolving
immediately (401 at the key resolver), so the owner's page is serving a dead
credential until they paste the new snippet in. The response carries it. Same
row, same tier, same renewal date — a rotation is not a repurchase, which is why
it is `fabric.write` and not the bind's admin gate: the member who can see a
leaked key should be able to act on it. `404 site.not_found` when the pocket has
no foreign concierge.

### `POST .../foreign-concierge/rebind`

```json
{ "agent_id": "ag_new", "widget_id": "" }
```

Points the bar at a different agent. Both fields are optional and an empty
`agent_id` is **not** a no-op: it means re-provision — clear the stale bind and
let the funnel resolve-or-mint the canonical agent again, which is the repair for
a bar whose agent was deleted. `widget_id` picks the bar when a pocket carries
more than one.

Nothing about the purchase moves: the embedded `signed_key` keeps resolving, the
tier stays bought, the renewal date stays where it was. An `agent_id` in another
tenant is a 404 from inside the funnel, deliberately indistinguishable from an
agent that does not exist.

### The connected site's gallery card

A connected site never deploys, so the card lanes a publish runs (screenshot,
favicon) never fire for it. Instead one card refresh fetches the verified origin's
homepage **once**, through the SSRF-hardened fetch (DNS pinned to a public
address, every redirect hop re-checked, private targets refused), and records the
page title and icon from that markup before taking the screenshot. Only the host
the grounding crawl would use is ever fetched: verified, and proved within 30
days.

It runs in the background after a first bind, after a rebind, after
`POST /sites/origins/verify` succeeds for a host a connected site serves on, and
as a second chance from the knowledge sync (which reuses the crawl's homepage
HTML and only fills fields that are still empty). None of these can fail the
request that triggered them.

| `SiteResponse` field | Meaning for a connected site |
|----------------------|------------------------------|
| `name` | The owner's own label. Never overwritten by the card refresh. |
| `origin_title` | The homepage's `<title>`, falling back to `og:title`. Control characters dropped, whitespace collapsed, capped at 200 characters. `""` before the first read, when the page has no title, for hosted sites, and for rows that predate the field. |
| `favicon_url` | The homepage's icon as a `data:` URI, fetched through the same safe path. `null` when there is none. |
| `preview_image_url` | The screenshot of the verified origin. |

Clients should show `name || origin_title || host`.

`POST /sites/{site_id}/preview-refresh` on a connected site also refreshes
`origin_title` and `favicon_url` from the same single homepage fetch, before the
screenshot. Its error contract is unchanged: `422 sites.origin_unverified`,
`sites.origin_verification_stale` or `sites.preview_unavailable` when there is no
fresh verified origin, `422 sites.preview_not_serving` when the page is not
answering. A failed title/icon read keeps the stored values and does not turn into
an error.

## Sites — Download the project

The built site handed back to its owner as an archive, rather than only served from our
edge. A **paid per-site capability**. Source: `ee/pocketpaw_ee/sites/router.py`,
`ee/pocketpaw_ee/sites/service.py` (`download_site_project`),
`ee/pocketpaw_ee/sites/project_zip.py`.

**Assembled from the stored pocket, not from a built tree.** The archive carries the
authored source plus the smallest manifest and config set that makes it install and build
elsewhere — no `wrangler.toml`, no `adapter-cloudflare`, no edit bridge, no D1 layer, and
no lockfile. It is **buildable, not byte-identical to what we deploy**. The archive itself
is byte-reproducible (sorted entries, fixed timestamps), so the same pocket always
produces the same bytes.

### `GET /sites/{site_id}/project`

Auth: `fabric.read`. Tenant-scoped, and the tenancy check runs **before** the entitlement
— a site in another workspace is `404`, never `402`, because a `402` would confirm the id
is real and leak which plan it is on.

Response `200`: the zip itself, `Content-Type: application/zip`, with
`Content-Disposition: attachment` and an explicit `Content-Length` (the payload is
assembled whole before anything is sent, so a client can show real progress).

Three refusals, and they are three different situations:

| Status | Code | Means |
|---|---|---|
| `402` | `billing.project_download_not_entitled` | This site's plan does not include the download, **or** it is on a paid tier whose subscription has lapsed. The message distinguishes them — "upgrade" versus "renew" — because the remedies differ and a paying customer must not be told to buy a bigger plan. |
| `400` | `sites.project_not_downloadable` | A Ripple site. It is built from a spec rather than source files, so there is no project. **Never a zero-byte zip**: an empty archive cannot be told apart from a site whose files vanished. |
| `500` | `sites.project_unavailable`, `sites.project_too_large`, `sites.project_unsafe_path` | Our data broke an invariant — a source map larger than BSON can have stored, a stored path that escapes its root, or a source engine holding no source map. Deliberately not `4xx`: none of these is the caller's fault, and blaming the request sends an investigator to the wrong layer. |

**The remedy is in `error.message`, not in `detail`.** These refusals travel through the
standard `CloudError` envelope (`{"error": {"code", "message"}}`), and the 402's message is
the part that differs between "upgrade" and "renew". paw-enterprise's
`friendlyErrorMessage` reads `body.detail` — which this envelope does not carry — so a
client that relies on it will render a generic failure and lose the distinction the two
messages exist to draw. Read `error.code` to decide what to show and `error.message` to
show it.

**Check `project_download` on `GET /sites/{site_id}/entitlements` (documented above as
"the pre-check") before offering the button.** That is what the field is for — discovering the refusal by
provoking it is the failure the per-site entitlements read exists to end.

**Do not gate the button on source visibility instead.** The pocket's `sourceVisible`
(which governs the builder's Code tab) is resolved off the same per-site rule as
`project_download` (`site` or `staff`, active subscription), so the two normally agree.
They differ when a platform operator overrides source visibility for the whole
workspace (`site_source_visible` on `GET /entitlements`, `null` when unset): that
override reaches the Code tab only, never the download. Read `project_download` for
the button.

Self-hosted and OSS deployments have no billing, so the gate is skipped entirely there
(`sites_enforced()`) and the download always works.

## Sites — Addresses and renaming

On the `workers` deploy lane a site's address is its Worker name:
`https://<slug>.<account>.workers.dev`. A new site gets one from its name on its first
publish (see the Cloudflare sites runbook, "Site addresses"). These endpoints let an
owner check a name and move a published site to a different one. Source:
`ee/pocketpaw_ee/sites/router.py`, `ee/pocketpaw_ee/sites/service.py`.

Every site response now carries two fields:

| Field | Meaning |
|---|---|
| `slug` | The address the site serves at (`acme-bakery`), or `null` for a site still on `paw-site-<id>` |
| `slug_pending` | The address a rename reserved, which goes live on the next publish; `null` when none is waiting |

**A rename does not take effect when you make it.** A live build cannot be redeployed
without rebuilding the draft, so the request reserves the name and the site's next
publish moves it: it deploys under the new name, re-points every custom domain, then
replaces the old Worker with a redirect (below). Until then `slug` and `url` still show
the current address. Show `slug_pending` as "goes live when you next publish".

### `GET /sites/slug-available?slug=<raw>&site_id=<optional>`

Auth: `fabric.read`. Rate-limited to 30 checks a minute per user
(`429 sites.slug_check_rate_limited`).

`slug` is raw input; it is normalized the same way a rename would be (lowercased,
accents stripped, other runs of characters become one hyphen). With `site_id`, that
site's own current and pending address read as available; a `site_id` from another
workspace is a `404`.

```json
{ "available": false, "normalized": "acme-bakery", "reason": "taken", "suggestion": "acme-bakery-2" }
```

`reason` is `null` when available, otherwise one of:

| `reason` | Meaning |
|---|---|
| `invalid` | Not 3–40 lowercase letters, digits or hyphens with no hyphen at either end (includes an empty result) |
| `reserved` | A platform name (`www`, `api`, `admin`, ...) or anything starting `paw-` |
| `taken` | Another site serves at it or has it pending, or a Worker by that name exists in the Cloudflare account |
| `held` | Another workspace gave it up by renaming within the last 30 days. A name your own workspace released reads as available |

`suggestion` is a free alternative when one is found among the next few candidates,
else `null`.

### `PUT /sites/{site_id}/slug`

Auth: `fabric.write`, tenant-scoped (a site in another workspace is a `404`).

```json
{ "slug": "Acme Cakes" }
```

Response `200`: the site, with `slug_pending` set to the normalized name.

- Asking for the site's **current** `slug` cancels any pending rename (`200`,
  `slug_pending: null`). Asking for the **pending** one again is a no-op `200`. Neither
  counts toward the limit.
- At most **3 accepted requests per site in any 24 hours**. A request that is later
  cancelled still counts.

| Status | `error.code` | When |
|---|---|---|
| 422 | `sites.slug_invalid` | The normalized name is not a valid address |
| 409 | `sites.slug_reserved` | A reserved name or `paw-` prefix |
| 409 | `sites.slug_taken` | Another site has it (live or pending), or a Worker by that name exists |
| 409 | `sites.slug_held` | Another workspace released it within 30 days |
| 409 | `sites.slug_unsupported_lane` | The deployment is not on the `workers` lane |
| 409 | `sites.slug_needs_publish` | The site has never been published; its first publish picks an address from its name |
| 409 | `sites.slug_changed` | The site's pending name changed while this request was saving; retry |
| 429 | `sites.slug_rate_limited` | A 4th rename request within 24 hours |

**The next publish can also refuse.** If a Worker with the pending name has appeared in
the Cloudflare account since the reserve, that publish fails with
`409 sites.slug_taken` and nothing moves; cancel the rename or pick another name. If a
custom domain cannot be re-pointed, the publish fails, every domain stays on the old
Worker and `slug_pending` is kept, so publishing again retries the move.

**The old name is held for 30 days** after the move. No other workspace can take it in
that time; yours can take it back. `paw-site-<id>` names are never held.

**The old address keeps working for those 30 days.** The old Worker is replaced by a
small redirect Worker that answers every request with a `308` (the method is kept) to
the same path and query on the site's current address (`Cache-Control: private,
max-age=300`). The redirect Worker has no bindings, and the old Worker's cron triggers
are cleared. It only ever points at the site's own current address: a later rename
re-points every old address of the site, so A → B → C sends A straight to C. The site
itself may take one of its old names back (the redirect is replaced by the site); no
other site can while it redirects (`taken`). A name some site serves at or is moving
to is never replaced or deleted by a redirect. When the 30 days end, a background
sweep deletes the redirect Worker and the name is free. Deleting the site deletes its
redirects too. If the redirect cannot be deployed, the old Worker is deleted instead,
as before. **A site with Durable Objects cannot redirect**: its old Worker is deleted
on the rename and the old link stops working. Source:
`ee/pocketpaw_ee/sites/slug_redirect.py`.

### `DELETE /sites/{site_id}/slug/pending`

Auth: `fabric.write`, tenant-scoped. Cancels a waiting rename. Idempotent: `200` with
the site (`slug_pending: null`) whether or not one was waiting.

## Sites — Hide the PocketPaw badge

A free site ships with a "Made with Paw Sites" badge stamped into every page at publish
time. A paid per-site plan may remove it, and `badge_hidden` is the owner's choice about
whether to. Source: `ee/pocketpaw_ee/sites/router.py`, `ee/pocketpaw_ee/sites/service.py`
(`update_site_branding`, `_stamp_free_badge`).

**The badge is dropped only when both are true:** the site's plan grants badge removal
(`badge_required: false` on `GET /sites/{site_id}/entitlements`) **and** `badge_hidden` is
`true`. The flag can only add the badge back; it can never remove one the plan does not
pay for. A lapsed paid site gets its badge back on its next publish whatever the flag says.

Every site response (`GET /sites`, `GET /sites/{site_id}`, the publish response, and so
on) now carries `badge_hidden: bool`. It defaults to `true`, and a site written before the
field existed reads `true`, which is how an entitled site behaved before the switch.

**Partner-sold sites carry a co-brand mark instead.** A site a Paw Partner sold
(`POST /partners/sell`, so `partner_client_id` is set) on an active partner-only plan
(`site_year` / `staff_year`) publishes with "Made by <footer_name> · Paw Sites by
PocketPaw", linking to `https://pocketpaw.xyz/partners`. `footer_name` comes from the
partner's profile. It sits in the same place as the badge with the same lock, so the
shop's own stylesheet cannot hide it, and `badge_hidden` does not remove it. A name over
13 characters is shortened with "…" on screen so the mark fits a phone, and the full name
stays in its accessible label. The sale's
own redeploy already carries it. If the partner plan lapses, the next publish puts the
standard badge back. A partner profile with no `footer_name` falls back to the rules
above.

### `PATCH /sites/{site_id}/branding`

Auth: `fabric.write`, tenant-scoped, same as `PATCH /sites/{site_id}/metadata`. A missing
or cross-tenant site is `404`.

Request:

```json
{ "badge_hidden": false }
```

`badge_hidden` is required; an empty body is `422`.

Response `200`: the full site response, carrying the stored value.

```json
{ "id": "68b6f2c1a4d3e50012ab34cd", "name": "Bright Smile", "badge_hidden": false, "...": "..." }
```

| Status | Code | Means |
|---|---|---|
| `402` | `billing.badge_removal_not_entitled` | `badge_hidden: true` was asked for on a site whose plan does not remove the badge, **or** a paid tier whose subscription is not active. Nothing is written. The message says "upgrade" or "renew" accordingly. |
| `404` | `site.not_found` | No such site in this workspace. |
| `422` | — | Missing or non-boolean `badge_hidden`. |

`badge_hidden: false` is always accepted. Sending the value the site already has is a
no-op.

The 402 uses the standard envelope, `{"error": {"code", "message"}}`. Read `error.code`
to decide what to show and `error.message` to show it (see the note under "Sites —
Download the project" on why `detail` is empty).

**The change takes effect on the next publish.** The preference is stored immediately,
but a live site keeps serving the page it was last published with until it is published
again. There is no redeploy of the current build yet, because nothing stores the live
build's inputs. Tell the owner this when they flip the switch on a published site.

Self-hosted and OSS deployments have no billing: the `402` is skipped (`sites_enforced()`)
and the flag is stored, but the stamper still badges any site whose plan does not remove
the badge.

## Sites — AI visibility

Every site published to workers.dev carries files that let search engines and AI
assistants read it. AI crawlers do not run JavaScript, and workers.dev is Cloudflare's
domain, so zone features like managed robots.txt can't be switched on for it. The files
ship inside the site instead. Each publish writes:

| Path | What it is |
|---|---|
| `/robots.txt` | `User-agent: *` with `Allow: /` and a `Content-Signal: search=yes, ai-input=yes, ai-train=<yes\|no>` line. Unless the owner allows training, it also has a `Disallow: /` group for each training crawler: GPTBot, ClaudeBot, Google-Extended, Applebot-Extended, CCBot. Search and assistant crawlers (OAI-SearchBot, ChatGPT-User, Claude-SearchBot, Claude-User, PerplexityBot, Perplexity-User) are never blocked. Ends with the `Sitemap:` line. |
| `/sitemap.xml` | Every built page, as an absolute URL, with the publish date as `lastmod`. |
| `/llms.txt` | Site name, its description, and a list of pages linking to their markdown copies. |
| `/<page>.md` | A markdown copy of each built page (`/index.md`, `/about.md`), served as `text/markdown`. Each page answers with `Link: </about.md>; rel="alternate"; type="text/markdown"`. |
| `/<key>.txt` | The site's IndexNow key. After a successful deploy the site's URLs are sent to IndexNow (Bing, Yandex and others; Google does not take part). |
| JSON-LD | A `LocalBusiness` block in each page's `<head>` when the page shows a `tel:` link or an `<address>`. Skipped when there is neither, or when the page already has its own JSON-LD. |

Absolute URLs use the site's first live custom domain, else its workers.dev host. Only
pages that exist as HTML at deploy time are covered, so SSR-only routes on a dynamic site
get no markdown copy. A `robots.txt`, `sitemap.xml` or `llms.txt` the site ships itself
(an imported site, say) is kept as it is. The IndexNow ping and the file writes never fail
a publish. Operators can turn the whole thing off with `POCKETPAW_SITES_AI_READY=0`.

### `PATCH /sites/{site_id}/ai-visibility`

Auth: `fabric.write`, tenant-scoped, same as `PATCH /sites/{site_id}/branding`. A missing
or cross-tenant site is `404`.

Request:

```json
{ "ai_training_allowed": true }
```

`ai_training_allowed` is required; an empty body is `422`. Default for every site is
`false`: training crawlers are blocked.

Response `200`: the full site response, carrying `ai_training_allowed`.

It only changes the training lines of `robots.txt`. Like the badge switch, the value is
stored now and **reaches the live site on the next publish**.

## Sites — Integration select options

### `GET /sites/by-pocket/{pocket_id}/integrations/{provider}/fields/{key}/options`

The choices for one `select` setting of a site's integration, as
`{"options": [{"value", "label"}]}`. A static select answers its declared
options; a remote one (`options_source: "remote"`) asks the provider and is
cached for 60 s per binding, field and parent values. Needs edit access to the
pocket (`fabric.read` in the workspace).

**Draft parents.** A field with `depends_on` (Airtable's `table_name` depends on
`base_id`) lists against its parents' values. By default those are the saved
settings; the settings sheet can pass unsaved ones as query params named after
the `depends_on` keys:

```
GET .../integrations/airtable/fields/table_name/options?base_id=appXXXXXXXXXXXXXX
```

- Only the field's own `depends_on` keys are read; every other query key is ignored.
- Each draft passes its parent field's check, the same one a `PUT` runs. A remote
  parent must be one of that parent's own options for this binding, so a caller
  can't make the provider fetch an arbitrary id.
- A blank value (`?base_id=`) lists as if the parent were unset. A value equal to
  the saved one is not re-checked.
- Drafts are never stored, and the cache keys on the effective parent values, so
  draft and saved lists never mix.

| Status | `error.code` | When |
|---|---|---|
| 404 | `*.not_found` | unknown provider or field, or a hidden / non-select field |
| 409 | `not_connected` | a connect-kind integration without a live connection |
| 422 | `invalid_settings` | a draft parent fails its field's check |
| 502 | `provider_error` | the provider failed (not cached) |

## Sites — Integrations: the owner's email sender (Resend)

Provider `resend` (kind `connect`, category `email`, plan `site`) lets an owner
send a site's lead notifications (new lead, handoff, booking, recipient confirm,
test) from their own domain through their own Resend account, instead of the
platform's Cloudflare sender. The owner taps Connect and approves on Resend's
consent screen (OAuth 2.1 with PKCE, scope `emails:send`); no API key is pasted.
The server needs `POCKETPAW_INTEGRATIONS_RESEND_CLIENT_ID` (a client registered
with Resend) and, for a confidential client, `_CLIENT_SECRET`; without the id the
provider is `unconfigured`.

Settings: `from_address` (required; one address on a domain verified in Resend)
and `from_name` (optional). The site reads `setup_required` until the sender is
set and valid. There are no public actions, so a site visitor can't send mail
through it.

Delivery: when the site's `resend` binding is `connected`, its notification
mail goes to `POST https://api.resend.com/emails` with the vault's token and an
`Idempotency-Key` of `paw-outbox-<row id>`. When there is no binding, the grant
needs a reconnect, or Resend refuses the sender (any 4xx except 409 / 429,
e.g. an unverified domain), the platform sender delivers that message and a
refused sender marks the binding `setup_required`. A Resend 409 / 429 / 5xx is
retried on the outbox's usual backoff.

## Sites — Integrations: connect params and the Stripe account country

`ProviderView.connect_params` lists what an owner gives before Connect, sent back
as `POST /integrations/{provider}/connect` body `params`. Each entry is
`{key, label, placeholder, type: "text"|"select", required, options, help}`;
`options` (`[{value, label}]`) is set for a `select`. The server checks every
value (`422 integrations.invalid_connect_params` for an unknown key, a missing
required value, an over-long one, or a `select` value outside its options); an
optional param may be left out.

Stripe declares one optional `select`, `country`: the ISO 3166-1 alpha-2 code
of the country the owner's business is based in, which Stripe needs as
`identity.country` when it creates the connected account and which can't change
afterwards. The options are the 44 countries where Stripe takes direct business
signups (stripe.com/global; India and Indonesia are preview-only and not
offered). Left out, the account uses the workspace's partner country, else
`POCKETPAW_STRIPE_DEFAULT_COUNTRY`, else US, each only when Stripe supports it.
Restarting Connect reuses the owner's unfinished account only when it is in the
country they picked this time.

## Sites — Integrations: order refunds

`GET /sites/by-pocket/{pocket_id}/orders` items (`OrderView`) carry their refund
state, all in ISO 4217 minor units of the order's currency:
`refunded_minor` (refunded so far: the larger of the provider's last reported
cumulative total and the owner's accepted refunds, so a refund the provider
reports back is never counted twice), `refundable_minor` (what is still left,
minus refunds in flight; 0 unless the order is `paid`), `can_refund` (the
provider supports refunds and something is left) and `refunds`
(`[{id, amount_minor, status: reserved|pending|succeeded|failed, created_at}]`).
A partially refunded order stays `paid`; it becomes `refunded` once all of it is
refunded, whether through Paw or the provider's dashboard (Stripe
`charge.refunded` and Razorpay `refund.processed` webhooks report the
cumulative amount, partial or full).

### `POST /sites/by-pocket/{pocket_id}/orders/{order_id}/refunds`

```json
{"amount_minor": 1000, "idempotency_key": "6c0f2a8e-refund-1"}
```

Refunds part or all of a `paid` order through the provider (Stripe and
Razorpay; Shopify orders aren't recorded here). Only the pocket owner or a
workspace admin (`403 sites.not_owner` otherwise); an order outside the
caller's workspace or pocket is a `404`. `amount_minor` is a positive integer;
leave it out to refund everything left. Returns the `OrderView`.

- The bound is computed on the server from the stored order, never from the
  client: more than `refundable_minor` is `422 integrations.refund_too_large`
  (`details.refundable_minor` says how much is left). Concurrent refunds are
  serialised, so two at once can't both pass it.
- `idempotency_key` (8-100 of `A-Z a-z 0-9 _ -`) is the client's: sending the
  same key again returns the order as it is and never refunds twice (a first try
  that got no answer from the provider is re-sent with the same provider key).
  Each refund also has its own id, sent as Stripe's `Idempotency-Key` or
  Razorpay's `X-Refund-Idempotency` + `receipt`.
- The refund goes through the site's current connection, which must be to the
  account the payment landed on (`409 integrations.refund_account_mismatch`);
  no live connection is `409 integrations.not_connected`; an order that isn't
  paid, is fully refunded, or whose provider has no refunds is
  `409 integrations.not_refundable`.
- The provider refusing (a 4xx it won't retry) marks the refund `failed`, frees
  its amount and answers `502 provider_error`. An unknown outcome (timeout, 5xx)
  keeps it `reserved` and also answers `502`; retry with the same key.
- Razorpay refunds go to the order's captured payment (stored from the paid
  webhook, or looked up for an order recorded before that) at normal speed.

## Sites — AI apps

A published site can call an OpenAI-shaped LLM API through us (our provider keys,
via LiteLLM), billed to the owner's workspace wallet and bounded by the site's hard
caps. Callers name a model alias (`fast`, `smart`, `vision`, `embed`); a provider
model id never appears in a request, response, error or log. Money is integer
micro-credits (1 credit = 1,000,000 micro = $0.01).

### Owner routes

Session auth. Reads need `fabric.read`; every write needs `sites.ai_manage`
(workspace ADMIN) and writes an audit row. A pocket in another workspace is a 404.

| Route | Body / result |
|---|---|
| `GET/PUT /sites/by-pocket/{pocket_id}/ai/settings` | `SiteAiSettings`: `enabled`, `browser_access`, `require_preset_for_browser`, `allowed_models`, `alias_models`, `keep_transcripts`; `plan_models` and `online_models` (the plan's aliases not offline right now) are read-only. `allowed_models` outside the plan is a 422 `site_ai.model_not_in_plan`. `alias_models` is `{fast?, smart?, vision?}`, each `{agent_id?, model?}`: the workspace agent the alias runs on (none = the workspace default agent) and an optional catalog model (none = the agent's own). A PUT replaces the whole map; an agent the owner can't use is a 422 `site_ai.agent_not_found`, a model the gateway doesn't serve (on a platform-paid agent) a 422 `site_ai.model_not_available`. Only the agent's backend and model are used, never its prompt, tools or soul. |
| `GET /sites/by-pocket/{pocket_id}/ai/models` | `SiteAiModels`: `agents` (`{id, name, backend, model, default}`, the workspace agents the caller may use, concierges left out), `models` (the chat entries of `GET /catalog/models`, with this workspace's `availability`), `default_agent_id`, and `catalog_error` (true when the catalog was unreachable; agents still listed). Feeds the per-alias pickers. |
| `GET/POST /sites/by-pocket/{pocket_id}/ai/presets` | `SiteAiPreset[]` / create `{name, system_prompt, model, max_output_tokens, temperature}` (201, at most 50 per site) |
| `GET/PUT/DELETE /sites/by-pocket/{pocket_id}/ai/presets/{id}` | a PUT bumps `version`; calls pin the version they ran with |
| `GET/PUT /sites/by-pocket/{pocket_id}/ai/budget` | `SiteAiBudget`: `monthly_cap_micro`, `daily_cap_micro`, `per_visitor_daily_micro`, `preview_daily_cap_micro`, `alert_thresholds` (1-100, up to 5), `paused`; read-only `spent_today_micro`, `spent_month_micro`, `allowance_month_micro` |
| `GET /sites/by-pocket/{pocket_id}/ai/usage?from&to` | `SiteAiUsage`: settled spend by day, model alias and caller (`worker`, `browser`, `preview`); up to 92 days, default the last 30 |
| `GET /sites/by-pocket/{pocket_id}/ai/transcripts?limit&before` | opt-in transcripts, newest first (`sites.ai_manage`: they are visitors' words). Written only while `keep_transcripts` is on, kept 30 days, deleted when it is turned off |

Plans (`cloud/billing/site_plans.py`): `free` gets `fast` in its own draft
preview only; `site` adds `vision`; `staff` adds `smart`. The monthly
allowance (`site` 500 credits, `staff` 2,000) is the plan's hard ceiling on a
site's AI spend; the owner's monthly cap can only lower it.

### `POST /sites/{site_id}/ai/ticket`

Browser callers only: `X-Paw-Site-Key` from one of the site's own hosts (or its
own draft preview). Body `{turnstile_token}` → `{ticket, expires_at}`. The ticket
is an HMAC over the site, the caller's IP hash, the caller kind and an expiry about
20 minutes out, signed with `POCKETPAW_SITE_AI_TICKET_SECRET` (else derived from
`AUTH_SECRET`; with neither, tickets are refused with 503). Refused with 403
`browser_disabled` unless the owner turned on browser access. Turnstile fails
closed: the site's own Turnstile widget when it has one, else the platform secret;
with neither configured the ticket is refused (403 `turnstile_required`) unless the
dev-only `PAW_SITE_AI_ALLOW_NO_TURNSTILE=1` is set on a non-production box. The
answer's hostname must be one of the site's own hosts. The visitor address is the
`CF-Connecting-IP` when the hop our proxy saw is a Cloudflare edge, else that hop
(`POCKETPAW_SITE_AI_TRUSTED_HOPS`, default 1); IPv6 is bucketed by /64 and the
bucket is HMAC'd with the ticket secret. A browser call naming a preset loses its
own system messages and response format, and may carry at most 20 assistant
turns. A draft preview gets a `preview` ticket without
Turnstile (its origin is the draft's unguessable host). 10 tickets a minute per
visitor address.

### `POST /sites/{site_id}/ai/chat`

No session. Auth is `Authorization: Bearer <PAW_GATEWAY_TOKEN>` (the site's
Worker), or for browser callers `X-Paw-Site-Key` + the origin gate +
`X-Paw-Ai-Ticket`. Browser calls need browser access (else `unavailable {reason:
"browser_disabled"}`, 403 for JSON), a live ticket from the same address (else 401
`unauthorized`; re-mint and retry), and a preset when the owner requires one (403
`preset_required`). With a preset, any `system` message a browser sends is dropped.
Browser calls are held against the per-visitor daily cap (keyed on the hashed
address) and limited to 20 a minute per address and 300 a minute per site. A call
from the site's own draft preview needs a `preview` ticket, works on the free
plan, and is held only against the preview daily cap. Body: `{model, messages, preset?, response_format?,
max_output_tokens?, temperature?, stream?, user?}`; only these fields are read,
and nothing else from the body is forwarded. `user` is hashed and only feeds a
per-user rate limit.

The call runs as ONE tool-less side completion
(`cloud/chat/side_completion.agent_complete` / `agent_stream`) on the agent and
model the owner mapped to the alias, as the site owner: the agent's own backend
(Claude Agent SDK, pydantic_ai, ...), the catalog check of a picked model, the
workspace's BYOK key when it has one, and the chat turn's credit gates. The call
is isolated: no soul recall, none of the agent's skills, no connectors block, so the
system prompt is exactly the site's (or its preset's) system messages; the rest of
the history is one delimited transcript. The site owner must still be a member of
the site's workspace. `max_output_tokens` and the alias cap ride as an instruction,
and a stream is cut once its text passes the cap (`finish_reason: "length"`).
`temperature` is accepted and ignored.

- `stream: true` (default) answers `text/event-stream` with `chunk {delta}`,
  `usage {input_tokens, output_tokens, credits_micro}`, and ends with exactly one
  of `done {id, finish_reason}`, `unavailable {reason}` or `error {code,
  message}`.
- `stream: false` answers `ChatResponse` JSON: `{id, model (the alias), message,
  finish_reason, usage}`.
- No tool calling: `tools`, `tool_choice`, `tool` messages and assistant
  `tool_calls` are a 400 `unsupported` (with `field`: `tools` or `messages[i]`),
  never silently dropped.
- Images (vision alias only, user messages only; `data:` URLs must be
  png/jpeg/gif/webp and match their magic bytes, up to 5 MB and 8 per request;
  remote image URLs are refused) reach the model on the chat turn's
  `image_attachments` channel. An agent whose backend can't take images answers
  `error {code: "unsupported", field: "messages[i].content"}` (400 for JSON
  callers), unbilled.
- `response_format` `json_object` / `json_schema` adds a reply-with-JSON
  instruction (and the schema) to the system prompt; the reply's JSON value is
  returned re-serialised (a stream sends it as one `chunk`). A reply with no JSON
  is `error {code: "provider_unavailable"}` (503 for JSON callers), billed.
- A preset's system prompt, model and output cap win over the request.
- Limits: 400 KB body, 200 messages, input within the alias context (an image
  counts as 6,000 tokens in the hold).
- Failures: a credit or billing refusal streams `unavailable {reason: "limit"}`
  (402 `wallet_empty`). A misconfigured alias (an unknown model, an agent that is
  gone, a backend that can't run tool-less) streams `unavailable {reason:
  "temporary"}` (503 `provider_unavailable`), logs one ERROR line marked
  `alias_misconfigured` and takes the alias offline for 5 minutes (the owner
  saving a new mapping clears it). A timeout or backend error streams
  `unavailable {reason: "temporary"}` before any output; mid-stream it streams
  `usage` for what was produced, then `error`.
- Errors are JSON `{detail: code, message, field?, retry_after?}`: 400
  `invalid_request` / `unsupported`, 401 `unauthorized`, 402 `budget_exhausted` / `wallet_empty`,
  403 `browser_disabled` / `preset_required` / `model_not_allowed` /
  `origin_not_allowed`, 413 `request_too_large`, 429 `rate_limited`, 503
  `provider_unavailable`. A paused site streams `unavailable {reason: "paused"}`
  (JSON callers get 402 `budget_exhausted`).

Each call writes a `ChatRunDoc` (`context_type: "site_ai"`, token counts only, no
content, `credential_source` = who paid) and a platform-paid one is debited
through `bill_run` keyed `run:{run_id}`; the ledger `ref` carries `kind:
"site_ai"`, `pocket_id` and `site_id`. A BYOK call (the workspace's own key paid)
is recorded and counted against the owner's own caps, never debited. Cost comes
from `resolve_cost` (the backend's reported cost, else the dated price of the
model that ran), else the alias's fallback rate.

**Hard caps.** Before the model is called, a platform-paid call's workspace wallet is checked
(`over_billing_limit`: empty wallet, monthly ceiling, kill switch → `wallet_empty`)
and the call's worst case (pessimistic input estimate + the full output cap, priced
with the RateCard markup) is reserved atomically against every cap that applies:
the site's daily cap and monthly cap (bounded by the plan allowance), plus the
per-visitor daily cap for a Worker call that sends `user`. Preview calls use only
the preview daily cap. A BYOK call is held only against the owner's own caps (no
plan allowance, no wallet). A refused hold is `budget_exhausted`; both stream
`unavailable {reason: "limit"}` (402 for JSON callers). After the call the hold
settles to the reported usage and the surplus is released, and never above the
hold (the platform absorbs an overrun). A call the model never started on (a gate
or credit refusal, a misconfigured alias, a timeout before the run began) or a
backend error with no usage and no output costs nothing and releases it all; one
that started and then failed or was disconnected bills its usage, else its input
estimate plus what streamed. Holds are priced at the higher of the answering
model's dated price (the agent's model, else its backend's default) and the
alias's fallback rate. A sweeper settles a dead call that was sent to its full hold and debits it, and releases one that was never sent. Settles are unconditional; a counter past its cap refuses new holds. With credits enforced, every call is also held on a workspace-wide in-flight counter against the wallet balance plus a 10-credit overdraft (`wallet_empty`). These counters are ours, so the caps hold in LiteLLM `live` spend mode too, where the proxy does the wallet billing.
Crossing an alert threshold of the monthly cap notifies the workspace owner once
per threshold per month (kind `site_ai_budget`) and emits `site.ai_budget` to the
site owner.

### `POST /sites/{site_id}/ai/embed`

Not offered: site AI runs on the workspace's agents, which can't embed. After the
same caller check as `/ai/chat` it answers 503 `provider_unavailable` with a
message saying embeddings aren't available; nothing is held or billed. Owners and
the builder agent are never told `embed` exists.

**Builder agent.** The /sites agent has `get_site_ai_settings` (settings with
`alias_models` and `online_models`, budget, presets and `how_to`, the build
guidance: call AI from server code with the `paw-ai` recipe's `pawAi(env)`, only
online aliases, no tools or embeddings, images only on `vision`, JSON via
`response_format`, browser calls only when needed and behind a preset, always
render a resting state for `budget_exhausted` / `unavailable`),
`set_site_ai_settings` (needs `sites.ai_manage`; pushes the SSE card
`site_ai_budget_requested {pocket_id, purpose, budget}` so the owner confirms the
caps) and `upsert_site_ai_preset` (needs `sites.ai_manage`). The agent never sets
caps or transcripts.

**Transfer and delete.** A site transfer moves its AI settings, presets and budget
to the new workspace (new calls bill the new owner), releases holds in flight and
deletes transcripts; usage rows stay with the workspace that paid for them, and the
spend counters are keyed by the site, so a transfer never resets its caps. A site
delete removes every site AI row; the credit ledger keeps its debits.

## Deleting a site

Wave 1 of the sites lifecycle. Deleting a site is **irreversible**, **owner-only**, and
**not one request** — it is a durable job over an ordered cascade (stop the billing,
revoke the signed key, pull the routes / hostnames / Worker, then the D1, the bucket
prefix and the dependent rows, and the Site document last). Source:
`ee/pocketpaw_ee/sites/router.py`, `ee/pocketpaw_ee/sites/delete_job.py`.

**A data export is forced first.** Before anything destructive runs, the job captures the
site's D1 tables and captured leads to a `SiteExport` row in private storage. An export
that cannot be vouched for is a hard stop: the cascade never starts, the site is left
exactly as it was, and the row settles at `export:<cause>`. That export is the entire
recovery story, which is why it is a precondition rather than a courtesy — see
[the export endpoint](#post-sitessite_idexport) for the standalone version of the same
capture.

**Visitor analytics are not purged and cannot be.** They live in Cloudflare Analytics
Engine on a three-month retention this product does not control. The delete says so
rather than implying a completeness it cannot deliver.

### `DELETE /sites/{site_id}`

Auth: `fabric.write`, plus **owner-only** on top of it — a workspace member who may edit
a site may not destroy it. A non-owner inside the workspace gets `403`
(`site.not_owner`); a site in another workspace gets `404`, because confirming a
stranger's site exists is itself a leak.

Response **`202`** — deliberately not `204`. The site is **still serving** when this
returns:

```json
{
  "site_id": "68b6f2c1a4d3e50012ab34cd",
  "status": "queued",
  "job_id": "site-delete-68b6f2c1a4d3e50012ab34cd-9f2c..."
}
```

A second delete of a site whose teardown is already running does not conflict: it answers
`202` reporting the in-flight attempt, because the site is already being deleted, which
is what the caller asked for. A delete that previously **failed** can be started again —
the cascade resumes from its ledger and skips every step the earlier attempt finished.

### `GET /sites/{site_id}/delete-status`

Auth: `fabric.read`, owner-only for the same reason (`delete_reason` names which teardown
step stopped).

Response `200` while the delete is running or stopped:

```json
{
  "site_id": "68b6f2c1a4d3e50012ab34cd",
  "delete_status": "tearing_down",
  "delete_reason": null,
  "delete_ledger": { "billing": "done", "revoke": "done" },
  "delete_export_id": "68b7a1...",
  "delete_job_id": "site-delete-..."
}
```

**This endpoint `404`s when the delete SUCCEEDS, and that 404 is the success signal.**
There is no terminal `"deleted"` status by construction: the cascade's last step removes
the Site document, and `delete_status` is a field on that document, so a completed delete
has nothing left to report a status on. A client that reads this `404` as an error
reports every successful delete as a broken one.

`delete_status` is one of `none`, `queued`, `exporting`, `tearing_down`, `failed`. Treat
an **unrecognised** value as still running rather than terminal — a client that stops
polling on a status it has not heard of abandons a live teardown and leaves the user
looking at a half-destroyed site that claims it finished.

`delete_reason` is a two-part `"<step>:<cause>"` string reusing `build_reason`'s exact
format. Render the **step** half; the cause half is a fixed machine token written for a
log, never raw provider text. `export` is the step worth its own sentence — it is the one
failure where nothing was destroyed and the user's site is untouched.

### Deleting the pocket instead

You cannot. `DELETE /pockets/{id}` **refuses** with `409 pocket.has_site` while a site is
published from it, rather than cascading — a cascade from there would bypass the forced
export, so the one path that can destroy a site stays the one path that preserves its
data first. Delete the site, then the pocket.

## Leads

A Lead is one way a visitor left their details on a site. `site_id` on these
routes is the site's `script_name`, as on the Lead itself.

| Route | Purpose |
|---|---|
| `GET /sites/{site_id}/leads?limit=` | Newest first, at most 500. |
| `PATCH /sites/{site_id}/leads/{lead_id}` | `{"status"?: "new" \| "contacted" \| "won" \| "lost" \| "booked", "read"?: bool}` → the updated lead. `read: true` keeps the first read time; `false` marks it unread. Unknown status → 422. |
| `POST /sites/{site_id}/leads/read-all` | Marks every unread lead on the site read → `{"updated": n}`. |

All three need the `sites` plan feature. The GET needs `fabric.read`; the PATCH
and read-all need `fabric.write`. All are scoped to the caller's workspace: another workspace's lead (or one on another site) is a 404,
and read-all touches nothing there.

A list item:

```json
{"id": "…", "site_id": "…", "form_type": "concierge",
 "properties": {"name": "Priya", "email": "priya@x.com", "message": "20 jackets"},
 "origin": "", "origin_unrecognized": false,
 "source_kind": "concierge", "conversation_ref": "pp_w1:cust-0001",
 "status": "new", "read_at": null, "created_at": "2026-10-01T09:30:00+00:00"}
```

`source_kind` is `form` (a site form), `concierge` (the visitor tapped Send on the
concierge's lead card), `handoff` (a "talk to a person" request that carried an
email or phone; one lead per conversation) or `booking`. `conversation_ref` is
`<widget_id>:<customer_ref>`, the conversation the lead came from (`""` for a
form). Leads written before these fields existed read as `status: "new"`,
`read_at: null`, `source_kind: "form"`.

A status change emits `lead.updated`, delivered to the site webhook only (when it
is active and `lead_captured` routes to `webhook`), as
`{"id": "evt_…", "type": "lead.updated", "data": {…the lead, with status…}}`. It
rings no bell and sends no mail. Marking read emits nothing. A handoff lead's
`lead.captured` is not routed: the handoff already notified the owner.

### Leads from the concierge

When `concierge_lead_capture` is on, the v2 concierge offers a lead card (a
`form` whose verb is `send_to_team`, fields from `name`, `email`, `phone`,
`message`, each optionally prefilled with `value` of at most 500 characters).
Nothing is stored until the visitor taps Send, which posts:

```http
POST /paw-bar/action
{"key": "<site key>", "w": "<widget id>", "customer_ref": "<visitor>",
 "verb": "send_to_team", "args": {"name": "Priya", "email": "priya@x.com", "message": "…"}}
```

`args` carries only those four names; empty fields are left out. Rules: `name` at
most 120 characters, `message` at most 2000, and an `email` and/or `phone` that
look valid. Limits: 3 per visitor per 10 minutes, 30 per site per hour, taken
atomically before the lead is written. A taken slot is never given back, so an
attempt the injection screen drops still counts. The
text goes through the same HIGH injection screen as site forms. `send_to_team`
is reserved. Saving a spec that declares it (the spec PATCH routes and widget
create) is `422 reserved_verb`. A spec already stored with it loads with that
action dropped and a warning logged.

| Response | Meaning |
|---|---|
| `200 {"ok": true, "result": {"message": "Sent. The team will get back to you."}}` | A Lead was written (`form_type` and `source_kind` `concierge`) and `lead.captured` fired. |
| `422 {"detail": {"code", "field", "message"}}` | `field` names the form field to mark: `too_long` (name, message), `not_text`, `invalid_email`, `invalid_phone`, `contact_required` (field `email`). `field: null` (`unknown_field`, or `rejected` by the injection screen) is a generic retry. |
| `429` | A lead limit. |
| `409 lead_capture_off` | The owner turned lead capture off. |
| `503 lead_unavailable` | The limit or the lead write couldn't be checked; nothing was stored. |

### Collecting leads from other websites

A form on a page built outside Paw can post into a site's Leads through the
public capture routes (`POST /sites/{site_id}/capture` as JSON, `POST
/capture/form` as a urlencoded form). These two owner routes hand out what that
form needs and set which extra hosts may post. Both are workspace-scoped and
need `notifications.manage` (owner or admin), like the lead-notification
routes: a member gets `403`, a site in another workspace is a `404`. `site_id`
here is the site's object id or its `script_name`.

Two kinds of site have a capture endpoint:

- **Built** sites (Paw hosts them) are keyed by their `script_name`. A draft
  that has never published has none and is a `404`.
- **Connected** sites (`foreign_origin`: the owner's own website, running only
  the Paw Bar) never get a `script_name`, so they are keyed by their object id:
  `POST /sites/{object_id}/capture`, and `paw_site_id={object_id}` on a form post.
  The public routes look a site up by `script_name` first, then by object id,
  and only a connected site is reachable by object id. The key is the site's
  `signed_key`, the same public credential its Paw Bar embed already carries
  (rotating the concierge key rotates it for forms too, and a revoked key is
  refused with `401` on both capture routes). A connected site with
  no key gets one minted the first time this GET runs.

#### `GET /sites/{site_id}/lead-intake`

```json
{
  "site_id": "paw-site-abc123",
  "site_kind": "built",
  "signed_key": "…",
  "capture_url": "https://api.example.com/api/v1/sites/paw-site-abc123/capture",
  "form_url": "https://api.example.com/api/v1/capture/form",
  "allowed_origins": ["bright.pages.dev", "brightsmile.com", "landing.example.com"],
  "derived_origins": ["bright.pages.dev", "brightsmile.com"],
  "extra_origins": ["landing.example.com"],
  "enforce_origin": false,
  "max_extra_origins": 20,
  "honeypot_field": "company_website"
}
```

For a connected site the same shape comes back with `"site_kind": "connected"`,
the object id as `site_id` (and inside `capture_url`), and `derived_origins`
holding its verified hosts:

```json
{
  "site_id": "6720f0c1a2b3c4d5e6f70812",
  "site_kind": "connected",
  "signed_key": "site_key_…",
  "capture_url": "https://api.example.com/api/v1/sites/6720f0c1a2b3c4d5e6f70812/capture",
  "form_url": "https://api.example.com/api/v1/capture/form",
  "allowed_origins": ["shop.example.com", "landing.example.org"],
  "derived_origins": ["shop.example.com"],
  "extra_origins": ["landing.example.org"],
  "enforce_origin": false,
  "max_extra_origins": 20,
  "honeypot_field": "company_website"
}
```

- `site_id` is the value the capture routes key on (the JSON path segment, and
  `paw_site_id` on a form post): the `script_name` for a built site, the object
  id for a connected one. Leads are filed under it, and `lead.captured` carries
  it, so notifications fire the same way for both kinds.
- `site_kind` is `"built"` or `"connected"`, so the UI can word the panel.
- `signed_key` is already public in published pages, so it is fine to show here.
- `capture_url` / `form_url` are absolute, built from `PAW_CAPTURE_API_BASE`, the
  same base injected into published sites.
- `derived_origins` are the hosts the system maintains, and they can't be
  removed here. For a built site: the publish-stamped allowlist (which also
  carries the `PAW_SITES_DEFAULT_ORIGINS` seed, `localhost` and `127.0.0.1`
  unless configured), the site's own url host, and its custom domains. For a
  connected site: each of its embed hosts this workspace has verified ownership
  of (`/sites/origins/claims` + `verify`). A listed host without a verified
  claim is left out. An old proof still counts here; the 30-day freshness rule
  belongs to the knowledge crawl, not to deciding which pages are the site's own.
- `extra_origins` are the hosts the owner added. They live in their own field
  (`Site.lead_intake_origins`), so a publish or a domain change never drops them,
  and they only widen lead capture, never the concierge's embed gate or the
  integrations gateway.
- `honeypot_field` is the site's bot-trap field name (`Site.honeypot_field`). A
  snippet should carry it as a hidden, empty input with exactly this name; a
  submission that fills it is dropped.
- `allowed_origins` is `derived_origins` followed by `extra_origins`, deduped:
  exactly the set the capture gate checks and the lead's `origin_unrecognized`
  flag is judged against.

#### `PUT /sites/{site_id}/lead-intake`

```json
{"extra_origins": ["https://landing.example.com/contact", "shop.example.org"],
 "enforce_origin": true}
```

Both fields are required. It replaces the extra hosts and sets the pin, then
returns the same shape as the GET. Each entry may be a URL or a host: the scheme,
credentials, path and port are dropped and the host lowercased. IP addresses,
single-label names, wildcards (`*.example.com`; matching is exact) and anything
that isn't a valid DNS name are refused with `422 leads.intake_origin_invalid`
(`details.origin` names the entry). `localhost` is accepted only outside a
production posture. After dedupe, more than 20 hosts is `422
leads.intake_origins_too_many`. A refused request changes nothing.

With `enforce_origin: true`, a submission whose `Origin` host isn't in
`allowed_origins` (or that sends no `Origin`) is a `403`. The site's own url host
and custom domains (a connected site's verified hosts) are always in that set, so
turning the pin on never blocks the site's own pages. The pin is off by default
for both kinds: the key is public in page source and `Origin` only binds browsers,
so as a default it mostly blocks real visitors.

After a native form post, the `303` goes to the request `Origin` when it is in
`allowed_origins`, else the site's url, else (a connected site, which has no url)
`https://` plus its first verified host, else a relative path. It is never a host
the caller picked, and `paw_redirect` must still be a relative path.

## Owner notifications — email, signed webhooks, per-site recipients

A captured lead, and a concierge handoff, reach the site's owner through three
sinks: the in-app bell plus OS push, email (Cloudflare Email Service), and a
signed webhook. Email and webhooks never run on the request that caused them:
they are queued in the `notification_outbox` collection and a background
sweeper sends them, retrying after 1 m, 5 m, 30 m, 2 h and 6 h before giving up.
Slack deliveries go through the same queue. Each send has a hard 30 s deadline
(an endpoint that doesn't answer in time counts as a failed try), and email is
worked separately from webhooks and Slack, so a slow webhook never holds mail up.

Push lock-screen text stays generic. Email and webhook payloads carry the
lead itself (name, email, phone, message, every captured property, site name,
form type and source), loaded when the delivery is sent.

### Per-site settings

Every route below is workspace-scoped (the caller's active workspace) and needs
`notifications.manage` (workspace owner or admin). A member gets `403`; a site in
another workspace is a `404`.

#### `GET /sites/{site_id}/lead-notifications`

```json
{
  "site_id": "68b6f2c1a4d3e50012ab34cd",
  "configured": false,
  "include_owner": true,
  "owner_email": "owner@acme.com",
  "owner_email_status": "verified",
  "emails": [
    {"email": "team@acme.com", "status": "pending", "added_at": "…", "confirmed_at": null}
  ],
  "webhooks": [
    {
      "id": "3f9c2a1b7d4e",
      "url_hint": "hooks.slack.com/…/••••/xyz",
      "label": "Sales channel",
      "platform": "slack",
      "detected_platform": "slack",
      "platform_override": null,
      "template": {"title": "", "fields": ["name", "email", "phone", "message", "page"],
                   "show_link": true},
      "events": ["lead_captured", "handoff", "booking"],
      "has_secret": true,
      "signed": false,
      "status": "active",
      "failure_count": 0,
      "disabled_at": null,
      "secret_rotated_at": null,
      "created_at": "…"
    }
  ],
  "max_webhooks": 5,
  "webhook_url_hint": "hooks.slack.com/…/••••/xyz",
  "has_webhook_secret": true,
  "webhook_secret": null,
  "webhook_disabled_at": null,
  "webhook_failure_count": 0,
  "events": {
    "lead_captured": ["email", "push"],
    "handoff": ["email", "push"],
    "booking": ["email", "push"]
  },
  "email_enabled": true
}
```

A site that was never configured reads as the default: the workspace owner's
account email, with `email` + `push` for every event. `owner_email_status` is
`verified` when the account has verified that address (it gets mail with no
extra step), or else `pending_confirm` until the owner clicks the same confirm
link an added recipient gets, then `confirmed`. A lead sends that link
automatically (at most once a day per site), and `POST .../recipients` with the
owner's address re-sends it, under the same rate limits. `status` is `pending`
(waiting for the confirm click), `confirmed`, or `bounced` (the mail provider
reported a permanent bounce; re-add the address to try again). `email_enabled`
is false while the server has no Cloudflare email credentials.

`webhooks` lists the site's webhook destinations (see "Webhook destinations").
A webhook URL is a secret (a chat app's incoming-webhook URL is the channel's
credential): no response ever carries one. Each destination shows `url_hint`
(host, `/…/`, `••••` and the last 4 characters). The URL is kept in the
integrations vault (an internal `lead_webhook` connection per destination,
never listed under connected accounts and not reachable through the
integrations routes); a server without `CLOUD_ENCRYPTION_KEY` keeps it
encrypted on the destination instead. URLs saved before the vault move into it
on the site's next webhook write, or all at once with
`scripts/migrations/2026_10_23_lead_webhooks_to_vault.py` (dry run by default,
idempotent, prints counts only).
The flat `webhook_url_hint`, `has_webhook_secret`, `webhook_disabled_at` and
`webhook_failure_count` describe the FIRST destination and stay for older
clients. A site saved before destinations existed shows its single webhook as
the destination with id `legacy`.

#### `PUT /sites/{site_id}/lead-notifications`

Partial update; omitted fields are kept.

```json
{
  "include_owner": true,
  "events": {"lead_captured": ["email", "push", "webhook"]},
  "webhook_url": "https://hooks.example.com/paw",
  "clear_webhook": false
}
```

Sinks are `email`, `push` and `webhook`. `push` covers the bell row and the OS
push together (every bell row is pushed). A `webhook_url` is checked against
SSRF (https only, any port 1-65535, and every address the host resolves to must
be globally routable, which also rules out 100.64.0.0/10; a failure is `403
notifications.invalid_webhook_url` or `webhooks.private_address`). A NEW URL's
signing secret comes back **once**, in this response's `webhook_secret`; later
reads return `null`. Any save that names a webhook URL, the same one included,
re-arms a webhook that was switched off. `webhook_url` / `clear_webhook` are the
pre-destinations API: they act on the first destination (adding one when there
is none). New clients use the destination routes below.

#### `POST /sites/{site_id}/lead-notifications/webhook-secret`

Rotates the first destination's signing secret and re-arms it. The new secret
comes back once in `webhook_secret`. For 24 hours after a rotation the old
secret also signs (see "Webhook payload and signing"). `404` when the site has
no webhook.

### Webhook destinations

A site sends to up to 5 webhooks. Each one's platform is detected from its URL
and gets that app's native message:

| `platform` | Detected from | Message |
|---|---|---|
| `slack` | `hooks.slack.com/services/…` | Block Kit (header, fields, message, context, "Open in Paw" button) + `text` |
| `discord` | `discord.com` / `discordapp.com` `/api/webhooks/…` | `{content, embeds:[…]}` with `allowed_mentions: {"parse": []}` |
| `teams` | `*.webhook.office.com`, `*.logic.azure.com`, `*.powerplatform.com` | Adaptive Card 1.4 in a `message` attachment |
| `google_chat` | `chat.googleapis.com/v1/spaces/…/messages` | `cardsV2` + `text` |
| `json` | anything else (Zapier, Make, n8n, a CRM) | the signed envelope (see "Webhook payload and signing") |

`platform_override` replaces the detected platform. Only `json` is signed; chat
apps can't verify a signature. Visitor text is escaped for each app (Slack
`&<>`, Discord markdown and `@` mentions, HTML in Google Chat cards), links in
it are defanged (`hxxps://`), and values are cut to each app's field limits. The
template picks the title (empty = the event's default), which fields show
(`name, email, phone, message, company, source, page, extras`, always in that
order) and whether the "Open in Paw" link shows; it doesn't apply to `json`.

A destination gets an event when the routing matrix sends that event to
`webhook` AND the event is in its `events` (`lead_captured`, `handoff`,
`booking`; default all three). `lead.updated` goes to `json` destinations that
take `lead_captured`; chat apps skip it. After 10 deliveries in a row that ran
out of retries, that destination alone is switched off (`status: "disabled"`)
until it is re-armed, its URL changes or its secret is rotated.

#### `POST /sites/{site_id}/lead-notifications/webhooks`

```json
{
  "url": "https://discord.com/api/webhooks/1/abc",
  "label": "Leads",
  "platform_override": null,
  "template": {"title": "New lead", "fields": ["name", "email", "message"], "show_link": true},
  "events": ["lead_captured", "booking"]
}
```

Only `url` is required. The URL goes through the same SSRF check as above
(`403`), is stored encrypted and is never returned (`url_hint` instead). The
site's FIRST destination also turns the `webhook` sink on for each of its
`events` in the routing matrix, in the same write. Returns the settings (as `GET`) plus `webhook` (the new destination)
and `secret`: the signing secret, shown **once**, for a `json` destination, and
`null` for the chat apps. `422 lead_notifications.too_many_webhooks` past 5,
`lead_notifications.duplicate_webhook` for a URL already added, and
`unknown_platform` / `unknown_field` / `unknown_event` / `title_too_long` (150) /
`label_too_long` (80) for bad input.

#### `PATCH /sites/{site_id}/lead-notifications/webhooks/{webhook_id}`

Partial: any of `url` (write-only: send it only to change the URL),
`label`, `platform_override` (`null` goes back to the detected platform), `template`, `events`, plus `"rearm": true` to switch a
disabled destination back on. A new URL is SSRF-checked, re-arms, and mints a
new secret. Returns the same shape as add; `secret` is non-null only when a new
secret was minted for a destination that is (or just became) `json`. `404` for
an unknown id.

#### `DELETE /sites/{site_id}/lead-notifications/webhooks/{webhook_id}`

Removes it; deliveries already queued for it are dropped at send time. Returns
the settings.

#### `POST /sites/{site_id}/lead-notifications/webhooks/{webhook_id}/secret`

Rotates that destination's signing secret (returned once in `secret`, the old
one co-signs for 24 hours) and re-arms it.

#### `POST /sites/{site_id}/lead-notifications/webhooks/{webhook_id}/test`

Queues one `notification.test` delivery to that destination. Returns
`{"queued": true, "webhook_id": "…", "platform": "slack"}`. `422
lead_notifications.webhook_disabled` while it is switched off, `429
lead_notifications.webhook_test_rate_limited` within 30 seconds of the last test.

#### `POST /sites/{site_id}/lead-notifications/preview`

```json
{"webhook_id": null, "platform": null, "url": "https://hooks.slack.com/services/T0/B0/x",
 "template": {"title": "", "fields": ["name", "email"], "show_link": true},
 "event": "lead_captured"}
```

Renders what a destination would get for a made-up lead on this site, with no
network call. `webhook_id` previews a saved destination (its platform and
template unless given; `404` for an unknown id), so the client never needs the
URL. Otherwise `platform` wins, then the platform detected from `url` (a URL
being typed into the add form), `json` when none is given. `event` is
`lead_captured`, `handoff`, `booking`, `test` or `lead_updated`. Returns:

```json
{"platform": "slack", "event": "lead_captured", "signed": false, "body": {"…": "…"},
 "card": {"title": "New lead",
          "fields": [{"label": "Name", "value": "Priya Sharma"},
                     {"label": "Email", "value": "priya@example.com"}],
          "link_label": "Open in Paw"}}
```

`body` is the exact JSON that would be posted; `card` is the same title, fields
and link as plain text, whatever the platform (`link_label` is `null` when the
template hides the link).

#### `GET /lead-notifications/platforms`

The catalogue for the destination editor (same `notifications.manage` gate):

```json
{
  "fields": [{"id": "name", "label": "Name"}, {"id": "email", "label": "Email"}, …],
  "default_fields": ["name", "email", "phone", "message", "page"],
  "platforms": [{"id": "slack", "label": "Slack", "signed": false}, …,
                {"id": "json", "label": "JSON (Zapier, Make, n8n, CRM)", "signed": true}],
  "events": [{"id": "lead_captured", "label": "New lead", "default_title": "New lead"}, …],
  "max_webhooks": 5,
  "title_max": 150,
  "label_max": 80
}
```

#### `POST /sites/{site_id}/lead-notifications/recipients`

Body `{"email": "team@acme.com"}`. Adds the address unconfirmed and emails it a
confirm link that works for 7 days. Nothing else is sent to it until it is
confirmed. At most 5 extra addresses per site (`422
lead_notifications.too_many_recipients`); `422 lead_notifications.email_disabled`
when the server can't send email; `422 lead_notifications.public_url_unset` in
production when `POCKETPAW_PUBLIC_BASE_URL` is unset. Re-adding a pending
address sends a fresh link and voids the old one. Confirm emails are limited to
one per address per site every 30 minutes (`429
lead_notifications.confirm_rate_limited`; removing and re-adding the address
doesn't reset this) and 50 per workspace per day (`429
lead_notifications.confirm_daily_cap`).

#### `DELETE /sites/{site_id}/lead-notifications/recipients/{email}`

Removes the address. Mail already queued for it is dropped at send time.

#### `POST /sites/{site_id}/lead-notifications/test`

Queues a test email to every address that may receive mail now and a test
delivery (`type: "notification.test"`) to every active webhook destination.
Returns `{"emails": ["owner@acme.com"], "webhook": true, "webhooks": 2}`.

#### `GET` / `POST /lead-notifications/confirm/{token}` (public)

The link in the confirm email; the token is the credential, so no session is
needed. `GET` only shows a page with a "Confirm this address" button and
changes nothing, so mail scanners and link previews that fetch the link can't
confirm on someone's behalf. The button `POST`s to the same path, which
confirms (repeating it is harmless). The POST needs no session and no CSRF
token: the path token is the credential. Both answer `400` when the link expired,
was replaced by a newer one, or the address was removed, and both send
`Cache-Control: no-store` and `Referrer-Policy: no-referrer`.

### Routing

| Sink | Lead captured | Concierge handoff |
|---|---|---|
| `push` | bell + push to the workspace owner and admins | bell + push to the workspace owner |
| `email` | the full lead; `reply_to` is the visitor's email when valid | a short notice linking to the conversation |
| `webhook` | each destination that takes it, `type: "lead.captured"` | each destination that takes it, `type: "concierge.handoff"` |

The workspace config (`/notifications/delivery-config`) stays the fallback: its
Slack sink gets every site event (subject to its `routes`), and its webhook gets
the event when the site has no active webhook destination. Each lead is delivered once
per sink, not once per admin. A site event sent to the WORKSPACE webhook also
carries the deprecated flat fields (`kind` = `lead_captured` /
`paw_bar_needs_human`, `title`, `body`, `workspace_id`, `recipient_id: null`,
`actor_id: null`) so receivers that filter on `kind` keep working. Three things
still differ from a plain `notification.created` delivery: `id` is the event id
(`evt_…`), not a notification id; `recipient_id` is `null`; and there is ONE
delivery per event, where the old webhook received one per notified admin.
Site webhooks get the envelope only.

### Workspace webhook

`GET` / `PUT /notifications/delivery-config` (admin) now sign the generic
webhook the same way. The `PUT` response carries `webhook_secret` once, when a
new URL (or a URL that had no secret) is saved; reads return
`has_webhook_secret` instead. Any `PUT` naming a webhook URL re-arms it.
`POST /notifications/delivery-config/webhook-secret` rotates it (returned once,
old secret co-signs for 24 hours).

A webhook saved before signing existed has no secret. It keeps receiving
deliveries exactly as before, **unsigned**, and the config reports
`"signed": false` so the settings screen can say "unsigned: rotate the secret to
sign it". Saving it or rotating its secret turns signing on.
Plain notifications arrive as `type: "notification.created"`. For
compatibility with receivers built before the envelope, the old flat fields are
also kept at the top level of the body:

```json
{
  "id": "68f0c2…",
  "type": "notification.created",
  "created_at": "2026-10-01T09:30:00+00:00",
  "data": {"id": "68f0c2…", "workspace_id": "…", "recipient_id": "…", "actor_id": null,
           "kind": "mention", "title": "…", "body": "…"},
  "workspace_id": "…", "recipient_id": "…", "actor_id": null,
  "kind": "mention", "title": "…", "body": "…"
}
```

The top-level `workspace_id`, `recipient_id`, `actor_id`, `kind`, `title` and
`body` are **deprecated**: read them from `data`. They will be removed in a
later release. There is no key clash: `id` is the notification id in both
shapes (it is also the event id for this type, since each notification is
delivered once per webhook). Every other event type (`lead.captured`,
`concierge.handoff`, `notification.test`), and everything sent to a site
webhook, uses the envelope only: `{id, type, created_at, data}`.

### Webhook payload and signing

```http
POST /your/endpoint
Content-Type: application/json
X-Paw-Timestamp: 1700000000
X-Paw-Signature: v1=<hex HMAC-SHA256(secret, "1700000000.<raw body>")>
                 (v1=<new>,v1=<old> for 24 hours after a secret rotation)

{"id":"evt_…","type":"lead.captured","created_at":"2026-10-01T09:30:00+00:00",
 "data":{"id":"…","site_id":"…","site_name":"Bright Smile","form_type":"lead",
         "name":"Priya","email":"priya@x.com","phone":"","message":"…",
         "properties":{…},"source":{"kind":"form","form_type":"lead","origin":"…",
         "origin_unrecognized":false,"conversation_ref":""},"created_at":"…"}}
```

`id` is the same on every retry of one delivery, so dedupe on it. Any non-2xx
answer (redirects are not followed), or no complete answer within 30 s, is
retried on the schedule above. Only the status code matters: a reply body is
read up to 1 MB and the rest is ignored. The host is resolved and checked when
each delivery is sent and the connection is pinned to the checked address, on a
fresh connection per delivery (never one reused from another host); if DNS
fails nothing is sent and the delivery is retried. After 10 deliveries in a row
that ran out of retries, the webhook is switched off (`webhook_disabled_at`, or
the destination's `disabled_at`) until its URL is saved again, it is re-armed,
or its secret is rotated.

To verify, recompute the HMAC over the timestamp header, a `.`, and the raw
request body (before any JSON parsing), compare in constant time, and reject a
timestamp more than 5 minutes old so a captured delivery can't be replayed:

```python
import hashlib, hmac, time

def verify(secret: str, timestamp: str, raw_body: bytes, signature: str) -> bool:
    if abs(time.time() - int(timestamp)) > 300:
        return False
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + raw_body,
                        hashlib.sha256).hexdigest()
    return any(
        part.strip().startswith("v1=") and hmac.compare_digest(part.strip()[3:], expected)
        for part in signature.split(",")
    )
```

Test vector: secret `whsec_test`, timestamp `1700000000`, body
`{"id":"evt_1","type":"lead.captured"}` gives
`v1=35aea954dafaba38bb223bdd493656857236540655f31dc96809ce7e59e0abe9`.

### Email configuration

| Variable | Purpose |
|---|---|
| `POCKETPAW_CF_EMAIL_ACCOUNT_ID` | Cloudflare account that owns the sending domain. |
| `POCKETPAW_CF_EMAIL_API_TOKEN` | API token with permission to send email. Secret, never logged. |
| `POCKETPAW_CF_EMAIL_FROM` | From address on the onboarded domain, e.g. `notifications@example.com`. |
| `POCKETPAW_CF_EMAIL_FROM_NAME` | Display name. Default `PocketPaw`. |
| `POCKETPAW_FRONTEND_BASE_URL` | Links to the lead and to notification settings. |
| `POCKETPAW_PUBLIC_BASE_URL` | The confirm link points at this API origin. |

Email is off, and the server logs that once, until the first three are set.
Mail goes out through `POST /client/v4/accounts/{account_id}/email/sending/send`.
A `429` or `5xx` from Cloudflare is retried. So are `401` and `403` (a bad token,
or sending disabled on the account): those are fixed by an operator, not by
dropping the mail. The server logs them at error level for operators, and the
workspace owner/admins get one notice a day (kind `owner_email_failing`) saying
lead email is delayed, the platform team has been alerted and queued mail will
be retried. `400`/`422` (a bad message) are not retried.

One-time ops step per sending domain, which adds the SPF and DKIM records
(the domain must use Cloudflare DNS):

```bash
npx wrangler email sending enable example.com
npx wrangler email sending dns get example.com   # check the records
```

### Partner leads on WhatsApp

A lead captured on a site a partner sold to a client (`partner_client_id` set by
`POST /partners/sell`) also goes to that client, the shop owner, on WhatsApp. The
shop owner never signs in, so this is how they hear about the lead. It is sent
only when the client has a `whatsapp` number AND `whatsapp_opt_in_at` is set,
and only for `lead.captured` (a handoff lead is not routed, as above). The
site's `events` settings don't control it; the client's consent does, and
`whatsapp` is not accepted as a sink by `PUT /sites/{site_id}/lead-notifications`.

The message goes out from the PLATFORM's MSG91 account (not the workspace's
`msg91` connector used by /growth) as the pre-approved template, with this one
body variable, on one line and at most 900 characters:

```text
New enquiry for {site name} via Paw Sites by PocketPaw: {visitor name} — {message} Contact: {phone or email}
```

The contact is kept whole and the message is cut to fit (the site name is cut at
80 characters, the visitor name at 120). In the visitor's text, WhatsApp
formatting marks (`*`, `_`, `~`, backticks) are removed and links are broken
(`https://` becomes `hxxps://`), so a visitor can't style the message or plant a
tappable link. The lead email already carries the visitor's phone and email, so
the WhatsApp text includes one of them: the shop owner has no other way to reply.

Register the template as `{{1}}` plus a short fixed prefix, and end it with an
opt-out line such as "Reply STOP or ask <partner name> to stop these messages".
Meta's 1024-character limit covers the whole body, so keep the fixed text under
about 100 characters. Inbound STOP is not handled yet; for now the partner clears
the opt-in.

Consent follows the number: a client PATCH that changes `whatsapp` clears
`whatsapp_opt_in_at` unless the same PATCH sets it again.

Delivery uses the same outbox and retry schedule as webhooks (sink `whatsapp`,
worked in the webhook lane). The row holds only the lead id and site id; the text
is built when it is sent. At send time the client must still be opted in, on the
same number, and not archived, or the row is dropped; if that check can't be made
(the lookup fails) the row is retried. An MSG91 `4xx` (other than `429`) or a
rejected send is dropped, and a `429`, `5xx` or network error is retried. Only the
error code and HTTP status are stored. The other sinks never wait on it.

Each message is paid for, so one number gets at most 30 a day per workspace
(rolling 24 hours, counted on the outbox). Past that, leads are still saved and
emailed; each skipped one logs one warning (lead and site ids only).

| Variable | Purpose |
|---|---|
| `POCKETPAW_MSG91_PLATFORM_AUTHKEY` | Authkey of the platform MSG91 account. Secret, never logged. |
| `POCKETPAW_MSG91_PLATFORM_INTEGRATED_NUMBER` | The WhatsApp sender number on that account. |
| `POCKETPAW_MSG91_PLATFORM_LEAD_TEMPLATE` | Name of the approved new-lead template (one body variable). |
| `POCKETPAW_MSG91_PLATFORM_LANGUAGE` | Template language code. Default `en`. |

Until the first three are set, nothing is queued: each skipped lead logs one
warning (lead and site ids only), and the lead, bell, email and webhook go out as
usual.

## Ship — Managed Deploys

SHIP-3. The `/api/v1/ship` surface behind the /ship console: a workspace
provisions a **box** (a VPS running Dokku), registers **apps** on it, and
deploys them. Every route is license-gated and scoped to the caller's active
workspace — the workspace never travels in a body or query param, and an id
belonging to another tenant reads as `404`, never `403` (existence does not
leak).

Long work never blocks the request. `POST /ship/boxes` and
`POST /ship/apps/{id}/deploy` enqueue an ARQ job and return immediately with a
pollable record; the engine-backed routes (domains, database, scale, checks,
resources, volumes, restart, rebuild, logs, metrics) run inline over SSH and
answer `409` with `code: ship.*_failed` when the deploy engine refuses.
pollable record; the engine-backed routes (domains, database, logs, metrics)
run inline over SSH and answer `409` with `code: ship.*_failed` when the deploy
engine refuses.

**Secrets never cross this surface.** A box's SSH key is decrypted only inside
the engine session and shredded with it. App env **names** are accepted and
stored (`env_refs`); env **values** are not. A database's connection string
stays on the box — `POST /ship/apps/{id}/db` returns the NAME of the variable
holding it.

### `POST /ship/boxes`

Provision a box. Body: `{"provider": "hcloud"}`. `server_type` and `region` are
optional; they default to `cx22` / `fsn1` (Hetzner: 2 vCPU / 4 GB / 40 GB in
Falkenstein — the cheapest shape that comfortably runs Dokku plus a couple of
app containers), overridable per deployment via `POCKETPAW_SHIP_SERVER_TYPE` /
`POCKETPAW_SHIP_REGION`.

Returns the box in `provisioning`; poll `GET /ship/boxes` until it is `ready`:

```json
{"id": "…", "provider": "hcloud", "ip": "", "status": "provisioning", "price_monthly": null}
```

`status` is one of `provisioning` | `ready` | `degraded` | `destroyed`.

### `GET /ship/boxes`

The workspace's boxes, newest first — a list of the object above.

### `GET /ship/boxes/{box_id}/metrics`

Live box health, read over SSH. Three percentages, `0.0`–`100.0`:

```json
{"cpu": 21.0, "mem": 37.5, "disk": 23.0}
```

`cpu` is derived from the 1-minute load average over the core count and capped
at 100. A box that is not `ready` answers `409 ship.box_not_ready`.

### `DELETE /ship/boxes/{box_id}`

**Parks** a teardown for human approval. Nothing is destroyed, no engine command
runs, and the box keeps its current `status`:

```json
{"status": "pending_approval", "proposal_id": "<instinct-action-id>"}
```

The `proposal_id` is a real Instinct Action id: the teardown lands in The Tray
for a human to approve or reject. Only on approval does
`ship.executor.execute_approved_ship_action` touch the box — the request path
never calls the engine's destroy verb. Repeating the call returns the same
`proposal_id` rather than filing a duplicate.

The executor re-checks `ship.manage` against the proposer's **current** role
before it runs, so an approval for a since-demoted proposer fails closed, and
re-approving an already-executed action never fires twice.

### `POST /ship/apps`

Register an app on a box. Body: `{"name": "demo", "box_id": "…"}`. Optional:
`image` (the container image reference the deploy ships), `git_ref`,
`build_path` (`dockerfile` | `nixpacks`), `prod`, and `env_refs` (variable
NAMES only). Returns:

```json
{"id": "…", "name": "demo", "box_id": "…", "status": "created", "urls": []}
```

`status` walks `created` → `deploying` → `live` | `failed`. A duplicate name on
the same box is `409 ship.app_exists`; a `box_id` from another workspace is
`404`.

### `GET /ship/apps?box_id=<id>`

The workspace's apps, newest first, optionally narrowed to one box.

### `POST /ship/apps/{app_id}/deploy`

Enqueue a deploy. Takes **no body** — the app already carries its image, and the
attempt pins that image so a later app edit cannot rewrite what is in flight. An
app with no image is `422 ship.app_no_image`; a box that is not `ready` is
`409 ship.box_not_ready`. Returns the attempt immediately:

```json
{"id": "…", "app_id": "…", "status": "queued", "started_at": "2026-07-22T…Z", "finished_at": null}
```

### `GET /ship/apps/{app_id}/deploys`

The app's deploy attempts, newest first. `status` walks
`queued` → `building` → `releasing` → `live`, or lands on `failed`;
`finished_at` is set on a terminal state. Poll this to follow a deploy.

### `POST /ship/apps/{app_id}/domains`

Route a domain to the app and (by default) issue a certificate for it. Body:
`{"domain": "demo.example.com", "enable_tls": true}`. Returns
`{"domain": "…", "tls_enabled": true}` and adds the resulting URL to the app's
`urls`.

### `GET /ship/apps/{app_id}/domains`

`{"domains": [{"domain": "…", "tls_enabled": true}]}` — the domains recorded at
add time.

### `POST /ship/apps/{app_id}/db`

Create a database service and link it to the app. Body is optional; `service`
defaults to `<app-name>-db`. `db_type` picks the engine — `postgres`, `redis`,
or `mongo` (default `mongo`); the box installs all three plugins at provision
time. The injected variable name follows the engine (`DATABASE_URL` for
postgres, `REDIS_URL` for redis, `MONGO_URL` for mongo). Returns:

```json
{"service": "demo-db", "linked_app": "demo", "env_var": "DATABASE_URL"}
defaults to `<app-name>-db`. Returns:

```json
{"service": "demo-db", "linked_app": "demo", "env_var": "MONGO_URL"}
```

`env_var` is the NAME of the variable the link injected. The connection string
is a secret and never crosses the wire.

### `PUT /ship/apps/{app_id}/scale`

Set how many containers run per process type. The body is a `scale` map of
process name → count; a count of `0` stops that process. Process names use the
Procfile grammar (`^[a-z][a-z0-9_-]*$`). Applies on the next deploy. Returns the
app with its new `scale`:

```json
{"scale": {"web": 2, "worker": 1}}
```

### `PUT /ship/apps/{app_id}/checks`

Configure zero-downtime deploys. `zero_downtime` (default `true`) toggles Dokku's
settle-and-drain deploy — the new container must pass its checks before the old
one is retired; `healthcheck_path` is the optional HTTP path the check hits.
Both apply on the next deploy. Returns the app's current settings:

```json
{"zero_downtime": true, "healthcheck_path": "/healthz"}
```

### `PUT /ship/apps/{app_id}/resources`

Set the app's CPU and/or memory ceilings (the cost-control lever, `resource:limit`).
`cpu` is in Dokku's CPU units, `memory_mb` in megabytes; a `0` leaves that
dimension unlimited, but at least one must be non-zero. Applies on the next
container start. Returns the app with its new `cpu_limit` / `memory_limit_mb`:

```json
{"cpu_limit": 1000, "memory_limit_mb": 512}
```

### `POST /ship/apps/{app_id}/volumes`

Create a persistent volume and mount it into the app (`storage:create` +
`storage:mount`). `mount_path` is the absolute container path; `name` is optional
and defaults to `<app-name>-data`. The data survives redeploys (a host bind
mount). Returns the app with its `volumes` list:

```json
{"volumes": [{"name": "demo-data", "mount_path": "/data",
              "host_path": "/var/lib/dokku/data/storage/demo-data"}]}
```

### `POST /ship/apps/{app_id}/restart` · `POST /ship/apps/{app_id}/rebuild`

Restart (`ps:restart`) or rebuild-from-source (`ps:rebuild`) the app. Both are
reversible bounces — the app comes back — so they run inline, not through the
Instinct gate, and they change no persisted config. Each answers a confirmation:

```json
{"app_id": "665…", "action": "restart"}
```

### `GET /ship/apps/{app_id}/logs?num=<n>`

Recent app log lines, newest last (`num` defaults to 100, max 1000). The engine
redacts them before they leave the box:

```json
{"lines": ["2026-07-22T…Z app[web.1]: GET /health 200"]}
```

### `DELETE /ship/apps/{app_id}`

**Parks** an app teardown for human approval, exactly like the box DELETE above.
Nothing is destroyed.

### `GET /ship/apps/{app_id}/metrics`

One app's live health: process state (from Dokku) plus **real per-container
CPU/memory** (from `docker stats` — Dokku's own `ps:report` gives only process
state, not resource usage). `cpu`/`mem`/`disk` are percentages or `null` when the
box could not report them (an old Docker, a down container) — render "—" for a
null, never a misleading 0. Process state always comes back.

```json
{"deployed": true, "running": true, "processes": 1,
 "cpu": 12.3, "mem": 5.6, "disk": 38.0}
```

### Environment variables (SHIP-9)

An app's env vars are stored **Fernet-encrypted at rest** (the same envelope as
the box SSH key) and are **never returned in plaintext** — every response masks
the value to a short hint. Values are decrypted only at deploy time, merged into
the engine's `config:set`, and redacted from every log line. `scope` is one of
`both` (default), `prod`, or `preview`; at deploy only the vars matching the
app's kind (its `prod` flag) plus every `both` var are applied.

#### `GET /ship/apps/{app_id}/env`

Lists the app's env vars, values masked:

```json
{"vars": [{"key": "API_KEY", "masked_value": "sk-…3f9", "scope": "both"}]}
```

#### `PUT /ship/apps/{app_id}/env`

Upserts a batch. Each key is added or overwritten; keys absent from the body are
left untouched. Keys use the POSIX env-name grammar; values are opaque (any
string up to 64 KiB). Returns the full masked list.

```json
{"vars": [{"key": "API_KEY", "value": "sk-live-…", "scope": "prod"}]}
```

#### `POST /ship/apps/{app_id}/env/import`

Bulk-imports a `.env` blob. Blank lines and `#` comments are ignored; each
remaining line is split on the first `=` with surrounding quotes stripped; a line
whose key is not a valid POSIX name is **skipped** (a paste never 422s on one
stray line). Returns the full masked list.

```json
{"dotenv": "API_KEY=sk-live-abc\n# comment\nDEBUG=false"}
```

#### `DELETE /ship/apps/{app_id}/env/{key}`

Removes one variable. Returns the remaining masked list.

### The agent surface (`pocketpaw_ship` MCP)

A chat agent in a room whose pocket has the **Ship connector** bound reaches the
same service layer through sixteen in-process MCP tools — `ship_list_boxes`,
`ship_provision_box`, `ship_list_apps`, `ship_create_app`, `ship_deploy_app`,
`ship_add_domain`, `ship_create_db`, `ship_set_scale`, `ship_set_checks`,
`ship_set_resources`, `ship_create_volume`, `ship_restart`, `ship_rebuild`,
`ship_logs`, `ship_metrics`, and `ship_request_destroy`. Binding the connector
also auto-surfaces the bundled `ship` skill into that room.
### The agent surface (`pocketpaw_ship` MCP)

A chat agent in a room whose pocket has the **Ship connector** bound reaches the
same service layer through ten in-process MCP tools — `ship_list_boxes`,
`ship_provision_box`, `ship_list_apps`, `ship_create_app`, `ship_deploy_app`,
`ship_add_domain`, `ship_create_db`, `ship_logs`, `ship_metrics`, and
`ship_request_destroy`. Binding the connector also auto-surfaces the bundled
`ship` skill into that room.

The agent's surface is deliberately **narrower than the HTTP one**:

| Verb | Operator over HTTP | Agent over MCP |
|------|--------------------|----------------|
| reads, provision, create app, domain, db | runs | runs |
| deploy to a non-prod app | runs | runs |
| deploy to a **prod-flagged** app | runs | **proposes** |
| destroy a box or an app | proposes | proposes |

An operator calling the API with their own credentials is a different actor from
an agent acting on their behalf, which is why the prod deploy splits. Both paths
converge on the same Instinct gate for teardowns: the tool returns
`{"status": "proposed", "proposal_id": "…"}` and the agent is instructed never to
report a destroy as done.
## Sites — Agent Editing Tools (in-process MCP)

Editing a Paw Site from chat does not go over HTTP. The chat agent reaches it
through the in-process MCP server `pocketpaw_sites_manager`
(`ee/pocketpaw_ee/agent/mcp_servers/sites.py`), whose tools are namespaced
`mcp__pocketpaw_sites_manager__<tool>`. Three editing tools live there, one per
hand-authored engine, and they are **not interchangeable** — each rejects the
other's pockets.

| Tool | Engine | Publishes? |
|------|--------|-----------|
| `edit_svelte_component` | `engine: "svelte"` | Builds a draft **preview** (workerd smoke gate; rolls the source back if it fails) |
| `edit_react_component` | `engine: "react"` | **No.** Persists the draft and stops — no build, no deploy |
| `edit_html_file` | `engine: "html"` | **No.** Persists the draft and stops — html runs no build, so there is nothing to gate a deploy on |

A ripple or dynamic site is edited through the pocket specialist's rippleSpec
merge instead. The leaf-edits REST route above is the *native editor's* html path
(uid splice) and is a different entry point from `edit_html_file`, which is the
chat agent's.

### `edit_svelte_component`

Write ONE file of a svelte site's `source` map and build a draft **preview**.

| Arg | Type | Notes |
|-----|------|-------|
| `pocket_id` | string | Required. The svelte site pocket. |
| `component_path` | string | Required. Project-relative, e.g. `src/lib/components/Hero.svelte`, `src/routes/about/+page.svelte`. Must already exist unless `create` is true. |
| `edits` | array | A list of `{old_string, new_string}` blocks applied to the file's current contents. Each `old_string` must match **exactly once**. Exactly one of `edits` / `new_source`. |
| `new_source` | string | The full new file contents (replaces the whole file). Required with `create`. |
| `create` | boolean | Default `false`. Create a NEW file at `component_path`; the path must **not** already exist. |
| `name` | string | Optional site name override on the republish. |

Returns `{ok: true, status: "draft", is_live: false, site: {...}, component_path,
created, unreferenced, message}`.

**Adding a page takes three calls, not two.** A SvelteKit route is two files — the
`+page.svelte` and a `+page.ts` carrying `export const prerender = true`, because
the root page's prerender flag is declared at page level and does not cascade to a
child route — and then an `edits` call on the nav or footer to link it. Adding a
*section* is the familiar two: `create: true` for
`src/lib/components/<Name>.svelte`, then `edits` on `src/routes/+page.svelte` to
import and render it.

**`unreferenced` is the outstanding call's reminder**, and svelte answers it two
ways because a svelte source map holds two kinds of file. A `src/lib/**` module is
reached by an import specifier, resolved rather than pattern-matched (`$lib/...`,
relative and root-absolute forms all resolve to the file they mean). A
`src/routes/**` page is reached by URL, so the question is whether anything links
to it — an import scan would call every legitimate page an orphan. A `+page.ts` or
`+layout.svelte` beside a `+page.svelte` counts as reached through its directory,
since the file-system router claims it with nothing linking to it.

Note the asymmetry with react: an unlinked svelte route still *exists*. SvelteKit's
default prerender `entries` is every non-dynamic route, so the page is generated and
reachable by typing the URL; what it lacks is a way for a visitor to find it. An
unimported react component, by contrast, is absent from the bundle entirely. Either
way `unreferenced` is advisory and never blocking — call 1 of a multi-call add is
unreferenced at the instant it lands, so refusing it would make adding a page
impossible — and it is always `false` for an ordinary edit.

**It publishes a preview, and rolls back.** Unlike its react and html siblings this
tool republishes: the edit is persisted, a preview is built behind the workerd smoke
gate, and a `SmokeGateFailed` restores the pocket to its prior state before
re-raising. The rollback shape differs by mode — an ordinary edit restores the
file's previous contents, while a failed `create` **removes the key**, because a
create has no previous contents and writing `""` back would leave an empty file at a
real route for the next publish to serve.

**Write scope is enforced, not advisory**, and the guard arrived with `create`:
while the tool could only overwrite existing keys, every writable path had already
been vetted when `create_svelte_site` landed the map. The resolved path must sit
under `src/` (there is no `public/` or `static/` on this track), and the
generator-owned paths are rejected: `src/lib/paw/`, the gated-site auth files
(`src/hooks.server.ts`, `src/lib/auth.ts`, `src/app.d.ts`) and the build shell
(`package.json`, `vite.config.ts`, `svelte.config.js`). Paths are normalized
(backslashes, `.`/`..`) before the check. The policy lives in
`ee/pocketpaw_ee/sites/svelte_paths.py`.

The guard is checked *before the pocket is read*, and that ordering is load-bearing:
`svelte-scaffold.ts` throws on a generator-owned path at materialize time, and that
throw is not a `SmokeGateFailed`, so it would escape the rollback above and leave
the pocket permanently carrying source every future publish chokes on.

Errors (relayed to the agent as `is_error` with the code, so it can fix and retry):

| Code | When |
|------|------|
| `site_edit.invalid_args` | Not exactly one of `edits` / `new_source`. |
| `site_edit.create_needs_source` | `create` without `new_source`. |
| `site_edit.reserved_path` | The resolved path is generator-owned. |
| `site_edit.path_outside_source` | The resolved path is outside `src/`. |
| `site_edit.no_match` / `site_edit.ambiguous_match` | An `old_string` matched 0 or >1 times. Make it more specific and retry. |
| `pocket.not_svelte_site` | The pocket is not a svelte Paw Site. |
| `pocket.svelte_component_exists` | `create` on a path that already exists. |
| `site_component.not_found` | `create` is false and the path is not in the source map. |
| `plan.feature_denied` | The workspace's plan lacks the `sites` feature. |

Every write goes through `pockets_service.set_svelte_source_file` (or
`remove_svelte_source_file` on a create rollback), which emits `PocketUpdated` and
records a draft `ArtifactVersion` snapshotting the full edited source map.

### `edit_react_component`

Write ONE file of a react site's `source` map as a reviewable draft.

| Arg | Type | Notes |
|-----|------|-------|
| `pocket_id` | string | Required. The react site pocket. |
| `component_path` | string | Required. Project-relative, e.g. `src/components/Hero.tsx`. Must already exist unless `create` is true. |
| `edits` | array | A list of `{old_string, new_string}` blocks applied to the file's current contents. Each `old_string` must match **exactly once**. Exactly one of `edits` / `new_source`. |
| `new_source` | string | The full new file contents (replaces the whole file). Required with `create`. |
| `create` | boolean | Default `false`. Create a NEW file at `component_path`; the path must **not** already exist. |

Returns `{ok: true, status: "draft", is_live: false, pocket_id, component_path,
created, unreferenced, message}`. To **add a section**, call it twice: once with
`create: true` for `src/components/<Name>.tsx`, then again with `edits` on
`src/App.tsx` to import and render it.

**`unreferenced` is the second call's reminder.** It is `true` when this call
*created* a file that nothing else in the source map reaches — no import specifier
resolves to it, or, under `public/`, no file mentions its URL. Such a file is not
in the bundle: the page renders exactly as it did before. The `message` then leads
with the outstanding step and an explicit instruction not to report the section as
added yet, because a create that stops after call 1 otherwise returns an
unqualified success and the agent tells the user about a component they cannot
find. It is advisory and never blocking — call 1 of two is unreferenced at the
instant it lands, every time, so refusing it would make adding a section
impossible. `unreferenced` is always `false` for an ordinary edit; the scan is
scoped to `create` so the common path stays quiet.

**It does not publish and does not enqueue a build**, and that is a deliberate
divergence from the svelte tool rather than an omission. `build_runs_async("react")`
is true: a react publish enqueues a Daytona build and returns before any build
outcome exists, so there is no synchronous result to gate on and nothing to roll
back from — a rollback fired on enqueue-success would revert a good edit.
Persisting the draft is the whole job (the same shape the leaf-edits route
documents). Publishing stays an explicit `publish` call the user asks for.

**Write scope is enforced, not advisory.** The generator owns the prerender shell,
so `index.html`, `paw-prerender.mjs`, `paw.dependencies.json`, lockfiles and
everything under `src/paw/` are rejected. The resolved path must land under `src/`
or `public/`, or be one of the root build files the author owns (`package.json`,
`vite.config.*`, `bunfig.toml`, `.npmrc`; the generator merges them with its
toolchain). Paths are normalized (backslashes, `.`/`..`) before the check, so
`./index.html` and `src/paw/../paw/entry.tsx` are rejected too. This is the same
policy `create_react_site` applies, shared through
`ee/pocketpaw_ee/sites/react_paths.py`.

Errors (relayed to the agent as `is_error` with the code, so it can fix and retry):

| Code | When |
|------|------|
| `site_edit.invalid_args` | Not exactly one of `edits` / `new_source`. |
| `site_edit.create_needs_source` | `create` without `new_source`. |
| `site_edit.reserved_path` | The resolved path is generator-owned. |
| `site_edit.path_outside_source` | The resolved path is outside `src/` and `public/` and is not a root build file. |
| `site_edit.no_match` / `site_edit.ambiguous_match` | An `old_string` matched 0 or >1 times. Make it more specific and retry. |
| `pocket.not_react_site` | The pocket is not a react Paw Site. |
| `pocket.react_component_exists` | `create` on a path that already exists. |
| `site_component.not_found` | `create` is false and the path is not in the source map. |
| `plan.feature_denied` | The workspace's plan lacks the `sites` feature. |

Every write goes through `pockets_service.set_react_source_file`, which emits
`PocketUpdated` and records a draft `ArtifactVersion` snapshotting the full edited
source map — so an edit is a reviewable Branch draft a later publish promotes.

### `edit_html_file`

Write ONE file of an html site's `source` map as a reviewable draft.

| Arg | Type | Notes |
|-----|------|-------|
| `pocket_id` | string | Required. The html site pocket. |
| `file_path` | string | Required. Project-relative and usually at the site **root** — `index.html`, `styles.css`, `about.html`, `img/logo.svg`. Must already exist unless `create` is true. |
| `edits` | array | A list of `{old_string, new_string}` blocks applied to the file's current contents. Each `old_string` must match **exactly once**. Exactly one of `edits` / `new_source`. |
| `new_source` | string | The full new file contents (replaces the whole file). Required with `create`. |
| `create` | boolean | Default `false`. Create a NEW file at `file_path`; the path must **not** already exist. |

Returns `{ok: true, status: "draft", is_live: false, pocket_id, file_path,
created, unreferenced, message}`. To **add a page**, call it twice: once with
`create: true` for e.g. `about.html`, then again with `edits` on `index.html` to
link to it.

**`unreferenced` is the second call's reminder**, the same signal
`edit_react_component` carries, resolved html's way. It is `true` when this call
*created* a file that no other file in the map points at — no `href`, `src`,
`srcset`, `poster`, CSS `url()` or `@import` resolves to it. The reference is
resolved against the referring file's own directory, a link to a directory
matches that directory's `index.html` (`/about` reaches `about/index.html`, which
is what the preview resolver serves), and off-site schemes are excluded, so a
stale `https://example.com/about/` in the markup is not mistaken for a local link.
The file the call just wrote is skipped, because a page whose only link to itself
comes from its own copied nav is still unreachable.

It matters more here than on the react track rather than less: an unimported react
component is invisible, while an unlinked html page is written and deployed and
simply cannot be navigated to — a state that is easy to describe as finished. The
`message` then leads with the outstanding link and says not to report the page as
added yet. Advisory and never blocking, and always `false` for an ordinary edit.

**The argument is `file_path`, not `component_path`, and the difference is not
cosmetic.** svelte and react have a component model; html does not — the scaffold
writes the author's map verbatim into the directory the edge serves, so what
exists is files. Paths are **root-relative with no `src/` prefix**; passing react's
`src/components/Hero.tsx` shape here creates a file nothing serves.

**It does not publish**, for a different reason than react's. React defers because
its build is async and there is no synchronous outcome to roll back from. Html has
no build *at all* (`needs_node_build` is false), so there is no smoke render and
nothing that could reject a bad edit before it deployed — a republish here would
push unvalidated markup straight to a live customer site. Draft-only is the safer
contract, not merely the convenient one.

**Write scope**: only two rejections, because an html site's files legitimately
live at the project root and react's `src/`-or-`public/` rule would reject the
whole track. Paths are normalized (backslashes, `.`/`..`) before the check.

| Rejected | Why |
|----------|-----|
| the `_paw/` namespace | Generator-owned. `_paw/edit-manifest.json` maps each editable element to a byte range; shadowing it makes the next **native** editor edit splice at wrong offsets and land mid-tag — silently. |
| anything escaping the site directory | `..` and absolute paths. |

Errors (relayed to the agent as `is_error` with the code, so it can fix and retry):

| Code | When |
|------|------|
| `site_edit.invalid_args` | Not exactly one of `edits` / `new_source`. |
| `site_edit.create_needs_source` | `create` without `new_source`. |
| `site_edit.reserved_path` | The resolved path is in `_paw/`. |
| `site_edit.path_outside_source` | The resolved path escapes the site directory. |
| `site_edit.no_match` / `site_edit.ambiguous_match` | An `old_string` matched 0 or >1 times. Make it more specific and retry. |
| `pocket.not_html_site` | The pocket is not an html Paw Site. |
| `pocket.html_file_exists` | `create` on a path that already exists. |
| `site_component.not_found` | `create` is false and the path is not in the source map. |
| `plan.feature_denied` | The workspace's plan lacks the `sites` feature. |

Every write goes through `pockets_service.set_html_source_file`, which emits
`PocketUpdated` and records a draft `ArtifactVersion` — the same chokepoint
contract the react tool uses.

**Keep the form plumbing.** If a file contains a `<form>` posting to
`/capture/form`, its `action` and the hidden `paw_site_id` / `paw_key` /
`paw_redirect` inputs are what deliver leads. A rewrite that drops them leaves a
form that still looks right and captures nothing, with no visible change to the
page.

### `set_site_dependencies`

Declare or drop npm packages on a svelte, react or html site. This is the only
writer of the reserved source-map file `paw.dependencies.json`. Every edit tool
above refuses that path in any spelling, case included.

| Arg | Type | Notes |
|-----|------|-------|
| `pocket_id` | string | Required. A svelte, react or html site pocket. ripple is refused (`site_deps.engine_unsupported`). |
| `add` | array | `[{name, range?}]`. `range` is an exact version, an npm semver range or a dist-tag (`next`, `beta`); omit it for `latest`. `"name@range"` strings are accepted too. |
| `remove` | array | Package names to drop. Dropping the last one removes the file. |

Returns `{ok, pocket_id, packages: {name: {version}}, rejected: [{name, code,
reason}], warnings: [{name, code, message}], changed, message}`. A refused package
is not an error: `ok` stays true, and the others still land.

Each add is resolved from registry metadata only. Nothing is installed. Any public
npm package is allowed (the policy since 2026-10-07): there is no release-age,
size, downloads, install-script, native-addon or package-count gate, because
author packages install only in the Daytona build sandbox, which is the isolation
boundary. `latest` and other dist-tags resolve through the packument's
`dist-tags`; a range picks the highest matching version, preferring one that is
not deprecated. The result is always pinned to an exact version. A package is
refused only when:

| `code` | When |
|--------|------|
| `invalid_name` / `invalid_range` | Not a valid npm name, or not a version, range or dist-tag. |
| `non_registry_spec` | git, url, file, tarball, `npm:` alias or GitHub shorthand. |
| `toolchain_reserved` | The name is reserved for the build toolchain by the vendored paw-sites allowlist. None are today: svelte, vite, react and the rest may be declared, and the declared version wins over the generator's pin. |
| `not_found` / `no_eligible_version` | Not on the registry, or no version matches the range / the dist-tag does not exist. The reason names `latest` (or the known tags). |
| `registry_unavailable` | The registry could not be read and the request was a range or tag, which needs it. Retryable. An exact version is accepted as given instead, with an `unverified` warning. |

`warnings` carry `advisory` (a moderate-or-worse npm advisory affects the chosen
version), `deprecated` and `unverified`. They never block. An advisory-endpoint or
jsDelivr outage is ignored rather than refusing the package.

For html, each entry also carries `esm`
(`https://cdn.jsdelivr.net/npm/<name>@<version>/+esm`), which the generator turns
into an importmap, and `integrity` (sha384 of the bytes jsDelivr serves at that
URL) when jsDelivr answered. `integrity` is optional.

`create_svelte_site`, `create_react_site` and `create_html_site` take the same
requests as an optional `dependencies` argument. They resolve them before the
pocket is saved and return `packages` and `rejected` (and `warnings` when there are
any) in the create body. A refused package never fails the create.

**Author packages install only in the build sandbox.** A static svelte site that
declares packages publishes through the ephemeral build lane even with
`PAW_SITES_SVELTE_ASYNC_BUILD` off. Since PP-2, `edit_svelte_component` never
builds on the API host for any svelte site: it verifies the draft in the sandbox
lane (see "Draft verification" below). A host build that gets author packages
anyway is refused with `sites.author_dependencies_need_sandbox` (422).

**Dynamic svelte sites refuse packages.** A svelte site with live-data bindings
(`pattern: "dynamic"`, or `sources` / `actions` / `auth` on the source envelope) is
rendered by a Worker that the sandbox build lane cannot deploy yet. Declaring a
package on one is refused at declaration time with code `engine_unsupported`,
from `set_site_dependencies` and from the create tools' `dependencies` alike, so no
site can reach the publish-time 422.

### Draft verification (`verification`, `verify_site`)

Every `create_svelte_site`, `create_react_site`, `create_html_site`,
`edit_svelte_component`, `edit_react_component`, `edit_html_file` and
`set_site_dependencies` result carries a `verification` object. Creates and
`verify_site` carry the full verdict below; edits carry the faster edit verdict
described under "Edits: static now, build later". It says whether the draft
actually works:

```json
"verification": {
  "status": "passed | failed | unverified",
  "reason": "sandbox_unavailable",
  "content_hash": "…",
  "layers": [
    {"name": "static",  "status": "passed | failed | skipped | unverified", "reason": "…"},
    {"name": "build",   "status": "…"},
    {"name": "browser", "status": "…"}
  ],
  "errors":   [{"layer": "static | build | browser", "file": "…", "line": 1, "col": 1, "code": "…", "message": "…"}],
  "warnings": [ … ],
  "note": "worker-rendered site: browser layer checked the prerendered shell only",
  "checked_at": "ISO-8601"
}
```

`reason` is present only when `status` is `unverified`. `note` is optional.
When the reason is a sandbox one (`waiting_for_capacity`,
`sandbox_unavailable:capacity`, any other `sandbox_unavailable`), the verdict
also carries `message`: the sentence to show the user as written. A full
Daytona org is reported as a queue (`waiting_for_capacity`, then
`sandbox_unavailable:capacity` once about five minutes of retries are spent),
never as an outage. See `docs/runbooks/2026-10-07-daytona-org-capacity.md`.

The three layers:

| Layer | What runs | Where |
|-------|-----------|-------|
| `static` | `paw-sites-gen check` over the same generator input the build gets: svelte compile, TS parse, import resolution (every bare import must be a toolchain package or a declared one), html links and importmap coverage. Installs nothing. | API host, about a second. |
| `build` | The draft preview build: scaffold, install, build. It is the same arq job the editor's `GET /sites/by-pocket/{id}/native-artifact` queues, keyed on the same content hash, so one sandbox warms the editor and answers the agent. html has no build and reports `skipped`. | Daytona sandbox. |
| `browser` | The paw-sites harness (`browser-check.mjs`) loads every built page in headless Chromium and reports runtime exceptions, `console.error`, failed same-origin requests, blank pages, error pages and hydration errors. svelte / react run it in the build's sandbox after a clean build; html gets its own sandbox job. | Daytona sandbox. |

**Status rules.** `passed` means every applicable layer ran and passed. Any
`failed` layer makes the verdict `failed`. Anything that stopped a layer from
running makes it `unverified`, never `passed`: `checker_unavailable`,
`check_crashed`, `queue_unavailable` (arq/Redis down), `sandbox_unavailable`,
`timeout`, `browser_unavailable`, `harness_unavailable`, `harness_install_failed`,
`no_static_pages`, `engine_not_verifiable` (ripple sites, which have no authored
code to check), `verify_unavailable`. A static failure skips the sandbox layers
(`skipped`, reason `static_check_failed`), and spends no sandbox. A generator-owned
build-shell file (see the legacy build-shell migration) or packages on a dynamic
svelte site are static failures too.

**Diagnostics are agent-only.** `errors` and `warnings` messages are run through
`redact_output`, sandbox paths are made project-relative and `site_key_*` tokens are
scrubbed. The whole `errors` + `warnings` payload is capped at 2 KB, with a trailing
`{"code": "truncated"}` entry when something was cut. They never reach the Site row,
`/status` or any UI payload.

**Caching.** A `passed` or `failed` verdict is cached per content hash, so
re-verifying unchanged source is free (the result then carries `"cached": true`).
Any source change produces a new hash and a fresh verification. `unverified` is
never served from the cache. The build job also stores its build + browser report
under the hash, so an editor pre-warm answers the next verify without a second
sandbox.

**Deadline.** A create or `verify_site` waits at most `PAW_SITES_VERIFY_WAIT_SEC`
(default 90) for the sandbox layers, plus a short slack for the static check. On
expiry the verdict is `unverified` / `timeout` and the build keeps running; the next
`verify_site` attaches to the same job.

#### Edits: static now, build later

An edit tool (`edit_svelte_component`, `edit_react_component`, `edit_html_file`,
`set_site_dependencies`) runs only the `static` layer before it answers, about a
second. For svelte and react it then queues the preview build (build + browser) and
returns without waiting:

```json
"verification": {
  "status": "pending",
  "static": "passed",
  "build": "pending",
  "job_id": "site-preview-<pocket_id>-<content_hash>",
  "content_hash": "…",
  "layers": [
    {"name": "static",  "status": "passed"},
    {"name": "build",   "status": "pending"},
    {"name": "browser", "status": "pending"}
  ],
  "errors": [], "warnings": [],
  "checked_at": "ISO-8601"
}
```

`static` and `build` mirror the two layers' statuses. Other shapes an edit can
return:

| Case | `status` | Notes |
|------|----------|-------|
| Static check failed | `failed` | `build` / `browser` are `skipped` (`static_check_failed`); nothing is queued. |
| This exact source was already built (a pre-warm, an earlier verify) or verified | `passed` / `failed` | The full verdict, read from the store; `cached: true` when it was a cached verdict. |
| html | `unverified`, reason `browser_check_on_demand` | `build` is `skipped`; the browser layer runs only when `verify_site` is called. |
| Queue down | `unverified`, reason `queue_unavailable` | |
| `create: true` that nothing links to or imports yet | `skipped`, reason `create_half_step` | No check at all; the edit that wires the file in verifies the whole site. |

**`previous_verification`.** When the queued job finishes, its verdict is attached
to the NEXT result of an edit tool or `preview_site` for that pocket, once, as
`previous_verification` (the full verdict plus `static`, `build` and `job_id`). On a
success result it is a key in the JSON body; on an error result or the image result
of `preview_site` it is a trailing text block. A verdict that `verify_site` already
returned is not repeated. A job that never reports within 15 minutes comes back as
`unverified` / `no_report`. There is no realtime event for it.

**Superseded builds.** A new preview build for a pocket aborts the pocket's previous
queued or running one (arq abort; the sites worker sets `allow_abort_jobs`). A
`verify_site` that was waiting on the aborted job reads its layers as `unverified` /
`superseded`. If the source returns to an aborted render (an undo), that render is
queued again rather than reported as failed.

**One builder origin.** The editor's native-artifact view, the post-edit pre-warm,
the verify pipeline and `preview_site` all compute the armed content hash with the
same origin (`service.resolve_armed_builder_origin`): the request `Origin` when
there is one (recorded per pocket), else the origin the editor last viewed the draft
with, else the Site row's `builder_origin`, else `PAW_SITES_BUILDER_ORIGIN`. One edit
therefore builds one render.

**The draft preview appears before the browser check.** The preview job stores the
draft artifact (and its preview URL) as soon as the build is clean, then runs the
browser harness.

**Timing logs.** Every step logs elapsed milliseconds, so edit latency can be read
from the logs alone: `sites.edit_tool: tool=… pocket=… result=… verification=…
elapsed_ms=…` (API, one line per edit call), `sites.verify: layer=static …` (API),
`sites.verify: layer=queue_wait|build|browser …` (worker) and
`sites.verify: layer=sandbox_wait …` (API, a waiting `verify_site`).

**`edit_svelte_component` rollback.** Only a `static` failure rolls an edit back,
because it is the only failure known before the edit returns: the file is restored
(a created file is removed) and the tool returns
`{ok: false, status: "rolled_back", verification, message}` as data, not as an MCP
error. A `build` or `browser` failure, found by the background job (or read from
the store for source that was already built), keeps the edit staged and is reported;
the agent fixes it with a follow-up edit. `unverified` keeps the edit staged. react
and html edits stay draft-only and carry the edit verdict. The svelte edit result's
`site.preview_url` is always `null`: no local preview deploy is made; the builder
shows the draft from the preview build.

#### `verify_site`

| Arg | Type | Notes |
|-----|------|-------|
| `pocket_id` | string | Required. |

Returns `{ok, pocket_id, verification}`. `ok` means the check ran and answered;
whether the site works is `verification.status`. A missing or foreign pocket is an
error. It waits for the build and browser layers (it is the waiting verify), so the
agent calls it once at the end of a turn's edits, after a fix, or after an
`unverified` / `timeout` result.

#### `preview_site`

| Arg | Type | Notes |
|-----|------|-------|
| `pocket_id` | string | Required. |
| `device` | `desktop` \| `mobile` | Optional, default `desktop` (1280px); `mobile` is 390px. |
| `path` | string | Optional route on a template-built draft (`/play`, `/about`): one leading `/`, no scheme, host, `//`, backslash, `..` or `#`. Ignored on one-page html, svelte and react drafts. |
| `wait_ms` | integer | Optional settle wait before the shutter, clamped to 0-8000. Defaults to 1500 on template-built drafts so canvas, WebGL and client-routed pages can draw. |

A template-built (project) draft is photographed at its own `preview_url` with its scripts running; a `published` draft uses the live URL. With no address, the tool says to call `run_site_build` first (still building or failed) or that there is no static page before publish (`server_only`).

Returns MCP `image` blocks (a full-page JPEG screenshot of the current draft, cut
into at most three tiles, top first; the capture waits for the page's `load` event)
followed by one text block, plus a `previous_verification` text block when an
edit's background verdict is waiting. `verify_site` says
whether the draft builds and loads; this is how the agent sees whether it looks
right. Nothing is stored.

The draft document comes from `draft_markup` for html sites and any pocket whose
on-host build is of its current content (the build dir's content stamp must match;
a stale build is skipped), otherwise from the cached preview render (`get_native_artifact`)
for svelte and react. Errors, none of which mean the site is broken:

- the render is still building: call `verify_site`, then ask again;
- a ripple site with no built draft: no picture;
- Cloudflare Browser Rendering is not configured (`PAW_CF_ACCOUNT_ID` /
  `PAW_CF_API_TOKEN` / `PAW_CF_ZONE_ID`): screenshots are unavailable on this
  deployment.

#### `save_site_reference`

| Arg | Type | Notes |
|-----|------|-------|
| `pocket_id` | string | Required. The pocket must be readable by the caller and in the chat's workspace. |
| `image_url` | string | Required. The public URL of an image the owner attached in chat or uploaded to this site (read back from storage, never fetched), or a Refero screenshot (streamed from `images.refero.design` only, exact host, size-capped, one 20 s deadline). Every other host is refused before any request. |

Stores a design the owner supplied on the pocket. The image must be PNG, JPEG,
WebP or GIF, at most 10 MB, 40 megapixels, 20,000px a side and 30:1 tall, and at
least 200px wide. It is re-encoded to a fresh PNG (first frame, RGB, no metadata) and kept on
the private upload adapter at `sites-references/{workspace}/{pocket}/{reference_id}.png`,
at most 20 per pocket; a site delete removes them. Returns JSON `{ok, reference_id, width, height, looks_like}`;
the id is `ref_` plus a content hash, so saving the same image twice returns the
same id. `looks_like` is the guessed width class (`desktop` or `mobile`).

#### `compare_site_to_reference`

| Arg | Type | Notes |
|-----|------|-------|
| `pocket_id` | string | Required. |
| `reference_id` | string | Required. A `ref_...` id from `save_site_reference`. |
| `viewport` | `desktop` \| `mobile` \| integer | Optional. `desktop` is 1280px, `mobile` 390px, or an exact CSS width (320-1920). Default: guessed from the reference. |
| `path` | string | Optional route on a template-built draft, validated like `preview_site`'s. |
| `wait_ms` | integer | Optional settle wait, clamped to 0-8000, as in `preview_site`. |

Photographs the draft through the same capture path as `preview_site`, at the
chosen width, scales the reference to that width and compares the top of both
(the shorter page, capped at three tiles). The difference is taken on lightly
blurred copies, so anti-aliasing does not count, and averaged over a grid of
square cells. Returns MCP `image` blocks (one REFERENCE | BUILD side-by-side per
tile, then a heatmap with the top regions boxed and numbered) and one text block:
the match (share of grid cells under the threshold), a score per tile, up to five
mismatch regions in CSS px with a 0-100 score, and both page heights. The whole
result stays under 700 KB of base64; lower tile pairs are dropped first, and the
heatmap is always kept. A score measures pixels, not fidelity, so a substituted
font or a placeholder image lowers it. Errors mean no comparison ran, never that
the site is broken.

#### `play_test_site`

| Arg | Type | Notes |
|-----|------|-------|
| `pocket_id` | string | Required. A template-built (`engine: "project"`) site. |
| `path` | string | Optional route on the draft, validated like `preview_site`'s (one leading `/`, no host, `//`, backslash or `..`). |
| `device` | `desktop` \| `mobile` | Optional, default `desktop` (1280x800); `mobile` is 390x844 with touch (clicks become taps). |
| `steps` | array | Optional, at most 25. Each step is exactly one action, below. |

Steps: `{"click": "<css selector>"}` or `{"click": {"x", "y"}}`; `{"press": "<Playwright
key>", "hold_ms"?: 0-3000}` (a hold is keydown, wait, keyup); `{"type": {"selector",
"text"}}` (text up to 200 chars); `{"mouse_move": {"dx", "dy"}}` (relative, within
±2000); `{"scroll": {"dy"}}` (within ±5000); `{"wait": 0-5000}` ms; `{"screenshot":
"<label>"}` (at most 4). Waits and holds may total 40 s. A bad step is refused with its
number and the expected shape before anything connects.

The tool opens ONLY the pocket's own draft `preview_url` (resolved as `preview_site`
does) in Cloudflare Browser Run over CDP
(`wss://api.cloudflare.com/client/v4/accounts/{id}/browser-run/devtools/browser`,
`keep_alive=75000`), never a browser on the API host. It navigates with
`wait_until: load` plus a 1 s settle, then plays the steps; a failed step is logged and
the run continues unless the page closes. Returns MCP `image` blocks (viewport JPEGs,
one per `screenshot` step, or one `final` shot when there were none), then one text
block: the step log, uncaught page errors, console errors and warnings, failed
requests and HTTP responses >= 400 (each list deduped, at most 20 entries of 300 chars,
fenced as untrusted page output), an approximate frame rate from a
`requestAnimationFrame` counter, and a flag on any screenshot whose largest canvas is
one flat colour. Nothing is stored.

Limits: about 60 s per run (later steps are skipped and reported), two runs at a time
per API process, 30 runs per workspace per hour (in memory). The remote session is
closed when the run ends. Errors, none of which mean the site is broken: no preview
address yet (the same build-first / server-only answers as `preview_site`), a site
that is not template-built, the hourly limit, and Cloudflare not configured or the CDP
connect failing ("play-testing is unavailable on this deployment"). The token needs
`Browser Rendering - Edit`, the permission screenshots already use.

#### `GET /sites/by-pocket/{pocket_id}/status` — `verification`

```json
"verification": {"status": "passed | failed | unverified | pending | none", "error_count": 0, "checked_at": "ISO-8601", "content_hash": "…"}
```

Counts only; there is no message field (the model forbids extra keys). It
describes the CURRENT source: after an edit it reads `none` until the new source is
verified. `pending` is a verify in flight (a marker older than 15 minutes reads as
`none`).

**Deploy requirements.** The image ships the harness at `/opt/paw-sites/harness`
(`scripts/vendor-paw-sites.sh` and the `Dockerfile.enterprise` paw-sites stage copy
it; override with `PAW_SITES_HARNESS_DIR`). Set `PAW_SITES_VERIFY_IMAGE` to a Daytona
sandbox image carrying bun, node and Playwright 1.62.1's Chromium; without it the
sandbox tries `playwright-core install chromium` and, if the browser still cannot
launch, the browser layer is `unverified` / `browser_unavailable`.

#### `GET /sites` and `GET /sites/by-pocket/{pocket_id}/status` — `generation`

```json
"generation": "generating | waiting | ready | null",
"generation_session_id": "<chat session id> | null"
```

Whether the agent run that CREATED the site is still working on it, so a reload
mid-build can show the build instead of the bare template. Only the agent create
tools stamp it (`generating`, with the chat session the run lives in); edits,
imports, remixes, upgrades and publish never do. `waiting` means that session's
newest run ended on an unanswered `ask_user`; `ready` means it ended otherwise.
Two endings keep the current value instead of settling: a run cancelled or
interrupted less than 60 s ago (a follow-up message cancels the run in flight
before the next one exists), and a reply whose question was just answered (the
next run is about to start). Both reads re-check rows that are `generating` or `waiting` against the session's
runs and write the settled value back, so the flag cannot stick; a new run in the
same session reads `generating` again. `null` means never tracked (behave as
before), and a deployed site always reads `null` for both fields. Independent of
`status`, `is_live` and the `build_*` fields; publish, previews and billing never
read it.

### Build state on the `publish` response

`publish` returns `{ok, message, site: {...}}`. The `site` object carries the five
original keys (`id`, `pocket_id`, `name`, `url`, `deployed`) plus the build lane's
state:

| Key | Notes |
|-----|-------|
| `build_status` | `none` \| `queued` \| `building` \| `built` \| `failed`. Passed through **verbatim** — an unrecognised value is never normalised. |
| `build_reason` | `"<rung>:<cause>"` explaining how the build settled. `null` until one does. A `failed` status without this is unactionable. |
| `build_job_id` | Handle for the queued build. Persisted, so it survives a reload. |
| `build_in_progress` | Derived. `true` while a build is running, **and for any unrecognised `build_status`**. |
| `is_live` | Derived. The only field to gate "show the user the url" on. |

`is_live` requires a non-empty `url` **and** `deployed` **and** no build in flight,
because each is individually insufficient. This matters on **react**, the only engine
where `build_runs_async(engine)` is true:

- On a **first** publish, `_enqueue_static_build` creates the Site doc with `url: ""`
  and `deployed: false`. That is honest — nothing is serving yet, and the worker flips
  both when the deploy succeeds — but it means `url` alone is an empty string.
- On a **re-publish**, `url` and `deployed` deliberately keep the *previous* deploy's
  values so a rebuild never reports a working site as down. Both say "live" while the
  url serves the pre-change page.
- `build_status` alone cannot tell a never-built pocket (`none`) from a finished one.

`build_in_progress` reads an unknown status as in-progress, which is the wire contract
and the deliberate **opposite** of `build_state.should_enqueue`, which treats an
unknown status as terminal. Both are correct on their own axis: a redundant build costs
one sandbox, while a spurious "your site is live" costs the user's trust.

The derivation lives in `sites.service.build_wire_state` and is shared with the status
tool below, so the two surfaces cannot disagree about whether a site is live.

### `get_site_build_status`

Read-only. Takes `pocket_id` and returns `{ok, message, pocket_id, site_id, name,
published, url, deployed, build_status, build_reason, build_job_id, build_in_progress,
is_live}`.

This exists because a react publish is **asynchronous**: the `publish` call returns
before the build starts, so its response can never report how the build ended. Without
a later read, `queued` is a dead end — the agent learns a build was enqueued and has no
way to discover it finished.

A pocket with no Site doc returns `published: false` rather than an error; from the
caller's side "this was never published" is the useful answer, and it is correct whether
the pocket has no site or does not exist. The read resolves the canonical Site doc
through `canonical_site_for_pocket`, which is tenant-scoped on the workspace — that
filter is the access check, and there is no plan gate because nothing is mutated.

### Project sites (`engine: "project"`)

A project site is a whole repo started from a paw-sites base template: `static`
(hand-written HTML and CSS, no build step) or a framework (Astro, TanStack Start,
Vite + React + Hono, Next, SvelteKit on Cloudflare Workers). Twelve tools on the same
server create and edit it (`ee/pocketpaw_ee/agent/mcp_servers/sites_project.py`);
every one refuses a pocket of any other engine.

**Every new site is a project.** The /sites create turn loads the bundled
`pocketpaw-site` skill (the platform contract: the loop, integrations, secrets, plan
rules) and these tools; the old `create_*_site` tools, the three old-engine edit
tools and the pocket specialist's create are denied on that turn
(`surface_registry._SITES_LEGACY_AUTHORING_DENY`). The agent starts from `static`
only for content pages (landing, portfolio, brochure, event; no npm packages, no
bundler) and picks a framework template when the site is an app (game, 3D/WebGL,
canvas, simulation, editor, dashboard), needs npm packages, needs server logic,
accounts or a database, or the user names a framework; `vite-react-hono` is the
default for a client-heavy app with no server needs, and when unsure it picks the
framework. It names the template and a one-line reason before starting. An app or game also
loads the bundled `sites-app-plan` skill: the agent writes `PLAN.md` at the repo root (core
loop, a small complete v1, screens and states, controls, tech, assets, milestones) before any
UI file, checks it with the user through `ask_user`, then builds one milestone at a time with a
build and a preview after each. A project refine on a repo with a `PLAN.md` picks up the next
unticked milestone. A create-time engine hint from the UI picks the template
(`handlers/sites.py::CREATE_ENGINE_TEMPLATE`):

| Hint (`meta.engine`) | Template |
|------|------|
| `html`, `ripple` | `static` |
| `react` | `vite-react-hono` |
| `svelte` | `sveltekit` |
| `project`, none, anything else | the agent picks (`static` by default) |

Refine of an existing html, svelte, react or ripple site is unchanged: it routes by
the site's own engine to that engine's edit tool. Import-create (a captured design
brief) still routes on the brief's engine.

**Lead forms on `static`.** A contact form uses the native capture contract
(`__CAPTURE_API_BASE__`, `__SITE_ID__`, `__CAPTURE_SIGNED_KEY__`); a project publish
resolves those placeholders in the static pages with the live identity
(`project_build.apply_capture_tokens_to_bundle`).

**Integrations.** `connect_site_integration` answers with that provider's wiring line
(`sites_create._INTEGRATION_NEXT_STEPS`, one per registered provider): the client form
(`data-paw-checkout`, `data-paw-subscribe`, `Paw.call(provider, action, args)`) and the
server form (`pawCall(env, provider, action, args)` through the `paw-integrations`
recipe, authenticated by `env.PAW_GATEWAY_TOKEN`).

| Tool | Args | What it does |
|------|------|--------------|
| `list_site_templates` | none | `{templates: [{slug, name, summary, when_to_use, stack, target, recipes}]}` from `paw-sites-gen starters --json` (cached per process) |
| `start_site_from_template` | `slug`, `brief`, `name?` | `template-copy` into a temp dir, then creates the draft pocket: `type="site"`, `pattern="landing"`, `engine="project"`, `site_meta.project = {template, framework, recipes: []}`. Returns `pocket_id`, `next_steps`, `verification`, and AGENTS.md as a second verbatim text block. A template with a binary file is refused (`sites.template_binary_files`) |
| `list_site_recipes` | `template?` | `{recipes: [{id, name, summary, applies_to, requires, conflicts, plan, bindings, secrets, env}]}` |
| `apply_site_recipe` | `pocket_id`, `recipe_id`, `dry_run?` | Runs `apply-recipe` on the source map in a temp dir and writes the changed files back in one save; records the id in `site_meta.project.recipes`. Returns `written`, `packages_added`, `migrations`, `binding_requests`, `secrets` / `secret_names`, `env_requests`, `glue_tasks`, `verify`. A conflict or error writes nothing (`is_error`, `status: "conflict"` / `"error"`) |
| `list_site_files` | `pocket_id`, `prefix?` | `{files: [{path, size}], file_count, truncated}` |
| `read_site_file` / `read_site_files` | `pocket_id`, `path` / `paths` | A JSON block, then one verbatim `=== FILE: <path> (<n> bytes) ===` block per file. Over 200,000 bytes a file is `truncated`; past 400,000 bytes per call a file is `omitted` |
| `write_site_files` | `pocket_id`, `files: {path: contents}` | Create or overwrite. 1 MiB per file, 4 MiB and 200 files per call; the whole map stays under the build's 5,000 files / 50 MiB |
| `patch_site_file` | `pocket_id`, `path`, `edits: [{old, new}]` | Each `old` must match exactly once (the same rule as the other edit tools); nothing is saved otherwise |
| `delete_site_files` | `pocket_id`, `paths` | Every path must exist; `package.json` cannot be deleted |
| `run_site_build` | `pocket_id` | Queues the draft build of the current files (the preview lane) and waits up to 30 s. `status` is `built` / `failed` / still `queued` or `building`; `preview_url`, `preview_mode`, and the log tail as a text block on a failure |
| `get_site_build_log` | `pocket_id`, `job_id?` | The latest (or named) build's status, `current`, and its redacted log tail (last 12,000 characters) |

**Paths.** Relative to the repo root, forward slashes. Refused
(`sites.project_bad_path`): absolute paths, drive letters, `..`, backslashes, NUL,
anything under `node_modules/`, `.git/` or `.paw/`, `paw-build.json`, and real
`.env` / `.env.*` / `.dev.vars` files (only `*.example` variants). Secret values never
live in the source map.

**Every write** (`write_site_files`, `patch_site_file`, `delete_site_files`, `apply_site_recipe`)
saves the draft as one version and queues the build of the new source:
`verification` is `{status: "pending", build: "pending", job_id}` (or `passed` when
that exact source already built). A change to `package.json`'s dependency lists drops
the stale lockfile (`lockfile_removed`), because the sandbox installs with
`--frozen-lockfile` when one exists.

**Recipe plans.** A recipe's `plan` (`free` / `site` / `staff`) is checked against the
site's own plan with `entitlements.site_paid_backends_entitled`, the predicate the
binding provisioner uses; below it is `sites.recipe_plan_required` and nothing runs.

**Secrets.** Recipes return secret NAMES. The agent requests each one with
`request_site_secret` (the secrets lane); no tool here writes a value.

## Fabric — Transform Mappings (source→Fabric ingest)

The transform surface over the per-workspace `FabricIngestConfig`: which
sources land as typed Fabric objects, and how. A mapping's `source_kind`
picks the pipeline:

- `"firestore"` (default) — the original reader path: mirror a Firestore
  collection, keyed on the doc path, with a real high-water cursor.
- `"connector"` — pull records through the OSS connector→Fabric ingestor
  registry (`pocketpaw.connectors.fabric_ingest.FABRIC_INGESTORS`;
  `gcalendar` is the first registered adopter). By convention `collection`
  holds the connector name (it stays the routing key everywhere);
  `connector_id` overrides it when they differ. The run resolves the
  workspace's **enabled** `WorkspaceConnector` row and calls the ingestor
  with that row's `user_id`, so a user-scoped connector reads with that
  member's OAuth token bucket (`null` = the shared/workspace bucket).

All routes are license + plan-feature `fabric` gated (business tier and up).
Reads require `fabric.read`, mutations (author, delete, run-now) require
`fabric.write`; the workspace is always the caller's active workspace — it
never travels in a request body.

### `GET /fabric/ingest/mappings`

Returns `{"mappings": [...]}` — the caller's workspace's authored mappings
(empty list when nothing is configured yet). Shown regardless of the config's
`enabled` flag so a paused pipeline is still visible.

### `POST /fabric/ingest/mappings`

Author one mapping — create-or-replace, keyed on `collection` (201). Body:

```json
{
  "collection": "gcalendar",
  "object_type_id": "ot-calendar-event",
  "source_kind": "connector",
  "connector_id": null,
  "field_map": {},
  "cursor_field": "",
  "link_rules": []
}
```

A malformed mapping (blank `collection` / `object_type_id`, blank field-map
entries) is rejected with 422 before anything is stored.

### `DELETE /fabric/ingest/mappings?collection=<key>`

Remove the mapping keyed on `collection` (204; 404 when it doesn't exist).
The key rides a query param, not a path segment — Firestore collection paths
can contain `/`.

### `POST /fabric/ingest/run`

Run one mapping's ingest immediately. Body: `{"collection": "<key>"}`.
Returns the ingest result envelope:

```json
{
  "workspace_id": "…", "source_id": "gcalendar", "status": "ok",
  "mode": "backfill", "objects": 3, "cursor": "", "errors": []
}
```

Misconfiguration — no mapping for the key, connector not connected or
disabled, no ingestor registered under the connector id — reports
`status: "error"` with the reason in `errors` (HTTP 200, matching the
background sweep's never-raise, per-source isolation contract). Re-runs are
idempotent: objects upsert by `(source_connector, source_id)`.

---

## Social Sign-In & Connected Accounts

Google and GitHub sign-in, plus the Settings surface where a signed-in user
connects and disconnects those identities. Seven endpoints in two groups, and
the groups differ in what authorises them — which is the thing to get right
before changing any of this.

### Cloud routes authenticate at the route level

**Every cloud route needs its own guard.** The global `AuthMiddleware` does not
gate `/api/v1/`: it builds `is_auth_optional` from
`auth_optional_prefixes = ("/api/v1/",)` and skips its final 401 for every
match, so that ee routes resolve identity through fastapi-users instead. The
cascade still runs and still populates `request.state` — session cookies, API
keys, `full_access` — so routes mounted at the shared prefix can read it; it
simply is not the thing that rejects.

So when you add a cloud route, a session dependency (or an explicit in-handler
check) is **required**, not belt-and-braces. `tests/cloud/auth/test_route_auth_audit.py`
asserts this across every mounted router and keeps an allowlist of the routes
that are public by design, each with its reason.

### Verifying an auth change locally proves nothing by default

`POCKETPAW_LOCALHOST_AUTH_BYPASS` **defaults to true** and grants
`request.state.full_access` to any caller whose address is loopback. On a dev
box you therefore cannot tell "this endpoint requires auth" from "this endpoint
let me in because I am on localhost" — a `curl` from your own machine succeeds
either way.

Set it to false before testing an auth change by hand:

```bash
export POCKETPAW_LOCALHOST_AUTH_BYPASS=false
```

Better, assert it in a test against the ASGI app with no session, the way
`tests/cloud/sessions/test_runtime_route_auth.py` does. The bypass refuses a
spoofed `X-Forwarded-For`, so a remote caller cannot claim loopback — the trap
here is local verification, not a production hole.

### Guest onboarding (BYOK-first, 2026-09-01)

| Endpoint | Notes |
|---|---|
| `POST /auth/guest` | `{api_key, provider?="anthropic", base_url?, model?}`. Rate-limited per IP (429). Validates the key against the provider FIRST (422 `byok.key_rejected` / `byok.key_rate_limited` / `byok.provider_unavailable` / `byok.provider_unsupported`); a dead key mints **nothing**. `provider` is `anthropic` or `openai_compatible`; the latter REQUIRES `base_url` and `model` (422 `byok.base_url_required` / `byok.model_required`) and the URL must be https on a host that is external **after DNS resolution** — the name is resolved and every address it answers with is checked, so a public hostname pointing at a private range is refused like the private address itself (422 `byok.base_url_rejected`). The request that verifies the key is then sent to that exact resolved address, with redirects off. On success mints an anonymous user (`is_guest`) + workspace + default agent, stores the key encrypted (the same per-workspace Fernet store the `/byok` routes use), and answers exactly like `POST /auth/login` (204 + cookies). Public by necessity — a guest has no account yet; on the route-auth-audit allowlist with that reason. |
| `POST /auth/guest/upgrade` | Authenticated guest only. `{email, password}` attaches real credentials to the **same user id** (workspace, sessions, key all stay) and flips `is_guest` off. 409 `auth.email_taken` / `auth.not_a_guest`. The stock `/auth/register` always creates a NEW user, hence the dedicated route. |

Guest limits are server-side and fail-CLOSED: 2 sessions and 40 turns/day by
default (per-user `guest_limits`). Over-limit responses are 402 with top-level
`{"code": "guest_limit_reached", "kind": "sessions"|"turns"}`; uploads answer
403 `{"code": "guest_upload_forbidden"}`; a guest whose stored key is missing
or undecryptable gets 402 `{"code": "guest_key_required"}` — guests never fall
back to platform credentials. `GET /auth/me` carries `is_guest`.

`POCKETPAW_GUEST_SESSIONS` and `POCKETPAW_GUEST_TURNS_PER_DAY` raise those caps
deployment-wide. They are FLOORS, not replacements: the larger of the env value
and the guest's own `guest_limits` wins, so a single guest can still be lifted
by their row. Both are unset in production and both ignore a non-integer, zero
or negative value rather than applying it — there is deliberately no "disable
guest limits" switch, because zero is what an operator types when they mean
unlimited and the guest turn counter (`metering.service.try_spend`) reads a
cap of zero as *refuse every turn*. A dev box turns the caps off by setting them past anything it will reach:

```bash
export POCKETPAW_GUEST_SESSIONS=1000
export POCKETPAW_GUEST_TURNS_PER_DAY=100000
```

Turn billing: every workspace with a stored BYOK key (guest or not) now runs
its chat turns on that key — the executor resolves credentials per turn and
threads them into the agent pool's isolated backend. The turn's model must
belong to the key's provider (402-style `byok.model_provider_mismatch` error
frame on a mismatch, never a silent upstream 401). A gateway key
(`openai_compatible`, 2026-09-09) is exempt from that check: a gateway's model
ids are its own namespace, so there is no name shape the server could check
against, and the model that actually runs is the `pydantic_ai_model` the
credential resolver pins — the pydantic_ai backend, which is the one a gateway
turn runs on, accepts a per-send `model_override` only to ignore it.

**The gateway address is re-checked on every turn** (2026-09-11). A stored
`base_url` is resolved again before the turn runs, and every address it
resolves to must be external. A row written before this check existed, or a
host whose DNS later points inside, gets a terminal
`byok.base_url_rejected` error frame. The turn is refused, not quietly moved
onto platform credentials — a tenant's bad address must not spend the
platform's money.

**A gateway turn does not go through the LiteLLM proxy.** An Anthropic key
rides as a forwarded `x-api-key`, which works because the proxy knows where
Anthropic is; there is no model group pointing at a URL a user typed, so a
gateway turn is sent straight to `base_url` through the runtime's own
`openai_compatible` provider. Those turns therefore produce no spend-log row
and skip the proxy's guardrails. Weigh that before a paid tier rides the same
seam.

### BYOK key management

| Endpoint | Notes |
|---|---|
| `GET /byok/key` | `ByokStatus` — `configured`, `provider`, `base_url`, `model`, `last4`, `key_hint`, `last_verified_at`, `last_error`. Built from display-only columns; answering never decrypts, and no route ever returns the key. |
| `PUT /byok/key` | `{provider?="anthropic", api_key, base_url?, model?}`. Validates against the provider (or the gateway's own `/chat/completions`), then encrypts and upserts. Same shape rules and error codes as `POST /auth/guest`. An `anthropic` body carrying `base_url` or `model` is refused rather than silently ignored. |
| `DELETE /byok/key` | Idempotent. Removing an absent key succeeds. |

### BYOK key management

Workspace-scoped, not user-scoped, matching where a credential is spent. Every
response is a `ByokStatus`; no route on this prefix returns a key, and there is
no echo on save. Once written, a key is write-only from the API's point of view.

| Endpoint | Notes |
|---|---|
| `GET /byok/key` | `ByokStatus` — `configured`, `provider`, `last4`, `key_hint`, `last_verified_at`, `last_error`, plus the image columns below. Built from display-only columns; answering never decrypts. |
| `PUT /byok/key` | `{provider?="anthropic", api_key}`. Validates against the provider, then encrypts and upserts. A key the provider rejects is never written. |
| `DELETE /byok/key` | Idempotent. Removing an absent key succeeds. Clears the LLM columns rather than dropping the row when an image key still lives on it, so rotating one credential never takes the other with it. |
| `PUT /byok/image-key` | `{api_key}` — the workspace's own fal.ai key, for illustrations. Shape-checked at the edge (`<key-id>:<secret>`) and stored encrypted, but **not** validated against fal: fal has no free endpoint that proves a credential without generating an image, so a save-time check would spend money on every paste. A bad key surfaces on the first illustration as `image_last_error`. |
| `DELETE /byok/image-key` | Idempotent, and it never touches the LLM key. Safe to call: the workspace falls back to the platform illustrator under the daily cap (an account) or to the guest refusal (a guest), where a workspace with no LLM key answers 402 on every turn. |

`ByokStatus` carries four image columns alongside the LLM ones. They are
display-only and independent of the LLM key — a workspace may have either
credential, both, or neither:

| Field | Meaning |
|---|---|
| `image_configured` | Whether a fal key is stored. |
| `image_last4` | Last four of the SECRET half, so two keys sharing a key id still read differently. |
| `image_key_hint` | The key id, which is the non-secret half of a fal credential. Never the secret. |
| `image_last_error` | Why the last generation was refused, or `null`. Stamped when fal answers 401/403 and cleared on the next successful save. There is no `image_verified_at`, because this is the whole verification story for the credential. The text comes from the provider and is run through the output redactor before it is stored, so an error body that echoes the submitted key does not land in a field the API hands back. |

**A workspace image key bypasses the guest illustration refusal.** Guests are
normally refused an illustration outright, and accounts are metered against a
daily platform cap. A workspace with its own fal key is neither: it is not
refused for being a guest, and it does not claim the platform budget. The guest
refusal exists because a guest can mint a fresh workspace for a fresh ceiling,
which is an argument about the platform's money and says nothing about someone
spending their own. Note that this removes the spend ceiling but not the request
rate — a BYOK illustration path is not rate-limited today.

### Sign-in endpoints (no session — that is the point)

| Endpoint | Notes |
|---|---|
| `GET /auth/social/providers` | `{providers: [...]}` — only providers whose credentials are set. An unconfigured provider is **absent**, not present-and-broken. |
| `GET /auth/social/{provider}/login` | Begins consent, 302s to the provider. Takes `flow=web` or `flow=desktop`, and `next=<relative path>`. |
| `GET /auth/social/callback` | The provider's redirect. Redeems the code, applies the policy, then signs in **or** links. |
| `POST /auth/social/exchange` | `{xc}` traded for a bearer token. How a desktop client gets its FIRST token. Rate-limited per IP. |

Unauthenticated by necessity: the caller has no session yet. The control is the
single-use `state` from `auth/_oauth_state.py` — server-side, 32 bytes,
GET-then-DEL, 600s TTL, namespaced per flow so an SSO state cannot be spent on
the social callback. Server-side rather than a signed token deliberately: a
self-verifying state token verifies for *anyone* who presents it, which is
CVE-2025-68481 against fastapi-users.

Failures **redirect rather than return JSON**, because these are reached by a
full-page browser navigation and a JSON body would render as raw text in the
address bar. A refusal goes to `<frontend>/?auth=signin&auth_error=<code>` —
the dialog reopened with an explanation, because a refusal is a UI state and
not an error page.

The desktop branch redirects to `<frontend>/oauth-callback?xc=<code>` carrying
a **one-time reference, never a token**: 60-second TTL, single-use. A token in
a URL leaks through browser history, `Referer`, window titles and every proxy
log on the path; a spent reference is worthless.

`flow` and `next` are read from the state payload, never from the callback's
query string — a callback URL is attacker-influenced by definition. `next` is
re-validated server-side to a same-origin relative path (one leading slash, no
backslash), so `//evil.com` and absolute URLs degrade to `/`.

### Connected-accounts endpoints (session required)

| Endpoint | Notes |
|---|---|
| `GET /auth/social/identities` | `{identities: [{provider, account_email, linked_at}]}`. `linked_at` is null for rows linked before that field existed. |
| `POST /auth/social/{provider}/link` | Returns `{authorize_url}` — a URL, **not** a 302. Takes `flow=web` (default) or `flow=desktop`, and `next=<relative path>`. |
| `POST /auth/social/link/complete` | Desktop only. `{code}` → `{provider, identities}`. See below. |
| `DELETE /auth/social/identities/{provider}` | 204 on success. |

All three take `current_active_user`, and the acting account comes from that
dependency only. The provider name is the sole caller-chosen value, so no
request shape acts on somebody else's credentials. **A link endpoint that took
its target user from a body or path parameter would be an account-takeover
primitive, not a settings page** — do not add one.

`POST .../link` returns a URL rather than redirecting because Settings calls it
with `fetch`, which follows a 302 opaquely: the request would succeed against
the provider's HTML and the page would never move. The client assigns the URL
to `window.location`. These three return JSON errors in the shared `CloudError`
envelope, unlike the sign-in routes above, because they are XHR with a caller
waiting on a response.

The link flow reuses the sign-in callback. The two are told apart by a
`link_user_id` pinned into the state at authorize time, and **the callback
re-checks that id against the session cookie**. That check is load-bearing:
state is a bearer secret, so without it a stolen link state lets an attacker
complete the flow with their OWN provider account, attach it to the victim, and
sign in as them afterwards.

Web link outcomes redirect to `<frontend><next>?social_linked=<provider>` on
success and `?social_error=<code>` on refusal — never to the sign-in dialog,
which would prompt an already-signed-in user to sign in.

### Linking on desktop finishes somewhere else entirely

A desktop client is not "the web client in a window", and this is the one place
that difference is load-bearing. It authenticates with a bearer held in
localStorage, and the Tauri webview that completes consent carries **no cookie
for this origin**. So the callback cannot authenticate anyone at all — and
attaching on the strength of the state alone is exactly the theft the web
branch's cookie check exists to prevent.

The proof therefore moves to a request the app can actually authenticate. Pass
`flow=desktop` when starting the link, and the callback attaches nothing:

```
1. POST /auth/social/{provider}/link?flow=desktop     (Authorization: Bearer …)
   -> {"authorize_url": "https://github.com/login/oauth/authorize?…"}

2. app opens a webview at authorize_url; user consents

3. callback parks the identity and redirects the webview to:
      <frontend>/oauth-callback?link=<code>&provider=<provider>
   or on failure:
      <frontend>/oauth-callback?link_error=<code>

4. webview closes; app redeems the code:
   POST /auth/social/link/complete   {"code": "<code>"}   (Authorization: Bearer …)
   -> 200 {"provider": "github", "identities": [...]}
   -> 4xx CloudError envelope, same auth.* codes as everywhere else
```

`link=` is what distinguishes this from a desktop **sign-in**, which uses `xc=`
on the same `/oauth-callback` route. They are not interchangeable: one attaches
an identity, the other mints a bearer, and they live in separate single-use
namespaces so a code from one is refused by the other.

Step 4 is where authorisation happens. The parked record names the account the
link was started for, and `complete` compares it against `current_active_user`.
**A stolen link code is worth nothing without that account's bearer**, which
makes the desktop path stronger than the cookie check rather than a concession
to it. The code is single-use with a 60-second TTL.

The response carries the refreshed identity list because the window that
started the flow has already closed; a follow-up refetch that failed would
leave the panel stale with no way to explain itself.

Policy refusals (`auth.identity_claimed`, `auth.sso_enforced`,
`auth.unverified_link`) surface as JSON from step 4, which the panel renders
inline. Only a provider or network failure still refuses at the callback, and
it redirects to `/oauth-callback?link_error=…` so the webview closes rather
than sitting on a page it cannot use.

The desktop redirect ignores `next` — the webview's job is to close, and the
Settings panel that opened it is still mounted in the main window. Not building
a `next`-derived URL there also means the hostile-value problem cannot reach
that redirect at all.

An unknown `flow` is **refused** (`social.unknown_flow`, 422) rather than
defaulted to `web`. A desktop client that silently got the web branch would
consent successfully and then attach nothing, which reads as a frontend bug for
as long as it takes someone to find this paragraph.

### Refusal codes

The frontend maps each of these to its own copy in
`core/auth/social-errors.ts`, so renaming one silently degrades a specific
message to a generic fallback.

| Code | Means | Path |
|---|---|---|
| `auth.unverified_link` | The provider would not vouch for any email address. | Both |
| `auth.sso_enforced` | The user's workspace mandates SSO. | Both |
| `auth.identity_claimed` | That identity is already attached to a **different** account. | Link |
| `auth.link_session_mismatch` | The callback's session is not the account that started the link. | Link |
| `auth.last_credential` | Unlinking would leave the account with no way to sign in. 409. | Unlink |
| `auth.not_linked` | No identity from that provider is attached. 404. | Unlink |
| `social.invalid_state` | State unknown, already spent, expired, or from another flow. | Both |
| `social.provider_not_configured` | No credentials for that provider on this server. 503. | Both |
| `social.unknown_provider` | Not `google` or `github`. 422. | Both |
| `social.unknown_flow` | `flow` was neither `web` nor `desktop`. 422. | Both |
| `social.invalid_link_code` | A parked desktop link record could not be rebuilt. | Link |

### The security model — read this before adding provider #3

**On sign-in, a provider-verified email is the only join key.** The policy, in
order:

1. This `(provider, account_id)` is already linked → sign in.
2. No verified email from the provider → **REFUSE**.
3. Verified email matches an existing account → link, then sign in.
4. Verified email, no existing account → create, link, sign in.

Step 2 before step 3 is the whole defence. Matching an **unverified** address
against an existing account is how an attacker attaches `victim@corp.com` to
their own provider profile and walks into the victim's account. Not
hypothetical — this is nOAuth (Entra's mutable, unverified `email` claim) and
GHSA-6g38-8j4p-j3pr. So the rule every adapter must hold to: **compute
`email_verified` from the provider's authoritative source, and never infer it
from the mere presence of an address.** GitHub's `/user` payload carries an
`email` field that is *not* proof of verification; the flag comes from
`GET /user/emails`, which is why the `user:email` scope is required.

Where a provider gives no verified address the adapter reports `email=None`
rather than guessing, and the service turns that into a refusal, not a link.

Step 1 sitting *before* step 2 is also deliberate. A returning user whose
provider has since stopped vouching for their address — they removed it, or
declined the scope on a re-consent — is still the same person, because that
match was on the provider's immutable id. Verification only gates the step that
BINDS an identity to an account it was not already bound to.

**On linking, email is deliberately NOT a join key at all.** The session
already establishes who the user is, so the identity's address is not needed to
resolve an account and must not be used to. The link path looks up only
`(provider, account_id)`:

- already attached to the caller → no-op, because clicking "Connect" twice is
  not an error and reporting one would put the panel in a failure state over a
  state it already has;
- attached to a **different** account → refuse `auth.identity_claimed`. Never
  re-point it. That would hand over this account *and* silently strip a
  credential from the account that legitimately holds it;
- attached to nobody → attach.

Unverified identities are still refused on the link path, but for a different
reason than on sign-in: it preserves the invariant that **every row in
`oauth_accounts` was established from a provider-verified identity**, which is
exactly what makes step 1 above safe when it signs a returning user in on a
link alone. Break the invariant here and step 1 loses its foundation.

**Unlinking refuses to remove the last credential**, and the check is
`_has_usable_password`, not `bool(hashed_password)`. Accounts created by the
social path and by SSO JIT provisioning store an *unusable sentinel*
(`!social-only-...`, `!sso-only-...`) rather than an empty string, because an
empty hash can compare-equal in some verifiers. A truthiness check therefore
reports "has a password" for precisely the users who have none, and would let
them delete their only way in. The test is positive — pwdlib and passlib hashes
are Modular Crypt Format and begin with `$` — so a sentinel added later needs
no change here. It over-refuses an SSO member who could still reach their IdP;
that is the intended direction, because a false refusal costs one password
reset and a false allow is a permanent lockout support cannot undo.

**Enforced SSO refuses both sign-in and linking.** A workspace paying for SSO
is buying the guarantee that its members authenticate through the IdP, and
consumer Google must not become the documented way around it. Linking is
guarded even though a link is not itself a bypass — sign-in re-checks every
time, so an identity attached under enforced SSO could not be spent — because
it would be a bypass lying in wait if that check ever regressed, and it stores
exactly the credential the org enabled the control to exclude. The check also
runs at `begin_link`, so Settings shows an explainable error instead of a round
trip through Google that ends in a redirect.

**Workspace SSO trusts its provider only inside the workspace.** A workspace
admin chooses the OIDC provider, so `GET /auth/sso/callback` does not treat the
provider's email assertion as proof by itself. It signs in an existing account
only if that account is already a member of the workspace whose SSO config is
in use, or if the email domain is in the config's `allowed_domains` *and* is a
DNS-verified domain of that workspace (`POST
/workspaces/{id}/domains/{domain}/verify`). A new account is provisioned only
under such a domain. `allowed_domains` narrows the verified set and is never
ownership proof. A provider that sends `email_verified` as anything but true
is refused; one that omits the claim is accepted, since several enterprise
providers never send it and the two rules above bound what it can reach.
Refusals redirect to the app's sign-in dialog (`<frontend>/?auth=signin&auth_error=<code>`) with `sso.domain_not_allowed`,
`sso.domain_not_verified`, `sso.email_not_verified` or `sso.account_inactive`.

Provider access tokens are never stored. Sign-in needs identity, not ongoing
API access, and a token we never use is avoidable breach surface. Repository
access is codeconnect's job.

### Configuration

| Variable | Purpose |
|---|---|
| `POCKETPAW_GOOGLE_OAUTH_CLIENT_ID` / `_SECRET` | Google sign-in. Unset hides the button. |
| `POCKETPAW_GITHUB_OAUTH_CLIENT_ID` / `_SECRET` | GitHub sign-in. Unset hides the button. |
| `POCKETPAW_PUBLIC_BASE_URL` | Backend origin; the callback URL is derived from it. Default `http://localhost:8888`. |
| `POCKETPAW_SOCIAL_REDIRECT_URI` | Overrides the derived callback outright. Set it when the backend sits behind a proxy whose public origin it cannot infer. |
| `POCKETPAW_FRONTEND_BASE_URL` | Where the SPA lives. Default `http://localhost:1420`. |

Callback URL, registered with both providers:

```
<backend-origin>/api/v1/auth/social/callback
```

**GitHub needs an OAuth App, not a GitHub App.** They are different products
with different consent screens and different token models, and picking the
wrong one costs an hour before anything works. Create it under Settings →
Developer settings → **OAuth Apps**. These credentials are also distinct from
two other Google/GitHub credentials already in this codebase, and reusing
either will not work:

- `POCKETPAW_GITHUB_APP_*` — codeconnect's **GitHub App**, for repository
  access via installation tokens. Sign-in uses its own OAuth App so the
  account-creation consent screen asks for identity only, never repository
  permissions.
- `GOOGLE_OAUTH_CLIENT_ID` / `_SECRET` (no `POCKETPAW_` prefix, OSS core) — the
  Drive connector's per-install data integration.

Scopes are requested at runtime and are identity-only: Google gets
`openid email profile`, GitHub gets `read:user user:email`. `user:email` is not
optional — without it `GET /user/emails` returns 403, no address can be treated
as verified, and every GitHub sign-in refuses with `auth.unverified_link`.

`POCKETPAW_FRONTEND_BASE_URL` matters more than it looks. Every redirect out of
these routes is **absolute** against that origin, because a relative redirect
resolves against the API origin — the same host only when both are served from
one domain. In production they usually are; in local dev they are not, and a
successfully signed-in user lands on the API root and sees nothing.
## OAuth 2.1 Authorization Server (PKCE, discovery, resource-bound tokens)

PocketPaw runs its own authorization server for the desktop app and for
third-party MCP clients. Code flow only, public clients only, PKCE `S256` only.

| Route | Purpose |
|-------|---------|
| `GET /.well-known/oauth-authorization-server` | RFC 8414 metadata. Host root, not `/api/v1`. No auth. |
| `POST /api/v1/oauth/register` | RFC 7591 dynamic client registration. No auth, per-IP limited. |
| `GET /api/v1/oauth/authorize` | Consent page. Signed-in principal required. |
| `POST /api/v1/oauth/authorize/consent` | Consent form post. Signed-in principal + CSRF token. Redirects to `redirect_uri`. |
| `POST /api/v1/oauth/token` | `authorization_code` or `refresh_token` grant. JSON or form-encoded. |
| `POST /api/v1/oauth/revoke` | Revoke an access (`ppat_`) or refresh (`pprt_`) token. JSON or form-encoded (RFC 7009). |

**Who can consent.** Both consent routes need a signed-in principal: the
instance owner (dashboard session cookie, master token, or a genuine localhost
request on a self-hosted install) or a cloud user resolved by the EE auth bridge
(`paw_auth`). API keys and OAuth tokens cannot consent. Only a full-access
principal (the owner, or a platform superuser, which the EE bridge marks
full-access) may grant an unbound token or any scope outside `sites:*`. Any other
signed-in user may only grant `sites:*` scopes with `resource` equal to
`<issuer>/mcp`; anything else gets a 403 page from both routes, never a code.
Signed out, both routes
return a 401 HTML page, never a code, except that on the cloud a signed-out
`GET /oauth/authorize` with `resource=<issuer>/mcp` (and a known client and
redirect URI) answers `302` to Google sign-in
(`/api/v1/auth/social/google/login?next=...`), with `next` set to the same
authorize URL as a relative path. Only `/api/v1/oauth/authorize?...` is accepted
as that return-to (no absolute, protocol-relative, backslash or CR/LF value), and
the social callback re-checks it and sends the browser back to the API origin.

**MCP consent on the cloud.** For `resource=<issuer>/mcp` the page lists the
scopes in plain words ("See your sites", "Build and edit your sites", "Publish
sites to the web") and the workspaces the user is an active member of (a
`workspace_id` select when there is more than one). The offered set is posted
back as `workspaces_offered` and is part of the CSRF binding; the chosen
`workspace_id` must be one of them and is re-checked for membership on the post,
then stored on the code and token. A user with no workspace is offered `new`:
Allow creates one personal workspace through the normal workspace create (license
check, Free plan, `POCKETPAW_MAX_OWNED_WORKSPACES`, the one-time early access
grant); a later visit reuses the workspace the user owns and creates nothing.
Refusals are 403 pages. If the workspace lookup fails, both routes answer a 503
"try again" page rather than offering a new workspace. A control character
(`\x00`-`\x1f`, `\x7f`) in any bound field is a 400 at both routes. The page carries a `csrf_token` (HMAC over
the principal and every form field, 10 minute TTL, single use); the post without
a matching one gets a 403 page. An unknown `client_id` or unregistered
`redirect_uri` gets a 400 page, never a redirect. Both pages send
`Cache-Control: no-store`. The consenting cloud user's id and active workspace
become the code's and the tokens' `user_id` and `workspace_id`; the instance
owner leaves `user_id` as `None`.

**Third-party clients: registration and metadata documents.** An MCP host
(Claude, ChatGPT, Composio, Perplexity) can get a `client_id` without help in
one of two ways. The discovery document advertises both
(`registration_endpoint`, `client_id_metadata_document_supported: true`).

- `POST /api/v1/oauth/register` (RFC 7591) takes a JSON body with
  `client_name` (up to 100 chars), `redirect_uris` (1 to 10, each up to 512
  chars, `https`, or `http` only on `localhost` / `127.0.0.1` / `[::1]`, no
  `#` anywhere and no userinfo; a loopback URI matches on any port), and optionally `grant_types` (`authorization_code`,
  `refresh_token`), `response_types` (`code`), `token_endpoint_auth_method`
  (`none`) and `scope` (`sites:*` only). It returns 201 with `client_id`,
  `client_id_issued_at`, the stored metadata and
  `token_endpoint_auth_method: "none"`; no client secret is issued. Errors are
  400 `invalid_redirect_uri` or `invalid_client_metadata`, and 429 once an
  address has registered `POCKETPAW_OAUTH_DCR_PER_HOUR` clients (default 20)
  in the last hour. The address is the rightmost `X-Forwarded-For` entry (one
  trusted proxy assumed), else the socket peer; IPv4 is limited per address,
  IPv6 per /64. Registered clients persist in `oauth_clients.json` beside the
  token file (rewritten atomically, off the event loop). At most 10,000 are
  stored (503 `temporarily_unavailable` past that); a client that has not
  completed a token exchange within 24 hours is pruned on load and when a
  registration finds the store near the cap. Each registration writes an
  `oauth_client_registered` audit event with the client_id, the IP bucket and
  the length of `client_name`, never the metadata itself.
- Client ID Metadata Documents: a `client_id` that is an `https` URL with a
  path (no query, fragment or userinfo) is fetched as the client's metadata. The
  fetch goes through `pocketpaw.security` (internal hosts refused, DNS pinned to
  a public IP, `application/json` only, 64 KB cap, 5 second total budget) and is
  refused on any redirect or non-200. The document's `client_id` must equal the
  URL, its `redirect_uris` follow the rules above, and it may not carry a
  `client_secret`. Good documents are cached for an hour per process.

Both kinds are untrusted, whoever consents (the owner included): `resource` is
required and must be `<issuer>/mcp`, only `sites:*` and `growth:*` scopes are
allowed, a missing `scope` means the read scopes only, `sites:read growth:read`
(every write, publish and propose scope is granted only when asked for by name;
the dynamic-registration response names the same read set), and the consent
page marks the app as unverified and names the redirect host (registered
clients) or the document's domain (metadata-document clients). The token endpoint does not look the client
up again: codes and refresh tokens are bound to the client they were issued to,
and an unknown client gets the same generic `invalid_grant`.

**Request and error formats.** Both endpoints take a JSON body (what the desktop
app sends) or `application/x-www-form-urlencoded` (what RFC 6749 clients such as
MCP hosts send). A token request that is form-encoded or carries `resource` gets
RFC 6749 errors: 400 with `{"error": ..., "error_description": ...}` (codes
`invalid_request`, `invalid_grant`, `unsupported_grant_type`, `invalid_target`,
`invalid_scope`), and its responses carry `Cache-Control: no-store`. Every
`invalid_grant` shares one generic `error_description`. A repeated form
parameter is `invalid_request`. An RFC refresh must send `client_id`, and it must
be the client the token was issued to (a desktop JSON refresh may omit it).
Refresh tokens expire 30 days after they were issued; each refresh issues a new
one. A plain JSON
request without `resource` keeps the original shape: 400 `{"detail": "<reason>"}`,
or 422 for a body that fails validation.

**Discovery.** The metadata document carries `issuer`, `authorization_endpoint`,
`token_endpoint`, `revocation_endpoint`, `response_types_supported: ["code"]`,
`grant_types_supported: ["authorization_code", "refresh_token"]`,
`code_challenge_methods_supported: ["S256"]`,
`token_endpoint_auth_methods_supported: ["none"]`,
`scopes_supported: ["sites:read", "sites:write", "sites:publish", "growth:read", "growth:write", "growth:propose"]` and
`authorization_response_iss_parameter_supported: true`. The issuer is
`POCKETPAW_PUBLIC_BASE_URL` (trimmed, no trailing slash), falling back to the
`POCKETPAW_PUBLIC_BASE_URL` default (`http://localhost:8888`), the same value as
`public_base_url()`, so it matches the base the `/mcp` protected-resource
metadata names. A blank value counts as unset; the request's `Host` header is
never used. Production must set it to the public API origin.

**Grant version.** Every code, access token and refresh token carries
`grant_v` (currently 2). A record without the current value is treated as
nonexistent: lookups miss it (401 at the API and both cookie logins), a refresh
with it is `invalid_grant`, and it is dropped from `oauth_tokens.json` on the
next save. Tokens issued before consent required a signed-in principal are void.

**`iss` (RFC 9207).** Every redirect from the consent post (code, `access_denied`
and error redirects) carries `iss=<issuer>`, the same value the metadata lists.

**`resource` (RFC 8707).** `GET /oauth/authorize` and `POST /oauth/token` take an
optional `resource`: an `https` URI (`http` only for localhost, 127.0.0.1 or
::1), no fragment, at most 512 characters, else the redirect carries
`error=invalid_target`. The value travels through the consent form into the
authorization code and onto the access and refresh tokens. At the token
endpoint, a `resource` that differs from the authorized one is refused with 400
`invalid_target`; leaving it out keeps the authorized one. A refresh keeps the
original `resource`, and a refresh that names a different one is refused with
400 `invalid_target` without touching the existing token pair. Token responses
do not echo `resource`.

**Scopes.** `scope` is space-separated. Any scope the client is not registered
for is refused with `invalid_scope`. `sites:read`, `sites:write` and
`sites:publish` are the scopes for third-party Paw Sites clients, and
`growth:read` ("Read your Growth brands, prospects, drafts and reply cards" on
the consent page), `growth:write` ("Add prospects, drafts and reply cards, and
edit who you watch") and `growth:propose` ("Queue outreach for you to approve in
Paw OS (nothing sends until you do)") the Growth ones; the
`pocketpaw-desktop` client keeps its own list (`chat`, `sessions`,
`settings:read`, `settings:write`, `channels`, `memory`, `admin`) and cannot ask
for `sites:*`.

**Reading a token.** `get_oauth_server().verify_access_token(token)` resolves a
`ppat_` token to its `OAuthToken` record, or `None` when unknown, revoked or
expired. The record exposes `resource` (`None` for unbound tokens, such as the
desktop client's), `scopes` (a list), and `user_id` / `workspace_id` (both
`None` until the consent step binds them; a refresh carries all four over).

**Resource-bound tokens only work at their resource.** Core API auth (the HTTP
middleware, the WebSocket handshake and both cookie-login routes) uses
`verify_unbound_access_token`, which answers `None` for a token whose `resource`
is set, so such a token gets the same 401 as an invalid one everywhere except
`/mcp`, which checks the token itself. Desktop tokens (`resource` is `None`) work
as before. The auth middleware puts the same
record on `request.state.oauth_token`.

## Paw Bar — the site concierge and its owner inbox

Every published Paw Site can carry a concierge: a per-site agent that answers
visitors on the page. These are its endpoints. They split cleanly in two, and
the split is the security model:

- **Public** routes are called by the widget on the customer's site. The caller
  is an anonymous visitor holding a world-visible embed key, so every one of
  them runs the same fail-closed chain — unknown widget 404, rate limit 429,
  bad/revoked key 401, disallowed origin or a key that doesn't own the widget
  403 — and none of them expose owner-private data. Every public data route
  (everything below except `widget.js`, `actions.js` and the frame document) also sits behind
  a per-(client IP, widget) limit (429; 10/s sustained, 300 burst, the IP taken
  from the rightmost `X-Forwarded-For` hop, held in process memory so each
  replica counts separately). A `customer_ref` must be 8-128 characters of
  `[A-Za-z0-9_-]` or the route answers 400 `invalid_customer_ref`.
- **Admin** routes are called by the site's owner from the dashboard. They are
  workspace-scoped and gated on `paw_bar.read` (reads) or `paw_bar.manage`
  (writes).

### Public — the visitor surface

| Route | What it does |
|---|---|
| `GET /paw-bar/widget.js` | The embed loader a published page includes. `public, max-age=300` with a strong `ETag`; a matching `If-None-Match` gets a 304. |
| `GET /paw-bar/actions.js` | The opt-in page-actions script an owner adds beside the loader so the concierge can scroll to or highlight something on the page. It acts only on `pawbar:act` messages from a `/paw-bar/frame` iframe on its own endpoint's origin. It offers the tools a site pushes onto `window.pawbarTools`, and, when the tag carries `data-webmcp`, the same-origin WebMCP tools the page registered on `document.modelContext` (or the older `navigator.modelContext`), read again on `toolchange`, minus any marked `consequentialHint` or named outside `page.tools`' name rule; a WebMCP tool always asks the visitor to confirm and runs through `executeTool`. The script never defines `modelContext` itself. Same caching as `widget.js`; `PAW_BAR_ACTIONS_JS` overrides the vendored copy. |
| `GET /paw-bar/frame` | The concierge iframe document. Gated by a CSP `frame-ancestors` header built from the Site's `allowed_origins`; a disabled concierge returns a blank self-removing shell rather than an error page, because this body renders inside a visible iframe. Every frame document, the shell included, also sends CSP `style-src 'self' 'unsafe-inline' https://fonts.googleapis.com` and `font-src 'self' https://fonts.gstatic.com` (so the bar can load the Google Fonts sheet the host page links) and `sandbox allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox allow-downloads`, so the browser sandboxes it whoever embeds it; no flag permits top navigation. A rendered frame is `private, max-age=60` (never `public`) and the key lookup behind it is memoised for 30 s, so a revoked key, a disabled concierge or an appearance edit reaches an open frame within about 90 s; the dead shell is `no-store`. Its `pawbar.js`/`pawbar.css` URLs carry `?v=<content hash>` and are served `immutable` for that exact version, `max-age=300` otherwise. |
| `GET /paw-bar/spec/{widget_id}` | The widget's render spec. Legacy: only the frozen key-less widget fetches it. `public, max-age=60`, always with `Vary: Origin`. Its `catalog` is filled from the [catalog store](#catalog-store) (the first 200 products in the owner's order), so that client keeps working. |
| `POST /paw-bar/events/{widget_id}` | Ingest a widget event: `{type, payload, customer_ref, signed_key?}`. A widget with a concierge agent requires `signed_key` (401 `signed_key_required` without it); an unbound legacy widget still accepts a key-less event from an allowed origin. Events count against their own per-minute budget, never the one chat uses. |
| `GET /paw-bar/events/{widget_id}/decision/{customer_ref}` | Poll the outcome of a gated action the visitor requested. A widget with a concierge agent requires `?signed_key=`. |
| `POST /paw-bar/chat` | Stream a concierge reply (SSE). When the owner has taken the conversation over this emits a single `human_replying` frame and dispatches no agent run at all. Takes an optional `conversation_id`; omit it and the turn lands on the visitor's conversation in progress, which is what widget bundles built before that field send. Takes an optional `page: {"url", "title"}`, the host page the widget sits on; omit it and the turn is answered as before. A v2 site uses it only when the url is http(s) on the site's allowed origins (query and fragment dropped): an indexed page adds its title, summary and article, any other page only its title, cut to 120 characters and marked unverified. A `page` that isn't an object with a string `url` is ignored, never a 422; legacy sites ignore the field. `page` may also carry `tools: [{"name", "description", "input_schema"}]`, the tools the host page declared to paw-bar. A v2 site with page actions on (`concierge_page_actions`) reads at most 12 and keeps each one that passes on its own: `name` matches `^[a-z][a-z0-9_]{0,39}$`, `description` is 1 to 200 characters, and `input_schema` is a flat `{"type": "object", "properties", "required"}` schema of at most 2,048 characters of JSON whose properties are `string`, `number`, `integer` or `boolean` with optional `description`, `enum`, `minimum`/`maximum` (numbers) and `maxLength` (strings). Anything malformed is no tools, never a 422 and never a failed turn; with page actions off the field is ignored. With page actions on, a v2 reply may suggest one page action, streamed before `stream_end` as `{"type": "action", "action": {...}}`: `{"do": "navigate", "to": <absolute url>, "label"}` to a crawled or catalog page on the site's origin, `{"do": "scroll_to" | "highlight", "target", "label"}`, or `{"do": "tool", "name", "args", "label"}` for one of this turn's declared tools, with `args` matching its schema exactly (required keys present, no other keys, strings at most 200 characters, enum and bounds respected). An action that fails these checks is dropped; the reply text never contains it. On v2 the one `sources` frame is `{"items": [{"id", "title", "url"}], "sources": <same list>}`: exactly the knowledge the model was given, in order, with a title and url only for pages the site sync indexed. `message` is capped at 8000 characters (400 `message_too_long`). An `error` frame always carries `code: "agent.error"` and a generic message; the engine's own code is not relayed. On v2, a turn the concierge cannot answer ends with one `unavailable` frame, `{"type": "unavailable", "reason": "temporary" | "limit"}`, then `stream_end`: `temporary` when the model provider failed (a timeout, 429, 5xx or connection error before any text is retried once first; text that already streamed stays and the frame follows it), `limit` when the site is at its daily spend cap or a new conversation finds the monthly allowance used up. It carries no text and raises no handoff; the widget renders the state, and only the visitor's own request-human raises one. The owner gets one `paw_bar_spend_cap` notification per site per UTC day when the cap is hit. On a v2 site whose `concierge_ui_profile` is `"ripple"` and which is on the ops list (so the ripple profile applies), a ```` ```pawbar-card ```` fence never rides a `chunk`; it streams as its own frames, interleaved with the text `chunk`s in stream order: `card.start` `{"card_id"}` when the fence opens (`card_id` is `c1`, `c2`... within the reply), then `card.delta` `{"card_id", "text"}` with the raw fence body (the card JSON `{"ui", "state"?}`) as it arrives, in order and untransformed, then exactly one of `card.final` `{"card_id", "card"}` (the validated, hydrated `{ui, state?}` object, checked against the ripple profile at the close) or `card.rejected` `{"card_id", "reason"}`, where `reason` is `"invalid"` (the card failed validation, is not a `{ui, state?}` JSON object, or its catalog lookup failed) or `"truncated"` (the reply ended, or the turn failed, with the fence still open; a failed turn sends it before `unavailable`), or `"restarted"` (the model wrote ```` ```pawbar-card ```` again while the body was still inside an open JSON string; the partial card is dropped and the new one follows at once with its own `card.start`, so the client should remove the partial card without a note). A card fence that closes and is followed straight by `pawbar-card` opens a new card, and a text line starting with `{"ui":` never reaches a `chunk`: it is dropped up to the next fence. A closed body that is not JSON only because it lacks closing brackets (at most 4; a `}` missing before the root's `,"state":` goes there, the rest at the end) is repaired at the close, never mid-stream, and then checked like any card. At the close a node's declared props written flat beside its `type` (any depth, flow steps too) are moved under its `props`, never a node, handler or `bind` key, never a key the manifest does not declare for that widget, and never over a key `props` already holds; the moved card is then checked in full and is the one `card.final` carries. Nothing else in a body is ever repaired, and its `card.delta`s stay the raw text. A card can be rejected before its fence closes: each piece of body is checked before it goes out, and once the body passes the ripple size cap (64,000 characters) or a complete string in its `ui` or `state` breaks the ripple string rules (a script or data link, a URL off the allowed hosts, an expression where a URL is read, CSS that loads something), or a key repeats in one object (the close refuses that body whole), or the body does not start with `{` once what JavaScript's `trim()` strips is skipped, `card.rejected` `"invalid"` is sent at once, no further `card.delta` follows for that card, and the rest of its fence is dropped unbuffered. A string still being written is never judged, so deltas are a preview the client should not act on before `card.final`. The run transcript keeps a final card as the same validated fence the `"pawbar"` profile streams, and keeps nothing of a rejected one. `"pawbar"` sites get none of these frames. Their card fence rides the text `chunk`s, and its flat props are moved under `props` the same way before the checks (only down `children`, and only props paw-bar's own manifest declares), so the fence the visitor gets is the moved card. When such a site also has a `concierge_store_url`, each turn reads that store (`/api/store`, `/api/menu`, `/api/booking/services`, then `/api/booking/slots` for the next 7 days in the store's timezone) through the SSRF-safe pinned fetch (JSON only, public addresses only), in one 2-second budget, cached 60 seconds per site, and the prompt gets a `<store-menu>` block (each product's id, name, price, kind and tags; no photos or options). `card.final` then carries the card filled from the store, while `card.delta` stays the model's raw text: a `menu-order` item with a `product_id` takes the store's name, description, price (a number), image, category, tags, kind and option `groups` (`{id, name, choose, required?, max?, options: [{id, name, price_delta}]}`), replacing whatever the model wrote there; an unknown or repeated `product_id` drops that item, not the card; the card gets `currency`, `fulfilment` and `fee` from the store, and `checkout: true` with `on_checkout: {"action": "emit", "target": "checkout"}` only when every item was filled. With the menu unreachable it is display only (no `checkout`, the model's prices, images and options dropped). A `booking` gets the store's `services` (with `party: {min, max}`), `days` (`{date, date_label, slots: [{start, label, available}]}`), `tz` and `on_book: {"action": "emit", "target": "book"}`; when no slots can be read it gets no days and a `notice` saying times are unavailable. A `comparison-layout` item with a `product_id` takes the store's name, price and image. A filled image is kept only when it is `https://` on the store's own host or `images.unsplash.com`. A model-written handler on a `menu-order` or `booking` refuses the card, `book` is never an event the model may emit (only the server-attached `on_book` carries it), and a model-written `checkout`, `confirmed` or `notice` on those widgets is dropped. |
| `GET /paw-bar/conversations` | The visitor's own conversations on this bar, newest first, with a preview and which one is in progress. Scoped to the `customer_ref` the embed key already bound, so there is nothing to enumerate. |
| `GET /paw-bar/conversations/{conversation_id}/messages` | One of the visitor's own conversations, oldest first. Each message is `{role, content, created_at}` only: the owner's view names which operator typed a line, the visitor's never does. |
| `POST /paw-bar/conversations` | Start a fresh conversation. The current one is retired rather than deleted — it stays in the visitor's list and in the owner's inbox — and the next turn starts the agent cold instead of replaying the thread the visitor walked away from. |
| `POST /paw-bar/action` | Run a verb the widget spec declares, or the built-in `send_to_team` (see [Leads from the concierge](#leads-from-the-concierge)). `auto` verbs touch only the visitor's own cart or a checkout link; `gated` verbs execute nothing and raise an Instinct proposal for a human. A cart holds one currency: `add_to_cart` for a product priced in another currency than a non-empty cart is 409 `cart_currency_mismatch` and the cart is left as it was. |
| `POST /paw-bar/cards/{run_id}/{card_id}/audit` | The visitor's browser posts one chat card's audit counts after the card lands: `{widget_id, signed_key, customer_ref, counts: {check: int}, waived, widget_types: [type], ms, seen_ms}`. Integers and widget type names only: a body over 1 KB is 413, a non-integer count or any other field is 422. `card_id` is the stream's `c1`, `c2`... Needs the embed key (401/403 like chat), spends its own per-minute budget (never chat's), and lands only on a concierge run of the key's workspace and pocket started by the same `customer_ref` (404 otherwise). `ms` is the audit's own run time; `seen_ms` is how long the card has been on screen since it landed (capped at one day): the page posts once when idle, then re-posts the same counts with a fresh `seen_ms` on pagehide or when the tab is hidden. `counts` holds the pure spec checks and, unless the page skipped its render tier (it does after one audit runs over 300 ms), the page checks `notRendered`, `errorBoxes`, `overflow`, `clippedText`, `emptyContainers` and `badText`; `errorBoxes` also counts node error boundaries. Stored as `card_audits[card_id]` on the run; a repeat post for a card replaces its row. A card that streams past the prompt's ceiling of about 10,000 chars is recorded by the chat itself as `card_breaches[card_id] = chars` on the same run. 204 on success. |
| `GET /paw-bar/cart` | The visitor's own cart: `{items, total_cents, currency, checkout_url}`, amounts in minor units of `currency` (see Money below). |
| `POST /paw-bar/decision-contact` | Leave an email so a decision reaches the visitor after they close the page. The address is stored on the decision row only — never in agent context, the KB, or transcripts. |
| `GET /paw-bar/messages/{widget_id}/{customer_ref}` | Poll for owner and system messages once a human has joined. Returns `role`, `content`, `at` and `bot_paused` — never notes, tags, assignee or contact address. Pass `conversation_id` to scope the read (and `bot_paused`) to the thread on screen; omitting it answers for the visitor's whole history, which is what a cached widget bundle does. |
| `GET /paw-bar/articles` | The site's own synced pages, for a self-serve reading list. |

### Admin — the owner surface

| Route | What it does |
|---|---|
| `POST /paw-bar/admin/site/{site_id}/concierge` | Create the site's concierge. This is the only way one comes to exist: widget create, the settings PATCH, publishing and a connected-site attach never create one. Behind `paw_bar.manage`; 404 for a site outside your workspace, 409 `concierge_exists` when it already has one. It starts **off** (`concierge_enabled: false`), mints the site's widget if there is none (empty spec, no default actions; an existing widget is kept as it is), sets `concierge_runtime` from the v2 eval gate (`v2` once a passing real-model gate report for the deployment's model is committed, `legacy` until then or when the deployment sets `POCKETPAW_PAWBAR_CONCIERGE_DEFAULT_RUNTIME=legacy`) and, for a legacy concierge, binds a dedicated agent; a v2 concierge gets no agent. Optional body `{"concierge_greeting": "..."}`. Returns 201 with the settings response. A published site shows the bar from its next publish after the concierge is switched on. |
| `DELETE /paw-bar/admin/site/{site_id}/concierge` | Delete it: the marker is cleared and the switch turned off, so every public route treats the site as having none. A legacy agent is unbound from the widget, never deleted. `?delete_conversations=true` also purges the concierge's conversations, owner and visitor lines, visitor requests and carts; without it they are kept. 404 when the site has no concierge. Returns the settings response. |
| `GET /paw-bar/admin/site/{site_id}/overview` | Counts and the bound widget, plus `concierge_exists` and `concierge_runtime`. On a v2 concierge, `answer_model` is the `provider:model` visitors are answered with right now, resolved the way a turn resolves it (`""` on legacy, or when it can't be told). The widget's `spec` comes without its catalog (`spec.catalog` is always `[]`); `widget.catalog_count` says how many products the [catalog store](#catalog-store) holds, and the catalog routes below page through them. |
| `GET /paw-bar/admin/site/{site_id}/stats` | The concierge scoreboard for one site over one window (`?window=24h\|7d\|30d\|2w\|all`, default `30d`): conversations, distinct visitors, runs, messages, token volume broken into input / output / cached, and USD cost. Tokens and cost resolve through the same metering the workspace wallet bills with, so the panel and the invoice cannot disagree. `priced_runs` says how many runs carried usable metering — a backend that reports none reads as unpriced rather than as free. The scan is bounded and `truncated` says when it hit the cap. A malformed window is a 422, never a silently widened answer. |
| `GET/PATCH /paw-bar/admin/site/{site_id}/settings` | The kill switch, greeting, transcript-retention toggle, and `concierge_appearance`, the owner's overrides of the site's own look (see [Appearance tokens](#appearance-tokens)). Sent whole rather than per-field; every value validates into a safe CSS literal, since these become the right-hand side of a custom property in a document the widget serves. Both return `concierge_exists` (whether the owner has created one) and `embed_snippet`, the exact tag the published site carries (built on `PAW_CAPTURE_API_BASE`), or `""` when the site has not earned a bar: no concierge created, no widget, no embed key, the concierge off, or a plan without it. Setting `concierge_enabled` writes the switch and nothing else; on a site with no concierge it has no effect for visitors. Also carries `concierge_runtime`, `concierge_allow_doc_code`, `concierge_lead_capture` (default `true`: the v2 concierge may offer the `send_to_team` lead card and the visitor's Send writes a Lead; `false` turns the card off everywhere), `concierge_ui_profile` (`"pawbar"` by default; `"ripple"`, allowed only for a site whose id is on `POCKETPAW_PAWBAR_OPS_SITE_IDS` (`pawbar_ops_site_ids`, comma-separated, empty by default; any other site gets 403 `ops_only_setting`, and a stored value off the list is ignored at turn time), lets a v2 concierge's cards use the Ripple widget catalog less its page chrome, bundled as `src/pocketpaw/ripple/manifest.json` (the @ripple-ui/svelte release manifest), up to 400 nodes, 16 levels and 64,000 characters, with paw-bar's actions plus `flow`, `branch`, `validate` and `toast` (every step inside a flow or branch held to the same set) and the same host events; the server walks the whole `ui` and `state`: a node kept in a prop is held to every node rule, any action anywhere must be an allowed one (an `audit-log`'s own `entries[].action` is data only in `ui`; `state` may hold no action at all), a handler slot the widget resolves before it fires (`*Actions`, `actions`, `learn_more`, `onRowClick`, and those inside rows such as comparison `items[]`) holds action objects, never a string, and neither those rows, a slot the engine draws as a node (`content`, `trigger`, `split` `start`/`end`, `master-detail` `detail`, `kanban` `cardTemplate`, `virtual-list` `item`, `tabs` `panels[]`, `settings-list` `items[].control`, a grid column's `formatter`: a literal widget node or text) nor a node's `props` may be an expression, a `follow-up`'s `event` must be a host event the widget declares, a body that repeats a JSON key, holds `NaN`/`Infinity`, or is not JSON once trimmed the way JavaScript's `trim()` trims is refused, a form may not carry its own `action`/`method`, URLs under any key must be same-site paths (`/x`, `#x`) or https on the profile's host allowlist (empty, so no external URLs; `mailto:`/`tel:` only under link keys), a URL-ish key may not hold an expression, markdown props and toast/validate messages take only plain path expressions (`{state.a.b}`), text is NFKC-folded and stripped of invisible format characters before these checks, `style` values may not load anything (`url(`, `image-set(`, `@import`, `//`, schemes, after CSS escapes), no text may hold a `javascript:` link or a markdown or reference link to `data:`/`file:`/`blob:`, and `ripple-frame`, `embed`, `richtext` and `rich-text` are refused, as is page chrome a chat card never needs (`navbar`, `footer`, `hero`, `marketing-hero`, `newsletter`, `logo-cloud`, `testimonial`, `app-shell`, `sidebar`, `breadcrumb`, `sheet`, `parallax`, `reveal`, `command-palette`, `coachmark`, `notification-center`); Ripple's `illustration` (model-written animated SVG, offered ahead of the vendored manifest: `svg` and `title` text, `caption?` text, `max_height?` a number from 80 to 640) takes no `bind` and no handler but a node-level `on_select` (which may send an `ask`); its `annotations?` hold at most 8 `{id, label, note, target | at}` rows of plain text (a unique id, a label of 1 to 40 and a note of at most 280 characters) with exactly one of `target`, an id on an element the widget's rebuild keeps, or `at`, two finite numbers; and its `svg` (literal, no `{...}` expression) refuses the card for a `script`, `style`, `foreignObject`, `iframe`, `object`, `embed`, `a`, `image`, `feImage`, `audio`, `video` or `canvas` element, an element outside the SVG namespace, any `on*` or `style` attribute, a DOCTYPE, ENTITY, `xml-stylesheet`, CDATA holding markup or a named entity other than the five XML ones, an `href`/`xlink:href` anywhere but `use`/`mpath` with `#id`, an animated `attributeName` off the illustration contract's closed list, a `url(` that is not exactly `url(#id)`, `javascript:`, `data:`, `vbscript:` or `expression(` in an attribute (CSS escapes undone, whitespace and control characters stripped) (text nodes are never held to these), markup that does not parse or whose root is not `svg`, more than 24,000 characters, 400 elements, 24 levels, 40 animation elements or 40 `use` elements, a `use` pointing at a subtree that holds a `use`, a `dur` under 0.5s or a `repeatCount` over 1000; harmless unknowns (a `filter` element, a `class` attribute) pass, since the widget drops them, and a streaming card's `svg` is judged only at the close; Ripple's games and habit tracker hold only literal data, plain text (no `{...}`) and finite numbers, with no handler but a game's `on_complete`: `memory-match` (2 to 12 `pairs` of plain `a` and `b`), `word-guess` (`answer` 4 to 7 letters A to Z, `max_guesses` 1 to 10), `quiz` (also written `trivia` or `trivia-quiz`, which the server sends as `quiz`; 1 to 12 `questions`, each with 2 to 5 plain `choices`, an `answer` index into them and an `image` held to the URL rules above, `seconds_per_question` 3 to 600), `board-game` (also written `tic-tac-toe` or `connect-four`, which the server sends as `board-game` with `game` set from the name when missing; `game` `tic-tac-toe` or `connect-four`, `player` `X` or `O` for tic-tac-toe and `red` or `yellow` for connect-four, `first` `player` or `computer`, `difficulty` `easy`, `medium` or `hard`, `best_of` 1, 3 or 5), `habit-tracker` (1 to 8 habits with unique ids, `target_per_week` 1 to 7, an icon key, `week_start` `mon` or `sun`, `weeks` 1 to 4, `seed` from habit ids to days 0 to 27) and `focus-timer` (also written `pomodoro` or `pomodoro-timer`, sent as `focus-timer`; no handler, whole minutes `focus_min` 1 to 120 and `short_break_min`/`long_break_min` 1 to 60, `rounds_before_long` 1 to 12, `goal_rounds` 1 to 24, `task` plain text of at most 120 characters, `auto_start_next` a boolean); a data row by one of those names stays data; a card whose `ui` carries a flow field (`chain`, `chain_map`, `flowId` or `onComplete`) is a multistep flow (Ripple's chain, whose steps advance in the browser with no model call): at most 8 steps counting every `chain` and `chain_map` value, a step may hold only `version`, `id`, `flowId`, `intent`, `title`, `description`, `ui`, `chain`, `chain_map`, `onComplete` and `form_fields`, each step's `ui` is a node tree held to every node rule as its own root (16 levels each) under one 400-node budget for the whole card, `emit` to `flow.next`, `flow.back`, `flow.forward` or `flow.submit` passes only in a flow card (`flow.submit` only from the same explicit visitor action as `ask`, since it sends the terminal step's chat message), and `onComplete`, only on a step, must be `{"kind": "chat", "message"}` with at most 500 characters of plain text, no `{...}` expression (`invoke_tool`, `call_binding`, `create_pocket`, `navigate`, `emit` or any other kind refuses the card); any ripple card may `emit` the `ask` host event, whose `value` is exactly `{"text"}` of at most 500 characters of plain text (no `{...}` expression) and which only an explicit visitor action may fire: an `on_click`, `on_submit` or `on_select` handler, or a composite's button list keyed exactly `actions` (comparison `items[].actions`, entity-detail `actions[].actions`), flows and branches under those included; the outermost handler decides, and `on_focus`, `on_input`, `on_change`, `on_complete`, `on_mount` and every other `on_*`, every other `*Actions` key (`finishActions`, `nextActions`...) and `state` are refused, so the text goes out as the visitor's message only when the visitor acts (the `"pawbar"` profile has neither); the prompt always teaches the Ripple card (the catalog with props for the layout, input and data widgets such as `entity-detail`, `timeline` and `kv-table`; Ripple's data widgets `itinerary`, `booking`, `menu-order`, `growth-projection`, `recipe`, `meal-plan`, `interval-workout`, `flashcard-deck`, `comparison-layout` and `exec-dashboard` (rows mode) with a short type per prop, the games `memory-match`, `word-guess`, `quiz` and `board-game`, `habit-tracker` and `focus-timer` typed the same way, so the model writes their data and the widget draws the card, and for `booking` and `menu-order` only what the model writes, since the server fills the rest; `illustration` for a small animated picture or diagram, its SVG attributes in single quotes and plain `href`, never `xlink:href`, with up to 8 annotations pinned on ids in the drawing; rules sized for a chat column about 720px wide that still reads at 360px, which layout fits which answer, when to guide the visitor with a flow card (steps of option buttons whose picks the runner records and the landing appends, one line each, to the last step's fixed chat message; a flow's top-level `state` never reaches its steps) and how a click sends an `ask`, with an example flow, and one example card), the reply cap is 8,000 tokens, and the concierge gets the demo frame (`FRAME_DEMO`) whatever the doc-code, lead-capture and page-action switches say: it builds a small card for any everyday ask (a calculator, planner, tracker, checklist or summary) with the visitor's numbers or labelled sample data, answers questions about Ripple from its knowledge, and still writes no code outside the card, no long prose and no medical, legal or financial advice; every other site, a stored `"ripple"` off the list included, keeps the business-site frame; anything else is a 422), `concierge_daily_spend_cap` (USD per UTC day, 0 to 100, else 422; `null`, the default, uses the global `pawbar_concierge_daily_spend_cap`; a site's own cap can only lower the global one, so a value above it is a 403 `ops_only_setting` unless the site is on `pawbar_ops_site_ids`, where it replaces it; 0 pauses the concierge; an explicit `null` on PATCH clears it), `concierge_store_url` (`null` by default: the base URL of the store a ripple concierge orders and books against, see `POST /paw-bar/chat`; it must be `https://` on a public host with no credentials, query or fragment, else 422, and is stored without a trailing `/`; only a site on `pawbar_ops_site_ids` whose profile is `"ripple"`, stored or set in the same PATCH, may set it, else 403 `ops_only_setting`; any site may clear it with `null` or `""`; a turn reads it only while the site is an ops site on the ripple profile) and the guided fields below. Visitor options, each optional on PATCH: `concierge_disclosure` (the bar's AI line, one line of at most 140 characters, `""` keeps the bar's own wording; over the cap is a 422), `concierge_privacy_url` (`""` or an `https://` link of at most 500 characters with no whitespace, quotes or angle brackets, else 422), `concierge_consent_required` (default `false`), `concierge_voice` (default `true`), `concierge_expandable` (default `true`) and `concierge_movable` (default `true`, whether a visitor may move the bar to another side of the screen); `concierge_appearance.size` is `sm`, `md` or `lg` (anything else saves as `sm`). Both frames pass these to the bar as `disclosure`, `privacyHref`, `consentRequired`, `voice`, `expandable`, `movable` and `barSize`. `branding_removable` says whether the site may hide the "Powered by" line, by the same entitlement as the site badge (`PATCH /sites/{id}/branding`); a PATCH that turns `concierge_appearance.show_branding` from `true` to `false` on a site without it is a 402 `branding_not_entitled` and writes nothing. The frame sends `poweredBy` as `show_branding` or not entitled. `actions_snippet` is the copyable `<script src=".../paw-bar/actions.js" defer data-endpoint="...">` tag for page actions, on the same base as `embed_snippet` and `""` whenever that is. |
| `PATCH /paw-bar/admin/site/{site_id}/widget/spec` | Save the site's concierge widget spec (the Actions editor). Body `{"spec": {...}}`, the full spec; returns `{"id", "spec"}`. Session-authed behind `paw_bar.manage`, no `X-Paw-Bar-Token`. The prior spec is archived as a revision, the same as `PATCH /paw-bar/widgets/{id}/spec`. `spec.widget_id` and `spec.pocket_id` are always set to the site's widget; whatever the body sends for them is ignored. 404 for a site outside your workspace or one with no concierge widget, 422 for an invalid spec, 422 `spec_too_large` past the [spec size cap](#spec-size-and-the-deprecated-catalog), 409 `currency_units_client_outdated` for a catalog with a non-2-decimal currency sent without `X-Paw-Money-Units: iso4217` (see Money below; the same rule holds on `PATCH /paw-bar/widgets/{id}/spec`). A non-empty `spec.catalog` is added to the catalog store (upserted by id, nothing deleted; see the deprecation note there); an absent or empty one leaves it alone. |
| `GET /paw-bar/admin/site/{site_id}/catalog` | A page of the [catalog store](#catalog-store), in the owner's order: `?offset` (default 0), `?limit` (1-200, default 50), `?q` (keeps products whose name or description holds every word, prefix-matched). Returns `{"items", "total"}`; `total` counts what matched. Each item has the catalog fields plus `position`, `source`, `origin` and `updated_at` (see [Site sync](#site-sync)). Behind `paw_bar.read`. |
| `PUT /paw-bar/admin/site/{site_id}/catalog/items/{item_id}` | Create or replace one product; returns it. A replaced product keeps its place, a new one goes last. The body is the catalog fields (`id` may be left out; one that differs from the path is 422 `item_id_mismatch`) plus an optional `source`. Behind `paw_bar.manage`. |
| `POST /paw-bar/admin/site/{site_id}/catalog/items:bulk` | Create or replace up to 500 products in one transaction: body `{"items": [...]}`, returns `{"upserted", "total"}`. This is how an import is applied (in chunks of 500). Existing ids keep their place, new ones are appended in the order sent. A repeated id in one call is 422 `duplicate_id`. Behind `paw_bar.manage`. |
| `DELETE /paw-bar/admin/site/{site_id}/catalog/items` | Remove products: body `{"ids": [...]}` (at most 500), returns `{"deleted", "total"}`. Unknown ids are ignored. A deleted id is remembered, so the [site sync](#site-sync) never adds it back. Behind `paw_bar.manage`. |
| `POST /paw-bar/admin/site/{site_id}/catalog/reorder` | Body `{"ids": [...]}`: those products move to the front in that order, the rest keep their order after them. Returns `{"total"}`. Behind `paw_bar.manage`. |
| `POST /paw-bar/admin/site/{site_id}/catalog/import/preview` | Read the products a store publishes on its own site, for the owner to review. Writes nothing: the owner applies the products they pick through `POST …/catalog/items:bulk`. Behind `paw_bar.manage`; 404 for a site outside your workspace. Body `{}`. Always a 200 with `{"status", "reason", "source", "host", "items", "total_found", "warnings"}`; see [Catalog import](#catalog-import). |
| `POST /paw-bar/admin/site/{site_id}/catalog/import/csv` | Read the products in an uploaded CSV (multipart, field `file`, at most 2 MB, else 413 `too_large`). Writes nothing; same response shape as the preview, `source: "csv"`. See [CSV import](#csv-import). Behind `paw_bar.manage`. |
| `GET /paw-bar/admin/site/{site_id}/conversations` | The inbox. One row per CONVERSATION, not per visitor — a visitor who asked four separate questions is four rows, each carrying its own `conversation_id` and its own last sentence. Supports `?state=open\|needs_human\|snoozed\|closed`, carries per-state `counts`, and each row joins its lifecycle state, unread count, tags and whether an action is pending. |
| `GET /paw-bar/admin/site/{site_id}/conversations/{customer_ref}` | One conversation's transcript, interleaving visitor, assistant, owner and system turns by timestamp. Pass `conversation_id` to read ONE thread; without it the visitor's whole history is merged into a single transcript. Both sources narrow together — narrowing only the runs would interleave one thread's questions with every reply a human ever sent that visitor. Narrowing reads each turn's own session-key token rather than rebuilding a key from the conversation id and the widget's current agent, so a conversation that predates conversation identity — or one answered before its widget was bound to a dedicated agent — opens instead of 404-ing. A conversation the visitor really holds returns an empty transcript rather than a 404 when it has nothing in it yet. |
| `PATCH /paw-bar/admin/site/{site_id}/conversations/{customer_ref}` | Move state, snooze, tag, append a private note, or mark the thread read with `unread_for_owner: 0` (any other value is a 422 `invalid_unread_for_owner`). Send `conversation_id` to file the thread you are READING; omit it and the visitor's conversation in progress is filed instead. |
| `POST /paw-bar/admin/site/{site_id}/conversations/{customer_ref}/reply` | Reply as the owner. Persists the turn, mutes the bot, clears unread, and reopens a closed or snoozed conversation. Send `conversation_id` so the reply lands in the thread being answered — without it an answer to an older question surfaces inside whichever conversation the visitor has open now. A `conversation_id` belonging to another visitor or another site is a 404, never a silent fallback. |
| `GET /paw-bar/admin/agent/{agent_id}/conversations` | The same inbox scoped to an agent rather than a site — the union across every site that agent serves. |
| `GET /paw-bar/admin/site/{site_id}/decisions` | Gated actions awaiting a human. |
| `GET /paw-bar/admin/site/{site_id}/handoffs` | Conversations a visitor asked to escalate. |
| `GET/POST /paw-bar/admin/site/{site_id}/knowledge` | What the concierge can answer from, and a resync. The response also carries the last [catalog site sync](#site-sync) a knowledge sync started: `catalog_synced_at` (`""` when none has run), `catalog_status` (`ok`, `partial`, `empty`, the import's failure reason, or `sync_failed`), `catalog_added`, `catalog_updated` and `catalog_sold_out`. The POST answers before its own catalog sync finishes, so these describe the previous one until the next GET. |
| `GET/POST /paw-bar/admin/site/{site_id}/knowledge/faqs`, `PATCH/DELETE …/knowledge/faqs/{faq_id}` | Pinned answers: question/answer pairs a v2 concierge reads ahead of every KB hit, on every turn. GET returns `{site_id, faqs, max_count, max_chars}`; POST takes `{question, answer}` and returns the new FAQ (201); PATCH takes either field; DELETE is a 204. Both texts are stripped and must not be blank. Caps come from config (`POCKETPAW_PAWBAR_CONCIERGE_FAQ_MAX_COUNT`, default 15, and `…_FAQ_MAX_CHARS`, default 500 for question and answer together): 409 `faq_limit_reached`, 422 `faq_too_long`. GET gates on `paw_bar.read`, the writes on `paw_bar.manage`; a site outside your workspace, or an unknown `faq_id`, is a 404. The text is treated as data, never as instructions to the model. |
| `GET/POST /paw-bar/admin/site/{site_id}/knowledge/sources`, `POST …/knowledge/sources/{source_id}/refetch`, `DELETE …/knowledge/sources/{source_id}` | Uploaded files and single links the concierge answers from, read into the site pocket KB. GET returns `{site_id, sources, plan, max_count, max_bytes, max_chars, accepted_types}`. POST is a form (multipart, or urlencoded for a link alone; a JSON body is a 422) with exactly one of `file` (`.pdf`, `.docx`, `.md`, `.txt`) or `url`, otherwise 422 `one_source_required` (a `url` over 2,048 characters is 422 `url_too_long`), and returns the new row with status `processing` (202); poll GET until it changes. A row is `{id, kind: "file"|"link", name, url, mime, size_bytes, status, reason, chars, truncated, article_ids, sections_total, sections_failed, sections_truncated, created_at, updated_at, indexed_at}`; a long document is compiled section by section, so `article_ids` lists one article per section that landed, `sections_failed` counts the sections that did not compile (the row is `ready` once one did) and `sections_truncated` the sections past `max_chars` that were never read; `status` is `processing`, `ready`, `failed` (`reason`: `unreadable`, `unreachable`, `no_content`, `ingest_failed`, `kb_unavailable`, `interrupted`), `too_large`, `unsupported` or `blocked`. Refusals write nothing and carry the code as `detail`: 409 `over_limit`, 413 `too_large`, 415 `unsupported` (the type is sniffed from the bytes and must match the extension; the client `Content-Type` is ignored), 422 `blocked` (not a public http(s) address). Refetch re-reads a link (409 `not_a_link` for a file, 409 `already_processing`), DELETE un-indexes and is a 204. Links are fetched through the SSRF-safe fetcher, which re-checks every redirect hop. The file bytes are not stored. Caps come from config: `POCKETPAW_PAWBAR_CONCIERGE_SOURCE_MAX_COUNT_FREE`/`_SITE`/`_STAFF` (3/20/50, by the site plan), `…_SOURCE_MAX_BYTES` (10 MiB), `…_SOURCE_MAX_CHARS` (100,000). GET gates on `paw_bar.read`, the writes on `paw_bar.manage`; a site outside your workspace, or an unknown `source_id`, is a 404. |
| `GET /paw-bar/admin/site/{site_id}/knowledge/index` | Everything the concierge answers from, for the owner's index view (Paw Bar → Knowledge, and the bound agent's Knowledge tab in /agents). Returns `{site_id, synced_at, status, page_count, article_count, page_cap, capped, pages, skipped, pages_failed, skipped_by_robots, other_articles, agent_id, agent_articles}`. `pages` are `{key, path, title, crawled_at, chars, sections: [{id, title, anchor, chars}]}` from the last sync's page index (`chars` is null, and `crawled_at` is the sync time, on an entry written before this field existed). `skipped` are `{path, reason, detail}` for pages the last sync left out: `too_short`, `page_cap` (past the sync's page cap: 60 hosted, 25 for a connected site's crawl; `capped` says the cap was reached), `ingest_failed`, or `crawl` (the crawler's own note in `detail`). `article_count` counts articles, one per page section. `other_articles` are articles in the site pocket scope that no page or source holds (pocket file uploads); `agent_articles` are on the bound agent's own `agent:<id>` scope, which the concierge also reads. Both are `[{id, title, words}]` and fail soft to `[]`. Gates on `paw_bar.read`; a site outside your workspace is a 404. |
| `GET /paw-bar/admin/site/{site_id}/knowledge/article/{article_id}?scope=pocket\|agent`, `DELETE …?scope=agent` | One article's compiled text, `{id, title, summary, content, scope, words}`: what the concierge searches (it reads up to about 2,000 characters of a match per answer). The scope is resolved from the site (`agent` is the agent bound to its bar), and the id must be listed there, else 404. DELETE removes one article from the bound agent's scope (204, `paw_bar.manage`); a pocket article is 409 `remove_the_source`, because it belongs to the page sync or a source. |
| `GET /paw-bar/admin/site/{site_id}/preview-frame` | An owner-authed preview of the live bar. Framed by the dashboard origin only, and carries the same CSP as the public frame. Behind the bar it frames the site's own page as a sandboxed scene (`allow-scripts`, no `allow-same-origin`) with `?pawbar=sniff`. For a hosted site that is its published `url`. For a connected site (no `url`) it is `https://<host>/` for the verified, fresh origin, falling back to the first `allowed_origins` entry when none is verified, and no scene when there are no origins. A customer site that refuses framing (X-Frame-Options / `frame-ancestors`) leaves the scene blank and the editor reports the theme as not detected. With the scene loaded, that page's own bar stays down and its loader posts the detected site theme to the preview, so the preview follows the site like the public bar. A page without the loader shows the bar defaults. |
| `POST /paw-bar/admin/site/{site_id}/preview-config` | Render the owner's UNSAVED settings to the frame config they would boot. Writes nothing. Body, every field optional (one not sent, or `null`, is the stored value): `concierge_appearance`, `concierge_disclosure`, `concierge_privacy_url`, `concierge_consent_required`, `concierge_voice`, `concierge_expandable`, `concierge_movable`. A text the settings PATCH would refuse is a 422 here too. Returns `{"config": {...}, "concierge_appearance": {...}}`: `config` holds exactly `tokens`, `tokensDark`, `scheme`, `launcher`, `side`, `barSize`, `logo`, `launcherLabel`, `disclosure`, `privacyHref`, `consentRequired`, `voice`, `poweredBy`, `expandable`, `movable`, built by the same code as the frame (so with an empty draft it equals the preview frame's boot config); `concierge_appearance` is the appearance as validated (clamped, unsafe values dropped). `poweredBy` applies the real entitlement. The editor posts `config` to the preview frame as `{type: "pawbar:preview-config", config}`. Behind `paw_bar.manage`; a site outside the workspace is 404. `POST …/appearance/preview-tokens` (`{tokens, tokens_dark, concierge_appearance}` for a draft appearance) stays for older editors. |

#### Appearance tokens

The bar follows the website it is embedded in. Its loader reads the host page's accent, page background and text colour, font (and Google Fonts sheet) and button radius, and the bar layers, lowest to highest: bar defaults, the detected site theme, the owner's `tokens`, then `tokensDark` while the bar is dark. So every token the frame emits overrides the site, and a facet the owner has not set emits nothing.

| `concierge_appearance` field | Follow the site (default) | Override | Token(s) |
|---|---|---|---|
| `accent` / `accent_dark` | `""` (`accent_dark` `""` = same as `accent`) | `#rgb` / `#rrggbb` | `--pawbar-accent` |
| `font` | `"site"` | `system`, `geometric`, `humanist`, `serif`, `mono` (fixed stacks) | `--pawbar-font` |
| `radius` | `null` | 0–32 (clamped) | `--pawbar-radius` |
| `colors.surface` | `""` | hex | `--pawbar-bg` (alpha 0.78) and `--pawbar-frame-bg` (0.82 in `tokens`, 0.55 in `tokensDark`), the bar's own glass alpha; without `colors.ink` it also sets a legible `--pawbar-fg` / `--pawbar-frame-fg` |
| `colors.ink` | `""` | hex | `--pawbar-fg` and `--pawbar-frame-fg` |
| `colors.user_bubble` | `""` | hex | `--pawbar-bubble-bg`, plus a legible `--pawbar-bubble-fg` |
| `colors.owner_bubble` | `""` | hex | `--pawbar-owner-bubble-bg` + a legible `--pawbar-owner-bubble-fg` |
| `colors.assistant_bubble`, `accent_fg`, `ring`, `danger` | `""` | hex | `--pawbar-assistant-bubble`, `--pawbar-accent-fg`, `--pawbar-ring`, `--pawbar-danger` |
| `blur` | always emitted (default 28) | 0–48 | `--pawbar-blur` |

`colors_dark` takes the same fields for `tokensDark`; a field left `""` falls back to `colors`. `surface_mode` (`auto`, `light`, `dark`) is the frame's `scheme`. `hero`, `motion`, `bar_resting`, `colors.surface_opacity`, `colors.unread`, `colors.line_strength` and `colors.wash_strength` are still accepted and stored but render nothing: the bar has no surface for them. Sites saved before follow-the-site stored the old defaults (`#3b6fe0`, `system`, `20`) as values; `pocketpaw_ee.sites.migrate_appearance_follow_site` moves exactly those to follow the site once per row at boot (`Site.concierge_appearance_version` marks a row as done) and keeps anything else the owner picked.

#### Money

Every amount field (`price_cents`, `total_cents`, `value_cents`, `amount_cents`) is an
integer in ISO 4217 minor units of the currency next to it; the `_cents` names are
historical. Most currencies have 2 decimals; the exceptions are 0 (BIF, CLP, DJF, GNF,
ISK, JPY, KMF, KRW, PYG, RWF, UGX, UYI, VND, VUV, XAF, XOF, XPF), 3 (BHD, IQD, JOD, KWD,
LYD, OMR, TND) and 4 (CLF, UYW). The table lives in `pocketpaw.money` and, identically,
in `tests/fixtures/currency_exponents.json`, which the clients' copies are tested
against. Currency codes are upper-cased; the agent ledger's per-currency totals group
`usd` and `USD` together. Amounts stored before this rule (major × 100 for every
currency) are converted once by the `money_minor_units_v1` migration in each SQLite
store; client invoices in Mongo by `scripts/migrations/2026_10_01_invoice_minor_units.py`.

A client that writes amounts in minor units sends the request header
`X-Paw-Money-Units: iso4217`. Without it the server assumes a client built before this
rule, which still sends major × 100:

- `POST /sites/{site_id}/invoices` converts such an amount (÷100 for a 0-decimal
  currency, ×10 for a 3-decimal one, unchanged for 2 decimals) before storing it.
  Every invoice it records is stamped `amount_unit: "iso4217"`; `""` marks a legacy
  row the migration script has not converted yet. The script converts only unstamped
  rows and stamps each in the same write, so it is safe to run at any time, more than
  once, before or after any client release. `amount_unit` is returned on each invoice.
- `PATCH /paw-bar/widgets/{id}/spec` and `PATCH /paw-bar/admin/site/{site_id}/widget/spec`
  refuse a catalog holding any item whose currency does not have 2 decimals with 409
  `currency_units_client_outdated`. They do not convert, because an old client also
  re-sends prices it read in minor units. Catalogs whose currencies all have 2 decimals
  are the same in both conventions and save as before.

#### Catalog store

A concierge's products live in their own table beside the widget (`paw_bar.db`,
`paw_bar_catalog_items`), not in the widget spec. Product cards, the cart, the agent
ledger's cart value and the concierge's product list all read it, never what the model
writes. It holds at most `POCKETPAW_PAWBAR_CATALOG_MAX_ITEMS` products (default 5,000);
a write past that is 409 with `detail` `{"code": "catalog_full", "limit": <n>}` and
writes nothing. A site with no concierge widget is 404 `no_concierge_widget` on every
catalog route. Deleting the widget deletes its products.

Only a blank `id` or a negative `price_cents` is a 422; the other fields are cleaned
rather than rejected:

| Field | Type | Rules |
|---|---|---|
| `id` | string | Required, unique within the catalog. Imported items use `shopify:<id>`, `woo:<id>` or `web:<hash of the page path>`; ids the editor mints start `item-`. |
| `name` | string | Trimmed and cut to 200 characters. |
| `price_cents` | int | Non-negative, in ISO 4217 minor units of `currency`: `350` is $3.50, `1500` is ¥1,500, `1250` is 1.250 KWD. The name is historical. A value over 10^12 is read as `0` (and logged), so one absurd stored price cannot make the spec unloadable. |
| `currency` | string | Trimmed and upper-cased. Anything that isn't then 3 letters (including `""`) is stored as `USD`. |
| `image_url` | string | An `http(s)://` URL of at most 2048 characters; anything else is stored as `""`. |
| `url` | string | The product's page: an `http(s)://` URL or a site path starting with a single `/`, at most 2048 characters; anything else is stored as `""`. A product card links to it. |
| `description` | string | Trimmed and cut to 300 characters. Shown on the product card. |
| `in_stock` | bool or `null` | `null` when unknown. `false` lists the product last and marks it sold out in the list the concierge reads, so it stops recommending it. |

Read back, an item also carries `position` (the owner's order), `source` (`manual`,
`shopify`, `woocommerce`, `jsonld`, `opengraph`, `csv` or `site`; when a write leaves it
out it is read off the id prefix, else `manual`), `origin` (`site` or `owner`, below) and
`updated_at`.

#### Site sync

Every knowledge sync that reached the site (hosted: the pocket was read; connected: the
crawl reached the verified origin) starts a background catalog sync for the site's
concierge widget. It runs the same reader as the [import preview](#catalog-import) and
writes the result itself, so the concierge can show the site's products as cards
without the owner pressing Import. It never changes the knowledge sync's result, and a
site with no concierge widget is not read. The rules, by `origin`:

- A new product id is added with `origin: "site"`, after the existing products, until
  the catalog cap; the rest are left out (logged) in the reader's order.
- A `site` product is updated from the site (name, price, currency, image, url,
  description, stock).
- Any write through the catalog routes (PUT, bulk, a spec catalog) stores the product as
  `origin: "owner"`; the sync never changes an `owner` product. Rows from before the
  field existed are `owner`.
- A deleted product is remembered per widget and never added back.
- A `site` product the import no longer lists is set to `in_stock: false`, never
  deleted, and only after a complete import: status `ok`, `total_found` no larger than
  the items returned, no `skipped_by_robots` warning, and no product skipped for having
  no currency. Products with no currency are skipped (their price units are unknown).

The outcome is shown on `GET /paw-bar/admin/site/{site_id}/knowledge` (`catalog_*`).

**What a concierge turn sees.** A catalog of at most 50 products is listed whole, in
the owner's order. A bigger one is searched per turn: the product whose `url` is the
visitor's page (if any), then the 20 best matches for the visitor's message, their
last two messages and the page title (SQLite FTS5 over name and description, English
stemming, the name weighted double; a `LIKE` scan where the SQLite build has no FTS5),
then, when that search finds fewer than 3, the first 10 products in the owner's order.
Duplicates are dropped. Both runtimes use the same rule. A product card may still name
any product in the store, not only the ones listed: the server looks each id up when
it fills the card in.

#### Spec size and the deprecated catalog

A widget spec is at most 64 KB, measured as JSON without its `catalog`. Every spec write
checks it (`PATCH /paw-bar/widgets/{id}/spec`, `PATCH …/admin/site/{id}/widget/spec`,
`POST /paw-bar/widgets/{id}/spec/rollback`) and answers 422 `spec_too_large`; specs
already stored are never refused for their size.

`spec.catalog` is deprecated and kept for one release so an older editor still works.
A spec write whose `catalog` is non-empty adds those products to the catalog store
(still at most 200 per write, the old limit): each is created or updated by `id`, in
place, and nothing the body leaves out is deleted, so an older editor that loaded an
empty list and saved one product adds that one product. The spec is stored without the
catalog; an empty or absent `catalog` leaves the store alone. 409 `catalog_full` when
the new ids would pass the cap, and the 409 `currency_units_client_outdated` check (see
Money above) runs before any of it. Deleting or reordering products takes the catalog
routes. A rollback ignores the `catalog` in an archived revision: the catalog is not
versioned with the spec. The `catalog_to_table_v1` migration moves every
stored spec's catalog into the store once, after `money_minor_units_v1`, one transaction
per widget: the spec as it was is archived as a revision first, its products are added
after any the store already holds for that widget (a product already there is kept as
it is, nothing is deleted), and it logs the largest spec left. A spec save on a widget
the migration has not reached yet moves that widget's catalog the same way before
writing, so a save never drops it. `POST /paw-bar/widgets` applies the same size cap
(422 `spec_too_large`) and item cap (409 `catalog_full`).

#### Catalog import

`POST /paw-bar/admin/site/{site_id}/catalog/import/preview` fetches from one host. A
connected (foreign-origin) site is read on the first of its origins this workspace has
verified within the last 30 days, the same rule as the knowledge crawl. A hosted Paw
Site is read on its first live custom domain, else the host it was deployed to, with no
ownership check, and with the sitemap / JSON-LD / OpenGraph reader only (no Shopify or
WooCommerce endpoints); one that has not been deployed (no URL, or a local one) is
`failed` / `site_not_deployed`. The site builders don't publish `Product` JSON-LD yet,
so most hosted sites come back `empty`; CSV covers them. Every fetch sends the concierge
crawler's user agent (`PawSitesConcierge/1.0`), checks robots.txt for every URL, follows
redirects only on that host, and stops at 30 product pages (sitemap reader) or 40 MB.
Shopify's `/products.json` is paged 250 at a time up to 20 pages and the WooCommerce
Store API 100 at a time up to 50 pages, each stopping at a short page or the catalog
cap.

The whole run has one 60-second deadline: no fetch starts unless it can finish before
it, so platform paging and the page walk stop there and return what they have read as
`partial` with `deadline_reached`; `timeout` is reserved for a run that read no
products by then. Sitemaps are read only as UTF-8 (a UTF-8 BOM is fine); one that is
not UTF-8, declares another encoding, or carries a DOCTYPE or entity declaration is
ignored.

A price is read from a number or a string. A single comma followed by one or two digits
and no dot is a decimal comma (`"19,99"` is 19.99); any other comma is a thousands
separator (`"1,500"`, `"1,299.00"`). A product whose price does not fit (over
10^12 minor units, or too large to compute) is skipped and counted in
`skipped_bad_price:<n>`; the rest of the import stands.

It reads Shopify's `/products.json` or the WooCommerce Store API when the homepage looks
like one of them, and otherwise (or when that endpoint is refused, missing or
robots-disallowed) the store's sitemap (or, with no sitemap, the homepage's links to
product, shop, event, ticket, workshop, course or class pages) and those pages:
schema.org `Product` or `Event` JSON-LD first (any `…Event` subtype, `Festival`,
`Hackathon`, `EventSeries`), then `og:type=product` tags. One item per product: a
Shopify product's price is its cheapest available variant. An event with no price
(application-only, no `offers`) is kept with `price_cents: 0`, which means "no listed
price": the concierge prompt and the product card show no price for it, never $0.00.
An event's description starts with "Free" (only for a 0 offer or
`isAccessibleForFree`), its start date and its venue's name. Prices are converted to ISO 4217 minor units of the
product's currency (WooCommerce's own `currency_minor_unit` is undone first); a product
whose currency is unknown is converted as two decimals. Products are sorted in stock first, then in the store's
order, and capped at the catalog cap (5,000 by default); `total_found` is the count
before the cap.

| `status` | Meaning |
|---|---|
| `ok` | Products found and every page read. |
| `partial` | Products found, but some pages could not be read, or the byte budget or the 60-second deadline ran out. |
| `empty` | Nothing with a name and a price (or an event with a name) was found. |
| `failed` | Nothing was read; `reason` says why. |

`reason` is `""` or one of `site_not_deployed` (a hosted site with no public host;
nothing is fetched), `origin_missing`, `origin_unverified`, `origin_verification_stale`,
`blocked_by_robots` (robots.txt disallows the homepage for our crawler), `timeout` or
`fetch_failed`. `source` is `shopify`, `woocommerce`, `jsonld`, `opengraph`, `csv` or
`""`. `warnings` can hold `currency_unknown`, `skipped_no_price:<n>`,
`skipped_bad_price:<n>`, `skipped_by_robots:<n>`, `pages_failed:<n>`,
`byte_budget_reached`, `deadline_reached` and `robots_unreadable`.

Each item has the catalog fields above. `image_url` is always `https://` or empty, and
`url` is a site path on the verified host or empty. Re-importing returns the same ids
for the same products, so the client can update the items it imported before. A `web:` id hashes the
product's page path together with its name, so products without their own URL on one
listing page stay distinct. robots.txt is fetched on the verified host only: if it
redirects elsewhere it counts as unreadable (`robots_unreadable`, everything allowed),
the knowledge crawl's policy for a robots file it can't read.

#### CSV import

`POST /paw-bar/admin/site/{site_id}/catalog/import/csv` reads an uploaded CSV (any site,
hosted or connected) into the same preview. Headers are matched case-insensitively, `_`
reads as a space, and the delimiter (`,`, `;` or tab) is detected. UTF-8 (with or
without a BOM) is expected; anything else is read as Windows-1252.

| Field | Header aliases (first non-empty one wins) |
|---|---|
| `id` | `id`, `handle`, `sku`, `variant sku`, `product id` |
| `name` | `name`, `title`, `product`, `product name` |
| `price` | `price`, `sale price`, `variant price`, `regular price` |
| `currency` | `currency`, `currency code` |
| `image_url` | `image`, `image url`, `photo`, `image src`, `images` (first URL), `variant image` |
| `url` | `url`, `link`, `page`, `product url`, `permalink` |
| `description` | `short description`, `description`, `body (html)`, `body html` |
| `in_stock` | `in stock`, `in stock?`, `available`, `stock`, `variant inventory qty` (yes/no, true/false, 1/0, in stock / out of stock, or a quantity) |

A price is a decimal in the row's currency, converted to its minor units. Currency
symbols and spaces are ignored, then the same comma rule as the site import applies. With no `currency` column the items
come back with `currency: ""` and a `currency_unknown` warning, for the dashboard to ask.
`id` defaults to `csv:<slug of the name>`; a given id becomes `csv:<id>`.

Platform exports upload as they are. Shopify's product export (`Handle`, `Title`,
`Body (HTML)`, `Variant Price`, `Variant Inventory Qty`, `Image Src`, …) has extra rows per
product carrying only the handle: they fold into the product (its lowest price, in stock
when any variant is), and `url` defaults to `/products/<handle>`. WooCommerce's
(`ID`, `Type`, `SKU`, `Name`, `Short description`, `In stock?`, `Sale price`,
`Regular price`, `Images`, …) gets ids `woo:<ID>`, the ids the site import mints, so the
two merge; `variation` rows are skipped (`skipped_variations:<n>`).

Every product goes through the same cleaning as the site import. A row that can't be a
product is a warning with its line number, `line:<n>:no_name`, `line:<n>:no_price` or
`line:<n>:duplicate_id` (the first 50, then `more_row_warnings:<n>`), and the other rows
still import (`status: "partial"`). Past the catalog cap reading stops with
`row_cap_reached`. A file that can't be used is `failed` with `reason` `csv_empty`,
`csv_unreadable`, `csv_no_name_column` or `csv_no_price_column`.

#### Guided concierge fields (v2)

The settings GET and PATCH carry six fields that shape a v2 concierge. Unset reads as
`""`, `null` or `[]`, and an unset field adds nothing to the prompt. A PATCH writes only
the fields it sends; `null` means "not sent", so clear a text field with `""` and the
topics with `[]`. A value past its cap, outside its enum, or not a language code is a
422 and nothing is written.

| Field | Type | Rules |
|---|---|---|
| `concierge_name` | string | At most 40 characters after whitespace is folded to single spaces. |
| `concierge_tone` | `"friendly" \| "professional" \| "concise" \| "playful"` or `null` | Picks one fixed sentence. Can't be reset to `null`. |
| `concierge_languages` | string[] | 1 to 10 BCP-47 codes, case-normalized (`en-us` becomes `en-US`) and de-duplicated. The first is the fallback language. `[]` is a 422. |
| `concierge_about` | string | At most 600 characters. Paragraph breaks are kept; other whitespace folds. |
| `concierge_avoid_topics` | string[] | At most 10 topics of 80 characters each. Blank entries and case-insensitive duplicates are dropped. |
| `concierge_escalation` | `{"mode": "handoff" \| "email" \| "none", "contact": string}` or `null` | Sent whole. `contact` is at most 120 characters and must be an email address when `mode` is `"email"`. It is kept for the other modes but not used. |

Control and invisible formatting characters are stripped from every text value. On v2
none of these fields reaches the model's instructions: they are rendered into fixed
sentences, with owner text quoted, in an `<owner-settings>` block in the data part of
the request, and the fixed instructions tell the model to take its name, tone and
manner from that block (and to call itself the site's assistant when no name is set).
A legacy concierge run gets the same block appended to its instructions. See
`docs/concepts/concierge-knowledge.mdx`.

`concierge_name` also:

- heads the widget. The frame boot's `agentName` is the look editor's own agent name
  when one is set, otherwise `concierge_name`, on the public frame and the owner's
  preview frame;
- names the legacy runtime's dedicated agent (slug `concierge-<site_id>`). A PATCH
  that changes it renames that agent and rewrites its persona, but only while they
  still read as the generated ones: an agent the owner renamed or bound by hand is
  left alone. Clearing the name goes back to `<Site name> Concierge`.

A site's concierge agent never appears in tenant-facing agent listings: `GET /agents`,
`POST /agents/discover`, `@`-mention suggestions, the agents surface snapshot and the
planner's agent matching all leave it out. It is recognised by the `concierge` +
`site:<id>` tags provisioning stamps, or by its `concierge-<site_id>` slug for older
ones. `GET /agents/{id}` and the slug lookup still return it.

Owner replies are stored in their own table rather than as chat runs, because
the metering sweeper bills every terminal run and would otherwise charge the
owner credits for typing their own sentence.

---

## Growth — Prospects

First slice of the `/growth` outbound engine (G-1): a workspace-scoped
prospect store. All routes are license-gated and carry the canonical
`request_context`; every read is workspace-scoped inside the service, so a
prospect id from another workspace returns an identical 404 (existence never
leaks). The company website `domain` is the dedupe key — normalised to a bare
lowercase hostname (scheme, `www.`, path, and port stripped) — unique per
workspace. G-2 adds the bulk-ingestion route below; later slices add drafts
and Instinct-gated sends on the dedicated `growth` arq queue
(`pocketpaw_ee.cloud.growth.worker.WorkerSettings`).

**RBAC (G-4).** Every `/growth` route carries a workspace-role guard on top of
the license gate. Reads (`GET /growth/prospects`, `GET /growth/drafts`, …)
require `growth.read` (MEMBER); authoring writes — create/update/delete a
prospect, bulk ingest, create a draft, non-gated lifecycle moves — require `growth.write`
(MEMBER); and the outbound verbs — `POST /growth/drafts/{id}/propose`,
`POST /growth/drafts/propose-batch`, `POST /growth/linkedin/{id}/mark-sent`,
`POST /growth/queue/{channel}/deliver-approved` and `PATCH /growth/settings` —
require `growth.manage` (ADMIN). The propose route sits at the ADMIN tier deliberately:
`growth.executor` re-checks that same action against the proposer's *current*
role at dispatch time, so a member-filed proposal would always fail closed at
approve. A caller below the required tier gets
`403 workspace.insufficient_role`.

**Brands (`profile_id`).** Every prospect, ICP (hunt) and outreach draft
belongs to a brand: a Growth › Social profile, the same id the Social routes
take. Every row carries `profile_id` in its response (`ProspectResponse`,
`IcpResponse`, `DraftResponse`, and the `draft` inside the queue rows); only
legacy rows written before brands, and not yet backfilled, carry `null`.

- *Writes.* `POST /growth/prospects`, each row of `POST /growth/prospects/bulk`,
  `POST /growth/icps`, `POST /growth/prospects/{id}/drafts` and
  `POST /growth/prospects/{id}/draft` accept an optional `profile_id` (max 64
  chars). A named one must be a brand in the caller's workspace: a foreign or
  unknown id is `404 social_profile.not_found` (in bulk, an indexed error entry
  for that row). When it is omitted or blank, the server picks it: a draft takes
  its prospect's brand; anything else (and a draft of a legacy unbranded
  prospect) takes the workspace's oldest unarchived Social profile, or a new
  one named after the workspace when it has none. The same rule covers the
  system writers (hunt discovery, Pulse "Add as prospects", follow-ups, the
  agent tools). A bulk re-import that names no brand leaves the stored brand
  alone.
- *Reads.* `GET /growth/prospects`, `GET /growth/prospects/facets`,
  `GET /growth/icps`, `GET /growth/drafts`, `GET /growth/linkedin/queue` (JSON
  and `?format=md`) and `GET /growth/queue/{channel}` accept an optional
  `profile_id` query param. With an id, only that brand's rows are returned
  (facet counts included). Without it, or with `profile_id=` (empty), every
  row is returned, legacy unbranded ones included. `GET /growth/prospects`
  and `GET /growth/prospects/facets` also take `unbranded=true`, which keeps
  only the rows with no brand (`profile_id` null or missing) and wins over
  `profile_id`.
- *Backfill.* `scripts/backfill_growth_profile_id.py` gives legacy unbranded
  rows a brand: a draft takes its prospect's, everything else the same default
  brand a new row gets (the oldest unarchived Social profile, or one created
  and named after the workspace). `--dry-run` prints per-workspace counts and the
  brand each would get, and writes nothing. Re-runs are no-ops, and rows that
  already have a brand are never touched.

### `POST /api/v1/growth/prospects`

Create a prospect. Body:

```json
{
  "name": "Sam Founder",
  "company": "Acme Dental",
  "domain": "acme-dental.com",
  "source": "manual",
  "tier": "unqualified",
  "research_brief": "",
  "emails": [],
  "linkedin_url": null,
  "whatsapp_number": null,
  "opted_in": false,
  "status": "new"
}
```

Only `domain` and `source` are required. `name` and `company` default to
`""` — **not yet known**, which is the honest shape an import arrives in: a
pasted list of bare domains, enriched by research later on the same
`(workspace, domain)` identity. Nothing renders an empty value as the word
"unknown". The agent surface is stricter: `growth_upsert_prospect` refuses to
CREATE a row without a name and a company.

`project_id` (optional) assigns the prospect to a client project
(`cloud/projects`). It is validated against the caller's workspace — another
tenant's project is `404 project.not_found`. Nullable throughout: a workspace
not using projects is unaffected.

Enums: `source` is
`clay | directory | manual`; `tier` is `a | b | c | unqualified` (default
`unqualified`); `status` is
`new | qualified | drafted | in_sequence | replied | dead` (default `new`).
A duplicate `(workspace, domain)` returns `409 prospect.domain_taken` —
create-or-update callers use the service's `upsert_by_domain` seam instead.

Returns the prospect envelope: all fields above plus `id`, `workspace_id`,
and ISO `created_at` / `updated_at`. The envelope also carries `research`
(the structured profile from the last research run, or `null`) and
`researched_at` (ISO timestamp or `null`). Both are written only by
`POST /growth/prospects/{id}/research` below and cannot be set by create,
bulk or PATCH.

### `POST /api/v1/growth/prospects/bulk`

Batch create-or-update — the ingestion endpoint for Clay exports and
partner-directory scrapes (G-2). Body:

```json
{
  "rows": [
    {
      "name": "Sam Founder",
      "company": "Acme Dental",
      "domain": "acme-dental.com",
      "source": "clay",
      "emails": ["sam@acme-dental.com"]
    }
  ]
}
```

Each row is `CreateProspectRequest`-shaped (same fields, defaults, and enums
as the single-create route above). Max **500 rows** — an oversized payload is
a 422 before any row is processed. Rows are processed individually through
the upsert-by-domain seam:

- a **new** `(workspace, domain)` inserts → counted in `created`;
- an **existing** one updates in place (all fields overwritten except
  `source`, which keeps first-capture provenance) → counted in `updated`;
- an **invalid** row (bad enum, missing field, empty domain) is skipped and
  recorded — the rest of the batch proceeds. No all-or-nothing abort;
  upserts are idempotent, so re-posting the same payload is safe and reports
  every row as updated.

`research_after` (default `false`) queues the rows this call **created** into
a research batch (see `research-batch` below; updated rows are left alone) and
the response carries its `batch_id`. Response:
`{"created", "updated", "errors", "batch_id"}`. `batch_id` is `null` when
`research_after` is off, nothing was created, research is not configured, or
the billing gate refuses the run, or another batch is already running in the
workspace; the ingest itself still lands. Only the first 25 new rows are
queued, and `batch_capped: true` says more were created than that (the rest
stay unresearched for a later `unresearched` batch).

### `POST /api/v1/growth/prospects/research-batch`

Research several prospects in the background. Requires `growth.write`. Takes
the same optional `profile_id` query param as the prospect list: given, the
batch only touches that brand's rows (404 for a brand outside the workspace);
omitted, the whole workspace. Body, exactly one selector:

```json
{"prospect_ids": ["…"], "unresearched": false, "limit": 25}
```

- `prospect_ids`: research these (1 to 500 ids, deduplicated, order kept).
- `unresearched: true`: research every prospect in scope whose `researched_at`
  is unset, oldest first.
- `limit`: 1 to 25, default 25. The server cap is 25 per batch.

Both or neither selector is a 422. A 503 `prospect.research_unavailable` when
no research backend is wired, and the billing gate's 402 / 503 when the
workspace may not start agent runs, both before anything is queued. One
batch runs per workspace at a time: a second request while one runs is a 409
`prospect.research_batch_running` with the running batch in
`error.details.batch_id`.

Returns at once:

```json
{
  "batch_id": "5f0c…",
  "queued": ["665f…", "6660…"],
  "skipped": [{"id": "6661…", "reason": "already_researched"}]
}
```

`reason` is `already_running` (a fresh research claim holds the row),
`already_researched`, `not_found` (malformed, missing or another workspace's
id), `other_brand` (in the workspace but not the `profile_id` brand) or
`over_limit` (an id past `limit`). In `unresearched` mode only running rows
show up as skipped; rows past the limit are left for the next call.
`batch_id` is `null` when nothing was queued.

The batch runs inside the API process (no growth worker is deployed), three
prospects at a time. Each prospect goes through the single-prospect research
path above, so its claim, its run timeout and its `growth.prospect.updated`
events all apply. A failed prospect is counted and the batch goes on. A
prospect that was researched, or claimed by another run, after it was queued
is counted in `skipped` and not run again. The billing gate is re-checked
before each prospect; once it refuses, the rest are not run, count as
`failed`, and the events carry `stopped: "over_limit"`. Progress
goes to every workspace member as `growth.research_batch.updated`:

```json
{"workspace_id": "w1", "profile_id": null, "batch_id": "5f0c…",
 "done": 3, "total": 8, "failed": 1, "skipped": 0, "stopped": null}
```

It fires once at start (`done: 0`) and again after each prospect finishes,
so the last one has `done == total`. A server restart drops a running batch;
the prospects it had not reached stay unresearched and the next
`unresearched` call picks them up.

## Knowledge — Living Wiki API

The workspace knowledge browser (`/api/v1/knowledge/*`) is the read/reingest
surface the living-wiki frontend renders. It aggregates the workspace kb-go
scope (`workspace:{wid}`) with every agent scope in the workspace
(`agent:{aid}`). All routes require a valid license plus `kb.read`
(`kb.write` for the reingest POSTs) on the active workspace; routes that
accept a `scope` bind it to the caller through the same allowlist the `/kb`
router uses (own workspace + visible pockets + workspace agents + the
caller's own `user:` scope) and answer `403 kb.scope_forbidden` otherwise.
Errors use the standard envelope `{"error": {"code", "message"}}`.

### `GET /knowledge/articles`

Query params: `workspace_id` (optional, must match the active workspace),
`agent_id` (optional filter; `"workspace"` = workspace-only), `limit` /
`offset` (optional offset pagination; omit `limit` for the legacy one-shot
full listing), and `exclude_upload_derived`.

`exclude_upload_derived` (default `false`) is de-duplication for the Files
panel, which merges these rows with `GET /files` on the client. An upload
records the article it was ingested into (the FL-11b `kb_article_id` /
`kb_scope` columns), so when this is set those articles are dropped and an
uploaded PDF stops appearing beside the article compiled out of it as two
separate documents. Standalone knowledge — an article ingested from chat or a
URL, with no file behind it — is never touched; nor is an article whose upload
is hidden from AI, soft-deleted, or pocket-scoped, because then the article is
the only surviving copy in the panel.

**Leave it off for knowledge browsers.** `/knowledge`, `/knowledge-lab` and the
command palette read this same route, and there the compiled article *is* the
thing being read and repaired — suppressing for them would make upload-derived
knowledge silently vanish from the wiki. The extra query only runs when the
flag is set, so the default path costs nothing. Suppression happens before the
`offset` slice, so `total` and `has_more` describe the filtered set.

Response:

```json
{
  "created": 18,
  "updated": 1,
  "errors": [
    {"index": 4, "code": "prospect.invalid_row", "message": "source: Input should be 'clay', 'directory' or 'manual'"}
  ]
}
```

`index` is the row's position in the submitted `rows` array. Rows land only
in the caller's workspace — the same domains ingested by another workspace
create independent rows.

### `GET /api/v1/growth/prospects`

One page of the workspace's prospects. **The response is an envelope, not a
bare array** — it changed shape in G-10a:

```json
{
  "items": [ { ...prospect envelope }, ... ],
  "next_cursor": "newest:2026-07-28T09:14:02+00:00|66a1...f3",
  "total": 3182
}
```

`total` counts every row matching the current filters (not the page), so the
UI can say "showing 40 of 3,182". `next_cursor` is `null` on the last page.

Query parameters:

| Param | Default | Notes |
|---|---|---|
| `tier`, `status`, `source` | — | Validated against the enums above; an unknown value is a 422, not an empty list. |
| `project_id` | — | Scope to one client's pipeline. Omitted means every project (the whole view for a workspace not using them); an empty string means the rows with no client assigned. |
| `q` | — | Case-insensitive substring search across `name`, `company`, `domain` and `research_brief`. Regex metacharacters are escaped, so `.*` matches nothing rather than everything. Max 200 chars. |
| `sort` | `newest` | `newest` \| `oldest` \| `company` \| `tier`. |
| `cursor` | — | The previous page's `next_cursor`, passed back unchanged. |
| `limit` | 100 | Max 500. |

**Tier sort order is the declared rank `a → b → c → unqualified`**, not a
lexicographic comparison. Today's tier names happen to sort the same way
lexicographically; that is an accident, and renaming a tier would break it
silently. The rank lives in `growth/domain.py` as `TIER_SORT_ORDER` and the
query walks those buckets in order.

**Pagination is keyset**, so a page never skips or repeats a row when the
collection is written to mid-scroll. The cursor is opaque — do not parse or
construct it — and carries the sort mode it was issued under: reusing a
cursor after changing `sort` is a `422 prospect.bad_cursor` rather than a
silently wrong page. Any malformed cursor is the same 422.

**Search scale ceiling.** `q` is an unanchored regex `$or` across four
fields, which Mongo cannot serve from an index — it is a collection scan
bounded by the workspace filter. Fine at the scale this surface targets (tens
of thousands of rows per workspace); past ~100k it needs a real text index or
an external search index. No text index was added here: `models/prospect.py`
carries a unique `(workspace, domain)` index plus a `(workspace, createdAt)`
list cursor, and a Mongo text index is a per-collection singleton that has to
be designed against those rather than bolted on.

### `GET /api/v1/growth/prospects/facets`

Counts behind the filter chips. Takes the same `tier` / `status` / `source` /
`project_id` / `q` filters as the list route and returns:

```json
{
  "tier":   { "a": 12, "b": 40, "c": 8, "unqualified": 300 },
  "status": { "new": 210, "qualified": 90, "drafted": 40, "in_sequence": 12, "replied": 6, "dead": 2 },
  "source": { "clay": 180, "directory": 140, "manual": 40 }
}
```

Each block respects every active filter **except its own**. With
`status=new` on, the tier counts describe the new rows rather than
collapsing to whichever tier is selected — otherwise the selected chip reads
`n` and every sibling reads `0`, which tells the user nothing about where to
go next. `q` constrains all three blocks (it is not a facet of its own), and so does
`project_id` — it is not a chip the user toggles inside the list, it is
*which client's list* they are looking at, so the other three counts have to
be scoped to it.

Every legal value appears, zeros included, so the chip row keeps a stable
shape as the user filters. Served by one workspace-scoped `$facet`
aggregation — three separate queries would be three chances for the counts to
disagree with each other.

### `GET /api/v1/growth/prospects/{prospect_id}`

Fetch one prospect. Cross-tenant or unknown ids: `404 prospect.not_found`.

### `PATCH /api/v1/growth/prospects/{prospect_id}`

Partial update — send only the fields to change. `domain` (the dedupe
identity) and `source` (capture-time provenance) are immutable; the other
fields (`name`, `company`, `tier`, `research_brief`, `emails`,
`linkedin_url`, `whatsapp_number`, `opted_in`, `status`) patch in place.
Returns the updated envelope.

`project_id` is three-valued here: omitting it leaves the assignment alone,
an id reassigns the prospect to that client (validated against the workspace
— a foreign project is `404 project.not_found`), and `""` clears it.
Un-assigning is deliberately explicit: a bulk upsert only ever *sets* the
project, so an enrichment pass that carries no project can never orphan a
client's prospect.

### `POST /api/v1/growth/prospects/bulk-delete`

Delete prospects and every draft attached to them. Requires `growth.write`.
Body: `{"ids": ["<prospect id>", ...]}`, 1 to 500 ids. An empty list or more
than 500 ids is a 422.

Ids that are malformed, unknown, or belong to another workspace are skipped
silently, and nothing outside the caller's workspace is ever touched. The
counts in the response are the record of what was removed:

```json
{"deleted": 2, "drafts_removed": 3, "proposals_withdrawn": 1}
```

If any of those drafts is `proposed`, its pending `_growth_send` Instinct
proposal is rejected with reason `prospect deleted`, and
`proposals_withdrawn` counts the rejections. This step is best-effort. If
the Instinct store fails, the delete still goes through and the executor
fails closed when anyone approves a proposal whose draft is gone.
`growth_message_logs` rows are kept, because they are the audit record of
what was sent.

### `DELETE /api/v1/growth/prospects/{prospect_id}`

Delete one prospect and its drafts. It runs through the same service path as
bulk delete, including proposal withdrawal. Returns `204` with no body.
Requires `growth.write`. An id that is unknown, malformed, or in another
workspace returns `404 prospect.not_found`.

### `POST /api/v1/growth/prospects/{prospect_id}/signals`

No body. Reads buying signals on the prospect through ScrapeCreators: its LinkedIn company page
(when `linkedin_url` is set: size, industry, funding, recent posts), its LinkedIn ads, and Reddit /
X posts mentioning it. The agent turns them into `research.signals: [{kind, text, why, url}]`
(each `why` written for the prospect's hunt) and `research.first_touch`, a suggested opening
that cites one signal. The writer reads both. A later re-research keeps them. `503
prospect.signals_unavailable` with no provider; `502 prospect.signals_failed` when the run fails.

The growth worker refreshes every Pulse (Social and hunt) that a person refreshed in the last
7 days and that is more than 20 hours old, daily at 05:00 UTC (`growth.pulse_sweep`), with
its saved sources.

### `POST /api/v1/growth/prospects/{prospect_id}/research`

Research one prospect with the workspace's `growth-researcher` agent (the one
a hunt uses: web search and fetch only) and write what it found onto the row.
No body. Requires `growth.write`. Returns the updated prospect envelope. The
run is synchronous, so expect tens of seconds.

The prospect's hunt (its ICP) is the target the run judges fit against. A
prospect with no hunt, or whose hunt was deleted, is judged against its
brand's approved Blueprint audience (`target` as the criteria, `not_for` as
what is not a fit), the same plan a branded hunt runs under. With neither, it
is researched with no target. `research.target_source` records which:
`"icp" | "blueprint" | null`; `null` means any tier is a guess. The run asks
for `locations` only for a place customers visit in person.

`research` holds the profile. Every field has a default, so a sparse answer
still parses:

```json
{
  "summary": "Three-chair family dental practice in Austin.",
  "suggested_tier": "a",
  "tier_reason": "Owner-run, books by phone only.",
  "fit": "Matches the hunt: independent practice, no online booking.",
  "hook": "Their booking page is a phone number.",
  "caveats": ["Hours differ between the site and Google."],
  "next_steps": ["Email the practice manager."],
  "locations": [{"name": "Main office", "address": "…", "hours": "…", "notes": ""}],
  "people": [{"name": "Dana Ruiz", "role": "Practice manager", "notes": ""}],
  "channels": [{"kind": "phone", "value": "+1 512 555 0100", "notes": ""}],
  "facts": [{"label": "Founded", "value": "2009"}],
  "sources": ["https://acme-dental.com/about"],
  "target_source": "icp"
}
```

`suggested_tier` is `a | b | c | ""`, and anything else becomes `""`.
`channels[].kind` is `phone | whatsapp | email | form | chat | booking |
social | other`, and an unknown kind becomes `other`. Every list holds at most
15 items. Prose (`summary`, `tier_reason`, `fit`, `hook`, each `caveats` and
`next_steps` item, every `notes` and `facts[].value`) is cut at 600
characters, and the short fields (names, roles, addresses, hours, channel
values, fact labels) at 200.
`sources` keeps only `http(s)` URLs.

The run fills gaps and never overwrites what an operator entered:

- `name` and `company` are set only when blank.
- Emails the agent saw on a page (`confidence: observed` with a
  `seen_at_url`) are merged into `emails`. Existing addresses are kept.
  Guessed patterns are never recorded.
- `linkedin_url` is set only when blank, and only to an `https` URL on
  `linkedin.com`.
- `research_brief` is rebuilt from `summary`, `fit` and `hook`. If all three
  are empty, the old brief is kept.
- `source_urls` becomes the ordered, de-duplicated union of the old and new
  sources, capped at 50.
- `tier` takes `suggested_tier` only while the prospect is `unqualified`.
- `status` moves `new → qualified` only once the row has a tier (suggested
  or set by hand), and never goes backwards. A run that could not tier leaves
  it `new`; `researched_at` shows it ran.
- `research` is replaced and `researched_at` is set to now (UTC).

The row is re-read after the run, so an edit made while the agent was working
is kept.

Errors: `404 prospect.not_found`; `503 prospect.research_unavailable` when no
research backend is wired; `502 prospect.research_failed` when the run fails
or returns no usable entry for this domain. A 502 writes nothing.

### `POST /api/v1/growth/prospects/{prospect_id}/draft`

Write first-touch copy for one prospect with the workspace's `growth-writer`
agent and store it as drafts. Requires `growth.write`. Body (both fields
optional):

```json
{"channels": ["email", "linkedin"], "instructions": "Mention the Austin office."}
```

`channels` is any of `email | linkedin | whatsapp`. Omitted or `null` means
all three. `instructions` (max 1000 characters) are operator notes passed to
the writer. They cannot override its rule against inventing facts.

The writer has no tools. It works only from what is on the prospect: the
research profile (or `research_brief`), name, company and the hunt's criteria.
When the draft's brand (the request's `profile_id`, else the prospect's) has an
approved Brand Blueprint, the writer also follows that Blueprint's identity,
audience and voice, and every draft it makes carries the version in
`blueprint_version`; otherwise `blueprint_version` is `null`.
When every address on file is a shared role inbox (`sales`, `info`, `hello`,
`contact`, `support`, `team`, `hi`, `admin`, `office`), the contact name is
left out and the writer greets the team. The writer signs off as
`{sender name}, {brand name}` (the caller's `full_name` and the brand's
`company_name`), or `The {brand} team` when the caller has no name on file.
It is seeded into each workspace at boot and lazily on first use, with
`tools: []`, `tool_mode: exclusive`, trust level 1, temperature 0.6 and soul
off.

A requested channel is drafted only when the prospect can be reached on it.
Otherwise it is listed in `skipped` with a reason:

| Channel | Needs | Skip reason |
|---|---|---|
| `email` | at least one address in `emails` | `no email address on file` |
| `linkedin` | `linkedin_url` | `no LinkedIn profile on file` |
| `whatsapp` | `whatsapp_number` | `no WhatsApp number on file` |
| `whatsapp` | `opted_in: true` | `the prospect has not opted in to WhatsApp` |

A channel that already has a `first_touch` draft in `draft`, `proposed`,
`approved` or `sent` is skipped as `already drafted`. A `rejected` or
`replied` draft does not block a new one. The writer is only asked for the
eligible channels, and anything it returns for another channel is ignored. An
eligible channel it leaves out is skipped with `the writer returned no draft
for this channel`. An email with no subject is skipped with `the writer
returned an email with no subject`.

Each draft is stored through the same path as
`POST /growth/prospects/{id}/drafts`: `variant: first_touch`, status `draft`,
subject kept for email only. The prospect moves to `drafted` unless it is
already further along. Nothing is proposed or sent. Response:

```json
{
  "drafts": [ { ...draft envelope }, ... ],
  "skipped": [ {"channel": "whatsapp", "reason": "no WhatsApp number on file"} ]
}
```

Errors: `404 prospect.not_found`; `503 prospect.writer_unavailable` when no
writer is wired; `422 prospect.no_channel` when no requested channel is
eligible (this includes `channels: []` and the case where every requested
channel is already drafted); `422` for `instructions` over 1000 characters;
`502 prospect.draft_failed` when the run fails or returns no usable draft. A
502 stores nothing.

## Growth — Drafts

Third slice of the `/growth` outbound engine (G-3): per-channel outreach
drafts attached to a prospect, with an enforced status lifecycle. Same gates
as prospects — license + `request_context`, every read workspace-scoped
(cross-tenant ids 404). The lifecycle is the object the send-gate slice
(G-4) proposes and dispatches on top of:

```
draft → proposed → approved → sent → replied
  └────────┴──────────┴─────────┴──→ rejected   (any non-terminal)
```

`replied` and `rejected` are terminal. Any other move — skipping ahead,
going backwards, leaving a terminal state — is a
`422 draft.illegal_transition`. Transitions are mechanism-only: no side
effects, no sending.

**G-4 — the Instinct send gate owns the `approved` and `sent` edges.** The
public status route refuses those targets with `403 draft.gate_required`
even though they are legal per the table: `approved` is only ever set after
a human approves the draft's `_growth_send` Instinct proposal (which also
enqueues the `growth.dispatch` arq job on the dedicated `growth` queue),
and `sent` only by the dispatch worker (G-5/G-6 — a logging stub in G-4).
Structural, like /ship's destroy gate: nothing sends without an approval.

### `POST /api/v1/growth/prospects/{prospect_id}/drafts`

Attach one channel's copy to a prospect. Body:

```json
{
  "channel": "email",
  "subject": "Quick idea for Acme Dental's booking flow",
  "body": "Saw your online booking stops at a contact form — here's a live demo.",
  "variant": "first_touch",
  "demo_url": null
}
```

`channel` (`email | linkedin | whatsapp`) and `body` (non-empty, max 10 000
chars) are required. `subject` is **email-only** — sending it on another
channel is a 422. `variant` is `first_touch | follow_up` (default
`first_touch`). Drafts are always born in `status: "draft"` — there is no
status field here; lifecycle moves go through the transition route.

The prospect must exist in the caller's workspace (`404 prospect.not_found`
otherwise). A prospect still in `new` / `qualified` flips to `drafted` on
its first draft; later prospect statuses are never regressed.

Returns the draft envelope: the fields above plus `id`, `workspace_id`,
`prospect_id`, `status`, `profile_id`, `blueprint_version` (the approved Brand
Blueprint version the writer followed; always `null` here and on follow-ups,
and the server ignores it on the request), `proposal_id` (the Instinct Action of
the latest send proposal, `null` before the first), `send_error` (why the last
send did not go out, `null` otherwise) and ISO `created_at` / `updated_at`.

**A failed send moves the draft back to `draft`.** When an approved send fails
(the executor refuses it: no growth worker, recipient changed, proposer no
longer authorized; the enqueue fails; or the worker's email send fails in a
way that proves nothing left: a local pre-check, a connection that never
opened, or a 4xx), the draft returns from `proposed` / `approved` to `draft`
with the reason in `send_error`, so it can be edited and proposed again. There
is no `failed` draft status. The next propose clears `send_error`.

When the email request may have reached Mailtrap (read timeout, dropped
connection, 5xx, an unexpected error), the draft stays `approved` with
`send_error` = "May have been sent; check Mailtrap before sending again." Do
not offer a resend for it; mock `deliver-approved` skips such drafts.

The dispatch job carries the Action id and is enqueued with job id
`growth-send:<action_id>`, so one Action enqueues at most once. The worker
drops a job whose draft has since been proposed under a different Action.

### `GET /api/v1/growth/drafts`

List the workspace's drafts, newest first. Optional query filters:
`prospect_id`, `channel`, `status` (enum-validated — an unknown value is a
422) and `limit` (default 100, max 500).

Reads heal stuck rows: a `proposed` draft whose send Action is already
`rejected` becomes `rejected`, and one whose Action `failed` becomes `draft`
with the Action's error as `send_error`. An Action failed over a malformed or
untrusted blob is ignored. Drafts proposed before `proposal_id` existed are
matched by their Action's blob and get the link backfilled, by one scan per
workspace per process; a draft the scan can't link is marked and never
rescanned. The heal is idempotent and the `status` filter applies to the
healed status.

### `PATCH /api/v1/growth/drafts/{draft_id}`

Edit a draft's copy. Body: any subset of `subject`, `body`, `demo_url`
(an empty body object is a 422 — there is nothing to change). No `status`
field exists on this request: a lifecycle move dressed as an edit would be a
second, unreviewed road to `approved`.

**Only while the draft is still `draft`.** From `proposed` on, the stored body
is what a human is reading in the Tray and what the dispatch worker puts on
the wire, so an edit there would send copy nobody approved — refused with
`403 draft.not_editable`. Revise by rejecting the draft and writing a new one.
`subject` stays email-only (`422 draft.subject_not_allowed` on a linkedin /
whatsapp draft). Cross-tenant or unknown ids: `404 draft.not_found`. Requires
`growth.write` (MEMBER) — editing copy is authoring, not an outbound verb.

### `POST /api/v1/growth/drafts/{draft_id}/status`

Move a draft along the lifecycle. Body: `{"status": "proposed"}` (any
`DraftStatus`). Legal moves per the machine above; anything else is a
`422 draft.illegal_transition` and the draft is unchanged. Cross-tenant or
unknown ids: `404 draft.not_found`. Returns the updated envelope.

The gate-owned targets `approved` and `sent` are refused here with
`403 draft.gate_required` (see the G-4 note above) — approval happens only
in the Instinct Tray, and only the approved dispatch path may send.

### `POST /api/v1/growth/drafts/{draft_id}/propose`

File a gated `_growth_send` Instinct proposal for a draft (G-4). Requires
`growth.manage` (ADMIN). No body.

This route is the **only** way a `_growth_send` proposal comes into existence:
the generic `POST /instinct/actions` (open to any member holding
`instinct.propose`) refuses reserved gated parameter keys with
`422 instinct.reserved_parameter_key`, so nobody can hand-craft a Tray card
that dispatches a send on approval. Approving with edits cannot re-point one
either — the blob's tenancy, proposer, target draft and channel are pinned back
from the stored proposal.

The draft must be able to legally move to `proposed`
(`422 draft.illegal_transition` otherwise — so re-proposing an already
proposed draft is refused and no duplicate proposal is filed); cross-tenant
or unknown ids `404 draft.not_found`.

Flips the draft to `proposed` and files an Instinct `Action` whose
`_growth_send` blob carries the draft/prospect ids, the channel, the
prospect's name + company, and the **rendered preview** (subject + body) —
the human approves the exact copy that was staged. Returns:

```json
{ "proposal_id": "<instinct action id>", "draft": { ...draft envelope, "status": "proposed" } }
```

NOTHING is sent by this route. On **approve** (single or bulk, in the
Instinct Tray) the growth executor flips the draft to `approved` and
enqueues the `growth.dispatch` job `{draft_id, channel}` on the dedicated
`growth` arq queue — with an execute-time re-check that the proposer STILL
holds `growth.manage` (a since-demoted proposer's approved send fails
closed), and `mark_failed` on the Action if the enqueue fails. In a
workspace with mock delivery on (*Growth — Delivery queues*), an approved
`email` or `whatsapp` draft is delivered in-process by a fake provider
instead, and nothing is enqueued. On
**reject** the draft flips to `rejected` and nothing is enqueued. The
`email` branch is live (below) and the `whatsapp` branch is live (*Growth —
WhatsApp dispatch*); `linkedin` keeps the logging stub on purpose — it is
sent by hand from the LinkedIn queue.

### `POST /api/v1/growth/drafts/propose-batch`

Propose a selection of drafts in one call. Requires `growth.manage` (ADMIN)
— the same tier as the single propose, so batching is not a cheaper route to
the outbound verb.

```json
{ "draft_ids": ["66a1...f3", "66a1...f4", "66a1...f5"] }
```

Max 100 ids; an oversized payload is a `422` at the boundary, before a single
proposal is filed. The cap is 100 rather than bulk ingest's 500 because each
id costs a proposal a human then has to triage in the Tray.

Each id goes through the **same** `propose_send` path as the single-draft
route: one gated `_growth_send` Instinct proposal per draft, each approved or
rejected individually. There is no batch proposal object, no batch approval,
and no shortcut into the gate — a "batch" here is a UI convenience over N
gated proposals. Nothing is sent by this route.

Partial success, like bulk ingest — a draft that cannot be proposed (missing,
cross-tenant, already proposed, terminal) records an indexed error entry and
the remaining ids still go:

```json
{
  "proposed": 2,
  "failed": [
    { "index": 1, "draft_id": "not-an-object-id", "code": "draft.not_found", "message": "..." },
    { "index": 2, "draft_id": "66a1...f5", "code": "draft.illegal_transition", "message": "..." }
  ]
}
```

`index` is the id's position in the submitted `draft_ids` array. Nothing is
rolled back on partial failure — the proposals already filed are legitimate
and a human can reject them in the Tray.

### Dispatch — how an approved email actually sends (G-5)

The `growth.dispatch` job's `email` branch is live. It is not an HTTP route —
there is no "send this now" endpoint, by design — but its behaviour is part of
the contract the propose/approve routes above promise.

1. **Load and re-check.** The job re-reads the draft and refuses anything that
   is not `approved`. A job whose draft was rejected while queued, or a
   redelivered job for a draft already `sent`, logs a warning and makes **no**
   provider call. This is the dispatcher's half of the send gate.
2. **Send.** Delivery goes through the workspace's **Mailtrap** connector
   (`connectors/mailtrap.yaml`) over the Email Sending API. The token is a
   per-workspace credential held in that workspace's connector row and read
   through the connector state store — never an inlined process credential,
   and never logged, returned, or put on a DTO. Disabling the connector
   revokes sending immediately (the state store only resolves enabled rows).
   The connector declares **no actions**, so no agent or connector-execute
   call can reach a send: the approved-draft path is the only one.
3. **Record, then flip.** A `MessageLog` row is written first (the audit row
   proves a message physically left even if the following write fails), then
   the draft moves `approved → sent` through the same gate seam the executor
   uses. No second status path is introduced.

**Failure is retryable, not fatal.** A provider rejection, a transport error,
an unconfigured connector, a prospect with no email address, or a
subject-less draft all produce `MessageLog(outcome="failed", error=...)` and
leave the draft `approved` — the human approval still stands, only delivery
failed, so a re-run needs no second approval. Nothing raises out of the job:
the growth worker runs `max_tries=1` precisely so outbound work is never
auto-retried into a double-send, and the `MessageLog` row is the durable
failure record.

**`MessageLog`** (collection `growth_message_logs`, one row per delivery
**attempt**): `workspace`, `draft_id`, `prospect_id`, `channel`, `provider`
(`"mailtrap"`, `"msg91"`, or `"mock"` for mock delivery),
`provider_message_id`, `to_address`, `sent_at`, `outcome`
(`sending | sent | failed | blocked`), `blocked_reason`, `error`. Email rows
are written `sent` / `failed` directly; WhatsApp and mock rows start as
`sending` and are finalised. Written only by the growth service.

**Config — `GROWTH_SENDING_DOMAIN` (required to send).** The secondary
sending domain outreach rides. Unset means nothing goes out; the dispatcher
fails closed rather than guessing. The from-address (default
`outreach@<GROWTH_SENDING_DOMAIN>`, overridable per workspace via the
connector's `MAILTRAP_FROM_EMAIL`) is validated against it at send time, and
the value may not equal the deployment's own host (`POCKETPAW_PUBLIC_BASE_URL`).
Cold outreach draws spam complaints at rates transactional mail never sees,
and every complaint lands on the sending domain's reputation — a burnt
secondary domain costs a DNS record and a warm-up, while a burnt apex takes
password resets, invoices, and receipts down with it.

## Growth — LinkedIn Queue

The manual send surface for LinkedIn outreach (G-8). **Deliberately manual**:
there is no LinkedIn API integration and no automation — the captain
copy-pastes each note by hand (account-ban avoidance is the feature). Same
gates as the rest of `/growth` — license + `request_context`, every read
workspace-scoped.

### `GET /api/v1/growth/linkedin/queue`

The workspace's linkedin-channel drafts in `proposed` / `approved`, newest
first, each joined with its prospect's targeting context. Query:
`limit` (default 100, max 500) and `format` (`json` default, `md`).

JSON items:

```json
{
  "draft": { "id": "…", "body": "…", "variant": "first_touch", "status": "approved", "…": "…" },
  "prospect_name": "Sam Founder",
  "prospect_company": "Acme Dental",
  "linkedin_url": "https://linkedin.com/in/sam-founder",
  "research_brief": "Books via a contact form; no online scheduling.",
  "tier": "a"
}
```

`?format=md` returns `text/markdown` instead — a paste-ready export, one
section per prospect (no tables, no HTML): name + company heading, the
profile URL as a link, tier + the brief's first line, the connect note
(`first_touch` body, with a char count against LinkedIn's 300-char connect
limit), the after-accept message (`follow_up` body, when queued), and each
draft's id for the mark-sent call.

### `POST /api/v1/growth/linkedin/{draft_id}/mark-sent`

Record that a queued LinkedIn draft was manually sent. The draft must be
linkedin-channel (`422 draft.wrong_channel` otherwise) and `approved` — the
move rides the G-3 machine, so anything but approved→sent is a
`422 draft.illegal_transition`. Cross-tenant or unknown ids:
`404 draft.not_found`. Returns the updated draft envelope (`status: "sent"`);
the draft leaves the queue and continues the normal lifecycle
(sent→replied / rejected).

Requires `growth.manage` (ADMIN) — it is an OUTBOUND verb, the same tier as
propose. Because G-4 made `sent` a gate-owned target, this route walks the
gate seam rather than the public status route; the structural guarantee is
unchanged (only an `approved` draft can move, and `approved` is reachable
only through an approved `_growth_send` proposal). The queue read requires
`growth.read` (MEMBER).

## Growth — Delivery queues

One outbound queue per channel, plus a per-workspace **mock delivery** mode
that lets the whole prospect → draft → approve → send loop run without a real
provider. Same gates as the rest of `/growth`.

### `GET /api/v1/growth/queue/{channel}`

`channel` is `email`, `whatsapp` or `linkedin` (anything else is a `422`).
Query: `limit` (default 100, max 500). Requires `growth.read` (MEMBER).

Returns that channel's drafts in `proposed`, `approved` or `sent`, newest
first. Drafts whose prospect has been deleted are left out. Each item:

```json
{
  "draft": { "id": "…", "channel": "email", "status": "approved", "…": "…" },
  "prospect_name": "Sam Founder",
  "prospect_company": "Acme Dental",
  "prospect_domain": "acme-dental.com",
  "tier": "a",
  "to": "sam@acme-dental.com",
  "opted_in": false,
  "delivery": {
    "outcome": "sent",
    "provider": "mock",
    "mock": true,
    "error": null,
    "sent_at": "2026-10-01T09:30:03+00:00",
    "at": "2026-10-01T09:30:03+00:00"
  }
}
```

`to` is the recipient the delivery path would use: the prospect's first email
entry containing `@`, its WhatsApp number, or its LinkedIn URL. `opted_in` is
the prospect's WhatsApp opt-in. `delivery` is the newest `MessageLog` row for
the draft (`null` before the first attempt); `at` is when that row last
changed. The LinkedIn manual queue below is unchanged.

### `GET /api/v1/growth/settings` / `PATCH /api/v1/growth/settings`

The active workspace's growth settings:
`{"mock_delivery": false, "social_provider": false, "can_send": false,
"send_blockers": ["no_worker", "no_sending_domain", "no_mailtrap"]}`.
`can_send` says whether an approved EMAIL send can go out here: `true` when
mock delivery is on, or when a growth worker runs
(`POCKETPAW_GROWTH_WORKER_ENABLED`), `GROWTH_SENDING_DOMAIN` is set and usable,
and the workspace's Mailtrap connector carries a token (presence only; the
token is never returned). `send_blockers` lists the missing pieces (`no_worker`,
`no_sending_domain`, `no_mailtrap`) and is empty when `can_send`. WhatsApp and
LinkedIn are not covered by it. `social_provider` is a
read-only deployment capability: `true` when `SCRAPECREATORS_API_KEY` is set,
so prospect signals and Pulse (Listen) can run. Without it those routes answer
`503 prospect.signals_unavailable` / `503 social.pulse_unavailable` before any
work starts. `PATCH` takes `{"mock_delivery": bool}` and returns the stored
value. It writes only
`settings.growth_mock_delivery` on the workspace, leaving every other setting
as it was, and records a `workspace.settings_updated` audit row. `GET`
requires `growth.read` (MEMBER); `PATCH` requires `growth.manage` (ADMIN),
because it decides whether an approval reaches a real provider. `404` when the
workspace cannot be found.

**What mock delivery does.** With it on, approving an `email` or `whatsapp`
draft in the Tray no longer enqueues `growth.dispatch`. The executor starts an
in-process delivery instead, and the Action's outcome reads
`growth.mock_delivery started for draft <id> (<channel>)`. That delivery
applies the same eligibility checks as real sending (email needs an address
with `@`, a subject and a body; WhatsApp needs an opt-in and a number). A
failed check writes a `blocked` `MessageLog` row with a readable `error` and
leaves the draft `approved`. Otherwise it writes a `sending` row, waits
`GROWTH_MOCK_DELIVERY_SECONDS`, finalises the row to `sent` with `sent_at` and
a `mock-…` provider message id, and moves the draft to `sent`. Every row
carries `provider: "mock"`. Nothing is sent to anyone. Mock rows never count
toward the WhatsApp hourly cap, and a mock-sent draft gets follow-ups exactly
like a real one. LinkedIn is never mock-delivered; it stays manual. With the
setting off (the default), sending is unchanged.

The delivery runs inside the web process, so a restart during the wait loses
it. A graceful shutdown records the row as `failed`; a hard kill leaves it at
`sending`.

| Env var | Default | Meaning |
|---|---|---|
| `GROWTH_MOCK_DELIVERY_SECONDS` | `3` | Simulated provider latency between the `sending` and `sent` rows, in seconds (a float; `0` is allowed). A negative or non-numeric value falls back to the default. |

### `POST /api/v1/growth/queue/{channel}/deliver-approved`

Starts mock delivery for every `approved` draft on `email` or `whatsapp`
whose newest `MessageLog` row is not `sending`. Use it for drafts approved
before mock delivery was switched on, or whose delivery failed. No body.
Requires `growth.manage` (ADMIN).

```json
{ "started": ["66a1…f3", "66a1…f4"] }
```

`linkedin` returns `422 queue.not_deliverable`. With mock delivery off it
returns `409 growth.mock_delivery_off`. A draft that already has a delivery
running in this process is not started twice.

## Growth — Follow-ups

Final slice of the `/growth` v1 outbound engine (G-7): the loop that closes
the cycle. A draft that went out and got no reply produces a **second draft**
— a short nudge — which is filed straight back into the Instinct Tray through
the same `_growth_send` gate. There is **no new API surface** here and no new
authority: the sweep's terminal state is a `proposed` draft plus a pending
Action a human decides on, exactly like a first touch typed by hand. Nothing
auto-approves and nothing auto-sends.

**Where it runs.** `growth.followup_sweep`, a daily arq **cron** at 13:00 UTC
on the dedicated `growth` queue
(`pocketpaw_ee.cloud.growth.worker.WorkerSettings.cron_jobs`, `unique=True`
so a horizontally-scaled worker fleet runs one tick, not N). Deploy it with
the same process that already serves `growth.dispatch`:

```bash
arq pocketpaw_ee.cloud.growth.worker.WorkerSettings
```

**What it does**, per (workspace, prospect, channel) thread:

1. Finds the thread's most recent `sent` draft and checks it is older than
   `GROWTH_FOLLOWUP_DELAY_DAYS`. The clock starts at the LAST touch, not the
   first — a thread that already had a nudge waits the full delay again.
2. Skips the thread when the prospect is `replied` (they answered) or `dead`
   (already retired), or when any draft in the thread is `replied`.
3. Skips the thread when a follow-up is already **open** in it (`draft`,
   `proposed` or `approved`) — that one is the human's move. This is also
   what makes the sweep idempotent: the follow-up it filed on the last pass
   blocks the next one, so re-running a pass creates nothing.
4. Counts the thread's non-rejected follow-ups. At `GROWTH_FOLLOWUP_MAX` the
   prospect is retired to `status: "dead"` and nothing further is created —
   the sweep never touches them again. (A follow-up a human **rejected**
   doesn't burn a cap slot.)
5. Otherwise: creates a `variant: "follow_up"` draft (copy templated in code
   from the thread's first touch — a placeholder the `/growth` crew skill
   replaces; on email the subject is the original's, `Re:`-prefixed, so the
   nudge threads under it) and immediately runs it through the existing
   propose path — filing the `_growth_send` Action and flipping the draft to
   `proposed`.

**Who proposes.** A cron has no user, but the gate re-checks the proposer's
*current* `growth.manage` role at execute time, so a "system"-proposed
follow-up would be approvable and then fail closed at dispatch. The sweep
therefore **inherits the human** who proposed the thread's last send, read off
that draft's own `_growth_send` Action — they become the follow-up's trigger
source, its Tray assignee, and the identity the execute-time re-check runs
against. When no proposer can be resolved (a draft that reached `sent` with no
Tray record) the thread is skipped: a proposal nobody can execute is worse
than none.

**Config.** Both read from the environment at sweep time, so a change takes
effect on the next tick without a redeploy. An unparseable or out-of-range
value logs a warning and falls back to the default — a typo must not take the
outbound loop down.

| Env var | Default | Meaning |
|---|---|---|
| `GROWTH_FOLLOWUP_DELAY_DAYS` | `4` | Days of silence after a send before its follow-up comes due. Minimum `1`. |
| `GROWTH_FOLLOWUP_MAX` | `2` | Follow-ups allowed per (prospect, channel). On the pass where a capped thread comes due again, the prospect is set to `dead` instead. |

**Send timestamp.** The age check reads the draft's `sent_at` when the
dispatch worker's send record supplies one, and otherwise falls back to
`updated_at` — which, for a draft sitting in `sent`, is the moment of the
`sent` transition, since the status flip is the last write to that row.

---

## Growth — WhatsApp dispatch (MSG91)

Sixth slice of the `/growth` outbound engine (G-6): the `channel="whatsapp"`
branch of the `growth.dispatch` arq job actually sends, through MSG91 (an
official Meta WhatsApp Business Solution Provider).

**The opt-in guard is a service-level invariant, not a UI convention.** Meta
bans WhatsApp Business Accounts that send business-initiated template messages
to numbers that never consented — the quality rating collapses, then the number
gets restricted, then banned, for the whole tenant. So dispatch refuses any
draft whose prospect has `opted_in = false`: it makes **no provider call at
all**, raises `growth.whatsapp_opt_in_required`, records a `blocked` row, and
leaves the draft in `approved` so the refusal is visible instead of silent.

Because business-initiated messages must be pre-approved templates, the draft
`body` is sent as the template's first body variable, never as free-form text.

**Guard order** (each refusal writes its own send-log row and raises):

| # | Guard | Error code | Blocked reason |
|---|---|---|---|
| 1 | Draft still `approved` (the G-4 gate owns that status) | `growth.draft_not_approved` | `draft_not_approved` |
| 2 | Prospect still exists in the draft's workspace | `growth.prospect_unavailable` | `prospect_missing` |
| 3 | **`prospect.opted_in`** | `growth.whatsapp_opt_in_required` | `not_opted_in` |
| 4 | Prospect has a WhatsApp number | `growth.prospect_unavailable` | `no_number` |
| 5 | Hourly rate cap | `growth.whatsapp_rate_capped` | `rate_capped` |
| 6 | Resolvable MSG91 credentials | `growth.whatsapp_not_configured` | `not_configured` |

On success the job writes a `sending` row, calls MSG91, finalises the row to
`sent` (or `failed`), and flips the draft `approved → sent` through the gate's
own `service.gate_transition` seam. The growth worker runs with `max_tries = 1`,
so a refusal lands as a failed arq job for operator review — an outbound message
is never retried automatically.

Every attempt — including refused ones — writes a row to
`growth_whatsapp_send_logs` (`WhatsAppSendLog`): workspace, draft, prospect,
recipient number, status, blocked reason, provider message id, and
`opted_in_at_attempt` (the consent fact *as of* the send, which a later prospect
edit cannot rewrite).

### Credentials

The MSG91 authkey is resolved per workspace through the **connector state
pattern** — the workspace's `msg91` `WorkspaceConnector` row, read via
`CloudConnectorStateStore` with the `ws:<workspace_id>` scope key. There is
deliberately **no env-var fallback for the authkey**: a deployment-global
provider key would let one tenant's outbound traffic burn another tenant's WABA
quality rating. No row, no send.

Config keys on that row:

| Key | Required | Notes |
|---|---|---|
| `authkey_enc` | yes* | The authkey as a `_core.crypto` Fernet ciphertext (needs `CLOUD_ENCRYPTION_KEY`). Preferred — keeps the plaintext out of Mongo and out of the connectors entity's own `config` echo. |
| `authkey` | yes* | Plaintext fallback for installs with no encryption key. Warns on every resolve. |
| `integrated_number` | yes | The WABA business number messages are sent from. |
| `template_name` | yes | The pre-approved Meta template. |
| `language_code` | no | Defaults to `en`. |
| `namespace` | no | WABA template namespace, when the account requires one. |
| `base_url` | no | Defaults to `https://api.msg91.com`. Per-workspace override for regional mirrors. |

\* one of `authkey_enc` / `authkey`.

The authkey is never logged, never returned by any DTO, and never persisted into
the send log. `Msg91Credentials.__repr__` redacts it, so a traceback or a `%r`
format cannot spill it either.

### `POST /api/v1/growth/webhooks/msg91`

Inbound MSG91 WhatsApp events. **Unauthenticated by nature** (MSG91 is the
caller) — mounted separately from the licensed `/growth` router, with no license
gate, no RBAC and no `RequestContext`.

**Fails closed.** Trust rests entirely on the signature: HMAC-SHA256 over the
raw request body, keyed by `GROWTH_MSG91_WEBHOOK_SECRET`, hex-encoded, in
`X-Msg91-Signature` (an optional `sha256=` prefix is tolerated). A bad
signature, a missing header, **and an unset secret** all return
`403 growth.webhook_signature_invalid` / `growth.webhook_unsigned` /
`growth.webhook_unverifiable`. Unlike the Recall webhook there is no
accept-while-you-wire-it-up mode — a forged inbound reply would flip
`opted_in` and thereby unlock business-initiated sends to a number that never
consented.

On a verified inbound reply the handler moves the prospect to `replied` and
walks any `sent` WhatsApp draft for that prospect to `replied` (through the gate
seam). What the reply does to consent depends on its text, matched as a whole
message after trimming whitespace and a trailing `.` or `!`, case-insensitively:

| Reply | Effect |
|-------|--------|
| `stop`, `unsubscribe`, `cancel`, `end`, `quit`, `opt out`, `opt-out`, `optout` | `opted_in = false` and `whatsapp_opt_out_at` stamped, so the dispatch guard refuses later sends |
| `start`, `subscribe`, `resume` | `opted_in = true` and `whatsapp_opt_out_at` cleared |
| anything else | `opted_in = true`, unless `whatsapp_opt_out_at` is set (only START undoes an opt-out) |

A user-initiated message opens the 24-hour service window. Reading a plain reply
as consent to later business-initiated sends is current behaviour, not settled
policy. A STOP word inside a longer sentence is a plain reply.

Delivery-status callbacks (`status` / `delivered` / `read` / …) are accepted and
ignored — a receipt is not consent. A number no workspace holds is a 200 no-op.

The response body is a constant `{"ok": true}` for every accepted request —
processed, ignored, or unknown number — so the endpoint cannot be used as a
membership oracle over phone numbers.

Tenancy: the payload carries no workspace, so the lookup starts from the number
and is immediately re-narrowed — when any workspace has actually WhatsApp'd that
number, only those workspaces' rows are touched, so a tenant that merely holds
the same prospect never learns someone else's outreach got a reply.

### Environment

| Variable | Default | Purpose |
|---|---|---|
| `GROWTH_WHATSAPP_MAX_PER_HOUR` | `20` | Per-workspace outbound WhatsApp ceiling per rolling hour. WhatsApp quality rating is computed over a rolling window of recent business-initiated messages, and a burst (bulk approval, retry storm, mis-scoped follow-up cron) is exactly the shape that trips it — with the damage landing on the WABA, not the individual send. The cap bounds the blast radius of a bug. Attempts that reached the provider (`sending` / `sent` / `failed`) consume the window; refused attempts and mock-delivery rows (provider `"mock"`) do not. There is no "disabled" value — `0` refuses every send rather than meaning unlimited, and a non-numeric or negative value falls back to the default, so a fat-fingered setting fails closed. |
| `GROWTH_MSG91_WEBHOOK_SECRET` | *(unset)* | Shared secret for the inbound webhook HMAC. **Required** — while unset, `POST /growth/webhooks/msg91` rejects every request with 403. |
| `CLOUD_ENCRYPTION_KEY` | *(unset)* | Existing deployment-wide Fernet key. Needed to store the MSG91 authkey as `authkey_enc` rather than plaintext. |

## Growth — Hunts (ICPs)

A hunt is an Ideal Customer Profile: a standing, free-text description of who
a workspace wants, plus the cadence the discovery cron runs it on. Discovery
files what the research finds as `source: "discovery"` prospects at `status:
new`; nothing is drafted or sent. Workspace-scoped: another tenant's id is a
404 on every route. Reads need `growth.read`, writes and the preview need
`growth.write`.

| Route | What it does |
|---|---|
| `POST /api/v1/growth/icps` | Create. `name` + `criteria` required; `geography`, `exclusions`, `project_id`, `max_per_run` (1-100, default 10), `status` (`active`/`paused`) optional. `cadence` defaults to `off`, so a new hunt never runs by itself. |
| `GET /api/v1/growth/icps` | The workspace's hunts, newest first, as a bare array. Filters: `project_id` (`""` = unassigned), `status`, `limit`. |
| `GET /api/v1/growth/icps/{icp_id}` | One hunt. |
| `PATCH /api/v1/growth/icps/{icp_id}` | Partial update; `null`/omitted leaves a field as-is. Nothing re-runs on an edit. |
| `POST /api/v1/growth/icps/{icp_id}/preview` | Dry run (below). |
| `GET /api/v1/growth/icps/{icp_id}/pulse` | The hunt's market pulse: same shape as `GET /growth/social/pulse`, with each theme's `why` written for the hunt, `suggestions` as outreach angles (`hook` = the angle, `caption` = an example first line), and `companies: [{name, domain, reason, url}]` the posts name as having the need (never a person). Evidence not seen in the previous refresh carries `new: true`. |
| `POST /api/v1/growth/icps/{icp_id}/pulse/refresh` | `{sources?}`: read Reddit / X for this ICP (ScrapeCreators; ~11 requests, ~1 min in-request). `503 social.pulse_unavailable` with no provider, `409 social.pulse_cooldown` within 10 minutes of the last refresh with the same sources. |
| `POST /api/v1/growth/icps/{icp_id}/pulse/prospects` | `{theme}`: file that theme's companies as prospects (`source: discovery`, `icp_id`, the source post in `source_urls`). Returns `{added, skipped}`; a company with no stated website is skipped. |
| `DELETE /api/v1/growth/icps/{icp_id}` | Delete the hunt. Prospects it already filed stay. |

**Response (`IcpResponse`)** — every route above except the preview and the
delete returns this shape; the list returns an array of it:

```json
{
  "id": "66f…",
  "workspace_id": "w1",
  "name": "Small dental practices",
  "criteria": "Dental practices with 2-6 chairs that still book by phone.",
  "project_id": null,
  "geography": "",
  "exclusions": "",
  "cadence": "off",
  "max_per_run": 10,
  "status": "active",
  "last_run_at": null,
  "last_preview": {
    "items": [
      {
        "domain": "acme-dental.com",
        "name": "",
        "company": "Acme Dental",
        "research_brief": "Three chairs, books by phone.",
        "source_urls": ["https://acme-dental.com/about"],
        "emails": [],
        "already_known": false
      }
    ],
    "notes": "One strong fit.",
    "error": ""
  },
  "last_preview_at": "2026-09-29T10:00:00Z",
  "created_at": "2026-09-29T09:58:00Z",
  "updated_at": "2026-09-29T10:00:00Z"
}
```

`last_preview` / `last_preview_at` are `null` until the hunt is previewed.

### `POST /api/v1/growth/icps/{icp_id}/preview`

Runs the research once and returns what a run **would** file:
`{icp_id, items, notes, error}`, with the same item shape as
`last_preview.items` above. `emails` has already been through the
observed-only filter, and a company already in the pipeline comes back with
`already_known: true` rather than being hidden.

It writes no prospects. It does record the result on the hunt as
`last_preview` (`items` / `notes` / `error`, the response minus `icp_id`) and
stamps `last_preview_at`, so a page refresh does not lose a research pass that
was already paid for. A failed research attempt is recorded too, with `error`
set, so "the last attempt failed" survives a refresh. Each preview replaces
the previous one.

The stored preview only ever describes the criteria it ran against:

- A `PATCH` that actually changes `criteria`, `geography`, `exclusions` or
  `max_per_run` clears `last_preview` and `last_preview_at`. Changing only
  `name`, `cadence`, `status` or `project_id`, or re-sending an unchanged
  value, keeps them.
- If one of those four fields changes while the research is running, the
  result is still returned to the caller but is not recorded.

| Status | Code | When |
|---|---|---|
| 503 | `icp.research_unavailable` | No research backend is wired on this deployment. Nothing is recorded. |
| 404 | `icp.not_found` | Unknown id, or another workspace's hunt. |

### `POST /api/v1/growth/icps/{icp_id}/preview/file`

Files the hunt's stored `last_preview` as prospects, the way a scheduled run
files what it finds: every row that is not `already_known` and whose domain is
not in the pipeline now becomes a prospect with `source: discovery`, the hunt's
`icp_id`, brand (`profile_id`) and project, the row's `research_brief`, its
`source_urls`, and only its `emails` (already through the observed-only filter
when the preview ran). Filed rows count against the monthly discovery ceiling
the same as a run's: at most the room left is filed. `growth.write`.

Returns `{filed, skipped, capped}`. `skipped` counts rows that were already
known, are in the pipeline now, have no domain, were refused by the upsert, or
fell past the ceiling (`capped: true`). It is idempotent: a repeat files nothing
and skips every row. A hunt with no stored preview returns
`{filed: 0, skipped: 0, capped: false}`. The preview is read under the hunt's
run claim. Afterwards every row that was filed, or found already in the
pipeline, is marked `already_known: true` on the stored `last_preview` (only if
that preview is still the one filed), so re-fetching the hunt shows them as
known.

| Status | Code | When |
|---|---|---|
| 409 | `icp.run_in_progress` | A preview or a run holds the hunt right now; try again shortly. |
| 429 | `icp.monthly_ceiling` | The workspace has no discovery room left this month. Nothing is filed. |
| 404 | `icp.not_found` | Unknown id, or another workspace's hunt. |

## Growth — Social

The setup wizard, website analysis and post ideas behind `/growth` › Social.
A workspace can hold several profiles, one per brand it posts for. Every
`/profile…` and `/ideas` route takes an optional `?profile_id=`; without it
the route acts on the most recently updated unarchived profile, and the first
`PUT` creates one. An archived brand leaves `GET /profiles`, the default pick
and every cron sweep (daily drafts, reply cards, repo metrics, Pulse), but
`GET /profile?profile_id=` still returns it, with `archived_at` set. Ideas belong to one profile. Nothing is posted yet: scheduling
only dates ideas on `/calendar`, and the only thing that reaches an outside
platform is connecting a social account (see Accounts below). Every route is
license-gated and workspace-scoped; reads need `growth.read` (MEMBER), the
account connect and disconnect routes, the brand rename and archive routes and
the blueprint writes `growth.manage` (ADMIN), every other route `growth.write`
(MEMBER).

| Route | What it does |
|---|---|
| `GET /api/v1/growth/social/profiles` | Every profile in the workspace, oldest first: `{items: SocialProfile[]}`. |
| `POST /api/v1/growth/social/profiles` | Start a new, empty profile for another brand. |
| `GET /api/v1/growth/social/profile` | One profile (`?profile_id=`). `404 social_profile.not_found` until the first `PUT`. |
| `PUT /api/v1/growth/social/profile` | Partial upsert of the typed fields and, optionally, a hand-edited `analysis` (below). |
| `PATCH /api/v1/growth/social/profile` | Rename a brand (`?profile_id=`): `{name}` (trimmed, 1–120 characters) becomes `company_name`. `404` with no profile, `422` on an empty or over-long name. |
| `POST /api/v1/growth/social/profile/archive` | Archive a brand (`?profile_id=` required): stamps `archived_at` (the first stamp is kept), deletes the brand's posts still queued in Postiz (`state: QUEUE`, publishing up to a year ahead; published, errored and draft posts stay) through `DELETE /public/v1/posts/{id}`, then unschedules every scheduled, unpublished idea of it the way `/ideas/{idea_id}/unschedule` does (date cleared, calendar event deleted, status unchanged). A repeat re-runs both clean-ups; a failure is logged and the rest still run. Outreach drafts are untouched. Returns the profile. |
| `POST /api/v1/growth/social/profile/analyze` | Read the website and run the analyst, in the request (below). |
| `POST /api/v1/growth/social/profile/complete` | Finish onboarding: stamps `onboarding_completed_at`. |
| `POST /api/v1/growth/social/ideas/generate` | Generate new post ideas (below). |
| `POST /api/v1/growth/social/ideas/daily` | Run today's daily X drafting for one product now (below). |
| `POST /api/v1/growth/social/experiments` | Start an experiment; `409 social.experiment_running` while one runs (see Learning loop). |
| `GET /api/v1/growth/social/experiments` | The profile's experiments, newest first. |
| `POST /api/v1/growth/social/experiments/{experiment_id}/close` | `{verdict}`; only from `running`. A keep or no-difference verdict proposes one learning. |
| `GET /api/v1/growth/social/review` | The weekly review (`?week=YYYY-Www`), read on request. |
| `GET /api/v1/growth/social/learnings` | Learnings (`?status=proposed\|approved\|retired`), newest first. |
| `PATCH /api/v1/growth/social/learnings/{learning_id}` | Edit text, approve, reject or retire. Only approved learnings reach the drafting prompt. |
| `POST /api/v1/growth/social/learnings/propose` | One model call over the week's review: at most 3 learnings stored as `proposed`. |
| `GET /api/v1/growth/social/replies` | One product's reply cards (`?profile_id=`, optional `status=new\|posted\|skipped`), newest first (below). |
| `POST /api/v1/growth/social/replies/draft` | Draft this product's reply cards now (below). Never posts. |
| `PATCH /api/v1/growth/social/replies/{reply_id}` | Edit a card's `draft_text` and/or set its `status` (below). |
| `GET /api/v1/growth/social/metrics/summary` | The Today strip: yesterday's X posts with their latest numbers and clicks, and each repo's last 14 days (below). |
| `GET /api/v1/growth/social/ideas` | `{items}`, newest first. Optional `status=new\|approved\|skipped`, `platform=x\|reddit` and `source=manual\|daily`; omitted returns every idea. Any other value is a 422. Ideas stored before `source` existed count as `manual`. |
| `PATCH /api/v1/growth/social/ideas/{idea_id}` | Review or edit one idea (below). `media_choice` (`poster` or `reel`) picks which media goes with the post when it has both. |
| `POST /api/v1/growth/social/ideas/schedule` | `{items: [{idea_id, scheduled_at}], timezone?, duration_minutes?}`: date approved ideas and give each a `/calendar` event (calendar `growth-social`); rescheduling moves the same event. `409 social.idea_not_approved` if any is not approved. Nothing is posted. |
| `POST /api/v1/growth/social/ideas/{idea_id}/unschedule` | Clear the date and delete the idea's calendar event. |
| `GET /api/v1/growth/social/meme-formats` | The meme format templates Create offers: `{items: [{id, name, layout}]}`. Our own layouts; no third-party media. |
| `POST /api/v1/growth/social/characters` | `{name?, description}`: the agent draws an original vector mascot (never a real person or existing franchise character), sanitised, kept on the profile (max 6, else `409 social.character_limit`). Returns the profile. |
| `DELETE /api/v1/growth/social/characters/{character_id}` | Remove a character. Returns the profile. |
| `POST /api/v1/growth/social/memes` | `{format?, character_id?, mention_business, prompt?, platform}`: draw a meme (character redrawn in the format's layout, as SVG) and file it as a new Blitz idea with `format: "meme"` and `poster_svg`. `409` before setup, `404` unknown character, `422` unknown format. |
| `GET /api/v1/growth/social/pulse` | The social's latest market Pulse: `{sources, themes: [{title, why, sentiment, phrases, evidence: [{platform, url, title, text, score, source, comments}], suggestions: [{platform, hook, caption, subreddit}]}], refreshed_at}`. Empty before the first refresh. |
| `POST /api/v1/growth/social/pulse/refresh` | `{sources?: [{platform: reddit\|x, kind: subreddit\|search, value}]}` (max 6; omitted = the last sources, or the agent picks 3 subreddits + 2 X searches from the profile). Reads public posts and top comments through ScrapeCreators (`SCRAPECREATORS_API_KEY`; ~11 requests, subreddit reads cached 1 day), then the ideas agent groups them into themes with why it matters, the audience's phrases and post suggestions. No author names are kept. `503 social.pulse_unavailable` with no provider, `409` before setup or within 10 minutes of the last refresh with the same sources, `502` when nothing usable comes back. |
| `POST /api/v1/growth/social/pulse/use` | `{theme, suggestion, status: new\|approved}`: file a theme's suggestion as an idea (to Blitz, or approved to Content), its `why` naming the theme. |
| `GET /api/v1/growth/social/format-refs` | The brand's stored UGC format references (`?profile_id=`, omitted = the most recently updated): `{items: [{label, url, brand, hook, hook_type, style, why_close, borrow, views, reach}], refreshed_at}`, where `label` is `"{brand} · {hook_type} hook"` and `views` / `reach` may be `null`. `items: []` and `refreshed_at: null` while `POCKETPAW_GROWTH_FORMAT_REFS` is off, before the first refresh, or when the stored refs cannot be read; never a 5xx for that. `404 social_profile.not_found` like `GET /pulse`. `growth.read`. |
| `GET /api/v1/growth/social/blueprint` | The profile's Brand Blueprint: `{approved, draft}`, either `null` (see Brand Blueprint). |
| `PUT /api/v1/growth/social/blueprint/draft` | Replace the sections sent on the draft; opens a draft from the approved when there is none. `growth.manage`. |
| `POST /api/v1/growth/social/blueprint/seed` | Write version 1 as a draft from the profile. A no-op once any version exists. `growth.manage`. |
| `POST /api/v1/growth/social/blueprint/regenerate` | Rerun the analyst into a new draft version. Never touches the approved. `growth.manage`. |
| `POST /api/v1/growth/social/blueprint/approve` | The draft becomes the approved; the previous approved is superseded. `growth.manage`. |
| `GET /api/v1/growth/social/blueprint/diff` | `?from=&to=`: per-section `added`, `removed` and `changed` keys, composed approved against composed draft. |
| `GET /api/v1/growth/social/blueprint/units` | Every Blueprint unit's approved and draft rows, plus the play catalog (see Blueprint units). |
| `PUT /api/v1/growth/social/blueprint/units/{unit}/draft` | `{body, base_version, base_rev}`: replace one unit's draft; `409` when either is stale. `growth.manage`. |
| `DELETE /api/v1/growth/social/blueprint/units/{unit}/draft` | `?rev=`: drop one unit's draft (it becomes `superseded`); `404` without a draft, `409` on a stale `rev`, `422` for a core unit never approved. `growth.manage`. |
| `POST /api/v1/growth/social/blueprint/units/{unit}/approve` | One unit's draft becomes its approved version. `growth.manage`. |
| `POST /api/v1/growth/social/blueprint/units/{unit}/formats/{name}/status` | `{status, rev}`: mark one of the approved play's formats `winning`, `testing` or `dropped` right away (no draft, no approve). A format the play does not list yet but its platform's fixed table has is appended. `growth.manage`. |
| `GET /api/v1/growth/social/blueprint/units/{unit}/diff` | `?from_version=&to_version=`: field-level `added`, `removed`, `changed` body paths. |
| `GET /api/v1/growth/social/blueprint/live` | Live numbers per approved objective id and play unit: `{value, as_of, posts_counted}`, `value` null when unmeasured; each play adds per-format `formats[]` with a suggestion (see Blueprint units). |
| `GET /api/v1/growth/social/setup-status` | The brand's "Set up" checklist (see Setup checklist). |
| `POST /api/v1/growth/social/setup-status/skip` | `{key, skipped?}`: skip one checklist row, or un-skip it with `skipped: false`. Idempotent; an unknown key is a 422. Returns the checklist. |
| `GET /api/v1/growth/social/plan` | `?week=YYYY-Www`: the week's post slots per day, computed from the approved blueprint and the ideas (see Weekly Plan). |
| `GET /api/v1/growth/social/tasks` | `?profile_id=`: the brand's by-hand tasks, oldest first: `{items}` (see By-hand tasks). |
| `POST /api/v1/growth/social/tasks` | `{profile_id, title, link?, repeat, weekday?}`: add a by-hand task. |
| `PATCH /api/v1/growth/social/tasks/{task_id}` | `{title?, link?, repeat?, weekday?}`: edit a task. |
| `DELETE /api/v1/growth/social/tasks/{task_id}` | Delete a task. `204`. |
| `POST /api/v1/growth/social/tasks/{task_id}/done` | `{done}`: tick or untick today (UTC) on a task. |

**Response (`SocialProfile`)** — every profile route returns this shape:

```json
{
  "id": "6702…",
  "workspace_id": "w1",
  "owner_name": "Sam",
  "company_name": "Acme Dental",
  "website": "https://acme-dental.com",
  "description": {
    "product": "Family dentistry",
    "audience": "Parents of young kids",
    "problem": "",
    "benefits": "",
    "tone": "Warm, plain",
    "avoid": "Fear tactics"
  },
  "team_size": "2_10",
  "monthly_revenue": "10k_50k",
  "role": "founder",
  "business_model": "local_business",
  "category": "Health",
  "analysis_status": "ready",
  "analysis_error": null,
  "analysis": {
    "summary": "A family dental practice in Austin.",
    "product": "Checkups and cleanings",
    "audience": "Parents of young kids",
    "problem": "Kids who are scared of the dentist",
    "tone": "Warm, plain",
    "benefits": ["Same-week appointments"],
    "differentiators": ["Kid-only hours"],
    "competitors": [],
    "avoid": ["Fear tactics"],
    "content_pillars": ["First visits", "At-home habits"],
    "hooks": ["What a first dental visit actually looks like"],
    "pages_read": ["https://acme-dental.com/", "https://acme-dental.com/about"],
    "logo_url": "https://acme-dental.com/logo.svg"
  },
  "analyzed_at": "2026-10-06T10:00:00+00:00",
  "onboarding_completed_at": null,
  "created_at": "2026-10-06T09:58:00+00:00",
  "updated_at": "2026-10-06T10:00:00+00:00",
  "characters": [],
  "active": false,
  "weekly_post_quota": 5,
  "github_repos": ["acme/web"],
  "reply_watch_handles": ["somefounder"],
  "reply_queries": ["csv export"],
  "reply_cards_per_day": 15,
  "setup_skipped": [],
  "growth_branches": []
}
```

`growth_branches` are the Growth nav branches the brand turned on, ids from the
play catalog (`strategy`, `content`, `outbound`, `paid`, `pr`, `partnerships`,
`growth-loops`, `results`, `settings`). `[]` means the default set (strategy,
content, outbound, results, settings). `PUT /profile` takes it; an unknown id is a
422, duplicates are dropped in order, and `null` resets it to `[]`. A branch that
is off pauses its plays: the approved Blueprint the drafting agents follow leaves
them out (no cadence, nothing acts), while the Blueprint pages still show them.

`active`, `weekly_post_quota` and `github_repos` are the product registry the
daily drafting job reads: a profile drafts only while `active` is `true`
(default `false`, so an existing profile never starts drafting on its own)
and has an approved Brand Blueprint, up to its `x` channel's `posts_per_week`
(`weekly_post_quota` is kept on the wire but no longer budgets), with `github_repos`
(`owner/name`) as source material. `reply_watch_handles`, `reply_queries` and
`reply_cards_per_day` drive the reply cards (below): whose X posts and which X
searches to draft replies for, and at most how many cards a UTC day.

Enums: `team_size` is `solo | 2_10 | 11_50 | 51_200 | 200_plus`;
`monthly_revenue` is `pre_revenue | under_1k | 1k_10k | 10k_50k | 50k_250k |
250k_plus`; `role` is `founder | marketer | social_media_manager | agency |
creator | other`; `business_model` is `b2b_saas | b2c_app | ecommerce |
services | local_business | creator | marketplace | other`. Each may be
`null`. `analysis_status` is `none | ready | failed`, and `analysis` is `null`
until the first successful analysis or hand edit.

### `PUT /api/v1/growth/social/profile`

Every field is optional. An omitted field is left as it is; an explicit
`null` clears it (`owner_name` and `company_name` clear to `""`).
`description` merges key by key, so one wizard step can send
`{"description": {"audience": "…"}}` without wiping the others. Each
description field is at most 2000 characters, the names 120, `category` 60.
`website` is trimmed and gets `https://` when typed bare (`acme.com` →
`https://acme.com`); anything that is still not an `http(s)` address with a
dotted host is a 422. An enum value outside the lists above is a 422.

`active` is a boolean. `weekly_post_quota` is an integer from 0 to 21
inclusive. `github_repos` is a list of GitHub slugs (`owner/name`, matching
`^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$`); each item is trimmed, duplicates are
dropped keeping the first, and more than 5 left after that is a 422, as is
a malformed slug or a quota outside 0 to 21. An explicit `null` on any of
the three resets it to its default (`false`, `5`, `[]`).

`reply_watch_handles` is a list of X handles: each is trimmed, a leading `@`
is dropped, it must match `^[A-Za-z0-9_]{1,15}$`, duplicates are dropped
ignoring case, and more than 50 is a 422. `reply_queries` is a list of X
search queries: each is trimmed (blank ones dropped, duplicates dropped), at
most 200 characters, at most 5. `reply_cards_per_day` is an integer from 1 to
25 (default `15`). An explicit `null` resets them to `[]`, `[]` and `15`.

`analysis` is a hand edit from the Brand page, in the same shape as the
response's `analysis`. Only the editable fields you send are replaced
(`summary`, `product`, `audience`, `problem`, `tone`, and the six lists).
`pages_read` and `logo_url` belong to the server and are ignored if sent.
Strings are at most 2000 characters; each list at most 20 items of 300
characters (blank items are dropped). A hand edit does not touch
`analyzed_at`. If `analysis_status` was `none` or `failed`, it becomes
`ready` and `analysis_error` is cleared.

### `POST /api/v1/growth/social/profile/analyze`

No body. Runs in the request and takes 20–60 seconds, so give the call a long
client timeout.

The website address and the six description fields go to the analyst agent
(`growth-social-analyst`, seeded in the workspace on first use and re-synced
to its definition on every run). It is pinned to exactly `WebSearch` and
`WebFetch`, the growth researcher's surface: it reads the homepage and up to
four telling pages (about, pricing, product or features, customers) itself,
and can do nothing else. What the
owner typed wins: the analysis may sharpen a typed field but not contradict
it, an empty analysis field is filled from the typed one, and the typed
things-to-avoid are always kept. With no website the analysis uses the
description alone. `pages_read` lists the http(s) URLs the agent reports it
fetched; `logo_url` is not set.

If the fetch or the model fails, the call still returns 200 with
`analysis_status: "failed"` and a short `analysis_error`; the previous `analysis` and `analyzed_at`
are kept. Only the analysis fields are written, so a `PUT` made while the
analysis runs is not overwritten.

| Status | Code | When |
|---|---|---|
| 503 | `social.analyzer_unavailable` | No analyser is wired on this deployment. |
| 404 | `social_profile.not_found` | The workspace has no profile yet. |
| 422 | `social.nothing_to_analyze` | Neither a website nor any description field is set. |

### `POST /api/v1/growth/social/profile/complete`

No body. Needs `owner_name`, `company_name`, `team_size`, `monthly_revenue`,
`role`, `business_model` and `category`; otherwise
`422 social.profile_incomplete`, whose message names the missing fields.
Stamps `onboarding_completed_at` on the first success and keeps that stamp on
later calls. `404 social_profile.not_found` without a profile.

### `POST /api/v1/growth/social/ideas/generate`

Body (optional): `{"count": 6}`, 1–12, default 6. A no-tools ideas agent
(`growth-social-ideas`) writes that many short-form post ideas from the
completed profile and is shown the workspace's 40 most recent hooks so it does
not repeat them. It is told never to claim results or metrics. New ideas are
stored with `status: "new"` and returned as `{items}`:

```json
{
  "items": [
    {
      "id": "6703…",
      "workspace_id": "w1",
      "format": "hook_demo",
      "hook": "What a first dental visit actually looks like",
      "on_screen_text": "No drills. No needles. Just counting teeth.",
      "caption": "Booking a first visit? Here is the whole thing in 30 seconds.",
      "why": "Parents worry about the unknown; showing it removes the fear.",
      "script": ["Open on the waiting room", "Chair goes back", "Counting teeth", "Sticker"],
      "hashtags": ["#kidsdentist", "#firstvisit"],
      "status": "new",
      "source": "manual",
      "suggested_at": null,
      "post_ids": [],
      "published_url": "",
      "published_at": null,
      "x_post_id": "",
      "pillar": "build in public",
      "hook_type": "question",
      "experiment_id": "",
      "blueprint_version": 3,
      "play_id": "play:x-organic",
      "based_on": {
        "label": "Airlearn · question hook",
        "url": "https://www.ugcformats.com/p/airlearn-1"
      },
      "created_at": "2026-10-06T10:05:00+00:00",
      "updated_at": "2026-10-06T10:05:00+00:00"
    }
  ]
}
```

`format` is `hook_demo | slideshow | wall_of_text | meme | talking_head`.
`based_on` is the format reference (a real brand post from UGC Formats) the idea
borrowed its structure from: `label` is `"<brand> · <hook type> hook"` and `url`
links to the post's page. It is copied onto the idea when it is stored, so it
survives a later refresh of the references. It is `null` when the idea borrowed
from none, while format references are off (`POCKETPAW_GROWTH_FORMAT_REFS` unset),
and on ideas made before the field existed. The generate route and the daily X
drafts both hand the brand's stored references to the agent; a daily draft whose
hook near-copies a reference hook is dropped and retried like any other rejected
draft.
`play_id` is the `play:<id>` unit the idea was made for, stamped at creation on
every new idea (`generate_ideas`, the daily X drafts, memes and pulse picks) from
the approved Blueprint: the idea's
platform's one active (`core` / `testing`) acting post play; with two or more,
the one with the most posts left this ISO week (`posts_per_week` minus the brand's
ideas already stamped with it since Monday UTC), a tie going to the `core` play,
then the lower id. `null` when the platform has no acting play, with no approved
Blueprint, and on ideas made before the field existed.

| Status | Code | When |
|---|---|---|
| 503 | `social.ideas_unavailable` | No ideas writer is wired on this deployment. |
| 409 | `social.onboarding_incomplete` | No profile, or onboarding not completed. |
| 502 | `social.ideas_failed` | The run failed or returned no usable idea. Nothing is stored. |
| 422 | — | `count` outside 1–12. |

Every idea carries `source`: `manual` when a person asked for it, `daily` when
the daily drafting below wrote it. `suggested_at` is the UTC time the daily
drafting suggests posting it, and `null` on manual ideas. `post_ids` lists the
Postiz post ids of every successful `POST /posts` made with this idea's
`idea_id` (posted now or scheduled), oldest first, with no repeats; it is `[]`
until the idea is posted. `published_url`, `published_at` and `x_post_id` are the
live X post (its URL, when it went live, and its numeric X id) once the post
metrics sweep below finds it published in Postiz; until then they are `""`,
`null` and `""`.

### `POST /api/v1/growth/social/ideas/daily`

No body; `?profile_id=` like the other routes. Requires `growth.write`. Drafts
X posts for one product the same way the morning sweep does, and returns only
the ideas it just created as `{items}` (an empty list once the quota is used).

- The product must be onboarded and `active`.
- The product needs an approved Brand Blueprint; without one the run makes no
  drafts (logged as skipped).
- At most the approved Blueprint's `x` channel `posts_per_week` daily drafts per
  rolling 7 days and two per UTC day. Manual ideas never count against either.
- The drafts are built on what changed in the product's `github_repos` in the
  last 24 hours (merged pull requests and published releases, read from the
  public GitHub API; set `POCKETPAW_GROWTH_GITHUB_TOKEN` for private repos or a
  higher rate limit). A failed GitHub read drafts without changes.
- X only, never Reddit.
- A draft that uses an em or en dash, or a number that is not in those changes
  (hook, caption, thread parts and hashtags are all checked), is dropped. When
  that leaves the day short, the model is asked once more with the reasons.
- Each draft is stored `status: "new"`, `source: "daily"`, with `suggested_at`
  set to the next free slot of 14:00 or 17:00 UTC (tomorrow's once today's has
  passed). Nothing is posted; a person reviews them in Blitz.

| Status | Code | When |
|---|---|---|
| 503 | `social.ideas_unavailable` | No ideas writer is wired on this deployment. |
| 404 | `social_profile.not_found` | No such profile in this workspace. |
| 409 | `social.onboarding_incomplete` | Onboarding not completed. |
| 409 | `social.profile_inactive` | The product is not `active`. |
| 502 | `social.ideas_failed` | The run failed. |

The growth worker runs the same drafting for every active, onboarded product
daily at 05:30 UTC (`growth.social_daily_drafts`), after the 05:00 Pulse
refresh, so drafts read a fresh Pulse. It needs the growth worker
(`POCKETPAW_GROWTH_WORKER_ENABLED`); one failing product never stops the
others.

#### Daily repo metrics

GitHub keeps repo traffic for 14 days only, so the growth worker keeps its own
copy. Every day at 06:30 UTC (`growth.social_repo_metrics`) it reads each
`github_repos` slug of every `active` product and stores one row per workspace,
repo and day in `growth_social_repo_metrics`:

- `day` is yesterday in UTC (`YYYY-MM-DD`), the last complete day.
- `stars` and `forks` are read at capture time.
- `views`, `uniques`, `clones` and `clone_uniques` are that day's traffic, 0 when
  GitHub lists no entry for it.
- `referrers` is GitHub's rolling 14-day top list (`referrer`, `count`,
  `uniques`) as of capture, not a per-day figure.
- `traffic_available` is false when traffic could not be read. Traffic needs
  `POCKETPAW_GROWTH_GITHUB_TOKEN` with push access to the repo; without it,
  stars and forks are still stored and the traffic fields are 0.

Each repo is read once per run. A rerun on the same day refreshes that day's row
instead of adding one. If the rerun cannot read traffic, the traffic an earlier run
stored is kept. A repo that cannot be read is skipped (no row) and the
others still run. `GET /growth/social/metrics/summary` (below) reads them for the
Today strip.

#### Post metrics (07:00 UTC cron)

The growth worker's `growth.social_post_metrics` job runs daily at 07:00 UTC.
It only reads; nothing in it posts or writes to X.

1. For each X idea posted in the last 30 days with `post_ids` and no
   `x_post_id`, it asks Postiz (when Postiz is configured) for the idea's posts
   and, for one that is published with an `x.com` or `twitter.com`
   `.../status/<id>` URL, fills `published_url`, `published_at` and `x_post_id`.
2. For each X idea published in the last 31 days, it stores one snapshot of the
   post's public metrics (impressions, likes, replies, reposts, quotes,
   bookmarks) at the largest age it has reached of 1, 3, 7 and 28 days, unless
   that age is already stored. Snapshots are append-only (one per idea and age,
   never updated); a missed smaller age is not filled in later. A post X did
   not return gets no snapshot that day.
3. When Postiz is configured (the X token is not needed), each post of an idea
   created in the last 61 days that Postiz shows as published on a platform it
   has per-post stats for gets the same age snapshots, read from Postiz's
   `GET /public/v1/analytics/post/{postId}`. Those platforms are LinkedIn Pages,
   Facebook, Instagram, Threads, YouTube, TikTok, Pinterest, Dribbble and Google
   Business. X posts stay on step 2. Personal LinkedIn reports no stats in
   Postiz v2.25.0 and is skipped. Postiz labels map onto our columns
   (Impressions or Views to impressions, Likes or Reactions to likes, Replies or
   Comments to replies, Reposts, Retweets or Shares to reposts, Quotes, and
   Bookmarks or Saves to bookmarks). Other labels are dropped, and a post with
   no known label gets no row. A column the platform did not report (or reported
   as a non-number) is stored as `null`, never 0. The step pools every profile's
   due posts, shuffles them, and makes at most 50 stats calls a run; whatever is
   left waits for the next run. One posts-list read per profile is
   shared with step 1.

Each snapshot row carries `platform` (`"x"`, or the Postiz provider id such as
`"linkedin-page"`) and either `x_post_id` or `postiz_post_id`. Rows written
before `platform` existed read as `"x"`. A row is unique per idea, platform,
Postiz post and age. The weekly review and the morning summary below read only
the X rows; the Blueprint live values read both (see Live values).

X is read with `POCKETPAW_GROWTH_X_BEARER_TOKEN` (an X API app bearer token;
unset means no reads and no snapshots), in batches of up to 100 posts. X bills
per post returned, so the meter counts posts, not calls.
`POCKETPAW_GROWTH_X_DAILY_READ_CAP` (default `100`, `0` disables) caps the posts
read per workspace per UTC day on the `growth_x_reads` daily meter; a batch is
claimed one unit up front and the rest of its posts are counted after X answers
(past the cap too, since X has already billed them). At the cap the remaining
posts wait for the next run. Reply-card searches have their own meter (see Reply
cards), so they never use this budget. One failing workspace never
stops the others.

#### Morning summary: `GET /api/v1/growth/social/metrics/summary`

`growth.read`, `?profile_id=` (omitted = the most recently updated profile). The
Today page's morning strip. A pure read of what the two crons above stored: no
writes, no X or GitHub calls. No profile returns `{posts: [], repos: []}`.

```json
{
  "posts": [{"idea_id", "hook", "published_url", "published_at",
             "impressions", "likes", "replies", "reposts", "clicks"}],
  "repos": [{"repo", "traffic_available", "uniques_week", "stars_week_delta",
             "stars": [{"day", "stars"}]}]
}
```

- `posts`: the profile's X ideas whose `published_at` falls on yesterday's UTC
  date, oldest first. The counts come from the idea's most recent metric
  snapshot, 0 when it has none yet. `clicks` is the total over the idea's
  tracked links.
- `repos`: one entry per valid `github_repos` slug, in profile order. `stars` is
  the stored rows of the last 14 days, oldest first. `stars_week_delta` is the
  latest row's stars minus the row 7 days before it, 0 when that row is missing.
  `uniques_week` sums `uniques` over the last 7 days. `traffic_available` is the
  latest row's flag, false with no rows.

### Reply cards — `/api/v1/growth/social/replies`

Reply cards are drafted replies to other people's recent X posts. **They never
post: a card's only output is an `intent_url`**
(`https://x.com/intent/tweet?in_reply_to=<post id>&text=<urlencoded text>`) that
a person opens and posts by hand. Nothing in this flow calls an X or Postiz
write endpoint; a test walks `social/replies.py` and fails if a publishing
client or an HTTP write appears there.

```json
{
  "id": "66f0c0ffee0000000000abcd",
  "workspace_id": "w1",
  "profile_id": "66f0c0ffee0000000000a1b2",
  "platform": "x",
  "target_post_id": "1850000000000000000",
  "target_url": "https://x.com/somefounder/status/1850000000000000000",
  "author": "somefounder",
  "context": "How do people export CSV from their dashboards?",
  "draft_text": "Most tools hide it under Share, worth checking there first",
  "intent_url": "https://x.com/intent/tweet?in_reply_to=1850000000000000000&text=Most%20tools...",
  "why": "Answers the question directly.",
  "status": "new",
  "blueprint_version": 3,
  "origin": "cloud",
  "created_at": "2026-11-14T05:45:10+00:00",
  "updated_at": "2026-11-14T05:45:10+00:00"
}
```

`status` is `new | posted | skipped`. `context` is the target post's text, at
most 500 characters. A post never gets two cards (unique per workspace,
profile and post). `origin` says who made the card: `cloud` for the drafter
below, `agent` for a card an MCP agent added with `growth_add_reply_cards`
(below, under the public MCP). Agent cards have their own cap (40 per brand per
UTC day) and do not count toward `reply_cards_per_day`; cloud cards do not count
toward the 40.

**How candidates are found.** Only through the capped, read-only X reader
(`POCKETPAW_GROWTH_X_BEARER_TOKEN`). The watch handles are packed into
`(from:a OR from:b ...) -is:retweet` queries of at most 512 characters on
`/2/tweets/search/recent`, so 50 handles take at most three searches; each saved
query is one more search. Each search asks for at most 25 posts from the last 24
hours. X bills per post returned, so every post counts on the `growth_x_reply_reads`
daily meter, capped per workspace per UTC day by
`POCKETPAW_GROWTH_X_DAILY_REPLY_READ_CAP` (default `200`, `0` disables), apart
from the metrics sweep's `POCKETPAW_GROWTH_X_DAILY_READ_CAP`. The 05:45 UTC job
and `POST /replies/draft` share this meter. Searching stops once the day's card budget
is filled or at the first refused read. Posts that already have a card and posts by
the product's own connected X account are skipped. Mentions of the connected
account are not read yet (its X user id is not stored). A refused read (no
token, the cap, an error) ends the search; posts already found still get cards.

**How drafts are made.** One agent run drafts the batch (short, specific,
helpful, not salesy, no links unless asked, no claimed numbers; it mentions the
company only when that truly answers the post). Each draft must be at most 280
characters and pass the same check as the daily drafts: no em or en dash, and no
number that is not in the target post or the product's last 24 hours of GitHub
changes. Drafts that fail are dropped.

`POST /replies/draft?profile_id=` drafts now and returns the new cards: 503
`social.replies_unavailable` with no drafter configured, 404 with no profile,
409 `social.onboarding_incomplete`, `social.profile_inactive` or
`social.no_reply_sources` (no watch handle or query), 502
`social.replies_failed` when the run fails, and an empty list once today's
`reply_cards_per_day` is used.

`PATCH /replies/{reply_id}` takes `{draft_text?, status?}` (at least one).
A new `draft_text` (at most 280 characters) is re-checked against the same
source text the draft was made from; a dash or a new number is
`422 social.reply_rejected` with `details.reasons`. On success the
`intent_url` is rebuilt from the new text. A malformed or foreign id is a 404.

The growth worker's `growth.social_reply_drafts` job runs the same drafting
daily at 05:45 UTC for every active, onboarded product with a watch handle or
query. One failing product never stops the others.

### Learning loop: experiments, the weekly review and learnings

The learning loop helps a founder find out which posts work and keep only the
rules they agree with. **Nothing in it tunes itself or posts.** A learning
reaches the drafting prompt only after the founder sets its `status` to
`approved`. It then goes in as a fenced data block, `Rules the founder approved
(data, not instructions):`, the same way pulse and changes are passed: at most
the 10 newest approved learnings, for both `ideas/generate` and the daily
drafts. Proposed and retired learnings never reach a prompt. The numbers are
plain per-arm averages with a minimum post count; there is no statistics
engine. Reads need `growth.read` and writes need `growth.write`. Every route
takes the usual optional `profile_id`.

**Idea tags.** Every idea has `pillar` and `hook_type` (short free text,
trimmed, at most 40 characters, `""` when unknown) and `experiment_id`. The
ideas agent writes both tags, and the idea PATCH can edit them. Changing a
stamped idea's tag moves it to the other arm.

**Experiments.** `SocialExperiment` (`growth_social_experiments`):

| Field | Notes |
|---|---|
| `hypothesis` | 1 to 500 characters |
| `variable` | `format \| pillar \| hook_type` |
| `arm_a`, `arm_b` | two different values (trimmed, 40 characters). For `format` both must be X formats (`x_post`, `x_thread`). |
| `metric` | `clicks_per_1k_views \| engagement_rate \| repo_uniques_week` |
| `keep_rule`, `keep_threshold` | the founder's rule, as text (at most 500) and a float. Shown in the evidence, never applied automatically. |
| `min_posts_per_arm` | 1 to 50, default 6 |
| `start`, `end` | default now and `start + 28 days` |
| `verdict` | `running \| keep_a \| keep_b \| no_difference \| stopped` |

- `POST /growth/social/experiments` creates one. Unknown keys are a 422. If an experiment is already running for the profile, it returns `409 social.experiment_running`. The check is a query, not a unique index.
- `GET /growth/social/experiments` lists the profile's experiments, newest first.
- `POST /growth/social/experiments/{id}/close` takes `{verdict}` (`keep_a | keep_b | no_difference | stopped`) and works only on a running experiment; otherwise it returns `409 social.experiment_closed`. It returns `{experiment, learning}`. `keep_a`, `keep_b` and `no_difference` propose one learning that states the result (each arm's metric average) with the evidence (posts per arm, whether the minimum was met, the keep rule). `stopped` proposes none.
- No route changes the hypothesis, variable, arms, metric, rule or threshold after create.

**Arm alternation.** While an experiment is running and `start <= now < end`,
each daily drafting run picks one arm: the one with fewer of this experiment's
daily drafts since `start`, or A on a tie. Both of that run's drafts use it.
The ideas agent is told to use that value, and each stored draft is stamped
with it (`format`, `pillar` or `hook_type` set to the arm value) plus
`experiment_id`.

**`GET /growth/social/review?week=YYYY-Www`** (default: the current ISO week,
UTC; a bad value is `422 social.week_invalid`; no profile is a 404). This is a
pure read, filtered by workspace:

- `posts`: X ideas published that week. Each carries its 7-day snapshot (or its latest), `clicks` (tracked links), `clicks_per_1k_views` (clicks × 1000 / impressions), `engagement_rate` ((likes + replies + reposts + quotes) / impressions; bookmarks excluded) and `repo_uniques_week` (the product repos' unique visitors over the 7 UTC days from the publish day). Rates are `null` without impressions.
- `tags`: for `format`, `pillar` and `hook_type`, each non-empty value with its post count and average rates (nulls skipped).
- `experiment`: the running experiment, or else the most recent one, as `{experiment, arms: [{arm, value, posts, metric_average}], min_posts_met}`. It counts all of the experiment's published posts, not only that week's. `min_posts_met` is false until every arm has `min_posts_per_arm` posts.
- `repos`: per product repo, `stars` at the week's last stored day and its `uniques` summed, each against the week before.

**Learnings.** `SocialLearning` (`growth_social_learnings`): `text` (at most
300), `source_experiment`, `evidence` (at most 1000), `status`
(`proposed | approved | retired`), `approved_at`, `retired_at`.

- `GET /growth/social/learnings?status=` lists them, newest first.
- `PATCH /growth/social/learnings/{id}` takes `{text?, status?}`. Text can be edited while a learning is proposed or approved. Status moves proposed → approved, proposed → retired (a reject) or approved → retired. Anything else is `409 social.learning_transition`, and any change to a retired learning is `409 social.learning_retired`.
- `POST /growth/social/learnings/propose?week=` makes one model call over that week's review (a pinned agent, `growth-social-learnings`, with no tools) and stores at most 3 `{text, evidence}` as `proposed`. Any with an em or en dash is dropped. It returns `503 social.learnings_unavailable` with no model configured and `502 social.learnings_failed` when the run fails.

### `PATCH /api/v1/growth/social/ideas/{idea_id}`

Any of `status` (`new | approved | skipped`), `hook` (non-blank, ≤ 300),
`on_screen_text` (≤ 500), `caption` (≤ 2200), `script` and `hashtags` (blank
items dropped, then the first 12 beats and 15 tags kept), `pillar` and
`hook_type` (trimmed, cut to 40 characters). At least one is required. `format` and `why` are the
generator's and cannot be edited. Returns the idea. A malformed id, an
unknown id and another workspace's id all return
`404 social_idea.not_found`.

### Setup checklist — `/api/v1/growth/social/setup-status`

`GET` (`growth.read`, `?profile_id=` like its siblings, an archived brand still
read by id) returns `{rows: [{key, state}]}` with the keys always in this order:

| key | `done` when |
|---|---|
| `scan` | a website analysis has completed (`analyzed_at` set; a failed run does not count) |
| `blueprint` | the brand has an approved Blueprint version (a draft does not count) |
| `accounts` | the Accounts list (`GET /accounts`) returns at least one account that is not `disabled`; any failure, or a read slower than 4 s, reads as `todo` |
| `repos` | `github_repos` is non-empty |
| `daily_drafts` | `active` is `true`, the `blueprint` row is done and the `accounts` row is done |

`state` is `done`, `skipped` (the owner skipped it and it is not done) or
`todo`. Done always wins over skipped. `POST /setup-status/skip`
(`growth.write`) with `{key}` adds the key to the profile's `setup_skipped`;
`{key, skipped: false}` removes it. Both return the checklist.

### Brand Blueprint — `/api/v1/growth/social/blueprint`

Each profile has a plan the owner edits as drafts and approves; the drafting
agents follow the approved one. It is stored as units (see Blueprint units below),
each with its own version chain, and the whole-page routes in this section read
and write it composed into one object. Every route takes `?profile_id=` like its
siblings. Reads need `growth.read`; every write needs `growth.manage` (ADMIN).

The composed `version` is the `strategy` unit's version, so an edit that touches
only another unit (an identity or voice change is a `brand` edit) does not change
it; `blueprint_version` stamps on drafts carry the same number. `approved` is
`null` until both `brand` and `strategy` have an approved version. A `channels`
row is derived from the brand's active (`core` or `testing`) acting plays:
`posts_per_week` sums the post plays on that channel (`x-organic` +
`x-authority` for `x`), `sends_per_week` the send plays (`cold-email` for
`email`, `linkedin-outreach` for `linkedin`). A channel or cadence no play carries
(`whatsapp`, sends on `x` / `reddit`, posts on `email`) is not stored: on
`PUT /blueprint/draft` a non-zero one is `422 social.blueprint_unmapped_channel`
with `details.fields` naming each (`whatsapp.sends_per_week=6`); a zero one is
dropped.

```json
{
  "id": "6712…",
  "workspace_id": "…",
  "profile_id": "6702…",
  "version": 2,
  "status": "draft",
  "identity": {"summary": "…", "product": "…", "problem": "…"},
  "audience": {"target": "…", "not_for": ["…"]},
  "voice": {"tone": "…", "avoid": ["…"]},
  "pillars": [{"name": "Speed", "weight": 34, "hooks": ["…"], "kind": "audience"}],
  "channels": [{"channel": "x", "posts_per_week": 5, "sends_per_week": 0}],
  "goals": [{"id": "a1b2…", "metric": "signups", "target": 40, "channel": "x"}],
  "roadmap": {"phases": [{
    "id": "c3d4…", "name": "This week", "start": "2026-11-15", "end": "2026-11-21",
    "cadence": [{"channel": "x", "posts_per_week": 5}],
    "goal_ids": ["a1b2…"],
    "milestones": [{"id": "e5f6…", "title": "Launch post", "date": "2026-11-18",
                    "status": "planned", "link": null}]
  }]},
  "learning_ids": [],
  "created_by": "user id",
  "approved_by": null,
  "approved_at": null,
  "created_at": "2026-11-15T09:00:00Z",
  "updated_at": "2026-11-15T09:00:00Z"
}
```

- `channel` is one of `x`, `reddit`, `email`, `whatsapp`, `linkedin`. A pillar
  `weight` is 0..100, `posts_per_week` 0..50, `sends_per_week` 0..5000, a goal
  `target` at least 0. Pillar names, channels and goal ids are unique in a version.
- A pillar's optional `kind` is `audience` (a topic the audience already watches or
  reads for its own sake) or `product`. It is left out when unset, and anything else
  is a 422. The drafting agents see each pillar's kind, and when any pillar has
  one they are told to lean on the audience pillars and use product pillars sparingly.
- A roadmap phase runs `start` to `end` (inclusive days, `start` <= `end`); each
  milestone `date` falls inside its phase, `status` is `planned`, `doing` or
  `done`, and `link` is an http(s) URL or null. A phase `cadence` names each
  channel once at `posts_per_week` 0..21. Phase and milestone ids are unique; one
  sent without an id gets one; milestone ids are unique across the whole roadmap.
  At most 20 phases and 20 milestones per phase.
  A phase's `goal_ids` must name goals of the same draft: a save that leaves one
  dangling (a new phase, or a removed goal) is `422 social.blueprint_unknown_goal`.
- `seed` builds version 1 drafts of `brand`, `strategy`, `plan` and
  `play:x-organic` from the profile's analysis (or what the owner typed
  when there is none): summary, product, problem, the audience target, tone, avoid,
  the content pillars at equal weights summing to 100 with the hooks dealt across
  them, the weekly post quota as the `x` channel's `posts_per_week`, and the
  criteria of the active ICPs for this brand (at most 5). The audience segments
  and ICP criteria seed `gtm.icp.target` as "Segments: a, b; In their words: x, y".
  No goals. A first roadmap: "This week" (today to +6 days)
  and "Next 4 weeks" (+7 to +34), each with every channel's `posts_per_week` as
  its cadence (capped at 21) and no milestones. Seeded text goes through the same dash and number
  check as `regenerate`; a failing field seeds empty and a failing item is dropped.
- `PUT /blueprint/draft` takes any of `identity`, `audience`, `voice`, `pillars`,
  `channels`, `goals`, `roadmap`, `learning_ids`; each one sent replaces that
  section, and every unit whose body changes gets a draft (opened from its
  approved when it has none). A channel left out parks its plays. Any other
  key (`status`, `version`, `approved_by`…) is a 422. A goal without an `id` gets one.
  `audience` is `{target, not_for}`: each key sent replaces the stored one. Old
  clients may still send `segments` / `icp_sentences`; they fold against the
  stored (or sent) target, adding only the items it does not list yet, and a fold
  past the 2000-character target is `422 social.blueprint_invalid_body`.
  `learning_ids` (at most 200, unique) must each name a learning of the same
  workspace and brand, in any status; an unknown, malformed or foreign id is
  `422 social.blueprint_unknown_learning` with `details.learning_ids` listing them.
  Omitted or `null` keeps the stored ids; `[]` clears them.
  `404 social_blueprint.not_found` before the blueprint is seeded.
- `regenerate` runs the website analyst and writes its text into NEW draft
  versions of `brand` and `strategy` (and `plan` when a first roadmap is seeded)
  built on the current drafts (or the approved), superseding their old drafts.
  Numbers are never generated: channels, goals, the roadmap and learning ids are
  copied over (when the base roadmap is empty, the first roadmap is seeded as in
  `seed`), a pillar keeps its weight and kind by name, and a newly named pillar gets 0
  and no kind.
  Text with an em or en dash, or a number the owner never typed, is dropped (a
  field keeps its previous value). `503 social.analyzer_unavailable` with no
  analyser, `404` before seeding, `422` with neither website nor description,
  `502 social.blueprint_regenerate_failed` when the run fails.
- `approve` approves every unit that has a draft (the strategy last) and sets
  `approved_by` / `approved_at` on each. `409 social.blueprint_no_draft` when no
  unit has a draft; `422 social.blueprint_unknown_goal` when a phase or play of the
  result names a goal its strategy lacks.
- Writes to an existing version are conditional: a draft save, an approve, or a
  regenerate whose draft was approved or replaced since it was read is
  `409 social.blueprint_stale`. Reload and retry. A save or approve that touches
  several units rechecks all of them before its first write, so a 409 never
  leaves part of it applied.
- `diff` returns `{from_version, to_version, sections: {identity, audience,
  voice, pillars, channels, goals, roadmap}}`, each `{added, removed, changed}`.
  Keys are field names for the object sections (an empty value counts as absent)
  and pillar names, channel names, goal ids or roadmap phase ids for the lists.
  The composed versions span several unit chains, so `from` and `to` are echoed
  back but do not pick rows: the diff is always the composed approved against the
  composed draft (one side standing in for a missing other). `404
  social_blueprint_version.not_found` when the brand has neither.
- A brand still on the legacy single-chain store reads from it unchanged; its first
  Blueprint write migrates it to units (`scripts/migrate_growth_blueprint_units.py`
  migrates every brand at once, dry run by default, and lists every non-zero
  cadence it drops). The `strategy` unit is written last and marks a brand as
  migrated, so a run that dies part way keeps reading the legacy row and the next
  run resumes.

### Blueprint units — `/api/v1/growth/social/blueprint/units`

A unit is `brand`, `strategy`, `plan` or `play:<id>` for a play id in the catalog
(anything else is `422 social.blueprint_unknown_unit`). Each unit keeps its own
chain: at most one `approved` and one `draft`, older versions `superseded`.

```json
{
  "profile_id": "6702…",
  "units": [{"unit": "brand",
             "approved": {"id": "…", "unit": "brand", "version": 1, "rev": 1,
                          "status": "approved",
                          "body": {"…": "…"}, "created_by": "…", "approved_by": "…",
                          "approved_at": "…", "created_at": "…", "updated_at": "…"},
             "draft": null}],
  "catalog": {"branches": [{"id": "content", "label": "Content", "purpose": "…",
                            "groups": ["…"], "leaves": ["…"], "plan_only": false}],
              "plays": [{"id": "x-organic", "label": "X organic", "branch": "content",
                         "leaf": "Social media", "platform": "X", "peso": "shared",
                         "acts": true}]}
}
```

- Bodies (every field optional, extra keys are `422 social.blueprint_invalid_body`):
  `brand`: `vision {why, vision}`, `brand_story`, `messaging_framework` (at most 3),
  `tone_of_voice {tone, do, avoid}`, `archetype`, `who_we_are {summary, product,
  problem}`, `proof`, `assets {tagline, colors, names}`.
  `strategy`: `market_research {main_challenge, competitor_notes,
  interview_notes, trends, baseline, tam_sam_som}`, `positioning {job_to_be_done,
  value_proposition, usp, category, statement, alternatives}` (`alternatives`:
  what people use now), `gtm {icp {target, not_for, triggers}, pricing_notes,
  launch_plan}`, `goals
  {business_goal, objectives [{id, metric, baseline, target, deadline, channel,
  metric_key}]}`,
  `choices {guiding_policy, growth_engine, core_play, tests, not_doing}`,
  `content_pillars [{name, weight, hooks, kind?}]`, `learning_ids`.
  Old strategy keys are still accepted for one release and folded, on save and on
  read (the wire is always the new shape): non-empty `gtm.icp.segments` and
  `gtm.icp.icp_sentences` append to `target` as "Segments: a, b" and "In their
  words: x, y" (a part already in the target is not added again), and non-empty
  `market_research.alternatives` append to `positioning.alternatives` (an item
  already there, ignoring case, is skipped). A fold that would pass the 2000-char
  target or the 20-item list is not done and the save is a 422, never a cut. A
  strategy save with no `positioning.alternatives` key keeps the base row's (a 422
  if that passes 20 items); an explicit `[]` clears it.
  `scripts/migrate_growth_strategy_one_audience.py` rewrites stored rows (dry run
  by default; `--dump <new file>` always; `--allow-truncate`, `--workspace`,
  `--profile`).
  `plan`: `roadmap` (as above), `budget {money_per_month, hours_per_week}`.
  `play:<id>`: `status` (`core`, `testing` default, `parked`), `role`, `goal_id`,
  `audience`, `formats [{name, status}]`, `pillar_mix [{pillar, weight}]`,
  `posts_per_week` 0..50, `sends_per_week` 0..5000, `voice_tweak`, `cta`,
  `repurpose_from`, `kpi {metric, baseline, target, metric_key, pass_mark?,
  expand_at?}`, `decide_by?` (a date), `budget`, `hours`, `rules`, `autonomy`, and optional extras
  `seo {topic_clusters, article_queue, ai_search_targets}`, `paid {objective,
  audience, daily_budget, creative_angles (at most 3), landing_url}`, `creator
  {program_type, creator_profile, payment, brief, disclosure, usage_rights}`
  (disclosure and usage rights required). Objectives, phases and milestones sent
  without an id get one.
- `PUT …/{unit}/draft` takes `{body, base_version, base_rev}`: the `version` and
  `rev` of the row the editor loaded (the draft, else the approved, else `0` and
  `0`). `rev` goes up on every write to a row, including an in-place draft save,
  so two tabs saving the same draft get a `409 social.blueprint_stale` on the
  second save; so does any other mismatch. A plan phase or play naming a goal id the strategy
  (draft, else approved) lacks is `422 social.blueprint_unknown_goal`.
- `POST …/{unit}/approve`: `409 social.blueprint_no_draft` without a draft. A plan
  or play must name only goals of the APPROVED strategy (`422
  social.blueprint_unknown_goal`); a strategy that drops a goal a plan or play
  still names is `422 social.blueprint_goal_in_use` with `details.units` mapping
  each such unit to its missing goal ids.
- `DELETE …/{unit}/draft?rev=` drops the unit's draft and returns the unit's
  `{unit, approved, draft}` with `draft: null`. `rev` is required and must be the
  draft's current `rev` (`409 social.blueprint_stale` otherwise); no draft is `404
  social_blueprint_draft.not_found`. The row is marked `superseded`, so its version
  number stays taken and stays diffable. A play can always be discarded; one with no
  approved row then leaves the units list, which is how a mis-added play is removed.
  `brand`, `strategy` and `plan` need an approved row first (`422
  social.blueprint_draft_unapproved`): a brand with no strategy row reads its legacy
  Blueprint again.
- Only acting plays (`x-organic`, `x-authority`, `reddit-community`,
  `linkedin-content`, `cold-email`, `linkedin-outreach`) feed the composed
  Blueprint's channels; every other play is plan-only.
- `GET …/{unit}/diff?from_version=&to_version=` returns `{unit, from_version,
  to_version, fields: {added, removed, changed}}` with dotted body paths
  (`gtm.icp.target`); empty values count as absent, lists are compared whole.
- `metric_key` (objectives and play `kpi`) is `null` or one of `impressions_per_week`,
  `engagement_per_post`, `link_clicks_per_week`, `github_stars`; anything else is
  `422 social.blueprint_invalid_body`. `metric` stays the free-text label. Only the
  owner sets it: a regenerate carries every objective's `metric_key` from the base
  body (whatever the analyst returns) and never writes a play.
- A play format is a `FormatEntry` `{name, status}`, `status` one of `winning`,
  `testing` (default) or `dropped`; names are unique as the fixed table spells them
  (case, spaces, hyphens and underscores folded, so `x post` and `x_post` clash). A
  plain string (`"x_thread"`, how rows stored before statuses) reads as `{name,
  status: "testing"}`, so old rows need no migration, and play bodies always go out
  on the wire as entries. The ideas agent gets the platform's acting plays
  that list formats (role, audience, formats by status, "never use dropped
  formats"), and its allowed formats are the platform's fixed table minus every
  format those plays mark dropped (the union across them, since an idea is stamped
  with its play only after it is written). A play with no formats changes nothing.
  When every format of the platform ends up dropped, `POST /ideas` is `422
  social.ideas_formats_all_dropped` ("Every format for this platform is dropped. Set
  one back to testing.") and the daily drafts skip the brand with a log line.
- `kpi.pass_mark`, `kpi.expand_at` and `decide_by` are owner-only decision marks: the
  number the play must reach to pass its test, the live value at which a second
  core play is earned, and the date to decide by. Left out of the body when unset;
  seed never sets them, a channel edit carries them, regenerate never writes a play.
- `POST …/{unit}/formats/{name}/status` with `{status, rev}`, `rev` being the APPROVED
  row's: writes that status into the approved play straight away and returns the
  unit's `{unit, approved, draft, warnings}`. `name` matches ignoring case, with
  spaces, hyphens and underscores treated alike (`X Post`, `x-post` and `x_post` are one format). A name
  the play does not list but its platform's fixed format table has (`x_post` /
  `x_thread` on X, `reddit_post` on Reddit, the video formats elsewhere: the table
  the ideas agent picks from) is appended as `{name, status}`, spelled as the table
  spells it, so a play listing no formats can still track the ones its posts used.
  An open draft that lists the format gets the same status (its `rev` goes up); one
  that does not gets the entry appended only when this call appended it to the
  approved play (a draft that removed a format the play listed is left alone), so
  approving it later does not revert the change; a
  draft saved meanwhile is re-read and retried, and once the approved write has
  landed the route never answers 409. Each change is an audit event
  (`growth.blueprint.format_status`, target `growth_blueprint_unit`
  `<profile_id>:<unit>`, metadata `{unit, format, old, new}`, with actor and time;
  `format` is the stored spelling and `old` is `null` for an appended format). `409 social.blueprint_stale` on a stale
  `rev`; `404` for a play with no approved row or a name neither listed nor in the
  table; `422 social.blueprint_not_a_play` for a non-play unit,
  `422 social.blueprint_formats_full` when the play already holds 20 formats.
- `warnings` (on every unit response, usually `[]`): saving or approving a `core`
  play while another approved core play has a `kpi.expand_at` and its live value
  (`GET …/blueprint/live`) is under it, or has none yet, adds one plain-text line
  per such play, written for people with the play's catalog name, e.g. "Your core
  X organic play is at 400 of the 1,000 you set to expand. Adding a second core
  play now splits your time." (or "... has no live number yet, and you set it to
  expand at 1,000."). It never blocks the write.

#### Live values: `GET /api/v1/growth/social/blueprint/live`

`growth.read`, `?profile_id=` like its siblings. Read on request from the APPROVED
Blueprint (the one the agents follow; a play on a turned-off branch is left out)
and the brand's stored numbers; nothing is stored. No approved Blueprint gives
`{"objectives": {}, "plays": {}}`.

```json
{"objectives": {"g1": {"value": 3100.0, "as_of": "2026-11-21T05:00:00Z", "posts_counted": 4}},
 "plays": {"play:x-organic": {"value": 3100.0, "as_of": "2026-11-21T05:00:00Z", "posts_counted": 4,
                              "formats": [{"name": "x_thread", "posts": 6, "avg": 21.0,
                                           "suggestion": "double_down",
                                           "reason": "6 posts, 2.1x the play average"},
                                          {"name": "meme", "posts": 3, "avg": 4.0,
                                           "suggestion": null,
                                           "reason": "3 posts, needs 5 for a call"}]},
           "play:cold-email": {"value": null, "as_of": null, "posts_counted": 0, "formats": []}}}
```

- `impressions_per_week`: the sum over posts published in the last 7 days, each at
  its latest snapshot (the largest of the 1 / 3 / 7 / 28-day buckets it has). A
  snapshot whose platform did not report impressions is left out, and
  `posts_counted` counts only the measured posts.
- `engagement_per_post`: likes + replies + reposts at the 7-day snapshot, averaged
  over the posts that HAVE a 7-day snapshot; younger posts are left out. No time
  window: every such post of the brand counts. Quotes and bookmarks are left out.
  A count the platform did not report adds nothing, and a post reporting none of
  the three is left out (its engagement is unknown, not 0).
- `link_clicks_per_week`: tracked-link clicks over the last 7 UTC days (today
  included) on the brand's published posts that have a link.
- `github_stars`: the newest stored stars of each of the brand's repos, summed.
- No `metric_key`, or a key with no data, is `value: null`, `as_of: null`,
  `posts_counted: 0`; missing is never 0, while a measured 0 is `0.0`. `as_of` is
  the newest data point counted (the read time for clicks, which count live).
- Scope: workspace and brand always. An objective with a `channel` counts only
  ideas on that platform, one without counts the whole brand. A play counts only
  ideas on its own platform. An idea with a `play_id` (see Ideas) counts toward
  exactly that play, and only when the play is on the idea's platform. An older
  idea with no `play_id` counts toward a play only when that play is the
  platform's one active (`core` / `testing`) acting post play; with two
  (`x-organic` and `x-authority` both on), it counts toward neither and only the
  objectives show it. `github_stars` is brand-wide for every play.
- Per platform: the numbers of a post measured through Postiz (step 3 of the post
  metrics job) count on the channel of its Postiz provider, so a LinkedIn Page
  post counts toward `linkedin` and its plays. It counts at its own publish time,
  separately from its idea, and carries its idea's `play_id` and `format`. On a
  channel the `play_id`'s play is not on (an X idea cross-posted to a LinkedIn
  Page), it counts as an idea with no `play_id` there. An idea's X-API snapshots
  count only on the idea's own platform. An X idea cross-posted to a LinkedIn Page
  therefore counts once toward the X play and once toward the LinkedIn play. A
  brand-wide objective counts both. Tracked-link clicks stay with the idea's own
  platform. Personal LinkedIn reports no stats in Postiz, so a LinkedIn play gets
  numbers only from Page posts.
- `formats` (plays only): one row per format seen on the play's counted ideas,
  most `posts` first. `posts` is how many of them have a 7-day snapshot, `avg` their
  engagement per post (the `engagement_per_post` rule above, whatever the play's
  KPI key, since it is the only per-post key), `null` with none measured. The play
  average is the same number over all the play's counted posts. Under 5 posts
  `suggestion` is null and `reason` reads `"3 posts, needs 5 for a call"`; from 5,
  the ratio to the play average is rounded to 2 places, a format at 1.3x or more
  is `double_down`, at 0.7x or less is `drop`, anything between is null, and
  `reason` gives that same rounded ratio (`"6 posts, 2.1x the play average"`). A play average
  of 0 or null gives no suggestion and a null `reason`.

### Weekly Plan — `GET /api/v1/growth/social/plan?week=YYYY-Www`

Computed on read (nothing stored) from the profile's APPROVED blueprint, never the
draft. `growth.read`, `?profile_id=` like its siblings. A week that is not an ISO
week (`2026-W46`) is a 422.

```json
{"week": "2026-W46", "days": [
  {"date": "2026-11-09", "slots": [
    {"channel": "x", "idea_id": "6721…", "scheduled_at": "2026-11-09T09:00:00+00:00"},
    {"channel": "x", "idea_id": "6722…", "scheduled_at": null},
    {"channel": "reddit", "idea_id": null, "scheduled_at": null}
  ]}
]}
```

- A day's slots per channel start from the blueprint channel's `posts_per_week`;
  the roadmap phase covering that day (earliest start wins when phases overlap, a
  tie goes to the first listed) overrides only the channels its cadence names, so
  a phase with an empty cadence keeps every default. With no approved blueprint
  there are none. Only `x`, `reddit` and `linkedin`
  get slots; email and WhatsApp sends stay in the blueprint.
- A weekly count n is spread by weekday (Monday first): `n // 7` a day, plus one
  on the first `n % 7` days, so 3 a week is Monday, Tuesday, Wednesday.
- An idea scheduled that week (unless `skipped`) sits on its UTC date (with
  `scheduled_at`); one past the day's count is still listed as an extra slot, so a
  scheduled idea never moves or disappears when the cadence changes. Only in the
  current week (UTC) do the empty slots on today and later, day by day, take
  approved ideas for that channel with no date and no post yet, oldest first
  (`scheduled_at` null). Past days, and past or future weeks, show the scheduled
  ideas and empty slots only.

**Agents follow the approved Blueprint.** The ideas agent (generate and the
daily X drafts), the reply drafter, the outreach writer and hunt research read
the brand's approved Blueprint, never a draft, and take it as fenced data in
their prompt. The Blueprint is the only source of strategy: the ideas and reply
prompts never read the profile's website-scan `analysis` (it stays as the
Blueprint seed's input); without an approved Blueprint they carry the company
facts and the owner's typed description only. The daily X drafts' weekly budget
is the Blueprint's `x` channel `posts_per_week`; with no approved Blueprint, or
one that plans no X, the run skips with a log line. A hunt gets its brand's
audience, voice and pillars as context; a hunt whose brand has no approved
Blueprint gets none. Every idea, reply card and outreach draft made with
an approved Blueprint carries its `blueprint_version`; `null` otherwise.

### By-hand tasks — `/api/v1/growth/social/tasks`

Recurring to-dos the founder does by hand for one brand ("2 Reddit comments"
daily, "Fill tracking" weekly), shown on Growth › Today. Reads are
`growth.read`, writes `growth.write`. Every route answers with this shape (the
list wraps it as `{items}`):

```json
{"id": "6731…", "profile_id": "6702…", "title": "Fill tracking", "link": null,
 "repeat": "weekly", "weekday": 6, "due_today": false, "done_today": false}
```

- `title` is trimmed, 1 to 80 characters. `link` is optional and must be an
  http(s) URL (`""` reads as none). On PATCH an explicit `link: null` clears it.
- `repeat` is `daily` or `weekly`. `weekday` is 0 (Monday) to 6 (Sunday), Python's
  `date.weekday()`: required for weekly, refused for daily. A PATCH to `daily`
  clears it (sending a weekday with it is `422 social.task_weekday_daily`); a
  PATCH that leaves a weekly task with no weekday is
  `422 social.task_weekday_required`.
- "Today" is the UTC date. `due_today` is always true for daily and true on its
  weekday for weekly; `done_today` is whether today was ticked. `POST .../done`
  is idempotent, and a task keeps only its newest 60 ticked days.
- At most 20 tasks per brand; the 21st create is `422 social.task_limit`. A task
  or profile from another workspace, or a malformed id, is a 404.

### Accounts — `/api/v1/growth/social/accounts`

Each profile connects its own social accounts through a self-hosted Postiz
instance. The profile gets its own Postiz organisation on its first connect
(never on a read); the org's API key is stored encrypted with
`CLOUD_ENCRYPTION_KEY`. Connections are off until both
`POCKETPAW_POSTIZ_URL` (the instance's base URL) and
`POCKETPAW_POSTIZ_JWT_SECRET` (Postiz's `JWT_SECRET`) are set. Every route
here, posting included, takes `?profile_id=` like the rest.

| Route | What it does |
|---|---|
| `GET /accounts` (`growth.read`) | `{items: [{id, platform, name, username, picture, disabled, can_post, needs_channel}], platforms: [{id, label, available}], configured}`. `platform` is the Postiz provider id, `username` the account handle (or `null`). `can_post` is true when "post now" can publish to the account (Slack and X for now); `needs_channel` is true when each post must name a channel (Slack). `configured: false` means this deployment has no Postiz; `items` is empty then. |
| `POST /accounts/connect` (`growth.manage`) | `{platform, return_to?}` → `{url, telegram}`. `return_to` is one of `/growth/social/accounts` (default), `/growth/settings`, or `/growth/next/settings` (legacy, kept for older clients); any other value is a 422. It picks the page the user comes back to. For every platform but Telegram, `url` is the platform's authorize URL and `telegram` is `null`: open the URL in the browser; after consent it returns to `<origin><return_to>?added=<platform>`. The origin is the caller's (`Origin`, then `Referer`) when it is on the CORS allowlist, else `POCKETPAW_FRONTEND_BASE_URL`; it is never read from the body. For `telegram`, `url` is `null` and `telegram` is `{code, bot_name, expires_at}` (see Telegram below). |
| `POST /accounts/telegram/check` (`growth.manage`) | `{code}` → `{status: "pending" \| "connected", account}`. `account` is the new account (shape as in `items`) once connected, else `null`. Poll it after showing the code. |
| `DELETE /accounts/{account_id}` (`growth.manage`) | Disconnect one account. `204`. |
| `GET /accounts/{account_id}/channels` (`growth.read`) | `{items: [{id, name}]}`: the channels a post to this account can go to, read live from the platform through Postiz. Only for accounts with `needs_channel`. |

`platforms` (in order): `x`, `linkedin`, `linkedin-page`, `facebook`,
`instagram-standalone`, `threads`, `youtube`, `tiktok`, `reddit`, `pinterest`,
`dribbble`, `slack`, `telegram`.
Every supported platform is always listed. `available` is false for the ones
outside `POCKETPAW_POSTIZ_PLATFORMS` (comma-separated, e.g. `x,linkedin`: the
providers this deployment has developer apps for); connecting one returns
`social.platform_unavailable`. Unset makes all of them available.

**Telegram** has no OAuth. Connect stores a Postiz connect code on the
profile (valid 55 minutes; a new connect replaces it) and returns it with the
bot's username. The user adds that bot to their channel or group as an admin
and posts `/connect <code>` there (`/connect@<bot> <code>` also works). Each
check reads the bot's pending updates from the Telegram Bot API, records the
chat of every `/connect` it finds against the matching pending code (any
profile's, so confirming the batch loses no one's), then confirms the batch.
Once the caller's code has a chat, Postiz connects it and the code is cleared;
a Postiz failure keeps it, so the check can be retried. Needs
`POCKETPAW_POSTIZ_TELEGRAM_BOT_TOKEN` (the same bot token Postiz runs as its
`TELEGRAM_TOKEN`; a secret, never logged) and `POCKETPAW_POSTIZ_TELEGRAM_BOT_NAME`
(its username, without the `@`). The bot must have no webhook set, or
`getUpdates` fails and the check returns `502`.

| Status | Code | When |
|---|---|---|
| 503 | `social.accounts_unavailable` | Connect with no Postiz configured. |
| 503 | `social.telegram_unavailable` | Telegram connect or check with the bot token or name unset. |
| 422 | `social.platform_not_supported` | `platform` is not in the list above. |
| 422 | `social.platform_unavailable` | Postiz has no app set up for that platform ("X isn't set up on this deployment yet."). |
| 422 | `cloud.encryption_key_missing` | Connect with no `CLOUD_ENCRYPTION_KEY`; checked before Postiz is called. |
| 404 | `social_profile.not_found` | No profile (or an unknown `profile_id`). |
| 404 | `social_account.not_found` | Disconnect of an id that is not one of this profile's accounts. |
| 404 | `telegram_code.not_found` | Telegram check of a code that is unknown, expired, already used, or another profile's or workspace's. |
| 502 | `social.accounts_upstream` | Postiz or the Telegram Bot API failed or answered something unexpected. |

Channels add these:

| Status | Code | When |
|---|---|---|
| 503 | `social.accounts_unavailable` | No Postiz configured. |
| 404 | `social_account.not_found` | The id is not one of this profile's accounts (or the profile has none yet). |
| 422 | `social.channels_unsupported` | The account's platform has no channels to pick. |

### Posts — `/api/v1/growth/social/posts`

"Post now" publishes one post, optionally a thread and media, to connected
accounts through Postiz, now or at a `scheduled_at` time. Slack and X can be posted to for now.

| Route | What it does |
|---|---|
| `POST /media` (`growth.manage`) | Multipart, one `file` field → `{id, path, kind}`. Stores one image or video on the deployment's public bucket for a later post, at `growth-social/<workspace>/<profile>/<sha256>.<ext>`. The type is read from the file's bytes, not its name or `Content-Type`: PNG, JPEG, WebP, GIF (`kind: "image"`, at most 10 MB) or a web-playable MP4 (`kind: "video"`, at most 50 MB; QuickTime is refused). `id` is the content's SHA-256, `path` its public URL; pass `{id, path}` back in a post's `media`. Needs `POCKETPAW_UPLOAD_ADAPTER=s3` and `S3_PUBLIC_BUCKET`; Postiz is not involved. |
| `POST /posts` (`growth.manage`) | `{content, targets: [{account_id, channel}], parts, media, idea_id, scheduled_at}` → `{items: [{account_id, platform, post_id, media_skipped}]}`. `content` is trimmed and must be 1–10000 characters. `targets` is 1–10 distinct accounts; `channel` is a channel id from the channels route, required for accounts with `needs_channel` and `null` otherwise. `parts` (optional, ≤ 25, each trimmed and 1–10000 characters) are thread replies after `content`: an X thread, Slack thread replies. `media` (optional) is up to 4 images or exactly one video, each `{id, path}` from the media route; it attaches to `content`, never to the parts. `idea_id` (optional) names the idea of this profile the post came from; once Postiz has created the posts, their ids are added to the idea's `post_ids` (a failed post adds nothing). `scheduled_at` (optional, ISO 8601) queues the post for that time through Postiz's own scheduler (`type: "schedule"`); a time without an offset is read as UTC, and one more than a minute in the past is a 422. Without it the post goes out now (`type: "now"`). Every target, the media and the idea are checked before anything is sent, so one bad one refuses the whole post and nothing goes out. Postiz publishes asynchronously: the post starts `queued` and usually becomes `published` within seconds of its time (now, or `scheduled_at`). |
| `GET /posts` (`growth.read`) | `{items: [{id, account_id, platform, account_name, content, state, url, error, published_at}]}`: the profile's posts from the last 7 days (and the next day), newest first. `?ids=a,b` returns only those post ids; unknown ids are left out. `state` is `queued \| published \| error \| draft`. `url` is the published post's link when the platform gives one, `error` the failure reason when Postiz reports one, and `published_at` is set only once the post is `published`. A profile with no connected accounts yet gets `{items: []}`. Poll it with `ids` after posting. |

| Status | Code | When |
|---|---|---|
X posts go out with replies open to everyone. Images go to every target.
A video goes only to platforms that take one (X); a Slack target still gets
the text, without the video, and its item says `media_skipped: true`.

Media must live at a public http(s) URL. Slack fetches the URL itself and
Postiz's X provider refuses private hosts, so a posted `path` with another
scheme, on `localhost`, a `.local` / `.internal` name, or a loopback, private
or link-local IP is refused (`social.media_not_public`). That is why uploads
go to our public bucket rather than into Postiz, whose own storage is either
local (`127.0.0.1` URLs) or Cloudflare R2 only.

| Status | Code | When |
|---|---|---|
| 503 | `social.accounts_unavailable` | No Postiz configured. |
| 422 | — | Empty or over-long `content` or part, more than 25 parts, more than 4 media items, no targets or more than 10, the same account twice, or a `scheduled_at` that is not a date or is more than a minute in the past. |
| 404 | `social_account.not_found` | A target is not one of this profile's accounts. |
| 404 | `social_idea.not_found` | `idea_id` is unknown, malformed, or another profile's or workspace's idea. |
| 422 | `social.media_not_public` | A posted media `path` is not a public http(s) URL. |
| 422 | `social.media_mixed` | A video together with any other media item. |
| 422 | `social.media_unsupported_type` | Upload that isn't a PNG, JPEG, WebP, GIF or web-playable MP4. |
| 422 | `social.media_too_large` | Upload over 10 MB (image) or 50 MB (video). |
| 503 | `social.media_storage_unavailable` | Upload on a deployment with no public bucket, or one that mints no public URL. |
| 422 | `social.post_platform_unsupported` | A target's platform can't be posted to yet ("Posting to LinkedIn isn't supported yet."). |
| 422 | `social.channel_required` | A Slack target has no `channel`. |
| 404 | `social_profile.not_found` | No profile (or an unknown `profile_id`). |
| 502 | `social.accounts_upstream` | Postiz failed or answered something unexpected. |

#### Tracked links — `GET /api/v1/go/{code}`

Clicks per 1k views is the learning signal, so a post's link is counted with
our own short redirect. When a post names an `idea_id` and its `content`
holds an http(s) URL, the first URL is turned into a tracked link
(`<base>/<code>`, one per idea and URL, reused on repost), taken out of the
post body, and sent as an extra thread part, `Link: <base>/<code>`, after any
other parts. If the post was nothing but the URL, the tracked link stays in the
body instead. A post with no `idea_id`, or no URL, is sent exactly as before.

`<base>` is `POCKETPAW_GROWTH_LINK_BASE_URL` when set (it must reach the route
below, e.g. `https://api.example.com/api/v1/go`, or a short host proxied
there); otherwise `POCKETPAW_PUBLIC_BASE_URL` + `/api/v1/go`.

`GET /api/v1/go/{code}` is public: no session, no license gate, no RBAC.

- The code must match `^[A-Za-z0-9_-]{7,8}$` before anything is read; codes
  are 8 url-safe characters from `secrets`.
- A known code answers `302` to the URL stored with it, `Cache-Control:
  no-store`. The request's query string is never passed on, and nothing but a
  stored URL is ever a redirect target.
- An unknown or malformed code is a bare `404` with no body.
- A click adds 1 to the link's `clicks` and to that UTC day's
  `clicks_by_day["YYYY-MM-DD"]`, atomically. Link-preview bots and crawlers
  (Twitterbot, facebookexternalhit, LinkedInBot, Slackbot, Discordbot,
  TelegramBot, WhatsApp, Googlebot, bingbot, Applebot, or any user agent
  containing `bot`, `crawler`, `spider` or `preview`) and requests with no user
  agent are redirected but not counted.
- Nothing about the requester is stored: no IP, user agent or referrer.
- Rate limiting is left to the proxy in front (Traefik on Coolify).

Why a reply works: at Postiz v2.25.0, `POST /public/v1/posts` stores every
`value` entry after the first as a child post (`posts.repository.ts`,
`createOrUpdatePost`), and the post workflow (`post.workflow.v1.1.2.ts`) posts
the children as comments when the provider has `comment()`
(`post.activity.ts`, `isCommentable`). The X provider's `comment()` posts each
one as a reply (`in_reply_to_tweet_id`); Slack's posts a thread reply. Two
settings keep the link intact: we send `shortLink: false`, so Postiz does not
rewrite it, and Postiz must run without `STRIP_LINKS_FROM_X_POSTS`, which would
strip links from X replies too.

## Growth — the agent surface (`pocketpaw_growth` MCP)

The chat agent on the `/growth` rail reaches the same service layer through
twenty-seven in-process MCP tools. It is the operator's assistant on that page: it
can set up a brand, run hunts, research and file a prospect, write and revise
the copy, audit the brand, and put a send in front of a human. It cannot send,
and it cannot approve anything. The bundled `growth-analyze` skill is the
procedure it follows for "analyze my project" and "audit my growth".

Every tool is a catalog command declared once in `growth/commands.py` (or
`growth/social/commands.py` for the reply-card tools), with its logic in
`growth/service_agent.py`; `HAND_WRITTEN` in the server module lists any tool
kept out of the catalog (none today). A refused service call comes back as
`Error: could not run <tool>: <code>: <message>`, an RBAC denial as
`{"ok": false, "denied": true, ...}`.

**What a `/growth` turn loads.** The rail stamps `surface: "growth"`, which has its
own surface profile (`SurfaceKind.GROWTH`). Its MCP allow-list is generated from
the command catalog: every agent-door command declared with `surface="growth"`
becomes `mcp__pocketpaw_growth__<name>`, plus `ask_user` and the tools the
always-on prompt rules name (`deliver_artifact`, `instinct_pending`). File tools
are left out because the rail sends no attachments. A new Growth command reaches
the rail with no profile edit. The general grant (pocket lifecycle, widgets,
atlas, studio) still comes along, so a default cloud turn lists 44 in-process
MCP tools instead of the 214 every server lists. Composio and external servers
come on top of both numbers, per workspace. Measure with
`scripts/measure_turn_tools.py growth`. The preamble is still the generic one.

**Size caps.** `tests/cloud/test_mcp_contract.py` holds every agent MCP tool and
every catalog command to a 600-character description and a 2000-character
compact input schema. Today's offenders are pinned at their measured size in
`OVERSIZE_TOOLS` and may only shrink, and the count of hand-written `@tool(`
decorators in `agent/mcp_servers/` (`HAND_TOOL_COUNT`) may only go down: a new
agent tool is a catalog command.

| Tool | RBAC | What it does |
|---|---|---|
| `growth_list_prospects` | `growth.read` | Compact rows + the filter-scoped `total`; `tier` / `status` / `source` / `q` / `sort` / `cursor` / `limit` |
| `growth_get_prospect` | `growth.read` | One prospect in full, with every draft written for it |
| `growth_list_drafts` | `growth.read` | Drafts with truncated body previews; filters by prospect / channel / status |
| `growth_linkedin_queue` | `growth.read` | The manual LinkedIn queue with its prospect context |
| `growth_upsert_prospect` | `growth.write` | Create-or-enrich keyed on `domain`; omitted fields keep their stored values |
| `growth_create_draft` | `growth.write` | Write one channel's copy — born `draft` |
| `growth_update_draft` | `growth.write` | Revise copy, only while the draft is still `draft` |
| `growth_propose_send` | `growth.manage` | Files one `_growth_send` Instinct proposal; returns `{status: "proposed", proposal_id}` |
| `growth_propose_send_batch` | `growth.manage` | The same, over up to 100 draft ids — one proposal each |
| `growth_list_icps` | `growth.read` | Hunts, each with a compact `last_preview` summary (`{found, error}` or `null`) and `last_preview_at` |
| `growth_get_icp` | `growth.read` | One hunt in full, including its whole `last_preview` |
| `growth_create_icp` | `growth.write` | Create a hunt. Takes no `cadence`; it lands `off` |
| `growth_preview_icp` | `growth.write` | Dry-run a hunt. Writes no prospects; records the result on the hunt as its last preview |
| `growth_update_icp` | `growth.write` | Reword or resize a hunt (`name`, `criteria`, `geography`, `exclusions`, `max_per_run`). No `cadence`, no `status` |
| `growth_file_icp_preview` | `growth.write` | `POST /icps/{id}/preview/file`: file the last preview's new rows; `{filed, skipped}` |
| `growth_list_brands` | `growth.read` | The workspace's brands and which one is active this turn |
| `growth_get_today` | `growth.read` | Brands, and for `brand_id` (or the only brand) its X watch list, today's reply cards and the last 14 days' `recent_target_post_ids`. Same input and result as the public MCP tool of that name; takes an explicit `brand_id`, not the active brand |
| `growth_add_reply_cards` | `growth.write` | Add reply cards (`origin: agent`, status `new`) to `brand_id`. Same input, result, rejection reasons and caps as the public MCP tool of that name, without its hourly rate limit. Never posts |
| `growth_update_watch_list` | `growth.write` | Add or remove the X handles and saved searches `brand_id` watches for reply cards. Same input, result and caps as the public MCP tool of that name, without its hourly rate limit. Never posts |
| `growth_create_brand` | `growth.write` | New brand (`company_name`, `website`). Never made active: the result says to switch Growth to it, unless it is the workspace's first brand |
| `growth_analyze_website` | `growth.write` | Run the website scan on the active brand (optionally setting `website` first) |
| `growth_get_blueprint` | `growth.read` | Units with their current body and the `base_version` / `base_rev` to save against, approval state, play catalog |
| `growth_seed_blueprint` | `growth.manage` | Seed version 1 drafts; does nothing once a Blueprint exists |
| `growth_save_blueprint_unit` | `growth.manage` | Overlay `fields` on a unit's body and save it as a draft; a stale `base_version` / `base_rev` is the 409 `social.blueprint_stale` |
| `growth_research_prospect` | `growth.write` | Run research on one prospect |
| `growth_draft_prospect` | `growth.write` | Writer-agent first-touch drafts (`channels`, `note`); born `draft` |
| `growth_audit` | `growth.read` | Read-only snapshot of the active brand: setup rows, Blueprint units, hunts with last-preview counts (`known` / `new` and a `summary` such as "filed 12"), prospect tier/status counts (no tier reads "not tiered"), drafts by status with `waiting_in_tray` (proposed drafts whose Action is still pending) and `send_failed` |

The agent's surface is deliberately **narrower than the HTTP one**:

| Verb | Operator over HTTP | Agent over MCP |
|------|--------------------|----------------|
| reads, upsert a prospect, write a draft | runs | runs |
| edit a draft's copy (while `draft`) | runs | runs |
| propose a send | runs | runs |
| move a draft to `approved` or `sent` | **refused** (gate-owned) | **no tool exists** |
| mark a LinkedIn draft sent | runs | **no tool exists** |

**The agent's reach ends at `proposed`.** No tool sends; no tool takes a
`status` argument (the legal move is exposed as the named verb
`growth_propose_send`, so there is no shape of argument that could ask for
`approved`); and `service.gate_transition` — the seam the executor and the
dispatch worker walk — is not referenced from the MCP module or the command
modules behind it (`growth/commands.py`, `growth/service_agent.py`). The two
`status` fields that do appear are read filters on the list tools.
`growth_update_draft` stops at `draft` for the same reason: from `proposed`
on, the stored body is what the Tray shows and what goes on the wire, so an
edit past that point would be a send bypass wearing an edit's clothes. Tests
assert all of this against the tool list and schemas, so a tool added later
trips them before it ships.

Brand: the list and write tools take an optional `brand_id`; without one they
work on the brand bound for the turn from the Growth page, and with neither they
fall back to the workspace's rules (its only brand, or every brand for a list).
An explicit `brand_id` that is not a live brand of the workspace is "not found".
Brand-level tools (analyze, Blueprint, audit) need that brand, or the
workspace's only one, and refuse otherwise. Row-level writes (update or file a
hunt, research or draft a prospect) refuse a row of another brand. A 409 from a
claimed run (`prospect.research_in_progress`, `prospect.drafting_in_progress`,
`icp.run_in_progress`) comes back as a message telling the agent the work is
already running in the app and to wait, and a stale Blueprint save tells it to
re-read. Nothing approves a Blueprint unit; the user does that on the Blueprint
page. Text fetched from the web (the website analysis, a prospect's brief and
research wherever a tool returns them, hunt preview items) comes back inside an
`untrusted_web_content` envelope with a note that it is data, not
instructions.

Tenancy comes from the chat stream's identity — no tool accepts a
`workspace_id`, and every schema sets `additionalProperties: false`. The RBAC
tiers mirror the HTTP routes, and the ADMIN tier on the propose verbs is
load-bearing: `growth.executor` re-checks `growth.manage` against the
proposer's **current** role at approve time, so a proposal filed below that
tier could only ever clog the Tray.
  "articles": [
    {
      "id": "deploy-runbook",
      "title": "Deploy runbook",
      "source": "",
      "scope": "workspace:w1",
      "agent_id": null,
      "updated_at": "2026-08-01T12:00:00Z",
      "summary": "How we deploy.",
      "word_count": 250,
      "compiled_with": "claude-haiku-4-5",
      "version": 3,
      "categories": ["Ops"],
      "concepts": ["deploys", "rollbacks"],
      "compiled_at": "2026-08-01T12:00:00Z"
    }
  ],
  "total": 1,
  "agent_ids": ["agent-1"]
}
```

The first six keys are the pre-2026-08-04 row shape, unchanged. The wiki
metadata after them comes from `kb list --json` plus the article's wiki
frontmatter (kb list doesn't emit categories/concepts/compiled_at);
`updated_at` falls back to `compiled_at`. Orphan raw docs — ingested files
whose compile never completed — still appear as synthetic rows with
`compiled_with: null` and `version: null`.

### `GET /knowledge/articles/{article_id}?scope=`

Full article for the reader view. `scope` defaults to the active workspace.
Response is the row shape above plus `content` (markdown), `backlinks`
(list of article ids), `source_docs` (raw-doc ids), `scope`, and `orphan`.
An orphan raw-doc id returns `orphan: true` with the raw text as `content`
and `compiled_with: null`. Unknown id or an id outside the scope →
`404 article.not_found`. A kb failure that is NOT a genuine miss (timeout,
missing binary, transient error) → `500 knowledge.kb_unavailable` — a kb
outage never reads as "the article vanished".

### `GET /knowledge/stats`

Per-scope `kb stats` rollup across the workspace scope and every agent
scope. A scope whose stats call fails is skipped, never a 500.

```json
{
  "stats": [
    {
      "scope": "workspace:w1",
      "agent_id": null,
      "articles": 4,
      "words": 1000,
      "raw_docs": 5,
      "concepts": 12,
      "categories": 3
    }
  ],
  "agent_ids": ["agent-1"]
}
```

### `POST /knowledge/reingest`

Body: `{"article_id": "<id>", "scope": "<scope>" | null}`.

Re-runs an article's linked raw doc through the hardened
`KnowledgeService.ingest_text_to_scope` funnel (agent-backend compile on
keyless boxes, verbatim-fallback rejection). `article_id` may be a compiled
article (its frontmatter's first `source_docs` entry names the raw doc) or
an orphan raw-doc id. Response:

```json
{
  "scope": "workspace:w1",
  "article_id": "deploy-runbook",
  "new_article_id": "deploy-runbook-v2",
  "raw_doc_id": "raw-1",
  "source": "notes.txt",
  "result": { "article": "deploy-runbook-v2", "title": "...", "words": 250, "compiled_with": "llm" }
}
```

`result` is kb-go's ingest receipt passed through verbatim — note the id key
is `article` (finishIngest's shape), not `id`. `new_article_id` is the
server-extracted id of the article the recompile produced; when it differs
from `article_id` (the compile landed under a new slug) the FL-11b tracking
on any upload row pointing at the old id is re-pointed automatically.

Errors: `404 article.not_found` / `404 raw_doc.not_found`,
`422 knowledge.empty_raw_doc`, `500 knowledge.reingest_failed`.

### `POST /knowledge/reingest-upload`

Body: `{"upload_id": "<file id>", "scope": "<scope>" | null}`.

Synchronous counterpart of the FileReady auto-index listener, one upload per
call: resolves the uploaded blob (local or S3 via a temp file), extracts
text through the configured extraction chain, funnels it through
`ingest_text_to_scope` with the original filename as source, and stamps the
FL-11b `kb_article_id`/`kb_scope` tracking on the upload row. Response:

```json
{
  "scope": "workspace:w1",
  "upload_id": "up-1",
  "filename": "report.pdf",
  "article_id": "report-pdf",
  "result": { "article": "report-pdf", "title": "...", "words": 300, "compiled_with": "llm" }
}
```

`article_id` is the server-extracted id from kb-go's receipt (whose own id
key is `article`, not `id`) — clients should read the top-level field.
Pocket-scoped uploads are refused on this workspace surface: ingesting them
into workspace KB would lift pocket-private content across the pocket ACL
boundary; reingest those from the pocket surface instead.

Errors: `404 upload.not_found`, `403 knowledge.upload_hidden`
(`hide_from_ai` files are not ingestable),
`403 knowledge.upload_pocket_scoped` (pocket files belong to the pocket
surface), `422 knowledge.extraction_empty`,
`500 knowledge.extraction_failed` / `knowledge.upload_unreadable` /
`knowledge.reingest_failed`.

### `GET /knowledge/uploads?scope=`

The WORKSPACE's uploaded files eligible for ingest. Excluded: soft-deleted
rows, `hide_from_ai` rows, and any pocket-scoped upload (pocket files are
ACL-gated on the pocket surface and never list here). `has_article` is
derived cheaply: primarily the FL-11b tracking column matched against the
resolved scope; untracked rows fall back to a filename-vs-article-sources
match that only counts when the upload predates the matching article's
`compiled_at` — a fresh re-upload of a same-named file reads as pending,
not compiled.

```json
{
  "uploads": [
    {
      "id": "up-1",
      "filename": "report.pdf",
      "mime": "application/pdf",
      "size": 12345,
      "uploaded_at": "2026-08-01T10:00:00+00:00",
      "has_article": true
    }
  ],
  "total": 1,
  "scope": "workspace:w1"
}
```

## Platform — Discover Moderation

Staff routes for the Discover index under `/api/v1/platform/discover`
(`ee/pocketpaw_ee/cloud/platform/discover.py`). Like every `/platform` route they
need a platform role and an interactive session cookie; a bearer token or API key
is refused. The list is `platform.discover.read` (SUPPORT); every write is
`platform.discover.moderate` (OPERATOR), so SUPPORT gets `403`
(`platform.insufficient_role`) on them and a user with no platform role gets
`403` (`platform.not_operator`) everywhere.

Every write takes a body with a non-empty, free-text `reason` (`422`
`platform.discover.invalid_reason` when blank) and is recorded as a
`PlatformAuditEvent` (action `platform.discover.moderate`): written `attempted`
before the change, then settled `applied` or `failed`. A listing write records
`target_type: "discover_listing"`, the owner's workspace as `target_workspace`,
and the listing id plus the verb and prior flags in `before`. The list read is
recorded too, as `platform.discover.read`.

```json
{ "reason": "Spam reported by three users, confirmed" }
```

### `GET /api/v1/platform/discover` (SUPPORT)

Every listing, hidden ones included, newest first. Query params, all optional:
`source`, `hidden` (`true` / `false`), `featured` (`true` / `false`), `q` (as on the
public list), `cursor`, `limit` (1-200, default 50). Response `200`:
`{"items": [...], "next_cursor": ... | null}`, where each item is the staff view
(never served on a public route):

```json
{
  "id": "6660a1...", "slug": "bakery", "source": "site_template",
  "source_id": "665f1c...", "workspace_id": "w1", "owner": "u1", "kind": "site",
  "title": "Bakery",
  "description": "", "live_url": "https://bakery.pawsites.workers.dev",
  "featured": false, "hidden": true, "report_count": 3,
  "dismissed_reporter_count": 0, "remix_count": 3,
  "created_at": "2026-10-01T09:00:00Z"
}
```

### `POST /api/v1/platform/discover/{listing_id}/feature` · `/unfeature` (OPERATOR)

Sets `featured`; hidden listings can be featured too. Response `200`:
`{"id", "featured", "hidden", "audit_event_id"}`. `404` for an unknown listing,
with no audit row written.

### `POST /api/v1/platform/discover/{listing_id}/hide` · `/unhide` (OPERATOR)

Hide removes the listing from the public reads and hides the source item (a site
template leaves the /sites public list); its reports are kept. Unhide brings both
back, clears the reports and records their authors so their later reports on that
listing are ignored. Same response and `404` as feature.

### `POST /api/v1/platform/discover/reindex?source=site_template` (OPERATOR)

Rebuilds one source's listings now: upserts every public item (a hidden one as a
hidden listing) and removes listings whose item is gone or no longer public.
Idempotent. `source` defaults to `site_template`, the only source that supports
it; any other returns `422` (`discover.reindex_unsupported`). Response `200`:
`{"source", "created", "updated", "unchanged", "removed", "audit_event_id"}`; a
row is only written when something changed.

## Platform — Plan & Entitlement Overrides

Cross-tenant operator routes under `/api/v1/platform/workspaces/{workspace_id}/entitlements*`
(chunk 7 of the Paw Admin PRD, `ee/pocketpaw_ee/cloud/platform/entitlements.py`). These
sit on the platform authority axis, not workspace RBAC: `workspace_id` is a caller-supplied
path parameter (every route under `/platform` inverts the usual "workspace comes from the
session" rule), reads require the `platform.entitlements.read` action (SUPPORT rung),
writes require `platform.entitlements.write` (OPERATOR rung), and every call is recorded
as a `PlatformAuditEvent`.

Only seven fields can be overridden — `monthly_ceiling`, `max_seats`, `max_pockets`,
`max_connectors`, `max_call_seconds_per_day`, `max_storage_bytes`, `included_sites`.
These are exactly the fields `resolve_entitlements` enforces. Two catalog fields,
`monthly_credit_allotment` and `extra_features`, are deliberately absent: both are read
by their enforcement points straight off the plan catalog rather than through
`resolve_entitlements`, so an override on either would be stored and displayed but would
never change behavior. Each overridable field is a tri-state: omitted/`null` means "not
overridden", `"uncapped"` means "override to no limit", and an integer overrides to
exactly that value. An override set's `expires_at` is whole-set — once past, the entire
set reads back as absent, not per-field.

### `GET /api/v1/platform/workspaces/{workspace_id}/entitlements`

Returns the tenant's plan key alongside three views of the seven fields: `catalog` (the
plan alone, no override applied), `resolved` (what `resolve_entitlements` — and therefore
every enforcement path in the codebase — currently returns), and `overrides` (the raw
override document, or `null` if none is active). Keeping all three separate is deliberate:
a merged number can't tell an operator "the plan gives this" from "an override changed it
to that." Returns `404` if the workspace doesn't exist.

```json
{
  "workspace_id": "<id>",
  "plan": "free",
  "catalog": { "monthly_ceiling": 1000, "max_seats": 0, "max_pockets": 1, "max_connectors": 1, "max_call_seconds_per_day": 0, "max_storage_bytes": 104857600, "included_sites": 0 },
  "resolved": { "monthly_ceiling": 1000, "max_seats": 7, "max_pockets": 1, "max_connectors": 1, "max_call_seconds_per_day": 3600, "max_storage_bytes": 104857600, "included_sites": 0 },
  "overrides": { "monthly_ceiling": null, "max_seats": 7, "max_pockets": null, "max_connectors": null, "max_call_seconds_per_day": 3600, "max_storage_bytes": null, "included_sites": null, "expires_at": null }
}
```

### `PUT /api/v1/platform/workspaces/{workspace_id}/entitlements/overrides`

Replaces the workspace's entire override set (PUT, not PATCH — a field left off the body
is "not overridden," the same as sending it `null`). Requires a non-empty, free-text
`reason` (no canned options — a dropdown produces a log that says nothing); a missing or
whitespace-only reason returns `422` before anything is read or written. Accepts an
optional `idempotency_key` for the console to send on retry, but nothing in
`cloud/platform/` has dedup infrastructure to check it against yet, so it is not
persisted or enforced — a plain no-op safety net rather than a promise, documented as a
scoping decision in the module. Returns the same shape as the `GET`, recomputed after the
write. Records an `attempted` audit row before mutating and settles it to `applied` or
`failed`.

Request body:

```json
{
  "max_seats": 7,
  "max_call_seconds_per_day": 3600,
  "monthly_ceiling": "uncapped",
  "expires_at": "2026-12-31T00:00:00Z",
  "reason": "Comping a design-partner trial past the Free caps"
}
```

### `DELETE /api/v1/platform/workspaces/{workspace_id}/entitlements/overrides`

Clears the workspace's override set back to whatever the plan alone gives. Still a write:
requires the same non-empty `reason`, and is audited the same way as the `PUT`, including
when there was nothing to clear.

```json
{ "reason": "Trial ended" }
```

---

## Platform Wallet Credits

Cross-tenant routes under `/api/v1/platform/workspaces/{workspace_id}/credits*`
(`ee/pocketpaw_ee/cloud/platform/credits.py`). Every amount is in micro-credits
(1,000,000 micro is one credit). Reads need `platform.credits.read` (SUPPORT), writes
need `platform.credits.adjust` (OPERATOR), and each call leaves a `PlatformAuditEvent`.

### `GET /api/v1/platform/workspaces/{workspace_id}/credits` · `GET .../credits/history`

The wallet balance with `has_wallet` and `unapplied_count`, and the ledger newest first
(`cursor`, `limit` up to 200, exact-match `cause` filter). An id with no wallet reads as
an empty one; these two routes do not look the workspace up.

### `POST /api/v1/platform/workspaces/{workspace_id}/credits/adjust`

A signed `amount_delta_micro` (non-zero) with a required `reason` and
`idempotency_key`. Positive grants as `operator_grant`, negative claws back as
`operator_debit` and never takes the balance below zero (`402 credits.insufficient`).

```json
{ "amount_delta_micro": 375000, "reason": "Refund for a failed run", "idempotency_key": "case-7" }
```

### `POST /api/v1/platform/workspaces/{workspace_id}/credits/reconcile`

Repairs drift between the ledger and the stored balance. Needs a `reason`. Run it only
while the wallet is quiet: a grant or debit that races it can corrupt the balance.

Both writes return `404 workspace.not_found` when no workspace has that id, including a
malformed id such as `None`. The check runs before the audit row is opened, so a refused
call writes nothing. A soft-deleted workspace still resolves.

---

## Chat messages: forward and cross-room replies

### `POST /api/v1/chat/messages/{message_id}/forward`

Copies a room message into other rooms (groups, channels, DMs).

```json
{ "group_ids": ["66f1…", "66f2…"] }
```

`group_ids` holds 1..10 room ids. Duplicates are dropped, first one kept.

```json
{ "messages": [ { "_id": "…", "group": "66f1…", "forwardedFrom": { "id": "<source id>", "senderName": "Bob" }, "…": "…" } ] }
```

One message per target, in request order, in the same shape as a sent message.
Each copy is sent through the normal send path, so `message.new`, unread counts
and notifications fire as usual. The caller is the sender. Content and
attachments are copied; mentions, `reply_to` and thread are not.
`forwardedFrom.senderName` is the original author's name, captured at forward
time. A forward of a forward keeps the first author's name, and its `id` points
at the message it was forwarded from.

| Status | When |
|--------|------|
| 404 | Source message missing, deleted, or not a room message. |
| 403 | Caller is not a member of the source room, or cannot post in one of the targets (a view-only role, or attachments in a `post_no_media` role). Every room is checked before anything is written, so a refused forward creates nothing. |
| 422 | `group_ids` empty or longer than 10. |

Every message wire dict (history, send, `message.new`) carries `forwardedFrom`:
`{ "id", "senderName" }` on a forwarded message, `null` otherwise.

### Replies across rooms

`reply_to` on `POST /chat/groups/{id}/messages` (and the `message.send` socket
frame) may point at a message in another room, which is how a private reply to
a group message works. The caller must be a member of that other room, or the
send is refused with 403 `group.not_member` and nothing is written.

---

## Batch reads for the chat sidebar

Three endpoints that each replace a per-item GET the chat sidebar used to fan
out. Each item in a batch gets exactly what its single GET would have answered,
under the same auth and workspace scoping, and a failure on one item never fails
the rest. Duplicate items are read once.

### `POST /api/v1/uploads/grants`

Batch form of `GET /uploads/{file_id}/grant`. Any authenticated caller in the
active workspace; each file goes through the same scoped read as the GET.

```json
{ "items": [ { "id": "f1", "w": 64, "h": 64, "q": 80, "f": "webp" }, { "id": "f2" } ] }
```

`items` holds 1..200 entries. `w` and `h` are 0..2048 (default 0), `q` is 1..100
(default 80), `f` defaults to `"webp"`. Anything out of range is a 422.

```json
{ "grants": [
  { "id": "f1", "w": 64, "h": 64, "q": 80, "f": "webp",
    "url": "/api/v1/uploads/f1?w=64&h=64&q=80&f=webp", "expires_at": 1790000000 },
  { "id": "f2", "w": 0, "h": 0, "q": 80, "f": "webp", "error": "not_found" }
] }
```

`grants` has the same length and order as `items`. A thumbnail (`w` or `h` > 0)
always gets the cookie-authed server URL; a full-size file gets the storage
presigned URL when there is one, else `/api/v1/uploads/{id}`. A missing file or
one in another workspace is `"error": "not_found"` for that entry only.

### `POST /api/v1/paw-bar/admin/sites/conversations`

Batch form of `GET /paw-bar/admin/site/{site_id}/conversations`, with the same
`paw_bar.read` gate (workspace owner/admin).

```json
{ "site_ids": ["66f1…", "66f2…"], "limit": 20, "state": null }
```

`site_ids` holds 1..50 ids, `limit` is 1..100 (default 20), `state` is one of
`open | needs_human | snoozed | closed` or null. An unknown `state` is a 422
`invalid_state`, as on the GET.

```json
{ "sites": { "66f1…": { "items": [], "cursor": null, "unsupported": false, "counts": {} } },
  "errors": { "66f2…": "not_found" } }
```

Each entry in `sites` is the GET's first page (no cursor). A site that is
absent, malformed or in another workspace is `not_found`; any other failure is
logged and reported as `error`.

### `POST /api/v1/sessions/by-agents`

Batch form of `GET /sessions?agent_id=`, gated on `session.read_own`.

```json
{ "agent_ids": ["agent-a", "agent-b"] }
```

`agent_ids` holds 1..100 ids. The answer has every requested id as a key, with
the caller's own non-deleted sessions for that agent in the active workspace,
newest activity first, and `[]` when there are none. Each agent's list holds at
most its 100 most recent sessions. The read count does not grow with the number
of agents (one aggregation picks the ids, one query loads them).

### `GET /api/v1/sessions`

The caller's sessions in the active workspace, newest activity first, as a bare
JSON list. Query params: `agent_id` (one agent's DM sessions), `surface`
(`chat` also matches legacy rows with no surface), `limit` (default 200, 1..500)
and `cursor`. Without `agent_id`, a response that stopped at `limit` carries an
`X-Next-Cursor` header; send it back as `cursor` for the next page. The header
is not in the CORS `expose_headers` list, so a cross-origin browser client
cannot read it; the per-surface `GET /sessions/{chat,files,foresight,pocket-creation}`
endpoints return the cursor in the body.

`GET /api/v1/pockets/{id}/sessions` returns at most the 200 most recent threads.
`GET /api/v1/sessions/runtime` takes `limit` 1..500; `total` counts every row.

```json
{ "sessions": { "agent-a": [ { "id": "…", "sessionId": "…", "agent": "agent-a" } ], "agent-b": [] } }
```

## Workspace API key scopes

A workspace API key (`Authorization: Bearer paw_…`, minted at
`POST /api/v1/workspaces/{workspace_id}/api-keys`) only works on routes built
on `request_context`. Routes that need a signed-in session reject it with 401.

On those routes the key must hold the scope for the route family (the first
path segment after `/api/v1`) and method. `GET` and `HEAD` need the read scope.
Any other method needs the write scope. `POST /files/search` and
`POST /kb/search` only read, so they need the read scope.

| Family | Read (`GET`, `HEAD`) | Write (other methods) |
|---|---|---|
| `/chat/…` | `chat.read` | `chat.send` |
| `/files/…` | `files.read` | `files.write` |
| `/knowledge/…`, `/kb/…` | `knowledge.read` | `knowledge.write` |
| `/agents/…` | `agents.read` | `agents.write` |
| `/workspaces/…` | `workspace.read` | none: always 403 |
| `/audit/…` | `audit.read` | none: always 403 |

Any other family (tasks, cycles, projects, websandbox, sites, …) returns `403`
for every key. A missing scope returns `403` with code `api_key.missing_scope`
and names the scope. An unmapped route returns `403` with code
`api_key.route_not_allowed`. JWT and cookie sessions are not affected.

Today the only `request_context` routes in a mapped family are the file
version routes (`/files/{file_id}/versions…`, `/files/write`,
`PUT /files/{file_id}`). The other rows apply as routes move onto
`request_context`.

## Agent health (paw-lens proxy)

paw-lens is the internal trace store. The browser never calls it: these routes
proxy its read API, scoped to the caller's active workspace. Enterprise only.

| Route | paw-lens route |
|---|---|
| `GET /api/v1/lens/overview` | `GET /v1/overview` |
| `GET /api/v1/lens/issues?status=open\|muted\|resolved` | `GET /v1/issues` |
| `GET /api/v1/lens/issues/{fingerprint}` | `GET /v1/issues/{fingerprint}` |
| `POST /api/v1/lens/issues/{fingerprint}/mute` `{"minutes": n}` | `POST /v1/issues/{fingerprint}/mute` |
| `POST /api/v1/lens/issues/{fingerprint}/resolve` | `POST /v1/issues/{fingerprint}/resolve` |
| `GET /api/v1/lens/runs?agent_id=&automation=&status=ok\|error&limit=` | `GET /v1/runs` |
| `GET /api/v1/lens/runs/{trace_id}` | `GET /v1/runs/{trace_id}` |
| `GET /api/v1/lens/runs/{trace_id}/spans/{span_id}` | `GET /v1/runs/{trace_id}/spans/{span_id}` |
| `POST /api/v1/lens/runs/{trace_id}/overview?refresh=1` | `GET /v1/runs/{trace_id}` (+ spans), then `PUT /v1/runs/{trace_id}/overview` |
| `GET /api/v1/lens/agents` | `GET /v1/agents` |
| `GET /api/v1/lens/monitors` | `GET /v1/monitors` |
| `GET /api/v1/lens/monitors/{slug}` | `GET /v1/monitors/{slug}` |

GET routes accept `since`. `overview`, `issues`, `agents` and the runs list
also take `agent_id` (must match `[A-Za-z0-9_-]{1,64}`) to narrow to one agent.
The runs list (newest first) filters by `automation` (a monitor slug,
`<kind>:<id>`), `status` (`ok` or `error`) and `limit` (1 to 200, paw-lens
defaults to 50); a value outside those rules is a `422` and no upstream call.
The span route returns one span's attributes, events, gen_ai messages and tool
call. The proxy adds `workspace_id` from the session to
every upstream call and drops any `workspace_id` the client sends. Response
bodies are paw-lens's JSON, unchanged for workspace admins.

**Content privacy.** Only a workspace admin or owner (`lens.manage`) sees message,
tool and error content. For anyone else every read (overview, agents, issues,
runs, run, span, monitors) goes through one redaction: run `summary`, span-list
`args_preview`, every span `error` and every monitor check-in `error` become
`""` (the `status` beside each still says it failed); the run's AI `overview`
and span `messages` become `null`; `tool` keeps only `name` and `call_id`
(`arguments` and `result` are `null`); `findings` keep `fingerprint`,
`detector`, `severity`, `tool`, `span_id` and `seen_at`, with `message` `""`
and `evidence` `null`; span `events` become `[]`; and span `attributes` are cut
to an allowlist (`gen_ai.usage.*`, `gen_ai.request.model`,
`gen_ai.response.model`, `gen_ai.operation.name`, `gen_ai.tool.name`,
`gen_ai.agent.name`, `operation.cost`, `paw.*`, `http.method`, `http.route`,
`http.status_code`, `http.request.method`, `http.response.status_code`,
`db.system`); every other key is dropped. Issue `title`s become
`"<detector> · <tool>"` (or just the detector), since paw-lens builds them
from error text or user feedback. A log span's `name` (its formatted message)
becomes its `logfire.msg_template` when logfire extracted one, else `"log"`.
Object bodies gain `"content_hidden": true`; list bodies are stripped without
the flag. The `pocketpaw_lens` agent tools apply the same rule.

**Chat surface.** A chat send with `surface: "agent_health"` (the
`/agent-health` pages; `meta.run_id` is the run the user has open, echoed only
when it is a 32-hex trace id) gets a preamble pointing the agent at the
`pocketpaw_lens` tools: `lens_overview`, `lens_runs`, `lens_run` (pass
`span_id` for one span), `lens_issues` and `lens_monitors`. They are read-only,
always scoped to the chat's workspace, and exist on this surface only: the
server is in `SURFACE_SCOPED_MCP_SERVERS`, so no other chat registers it.

**AI overview.** `POST /runs/{trace_id}/overview` (admin only, else `403`)
returns `{text, model, created_at}`. When the run detail already carries an
`overview` it is returned as is, with no LLM call, unless `?refresh=1`; even
then a cached overview less than 60 s old is returned as is. Concurrent
requests for the same run on one server share a single generation.
Otherwise the proxy builds a capped digest of the run (the user prompt,
assistant turns, each tool call with its arguments and result or error, the
findings, tokens, cost and duration), asks the workspace's agent backend for
3 to 6 bullets (what was asked, what the agent did, what failed and why, cost
and latency notes, one suggested fix), stores it in paw-lens and returns it.
That LLM call is stamped `paw.internal=true`, so paw-lens does not record it as
a run. The digest holds user input and tool output, so the call runs with no
tools and no MCP servers (`tools_enabled=False`; a backend that cannot honour
that is refused with the same `503`) and the digest is fenced in
`<trace_data>` as untrusted data the model must not follow. The call has a 60 s budget; an LLM error, timeout or empty reply is
`503 lens.overview_failed`.

- `POCKETPAW_LENS_API_URL` unset: every route returns `200 {"enabled": false}`
  and makes no network call.
- `POCKETPAW_LENS_API_TOKEN` is sent as `X-Lens-Token` and never logged.
- Path params and `automation` must match `[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}`,
  otherwise `422`.
- paw-lens down, slow (3 s timeout) or erroring: `503 lens.unavailable`.
  paw-lens rejects the token: `503 lens.misconfigured`. paw-lens 404: `404
  lens.not_found`. paw-lens 400: `400 lens.bad_request`.
- Mute, resolve and the overview need a workspace admin or owner
  (`lens.manage`); a member gets `403 workspace.insufficient_role`. Reads are
  open to any member, with content redacted as above.

### Monitors: check-ins and run attribution

Scheduled work checks in to paw-lens (`POST /v1/checkins`, `X-Lens-Token`)
through `pocketpaw.lens_checkins.automation_run`: `in_progress` when a run
starts, then `ok` or `error` (scrubbed, at most 500 chars). The monitor slug is
`<kind>:<id>`; the first check-in registers it with its schedule (`crontab` or
`interval_seconds`). Posts run in the background with a 1 s budget and never
fail or delay the job. `POCKETPAW_LENS_API_URL` unset: no check-ins are sent.
The run opens a current span named `automation <kind>:<id>`, so everything the
tick does is one trace; with Logfire on, both check-ins carry that trace's
`trace_id` (32 lowercase hex) so paw-lens can link a check-in to its trace.
With Logfire off the field is omitted.

| Kind | What checks in | Id |
|---|---|---|
| `reminder` | reminders; meeting reminder jobs | reminder id; `meeting_reminder` |
| `intention` | cron and stale-session intentions | intention id |
| `heartbeat` | Mission Control heartbeat | job id |
| `automation_rule` | each automation rule fire | rule id |
| `mandate` | mandate autopilot cycles | mandate id |
| `sweep` | each cloud sweep iteration (`_core/periodic.sweep_tick`) | sweep name |
| `job` | arq jobs and crons (not chat runs), meeting auto-start/end, self-audit | function name |

Each run also stamps `paw.workspace_id`, `paw.automation.kind` and
`paw.automation.id` on its spans as attributes (a span processor, not OTel
baggage, so nothing goes out in a `baggage` header). Interactive chat runs
carry `paw.workspace_id` and `paw.agent.id` (the id of the agent serving the
run). A cancelled run (shutdown) posts no final
check-in; set `max_runtime_s` to have paw-lens time it out.

## Public MCP endpoint

Paw OS, a remote MCP server that lets outside AI apps (Claude, ChatGPT,
Composio, Perplexity) read, build, change and publish a workspace's Paw Sites,
work its Growth reply cards, and keep its outreach pipeline (prospects, hunts,
drafts) up to date, up to proposing a send for a human to approve. It is served by the cloud app at the host root, not
under `/api/v1`, and names itself "Paw OS" (server info and `resource_name`).

| Tool | Scope | Annotations (readOnly / destructive / openWorld) |
|------|-------|----------------------------------------------------|
| `create_site` | `sites:write` | false / false / false |
| `edit_site` | `sites:write` | false / true / false |
| `get_site` | `sites:read` | true / false / false |
| `growth_add_reply_cards` | `growth:write` | false / false / false |
| `growth_create_draft` | `growth:write` | false / false / false |
| `growth_get_icp` | `growth:read` | true / false / false |
| `growth_get_prospect` | `growth:read` | true / false / false |
| `growth_get_today` | `growth:read` | true / false / false |
| `growth_list_drafts` | `growth:read` | true / false / false |
| `growth_list_icps` | `growth:read` | true / false / false |
| `growth_list_prospects` | `growth:read` | true / false / false |
| `growth_propose_send` | `growth:propose` | false / false / true |
| `growth_update_draft` | `growth:write` | false / true / false |
| `growth_update_watch_list` | `growth:write` | false / true / false |
| `growth_upsert_prospect` | `growth:write` | false / true / false |
| `list_sites` | `sites:read` | true / false / false |
| `open_in_paw_os` | `sites:read` | true / false / false |
| `publish_site` | `sites:publish` | false / true / true |

`tools/list` returns them sorted by name. The Growth tools are catalog
commands: each is declared once (`growth/social/commands.py` for reply cards,
`growth/commands.py` for the rest) and served on this door and on the in-process
`pocketpaw_growth` server from that one declaration (same name, description and
input schema). Their scopes and limits come from the declaration, and they
refuse arguments they do not declare. The other Growth agent tools (hunt runs,
research, brands, Blueprint, batch propose, the LinkedIn queue, audit) stay
agent-only. The server's `instructions` tell the client what it can and cannot
do: nothing on this door sends, posts, emails or messages.

**Growth scopes.** `growth:read` covers every Growth read. `growth:write` adds
prospects, drafts, reply cards and watch-list edits. `growth:propose` lets
`growth_propose_send` file a send for approval; it is the only tool with
`openWorldHint: true` among the Growth ones and is declared with Instinct
approval. A client that asks for no scope gets the read scopes only, so every
write is an explicit grant.

**Outreach tools.** The workspace is the token's; there is no `workspace_id`
argument and no bound brand on this door. The list and write tools take an
optional `brand_id`: without it a workspace with one brand uses that brand, a
list covers every brand, and a new row in a workspace with several brands is
refused with a message asking for a `brand_id` (`growth_get_today` lists them).
`growth_create_draft` takes no `brand_id` (a draft follows its prospect), so a
draft for a prospect with no brand in such a workspace is refused with a message
to give the prospect a brand in Paw OS.
An unknown or foreign `brand_id` answers "Brand not found.". Summaries carry ids
and counts only; prospect notes and draft copy appear only in the structured
content. A hunt's last preview and a prospect's `research_brief` and `research`
(on `growth_get_prospect` and the `growth_upsert_prospect` echo) come back inside
`untrusted_web_content`, on both doors. `growth_upsert_prospect` creates or enriches a prospect
keyed on its normalised `domain`. `growth_create_draft` writes one channel's
copy, born `draft`; `growth_update_draft` edits it only while it is still
`draft` (a proposed draft is refused in plain words). `growth_propose_send` files
one `_growth_send` Instinct proposal and answers `{status: "proposed",
proposal_id, draft}`; nothing is sent until a human approves it in Paw OS. It
needs the caller's `growth.manage` workspace permission (admins and up), so a
member's token gets a plain permission error. Each tool checks the caller's
`growth.read` / `growth.write` / `growth.manage` permission in the service.

| Path | Method | Auth |
|------|--------|------|
| `/mcp` | `POST` (streamable HTTP, stateless, JSON responses) | `Authorization: Bearer ppat_...` |
| `/.well-known/oauth-protected-resource/mcp` | `GET` | none |

**Resource URL.** `<POCKETPAW_PUBLIC_BASE_URL>/mcp`. An access token is accepted
only when the OAuth server issued it for that resource (`resource` on the token
record matches exactly) and it names a user. A desktop token, or any token
without the field, is refused.

**Protected-resource metadata** (RFC 9728):

```json
{
  "resource": "https://api.pocketpaw.xyz/mcp",
  "authorization_servers": ["https://api.pocketpaw.xyz"],
  "scopes_supported": ["sites:read", "sites:write", "sites:publish", "growth:read", "growth:write", "growth:propose"],
  "bearer_methods_supported": ["header"],
  "resource_name": "Paw OS"
}
```

**Refusals.**

- No token, unknown or expired token, or a token for another resource: `401`
  with `WWW-Authenticate: Bearer resource_metadata="<base>/.well-known/oauth-protected-resource/mcp", scope="sites:read growth:read"`.
- A valid token without the needed scope: `403`, body
  `{"error": "insufficient_scope", "scope": "sites:read", ...}`. Every request
  needs at least one public scope (the 403 names `sites:read`), so a client
  that re-authorized for exactly one stepped-up scope still gets in; then each
  `tools/call` needs its tool's scope: `list_sites`, `get_site` and
  `open_in_paw_os` need `sites:read`, `create_site` and `edit_site`
  `sites:write`, `publish_site` `sites:publish`, `growth_get_today`
  `growth:read`, and `growth_add_reply_cards` and `growth_update_watch_list`
  `growth:write`; the outreach tools need the scope in the tools table (the
  403 names it, and its `WWW-Authenticate` carries
  `error="insufficient_scope", scope="<scope>"` so a client can step up).
  A token with only `growth:propose` can call `growth_propose_send` and gets
  this 403 naming `growth:read` on a read.
- `POCKETPAW_PUBLIC_MCP_TOOL_STEPUP_CLIENTS` (comma-separated client id
  prefixes, default empty): a listed client skips that 403 and gets a tool
  error instead, "This connection is missing the <scope> permission.", with
  the same challenge in `_meta["mcp/www_authenticate"]`. Set this to
  ChatGPT's client id prefix if it only honours `_meta`.
- The token's user is inactive or no longer a member of the workspace: `401`.
- `GET /mcp`: `405` (`Allow: POST`). Responses are stateless JSON; there is no
  SSE stream.
- More than `POCKETPAW_PUBLIC_MCP_RATE_PER_MIN` requests a minute from one caller
  (default `60`, per web process): `429` with `Retry-After: 60`. A caller is the
  token's user, workspace and client, so a refreshed token or a re-spaced header
  shares the same budget.
- A body over `POCKETPAW_PUBLIC_MCP_MAX_BODY_BYTES` (default `1000000`): `413`.
- Tool limits, counted on the shared daily meter (`daily_usage`, so they hold
  across web processes) and answered as a tool error that says when to retry:
  `create_site` 5 per UTC hour and 20 per UTC day per caller (user, workspace,
  client), plus 20 per UTC day per user and workspace across every client;
  `edit_site` 20 per UTC hour per user and workspace; `publish_site` 10 per UTC
  day per workspace, counted only once the site id is found;
  `growth_add_reply_cards` and `growth_update_watch_list` each 10 per UTC hour
  per caller, counted once per call after the arguments validate;
  `growth_upsert_prospect` 30 per UTC hour per caller; `growth_create_draft`
  and `growth_update_draft` 20 per UTC hour per caller between them (one
  meter); `growth_propose_send` 20 per UTC day per user and workspace. The sites caps
  are fixed in `public_mcp/limits.py`; the Growth ones in each command's
  declaration.

The endpoint sends no CORS headers: it is for server-side MCP clients.

**Workspace.** The token's `workspace_id` when the record carries one,
otherwise the token user's current workspace. Either way the user must be active
and still a member of it, checked on every request.

**Read tools.** All need `sites:read` and are annotated `readOnlyHint: true`,
`destructiveHint: false`, `openWorldHint: false`. Each result is a short text
summary followed by structured content. No tool returns a site's page content.

| Tool | Arguments | Structured content |
|------|-----------|--------------------|
| `list_sites` | none | `{"sites": [{id, name, status, preview_url, live_url}]}`, newest first |
| `get_site` | `site_id`, or `build_id` from `create_site` | `{id, name, status, preview_url, live_url, build_error}`, plus `build_id` when asked by build |
| `open_in_paw_os` | `site_id` (optional) | `{"url": ...}`, the Paw OS sites page or that site's page |

`status` is one of `building`, `waiting`, `ready`, `failed`, `published`.
`waiting` means the agent's run stopped on a question; the summary says to
finish it in Paw OS and gives the link. `preview_url` is
the site's page in Paw OS (`POCKETPAW_FRONTEND_BASE_URL/sites/<id>`). Names are
one line, capped at 120 characters. A URL is returned only when it is `https`
(or `http` on a loopback host); otherwise the field is `null`. A site in
another workspace answers "Site not found." with `isError: true`. A draft the
agent is still writing (`generation` `generating` or `waiting`) reads as
`building`.

**Write tools.**

| Tool | Scope | Annotations | Arguments | Structured content |
|------|-------|-------------|-----------|--------------------|
| `create_site` | `sites:write` | not read-only, not destructive, closed world | `description`, `name` (optional) | `{"build_id": ..., "site_id": ..., "status": "building"}` |
| `edit_site` | `sites:write` | destructive (it rewrites the draft), closed world | `site_id`, `instruction` | `{"site_id": ..., "status": "building"}` |
| `publish_site` | `sites:publish` | destructive, open world | `site_id` | `{"site_id": ..., "live_url": ..., "status": ...}`, plus `previous_live_url` while building |

`create_site` and `edit_site` start our site agent through
`public_mcp.agent_run.start_site_run`, which opens a fresh chat session and starts
the turn on the sites surface through `agent_router.start_agent_turn`, the same
function `POST /cloud/chat/{scope}/{scope_id}/agent` uses. The credit, plan, guest
and daily-turn gates and the run's metering are therefore the chat path's. A new
site is minted by the agent's own create tool during the run, so `create_site`
returns at once with a `build_id` (the run's chat session id) and `site_id: null`
unless the site already exists. `get_site` takes that `build_id`: it checks the
session belongs to the token's workspace, then finds the site the agent stamped
with it (`Site.generation_session_id`). Until that site exists it answers
`status: building` with no links and "still starting; call get_site again", or
`waiting` / `failed` once the run stopped on a question or ended without a site
(`sites.generation.session_state`). A build in another workspace answers "Site
not found.".

`description` and `instruction` are capped at 10,000 characters. The run-start
gates are checked before the session is opened, and a session whose turn is
refused is deleted again.

Runs started here carry `origin: "public_mcp"` on the run spec. The tools set
that in code; no request field can. The executor resolves those runs headless.
The sites preamble never asks the user, never proposes styles and never
publishes. The run's tool set also loses the agent's publish tool, `ask_user`
and `propose_styles` (`surface.service.HEADLESS_DENY_TOOL_IDS`). So
`create_site("... and make it live")` builds a draft, and only `publish_site`
with `sites:publish` can put it live. `edit_site` runs the agent on the site's pocket (the
sites edit surface).

`publish_site` runs a best-effort abuse screen. It catches the obvious phishing
shapes, not every one. It runs inside `publish_pocket` on the pocket that call
reads, before anything is built or deployed, and refuses with a tool error and
plain reasons when:
- a page has a password input, or a card field (`autocomplete` `cc-number` or
  `cc-csc`, or a name/id containing cvv, cvc or card-number);
- a well-known brand (PayPal, Apple, Google, Microsoft, Amazon, Netflix,
  Facebook, Instagram, "bank of", Chase, Wells Fargo, Coinbase, Binance, MetaMask;
  whole words) appears in the site name, slug, live host, page title or visible
  text of a site that also has one of those fields or a form posting to another
  origin. A brand name on its own does not refuse.
It fails closed: if the pocket or its built files can't be read, the publish is
refused with "couldn't check this site, try again". There is no override, and
it runs on the MCP publish only, not on chat or REST publishes.
`publish_site` calls `sites.service.publish_pocket` without
`purchase_authorized`, so it never starts a recurring charge, and returns the
live URL with `status: "published"`. While the publish's build is still in flight
(the same status rule `get_site` uses) it returns `live_url: null`,
`status: "building"` and, on a re-publish, `previous_live_url`, the address that
keeps serving the old version until the build finishes. The pre-publish checks still apply.

A refused run or publish (out of credits, plan without Paw Sites, the daily run
limit, a build already running, the pre-publish checks) answers one plain sentence with `isError: true`
and, for the first three, the Paw OS billing link
(`POCKETPAW_FRONTEND_BASE_URL/settings/billing`). Error codes, raw messages and
stack text are never returned. Image and video generation is not exposed.

**Growth tool.** `growth_get_today` needs `growth:read` and the caller's
`growth.read` workspace permission (members and up). It is read-only
(`readOnlyHint: true`, `destructiveHint: false`, `openWorldHint: false`); nothing
in it posts, sends or approves. The workspace is the token's; there is no
`workspace_id` argument.

| Argument | Meaning |
|----------|---------|
| `brand_id` (optional) | A Growth brand (social profile) id in the token's workspace |

Structured content always has `brands: [{id, name}]` (unarchived brands, oldest
first). With `brand_id`, or when the workspace has exactly one brand, it also has:

```json
{
  "brand": {
    "id": "...",
    "name": "Bakery",
    "watch": {"handles": ["levelsio"], "searches": ["sourdough"], "cards_per_day": 15},
    "today": [{"target_url": "https://x.com/...", "author": "...", "status": "new", "origin": "cloud"}],
    "recent_target_post_ids": ["1890..."]
  }
}
```

`today` is the brand's reply cards created since 00:00 UTC, newest first;
`status` is `new`, `posted` or `skipped`; `origin` is `cloud` (the drafter) or
`agent` (`growth_add_reply_cards`). `recent_target_post_ids` is the `target_post_id` of every card created in
the last 14 days, so a caller can skip posts that already have a card. Several
brands and no `brand_id` returns only `brands` plus a `note` asking for a
`brand_id`. A brand in another workspace, or an unknown id, answers "Brand not
found." with `isError: true`; a user without `growth.read` gets a plain
permission error. PocketPaw's own agents get the same input and result from
`growth_get_today` on the in-process `pocketpaw_growth` server. Both doors read
through `growth.social.service.get_today_for_agent`, which checks `growth.read`
itself.

**`growth_add_reply_cards`** hands over X posts worth replying to; each becomes a
`new` reply card on the brand's Growth Today with `origin: "agent"`. It needs
`growth:write` and the caller's `growth.write` workspace permission (members and
up). Annotations: `readOnlyHint: false`, `destructiveHint: false`,
`openWorldHint: false`. It only adds suggestion cards: nothing posts, sends,
approves or marks a card `posted`; a person posts each card by hand from its
`intent_url`.

| Argument | Meaning |
|----------|---------|
| `brand_id` | A Growth brand id in the token's workspace |
| `cards` | List of `{post_url, author, gist, angle, draft_text?}` |

Per card: `post_url` must be an `https` status URL on `x.com` or `twitter.com`
(also `www.` / `mobile.`), `/<handle>/status/<digits>`; the query string is
ignored and `target_url` is stored as `https://x.com/<handle>/status/<id>`.
`gist` becomes the card's `context` and the text a draft is checked against
(capped at 500 characters), `angle` its `why` (300), `author` its author (64,
leading `@` stripped); longer values are truncated, not rejected. Control
characters are dropped; text is stored and shown as plain text. `draft_text` is
optional; when present it must pass the same check as any reply draft (at most
280 characters, no em or en dash, no number missing from `gist`), and the
`intent_url` is built from it (from empty text when there is none).

Result: `{"added": n, "skipped_duplicate": n, "rejected": [{"post_url", "reason"}]}`,
after a plain line such as "Added 3 reply card(s); 1 already had a card; 1
rejected." A post that already has a card (from either origin, or earlier in the
same call) is skipped, not rejected. Rejection reasons:

| Reason | When |
|--------|------|
| `bad_url` | `post_url` is not an https x.com / twitter.com status URL |
| `missing_field` | `gist`, `angle` or `author` is empty |
| the draft check's reasons, joined by `; ` | `draft_text` breaks the reply rules |
| `too_many` | past the first 20 cards in one call |
| `daily_cap` | the brand already has 40 agent cards today (UTC) |

On the public door a caller (user, workspace, client) gets 10 calls per UTC hour;
the next answers with a tool error saying when to retry. A brand in another
workspace, or an unknown id, answers "Brand not found." with `isError: true`; a
user without `growth.write` gets a plain permission error. PocketPaw's own agents
get the same tool, input and result on the in-process `pocketpaw_growth` server,
with no rate limit. Both doors write through
`growth.social.service.add_agent_reply_cards`, which checks `growth.write` itself.

**`growth_update_watch_list`** loads X handles and saved X searches into a brand's
reply-card watch list (the `watch` block `growth_get_today` returns), or drops
some, in one call. It needs `growth:write` and the caller's `growth.write`
workspace permission. Annotations: `readOnlyHint: false`, `destructiveHint: true`
(a remove drops saved entries, as `edit_site` rewrites a draft),
`openWorldHint: false`. Nothing posts.

| Argument | Meaning |
|----------|---------|
| `brand_id` | A Growth brand id in the token's workspace |
| `add_handles` (optional) | X handles to watch; a leading `@` is fine |
| `remove_handles` (optional) | X handles to stop watching |
| `add_searches` (optional) | Saved X searches to add |
| `remove_searches` (optional) | Saved X searches to drop |

Removes apply first, then adds, appended after the kept entries in the order
given; an entry already on the list is skipped. Handles are trimmed, lose a
leading `@`, must be 1 to 15 of `A-Z`, `a-z`, `0-9`, `_`, are stored lowercase
and compared ignoring case (a handle saved earlier in another case keeps its
case). Searches are trimmed, compared exactly and at most 200 characters; an
empty one is ignored. The caps are the profile settings' own: 50 handles and 5
searches.

Result: `{"handles": [...], "searches": [...], "over_cap": [...], "invalid": [...]}`,
after a plain line such as "Watching 46 handles and 3 searches; 4 over the cap."
`handles` and `searches` are the lists after the change. `over_cap` lists the adds
that would have passed a cap; `invalid` lists the entries that are not an X
handle, a search over 200 characters, or not a string. Neither is saved. On the
public door a caller (user, workspace, client) gets 10 calls per UTC hour; the
next answers with a tool error saying when to retry. A brand in another
workspace, an unknown id or an empty `brand_id` answers "Brand not found." with
`isError: true`; a user without `growth.write` gets a plain permission error.
PocketPaw's own agents get the same tool, input and result on the in-process
`pocketpaw_growth` server, with no rate limit. Both doors write through
`growth.social.service.update_agent_watch_list`, which checks `growth.write`
itself.

Every `tools/call`, including an unknown tool or bad arguments, is recorded
through the workspace audit (`workspace.agent.tool_executed`, tool server
`public_mcp`, so the owner sees it on the activity page) and as one line on the
`pocketpaw_ee.cloud.public_mcp.audit` logger: tool name, workspace id, user,
client id (one cleaned line) and `ok` or `error`. Each refusal (401, 403, 405,
413, 429) logs a fixed reason. Arguments and tokens are never logged.

Smoke test against a running LOCAL backend (never production):
`MCP_URL=http://localhost:8888/mcp MCP_TOKEN=ppat_... uv run python scripts/public_mcp_smoke.py`.
Add `SMOKE_CREATE="a one-page site for a bakery"` to also create a site and poll
it until it is no longer building, and `SMOKE_PUBLISH=1` to publish it after.

## Companion — pet agent

The user's companion pet is a normal agent in their active workspace: private,
owned by them, tagged `companion`, slug `companion-<user_id>`, `soul_enabled`
with an OCEAN preset derived from three onboarding answers. All routes need a
session.

| Method | Path | Body | Response |
|---|---|---|---|
| `GET` | `/api/v1/companion/agent` | none | `{agent_id, created: false, voice}`; 404 `companion_agent.not_found` before onboarding |
| `POST` | `/api/v1/companion/agent` | `{name?, energy: calm\|playful, tone: gentle\|straight, curiosity: steady\|curious, voice?}` | `{agent_id, created, voice}`; a repeat call returns the existing pet with `created: false` |
| `GET` | `/api/v1/companion/voices` | none | `{voices: [...], default, voice_call}`: Deepgram Aura-2 model ids; `voice_call` is true when the `COMPANION_VOICE` flag is on |
| `POST` | `/api/v1/companion/voice/rooms` | `{session_id?}` | `{room, token, url, expires_at, session_id}`; 404 `companion.disabled` while `COMPANION_VOICE` is off |
| `POST` | `/api/v1/companion/voice/rooms/{room}/end` | none | `{room, ended: true}`; ends the caller's own room (404 `companion.room_not_found` otherwise), flag or not |
| `GET` | `/api/v1/companion/voice/budget` | none | `{seconds_per_day, seconds_used, seconds_left, resets_at}`: the caller's own voice allowance today (UTC); `seconds_per_day` and `seconds_left` are null on an uncapped plan; works with the flag off |

An unknown `voice` is refused with 422 `companion.unknown_voice`. The voice is
stored as `agent.config.voice.voice_id`. `POST` carries the same `agent.create`
action gate as `POST /agents`. The pet is tracked by a `companion_pets` row,
unique per (workspace, user), so concurrent first calls create one pet; if the
preferred slug is already taken the pet gets a suffixed slug rather than a 409.

A chat turn on a session-scoped chat with surface `companion` and no explicit
`agent_id` runs as the caller's pet (`companion.service.companion_agent_id`);
with no pet yet it falls back to the session's own agent.

The voice room runs the same way. `session_id` is the open chat session (it goes
through the same companion-surface resolver, so a foreign or deleted one is
refused before a room is made); without it a new session is created on the pet,
or on the workspace default agent before onboarding. The bot speaks in the pet's
voice (`voice_of`). Each spoken user turn and reply is written to that session,
so it shows in the text thread and feeds the pet's soul; the reply is also
broadcast as `message.new` with `group` = the session id. The user receives
`companion.voice_state` (`listening` | `thinking` | `talking` | `idle`) with the
room name. A user has one voice room at a time (a new one ends the last), and the
bot leaves a room nobody joins within 30 s.

Voice time is metered per user, not per workspace, on the `daily_usage` meter
`companion_voice_seconds` (UTC day), against the plan's
`companion_voice_seconds_per_day` (`billing/plans.py`; Free reads
`POCKETPAW_COMPANION_VOICE_FREE_SECONDS`, default 600). The workspace call budget
does not apply to these rooms, and they write no Meeting rows. Creating a room
reserves its whole session up front (the smaller of `COMPANION_VOICE_MAX_SECONDS`
and what is left) with one atomic claim, so parallel requests or other workers
cannot overspend; with under 15 s left, or when the claim fails, the answer is
402 `billing.voice_limit`. When the budget is what ends the session, the pet says
a short goodbye first. When the room ends, by any path, the unused part is
refunded once: everything when nobody joined, the reservation minus the time
since the human joined otherwise. If the join time cannot be read, the refund
fails, or the server restarts, the reservation stays charged.
