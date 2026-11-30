# ee/pocketpaw_ee/sites/dto.py — request/response DTOs for the Sites control
# plane. Distinct request and response shapes per the cloud 4-file rules: a body
# model (``*Request`` / ``*Update``) is never reused as a response.
#
# ``SiteResponse`` is the one wire shape for a site, mapped from the document in
# ``service._to_response``; every field defaults so rows written before it existed
# still serialize. Owner switches (``badge_hidden``, ``ai_training_allowed``) are the
# stored PREFERENCE and reach the live page on the next publish. ``generation`` /
# ``generation_session_id`` (list row and by-pocket status) say whether the agent
# run that created the site is still building it; None on deployed sites. Status and
# analytics responses carry counts and states only, never diagnostics text.
# Length caps on owner-typed text live here, so an over-long value is a 422 at the
# edge rather than a silently truncated record.

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator


def utc_iso(moment: datetime | None) -> str | None:
    """A stamp as ISO-8601 in UTC with an explicit offset, or None.

    Mongo stores datetimes with no zone, so a value written tz-aware reads back
    NAIVE; it was UTC when written, so a naive value is tagged UTC. A zone-less ISO
    string on the wire is parsed by the browser as LOCAL time, which put "Last
    deployed" hours off for anyone outside UTC. Every timestamp the sites API
    returns goes through here (string fields) or ``UtcDateTime`` (typed fields).
    """
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat()


# A datetime field that serializes as ``utc_iso`` does: UTC with an offset.
UtcDateTime = Annotated[datetime, PlainSerializer(utc_iso, return_type=str, when_used="json")]


class PublishRequest(BaseModel):
    # ``site_plan_key`` (BC-10) is the OPTIONAL per-site plan tier the site is
    # published on. Only the SITE-SCOPED rungs are valid here (free | site | staff
    # — see ``billing.site_plans``); an org flat (studio | agency) covers a whole
    # workspace and ``_apply_site_plan`` refuses it rather than stamping it on one
    # site. Legacy names (basic | pro | business) still resolve. Omitted defaults
    # to the base tier in ``publish_pocket``; a higher tier resells its Cloudflare
    # features when a custom domain is later added.
    pocket_id: str
    site_plan_key: str | None = None
    # A project site's pending D1 migration that would delete rows the site holds
    # (DROP TABLE / DROP COLUMN / DELETE without WHERE) is refused unless the owner
    # confirms it with this. See ``sites.project_d1``.
    confirm_destructive_migrations: bool = False
    # Durable Object classes whose stored data the owner agreed to delete (a pending
    # ``deleted_classes`` / ``renamed_classes`` migration). Only the owner's publish
    # dialog sends it. See ``sites.durable_objects``.
    confirm_do_data_loss: list[str] = Field(default_factory=list)
    # The owner chose to go live although the draft still shows placeholders, a
    # made-up phone number or a form that saves nothing (409 ``sites.publish_blocked``
    # lists them). See ``sites.publish_gate``.
    confirm_placeholders: bool = False


class SitePlanRequestBody(BaseModel):
    """Body for POST /sites/plan-requests — ask an admin to put a site on a paid
    plan. Same two fields a publish takes, because it describes the same
    purchase; the difference is who is allowed to make it happen."""

    pocket_id: str
    site_plan_key: str


class EnhancePromptAnswer(BaseModel):
    """One answer to a question a previous enhance call asked."""

    question: str = Field(max_length=300)
    answer: str = Field(max_length=1000)


class EnhancePromptRequest(BaseModel):
    """Body for POST /sites/enhance-prompt: the composer text, plus answers when
    the user is replying to the questions a thin prompt came back with.

    ``model`` is the composer's picked model, validated like the chat body's
    per-send ``model`` (it can reach a CLI launch); ``None`` runs the agent's
    own model. ``agent_id`` names the agent to run on; ``None`` is the
    workspace's default agent, the one a Sites chat turn talks to."""

    prompt: str = Field(min_length=1, max_length=4000)
    answers: list[EnhancePromptAnswer] | None = Field(default=None, max_length=5)
    model: str | None = Field(default=None, max_length=100, pattern=r"^[A-Za-z0-9._:/-]+$")
    agent_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class EnhancePromptResponse(BaseModel):
    """``prompt`` is the brief to put back in the composer (the original when
    ``changed`` is false); ``questions`` is non-empty only when the prompt was too
    thin to enhance without asking. ``reason`` says why: ``enhanced`` (changed),
    ``questions``, ``unchanged`` (the model had nothing to add), ``failed`` (no
    agent, backend error, timeout, bad reply, guard failure), ``rate_limited`` or
    ``billing`` (out of credits, over quota, or a model early access can't use).
    ``sources`` lists the links in the prompt whose page was read and used for an
    enhanced brief (empty otherwise)."""

    prompt: str
    questions: list[str] = Field(default_factory=list)
    changed: bool = False
    reason: Literal["enhanced", "questions", "unchanged", "failed", "rate_limited", "billing"] = (
        "unchanged"
    )
    sources: list[str] = Field(default_factory=list)


class SitePlanRequestResponse(BaseModel):
    """Ack for a filed site-plan request.

    ``action_id`` is the pending Instinct Action an admin approves in The Tray —
    returned so a client can link straight to it rather than telling the employee
    to go looking. Deliberately carries NO site fields: nothing was published and
    nothing was charged, and a SiteResponse here would read like it had been."""

    action_id: str
    status: str
    site_plan_key: str
    monthly_price_usd: int


class MakeEditableRequest(BaseModel):
    """Body for POST /sites/by-pocket/{pocket_id}/editable (SE-2b). The builder
    origin is optional — the service falls back to the configured dashboard
    origin (PAW_SITES_BUILDER_ORIGIN) when it is omitted, so the body may be
    empty."""

    builder_origin: str = ""


