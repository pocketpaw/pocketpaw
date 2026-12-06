# ee/pocketpaw_ee/cloud/growth/dto.py — request/response DTOs for /growth.
# Distinct Request and Response shapes per the ee/cloud rule; domain → DTO
# mapping lives in ``service.py``.
#
# Boundary rules enforced here: ``domain`` normalises to a bare lowercase
# hostname (the dedupe key, so every caller dedupes on the same form); a
# prospect may be just a domain (name / company default to ""); batch caps
# (500 ingest / delete rows, 100 propose ids, 25 research-batch rows) 422
# before anything is touched; bulk rows are raw dicts so one bad row becomes
# an indexed error entry;
# ``subject`` is email-only; ``UpdateDraftRequest`` has no ``status`` — the
# lifecycle moves only through the status route and the Instinct gate.
# ``project_id`` is three-valued on updates (None leave, id set, "" clear).
# ``profile_id`` (the brand) may be omitted on prospect, ICP and draft creates
# (the live frontend omits it while no brand is loaded) and is echoed on their
# responses; the service checks a named one against the caller's workspace and
# fills an omitted one, so every new row has a brand.
# ``ProspectResearch`` coerces loose agent output rather than rejecting it.
# What the DTO cannot check (an observed vs guessed email, a project in the
# caller's workspace) is enforced one layer up.
#
# Response shapes include the cursor page envelope, facet counts, the LinkedIn
# queue row, the per-channel ``DeliveryQueueItemResponse`` (with the latest
# ``DeliveryStateResponse``), ``DeliverApprovedResponse`` and the growth
# settings pair.

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from pocketpaw_ee.cloud.growth.domain import (
    DEFAULT_ICP_MAX_PER_RUN,
    MAX_ICP_MAX_PER_RUN,
    DraftChannel,
    DraftStatus,
    DraftVariant,
    IcpCadence,
    IcpStatus,
    ProspectSource,
    ProspectStatus,
    ProspectTier,
)


def _normalise_domain(v: str) -> str:
    """Canonicalise a company-website domain for the dedupe key.

    Lowercases, strips whitespace, drops an ``http(s)://`` scheme, a ``www.``
    prefix, and any path/port suffix — so ``https://www.Acme.com/about`` and
    ``acme.com`` dedupe to the same row.
    """
    v = v.strip().lower()
    for scheme in ("https://", "http://"):
        if v.startswith(scheme):
            v = v[len(scheme) :]
            break
    v = v.split("/", 1)[0].split(":", 1)[0]
    if v.startswith("www."):
        v = v[len("www.") :]
    return v


def _brand_or_none(v: str | None) -> str | None:
    """A blank brand id means "not named": None, so the service gives the row
    its default brand instead of refusing ``""`` as an unknown id."""
    v = v.strip() if v is not None else None
    return v or None


class CreateProspectRequest(BaseModel):
    """A prospect at capture time. Only ``domain`` is required.

    ``name`` and ``company`` default to ``""`` meaning NOT YET KNOWN, because
    that is the honest shape an import arrives in: a list of bare domains
    pasted out of a directory, with the rest filled in later by research. An
    empty string here is a fact ("we haven't looked yet"), never a placeholder
    — nothing downstream may render it as the literal word "unknown".

    The agent surface (``growth_upsert_prospect``) follows the same rule: a
    name is stored only when it is a verified person, never a role or a
    placeholder made up to fill the field.
    """

    name: str = Field(default="", max_length=200)
    company: str = Field(default="", max_length=200)
    domain: str = Field(min_length=1, max_length=253)
    source: ProspectSource
    # The client this prospect belongs to. The SERVICE validates it against
    # the caller's workspace (a project from another tenant is a 404) — the
    # DTO can only check the shape, since it has no tenancy context.
    project_id: str | None = None
    # The brand this prospect is worked under (a Growth › Social profile id).
    # Shape only here; the service validates it, or fills the default if omitted.
    profile_id: str | None = Field(default=None, max_length=64)
    tier: ProspectTier = "unqualified"
    research_brief: str = ""
    emails: list[str] = Field(default_factory=list)
    linkedin_url: str | None = None
    whatsapp_number: str | None = None
    opted_in: bool = False
    status: ProspectStatus = "new"
    # Discovery provenance. Both are written by the discovery run and left at
    # their defaults by every other caller. ``emails`` reaching this model has
    # ALREADY passed the observed-only filter (``domain.recordable_emails``) —
    # the DTO cannot re-check it, because by here an address is just a string.
    icp_id: str | None = None
    source_urls: list[str] = Field(default_factory=list, max_length=20)

    _clean_profile_id = field_validator("profile_id")(_brand_or_none)

    @field_validator("domain")
    @classmethod
    def _clean_domain(cls, v: str) -> str:
        cleaned = _normalise_domain(v)
        if not cleaned:
            raise ValueError("domain must contain a hostname")
        return cleaned


