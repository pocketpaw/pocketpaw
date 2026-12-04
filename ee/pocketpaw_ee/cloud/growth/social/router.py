# ee/pocketpaw_ee/cloud/growth/social/router.py — FastAPI router for Growth ›
# Social, mounted under ``/api/v1`` beside the growth router (routes live at
# ``/api/v1/growth/social/...``). A thin shell over ``growth.social.service``.
# Every route carries the license gate, ``request_context`` and a per-route
# RBAC guard (pinned by the guard-coverage test in tests/cloud/growth/
# test_gate.py): GETs ``growth.read``, workspace-internal writes
# ``growth.write``, and connecting or disconnecting a social account, uploading
# media or posting (which reach an outside platform) ``growth.manage``, as do
# renaming (``PATCH /profile``) and archiving (``POST /profile/archive``, which
# needs an explicit ``profile_id``) a brand.
# ``POST /ideas/daily`` runs the daily X drafting for one product on demand
# (the same code the growth worker's morning cron runs); it only drafts.
# ``/replies`` lists reply cards, ``PATCH /replies/{id}`` edits one or records what
# was done with it, and ``POST /replies/draft`` drafts them now; nothing posts.
# ``GET /metrics/summary`` is the Today strip's pure read of stored metrics.
# ``/experiments`` (create, list, close; no update route), ``/review`` (read-only)
# and ``/learnings`` (list, propose, PATCH) are the learning loop; reads are
# growth.read, writes growth.write. ``/blueprint`` (read, diff; draft save, seed,
# regenerate, approve) is the profile's Blueprint composed from its units, and
# ``/blueprint/units`` (list; per unit: draft save, discard, approve, diff, and a play
# format's status) edits a unit;
# ``GET /blueprint/live`` (growth.read) is the approved Blueprint's live numbers;
# Blueprint writes are growth.manage.
# ``GET /plan?week=YYYY-Www`` is the computed weekly post slots (growth.read). The
# media upload reads at most one byte past the largest size cap. The connect route builds the
# OAuth return URL from the caller's origin, validated against the CORS
# allowlist; it is never taken from the request body. ``GET /setup-status`` (growth.read)
# is the brand's "Set up" checklist; ``POST /setup-status/skip`` (growth.write) skips
# or un-skips one row.
# ``GET /format-refs`` (growth.read) lists the brand's stored UGC format references; it is
# empty, never an error, when the feature is off or the stored refs cannot be read.
# ``/tasks`` are a brand's recurring "By hand" tasks: list (growth.read), create,
# edit, delete and tick today done (growth.write).

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile

from pocketpaw_ee.cloud._core.context import RequestContext, request_context
from pocketpaw_ee.cloud._core.deps import require_action_any_workspace
from pocketpaw_ee.cloud._core.time import iso_utc
from pocketpaw_ee.cloud.auth.social.service import frontend_base_url, safe_frontend_origin
from pocketpaw_ee.cloud.growth.social import blueprint as social_blueprint
from pocketpaw_ee.cloud.growth.social import format_refs as social_format_refs
from pocketpaw_ee.cloud.growth.social import live as social_live
from pocketpaw_ee.cloud.growth.social import plan as social_plan
from pocketpaw_ee.cloud.growth.social import service as social_service
from pocketpaw_ee.cloud.growth.social.blueprint_units_dto import (
    BlueprintLiveResponse,
    BlueprintUnitDiffResponse,
    BlueprintUnitsResponse,
    BlueprintUnitStateResponse,
    SaveUnitDraftRequest,
    SetFormatStatusRequest,
)
from pocketpaw_ee.cloud.growth.social.domain import (
    IdeaSource,
    IdeaStatus,
    LearningStatus,
    Platform,
    ReplyStatus,
)
from pocketpaw_ee.cloud.growth.social.dto import (
    BlueprintDiffResponse,
    BlueprintStateResponse,
    CheckTelegramRequest,
    CheckTelegramResponse,
    CloseExperimentRequest,
    CloseExperimentResponse,
    ConnectSocialAccountRequest,
    ConnectSocialAccountResponse,
    CreateCharacterRequest,
    CreateExperimentRequest,
    CreateSocialPostRequest,
    CreateSocialPostResponse,
    CreateSocialTaskRequest,
    FormatRefOut,
    FormatRefsResponse,
    GenerateIdeasRequest,
    MakeMediaRequest,
    MakeMemeRequest,
    MarkSocialTaskDoneRequest,
    MemeFormatListResponse,
    MetricsSummaryResponse,
    RefreshPulseRequest,
    RenameProfileRequest,
    ReplyDraftListResponse,
    ReplyDraftResponse,
    SaveBlueprintDraftRequest,
    ScheduleIdeasRequest,
    SetupStatusResponse,
    SkipSetupRequest,
    SocialAccountListResponse,
    SocialChannelListResponse,
    SocialExperimentListResponse,
    SocialExperimentResponse,
    SocialIdeaListResponse,
    SocialIdeaResponse,
    SocialLearningListResponse,
    SocialLearningResponse,
    SocialMediaResponse,
    SocialPostListResponse,
    SocialProfileListResponse,
    SocialProfileResponse,
    SocialPulseResponse,
    SocialReviewResponse,
    SocialTaskListResponse,
    SocialTaskResponse,
    UpdateIdeaRequest,
    UpdateLearningRequest,
    UpdateReplyRequest,
    UpdateSocialTaskRequest,
    UpsertProfileRequest,
    UsePulseSuggestionRequest,
    WeekPlanResponse,
)
from pocketpaw_ee.cloud.license import require_license
from pocketpaw_ee.sites.public_assets import MAX_ASSET_BYTES