class SiteResponse(BaseModel):
    id: str
    pocket_id: str
    name: str
    # SM-1: the owner's blurb, or "" when they have not written one. The card
    # falls back to the host / script name, so empty is a normal state and not a
    # missing value.
    description: str = ""
    script_name: str
    deployed: bool
    signed_key: str
    url: str = ""
    # VS-4: the name-based address this site serves at (``acme-bakery``), or None for a
    # site still on ``paw-site-<id>``.
    slug: str | None = None
    # VS-4: the address a rename reserved, which goes live on the site's NEXT publish.
    # None when no rename is waiting.
    slug_pending: str | None = None
    # SE-2b: the builder origin the site was published with, or "" for a normal
    # (non-editable) site. Non-empty means the page carries the edit-bridge.
    builder_origin: str = ""
    # P2b: ISO-8601 timestamp of the most recent successful live deploy, or None
    # before the first deploy (a preview-only / never-deployed pocket reads None).
    deployed_at: str | None = None
    # ISO-8601 timestamp of when the Site row was created — the doc's ``createdAt``,
    # which every TimestampedDocument has carried since day one. This only surfaces
    # it.
    #
    # It exists because ``deployed_at`` above is None for every DRAFT, and
    # draft-first create means most of a real workspace is drafts. The gallery
    # orders by "most recent", so with only ``deployed_at`` on the wire the entire
    # draft population had NO ordering key and fell through to alphabetical — a site
    # created a minute ago rendered under "About". None only for a doc that somehow
    # predates the base model's field, so the client still degrades to name order
    # rather than crashing.
    created_at: str | None = None
    # DS-1a: the source pocket's authoring pattern ("dynamic" | "landing" | ...),
    # resolved from Pocket.pattern (it lives on the pocket, not the Site). "" when
    # the pocket has no pattern or could not be resolved. Lets the frontend badge
    # dynamic sites in the gallery without a second fetch.
    pattern: str = ""
    # SR-9: the source pocket's authoring engine ("svelte" | "ripple"), resolved
    # from Pocket.engine (it lives on the pocket, not the Site) — the sibling of
    # ``pattern`` above. Lets the gallery badge each card's engine (Custom vs
    # Ripple) without a second per-site fetch. "" when the pocket predates the
    # engine field or could not be resolved (the card shows no engine badge).
    engine: str = ""
    # The site's edit/build flags (``engines.site_capabilities``): {select, text,
    # code, build_log, design, sections, structure, upgradable, has_database,
    # data_viewer}. Set
    # on the list read for every resolved pocket, whatever its engine; None where
    # ``engine`` is "".
    capabilities: dict[str, bool] | None = None
    # charge-first: the Dodo annual-checkout link for a PAID-tier publish. A paid
    # publish creates the site as PENDING (deployed=False) and returns this link
    # the caller redirects the buyer to; the site deploys + goes live only after
    # the ``subscription.active`` webhook confirms payment. None for a free/base
    # publish (which deploys immediately) and for any non-publish response.
    # DP0-4: where a dynamic site sits in the durable D1 provision job
    # ---- per-site billing state (BC-9) -------------------------------------
    # The frontend has declared and branched on these since BC-9: SiteSummary types
    # all three, and the [siteId] page gates its "awaiting checkout" bar on
    # ``subscription_status === "pending"``. None of them was ever mapped onto the
    # wire, so every read came back ``undefined``, every fallback took the "no
    # per-site sub" branch, and a paid site rendered identically to a free one. The
    # optional ``?`` on the TS fields is what kept it quiet — nothing throws when a
    # field that is always absent is always absent.
    #
    # All three live on the Site document already, so sending them costs no query.
    #
    # ``plan_tier`` is "" rather than None when unstamped, so "this site has no
    # tier" and "the backend did not send a tier" stay distinguishable on the wire.
    plan_tier: str = ""
    subscription_status: str = "none"
    renewal_date: str | None = None
    # WHAT THIS PERIOD HAS ALREADY BEEN PAID FOR, in whole USD, so the builder can
    # show what switching plans actually costs instead of the tier's sticker price.
    #
    # The two numbers differ for every move except a first purchase: an upgrade
    # charges only the difference against this, and a downgrade charges nothing.
    # Without it on the wire the plan cards can only show the full monthly price,
    # which for a site already on a paid rung is never the amount that will be
    # taken — so the one screen where a customer is deciding how to spend money
    # quotes them a figure the publish will not charge.
    period_paid_usd: int = 0
    # Is this plan already scheduled to close at ``renewal_date``?
    #
    # Without it the Billing tab cannot tell the two states apart: a site running
    # normally and a site whose last month is running out both read as an active
    # paid plan with a renewal date, because that is exactly what they are. The
    # difference is whether that date is the next charge or the end — and showing
    # "renews on the 14th" to somebody who cancelled is how a cancellation gets
    # made twice, or gets escalated as one that did not take.
    plan_cancels_at_period_end: bool = False
    # VS-3: the owner's "hide the PocketPaw badge" preference, read straight off the
    # doc. It is only the PREFERENCE: whether the published page actually carries
    # the badge also depends on the plan (``GET /sites/{id}/entitlements`` ->
    # ``badge_required``). A free site can read True here and still be badged. True
    # for every row that predates the field, matching the model default.
    badge_hidden: bool = True
    # AV-1: whether the generated robots.txt lets AI TRAINING crawlers in. False (the
    # default) blocks them; search/assistant crawlers are allowed either way.
    ai_training_allowed: bool = False
    # (none | provisioning | provisioned | failed). A DYNAMIC-site publish does NOT
    # deploy inline — it enqueues the ``provision_site`` job and returns immediately
    # with ``provision_status="provisioning"`` (``deployed=False``); the site goes
    # live only when the job finalizes. "none" for a static site (deploys inline).
    provision_status: str = "none"
    # DP0-4: the id of the ``provision_site`` job a dynamic publish enqueued, so the
    # caller can poll the job. None for a static publish, and None on a single-flight
    # no-op (a second publish while already provisioning does not enqueue a job).
    provision_job_id: str | None = None
    # ── SG-9i: the ephemeral-build lane's state, on the wire ────────────────
    # ``build_status`` — none | queued | building | built | failed.
    #
    # ``queued`` is the reason this pair exists at all. Once builds run in an ephemeral
    # sandbox behind a concurrency cap, a publish can WAIT before it starts, and a
    # queued build is indistinguishable from a hung one unless the wire says which it
    # is. Without this the cap converts a crash into a support ticket.
    #
    # A client MUST treat an unrecognised status as in-progress rather than as an
    # error: this vocabulary will grow, and a client that errors on unknown values
    # turns every future state addition into a visible outage.
    build_status: str = "none"
    # The build job's id, so a caller can poll it. Unlike ``provision_job_id`` — which
    # comes from a transient PrivateAttr and therefore only exists on the response that
    # enqueued it — this is read from a PERSISTED field, so a client that reloads mid-
    # build still gets it. That matters precisely because a queued build is the case
    # where the user reloads.
    build_job_id: str | None = None
    # SL-3: WHY the build reached ``build_status`` — a fixed ``"<rung>:<cause>"``
    # identifier from ``sites/build_job.py`` (e.g. ``build_failed:install_failed``,
    # ``infra_lost:build_killed_by_signal_137``), read from the persisted
    # ``Site.build_reason``. None when no build has settled.
    #
    # WITHOUT THIS ON THE WIRE, ``build_status="failed"`` IS UNACTIONABLE, which is the
    # exact failure the field was added to prevent: the row can say a build failed and
    # nothing can say whether the user's code broke or we lost the container — and those
    # two need opposite responses from whoever is looking at it.
    #
    # SAFE TO SURFACE, and that is a property of the WRITER, not of this field: the
    # vocabulary is closed on both halves and the build's stderr never enters it (a
    # build's error text is the user's own code and can carry a token pasted into a
    # config). A client may split on the colon to group by rung; it must not assume the
    # set of rungs is closed forever, for the same reason it must not error on an
    # unrecognised ``build_status``.
    build_reason: str | None = None
    # Is the agent run that CREATED this site still working on it? ``generating`` |
    # ``waiting`` (that run ended on an unanswered ``ask_user``) | ``ready``; None =
    # never tracked (behave as before). Resolved on read (``sites.generation``), and
    # always None for a deployed site. Independent of ``build_status`` and publish.
    generation: Literal["generating", "waiting", "ready"] | None = None
    # The chat session the creating run lives in, so a reload can reattach to it.
    generation_session_id: str | None = None
    # SI-4: the persisted import summary for an IMPORTED site — {pages: [{path,
    # title}], asset_count, asset_bytes, forms: [{page, original_action, rewired}],
    # scripts, warnings} (from-url adds status/source_url). None for every
    # non-imported site, so the field is backward-compatible and empty-safe.
    import_report: dict[str, Any] | None = None
    # SC-1: the stored URL of a screenshot of this site's live page (an uploads
    # link, e.g. "/api/v1/uploads/{id}"), read from the Site doc. This is what
    # turns a gallery card from a title and three pills into a picture of the
    # actual page. Written by a best-effort background capture scheduled from the
    # tail of a successful deploy, so it is None until one lands — and None
    # whenever the capture failed, the site has no public url yet, or Cloudflare
    # Browser Rendering is unconfigured. The card falls back to its text layout on
    # None, so the field is optional and backward-compatible.
    #
    # SC-3 — WHEN THIS CHANGES (the refresh policy, written down so a reader does
    # not have to infer it from behaviour):
    #   * on EVERY successful deploy, including a republish. A deploy is the only
    #     moment the design is known to have changed, it is user-initiated and
    #     already slow, and it is the only trigger with no staleness window. There
    #     is no TTL and no "only if empty" guard — the republish case is exactly
    #     the one where a picture exists and shows the wrong design.
    #   * on an explicit request to POST /sites/{site_id}/preview-refresh, for the
    #     cases a deploy cannot cover (a capture that failed, a deployment that was
    #     unconfigured then, a draft whose markup only became buildable later).
    # The value is a DIFFERENT uploads link every capture (each one mints its own
    # uuid-keyed row), so a client may treat a changed value as new art and a
    # cached one as unchanged — nothing ever overwrites bytes behind a stable URL.
    preview_image_url: str | None = None
    # 2026-09-02: the site's own icon, as a data: URI, for the gallery card's mark
    # chip. Until now that chip was a hard-coded globe tinted by a hash of the site
    # id, so every card in a gallery wore the same glyph.
    #
    # A data: URI and not an uploads link, which is the one way this field differs
    # from ``preview_image_url`` directly above. A screenshot is a 1280x800 PNG and
    # needs blob storage behind the auth-gated ``/api/v1/uploads/{id}``, which is
    # why the card resolves that one through a per-card grant. An icon is a few KB,
    # so it rides on the wire and the card can paint it with no second request —
    # see ``sites.favicon`` for the cap that keeps a list response bounded.
    #
    # WHEN IT CHANGES: looked up on every successful deploy (a republish included,
    # for the reason the screenshot policy above gives) and from the tail of a draft
    # capture. None whenever the site declares no icon we can use, the page could
    # not be read, or the icon was over the cap; the card falls back to the globe,
    # which is exactly the pre-existing card, so this is never a gate on anything.
    favicon_url: str | None = None
    # A CONNECTED site: a Paw Bar concierge on a website the customer hosts
    # themselves (``mint_foreign_site``). There is no Worker behind it, so
    # ``deployed`` is False and ``url`` is "" for its whole life. Without this flag
    # the gallery reads such a row as a draft that was never published and opens
    # it in the builder over an empty pocket. ``allowed_origins`` names the hosts
    # the embed answers on, which is what the card shows instead of a URL. Neither
    # is a secret: the origins are public by construction.
    foreign_origin: bool = False
    allowed_origins: list[str] = Field(default_factory=list)
    # A connected site's own page title (<title>, else og:title), read from its
    # verified origin, whitespace-collapsed and capped at 200 chars. "" for hosted
    # sites, before the first read, and for rows that predate the field. The owner's
    # ``name`` is never overwritten with it; the card shows name || this || host.
    origin_title: str = ""


class SiteExportResponse(BaseModel):
    """One export of a site's data — the copy its owner keeps after a delete.

    ``status`` is the field to read first and the only one the delete cascade acts
    on: it treats ONLY ``ready`` as satisfying its precondition, so a ``failed``
    export blocks the destroy rather than letting it proceed over data nobody kept.
    ``size_bytes`` and the counts come from the export itself, not from a re-read of
    a database that is about to be deleted.
    """

    id: str
    site_id: str
    pocket_id: str = ""
    site_name: str = ""
    # pending | ready | failed. An unrecognised value must be treated as NOT ready.
    status: str = "pending"
    # A sentence we wrote, never a raw driver or Cloudflare error — every site
    # reader in the workspace can see it.
    error: str = ""
    size_bytes: int = 0
    table_counts: dict[str, int] = Field(default_factory=dict)
    lead_count: int = 0
    # "sql" when the download includes a full SQL dump of the site's own D1 database
    # (``database.sql`` in the bundle); "" when it has none.
    database_dump: str = ""
    created_at: str | None = None
    # When the sweeper will purge these bytes. Surfaced so the UI can say how long
    # the owner has to download it rather than implying it is kept forever.
    expires_at: str | None = None


class SiteDeleteQueuedResponse(BaseModel):
    """Answer of ``DELETE /sites/{site_id}`` — 202, with the job handle.

    202 AND NOT 204. The site is still serving when this returns: the teardown is a
    durable job over an ordered cascade, and a 204 would be a simpler contract and a
    lie. The client polls ``GET /sites/{site_id}/delete-status`` from here.

    ``status`` is typed ``str`` rather than a literal for the same reason the poll's
    is — see :class:`SiteDeleteStatusResponse`.
    """

    site_id: str
    #: ``"queued"`` on the happy path. A request that arrives while an earlier attempt
    #: still holds the slot reports THAT attempt's status instead, because the site is
    #: already being deleted and a conflict the caller cannot act on would be noise.
    status: str = "queued"
    #: Mirrors ``Site.delete_job_id``. Persisted rather than transient because a queued
    #: destructive job is exactly when someone reloads the page.
    job_id: str | None = None