class UpdateProspectRequest(BaseModel):
    """Partial update — every field optional; ``None`` means "leave as-is".

    ``domain`` and ``source`` are deliberately NOT updatable: the domain is
    the dedupe identity (changing it is a delete+create, not an edit) and the
    source records provenance at capture time.
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    company: str | None = Field(default=None, min_length=1, max_length=200)
    # Three-valued, mirroring ``tasks``: ``None`` leaves the assignment alone,
    # an id reassigns (validated against the workspace), and ``""`` clears it.
    # Without the empty-string case there would be no way to un-assign a
    # prospect from a client once assigned.
    project_id: str | None = None
    tier: ProspectTier | None = None
    research_brief: str | None = None
    emails: list[str] | None = None
    linkedin_url: str | None = None
    whatsapp_number: str | None = None
    opted_in: bool | None = None
    status: ProspectStatus | None = None


class BulkIngestRequest(BaseModel):
    """Bulk-ingestion payload: up to 500 CreateProspectRequest-shaped rows.

    Rows stay ``dict`` on purpose — the service validates each row
    individually so a bad row records an error entry while the rest proceed
    (no all-or-nothing abort). The 500-row cap IS enforced here: an oversized
    payload is a 422 before any row is processed.
    """

    rows: list[dict[str, Any]] = Field(max_length=500)
    # Queue the rows this call CREATED into a research batch (updated rows are
    # left alone); the response then carries its ``batch_id``.
    research_after: bool = False


class DeleteProspectsRequest(BaseModel):
    """Prospect ids to delete — 1 to 500, the same cap as bulk ingest. Ids stay
    plain strings: malformed, unknown and cross-tenant ids are skipped by the
    service, not rejected here."""

    ids: list[str] = Field(min_length=1, max_length=500)


class DeleteProspectsResponse(BaseModel):
    """What a delete actually removed: prospects, their drafts, and the pending
    Instinct send proposals withdrawn for those drafts."""

    deleted: int
    drafts_removed: int
    proposals_withdrawn: int


class BulkRowError(BaseModel):
    """One failed row in a bulk ingest: its position and why it was skipped."""

    index: int
    code: str
    message: str


class BulkIngestResponse(BaseModel):
    created: int
    updated: int
    errors: list[BulkRowError]
    # Set only when ``research_after`` queued at least one new row.
    batch_id: str | None = None
    # True when more new rows were created than one batch takes (25); the
    # rest stay unresearched for a later ``unresearched`` batch.
    batch_capped: bool = False


# The service cap on one research batch; ``limit`` may lower it, never raise it.
RESEARCH_BATCH_MAX = 25

ResearchBatchSkipReason = Literal[
    "already_running", "already_researched", "not_found", "other_brand", "over_limit"
]


class ResearchBatchRequest(BaseModel):
    """Which prospects to research in the background: the given ids, or every
    unresearched prospect (``researched_at`` unset) in scope. Exactly one."""

    prospect_ids: list[str] | None = Field(default=None, min_length=1, max_length=500)
    unresearched: bool = False
    limit: int = Field(default=RESEARCH_BATCH_MAX, ge=1, le=RESEARCH_BATCH_MAX)

    @model_validator(mode="after")
    def _one_selector(self) -> ResearchBatchRequest:
        if (self.prospect_ids is None) == (not self.unresearched):
            raise ValueError("give either prospect_ids or unresearched=true")
        return self


class ResearchBatchSkip(BaseModel):
    id: str
    reason: ResearchBatchSkipReason


class ResearchBatchResponse(BaseModel):
    """Returned at once. ``batch_id`` is None when nothing was queued."""

    batch_id: str | None
    queued: list[str]
    skipped: list[ResearchBatchSkip]


# ---------------------------------------------------------------------------
# Single-prospect research profile. Every field is defaulted and every value is
# coerced (clipped, capped, unknown literals folded) BEFORE validation, so a
# model's loose output and an older stored dict both validate instead of 500ing.
# ---------------------------------------------------------------------------

RESEARCH_LIST_CAP = 15
RESEARCH_PROSE_CAP = 600
RESEARCH_SHORT_CAP = 200

ResearchChannelKind = Literal[
    "phone", "whatsapp", "email", "form", "chat", "booking", "social", "other"
]
SuggestedTier = Literal["a", "b", "c", ""]

_CHANNEL_KINDS = frozenset(
    ("phone", "whatsapp", "email", "form", "chat", "booking", "social", "other")
)


def _text(v: Any, cap: int) -> str:
    if isinstance(v, bool) or v is None:
        return ""
    if isinstance(v, int | float):
        v = str(v)
    if not isinstance(v, str):
        return ""
    return v.strip()[:cap]


def _texts(v: Any, cap: int) -> list[str]:
    if not isinstance(v, list):
        return []
    return [t for t in (_text(item, cap) for item in v) if t][:RESEARCH_LIST_CAP]


def _raw(data: Any) -> dict[str, Any]:
    if isinstance(data, BaseModel):
        return data.model_dump()
    return data if isinstance(data, dict) else {}


def _rows(v: Any) -> list[Any]:
    if not isinstance(v, list):
        return []
    return [item for item in v if isinstance(item, dict | BaseModel)][:RESEARCH_LIST_CAP]


class ResearchLocation(BaseModel):
    name: str = ""
    address: str = ""
    hours: str = ""
    notes: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> dict[str, Any]:
        d = _raw(data)
        return {
            "name": _text(d.get("name"), RESEARCH_SHORT_CAP),
            "address": _text(d.get("address"), RESEARCH_SHORT_CAP),
            "hours": _text(d.get("hours"), RESEARCH_SHORT_CAP),
            "notes": _text(d.get("notes"), RESEARCH_PROSE_CAP),
        }


class ResearchPerson(BaseModel):
    name: str = ""
    role: str = ""
    notes: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> dict[str, Any]:
        d = _raw(data)
        return {
            "name": _text(d.get("name"), RESEARCH_SHORT_CAP),
            "role": _text(d.get("role"), RESEARCH_SHORT_CAP),
            "notes": _text(d.get("notes"), RESEARCH_PROSE_CAP),
        }


class ResearchChannel(BaseModel):
    kind: ResearchChannelKind = "other"
    value: str = ""
    notes: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> dict[str, Any]:
        d = _raw(data)
        kind = _text(d.get("kind"), RESEARCH_SHORT_CAP).lower()
        return {
            "kind": kind if kind in _CHANNEL_KINDS else "other",
            "value": _text(d.get("value"), RESEARCH_SHORT_CAP),
            "notes": _text(d.get("notes"), RESEARCH_PROSE_CAP),
        }


class ResearchFact(BaseModel):
    label: str = ""
    value: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> dict[str, Any]:
        d = _raw(data)
        return {
            "label": _text(d.get("label"), RESEARCH_SHORT_CAP),
            "value": _text(d.get("value"), RESEARCH_PROSE_CAP),
        }


class ResearchSignal(BaseModel):
    """One buying signal on a prospect (Pulse signals), with why it matters for the hunt."""

    kind: str = ""
    text: str = ""
    why: str = ""
    url: str = ""

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> dict[str, Any]:
        d = _raw(data)
        url = _text(d.get("url"), 2048)
        return {
            "kind": _text(d.get("kind"), RESEARCH_SHORT_CAP),
            "text": _text(d.get("text"), RESEARCH_PROSE_CAP),
            "why": _text(d.get("why"), RESEARCH_PROSE_CAP),
            "url": url if url.lower().startswith("https://") else "",
        }


class ProspectResearch(BaseModel):
    """The structured profile a single-prospect research run produced."""

    summary: str = ""
    suggested_tier: SuggestedTier = ""
    tier_reason: str = ""
    fit: str = ""
    hook: str = ""
    caveats: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    locations: list[ResearchLocation] = Field(default_factory=list)
    people: list[ResearchPerson] = Field(default_factory=list)
    channels: list[ResearchChannel] = Field(default_factory=list)
    facts: list[ResearchFact] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    signals: list[ResearchSignal] = Field(default_factory=list)
    first_touch: str = ""
    # What the run judged fit against: the prospect's hunt, the brand's approved
    # Blueprint audience, or nothing (then a tier is a guess; the UI warns).
    # Server-set by ``research_prospect``, never read from the model's answer.
    target_source: Literal["icp", "blueprint"] | None = None

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> dict[str, Any]:
        d = _raw(data)
        tier = _text(d.get("suggested_tier"), RESEARCH_SHORT_CAP).lower()
        return {
            "summary": _text(d.get("summary"), RESEARCH_PROSE_CAP),
            "suggested_tier": tier if tier in ("a", "b", "c") else "",
            "tier_reason": _text(d.get("tier_reason"), RESEARCH_PROSE_CAP),
            "fit": _text(d.get("fit"), RESEARCH_PROSE_CAP),
            "hook": _text(d.get("hook"), RESEARCH_PROSE_CAP),
            "caveats": _texts(d.get("caveats"), RESEARCH_PROSE_CAP),
            "next_steps": _texts(d.get("next_steps"), RESEARCH_PROSE_CAP),
            "locations": _rows(d.get("locations")),
            "people": _rows(d.get("people")),
            "channels": _rows(d.get("channels")),
            "facts": _rows(d.get("facts")),
            "signals": _rows(d.get("signals")),
            "first_touch": _text(d.get("first_touch"), RESEARCH_PROSE_CAP),
            "target_source": (
                d.get("target_source") if d.get("target_source") in ("icp", "blueprint") else None
            ),
            "sources": [
                u
                for u in _texts(d.get("sources"), 2048)
                if u.lower().startswith(("https://", "http://"))
            ],
        }

    @model_validator(mode="after")
    def _drop_empty_rows(self) -> ProspectResearch:
        self.locations = [r for r in self.locations if r.name or r.address]
        self.people = [r for r in self.people if r.name or r.role]
        self.channels = [r for r in self.channels if r.value]
        self.facts = [r for r in self.facts if r.label and r.value]
        return self

    def is_empty(self) -> bool:
        return self == ProspectResearch()


class ProspectResponse(BaseModel):
    id: str
    workspace_id: str
    name: str
    company: str
    domain: str
    source: str
    project_id: str | None = None
    profile_id: str | None = None
    tier: str
    research_brief: str
    emails: list[str]
    linkedin_url: str | None
    whatsapp_number: str | None
    opted_in: bool
    status: str
    icp_id: str | None = None
    source_urls: list[str] = Field(default_factory=list)
    research: ProspectResearch | None = None
    researched_at: str | None = None
    # A research run holds this prospect right now (chat or UI); a second run is a 409.
    research_running: bool = False
    created_at: str | None
    updated_at: str | None


class ProspectPageResponse(BaseModel):
    """One cursor-paginated page of prospects (G-10a).

    Replaces the bare array the list route used to return — a BREAKING change,
    made deliberately: without ``total`` the UI cannot say "n of m", and
    without ``next_cursor`` it cannot reach row 3,000. ``total`` counts every
    row matching the CURRENT filters (not the page), so it is stable while
    paging and is what the count reads from.
    """

    items: list[ProspectResponse]
    next_cursor: str | None = None
    total: int


class ProspectFacetsResponse(BaseModel):
    """Counts per tier / status / source for the filter chips (G-10a).

    Each block is ``{value: count}`` covering EVERY legal value, zeros
    included — the chip row keeps a stable shape as the user filters instead
    of chips appearing and vanishing. Each block respects the OTHER active
    filters but not its own, so the tier counts stay meaningful while a status
    filter is on (that is the whole point of a facet).
    """

    tier: dict[str, int]
    status: dict[str, int]
    source: dict[str, int]


# ---------------------------------------------------------------------------
# ICPs (feat/growth-discovery)
# ---------------------------------------------------------------------------


class CreateIcpRequest(BaseModel):
    """A standing description of who the workspace wants.

    ``name`` and ``criteria`` are the only required fields — an ICP with no
    criteria describes nobody, and the research would have nothing to read.
    ``cadence`` defaults to ``off``: writing down who you want is free, going
    looking for them on a schedule is a recurring spend, so the schedule is an
    explicit act rather than the shape a new ICP arrives in.
    """

    name: str = Field(min_length=1, max_length=200)
    criteria: str = Field(min_length=1, max_length=4000)
    # The client this ICP prospects for. The SERVICE validates it against the
    # caller's workspace (a project from another tenant is a 404) — the DTO has
    # no tenancy context, exactly like ``CreateProspectRequest``.
    project_id: str | None = None
    # The brand this hunt runs for; validated by the service like project_id,
    # and the workspace default brand when omitted.
    profile_id: str | None = Field(default=None, max_length=64)
    geography: str = Field(default="", max_length=500)
    exclusions: str = Field(default="", max_length=2000)
    cadence: IcpCadence = "off"
    max_per_run: int = Field(default=DEFAULT_ICP_MAX_PER_RUN, ge=1, le=MAX_ICP_MAX_PER_RUN)
    status: IcpStatus = "active"

    _clean_profile_id = field_validator("profile_id")(_brand_or_none)

    @field_validator("name", "criteria")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("must not be blank")
        return v


class UpdateIcpRequest(BaseModel):
    """Partial update — every field optional, ``None`` means "leave as-is".

    Editing ``criteria`` deliberately does NOT re-run anything: the next
    scheduled tick (or a preview) picks the new text up. An edit that
    immediately spent an LLM budget would make tuning an ICP expensive, and
    tuning is the main thing anyone does with one.
    """

    name: str | None = Field(default=None, min_length=1, max_length=200)
    criteria: str | None = Field(default=None, min_length=1, max_length=4000)
    # Three-valued like ``UpdateProspectRequest``: ``None`` leaves the
    # assignment alone, an id reassigns, ``""`` clears it.
    project_id: str | None = None
    geography: str | None = Field(default=None, max_length=500)
    exclusions: str | None = Field(default=None, max_length=2000)
    cadence: IcpCadence | None = None
    max_per_run: int | None = Field(default=None, ge=1, le=MAX_ICP_MAX_PER_RUN)
    status: IcpStatus | None = None

    @field_validator("name", "criteria")
    @classmethod
    def _non_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("must not be blank")
        return v


class PreviewedProspectResponse(BaseModel):
    """One company as a run WOULD file it.

    ``emails`` has already been through the observed-only filter, so this is
    exactly what would be stored — never the raw evidence, which would
    advertise addresses the engine refuses to keep.
    """

    domain: str
    name: str
    company: str
    research_brief: str
    source_urls: list[str]
    emails: list[str]
    # A run would SKIP this one — the workspace already has it. Shown rather
    # than filtered out, because a preview full of these is the useful signal
    # that the criteria describe people you already know.
    already_known: bool


class IcpPreviewResponse(BaseModel):
    """The result of a dry run: what would land, and why it might be short.

    ``error`` is populated when the research itself failed — a preview that
    returned nothing because the search provider was down must not be
    indistinguishable from an ICP that describes nobody.
    """

    icp_id: str
    items: list[PreviewedProspectResponse]
    notes: str = ""
    error: str = ""


class FileIcpPreviewResponse(BaseModel):
    """``POST /icps/{id}/preview/file``: how many of the hunt's last-preview rows
    became prospects, and how many were skipped (already known, no domain,
    refused by the upsert, or past the monthly discovery ceiling, which sets
    ``capped``). A repeat files nothing and skips them all."""

    filed: int
    skipped: int
    capped: bool = False


class IcpLastPreviewResponse(BaseModel):
    """The ICP's most recent preview, as recorded on the ICP itself.

    The ``IcpPreviewResponse`` shape without ``icp_id`` — it rides on the ICP
    it belongs to. A failed attempt is recorded too, with ``error`` set, so
    "the last look failed" survives a page refresh. Cleared whenever the
    criteria, geography, exclusions or ``max_per_run`` change: a stored
    preview never vouches for criteria nobody previewed.
    """

    items: list[PreviewedProspectResponse] = Field(default_factory=list)
    notes: str = ""
    error: str = ""


class IcpResponse(BaseModel):
    id: str
    workspace_id: str
    name: str
    criteria: str
    project_id: str | None
    profile_id: str | None = None
    geography: str
    exclusions: str
    cadence: str
    max_per_run: int
    status: str
    last_run_at: str | None
    last_preview: IcpLastPreviewResponse | None = None
    last_preview_at: str | None = None
    created_at: str | None
    updated_at: str | None


class CreateDraftRequest(BaseModel):
    """One channel's outreach copy for a prospect.

    A draft is always born in ``status="draft"`` — there is no status field
    here; lifecycle moves happen only through the transition route.
    """

    channel: DraftChannel
    subject: str | None = Field(default=None, max_length=200)
    body: str = Field(min_length=1, max_length=10_000)
    variant: DraftVariant = "first_touch"
    demo_url: str | None = Field(default=None, max_length=2048)
    # The brand. Omitted means the prospect's brand (the usual case).
    profile_id: str | None = Field(default=None, max_length=64)

    _clean_profile_id = field_validator("profile_id")(_brand_or_none)

    @field_validator("body")
    @classmethod
    def _non_blank_body(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("body must not be blank")
        return v

    @model_validator(mode="after")
    def _subject_is_email_only(self) -> CreateDraftRequest:
        if self.channel != "email" and self.subject is not None:
            raise ValueError("subject is only valid on the email channel")
        return self


class UpdateDraftRequest(BaseModel):
    """Partial edit of a draft's COPY — every field optional, ``None`` means
    "leave as-is".

    There is no ``status`` field and there never will be: a status move is a
    lifecycle event that goes through the transition route (and, for the
    gate-owned targets, through an approved Instinct proposal). Letting an edit
    carry a status would be a second, unreviewed road to ``approved``.

    ``channel`` and ``prospect_id`` are likewise not editable — a draft for a
    different channel or a different prospect is a different draft.
    ``subject`` stays email-only, but that check needs the stored draft's
    channel, so it lives in the service rather than here.
    """

    subject: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=10_000)
    demo_url: str | None = Field(default=None, max_length=2048)

    @field_validator("body")
    @classmethod
    def _non_blank_body(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("body must not be blank")
        return v

    @model_validator(mode="after")
    def _at_least_one_field(self) -> UpdateDraftRequest:
        if self.subject is None and self.body is None and self.demo_url is None:
            raise ValueError("provide at least one of subject / body / demo_url")
        return self


class TransitionDraftRequest(BaseModel):
    """Target status for a lifecycle move. Whether the move is LEGAL from the
    draft's current status is the service's call (``draft.illegal_transition``,
    422) — this DTO only rejects unknown status names."""

    status: DraftStatus


class DraftResponse(BaseModel):
    id: str
    workspace_id: str
    prospect_id: str
    channel: str
    subject: str | None
    body: str
    variant: str
    status: str
    demo_url: str | None
    profile_id: str | None = None
    blueprint_version: int | None = None
    # The Instinct Action of the latest send proposal (None before the first).
    proposal_id: str | None = None
    # Why the last approved send did not go out. Set when the send failed and
    # the draft went back to ``draft``; cleared by the next propose.
    send_error: str | None = None
    created_at: str | None
    updated_at: str | None


class DraftProspectRequest(BaseModel):
    """Ask the writer agent for first-touch copy. ``channels=None`` means every
    channel the prospect is eligible for; an explicit list is intersected with
    the eligible set, and whatever falls out comes back in ``skipped``."""

    channels: list[DraftChannel] | None = None
    instructions: str = Field(default="", max_length=1000)
    # The brand the drafts are written under. Omitted means the prospect's.
    profile_id: str | None = Field(default=None, max_length=64)

    _clean_profile_id = field_validator("profile_id")(_brand_or_none)


class DraftSkipped(BaseModel):
    channel: str
    reason: str


class DraftProspectResponse(BaseModel):
    drafts: list[DraftResponse]
    skipped: list[DraftSkipped] = Field(default_factory=list)


class ProposeSendResponse(BaseModel):
    """Result of proposing a draft for sending (G-4): the Instinct proposal id
    a human approves/rejects in the Tray, plus the draft (now ``proposed``)."""

    proposal_id: str
    draft: DraftResponse


class ProposeBatchRequest(BaseModel):
    """Draft ids to propose in one call — up to 100 (G-10a).

    The cap IS enforced here, so an oversized payload 422s before a single
    proposal is filed. 100 rather than bulk-ingest's 500 because each id costs
    an Instinct proposal a human then has to triage in the Tray: a batch that
    outruns the reviewer defeats the gate.
    """

    draft_ids: list[str] = Field(max_length=100)


class ProposeBatchError(BaseModel):
    """One draft that could not be proposed: where it was and why.

    Same shape as ``BulkRowError`` plus the id, because the caller holds ids
    here rather than opaque rows and needs to know WHICH draft failed without
    counting back into its own array.
    """

    index: int
    draft_id: str
    code: str
    message: str


class ProposeBatchResponse(BaseModel):
    """How many drafts were proposed, and the per-draft failures."""

    proposed: int
    failed: list[ProposeBatchError]


class LinkedInQueueItemResponse(BaseModel):
    """One row of the manual LinkedIn send queue.

    The draft envelope plus the prospect context needed to send it by hand —
    the queue exists so the captain can copy-paste; there is no LinkedIn API
    integration by design (account-ban avoidance).
    """

    draft: DraftResponse
    prospect_name: str
    prospect_company: str
    # Always present, unlike name / company — the export titles a section with
    # it when nobody has filled the rest in yet.
    prospect_domain: str = ""
    linkedin_url: str | None
    research_brief: str
    tier: str


class DeliveryStateResponse(BaseModel):
    """The newest ``MessageLog`` row for a draft — what happened on its latest
    delivery attempt. ``mock`` is true when the fake provider handled it."""

    outcome: str  # sending | sent | failed | blocked
    provider: str
    mock: bool
    error: str | None
    sent_at: str | None
    at: str | None  # when the row last changed (updatedAt, else createdAt)


class DeliveryQueueItemResponse(BaseModel):
    """One row of a per-channel delivery queue: a proposed / approved / sent
    draft, its prospect, the resolved recipient, and its latest delivery."""

    draft: DraftResponse
    prospect_name: str
    prospect_company: str
    prospect_domain: str
    tier: str
    to: str | None  # email address / WhatsApp number / LinkedIn URL
    opted_in: bool
    delivery: DeliveryStateResponse | None


class DeliverApprovedResponse(BaseModel):
    """Draft ids a deliver-approved call started mock delivery for."""

    started: list[str]


class GrowthSettingsResponse(BaseModel):
    mock_delivery: bool
    # Deployment capability, not a workspace setting: the social data provider key
    # is configured, so signals and Listen can run. Read-only.
    social_provider: bool = False
    # Deployment + workspace capability for EMAIL sends: true when mock delivery
    # is on, or a growth worker runs, GROWTH_SENDING_DOMAIN is set and the
    # workspace's Mailtrap connector has a token. ``send_blockers`` lists what is
    # missing ("no_worker" | "no_sending_domain" | "no_mailtrap"); empty when
    # ``can_send``.
    can_send: bool = False
    send_blockers: list[str] = Field(default_factory=list)


class UpdateGrowthSettingsRequest(BaseModel):
    mock_delivery: bool


# ---------------------------------------------------------------------------
# MCP command requests (``growth/commands.py``): the arguments an agent sends on
# either door. Unknown keys are dropped (the schema still says
# ``additionalProperties: false``), so a stray ``workspace_id`` or ``status``
# changes nothing. A blank or non-string optional text reads as "not given",
# list limits clamp to 1..100 rather than refuse, and the checks a public write
# needs (domain, subject, body) run here, before any quota is claimed.
# ---------------------------------------------------------------------------

MCP_DEFAULT_LIST_LIMIT = 25
MCP_MAX_LIST_LIMIT = 100


def _opt_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _clamp_limit(value: Any) -> int:
    try:
        return max(1, min(int(value), MCP_MAX_LIST_LIMIT))
    except (TypeError, ValueError):
        return MCP_DEFAULT_LIST_LIMIT


def _str_list(value: Any) -> Any:
    if not isinstance(value, list):
        return value
    return [v.strip() for v in value if isinstance(v, str) and v.strip()]


_Text = Annotated[str | None, BeforeValidator(_opt_text)]
_Id = Annotated[str, BeforeValidator(lambda v: v.strip() if isinstance(v, str) else v)]
_Limit = Annotated[int, BeforeValidator(_clamp_limit), Field(ge=1, le=MCP_MAX_LIST_LIMIT)]
_BRAND_ID = (
    "The Growth brand to work on. Optional when the workspace has one brand or one "
    "is open in Growth; growth_list_brands lists them."
)


class _McpArgs(BaseModel):
    model_config = ConfigDict(extra="ignore", json_schema_extra={"additionalProperties": False})


class _BrandArgs(_McpArgs):
    brand_id: _Text = Field(None, description=_BRAND_ID)


class McpListProspectsRequest(_BrandArgs):
    tier: Annotated[Literal["a", "b", "c", "unqualified"] | None, BeforeValidator(_opt_text)] = None
    status: Annotated[ProspectStatus | None, BeforeValidator(_opt_text)] = Field(
        None, description="Filter by prospect lifecycle status (a READ filter)."
    )
    source: Annotated[Literal["clay", "directory", "manual"] | None, BeforeValidator(_opt_text)] = (
        None
    )
    q: _Text = Field(None, description="Search name/company/domain/brief.")
    sort: Annotated[
        Literal["newest", "oldest", "company", "tier"] | None, BeforeValidator(_opt_text)
    ] = None
    cursor: _Text = Field(None, description="The previous page's next_cursor.")
    limit: _Limit = Field(
        MCP_DEFAULT_LIST_LIMIT, description=f"Rows per page (default {MCP_DEFAULT_LIST_LIMIT})."
    )


class McpProspectIdRequest(_McpArgs):
    prospect_id: _Id = Field(min_length=1)


class McpListDraftsRequest(_BrandArgs):
    prospect_id: _Text = None
    channel: Annotated[DraftChannel | None, BeforeValidator(_opt_text)] = None
    status: Annotated[DraftStatus | None, BeforeValidator(_opt_text)] = Field(
        None, description="Filter by draft status (a READ filter; it moves nothing)."
    )
    limit: _Limit = MCP_DEFAULT_LIST_LIMIT


class McpUpsertProspectRequest(_BrandArgs):
    domain: _Id = Field(min_length=1, description="Company website domain, the dedupe key.")
    name: _Text = Field(
        None,
        description=(
            "Person's real name, only if verified. Leave empty otherwise; "
            "never put a role or a placeholder here."
        ),
    )
    company: _Text = None
    source: Annotated[Literal["clay", "directory", "manual"] | None, BeforeValidator(_opt_text)] = (
        Field(None, description="Where the prospect came from (default manual).")
    )
    tier: Annotated[Literal["a", "b", "c", "unqualified"] | None, BeforeValidator(_opt_text)] = (
        Field(None, description="Qualification tier; a is the best fit.")
    )
    research_brief: _Text = Field(
        None, description="What you found: the fit, the hook, the specific observation."
    )
    emails: Annotated[list[str] | None, BeforeValidator(_str_list)] = None
    linkedin_url: _Text = None
    whatsapp_number: _Text = None

    @field_validator("domain")
    @classmethod
    def _clean_domain(cls, v: str) -> str:
        cleaned = _normalise_domain(v)
        if not cleaned:
            raise ValueError("domain must contain a hostname")
        return cleaned


class McpCreateDraftRequest(_McpArgs):
    prospect_id: _Id = Field(min_length=1)
    channel: DraftChannel
    body: str = Field(min_length=1, max_length=10_000, description="The message copy.")
    subject: _Text = Field(None, description="Email subject line (email only).")
    variant: Annotated[DraftVariant | None, BeforeValidator(_opt_text)] = None
    demo_url: _Text = Field(None, description="Optional demo link to include.")

    @field_validator("body")
    @classmethod
    def _non_blank_body(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("body must not be blank")
        return v

    @model_validator(mode="after")
    def _subject_is_email_only(self) -> McpCreateDraftRequest:
        if self.channel != "email" and self.subject is not None:
            raise ValueError("subject is only valid on the email channel")
        return self


class McpUpdateDraftRequest(_McpArgs):
    draft_id: _Id = Field(min_length=1)
    subject: _Text = None
    body: str | None = Field(None, min_length=1, max_length=10_000)
    demo_url: _Text = None

    @field_validator("body")
    @classmethod
    def _non_blank_body(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("body must not be blank")
        return v

    @model_validator(mode="after")
    def _at_least_one_field(self) -> McpUpdateDraftRequest:
        if self.subject is None and self.body is None and self.demo_url is None:
            raise ValueError("provide at least one of subject / body / demo_url")
        return self


class McpDraftIdRequest(_McpArgs):
    draft_id: _Id = Field(min_length=1)


class McpProposeBatchRequest(_McpArgs):
    draft_ids: Annotated[list[str], BeforeValidator(_str_list)] = Field(
        min_length=1, max_length=100
    )


class McpLinkedInQueueRequest(_BrandArgs):
    limit: _Limit = MCP_DEFAULT_LIST_LIMIT


class McpListIcpsRequest(_BrandArgs):
    project_id: _Text = None


class McpIcpIdRequest(_McpArgs):
    icp_id: _Id = Field(min_length=1)


class McpCreateIcpRequest(_BrandArgs):
    name: _Id = Field(min_length=1, description="Short label, e.g. 'Pune web shops'.")
    criteria: _Id = Field(
        min_length=1, description="Who to look for, in a sentence the researcher reads."
    )
    geography: _Text = None
    exclusions: _Text = Field(None, description="Who to skip.")
    max_per_run: int = Field(DEFAULT_ICP_MAX_PER_RUN, ge=1, le=MAX_ICP_MAX_PER_RUN)
    project_id: _Text = Field(
        None, description="The client this hunt prospects for, when the workspace uses projects."
    )


class McpBrandProspectRequest(_BrandArgs):
    prospect_id: _Id = Field(min_length=1)


class McpBrandIcpRequest(_BrandArgs):
    icp_id: _Id = Field(min_length=1)


class McpUpdateIcpRequest(_BrandArgs):
    icp_id: _Id = Field(min_length=1)
    name: _Text = None
    criteria: _Text = None
    geography: _Text = None
    exclusions: _Text = None
    max_per_run: int | None = Field(
        None, ge=1, le=MAX_ICP_MAX_PER_RUN, description="Prospects one run may file."
    )


class McpEmptyRequest(_McpArgs):
    pass


class McpBrandRequest(_BrandArgs):
    pass


class McpCreateBrandRequest(_McpArgs):
    company_name: _Id = Field(min_length=1)
    website: _Text = Field(None, description="The project's site URL.")


class McpAnalyzeWebsiteRequest(_BrandArgs):
    website: _Text = None


class McpSaveBlueprintUnitRequest(_BrandArgs):
    unit: _Id = Field(min_length=1, description="brand, strategy, plan, or play:<id>.")
    fields: dict[str, Any] = Field(min_length=1)
    base_version: int = Field(ge=0)
    base_rev: int = Field(ge=0)


class McpDraftProspectRequest(_BrandArgs):
    prospect_id: _Id = Field(min_length=1)
    channels: list[DraftChannel] | None = None
    note: _Text = Field(None, max_length=1000)


__all__ = [
    "BulkIngestRequest",
    "BulkIngestResponse",
    "BulkRowError",
    "CreateDraftRequest",
    "CreateIcpRequest",
    "CreateProspectRequest",
    "DeleteProspectsRequest",
    "DeleteProspectsResponse",
    "DeliverApprovedResponse",
    "DeliveryQueueItemResponse",
    "DeliveryStateResponse",
    "DraftProspectRequest",
    "DraftProspectResponse",
    "DraftResponse",
    "DraftSkipped",
    "GrowthSettingsResponse",
    "IcpLastPreviewResponse",
    "IcpPreviewResponse",
    "IcpResponse",
    "LinkedInQueueItemResponse",
    "PreviewedProspectResponse",
    "ProposeBatchError",
    "ProposeBatchRequest",
    "ProposeBatchResponse",
    "ProposeSendResponse",
    "ProspectFacetsResponse",
    "ProspectPageResponse",
    "ProspectResearch",
    "ProspectResponse",
    "ResearchChannel",
    "ResearchFact",
    "ResearchLocation",
    "ResearchPerson",
    "TransitionDraftRequest",
    "UpdateDraftRequest",
    "UpdateGrowthSettingsRequest",
    "UpdateIcpRequest",
    "UpdateProspectRequest",
]