router = APIRouter(
    prefix="/growth/social", tags=["Growth"], dependencies=[Depends(require_license)]
)


_PROFILE_ID = Query(default=None, description="Which profile; omitted = the most recently updated")


@router.get(
    "/profiles",
    response_model=SocialProfileListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_profiles(
    ctx: RequestContext = Depends(request_context),
) -> SocialProfileListResponse:
    """Every social profile in the workspace, oldest first."""
    return await social_service.list_profiles(ctx)


@router.post(
    "/profiles",
    response_model=SocialProfileResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def create_profile(ctx: RequestContext = Depends(request_context)) -> SocialProfileResponse:
    """Start a new, empty profile for another brand."""
    return await social_service.create_profile(ctx)


@router.get(
    "/profile",
    response_model=SocialProfileResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def get_profile(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> SocialProfileResponse:
    """One social profile. 404 until the first PUT creates it."""
    return await social_service.get_profile(ctx, profile_id)


@router.put(
    "/profile",
    response_model=SocialProfileResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def upsert_profile(
    body: UpsertProfileRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialProfileResponse:
    """Partial upsert of the typed fields: omitted fields are left alone, an
    explicit ``null`` clears, ``description`` merges key by key."""
    return await social_service.upsert_profile(ctx, body, profile_id)


@router.patch(
    "/profile",
    response_model=SocialProfileResponse,
    dependencies=[Depends(require_action_any_workspace("growth.manage"))],
)
async def rename_profile(
    body: RenameProfileRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialProfileResponse:
    """Rename a brand. 404 with no profile, 422 on an empty or over-long name."""
    return await social_service.rename_profile(ctx, profile_id, body)


@router.post(
    "/profile/archive",
    response_model=SocialProfileResponse,
    dependencies=[Depends(require_action_any_workspace("growth.manage"))],
)
async def archive_profile(
    profile_id: str = Query(description="The brand to archive; required"),
    ctx: RequestContext = Depends(request_context),
) -> SocialProfileResponse:
    """Archive a brand: it leaves the profile list, the default pick and the cron
    sweeps; its posts still queued in Postiz are deleted and its scheduled ideas
    unscheduled. A repeat keeps the first ``archived_at`` and retries the clean-up.
    Outreach drafts are untouched."""
    return await social_service.archive_profile(ctx, profile_id)


@router.post(
    "/profile/analyze",
    response_model=SocialProfileResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def analyze_profile(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> SocialProfileResponse:
    """Read the website and run the analyst in-request (20–60 s). 200 even when
    ``analysis_status`` comes back ``failed``; 503 with no analyser installed,
    404 with no profile, 422 with neither website nor description."""
    return await social_service.analyze_profile(ctx, profile_id)


@router.post(
    "/profile/complete",
    response_model=SocialProfileResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def complete_profile(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> SocialProfileResponse:
    """Finish onboarding. 422 ``social.profile_incomplete`` names what is missing."""
    return await social_service.complete_onboarding(ctx, profile_id)


@router.post(
    "/ideas/generate",
    response_model=SocialIdeaListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def generate_ideas(
    body: GenerateIdeasRequest | None = None,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialIdeaListResponse:
    """Generate ``count`` (1–12, default 6) new post ideas. 409 before onboarding
    is complete, 503 with no ideas writer, 502 when the run fails."""
    return await social_service.generate_ideas(ctx, body or GenerateIdeasRequest(), profile_id)


@router.post(
    "/ideas/daily",
    response_model=SocialIdeaListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def draft_daily(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> SocialIdeaListResponse:
    """Draft today's X posts for this product now, within the approved Blueprint's x
    budget and two a day. Drafts are stored as ``new`` with ``source="daily"``; nothing is
    posted. 503 with no ideas writer, 409 before onboarding or while the product is
    inactive, 502 when the run fails; an empty list with no approved Blueprint or once the
    budget is used."""
    return await social_service.draft_daily(ctx, profile_id)


# --- Learning loop: experiments, the weekly review and learnings ------------------------
# No route updates an experiment's hypothesis, variable, arms, metric or keep rule.

_WEEK = Query(default=None, description="ISO week, e.g. 2026-W07; omitted = this week (UTC)")


@router.post(
    "/experiments",
    response_model=SocialExperimentResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def create_experiment(
    body: CreateExperimentRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialExperimentResponse:
    """Start an experiment; 409 ``social.experiment_running`` while one is running."""
    return await social_service.create_experiment(ctx, body, profile_id)


@router.get(
    "/experiments",
    response_model=SocialExperimentListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_experiments(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> SocialExperimentListResponse:
    return await social_service.list_experiments(ctx, profile_id)


@router.post(
    "/experiments/{experiment_id}/close",
    response_model=CloseExperimentResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def close_experiment(
    experiment_id: str,
    body: CloseExperimentRequest,
    ctx: RequestContext = Depends(request_context),
) -> CloseExperimentResponse:
    """Close a running experiment; a keep or no-difference verdict proposes a learning."""
    return await social_service.close_experiment(ctx, experiment_id, body)


@router.get(
    "/review",
    response_model=SocialReviewResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def get_review(
    profile_id: str | None = _PROFILE_ID,
    week: str | None = _WEEK,
    ctx: RequestContext = Depends(request_context),
) -> SocialReviewResponse:
    """The week's published posts, tag averages, experiment arms and repo numbers."""
    return await social_service.get_review(ctx, profile_id, week)


@router.get(
    "/learnings",
    response_model=SocialLearningListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_learnings(
    profile_id: str | None = _PROFILE_ID,
    status: LearningStatus | None = Query(default=None),
    ctx: RequestContext = Depends(request_context),
) -> SocialLearningListResponse:
    return await social_service.list_learnings(ctx, profile_id, status)


@router.post(
    "/learnings/propose",
    response_model=SocialLearningListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def propose_learnings(
    profile_id: str | None = _PROFILE_ID,
    week: str | None = _WEEK,
    ctx: RequestContext = Depends(request_context),
) -> SocialLearningListResponse:
    """At most three learnings from the week's review, stored as ``proposed``."""
    return await social_service.propose_learnings(ctx, profile_id, week)


@router.patch(
    "/learnings/{learning_id}",
    response_model=SocialLearningResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def update_learning(
    learning_id: str,
    body: UpdateLearningRequest,
    ctx: RequestContext = Depends(request_context),
) -> SocialLearningResponse:
    """Edit the text, approve, reject (retire a proposed one) or retire an approved one."""
    return await social_service.update_learning(ctx, learning_id, body)


# --- Brand Blueprint: one versioned plan per profile ------------------------------------
# Reads are growth.read; every write is growth.manage (the owner approves the plan
# the drafting agents follow).

_MANAGE = [Depends(require_action_any_workspace("growth.manage"))]


@router.get(
    "/blueprint",
    response_model=BlueprintStateResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def get_blueprint(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> BlueprintStateResponse:
    """The approved blueprint and the open draft; either may be null."""
    return await social_blueprint.get(ctx, profile_id)


@router.put("/blueprint/draft", response_model=BlueprintStateResponse, dependencies=_MANAGE)
async def save_blueprint_draft(
    body: SaveBlueprintDraftRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> BlueprintStateResponse:
    """Replace the sections sent on the draft (opened from the approved when none)."""
    return await social_blueprint.save_draft(ctx, body, profile_id)


@router.post("/blueprint/seed", response_model=BlueprintStateResponse, dependencies=_MANAGE)
async def seed_blueprint(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> BlueprintStateResponse:
    """Write the first draft from the profile; a no-op once any version exists."""
    return await social_blueprint.seed(ctx, profile_id)


@router.post("/blueprint/regenerate", response_model=BlueprintStateResponse, dependencies=_MANAGE)
async def regenerate_blueprint(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> BlueprintStateResponse:
    """Rerun the analyst into a new draft; the approved version is left alone."""
    return await social_blueprint.regenerate(ctx, profile_id)


@router.post("/blueprint/approve", response_model=BlueprintStateResponse, dependencies=_MANAGE)
async def approve_blueprint(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> BlueprintStateResponse:
    """The draft becomes the approved blueprint; 409 when there is no draft."""
    return await social_blueprint.approve(ctx, profile_id)


@router.get(
    "/blueprint/diff",
    response_model=BlueprintDiffResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def diff_blueprint(
    from_version: int = Query(alias="from", ge=1),
    to_version: int = Query(alias="to", ge=1),
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> BlueprintDiffResponse:
    """Per-section added / removed / changed keys between two versions."""
    return await social_blueprint.diff(ctx, from_version, to_version, profile_id)


# Per-unit Blueprint: one version chain per unit (``brand``, ``strategy``, ``plan``,
# ``play:<id>``). Reads growth.read, writes growth.manage, like the routes above.


@router.get(
    "/blueprint/units",
    response_model=BlueprintUnitsResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def get_blueprint_units(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> BlueprintUnitsResponse:
    """Every unit's approved and draft rows, plus the play catalog."""
    return await social_blueprint.units(ctx, profile_id)


@router.get(
    "/blueprint/live",
    response_model=BlueprintLiveResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def get_blueprint_live(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> BlueprintLiveResponse:
    """Live values per approved objective id and play unit; null when unmeasured."""
    return await social_live.get(ctx, profile_id)


@router.put(
    "/blueprint/units/{unit}/draft",
    response_model=BlueprintUnitStateResponse,
    dependencies=_MANAGE,
)
async def save_blueprint_unit_draft(
    unit: str,
    body: SaveUnitDraftRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> BlueprintUnitStateResponse:
    """Replace the unit's draft body; 409 when ``base_version`` is stale."""
    return await social_blueprint.save_unit_draft(ctx, unit, body, profile_id)


@router.post(
    "/blueprint/units/{unit}/approve",
    response_model=BlueprintUnitStateResponse,
    dependencies=_MANAGE,
)
async def approve_blueprint_unit(
    unit: str, profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> BlueprintUnitStateResponse:
    """The unit's draft becomes its approved version; 409 when there is no draft."""
    return await social_blueprint.approve_unit(ctx, unit, profile_id)


@router.post(
    "/blueprint/units/{unit}/formats/{name}/status",
    response_model=BlueprintUnitStateResponse,
    dependencies=_MANAGE,
)
async def set_blueprint_format_status(
    unit: str,
    name: str,
    body: SetFormatStatusRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> BlueprintUnitStateResponse:
    """Mark one of the approved play's formats winning, testing or dropped, no
    approve needed; 409 on a stale ``rev``, 404 for an unknown format."""
    return await social_blueprint.set_format_status(ctx, unit, name, body, profile_id)


@router.delete(
    "/blueprint/units/{unit}/draft",
    response_model=BlueprintUnitStateResponse,
    dependencies=_MANAGE,
)
async def discard_blueprint_unit_draft(
    unit: str,
    rev: int = Query(ge=0),
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> BlueprintUnitStateResponse:
    """Drop the unit's draft; 404 without one, 409 on a stale ``rev``, 422 for a core
    unit that was never approved."""
    return await social_blueprint.discard_unit_draft(ctx, unit, rev, profile_id)


@router.get(
    "/blueprint/units/{unit}/diff",
    response_model=BlueprintUnitDiffResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def diff_blueprint_unit(
    unit: str,
    from_version: int = Query(ge=1),
    to_version: int = Query(ge=1),
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> BlueprintUnitDiffResponse:
    """Field-level added / removed / changed body paths between two unit versions."""
    return await social_blueprint.unit_diff(ctx, unit, from_version, to_version, profile_id)


@router.get(
    "/ideas",
    response_model=SocialIdeaListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_ideas(
    status: IdeaStatus | None = Query(default=None),
    platform: Platform | None = Query(default=None),
    source: IdeaSource | None = Query(default=None),
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialIdeaListResponse:
    """One profile's ideas, newest first, optionally one status, platform and source."""
    return await social_service.list_ideas(
        ctx, status=status, profile_id=profile_id, platform=platform, source=source
    )


@router.patch(
    "/ideas/{idea_id}",
    response_model=SocialIdeaResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def update_idea(
    idea_id: str,
    body: UpdateIdeaRequest,
    ctx: RequestContext = Depends(request_context),
) -> SocialIdeaResponse:
    """Approve / skip / reset an idea and/or edit its copy. A malformed or
    foreign id is a 404."""
    return await social_service.update_idea(ctx, idea_id, body)


@router.post(
    "/ideas/schedule",
    response_model=SocialIdeaListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def schedule_ideas(
    body: ScheduleIdeasRequest,
    ctx: RequestContext = Depends(request_context),
) -> SocialIdeaListResponse:
    """Date approved ideas and add each to /calendar. 409 if any is not approved."""
    return await social_service.schedule_ideas(ctx, body)


@router.post(
    "/ideas/{idea_id}/unschedule",
    response_model=SocialIdeaResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def unschedule_idea(
    idea_id: str,
    ctx: RequestContext = Depends(request_context),
) -> SocialIdeaResponse:
    """Clear an idea's date and remove its /calendar event."""
    return await social_service.unschedule_idea(ctx, idea_id)


@router.get(
    "/ideas/{idea_id}",
    response_model=SocialIdeaResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def get_idea(
    idea_id: str, ctx: RequestContext = Depends(request_context)
) -> SocialIdeaResponse:
    return await social_service.get_idea(ctx, idea_id)


@router.post(
    "/ideas/{idea_id}/media",
    response_model=SocialIdeaResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def make_media(
    idea_id: str,
    body: MakeMediaRequest,
    ctx: RequestContext = Depends(request_context),
) -> SocialIdeaResponse:
    """Draw a poster (SVG) or a ~10 s reel (HyperFrames HTML) for one idea, editable in /studio."""
    return await social_service.make_media(ctx, idea_id, body)


@router.get(
    "/meme-formats",
    response_model=MemeFormatListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_meme_formats() -> MemeFormatListResponse:
    """The meme format templates Create offers (our own layouts, no third-party media)."""
    return social_service.list_meme_formats()


@router.post(
    "/characters",
    response_model=SocialProfileResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def create_character(
    body: CreateCharacterRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialProfileResponse:
    """Draw an original vector mascot for this social. 409 past the character limit."""
    return await social_service.create_character(ctx, body, profile_id)


@router.delete(
    "/characters/{character_id}",
    response_model=SocialProfileResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def delete_character(
    character_id: str,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialProfileResponse:
    return await social_service.delete_character(ctx, character_id, profile_id)


@router.post(
    "/memes",
    response_model=SocialIdeaResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def make_meme(
    body: MakeMemeRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialIdeaResponse:
    """Draw a meme with a format and character and file it as a new Blitz idea."""
    return await social_service.make_meme(ctx, body, profile_id)


@router.get(
    "/pulse",
    response_model=SocialPulseResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def get_pulse(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> SocialPulseResponse:
    """The social's latest market Pulse (empty before the first refresh)."""
    return await social_service.get_pulse(ctx, profile_id)


@router.get(
    "/format-refs",
    response_model=FormatRefsResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def get_format_refs(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> FormatRefsResponse:
    """The brand's stored format references; empty when the feature is off or none are stored."""
    workspace_id, profile = await social_service.require_profile(ctx, profile_id)
    refs, refreshed_at = await social_format_refs.stored_format_refs(workspace_id, profile.id)
    return FormatRefsResponse(
        items=[
            FormatRefOut(
                label=f"{r.brand} \u00b7 {r.hook_type} hook",
                url=r.url,
                brand=r.brand,
                hook=r.hook,
                hook_type=r.hook_type,
                style=r.style,
                why_close=r.why_close,
                borrow=r.borrow,
                views=r.views,
                reach=r.reach,
            )
            for r in refs
        ],
        refreshed_at=iso_utc(refreshed_at),
    )


@router.post(
    "/pulse/refresh",
    response_model=SocialPulseResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def refresh_pulse(
    body: RefreshPulseRequest | None = None,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialPulseResponse:
    """Read Reddit / X for this social's market and replace its Pulse (~1 min, in-request).
    503 with no provider, 409 before setup or within the refresh cooldown, 502 on no themes."""
    return await social_service.refresh_pulse(ctx, body or RefreshPulseRequest(), profile_id)


@router.post(
    "/pulse/use",
    response_model=SocialIdeaResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def use_pulse_suggestion(
    body: UsePulseSuggestionRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialIdeaResponse:
    """File a theme's post suggestion as an idea: to Blitz (new) or straight to Content."""
    return await social_service.use_pulse_suggestion(ctx, body, profile_id)


def _caller_origin(request: Request) -> str:
    origin = (request.headers.get("origin") or "").strip()
    if origin and origin != "null":
        return origin.rstrip("/")
    parsed = urlsplit(request.headers.get("referer") or "")
    return f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""


@router.get(
    "/accounts",
    response_model=SocialAccountListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_accounts(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> SocialAccountListResponse:
    """The social's connected accounts and the platforms it can connect.
    ``configured`` is false when this deployment has no Postiz."""
    return await social_service.list_accounts(ctx, profile_id)


@router.post(
    "/accounts/connect",
    response_model=ConnectSocialAccountResponse,
    dependencies=[Depends(require_action_any_workspace("growth.manage"))],
)
async def connect_account(
    body: ConnectSocialAccountRequest,
    request: Request,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> ConnectSocialAccountResponse:
    """The authorize URL, or for Telegram a ``/connect`` code. 503 with no Postiz,
    422 for an unsupported or unset-up platform."""
    origin = safe_frontend_origin(_caller_origin(request)) or frontend_base_url()
    return await social_service.connect_account(ctx, profile_id, body, origin)


@router.post(
    "/accounts/telegram/check",
    response_model=CheckTelegramResponse,
    dependencies=[Depends(require_action_any_workspace("growth.manage"))],
)
async def check_telegram(
    body: CheckTelegramRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> CheckTelegramResponse:
    """Finish a Telegram connect once ``/connect <code>`` was posted; else ``pending``."""
    return await social_service.check_telegram(ctx, profile_id, body)


@router.delete(
    "/accounts/{account_id}",
    status_code=204,
    dependencies=[Depends(require_action_any_workspace("growth.manage"))],
)
async def disconnect_account(
    account_id: str,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> Response:
    """Disconnect one account. 404 when it isn't this social's."""
    await social_service.disconnect_account(ctx, profile_id, account_id)
    return Response(status_code=204)


@router.get(
    "/accounts/{account_id}/channels",
    response_model=SocialChannelListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_channels(
    account_id: str,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialChannelListResponse:
    """The channels a post to this account can go to (Slack)."""
    return await social_service.list_channels(ctx, profile_id, account_id)


@router.post(
    "/media",
    response_model=SocialMediaResponse,
    dependencies=[Depends(require_action_any_workspace("growth.manage"))],
)
async def upload_media(
    file: UploadFile = File(...),
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SocialMediaResponse:
    """Store one image or MP4 on the public bucket for a later post."""
    data = await file.read(MAX_ASSET_BYTES + 1)
    return await social_service.upload_media(ctx, profile_id, data)


@router.post(
    "/posts",
    response_model=CreateSocialPostResponse,
    dependencies=[Depends(require_action_any_workspace("growth.manage"))],
)
async def create_post(
    body: CreateSocialPostRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> CreateSocialPostResponse:
    """Publish one post now (with thread parts and media) to each target account."""
    return await social_service.create_post(ctx, profile_id, body)


@router.get(
    "/posts",
    response_model=SocialPostListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_posts(
    profile_id: str | None = _PROFILE_ID,
    ids: str | None = Query(default=None, max_length=2000),
    ctx: RequestContext = Depends(request_context),
) -> SocialPostListResponse:
    """Posts from the last 7 days, newest first; ``ids`` narrows to those post ids."""
    return await social_service.list_posts(ctx, profile_id, ids)


@router.get(
    "/metrics/summary",
    response_model=MetricsSummaryResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def metrics_summary(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> MetricsSummaryResponse:
    """The Today strip: yesterday's X posts with their numbers, and the repos' last 14 days."""
    return await social_service.metrics_summary(ctx, profile_id)


@router.get(
    "/replies",
    response_model=ReplyDraftListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_replies(
    status: ReplyStatus | None = Query(default=None),
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> ReplyDraftListResponse:
    """One product's reply cards, newest first, optionally one status."""
    return await social_service.list_replies(ctx, profile_id=profile_id, status=status)


@router.post(
    "/replies/draft",
    response_model=ReplyDraftListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def draft_replies(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> ReplyDraftListResponse:
    """Draft this product's reply cards now. Cards only carry an x.com intent link a
    person opens to post by hand; nothing is posted."""
    return await social_service.draft_replies(ctx, profile_id)


@router.patch(
    "/replies/{reply_id}",
    response_model=ReplyDraftResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def update_reply(
    reply_id: str,
    body: UpdateReplyRequest,
    ctx: RequestContext = Depends(request_context),
) -> ReplyDraftResponse:
    """Edit a card's text (422 when it breaks the drafting rules) and/or mark it posted
    or skipped. A malformed or foreign id is a 404."""
    return await social_service.update_reply(ctx, reply_id, body)


@router.get(
    "/setup-status",
    response_model=SetupStatusResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def setup_status(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> SetupStatusResponse:
    """The brand's "Set up" checklist: scan, blueprint, accounts, repos, daily drafts."""
    return await social_service.setup_status(ctx, profile_id)


@router.post(
    "/setup-status/skip",
    response_model=SetupStatusResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def skip_setup(
    body: SkipSetupRequest,
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> SetupStatusResponse:
    """Skip one checklist row (``skipped: false`` un-skips it); an unknown key is a 422."""
    return await social_service.skip_setup(ctx, body, profile_id)


@router.get(
    "/plan",
    response_model=WeekPlanResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def get_plan(
    week: str = Query(pattern=r"^\d{4}-W\d{2}$", description="ISO week, e.g. 2026-W46"),
    profile_id: str | None = _PROFILE_ID,
    ctx: RequestContext = Depends(request_context),
) -> WeekPlanResponse:
    """The week's post slots per day, from the approved blueprint and the ideas."""
    return await social_plan.get_week(ctx, week, profile_id)


# --- By-hand tasks ----------------------------------------------------------------------


@router.get(
    "/tasks",
    response_model=SocialTaskListResponse,
    dependencies=[Depends(require_action_any_workspace("growth.read"))],
)
async def list_tasks(
    profile_id: str | None = _PROFILE_ID, ctx: RequestContext = Depends(request_context)
) -> SocialTaskListResponse:
    """The brand's by-hand tasks, oldest first, each with today's due/done state."""
    return await social_service.list_tasks(ctx, profile_id)


@router.post(
    "/tasks",
    response_model=SocialTaskResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def create_task(
    body: CreateSocialTaskRequest, ctx: RequestContext = Depends(request_context)
) -> SocialTaskResponse:
    """Add a task. 422 past the per-brand limit; a foreign profile is a 404."""
    return await social_service.create_task(ctx, body)


@router.patch(
    "/tasks/{task_id}",
    response_model=SocialTaskResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def update_task(
    task_id: str,
    body: UpdateSocialTaskRequest,
    ctx: RequestContext = Depends(request_context),
) -> SocialTaskResponse:
    """Edit a task. A malformed or foreign id is a 404."""
    return await social_service.update_task(ctx, task_id, body)


@router.delete(
    "/tasks/{task_id}",
    status_code=204,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def delete_task(task_id: str, ctx: RequestContext = Depends(request_context)) -> Response:
    await social_service.delete_task(ctx, task_id)
    return Response(status_code=204)


@router.post(
    "/tasks/{task_id}/done",
    response_model=SocialTaskResponse,
    dependencies=[Depends(require_action_any_workspace("growth.write"))],
)
async def mark_task_done(
    task_id: str,
    body: MarkSocialTaskDoneRequest,
    ctx: RequestContext = Depends(request_context),
) -> SocialTaskResponse:
    """Tick or untick today (UTC) on a task."""
    return await social_service.mark_task_done(ctx, task_id, body)