class SiteDeleteStatusResponse(BaseModel):
    """Answer of ``GET /sites/{site_id}/delete-status``.

    THIS ENDPOINT 404s ON SUCCESS, and that is the contract rather than an edge case.
    The cascade's last step deletes the Site document, and ``delete_status`` is a field
    on that document — so a completed delete has nothing left to report a status on.
    There is deliberately no terminal ``"deleted"`` value here; adding one would mean
    keeping the row the delete exists to remove, and the shipped client reads the 404
    as its success signal.

    ``delete_status`` is a plain ``str`` on purpose. The client treats any value it
    does not recognise as STILL RUNNING, which only works if an unknown value can
    reach it — a stricter type here would push a future status through validation and
    turn "we added a phase" into "the poll stops on a live teardown".
    """

    site_id: str
    #: none | queued | exporting | tearing_down | failed. Read via the client's
    #: helpers, never by comparing the string at a call site.
    delete_status: str = "none"
    #: WHY a delete stopped, as ``"<step>:<cause>"`` — the same two-part shape
    #: ``build_reason`` uses, so a consumer parses it once. The cause half is a fixed
    #: machine token from ``delete_cascade._classify``, never raw provider text.
    delete_reason: str | None = None
    #: Step name -> outcome: the resume ledger. A re-entered job skips every step
    #: recorded here, which is what makes a retry a resume rather than a repeat.
    delete_ledger: dict[str, str] = Field(default_factory=dict)
    #: The ``SiteExport`` holding the customer's data, captured before anything was
    #: destroyed. An ID and not a URL: the export outlives the site precisely because
    #: it is NOT stored on the document the cascade deletes.
    delete_export_id: str = ""
    delete_job_id: str | None = None


class SlugAvailability(BaseModel):
    """``GET /sites/slug-available``: may this address be taken, and if not, why.

    ``normalized`` is what the raw input becomes (``Acme Bakery!`` -> ``acme-bakery``)
    and is what ``PUT /sites/{id}/slug`` would reserve. ``reason`` is None when
    ``available``; otherwise ``invalid`` (shape), ``reserved`` (a name the platform
    keeps, including anything under ``paw-``), ``taken`` (another site has it or is
    moving to it, or a Worker by that name exists) or ``held`` (another workspace gave
    it up within the last 30 days). ``suggestion`` is a free alternative, when one is
    found."""

    available: bool
    normalized: str
    reason: Literal["invalid", "reserved", "taken", "held"] | None = None
    suggestion: str | None = None


class SiteStyleOut(BaseModel):
    """One Refero style tile in the create picker. ``id`` is the style's UUID (what
    the client sends back in ``surface_meta.style_ids``); ``preview_url`` is always
    an https URL on Refero's image host; ``url`` is the style's Refero page."""

    id: str
    title: str
    description: str
    preview_url: str
    url: str | None = None


class SiteStylesResponse(BaseModel):
    """``GET /sites/styles``: ``configured`` is False when this deploy has no Refero
    token (the client skips the picker). ``styles`` is empty on an upstream failure
    or no matches, never a 5xx."""

    configured: bool
    styles: list[SiteStyleOut] = Field(default_factory=list)


class SlugRenameRequest(BaseModel):
    """``PUT /sites/{id}/slug``: the address to move this site to on its next publish.
    Raw input; the service normalizes it exactly as the availability check does."""

    slug: str = Field(..., max_length=200)


class SiteMetadataUpdate(BaseModel):
    """PATCH body for a site's own title and blurb.

    THREE-WAY, exactly like ``SiteClientUpdate``: a field absent from the body is
    left alone, while an explicitly-sent empty string clears it. ``model_fields_set``
    is what tells the two apart, so the service must read the un-dumped model — a
    caller editing only the description cannot blank the name it never sent.

    A name of only whitespace is refused rather than accepted-and-trimmed-to-empty.
    The name is the site's identity in the gallery AND the string the delete
    confirmation asks the owner to type back; a site that renders as "" there would
    make the type-to-confirm gate unsatisfiable.
    """

    name: str | None = None
    description: str | None = None

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not v.strip():
            raise ValueError("name cannot be empty")
        if len(v) > 200:
            raise ValueError("name must be 200 characters or fewer")
        return v

    @field_validator("description")
    @classmethod
    def _cap_description(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 500:
            raise ValueError("description must be 500 characters or fewer")
        return v


class SiteBrandingUpdate(BaseModel):
    """PATCH body for a site's branding switches (VS-3).

    One REQUIRED field rather than the three-way shape ``SiteMetadataUpdate`` uses:
    there is a single switch, so an empty body has nothing to mean and is a 422.
    ``badge_hidden=True`` needs a plan that grants badge removal (402 otherwise);
    ``False`` is always accepted.
    """

    badge_hidden: bool


class SiteAiVisibilityUpdate(BaseModel):
    """PATCH body for a site's AI-crawler policy (AV-1). One required switch:
    ``ai_training_allowed`` opts the site in to AI-training crawlers in its generated
    robots.txt. Search and assistant crawlers are never blocked."""

    ai_training_allowed: bool


class SitePreviewRefreshResponse(BaseModel):
    """The result of an explicit preview re-capture (SC-3) —
    POST /sites/{site_id}/preview-refresh.

    ``preview_image_url`` is the NEWLY stored image, never the previous one: the
    endpoint only answers 200 once a capture has landed and been recorded on the
    Site. Everything else (Cloudflare unconfigured or refusing, a draft with no
    buildable markup) surfaces as an error, because unlike the deploy-triggered
    capture this one was asked for by a person who is watching — the never-fail
    rule protects publishes, not this call.
    """

    site_id: str
    preview_image_url: str


class SitePreviewResponse(BaseModel):
    """Draft content to render in the in-app builder Preview tab. ``engine``
    selects the shape of ``content``: "ripple" → a rippleSpec object; "svelte" →
    a {path: contents} source map. ``content`` is None when there is nothing
    drafted yet. Mirrors the frontend SitePreviewResponse (core/sites/types.ts)."""

    pocket_id: str
    engine: str
    content: dict[str, Any] | None = None


class DevPreviewResponse(BaseModel):
    """The live Vite dev-server URL for a pocket's EDITING preview (Phase 2 / P2a).
    ``url`` is a localhost address (http://127.0.0.1:<port>/) the builder iframe
    frames so edits hot-reload over Vite HMR in ~ms, instead of a full per-edit
    rebuild. This is the editing preview only — publish still does the full prod
    build + workerd smoke."""

    pocket_id: str
    url: str


class SiteVerificationSummary(BaseModel):
    """PP-2: the ``/status`` view of a site's verification (contract §6).

    ``status`` is passed | failed | unverified | pending | none (never verified, or the
    source changed since). ``content_hash`` names the render it describes. Deliberately
    has NO field that could carry a message: ``extra="forbid"`` makes adding one a
    visible schema change, not a quiet leak.
    """

    model_config = ConfigDict(extra="forbid")

    status: str = "none"
    error_count: int = 0
    checked_at: str | None = None
    content_hash: str | None = None


class SiteStatusResponse(BaseModel):
    """Authoritative draft/published + is_live state for a pocket, so the builder
    labels accurately even before the site appears in the gallery list. ``status``
    is "draft" (no published version) or "published"; ``is_live`` is the ONLY
    signal that earns a "Live" badge — it requires a published version AND a real
    successful deploy (the Site doc's ``deployed``), never an optimistic stamp.
    ``has_unpublished_changes`` is True when a draft version is newer than the
    published one (edits the publish would ship). ``site_id`` carries the deployed
    Site's id when one exists. Mirrors the frontend SiteStatusResponse
    (core/sites/types.ts); ``has_unpublished_changes`` defaults False so the field
    is backward-compatible for callers that do not yet read it."""

    pocket_id: str
    status: str  # draft | published
    is_live: bool
    has_unpublished_changes: bool = False
    site_id: str | None = None
    # PERF-1: the canonical live url of the pocket's deployed site (the address the
    # latest build serves at). None when no deployed site exists.
    url: str | None = None
    # P2b: ISO-8601 timestamp of the pocket's most recent successful live deploy,
    # read from the canonical Site doc's ``deployed_at``. None when the pocket has
    # never been deployed (no Site doc, or a pre-P2b row that predates the field).
    deployed_at: str | None = None
    # DS-1a: the source pocket's authoring pattern ("dynamic" | "landing" | ...),
    # resolved from Pocket.pattern. "" when the pocket has no pattern. Same field
    # the list response carries, so a by-pocket status read can badge a dynamic
    # site too.
    pattern: str = ""
    # SR-9: the source pocket's authoring engine ("svelte" | "ripple"), resolved
    # from Pocket.engine — the same field the list response carries, so a by-pocket
    # status read can badge the engine too. "" when unresolved / pre-engine row.
    engine: str = ""
    # The same ``capabilities`` the list row carries (``engines.site_capabilities``).
    # None when the pocket could not be resolved.
    capabilities: dict[str, bool] | None = None
    # SC-1: the stored URL of a screenshot of the pocket's live site — the same
    # field the list response carries, so a by-pocket status read can show the
    # page too. None until a capture lands (and whenever one failed, the site has
    # no public url, or Cloudflare Browser Rendering is unconfigured).
    #
    # SC-3 — same refresh policy as ``SiteResponse.preview_image_url`` above, which
    # is the fuller write-up: re-captured on every successful deploy (so a
    # republish updates it), plus POST /sites/{site_id}/preview-refresh on demand,
    # and the value is a different uploads link every capture.
    preview_image_url: str | None = None
    # 2026-09-02: the site's own icon as a data: URI — the same field the list
    # response carries (see ``SiteResponse.favicon_url`` above for the full
    # write-up), duplicated onto the by-pocket read for the same reason
    # ``preview_image_url`` already is: a builder polling by pocket has nowhere else
    # to look. None until a lookup lands, and whenever the site declares no icon.
    favicon_url: str | None = None
    # ── SL-3: the build lane's state on the BY-POCKET read too ──────────────────
    # The same three fields ``SiteResponse`` carries (see there for the full write-up
    # of each). They are duplicated onto this DTO for the same reason ``deployed_at`` /
    # ``pattern`` / ``engine`` / ``preview_image_url`` already are: this is the read a
    # builder polls BY POCKET, and it is the only GET keyed on a pocket id, so a client
    # watching a build it just triggered has nowhere else to look. Without them a badge
    # would have to fetch the whole gallery list to find one site's build state.
    #
    # All three default to the "no build has happened" values, so a pocket with no Site
    # doc, and every row that predates the fields, reads as "nothing building" rather
    # than as an error.
    build_status: str = "none"
    build_reason: str | None = None
    build_job_id: str | None = None
    # The same ``generation`` pair ``SiteResponse`` carries (see there): the by-pocket
    # read is what the builder polls after a reload. None with no Site doc.
    generation: Literal["generating", "waiting", "ready"] | None = None
    generation_session_id: str | None = None
    # ── The site's BILLING state on the by-pocket read ──────────────────────────
    #
    # The frontend has declared these on its own ``SiteStatusResponse`` since BC-11
    # and the Billing tab prefers them over the gallery summary row — "the
    # authoritative status", its comment says. This DTO never carried them, so
    # every one of those reads was ``undefined`` and silently fell through to the
    # summary. Nothing broke, which is why it survived: the fallback is the same
    # data one fetch staler. It stops being harmless now that applying a plan
    # changes these fields and the panel re-reads them to price the NEXT change —
    # a stale ``period_paid_usd`` quotes an upgrade at a month the customer has
    # already paid.
    #
    # Defaults are the "no plan" values, so a pocket with no Site doc and every
    # pre-field row read as a free site rather than as an error.
    plan_tier: str = ""
    subscription_status: str = "none"
    renewal_date: str | None = None
    period_paid_usd: int = 0
    plan_cancels_at_period_end: bool = False
    # WHICH RAIL IS PAYING: "plan" (the workspace subscription carries this site),
    # "credits" (the wallet bought it), "addon"/"subscription" (sold before the
    # 2026-09-05 cutover), or "" (free floor).
    #
    # On the wire because the Billing tab cannot otherwise tell the two paid
    # states apart: a carried site and a bought site both read tier ``staff``,
    # status ``active``. Only the rail says whether the number beside it is a
    # price the customer pays or an inclusion they already have, and showing
    # "$19/month" against a site their plan carries is the kind of wrong that
    # generates a support ticket about a charge that never happened.
    billing_rail: str = ""
    # THE WORKSPACE'S SITE SLOTS: how many the plan carries and how many are taken.
    # ``plan_sites_included`` is None for an uncapped plan (Enterprise) and 0 for
    # one that carries none.
    #
    # Here rather than on ``/entitlements`` because the storefront needs BOTH
    # halves to price the next publish, and the used count is a question about
    # sites — it belongs with the read that already owns them. Costs one indexed
    # count on a read that already does several.
    plan_sites_used: int = 0
    plan_sites_included: int | None = None
    # "Paw Pro" — the WORKSPACE plan's display name, so the Billing tab can say
    # "included in Paw Pro" rather than "included in your plan".
    #
    # Sent from here rather than looked up on the client: the client would have to
    # fetch the plan catalog on a page that needs nothing else from it, and the
    # obvious shortcut — title-casing the key — turns "pro_max" into "Pro Max"
    # while the product is called "Paw Pro Max". The catalog is the only place
    # that mapping is right. "" when it cannot be resolved, and every consumer
    # falls back to a generic phrase rather than rendering an empty name.
    workspace_plan_name: str = ""
    # PP-2 — verification of the CURRENT draft source (contract §6). Counts only: the
    # per-error messages are agent-only and never reach this response. Defaults to
    # ``none`` so a pocket that was never verified reads as such.
    verification: SiteVerificationSummary = Field(default_factory=lambda: SiteVerificationSummary())


class OpenDraftResponse(BaseModel):
    """``POST /sites/by-pocket/{pocket_id}/open-draft``. ``opened`` is False on a no-op
    success, and ``reason`` says why: ``already_draft``, ``not_project`` or
    ``draft_workers_off`` (None when opened)."""

    pocket_id: str
    opened: bool
    reason: str | None = None


class DiscardDraftResponse(BaseModel):
    """``POST /sites/by-pocket/{pocket_id}/discard-draft``. ``restored`` is False when
    the source already matched the published version (a no-op success);
    ``rejected_reviews`` counts pending publish reviews the discard closed."""

    pocket_id: str
    restored: bool
    discarded_versions: int
    rejected_reviews: int
    published_version_no: int


class SiteVersionResponse(BaseModel):
    """One row of a pocket's version timeline (BP-4). Mirrors the durable
    ArtifactVersion row's reading-relevant fields: ``version_no`` (the monotonic
    ordinal), ``status`` (draft|published|merged|reverted), ``label`` (e.g.
    "Revert to v2"), ``author`` (who wrote it), ``created_at`` (ISO). ``id`` is
    the version id a later revert / request-publish targets."""

    id: str
    version_no: int
    branch: str
    status: str
    label: str | None = None
    author: str | None = None
    created_at: str


class VersionHistoryResponse(BaseModel):
    """The ordered version timeline for a pocket (oldest → newest), returned by
    GET /sites/by-pocket/{pocket_id}/versions. Tenant-scoped."""

    pocket_id: str
    versions: list[SiteVersionResponse]


class RequestPublishResponse(BaseModel):
    """The review Action created by POST /sites/by-pocket/{pocket_id}/request-
    publish (BP-4 Part C). Carries the created Action's id + status so the client
    can show "submitted for review" without re-fetching. ``status`` is "pending"
    on creation (the gate item awaits operator approval)."""

    action_id: str
    status: str
    pocket_id: str
    to_version_id: str
    from_version_id: str | None = None


class AuditFinding(BaseModel):
    """One issue surfaced by the site audit (BP-7). ``check`` is the short check id
    (e.g. "a11y.img_alt"); ``tier`` is "deterministic" for the rule-based core (a
    later "judgment" tier is deferred); ``severity`` is "error" | "warning".
    ``location`` is a {file, hint} pointer (the file + a source snippet). The
    UI feeds ``fix_prompt`` to the EXISTING edit path (edit_svelte_component /
    refine), which lands the fix as a reviewable draft in the Tray — there is no
    separate apply endpoint."""

    id: str
    check: str
    tier: str
    severity: str  # error | warning
    message: str
    fix_prompt: str
    location: dict[str, str] = {}


class AuditResponse(BaseModel):
    """The result of POST /sites/by-pocket/{pocket_id}/audit — the findings for a
    pocket's published-site source. A clean site returns an empty ``findings``
    list. Tenant-scoped; engine selects how the source was read (svelte source map
    vs rippleSpec)."""

    pocket_id: str
    engine: str
    findings: list[AuditFinding] = []


class SiteDataTableInfo(BaseModel):
    """One declared table of a dynamic site, read from the pocket spec's
    ``objects`` (DS-3). ``name`` is the table/object name; ``fields`` is the
    column→type map (the spec's field types); ``primary_key`` is the PRIMARY KEY
    column (empty when the spec did not declare one). This is spec-derived, so it
    is available even when the live D1 data is not reachable (local/dev mode)."""

    name: str
    fields: dict[str, str] = {}
    primary_key: str = ""


class SiteDataTablesResponse(BaseModel):
    """The tables of a dynamic site's data store, for the operator data-view
    (DS-3; backs GET /sites/by-pocket/{pocket_id}/data). The table LIST always
    comes from the pocket spec's ``objects``, so it is populated even when the
    live D1 is not reachable. ``available`` is True only when the rows behind
    those tables can actually be read (a live Cloudflare deploy); it is False in
    local/dev mode with ``reason="live_on_cloudflare_only"`` so the UI degrades
    cleanly — it can show the schema but explain why no rows load."""

    pocket_id: str
    available: bool
    reason: str = ""
    tables: list[SiteDataTableInfo] = []


class SiteDataRowsResponse(BaseModel):
    """The rows of ONE table of a dynamic site's data store (DS-3; backs
    GET /sites/by-pocket/{pocket_id}/data/{table}). ``columns`` is the table's
    declared field names (spec-derived, always present); ``rows`` is the live D1
    rows, CAPPED (the service applies a LIMIT). ``available`` is False in local/dev
    mode (``reason="live_on_cloudflare_only"``) and ``rows`` is then empty, but
    ``columns`` is still listed so the UI can render the table header + an
    explanatory empty state instead of erroring."""

    pocket_id: str
    table: str
    available: bool
    reason: str = ""
    columns: list[str] = []
    rows: list[dict[str, Any]] = []


# A permissive DNS hostname: one or more dot-separated labels, each 1-63 chars of
# letters/digits/hyphens (not starting or ending with a hyphen), at least two
# labels (a registrable name has a TLD). Case-insensitive. This is deliberately
# loose — it accepts any real hostname and only rejects obvious garbage (spaces,
# leading/trailing/double dots, illegal characters, empty labels).
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))+$"
)


class DomainRequest(BaseModel):
    hostname: str

    @field_validator("hostname")
    @classmethod
    def _validate_hostname(cls, v: str) -> str:
        """Reject an obviously-malformed hostname before it reaches Cloudflare.

        Permissive: any real registrable hostname passes; only garbage (spaces,
        bad characters, leading/trailing/double dots, single-label names) fails.
        The trailing-dot FQDN form is normalized away first so ``example.com.``
        is accepted.
        """
        host = (v or "").strip().rstrip(".")
        if not _HOSTNAME_RE.match(host):
            raise ValueError("hostname is not a valid DNS hostname")
        return host


class DomainStatusResponse(BaseModel):
    hostname: str
    cname_target: str
    status: str  # pending | verifying | live | error


class LeafEdit(BaseModel):
    """One native-editor leaf edit (NE-4b): the stable ``uid`` of the edited leaf
    (e.g. ``"Hero:headline:0"``) plus the ``op`` describing the change. ``op`` is an
    open dict — ``{"kind":"setText","html":...}`` or
    ``{"kind":"setProp","name":...,"value":...}`` — because its shape is validated
    downstream by the paw-sites apply-leaf-edit CLI, not at this DTO boundary."""

    uid: str
    op: dict[str, Any]


class LeafEditsRequest(BaseModel):
    """Body for POST /sites/by-pocket/{pocket_id}/leaf-edits (NE-4b): the batch of
    ``{uid, op}`` leaf edits the native editor forwards to persist as a Branch
    draft. An empty batch is rejected by the service (422)."""

    edits: list[LeafEdit]


class LeafEditVerdict(BaseModel):
    """The apply-leaf-edit CLI's per-uid verdict (NE-4b): ``applied`` is whether the
    splice landed; ``reason`` explains a rejection (the caller keeps the whole-file
    re-author for that leaf). ``reason`` is None on an applied edit."""

    uid: str
    applied: bool
    reason: str | None = None


class LeafEditsResponse(BaseModel):
    """Response of POST /sites/by-pocket/{pocket_id}/leaf-edits (NE-4b): the pocket
    id plus one verdict per forwarded edit, in submission order."""

    pocket_id: str
    results: list[LeafEditVerdict]


class HtmlArmedSourceResponse(BaseModel):
    """Response of GET /sites/by-pocket/{pocket_id}/html-armed-source (HE-9).

    ``source`` is the pocket's html source map with ``data-uid`` stamped on every
    editable leaf — the document the builder should render in its srcdoc so a click
    resolves to a uid the write path can address. Stamping is an offset splice, so it
    is byte-identical to the authored source apart from the inserted attributes.

    ``manifest`` is the leaf list behind those uids (file, spans, edit kind), which the
    browser adapter reads to know what is editable and how.

    Both are re-derived per call. A cached manifest is stale the moment an edit lands,
    because spans shift under a splice — callers re-arm, they do not cache.
    """

    pocket_id: str
    source: dict[str, str]
    manifest: list[dict[str, Any]]


class ImportFromUrlRequest(BaseModel):
    """Body for POST /sites/import/from-url (SI-4): the site URL to crawl-import.
    Shape validation (http(s), real host, length cap) runs in the import service so
    direct service callers are covered too; the crawler itself is the next stacked
    slice — this endpoint only queues.

    ``mode`` (IR-2a) picks what the URL is FOR. ``copy`` mirrors the source's own
    bytes into an html site, which is what this endpoint has always done. Anything
    else reads the URL as a DESIGN REFERENCE and captures a brief to regenerate a
    native site from.

    IT DEFAULTS TO ``copy`` ON PURPOSE, and IR-7 flips it. Today's client sends
    only ``url`` and reads ``site_id`` out of the response to navigate; defaulting
    to rebuild would hand that client a ``brief_id`` it does not understand and
    break the shipped button before the picker exists. Flip the default in the
    same PR that ships the picker, not before.
    """

    url: str
    mode: Literal["copy", "rebuild"] = "copy"


class ImportFromUrlResponse(BaseModel):
    """202 body of POST /sites/import/from-url (SI-4).

    ``copy`` mode answers exactly as it always has: the DRAFT site minted for the
    queued crawl, with ``site_id`` and ``pocket_id`` set. ``rebuild`` mode mints
    neither — the pocket is the generating agent's to create — so it answers with
    ``brief_id`` instead and leaves those two None. ``mode`` echoes which of the
    two happened, so a client never has to infer it from which fields are absent.
    """

    status: str  # queued
    mode: str = "copy"
    site_id: str | None = None
    pocket_id: str | None = None
    brief_id: str | None = None


class ImportBriefStatusResponse(BaseModel):
    """GET /sites/import/brief/{id} — where a rebuild capture has got to.

    Four states, and they are deliberately distinguishable: ``queued`` (nothing
    has run), ``capturing`` (the crawl is in flight), ``ready`` (there is a brief
    to generate from) and ``failed`` (it ended, and ``error`` says why in safe,
    user-facing words). A client that cannot tell ``queued`` from ``failed``
    shows a spinner forever on a dead capture, which is the bug the import panel
    already had once.

    ``goal`` and ``open_questions`` are the readable half of the brief itself, so
    the panel can show what was understood without shipping the whole baton to
    the browser.
    """

    brief_id: str
    status: str  # queued | capturing | ready | failed
    source_url: str
    error: str = ""
    goal: str = ""
    open_questions: list[str] = []


class SiteInvoiceOut(BaseModel):
    """One manual receipt on the site's client record. ``amount_cents`` is integer
    ISO 4217 minor units of ``currency`` (¥1,500 is 1500, $3.50 is 350; the name is
    historical) — the wire never carries a float for money, so the reading client
    formats it and nothing rounds in transit."""

    id: str
    issued_at: str
    amount_cents: int
    currency: str
    paid: bool
    note: str = ""
    amount_unit: str = ""  # "iso4217", or "" for a legacy row not yet migrated


class SiteEntitlementsResponse(BaseModel):
    """What this site is allowed to do, resolved — so the UI can disable a control
    and say WHY instead of offering it and rendering the 402 that comes back.

    ``resolve_site_entitlements`` has computed most of this since BC-9 and nothing
    ever exposed it per site; the frontend fetched entitlements nowhere at all. The
    result was a UI that could only discover a refusal by attempting the action.

    The two fields that are NOT on ``SiteEntitlements`` are the ones that make the
    difference between a usable message and a useless one:

    * ``domained_sites_used`` — retained on the wire for older clients and always
      0. It used to count sites across the workspace; the free allowance is now
      per site, so there is nothing to count.
    * ``domain_slots_available`` — the same answer ``add_domain`` will give,
      computed by the SAME function it calls (``_hostname_cap_exceeded``), so the
      button's enabled state and the endpoint's verdict cannot drift apart. A
      second copy of the rule here would eventually disagree with the gate, and
      the UI would confidently offer a button that 402s. It closes only when THIS
      site holds its free apex + ``www``; sibling sites never affect it.

    ``max_domained_sites`` is the plan's per-site grant (1 on free, None for an
    uncapped paid tier), mirroring the catalog. ``subscription_active``
    distinguishes a lapsed paid site from a site that never had the capability —
    the tier stays recorded, only the payment stopped, and the UI should say so.

    ``analytics`` says whether this site's plan buys visitor counting. It is what
    lets the panel disable itself with a reason BEFORE the call, and it is
    deliberately not the last word: the analytics endpoint's own ``status`` is
    authoritative, because entitlement alone cannot distinguish "your plan does not
    include this" from "it does, and you have not republished since you upgraded".
    Those need different sentences and different buttons. This field is the cheap
    pre-check; the endpoint is the answer.

    ``project_download`` says whether this site's plan buys taking the project away
    as an archive. Like ``analytics`` it is echoed straight off the resolver with no
    second condition ANDed in, and like every field here it exists so the Download
    button can disable itself with a reason instead of 402ing when pressed.

    The builder's Code tab (``sourceVisible`` on the pocket wire dict) is resolved off
    the same per-site predicate, so the two normally agree. They can still differ
    when a platform operator overrides source visibility for the whole workspace, so
    the Download button reads this field, never ``sourceVisible``.
    """

    site_id: str
    plan_tier: str = ""
    subscription_active: bool = False
    badge_required: bool = True
    custom_domain: bool = False
    max_domained_sites: int | None = 0
    domained_sites_used: int = 0
    domain_slots_available: bool = False
    analytics: bool = False
    concierge_entitled: bool = False
    concierge_enabled: bool = False
    project_download: bool = False


class SiteClientResponse(BaseModel):
    """The site owner's record of their own client (backs GET/PATCH
    /sites/{site_id}/client). This is the owner's address book and receipt book for
    the business the site belongs to — NOT the owner's own subscription with us,
    which lives on ``SiteResponse.plan_tier`` / ``subscription_status``. Every field
    defaults empty, so a site that has never been edited returns a valid, blank
    record rather than a 404: the Settings surface renders the same form either way.
    """

    site_id: str
    name: str = ""
    contact: str = ""
    notes: str = ""
    invoices: list[SiteInvoiceOut] = []


class SiteClientUpdate(BaseModel):
    """PATCH body for the client record. Every field is optional and OMISSION MEANS
    "leave unchanged" — the service applies three-way semantics via
    ``model_fields_set``, so a caller editing only the notes cannot blank the name
    it never sent. Sending an explicit empty string DOES clear that field, which is
    how the form deletes a value.

    The caps are the reason this validation lives at the edge rather than on the
    document: an over-long value is a 422 the form can show, instead of a record
    that silently lost its tail on the way to Mongo.
    """

    name: str | None = None
    contact: str | None = None
    notes: str | None = None

    @field_validator("name", "contact")
    @classmethod
    def _cap_short(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 200:
            raise ValueError("value must be 200 characters or fewer")
        return v

    @field_validator("notes")
    @classmethod
    def _cap_notes(cls, v: str | None) -> str | None:
        if v is not None and len(v) > 5000:
            raise ValueError("notes must be 5000 characters or fewer")
        return v


class SiteInvoiceCreate(BaseModel):
    """POST body for recording one manual receipt against the client record.

    ``amount_cents`` is a non-negative integer in ISO 4217 minor units of
    ``currency`` (the name is historical) when the request carries
    ``X-Paw-Money-Units: iso4217``; without it the service reads major × 100, the
    pre-2026-10-01 client convention, and converts. It is bounded on BOTH
    ends on purpose: negative would let a receipt reverse the running total, and the
    upper bound stops a typo (or a paste of an id into an amount field) from writing
    a number no currency has a use for. ``currency`` is normalized to upper case and
    must be a 3-letter ISO-4217-shaped code, so the list cannot end up rendering
    "usd" and "USD" as two different currencies.
    """

    amount_cents: int = 0
    currency: str = "USD"
    paid: bool = True
    note: str = ""

    @field_validator("amount_cents")
    @classmethod
    def _validate_amount(cls, v: int) -> int:
        if v < 0:
            raise ValueError("amount_cents must not be negative")
        if v > 1_000_000_000_000:
            raise ValueError("amount_cents is implausibly large")
        return v

    @field_validator("currency")
    @classmethod
    def _validate_currency(cls, v: str) -> str:
        code = (v or "").strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", code):
            raise ValueError("currency must be a 3-letter code")
        return code

    @field_validator("note")
    @classmethod
    def _cap_note(cls, v: str) -> str:
        if len(v) > 500:
            raise ValueError("note must be 500 characters or fewer")
        return v


class NativeArtifactResponse(BaseModel):
    """Response of GET /sites/by-pocket/{pocket_id}/native-artifact (NE-5b): the draft's
    ``preview_url`` on the preview origin, plus (svelte/react) the armed build's body +
    CSS, so the native editor can shadow-render the site instead of framing an iframe.
    ``body_html`` is the built page's ``<body>`` INNER HTML — the data-uid-stamped
    editable leaves plus the embedded ``<script id="paw-edit-manifest">`` — which the
    FE injects into a shadow root.
    ``css`` is the built stylesheet(s) concatenated into one string the FE injects as
    a single ``<style>``.

    SP-2 — THE RESPONSE HAS TWO SHAPES AND ``build_status`` IS WHICH ONE THIS IS.
    A cold miss no longer builds in the request; it queues the build in the ephemeral
    Daytona lane and answers immediately with ``body_html`` / ``css`` EMPTY and a job to
    poll. A client renders the artifact when ``build_status`` is ``"none"`` (the served
    render — not a build in any state) and shows progress otherwise, re-fetching until it
    flips. Empty strings rather than nulls so the field's type never changes under a
    client that reads it before checking the status.

    The status vocabulary is the publish lane's, unchanged: ``queued`` / ``building`` /
    ``failed``, with an UNRECOGNISED value meaning in-progress (SL-3's wire contract).
    ``build_reason`` carries a rung name on a failure — never a build's stderr, which is
    the user's own content and stays in the worker log."""

    pocket_id: str
    body_html: str = ""
    css: str = ""
    build_status: str = "none"
    build_reason: str | None = None
    build_job_id: str | None = None
    # Absolute URL of the draft's site root on the cookieless preview origin
    # (``https://<token>.<PAW_SITES_PREVIEW_BASE_URL host>/``, which serves index.html),
    # the full draft with its <head> and JS. Every engine including html. ``None``
    # while the build is pending or failed, and for a project draft whose
    # ``preview_mode`` is ``"server_only"``. Append ``?paw_edit=1`` to load the edit
    # bridge; it starts in select mode, and an ``arm {mode: "browse"}`` command turns
    # it inert without a reload (acked with ``paw-edit-armed {mode}``).
    preview_url: str | None = None
    # project engine only (None elsewhere): "full" when the preview is the whole site
    # (static assets, or a draft Worker running its server code), "static" when it has
    # server routes the preview does not run (assets only), "server_only" when nothing
    # can be previewed (``preview_url`` is None), "published" when the source is
    # exactly what is live and its drafts were purged (``preview_url`` is the live
    # site's URL, or None). None until a build finished.
    preview_mode: str | None = None
    # The site's edit/build capability flags (``engines.site_capabilities``):
    # {select, text, code, build_log, design, sections, structure, upgradable,
    # has_database, data_viewer}, on every engine's answer. ``preview_mode`` above stays a
    # sibling: it is a property of a finished build, not of the engine.
    capabilities: dict[str, bool] | None = None


class SiteBuildResponse(BaseModel):
    """GET /sites/by-pocket/{pocket_id}/builds/latest: a project pocket's newest draft
    build. ``status`` is ``queued`` / ``building`` / ``built`` / ``failed``; ``reason``
    is a rung on failure, never build output. ``current`` is True when this build is
    of the pocket's current files. Poll this (no realtime event exists for builds)."""

    pocket_id: str
    job_id: str
    status: str
    reason: str | None = None
    preview_mode: str | None = None
    framework: str | None = None
    updated_at: str | None = None
    current: bool = False


class SiteBuildSummary(BaseModel):
    """One build in the builds list: never its log. ``trigger`` is ``draft`` (an
    owner or editor: the preview, a Code view save, a visual edit) or ``agent``;
    null for a build recorded before triggers were. ``started_at`` is null while
    queued, ``finished_at`` until it is ``built`` / ``failed``."""

    job_id: str
    status: str
    reason: str | None = None
    trigger: str | None = None
    content_hash: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    updated_at: str | None = None


class SiteBuildListResponse(BaseModel):
    """GET /sites/by-pocket/{pocket_id}/builds: the pocket's recent builds, newest
    first, one page (``limit`` from ``offset``) of ``total``."""

    pocket_id: str
    builds: list[SiteBuildSummary] = Field(default_factory=list)
    total: int = 0
    limit: int
    offset: int


class SiteBuildLogResponse(BaseModel):
    """GET /sites/by-pocket/{pocket_id}/builds/{job_id}/log: one project build's
    install / build / dry-run output, secrets redacted and capped to the last 64 KiB
    (``log_truncated`` says when the head was cut). Empty while the build runs."""

    pocket_id: str
    job_id: str
    status: str
    reason: str | None = None
    log: str = ""
    log_truncated: bool = False
    preview_mode: str | None = None
    updated_at: str | None = None


class SiteAssetResponse(BaseModel):
    """One image published to the site's public asset rail.

    ``url`` is the whole point: a durable, credential-free address. It carries no
    signature and no expiry, so it can be pasted into page source that outlives
    this process — unlike a presign (7-day cap) or ``/api/v1/uploads/{id}``
    (auth-gated, and therefore a 401 for the anonymous visitor the site serves).

    ``key`` is the storage key, and the handle DELETE takes. It is scoped to the
    owning workspace and pocket, so it is safe to hand to the client: the delete
    endpoint re-checks the prefix and refuses anything outside this site.
    """

    key: str
    url: str
    mime: str
    size: int
    filename: str


class SiteAssetListResponse(BaseModel):
    """Every asset this site has uploaded."""

    assets: list[SiteAssetResponse]


class SiteAssetDeleteRequest(BaseModel):
    """The storage key to remove. Validated against the site's own prefix."""

    key: str


class SiteAssetGenerateRequest(BaseModel):
    """Generate media with Studio and publish it for the site.

    ``count`` applies to images only. ``image_url``, ``duration`` and ``engine``
    apply to video only: ``image_url`` turns it into image-to-video and must be
    one of this site's public asset URLs or a ``/api/v1/media/<name>`` this
    workspace owns — never an arbitrary URL. ``engine`` is ``auto`` (fal when the
    server has a key, else motion), ``generative`` (fal footage) or ``motion``
    (animated graphics rendered from HTML). ``aspect_ratio`` defaults to 16:9;
    images take 1:1, 16:9, 9:16, 4:3, 3:4, 3:2, 2:3 and video takes 16:9, 9:16, 1:1.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["image", "video"]
    prompt: str = Field(min_length=1, max_length=2000)
    count: int = Field(default=1, ge=1, le=4)
    aspect_ratio: str | None = None
    image_url: str | None = Field(default=None, max_length=2048)
    duration: Literal[5, 10] | None = None
    engine: Literal["auto", "generative", "motion"] | None = None

    @field_validator("prompt")
    @classmethod
    def _prompt_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Describe what to generate.")
        return value


class SiteAssetFromStudioRequest(BaseModel):
    """Copy one existing Studio generation of this workspace onto the site."""

    model_config = ConfigDict(extra="forbid")

    generation_id: str = Field(min_length=1, max_length=200)


class SiteMediaAssetsResponse(BaseModel):
    """Media just published to the site's rail, from a generation or a copy.

    ``assets`` uses the same shape as list/upload. For a video, ``assets`` holds
    the clip and ``poster`` its poster frame (also on the rail, so it appears in
    the asset list too); ``poster`` is null for images or when there is no frame.
    ``errors`` names image attempts that failed while others succeeded.
    ``generation_id`` is the Studio history id (a new one for ``/generate``, the
    source one for ``/from-studio``).
    """

    assets: list[SiteAssetResponse]
    poster: SiteAssetResponse | None = None
    generation_id: str
    errors: list[str] = Field(default_factory=list)


# ── SA-4: the visitor-analytics read ────────────────────────────────────────
#
# ``status`` is a CLOSED vocabulary and the most important field on the response.
# Four outcomes are possible and three of them would otherwise render identically
# as a panel full of zeros, which is the specific failure this slice exists to
# prevent: "your plan does not include this", "you have not published since you
# upgraded", and "nobody visited" are three different sentences to a customer, and
# only one of them is about their traffic.
#
#   ``ok``            — counted, and the numbers below are real. They may be zero.
#   ``not_entitled``  — this site's plan does not buy analytics. Nothing was ever
#                       recorded, and nothing can be until the plan changes.
#   ``never_counted`` — entitled, but no publish has yet deployed a counter, so
#                       there is nothing to read. Republishing starts it. Upgrading
#                       does NOT backfill: history begins at that publish.
#
# The FOURTH outcome — the read itself failed — is deliberately NOT a status value.
# It surfaces as an error response, because a failed read is not a report about the
# site's traffic and must not arrive on the same shape as one. A client that
# defaults an unknown status to "no data" would otherwise turn a Cloudflare outage
# into a quiet week.
ANALYTICS_STATUS_OK = "ok"
ANALYTICS_STATUS_NOT_ENTITLED = "not_entitled"
ANALYTICS_STATUS_NEVER_COUNTED = "never_counted"


class SiteAnalyticsBreakdown(BaseModel):
    """One row of a breakdown — a page, a referrer host, a country, a device class.

    ``visitors`` is a distinct count within this row and does NOT sum to the
    response's total: one visitor who reads three pages is one visitor overall and
    one visitor on each of three rows. A UI that adds a column here gets a number
    that means nothing, so the field is named for the row rather than for the total.
    """

    label: str
    pageviews: int
    visitors: int


class SiteAnalyticsVisits(BaseModel):
    """Visits, bounce rate and visit duration for one site over one window.

    A VISIT is the run of pageviews sharing the visit id the counting Worker stamps on
    every row, under a salt that rotates on the hour. So a visit that crosses the top of
    an hour is counted as TWO. That is accepted rather than fixed, and it is stated here
    because it is part of what these numbers mean: the error over-splits and never
    over-merges, the direction the daily visitor salt already accepts, and it leaves
    visits slightly generous and duration slightly pessimistic.

    ``bounce_rate`` is a FRACTION and not a percentage — bounces over visits, where a
    bounce is a visit of exactly one pageview. None when there were no visits at all,
    because a rate over zero is undefined and 0.0 would say nobody bounced.

    ``duration_seconds`` is the mean over visits of MORE THAN ONE pageview. A
    single-pageview visit has no measurable duration — its one row carries one timestamp
    — so averaging it in as a zero would drag the mean down in proportion to how well the
    landing page holds people, which is backwards. None when every visit was a bounce,
    for the same reason the rate is None when there were no visits.
    """

    count: int
    bounce_rate: float | None = None
    duration_seconds: float | None = None


class SiteAnalyticsSeriesPoint(BaseModel):
    """One bucket of the overview chart — an hour or a day, and what happened in it.

    ``bucket`` is the ISO-8601 stamp of the bucket's START, and it is UTC. That is said
    here rather than left to be inferred because it is the field a chart turns into an
    axis label: an hour rendered as ``1PM`` that actually means 13:00 UTC is five and a
    half hours wrong for a reader in Mumbai, and nothing on the screen would say so. A
    client that wants local labels has the offset it needs to shift them.

    ``visitors`` is a distinct count WITHIN this bucket and does not sum down the column —
    the same rule ``SiteAnalyticsBreakdown`` carries one field over. One person who reads
    at nine and again at ten is one visitor on the response's total and one visitor in each
    of two buckets, so a UI that adds this column gets a number that means nothing.
    """

    bucket: str
    pageviews: int
    visitors: int


class SiteAnalyticsSeries(BaseModel):
    """Views and visitors per time bucket, oldest first — the chart under the tiles.

    ``interval`` is ``"hour"`` or ``"day"``, and a client needs it to label the axis: the
    same list of points is a day of hours or three months of days depending on this field
    alone. It is chosen from the window rather than requested, because a bar chart stops
    being readable somewhere around a hundred bars and thirty days of hourly buckets is
    seven hundred and twenty of them.

    EVERY BUCKET IN THE RANGE IS HERE, including the ones nobody visited. A series that
    listed only the buckets with traffic would be shorter, and every chart drawn from it
    would join the two ends of a gap with a straight line — reporting a quiet Sunday as no
    Sunday at all. A zero is a measurement; a missing entry is not.

    THE RANGE ITSELF starts at the later of the window's own start and the moment counting
    began, so a site that has been counting for two days does not answer a ninety-day
    request with eighty-eight zeroes for a period nobody was recording. That is the one
    rule this whole endpoint is built on, applied to a chart: those zeroes would look
    exactly like a site nobody visits. ``counting_since`` on the response says where the
    trim came from.
    """

    interval: str  # hour | day
    points: list[SiteAnalyticsSeriesPoint] = []


class SiteAnalyticsResponse(BaseModel):
    """Visitor analytics for one site over one window (GET
    /sites/{site_id}/analytics).

    Shaped after ``cloud.mission_control.dto.AnalyticsResponse`` and it inherits that
    model's one rule about absence: a metric that is not known is None, never 0. Here
    that rule is load-bearing rather than cosmetic — see ``status`` above. Every
    metric field is None unless ``status`` is ``ok``, so a client that renders the
    numbers without reading the status shows blanks rather than a confident zero.

    ``counting_since`` is the ISO stamp of the publish that first deployed a counter,
    and it is what makes an honest chart possible: the series does not begin at the
    site's creation, it begins here, and a window that reaches further back is
    reaching into time nobody recorded. None when nothing has ever counted.

    ``unrecorded`` names the parts of this response the stored rows cannot answer AT
    ALL, as opposed to answered-and-empty. WHICH parts is not fixed, because the row has
    grown twice since this model was written and a window ninety days long can span the
    change: it carries ``"devices"`` while every row in the window predates the device
    class, and ``"visits"`` while every row predates the visit id, and it empties on its
    own once real rows exist. Naming a part beats returning an empty list, which a chart
    renders as "no devices", and beats omitting the field, which a client cannot tell
    from a version skew.
    """

    site_id: str
    window: str
    status: str
    counting_since: str | None = None
    # Retention is three months at Cloudflare, so a window is capped there and a
    # series older than this is gone rather than empty. On the wire so a UI can say
    # why the earliest date it can offer is the one it offers.
    retention_days: int = 90
    pageviews: int | None = None
    visitors: int | None = None
    # None with ``"visits"`` in ``unrecorded`` when no row in the window carries a
    # visit id, which means the site has not republished since the counter learned to
    # stamp one. Never a zeroed block: a 0% bounce rate is not an empty panel, it is a
    # spectacular result, and this site has not measured a single visit.
    visits: SiteAnalyticsVisits | None = None
    # AD-4: the chart's data. None unless ``status`` is ``ok``, like every other metric
    # here — and unlike ``visits`` and ``devices`` it never lands in ``unrecorded``,
    # because the column it is bucketed on is the row's own timestamp and every stored row
    # has carried one since the first. A window with no traffic at all still answers a
    # full range of zeroed points: nothing about a quiet week is unanswerable.
    series: SiteAnalyticsSeries | None = None
    top_pages: list[SiteAnalyticsBreakdown] | None = None
    referrers: list[SiteAnalyticsBreakdown] | None = None
    countries: list[SiteAnalyticsBreakdown] | None = None
    devices: list[SiteAnalyticsBreakdown] | None = None
    unrecorded: list[str] = []


# --- Wave 3: transferring a site to another workspace ----------------------
#
# Request and response stay separate, per the DTO rule — the offer takes one field
# the client supplies, and the response carries several the client must never set.


class SiteTransferOfferRequest(BaseModel):
    """Offer this site to ``destination_workspace_id``."""

    # The only thing the sender supplies. Everything else about the offer — who made
    # it, when, from where — is read from the request context, because a client that
    # can name the offerer can forge one.
    destination_workspace_id: str = Field(min_length=1)


class SiteTransferResponse(BaseModel):
    """One transfer offer, from either end of it.

    DELIBERATELY THIN, and that is a tenancy decision rather than an oversight. The
    destination reads this for a site that still belongs to somebody else, so it
    carries only what somebody needs to decide whether to accept: which site, where
    it is now, who offered it. Not the signed key, not the capture config, not the
    lead count, not the client record — those stay with the workspace that still
    owns the site until the offer is answered.
    """

    site_id: str
    name: str
    url: str = ""
    from_workspace_id: str
    to_workspace_id: str = ""
    offered_by: str = ""
    offered_at: UtcDateTime | None = None
    status: str = "none"


class SiteTransferListResponse(BaseModel):
    """Everything offered TO the calling workspace."""

    transfers: list[SiteTransferResponse] = []


# --- SF-8: proving a workspace controls an origin --------------------------
#
# Request and response stay separate per the DTO rule. The request carries the one
# field the client supplies; everything else — the token, the deadline, the proven
# status — is minted server-side, because a client that can name them can forge a
# proof.


class OriginClaimRequest(BaseModel):
    """The domain a workspace claims to control. Body of BOTH origin endpoints.

    Claim and verify take the same single field, so they share a shape rather
    than carrying two identical models. If either ever grows a field the other
    does not want, split them then — not before.

    A BARE HOST, never a URL. The service normalizes and refuses (lowercase, no
    scheme/port/path/credentials, no single-label name, no literal IP); this cap
    only stops an absurd value from reaching it.
    """

    host: str = Field(min_length=1, max_length=253)


class OriginClaimResponse(BaseModel):
    """A pending claim, with everything the owner needs to publish the proof.

    ``token`` IS A SECRET and this is the only shape that carries it. It is
    readable by the workspace that asked for it and nobody else — do not add this
    model to a list endpoint, a gallery card, or any response a different tenant
    can reach.
    """

    host: str
    token: str
    status: str
    expires_at: UtcDateTime
    # The two places the owner may publish it, rendered rather than described, so
    # the panel can offer a copy button instead of an instruction to interpret.
    well_known_url: str
    meta_tag: str
    verified_at: UtcDateTime | None = None
    method: str = ""


class OriginVerificationResponse(BaseModel):
    """The outcome of a verification attempt that SUCCEEDED.

    It carries no token: by the time this is returned the secret has done its job,
    and echoing it back widens the number of places it can leak from. A failed
    attempt is an error response (``sites.origin_token_missing`` /
    ``_token_mismatch`` / ``_claim_expired`` / ``_probe_failed``), not a status on
    this model — a client must not be able to read a refusal as a mild success.
    """

    host: str
    status: str
    method: str
    verified_at: UtcDateTime | None = None


class ForeignConciergeBindRequest(BaseModel):
    """Buy (or re-resolve) the one foreign concierge for a pocket.

    ``allowed_origins`` applies to the FIRST bind only — the service returns an
    existing concierge untouched rather than widening its allowlist, because a
    call that reads as "make sure this exists" must not be a way around the
    verified-origin gate one bind at a time. Every host named here must already
    carry a fresh verified ownership claim for the workspace.

    THERE IS DELIBERATELY NO ``scopes`` FIELD. ``bind_foreign_concierge`` accepts
    a scope override, and the Site model's concierge baseline is what a
    world-visible embed key is allowed to do. Letting a request widen that would
    put the ceiling on the public key in the caller's hands, so the override stays
    reachable only from in-process callers.
    """

    allowed_origins: list[str] = Field(min_length=1, max_length=10)
    name: str = Field(default="", max_length=200)


class ForeignConciergeRebindRequest(BaseModel):
    """Point an existing concierge's bar at a different agent.

    ``agent_id`` is required in practice: an empty one is a 422
    (``sites.agent_required``). It used to mean RE-PROVISION, minting the
    canonical agent, and CR-12 removed that because a rebind must not be a way to
    create a concierge. The field keeps its default so the error is the service's
    domain code rather than a bare schema 422. ``widget_id`` picks the bar when a
    pocket carries more than one.
    """

    agent_id: str = Field(default="", max_length=64)
    widget_id: str = Field(default="", max_length=64)


class ForeignConciergeOrigin(BaseModel):
    """One host on a concierge's allowlist, with the state of its ownership proof.

    Three fields rather than one boolean because the three states need different
    sentences from the owner: never proved, proved and still good, and proved too
    long ago to act on. A panel that collapses the last two shows a working
    concierge that will refuse its next crawl and says nothing about why.
    """

    host: str
    verified: bool
    verified_at: UtcDateTime | None = None
    verification_fresh: bool = False


class ForeignConciergeResponse(BaseModel):
    """The state of a pocket's foreign concierge — the shape the setup UI renders.

    ``exists`` IS THE ANSWER, not the HTTP status. The read answers 200 with
    ``exists: false`` for a pocket that has never been bound, because "no
    concierge yet" is the normal first state of the panel rather than an error —
    a 404 there would make the happy path indistinguishable from a wrong pocket
    id. The two mutations that need a concierge to act on (rotate, rebind) DO 404,
    since for them a missing row is a real failure.

    ``embed_snippet`` IS AUTHORITATIVE and ``""`` is meaningful: it is the answer
    from ``paw_bar.embed.concierge_snippet``, which is the one definition of the
    five gates a site must pass to earn a bar. ``widget_id`` / ``agent_id`` are
    diagnostics for the empty case, not inputs to it — an empty snippet beside a
    bound agent means the owner's kill switch or the plan, and an empty snippet
    beside an empty ``agent_id`` means provisioning has not completed.

    ``site_key`` is the world-visible embed credential — it ships inside the
    snippet on a public page, and ``SiteResponse`` already carries it for the same
    reason. It is not a secret; ``OriginClaimResponse.token`` is, and nothing here
    carries that.

    EVERY TIMESTAMP HERE IS UTC AND ARRIVES WITHOUT A ZONE, said out loud because
    a client that parses ``verified_at`` as local time renders a proof that
    expires a day early or late. Mongo stores UTC and hands back naive datetimes,
    so ``verified_at`` and ``renewal_date`` serialize as ``2026-09-01T10:22:04``
    with no trailing ``Z`` — the same shape every other datetime on this router
    has. ``verification_fresh`` is computed server-side against the same 30-day
    rule the bind enforces, so a panel never has to do that arithmetic itself.

    NO "created" / "charged" FLAG, and its absence is deliberate. A bind is
    idempotent, so only the call that actually minted spent money — and the
    router cannot tell whether it was the one, because a pre-read outside the
    service's lock reports "nothing here" to both of two concurrent first binds
    while only one of them charges. A field that lies about money on a race is
    worse than no field: read this endpoint before binding, and ``exists``
    answers the same question honestly.
    """

    exists: bool
    site_id: str = ""
    pocket_id: str = ""
    name: str = ""
    site_key: str = ""
    embed_snippet: str = ""
    widget_id: str = ""
    agent_id: str = ""
    origins: list[ForeignConciergeOrigin] = Field(default_factory=list)
    plan_tier: str = ""
    subscription_status: str = "none"
    renewal_date: UtcDateTime | None = None
    # The resolver's own answer to "would a visitor get a bar that talks?" —
    # ``auth.site_keys.concierge_available``, the predicate every public paw-bar
    # seam asks. Kept beside the snippet because they can disagree for one
    # legitimate reason: entitled and enabled, but the agent is not bound yet.
    # It is the AND of the three fields below, so it cannot say WHICH is missing;
    # a panel explaining an empty snippet reads those instead.
    concierge_available: bool = False
    # Does the plan sell a concierge (``site_keys.concierge_plan_entitled``)?
    # True whenever sites billing is not enforced.
    concierge_entitled: bool = False
    # The owner's switch. CR-12 creates every concierge switched OFF.
    concierge_enabled: bool = False
    # Has the owner created the concierge (``site_keys.concierge_exists``)?
    concierge_exists: bool = False


# --- Project files (GET/PUT/DELETE /sites/by-pocket/{pocket_id}/files) -------------
# The HTTP twin of the agent's project file tools; both call ``sites.project_tools``.


class ProjectFileEntry(BaseModel):
    path: str
    size: int


class ProjectFileListResponse(BaseModel):
    pocket_id: str
    files: list[ProjectFileEntry]
    file_count: int


class ProjectFileContentResponse(BaseModel):
    """One file, whole. ``hash`` is the sha256 hex of its UTF-8 text: send it back as
    the file's base on the next write so a change made since is a 409, not lost."""

    path: str
    size: int
    content: str
    hash: str


class ProjectFilesWriteRequest(BaseModel):
    """``{files: {path: full contents}}``; every path is checked before any is saved.

    ``base_hashes`` (optional, per path) is the ``hash`` the client last read: a file
    whose stored hash differs is a 409 ``sites.project_file_conflict`` and nothing is
    saved. ``null`` means "this file must not exist yet". A path left out is written
    unchecked, as is every path when the field is absent (older clients)."""

    files: dict[str, str]
    base_hashes: dict[str, str | None] | None = None


class ProjectFilePatchEdit(BaseModel):
    old: str
    new: str


class ProjectFilePatchRequest(BaseModel):
    """One file, ``edits`` applied in order; each ``old`` must match exactly once."""

    path: str
    edits: list[ProjectFilePatchEdit] = Field(min_length=1)
    # The file's ``hash`` as the client last read it; a mismatch is a 409. Optional.
    base_hash: str | None = Field(default=None, max_length=128)


class ProjectFilesDeleteRequest(BaseModel):
    paths: list[str] = Field(min_length=1)


class ProjectFileWriteResponse(BaseModel):
    """What every write answers. ``verification`` is the queued draft build of the new
    source: ``{status: "pending", build: "pending", job_id}`` (``passed`` when that
    exact source already built; ``failed`` / ``unverified`` with a ``reason``).
    ``lockfile_removed`` lists lockfiles a package.json dependency change made stale.
    A refused base hash is a 409 ``sites.project_file_conflict`` whose
    ``details.conflicts`` lists ``{path, current_hash, current_content}`` per file
    (both null for a file that is gone)."""

    pocket_id: str
    written: list[str] = Field(default_factory=list)
    created: list[str] = Field(default_factory=list)
    deleted: list[str] = Field(default_factory=list)
    path: str | None = None
    lockfile_removed: list[str] = Field(default_factory=list)
    # The new ``hash`` of every written or patched file: the client's next base.
    hashes: dict[str, str] = Field(default_factory=dict)
    verification: dict[str, Any]


class SiteUpgradeRecord(BaseModel):
    """``site_meta.upgraded_from`` as the upgrade answers it: the old engine, when,
    the digest of the source right after the upgrade (undo needs it unchanged) and
    the draft version holding the source from before."""

    engine: str
    at: str
    source_hash: str
    version_id: str
    version_no: int


class SiteUpgradeResponse(BaseModel):
    """POST /sites/by-pocket/{pocket_id}/upgrade. ``added`` is the starter files the
    upgrade wrote; ``verification`` is the first draft build (the no-build lane, so
    normally ``passed`` at once), the same shape a project file write answers."""

    pocket_id: str
    engine: str
    template: str
    added: list[str]
    upgraded_from: SiteUpgradeRecord
    verification: dict[str, Any]


class SiteTokensRewriteResponse(BaseModel):
    """POST /sites/by-pocket/{pocket_id}/upgrade/tokens. ``rewritten`` is the files the
    re-run changed (empty, with ``changed`` false, when nothing was left to point at
    the tokens); ``verification`` is the draft build of the current source."""

    pocket_id: str
    changed: bool
    rewritten: list[str]
    verification: dict[str, Any]


class SiteUpgradeRevertResponse(BaseModel):
    """POST /sites/by-pocket/{pocket_id}/upgrade/revert. ``version_no`` is the
    snapshot version the source was restored from."""

    pocket_id: str
    engine: str
    version_no: int


class VisualEditRequest(BaseModel):
    """POST /sites/by-pocket/{pocket_id}/visual-edit. ``src`` is the clicked element's
    ``data-paw-src`` (``<file>:<line>:<col>``); ``value`` by ``kind``: text / class a
    string, attr ``{name: src|href|alt|title, value}``, delete / duplicate null, move
    ``up`` / ``down`` (checked in ``visual_edit.check_value``). ``base_hash`` is the
    sha256 of the file as the client last saw it (a ``file_hash``); a mismatch is 409."""

    src: str = Field(min_length=5, max_length=600)
    kind: Literal["text", "class", "attr", "delete", "duplicate", "move"]
    value: Any = None
    base_hash: str | None = Field(default=None, max_length=128)


class EditSessionResponse(NativeArtifactResponse):
    """``POST /sites/by-pocket/{pocket_id}/edit-session``: the project draft for an
    editing builder (the native-artifact shape, source-tagged once its build lands)
    plus until when the session lasts. Renew it before ``expires_at`` while a select /
    design tool stays on."""

    editing: bool = True
    expires_at: str


class EditSessionEndResponse(BaseModel):
    """``DELETE /sites/by-pocket/{pocket_id}/edit-session``: the session is over."""

    pocket_id: str
    editing: bool = False


class VisualEditResponse(BaseModel):
    """One applied visual edit: the file it changed, that file's new ``file_hash``,
    whether the text changed at all, and the queued draft build (``build_status``:
    ``pending`` / ``passed`` (a no-build site, already built) / ``failed`` /
    ``unverified``; ``verification`` is the same object every file write answers)."""

    ok: bool
    pocket_id: str
    file: str
    file_hash: str
    changed: bool
    build_status: str | None = None
    job_id: str | None = None
    verification: dict[str, Any]
