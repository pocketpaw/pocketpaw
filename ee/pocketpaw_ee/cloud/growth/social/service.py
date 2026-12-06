# ee/pocketpaw_ee/cloud/growth/social/service.py — the Growth › Social service and
# the SOLE owner of the SocialProfile, SocialIdea, SocialPulse, SocialPostizOrg,
# SocialPostMetric, RepoMetric, ReplyDraft and SocialLink doc writes
# (service-is-repo; the import-linter "Growth" contract keeps every other module
# off the doc classes). Writes carry ``# no-event:``: the UI re-fetches.
#
# Tenancy: every read filters on ``workspace``; malformed, missing and foreign ids
# raise the same NotFound. A workspace holds one profile per brand; routes take an
# optional ``profile_id`` and default to the most recently updated unarchived one.
# Archiving stamps ``archived_at``, deletes the brand's queued Postiz posts and
# unschedules its ideas; archived brands leave lists and cron sweeps but still
# read by id. A PUT replaces only the fields sent (analysis edits included; an
# explicit ``null`` resets a registry field).
# Agents: analysis, ideas, memes and pulse run in-request behind their seams
# (503 when none is installed; a failed run is a 502, or ``analysis_status=
# "failed"`` for analysis, one atomic ``$set``). Ideas need a completed onboarding.
# Ideas, the daily X drafts and reply cards read the brand's approved Blueprint once
# per run (never a draft), hand it to the agent and stamp ``blueprint_version`` on
# every row; every new idea, memes and pulse picks too, gets the ``play_id`` it is
# for (``_play_picker``). Without one, ideas and reply cards use the owner's typed
# description (never the website-scan ``analysis``); daily X drafts make nothing.
# A platform whose every format the plays dropped is a 422 for ideas, a skip daily.
# Ideas and daily drafts also get the brand's stored format references (none while
# off) and copy the one an idea borrowed from onto its row as ``based_on_*``.
# Crons (cross-workspace reads, one failing profile never stops a sweep):
# ``run_daily_drafts`` drafts X posts within the X budget (the approved
# Blueprint's x channel; no Blueprint or 0 skips with a log) and two a day, on the
# last 24 h of GitHub changes, checked by ``ideas.check_draft`` with one retry;
# ``run_reply_drafts`` drafts reply cards a person posts by hand from an intent link
# (agents add theirs, ``origin="agent"``, via ``add_agent_reply_cards``, own caps,
# and edit the watch list via ``update_agent_watch_list``);
# ``run_repo_metrics`` stores one RepoMetric per repo and day (reruns refresh);
# ``run_post_metrics`` stores append-only snapshots, X's through the capped, read-only
# ``x_api``, others' from Postiz; review and ``latest_metrics`` read X rows. No X posts.
# Accounts and posting: each profile has its own Postiz org (created on first
# connect, never on a read; API key stored encrypted and checked first, since org
# creation is not idempotent). Telegram connects by code. A post checks its media,
# idea and every target before Postiz is called, so a bad target never half-sends;
# only created posts are added to the idea's ``post_ids``. Media lives on the public
# bucket, content-addressed by workspace and profile. A post's first URL becomes a
# tracked SocialLink sent as a ``Link:`` thread part; ``record_click`` counts per
# UTC day unless a preview bot asked, and stores nothing about the requester.
# Learning loop: one running experiment per profile; daily drafts alternate its
# arms and are stamped. Learnings reach the ideas prompt only once approved.
# ``setup_status`` derives the setup checklist (done beats a skip; the accounts
# read is bounded at 4 s and never fatal; daily drafts count as done only when
# the brand is active with an approved plan and an account); ``skip_setup`` edits it.
# ``growth_branches`` (catalog branch ids, checked in dto) pause the approved plays.
# ``scheduled_ideas`` / ``waiting_ideas`` are the weekly Plan's idea reads; also owns
# the by-hand SocialTask doc (cap, ``done_on`` trim; see its block).

from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from beanie import PydanticObjectId
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

from pocketpaw_ee.cloud._core.context import RequestContext
from pocketpaw_ee.cloud._core.crypto import decrypt, encrypt
from pocketpaw_ee.cloud._core.errors import (
    CloudError,
    ConflictError,
    Forbidden,
    NotFound,
    ValidationError,
)
from pocketpaw_ee.cloud._core.public_url import public_base_url
from pocketpaw_ee.cloud._core.time import iso_utc
from pocketpaw_ee.cloud.growth.social import blueprint as social_blueprint
from pocketpaw_ee.cloud.growth.social import review
from pocketpaw_ee.cloud.growth.social.changes import Change, changes_text, resolve_changes_fn
from pocketpaw_ee.cloud.growth.social.domain import (
    CHANNEL_PLATFORMS,
    DAILY_DRAFTS_PER_DAY,
    DAILY_SLOT_HOURS_UTC,
    DESCRIPTION_FIELDS,
    EXPERIMENT_DAYS,
    MAX_APPROVED_LEARNINGS,
    MAX_EVIDENCE_CHARS,
    MAX_LEARNING_CHARS,
    MAX_PROPOSED_LEARNINGS,
    MAX_REPLY_QUERIES,
    MAX_REPLY_QUERY_CHARS,
    MAX_REPLY_WATCH_HANDLES,
    MAX_TASK_DONE_DAYS,
    MAX_TASKS_PER_PROFILE,
    MEDIA_EXTENSIONS,
    METRIC_AGE_BUCKETS,
    POSTABLE_PLATFORMS,
    REPLY_CARDS_PER_DAY_DEFAULT,
    SETUP_KEYS,
    SOCIAL_ACCOUNT_PLATFORMS,
    VIDEO_PLATFORMS,
    AnalysisOutcome,
    AnalysisRequest,
    GeneratedIdea,
    GrowthBlueprint,
    LivePost,
    PostMetrics,
    ReplyCard,
    SocialAnalysis,
    SocialIdea,
    SocialProfile,
    SocialTask,
    is_public_media_url,
    media_kind,
)
from pocketpaw_ee.cloud.growth.social.dto import (
    X_HANDLE,
    AddPulseCompaniesRequest,
    AddPulseCompaniesResponse,
    AnalysisPatch,
    CharacterResponse,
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
    DescriptionResponse,
    GenerateIdeasRequest,
    IdeaBasedOn,
    MakeMediaRequest,
    MakeMemeRequest,
    MarkSocialTaskDoneRequest,
    MemeFormatListResponse,
    MemeFormatResponse,
    MetricsPostResponse,
    MetricsRepoResponse,
    MetricsSummaryResponse,
    PulseSourceModel,
    PulseThemeResponse,
    RefreshPulseRequest,
    RenameProfileRequest,
    ReplyDraftListResponse,
    ReplyDraftResponse,
    RepoStarsPointResponse,
    ScheduleIdeasRequest,
    SetupStatusResponse,
    SetupStatusRow,
    SkipSetupRequest,
    SocialAccountListResponse,
    SocialAccountPlatformResponse,
    SocialAccountResponse,
    SocialAnalysisResponse,
    SocialChannelListResponse,
    SocialChannelResponse,
    SocialExperimentListResponse,
    SocialExperimentResponse,
    SocialIdeaListResponse,
    SocialIdeaResponse,
    SocialLearningListResponse,
    SocialLearningResponse,
    SocialMediaResponse,
    SocialPostCreated,
    SocialPostListResponse,
    SocialPostResponse,
    SocialProfileListResponse,
    SocialProfileResponse,
    SocialPulseResponse,
    SocialReviewResponse,
    SocialTaskListResponse,
    SocialTaskResponse,
    TelegramConnectCode,
    UpdateIdeaRequest,
    UpdateLearningRequest,
    UpdateReplyRequest,
    UpdateSocialTaskRequest,
    UpsertProfileRequest,
    UsePulseSuggestionRequest,
)
from pocketpaw_ee.cloud.growth.social.format_refs import _format_refs
from pocketpaw_ee.cloud.growth.social.links import (
    extract_urls,
    is_preview_bot,
    is_web_url,
    new_code,
    valid_code,
)
from pocketpaw_ee.cloud.growth.social.metrics import METRIC_FIELDS
from pocketpaw_ee.cloud.growth.social.postiz import (
    PostizClient,
    PostizError,
    PostizPlatformUnavailable,
    resolve_postiz,
    resolve_telegram_updates,
)
from pocketpaw_ee.cloud.growth.social.repo_metrics import (
    RepoSnapshot,
    is_repo_slug,
    resolve_repo_metrics_fn,
)
from pocketpaw_ee.cloud.models.reply_draft import ReplyDraft as _ReplyDoc
from pocketpaw_ee.cloud.models.repo_metric import RepoMetric as _RepoMetricDoc
from pocketpaw_ee.cloud.models.social_experiment import SocialExperiment as _ExperimentDoc
from pocketpaw_ee.cloud.models.social_idea import SocialIdea as _IdeaDoc
from pocketpaw_ee.cloud.models.social_learning import SocialLearning as _LearningDoc
from pocketpaw_ee.cloud.models.social_link import SocialLink as _LinkDoc
from pocketpaw_ee.cloud.models.social_post_metric import SocialPostMetric as _MetricDoc
from pocketpaw_ee.cloud.models.social_postiz_org import SocialPostizOrg as _PostizOrgDoc
from pocketpaw_ee.cloud.models.social_profile import SocialProfile as _ProfileDoc
from pocketpaw_ee.cloud.models.social_pulse import SocialPulse as _PulseDoc
from pocketpaw_ee.cloud.models.social_task import SocialTask as _TaskDoc
from pocketpaw_ee.sites.public_assets import kind_for_mime, max_bytes_for_mime, sniff_media_mime

logger = logging.getLogger(__name__)

RECENT_HOOKS_LIMIT = 40
IDEA_LIST_LIMIT = 500
PROFILE_LIST_LIMIT = 100
_NULLABLE_FIELDS = ("website", "team_size", "monthly_revenue", "role", "business_model", "category")
_ANALYSIS_TEXTS = ("summary", "product", "audience", "problem", "tone")
_ANALYSIS_LISTS = (
    "benefits",
    "differentiators",
    "competitors",
    "avoid",
    "content_pillars",
    "hooks",
    "pages_read",
)


def _require_workspace(ctx: RequestContext) -> str:
    if not ctx.workspace_id:
        raise Forbidden("social.no_workspace", "Active workspace required for growth operations")
    return ctx.workspace_id


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------


def _analysis_from_raw(raw: Any) -> SocialAnalysis | None:
    if not isinstance(raw, dict):
        return None
    fields: dict[str, Any] = {}
    for name in _ANALYSIS_TEXTS:
        value = raw.get(name)
        fields[name] = value if isinstance(value, str) else ""
    for name in _ANALYSIS_LISTS:
        value = raw.get(name) if isinstance(raw.get(name), list) else []
        fields[name] = tuple(v for v in value if isinstance(v, str))
    logo = raw.get("logo_url")
    fields["logo_url"] = logo if isinstance(logo, str) and logo else None
    return SocialAnalysis(**fields)


def _analysis_to_raw(analysis: SocialAnalysis) -> dict[str, Any]:
    raw: dict[str, Any] = {name: getattr(analysis, name) for name in _ANALYSIS_TEXTS}
    raw.update({name: list(getattr(analysis, name)) for name in _ANALYSIS_LISTS})
    raw["logo_url"] = analysis.logo_url
    return raw


def _profile_to_domain(doc: _ProfileDoc) -> SocialProfile:
    stored = doc.description or {}
    return SocialProfile(
        id=str(doc.id),
        workspace_id=doc.workspace,
        owner_name=doc.owner_name or "",
        company_name=doc.company_name or "",
        website=doc.website,
        description={key: str(stored.get(key) or "") for key in DESCRIPTION_FIELDS},
        team_size=doc.team_size,
        monthly_revenue=doc.monthly_revenue,
        role=doc.role,
        business_model=doc.business_model,
        category=doc.category,
        analysis_status=doc.analysis_status or "none",
        analysis_error=doc.analysis_error,
        analysis=_analysis_from_raw(doc.analysis),
        analyzed_at=doc.analyzed_at,
        onboarding_completed_at=doc.onboarding_completed_at,
        created_at=doc.createdAt,
        updated_at=doc.updatedAt,
        characters=tuple(dict(c) for c in (doc.characters or [])),
        active=doc.active,
        weekly_post_quota=doc.weekly_post_quota,
        github_repos=tuple(doc.github_repos or ()),
        reply_watch_handles=tuple(doc.reply_watch_handles or ()),
        reply_queries=tuple(doc.reply_queries or ()),
        reply_cards_per_day=doc.reply_cards_per_day,
        archived_at=doc.archived_at,
        setup_skipped=tuple(doc.setup_skipped or ()),
        growth_branches=tuple(doc.growth_branches or ()),
    )


def _profile_to_response(p: SocialProfile) -> SocialProfileResponse:
    analysis = None
    if p.analysis is not None:
        analysis = SocialAnalysisResponse.model_validate(_analysis_to_raw(p.analysis))
    return SocialProfileResponse(
        id=p.id,
        workspace_id=p.workspace_id,
        owner_name=p.owner_name,
        company_name=p.company_name,
        website=p.website,
        description=DescriptionResponse(**p.description),
        team_size=p.team_size,
        monthly_revenue=p.monthly_revenue,
        role=p.role,
        business_model=p.business_model,
        category=p.category,
        analysis_status=p.analysis_status,
        analysis_error=p.analysis_error,
        analysis=analysis,
        analyzed_at=iso_utc(p.analyzed_at),
        onboarding_completed_at=iso_utc(p.onboarding_completed_at),
        created_at=iso_utc(p.created_at),
        updated_at=iso_utc(p.updated_at),
        characters=[CharacterResponse(**c) for c in p.characters],
        active=p.active,
        weekly_post_quota=p.weekly_post_quota,
        github_repos=list(p.github_repos),
        reply_watch_handles=list(p.reply_watch_handles),
        reply_queries=list(p.reply_queries),
        reply_cards_per_day=p.reply_cards_per_day,
        archived_at=iso_utc(p.archived_at),
        setup_skipped=list(p.setup_skipped),
        growth_branches=list(p.growth_branches),
    )


def _idea_to_domain(doc: _IdeaDoc) -> SocialIdea:
    return SocialIdea(
        id=str(doc.id),
        workspace_id=doc.workspace,
        format=doc.format,
        hook=doc.hook,
        on_screen_text=doc.on_screen_text,
        caption=doc.caption,
        why=doc.why,
        script=tuple(doc.script or ()),
        hashtags=tuple(doc.hashtags or ()),
        platform=doc.platform,
        subreddit=doc.subreddit,
        status=doc.status,
        scheduled_at=doc.scheduled_at,
        calendar_event_id=doc.calendar_event_id,
        poster_svg=doc.poster_svg,
        reel_html=doc.reel_html,
        media_choice=doc.media_choice,
        source=doc.source,
        suggested_at=doc.suggested_at,
        post_ids=tuple(doc.post_ids or ()),
        published_url=doc.published_url,
        published_at=doc.published_at,
        x_post_id=doc.x_post_id,
        pillar=doc.pillar,
        hook_type=doc.hook_type,
        experiment_id=doc.experiment_id,
        blueprint_version=doc.blueprint_version,
        play_id=doc.play_id,
        based_on_slug=doc.based_on_slug,
        based_on_url=doc.based_on_url,
        based_on_label=doc.based_on_label,
        created_at=doc.createdAt,
        updated_at=doc.updatedAt,
    )


def _based_on_fields(item: GeneratedIdea, refs: list[Any]) -> dict[str, str]:
    """The ``based_on_*`` doc fields for a generated idea, copied from the format
    reference it names; {} when it names none of ``refs``."""
    ref = next((r for r in refs if item.based_on and r.ref.lower() == item.based_on), None)
    if ref is None:
        return {}
    return {
        "based_on_slug": ref.slug,
        "based_on_url": ref.url,
        "based_on_label": f"{ref.brand} · {ref.hook_type} hook",
    }


def _idea_to_response(i: SocialIdea) -> SocialIdeaResponse:
    return SocialIdeaResponse(
        id=i.id,
        workspace_id=i.workspace_id,
        format=i.format,
        hook=i.hook,
        on_screen_text=i.on_screen_text,
        caption=i.caption,
        why=i.why,
        script=list(i.script),
        hashtags=list(i.hashtags),
        platform=i.platform,
        subreddit=i.subreddit,
        status=i.status,
        scheduled_at=iso_utc(i.scheduled_at),
        calendar_event_id=i.calendar_event_id,
        poster_svg=i.poster_svg,
        reel_html=i.reel_html,
        media_choice=i.media_choice,
        source=i.source,
        suggested_at=iso_utc(i.suggested_at),
        post_ids=list(i.post_ids),
        published_url=i.published_url,
        published_at=iso_utc(i.published_at),
        x_post_id=i.x_post_id,
        pillar=i.pillar,
        hook_type=i.hook_type,
        experiment_id=i.experiment_id,
        blueprint_version=i.blueprint_version,
        play_id=i.play_id,
        based_on=(
            IdeaBasedOn(label=i.based_on_label, url=i.based_on_url) if i.based_on_url else None
        ),
        created_at=iso_utc(i.created_at),
        updated_at=iso_utc(i.updated_at),
    )


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


async def _profile_doc(workspace_id: str, profile_id: str | None = None) -> _ProfileDoc | None:
    if profile_id is None:
        docs = (
            await _ProfileDoc.find({"workspace": workspace_id, "archived_at": None})
            .sort([("updatedAt", -1), ("_id", -1)])
            .limit(1)
            .to_list()
        )
        return docs[0] if docs else None
    try:
        oid = PydanticObjectId(profile_id)
    except Exception:  # noqa: BLE001
        return None
    return await _ProfileDoc.find_one({"_id": oid, "workspace": workspace_id})


async def _require_profile_doc(workspace_id: str, profile_id: str | None = None) -> _ProfileDoc:
    doc = await _profile_doc(workspace_id, profile_id)
    if doc is None:
        raise NotFound("social_profile")
    return doc


async def require_profile(
    ctx: RequestContext, profile_id: str | None = None
) -> tuple[str, SocialProfile]:
    """The caller's workspace id and one of its profiles (the most recently updated when
    ``profile_id`` is omitted). Same NotFound as every profile route."""
    workspace_id = _require_workspace(ctx)
    return workspace_id, _profile_to_domain(await _require_profile_doc(workspace_id, profile_id))


async def list_profiles(ctx: RequestContext) -> SocialProfileListResponse:
    docs = (
        await _ProfileDoc.find({"workspace": _require_workspace(ctx), "archived_at": None})
        .sort([("createdAt", 1), ("_id", 1)])
        .limit(PROFILE_LIST_LIMIT)
        .to_list()
    )
    return SocialProfileListResponse(
        items=[_profile_to_response(_profile_to_domain(d)) for d in docs]
    )


async def oldest_profile_id(workspace_id: str) -> str | None:
    """System seam: the workspace's default brand for outreach rows, its OLDEST
    unarchived profile (``createdAt``, ties on ``_id``), or None when it has none."""
    docs = (
        await _ProfileDoc.find({"workspace": workspace_id, "archived_at": None})
        .sort([("createdAt", 1), ("_id", 1)])
        .limit(1)
        .to_list()
    )
    return str(docs[0].id) if docs else None


async def growth_branches(workspace_id: str, profile_id: str) -> tuple[str, ...]:
    """System seam: the Growth branches this brand turned on, as stored (empty means
    the default set, which the caller applies), or empty when the workspace has no
    such brand. The approved Blueprint read uses this to pause plays on an off branch."""
    doc = await _profile_doc(workspace_id, profile_id)
    return tuple(doc.growth_branches or ()) if doc is not None else ()


async def create_default_profile(workspace_id: str) -> str:
    """System seam: a new brand named after the workspace (``active`` stays off, so
    nothing starts drafting posts). Used only when the workspace has no brand."""
    from pocketpaw_ee.cloud.models.workspace import Workspace

    try:
        ws = await Workspace.get(PydanticObjectId(workspace_id))
    except Exception:  # noqa: BLE001 — a non-ObjectId workspace key has no doc
        ws = None
    doc = _ProfileDoc(
        workspace=workspace_id,
        company_name=ws.name if ws is not None and ws.name else workspace_id,
    )
    await doc.insert()
    # no-event: Growth › Social has no realtime subscriber; the profile list re-fetches.
    return str(doc.id)


async def create_profile(ctx: RequestContext) -> SocialProfileResponse:
    """Start a new, empty profile; the setup wizard fills it in."""
    doc = _ProfileDoc(workspace=_require_workspace(ctx))
    await doc.insert()
    # no-event: Growth › Social has no realtime subscriber; the wizard re-fetches.
    return _profile_to_response(_profile_to_domain(doc))


async def get_profile(ctx: RequestContext, profile_id: str | None = None) -> SocialProfileResponse:
    doc = await _require_profile_doc(_require_workspace(ctx), profile_id)
    return _profile_to_response(_profile_to_domain(doc))


def _apply_upsert(doc: _ProfileDoc, body: UpsertProfileRequest) -> None:
    sent = body.model_fields_set
    for name in ("owner_name", "company_name"):
        if name in sent:
            setattr(doc, name, getattr(body, name) or "")
    for name in _NULLABLE_FIELDS:
        if name in sent:
            setattr(doc, name, getattr(body, name) or None)
    if "description" in sent and body.description is not None:
        merged = {key: str((doc.description or {}).get(key) or "") for key in DESCRIPTION_FIELDS}
        for key in body.description.model_fields_set:
            merged[key] = (getattr(body.description, key) or "").strip()
        doc.description = merged
    if "analysis" in sent and body.analysis is not None:
        _apply_analysis_edit(doc, body.analysis)
    # Not in the loops above: ``False`` / ``0`` are real values, not "clear".
    if "active" in sent:
        doc.active = bool(body.active)
    if "weekly_post_quota" in sent:
        doc.weekly_post_quota = 5 if body.weekly_post_quota is None else body.weekly_post_quota
    if "github_repos" in sent:
        doc.github_repos = list(body.github_repos or [])
    if "reply_watch_handles" in sent:
        doc.reply_watch_handles = list(body.reply_watch_handles or [])
    if "reply_queries" in sent:
        doc.reply_queries = list(body.reply_queries or [])
    if "reply_cards_per_day" in sent:
        per_day = body.reply_cards_per_day
        doc.reply_cards_per_day = REPLY_CARDS_PER_DAY_DEFAULT if per_day is None else per_day
    if "growth_branches" in sent:
        doc.growth_branches = list(body.growth_branches or [])


def _apply_analysis_edit(doc: _ProfileDoc, patch: AnalysisPatch) -> None:
    current = _analysis_from_raw(doc.analysis) or SocialAnalysis()
    raw = _analysis_to_raw(current)
    for name in patch.model_fields_set:
        value = getattr(patch, name)
        if value is not None:
            raw[name] = list(value) if isinstance(value, list) else value
    doc.analysis = raw
    if doc.analysis_status in ("none", "failed"):
        doc.analysis_status = "ready"
        doc.analysis_error = None


async def upsert_profile(
    ctx: RequestContext, body: UpsertProfileRequest, profile_id: str | None = None
) -> SocialProfileResponse:
    """Apply the sent fields. With no ``profile_id`` and no profile yet, create
    the workspace's first one."""
    body = UpsertProfileRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    if profile_id is not None:
        doc = await _require_profile_doc(workspace_id, profile_id)
    else:
        doc = await _profile_doc(workspace_id)
    if doc is None:
        doc = _ProfileDoc(workspace=workspace_id)
        _apply_upsert(doc, body)
        await doc.insert()
    else:
        _apply_upsert(doc, body)
        await doc.save()
    # no-event: Growth › Social has no realtime subscriber; the wizard re-fetches.
    return _profile_to_response(_profile_to_domain(doc))


async def analyze_profile(
    ctx: RequestContext, profile_id: str | None = None
) -> SocialProfileResponse:
    """Read the website (if any) and run the analyst, in-request."""
    from pocketpaw_ee.cloud.growth.social import analyst as social_analyst

    workspace_id = _require_workspace(ctx)
    analyze_fn = social_analyst.resolve_analyze_fn()
    if analyze_fn is None:
        raise CloudError(
            503,
            "social.analyzer_unavailable",
            "Website analysis is not configured on this deployment",
        )
    doc = await _require_profile_doc(workspace_id, profile_id)
    profile = _profile_to_domain(doc)
    if not profile.website and not profile.has_description():
        raise ValidationError(
            "social.nothing_to_analyze",
            "Add a website or at least one description field before analysing",
        )

    request = AnalysisRequest(
        workspace_id=workspace_id,
        company_name=profile.company_name,
        website=profile.website,
        description=dict(profile.description),
    )
    try:
        outcome = await analyze_fn(request)
    except Exception:  # noqa: BLE001
        logger.warning("growth social: analysis raised for ws=%s", workspace_id, exc_info=True)
        outcome = AnalysisOutcome(error="The analysis failed. Try again shortly.")

    now = datetime.now(UTC)
    if outcome.analysis is not None:
        update: dict[str, Any] = {
            "analysis_status": "ready",
            "analysis_error": None,
            "analysis": _analysis_to_raw(outcome.analysis),
            "analyzed_at": now,
        }
    else:
        update = {
            "analysis_status": "failed",
            "analysis_error": (outcome.error or "The analysis failed.")[:300],
        }
    update["updatedAt"] = now
    await _ProfileDoc.find_one({"_id": doc.id, "workspace": workspace_id}).update({"$set": update})
    # no-event: Growth › Social has no realtime subscriber; the wizard re-fetches.
    return _profile_to_response(
        _profile_to_domain(await _require_profile_doc(workspace_id, str(doc.id)))
    )


async def complete_onboarding(
    ctx: RequestContext, profile_id: str | None = None
) -> SocialProfileResponse:
    """Stamp ``onboarding_completed_at`` once every required field is set."""
    workspace_id = _require_workspace(ctx)
    doc = await _require_profile_doc(workspace_id, profile_id)
    missing = _profile_to_domain(doc).missing_for_completion()
    if missing:
        raise ValidationError(
            "social.profile_incomplete", "Still needed before finishing: " + ", ".join(missing)
        )
    if doc.onboarding_completed_at is None:
        doc.onboarding_completed_at = datetime.now(UTC)
        await doc.save()
    # no-event: Growth › Social has no realtime subscriber; the wizard re-fetches.
    return _profile_to_response(_profile_to_domain(doc))


# ---------------------------------------------------------------------------
# Ideas
# ---------------------------------------------------------------------------


async def _fetch_idea_in_workspace(workspace_id: str, idea_id: str) -> _IdeaDoc:
    try:
        oid = PydanticObjectId(idea_id)
    except Exception as exc:  # noqa: BLE001
        raise NotFound("social_idea", idea_id) from exc
    doc = await _IdeaDoc.find_one({"_id": oid, "workspace": workspace_id})
    if doc is None:
        raise NotFound("social_idea", idea_id)
    return doc


async def _recent_hooks(workspace_id: str, profile: str) -> list[str]:
    docs = (
        await _IdeaDoc.find({"workspace": workspace_id, "profile": profile})
        .sort([("createdAt", -1), ("_id", -1)])
        .limit(RECENT_HOOKS_LIMIT)
        .to_list()
    )
    return [d.hook for d in docs if d.hook]


async def _play_picker(
    workspace_id: str, profile: str, bp: GrowthBlueprint | None, now: datetime
) -> Callable[[str], str | None]:
    """A picker stamping each new idea with the ``play:<id>`` it is made for: its
    platform's one active acting post play; with two or more, the one with the most
    posts left this ISO week (``posts_per_week`` minus ideas already stamped with it
    since Monday), a tie going to the core play, then the lower id. None when the
    platform has no acting play. Each pick counts, so one batch spreads over plays."""
    plays = bp.plays if bp is not None else {}
    acting = social_blueprint.acting_post_plays(bp) if bp is not None else {}
    today = _aware(now).astimezone(UTC).date()
    since = datetime.combine(review.parse_week(None, today), time.min, tzinfo=UTC)
    left: dict[str, int] = {}
    for play_id in (p for ids in acting.values() for p in ids):
        used = await _IdeaDoc.find(
            {
                "workspace": workspace_id,
                "profile": profile,
                "play_id": f"play:{play_id}",
                "createdAt": {"$gte": since},
            }
        ).count()
        left[play_id] = int(plays[play_id].get("posts_per_week") or 0) - used

    def pick(platform: str) -> str | None:
        ids = acting.get(platform or "x")  # no platform reads as X, as in live_posts
        if not ids:
            return None
        best = min(ids, key=lambda p: (-left[p], plays[p].get("status") != "core", p))
        left[best] -= 1
        return f"play:{best}"

    return pick


async def generate_ideas(
    ctx: RequestContext, body: GenerateIdeasRequest, profile_id: str | None = None
) -> SocialIdeaListResponse:
    """Ask the ideas agent for ``count`` new ideas and store them as ``new``."""
    from pocketpaw_ee.cloud.growth.researcher import ResearchUnavailable
    from pocketpaw_ee.cloud.growth.social import ideas as social_ideas

    body = GenerateIdeasRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    ideas_fn = social_ideas.resolve_ideas_fn()
    if ideas_fn is None:
        raise CloudError(
            503, "social.ideas_unavailable", "Idea generation is not configured on this deployment"
        )
    doc = await _profile_doc(workspace_id, profile_id)
    if doc is None or doc.onboarding_completed_at is None:
        raise ConflictError(
            "social.onboarding_incomplete", "Finish the Social setup before generating ideas"
        )

    profile = _profile_to_domain(doc)
    profile_key = str(doc.id)
    # Only passed when there are some, so an IdeasFn without the kwarg keeps working.
    rules = await _approved_learnings(workspace_id, profile_key)
    extra: dict[str, Any] = {"learnings": rules} if rules else {}
    refs = await _format_refs(workspace_id, profile_key)
    if refs:
        extra["references"] = refs
    bp = await social_blueprint.approved_for(workspace_id, profile_key)
    if bp is not None:
        extra["blueprint"] = bp
        if body.platform and not social_ideas.allowed_formats(body.platform, bp):
            raise ValidationError(
                "social.ideas_formats_all_dropped",
                "Every format for this platform is dropped. Set one back to testing.",
                {"platform": body.platform},
            )
    try:
        generated = await ideas_fn(
            profile,
            body.count,
            await _recent_hooks(workspace_id, profile_key),
            platform=body.platform,
            pulse=await _pulse_themes(workspace_id, profile_key),
            **extra,
        )
    except ResearchUnavailable as exc:
        raise CloudError(502, "social.ideas_failed", f"Idea generation failed: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        logger.warning("growth social: ideas run failed for ws=%s", workspace_id, exc_info=True)
        raise CloudError(502, "social.ideas_failed", "The ideas run failed") from exc

    pick = await _play_picker(workspace_id, profile_key, bp, datetime.now(UTC))
    docs: list[_IdeaDoc] = []
    for item in list(generated)[: body.count]:
        idea = _IdeaDoc(
            workspace=workspace_id,
            profile=profile_key,
            format=item.format,
            hook=item.hook,
            on_screen_text=item.on_screen_text,
            caption=item.caption,
            why=item.why,
            script=list(item.script),
            hashtags=list(item.hashtags),
            platform=item.platform,
            subreddit=item.subreddit,
            pillar=item.pillar,
            hook_type=item.hook_type,
            status="new",
            blueprint_version=bp.version if bp is not None else None,
            play_id=pick(item.platform),
            **_based_on_fields(item, refs),
        )
        await idea.insert()
        docs.append(idea)
    if not docs:
        raise CloudError(502, "social.ideas_failed", "The ideas run returned no usable ideas")
    # no-event: Growth › Social has no realtime subscriber; Blitz re-fetches.
    return SocialIdeaListResponse(items=[_idea_to_response(_idea_to_domain(d)) for d in docs])


async def list_ideas(
    ctx: RequestContext,
    *,
    status: str | None = None,
    profile_id: str | None = None,
    platform: str | None = None,
    source: str | None = None,
) -> SocialIdeaListResponse:
    workspace_id = _require_workspace(ctx)
    doc = await _profile_doc(workspace_id, profile_id)
    if doc is None:
        return SocialIdeaListResponse(items=[])
    query: dict[str, Any] = {"workspace": workspace_id, "profile": str(doc.id)}
    if status is not None:
        query["status"] = status
    if platform is not None:
        query["platform"] = platform
    if source is not None:
        # Rows from before ``source`` existed carry no key; they are manual.
        query["source"] = "daily" if source == "daily" else {"$ne": "daily"}
    docs = (
        await _IdeaDoc.find(query)
        .sort([("createdAt", -1), ("_id", -1)])
        .limit(IDEA_LIST_LIMIT)
        .to_list()
    )
    return SocialIdeaListResponse(items=[_idea_to_response(_idea_to_domain(d)) for d in docs])


async def scheduled_ideas(
    workspace_id: str, profile_id: str, start: datetime, end: datetime
) -> list[SocialIdea]:
    """The weekly Plan's placed ideas: every unskipped one scheduled in [start, end)."""
    docs = await _IdeaDoc.find(
        {
            "workspace": workspace_id,
            "profile": profile_id,
            "scheduled_at": {"$gte": start, "$lt": end},
            "status": {"$ne": "skipped"},
        }
    ).to_list()
    return [_idea_to_domain(d) for d in docs]


async def waiting_ideas(
    workspace_id: str, profile_id: str, channel: str, limit: int
) -> list[SocialIdea]:
    """Up to ``limit`` approved ideas for ``channel`` with no date and no post yet,
    oldest first. An idea with no platform counts as ``x``."""
    if limit <= 0:
        return []
    docs = (
        await _IdeaDoc.find(
            {
                "workspace": workspace_id,
                "profile": profile_id,
                "status": "approved",
                "platform": {"$in": ["x", ""]} if channel == "x" else channel,
                "scheduled_at": None,
                "post_ids.0": {"$exists": False},
            }
        )
        .sort([("createdAt", 1), ("_id", 1)])
        .limit(limit)
        .to_list()
    )
    return [_idea_to_domain(d) for d in docs]


# ---------------------------------------------------------------------------
# Daily X drafts
# ---------------------------------------------------------------------------


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def _daily_count(workspace_id: str, profile: str, since: datetime) -> int:
    return await _IdeaDoc.find(
        {
            "workspace": workspace_id,
            "profile": profile,
            "source": "daily",
            "createdAt": {"$gte": since},
        }
    ).count()


async def _free_slots(workspace_id: str, profile: str, now: datetime) -> list[datetime]:
    """Today's and tomorrow's slot times still ahead of ``now`` that no daily draft holds."""
    today = _day_start(now)
    held = await _IdeaDoc.find(
        {
            "workspace": workspace_id,
            "profile": profile,
            "source": "daily",
            "suggested_at": {"$gte": today},
        }
    ).to_list()
    taken = {_aware(d.suggested_at) for d in held if d.suggested_at is not None}
    slots = [
        today + timedelta(days=day, hours=hour) for day in (0, 1) for hour in DAILY_SLOT_HOURS_UTC
    ]
    return [slot for slot in slots if slot > now and slot not in taken]


async def _gather_changes(repos: list[str], since: datetime) -> list[Change]:
    changes_fn = resolve_changes_fn()
    if changes_fn is None or not repos:
        return []
    try:
        return list(await changes_fn(repos, since=since))
    except Exception:  # noqa: BLE001
        logger.warning("daily drafts: reading GitHub changes failed", exc_info=True)
        return []


def _x_posts_per_week(bp: GrowthBlueprint | None) -> int:
    """The daily drafts' X budget: the approved Blueprint's x channel; 0 with no
    approved Blueprint or one that plans no X."""
    if bp is None:
        return 0
    return next((c.posts_per_week for c in bp.channels if c.channel == "x"), 0)


async def _draft_daily(
    workspace_id: str, profile_id: str, now: datetime
) -> tuple[list[_IdeaDoc], int]:
    """The daily drafts this profile is owed right now, and how many drafts were dropped."""
    from pocketpaw_ee.cloud.growth.social import ideas as social_ideas

    ideas_fn = social_ideas.resolve_ideas_fn()
    doc = await _require_profile_doc(workspace_id, profile_id)
    if ideas_fn is None or not doc.active or doc.onboarding_completed_at is None:
        return [], 0
    profile_key = str(doc.id)
    # One read per run: the same version drives the budget, the prompt and the stamp.
    bp = await social_blueprint.approved_for(workspace_id, profile_key)
    if bp is None:
        logger.info("daily drafts: profile=%s skipped, no approved Blueprint", profile_key)
        return [], 0
    budget = _x_posts_per_week(bp)
    if budget <= 0:
        logger.info(
            "daily drafts: profile=%s skipped, approved Blueprint v%d plans no X posts",
            profile_key,
            bp.version,
        )
        return [], 0
    if not social_ideas.allowed_formats("x", bp):
        logger.info("daily drafts: profile=%s skipped, every X format is dropped", profile_key)
        return [], 0
    left_week = budget - await _daily_count(workspace_id, profile_key, now - timedelta(days=7))
    left_today = DAILY_DRAFTS_PER_DAY - await _daily_count(
        workspace_id, profile_key, _day_start(now)
    )
    n = min(left_week, left_today)
    if n <= 0:
        return [], 0

    profile = _profile_to_domain(doc)
    changes = await _gather_changes(list(doc.github_repos or ()), now - timedelta(hours=24))
    source_text = changes_text(changes)
    hooks = await _recent_hooks(workspace_id, profile_key)
    pulse = await _pulse_themes(workspace_id, profile_key)
    # The learning loop's two optional inputs, passed only when set (see generate_ideas).
    extra: dict[str, Any] = {}
    rules = await _approved_learnings(workspace_id, profile_key)
    if rules:
        extra["learnings"] = rules
    exp = await _running_experiment(workspace_id, profile_key, _aware(now))
    arm = await _next_arm(exp) if exp is not None else ""
    if exp is not None:
        extra["experiment_arm"] = (exp.variable, arm)
    extra["blueprint"] = bp
    refs = await _format_refs(workspace_id, profile_key)
    if refs:
        extra["references"] = refs
    kept: list[GeneratedIdea] = []
    reasons: list[str] = []
    dropped = 0
    retry_note: str | None = None
    for _attempt in range(2):  # the first call, then at most one retry
        generated = await ideas_fn(
            profile,
            n - len(kept),
            hooks,
            platform="x",
            pulse=pulse,
            changes=changes,
            retry_note=retry_note,
            **extra,
        )
        for idea in generated:
            problems = social_ideas.check_draft(idea, source_text, refs)
            if problems:
                dropped += 1
                reasons += [r for r in problems if r not in reasons]
            elif len(kept) < n:
                kept.append(idea)
        if len(kept) >= n:
            break
        retry_note = "; ".join(reasons) or None
    if dropped:
        logger.info("daily drafts: dropped %d draft(s) for profile=%s", dropped, profile_key)

    slots = await _free_slots(workspace_id, profile_key, now)
    pick = await _play_picker(workspace_id, profile_key, bp, now)
    docs: list[_IdeaDoc] = []
    for item, slot in zip(kept, slots, strict=False):
        idea_doc = _IdeaDoc(
            workspace=workspace_id,
            profile=profile_key,
            format=item.format,
            hook=item.hook,
            on_screen_text=item.on_screen_text,
            caption=item.caption,
            why=item.why,
            script=list(item.script),
            hashtags=list(item.hashtags),
            platform="x",
            pillar=item.pillar,
            hook_type=item.hook_type,
            status="new",
            source="daily",
            suggested_at=slot,
            blueprint_version=bp.version,
            play_id=pick("x"),
            **_based_on_fields(item, refs),
        )
        if exp is not None:  # stamp the arm the draft was written for
            setattr(idea_doc, exp.variable, arm)
            idea_doc.experiment_id = str(exp.id)
        await idea_doc.insert()
        docs.append(idea_doc)
    return docs, dropped


async def draft_daily_for_profile(
    workspace_id: str, profile_id: str, *, now: datetime | None = None
) -> list[SocialIdea]:
    """Draft this profile's X posts for today, within its approved Blueprint's weekly x
    budget and two a day.

    Skips (returns []) an inactive or not-yet-onboarded profile, one with no approved
    Blueprint, and one whose budget is used.
    Drafts that break ``check_draft`` are dropped; one retry is asked for with the reasons.
    Every draft is stored as ``new``: nothing here posts."""
    docs, _ = await _draft_daily(workspace_id, profile_id, now or datetime.now(UTC))
    # no-event: Growth › Social has no realtime subscriber; Blitz re-fetches.
    return [_idea_to_domain(d) for d in docs]


async def run_daily_drafts(now: datetime | None = None) -> dict[str, int]:
    """Draft today's X posts for every active, onboarded profile. One failing profile never
    stops the rest. Runs from the growth worker's cron."""
    from pocketpaw_ee.cloud.growth.social import ideas as social_ideas

    now = now or datetime.now(UTC)
    counts = {"profiles": 0, "drafted": 0, "dropped": 0, "failed": 0}
    if social_ideas.resolve_ideas_fn() is None:
        return counts
    # global-read: the sweep runs for every workspace; each doc carries its own tenant.
    docs = await _ProfileDoc.find(
        {"active": True, "onboarding_completed_at": {"$ne": None}, "archived_at": None}
    ).to_list()
    counts["profiles"] = len(docs)
    for doc in docs:
        try:
            made, dropped = await _draft_daily(doc.workspace, str(doc.id), now)
            counts["drafted"] += len(made)
            counts["dropped"] += dropped
        except Exception:  # noqa: BLE001
            counts["failed"] += 1
            logger.warning("daily drafts: profile=%s failed", doc.id, exc_info=True)
    logger.info(
        "daily drafts: profiles=%d drafted=%d dropped=%d failed=%d",
        counts["profiles"],
        counts["drafted"],
        counts["dropped"],
        counts["failed"],
    )
    # no-event: Growth › Social has no realtime subscriber; Blitz re-fetches.
    return counts


_SNAPSHOT_FIELDS = (
    "stars",
    "forks",
    "views",
    "uniques",
    "clones",
    "clone_uniques",
    "traffic_available",
)


async def _store_metric(workspace_id: str, snap: RepoSnapshot, now: datetime) -> None:
    """Write the day's row, or refresh it in place when a rerun finds one. A rerun that
    could not read traffic keeps the traffic an earlier run stored and refreshes the rest."""
    fields: dict[str, Any] = {k: getattr(snap, k) for k in _SNAPSHOT_FIELDS}
    fields["referrers"] = [dict(r) for r in snap.referrers]
    fields["captured_at"] = now
    key = {"workspace": workspace_id, "repo": snap.repo, "day": snap.day}
    doc = await _RepoMetricDoc.find_one(key)
    if doc is None:
        try:
            await _RepoMetricDoc(**key, **fields).insert()
            return
        except DuplicateKeyError:  # a parallel run inserted it first
            doc = await _RepoMetricDoc.find_one(key)
            if doc is None:
                raise
    if doc.traffic_available and not snap.traffic_available:
        fields = {k: fields[k] for k in ("stars", "forks", "captured_at")}
    for k, v in fields.items():
        setattr(doc, k, v)
    await doc.save()


async def run_repo_metrics(now: datetime | None = None) -> dict[str, int]:
    """Store yesterday's (UTC) stars, forks and traffic for every active profile's repos.

    One row per (workspace, repo, day); a rerun refreshes it. Each repo is read once per run
    and one failing repo never stops the rest. Runs from the growth worker's cron."""
    now = _aware(now or datetime.now(UTC))
    counts = {"repos": 0, "stored": 0, "failed": 0}
    metrics_fn = resolve_repo_metrics_fn()
    if metrics_fn is None:
        return counts
    day = (now - timedelta(days=1)).date().isoformat()
    # global-read: the sweep runs for every workspace; each doc carries its own tenant.
    docs = await _ProfileDoc.find({"active": True, "archived_at": None}).to_list()
    pairs: set[tuple[str, str]] = set()
    for doc in docs:
        for repo in doc.github_repos or ():
            if is_repo_slug(repo):
                pairs.add((doc.workspace, repo))
            else:
                logger.warning("repo metrics: skipping invalid repo slug %r", repo)
    counts["repos"] = len(pairs)
    snaps: dict[str, RepoSnapshot] = {}
    for workspace_id, repo in sorted(pairs):
        try:
            if repo not in snaps:
                snaps[repo] = await metrics_fn(repo, day=day)
            await _store_metric(workspace_id, snaps[repo], now)
            counts["stored"] += 1
        except Exception:  # noqa: BLE001
            counts["failed"] += 1
            logger.warning("repo metrics: %s failed", repo, exc_info=True)
    logger.info(
        "repo metrics: day=%s repos=%d stored=%d failed=%d",
        day,
        counts["repos"],
        counts["stored"],
        counts["failed"],
    )
    # no-event: Growth › Social has no realtime subscriber; readers re-fetch.
    return counts


async def repo_metrics(workspace_id: str, repo: str, since: date) -> list[RepoSnapshot]:
    """This workspace's stored days for one repo from ``since`` (inclusive), oldest first."""
    docs = (
        await _RepoMetricDoc.find(
            {"workspace": workspace_id, "repo": repo, "day": {"$gte": since.isoformat()}}
        )
        .sort("day")
        .to_list()
    )
    return [
        RepoSnapshot(
            repo=d.repo,
            day=d.day,
            referrers=tuple(d.referrers),
            **{k: getattr(d, k) for k in _SNAPSHOT_FIELDS},
        )
        for d in docs
    ]


SUMMARY_REPO_DAYS = 14


def _repo_summary(repo: str, rows: list[RepoSnapshot], today: date) -> MetricsRepoResponse:
    if not rows:
        return MetricsRepoResponse(repo=repo)
    latest = rows[-1]
    week_ago = (date.fromisoformat(latest.day) - timedelta(days=7)).isoformat()
    base = next((r for r in rows if r.day == week_ago), None)
    week_start = (today - timedelta(days=7)).isoformat()
    return MetricsRepoResponse(
        repo=repo,
        traffic_available=latest.traffic_available,
        uniques_week=sum(r.uniques for r in rows if r.day >= week_start),
        stars_week_delta=latest.stars - base.stars if base is not None else 0,
        stars=[RepoStarsPointResponse(day=r.day, stars=r.stars) for r in rows],
    )


async def metrics_summary(
    ctx: RequestContext, profile_id: str | None = None, now: datetime | None = None
) -> MetricsSummaryResponse:
    """The Today strip: the profile's X posts published yesterday (UTC) with their latest
    snapshot and tracked-link clicks, and its repos' last 14 days. A pure read."""
    workspace_id = _require_workspace(ctx)
    doc = await _profile_doc(workspace_id, profile_id)
    if doc is None:
        return MetricsSummaryResponse()
    today_start = _day_start(_aware(now or datetime.now(UTC)).astimezone(UTC))
    yesterday_start = today_start - timedelta(days=1)
    summary_query = {"workspace": workspace_id, "profile": str(doc.id), "platform": "x"}
    published = {"$gte": yesterday_start, "$lt": today_start}
    ideas = (
        await _IdeaDoc.find({**summary_query, "published_at": published})
        .sort("published_at", "_id")
        .to_list()
    )
    ids = [str(d.id) for d in ideas]
    snaps = await latest_metrics(workspace_id, ids)
    clicks = await link_clicks(workspace_id, ids)
    posts = []
    for d in ideas:
        if d.published_at is None:  # excluded by the query; narrows the type
            continue
        m = snaps.get(str(d.id))
        posts.append(
            MetricsPostResponse(
                idea_id=str(d.id),
                hook=d.hook,
                published_url=d.published_url,
                published_at=_aware(d.published_at),
                impressions=m.impressions if m else 0,
                likes=m.likes if m else 0,
                replies=m.replies if m else 0,
                reposts=m.reposts if m else 0,
                clicks=clicks.get(str(d.id), 0),
            )
        )
    today = today_start.date()
    since = today - timedelta(days=SUMMARY_REPO_DAYS)
    repos = [
        _repo_summary(repo, await repo_metrics(workspace_id, repo, since), today)
        for repo in doc.github_repos or ()
        if is_repo_slug(repo)
    ]
    return MetricsSummaryResponse(posts=posts, repos=repos)


async def draft_daily(ctx: RequestContext, profile_id: str | None = None) -> SocialIdeaListResponse:
    """Run today's X drafting for one profile now. 503 with no ideas writer, 409 before
    onboarding or while the profile is inactive, 502 when the run fails; an empty list with
    no approved Blueprint or once its x budget is used up."""
    from pocketpaw_ee.cloud.growth.researcher import ResearchUnavailable
    from pocketpaw_ee.cloud.growth.social import ideas as social_ideas

    workspace_id = _require_workspace(ctx)
    if social_ideas.resolve_ideas_fn() is None:
        raise CloudError(
            503, "social.ideas_unavailable", "Idea generation is not configured on this deployment"
        )
    doc = await _profile_doc(workspace_id, profile_id)
    if doc is None:
        raise NotFound("social_profile")
    if doc.onboarding_completed_at is None:
        raise ConflictError(
            "social.onboarding_incomplete", "Finish the Social setup before drafting posts"
        )
    if not doc.active:
        raise ConflictError(
            "social.profile_inactive", "Turn this product on before drafting its daily posts"
        )
    try:
        made = await draft_daily_for_profile(workspace_id, str(doc.id))
    except ResearchUnavailable as exc:
        raise CloudError(502, "social.ideas_failed", f"Idea generation failed: {exc}") from exc
    except CloudError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("daily drafts: run failed for ws=%s", workspace_id, exc_info=True)
        raise CloudError(502, "social.ideas_failed", "The drafting run failed") from exc
    # no-event: Growth › Social has no realtime subscriber; Blitz re-fetches.
    return SocialIdeaListResponse(items=[_idea_to_response(i) for i in made])


# ---------------------------------------------------------------------------
# Learning loop: experiments, the weekly review and founder-approved learnings
# ---------------------------------------------------------------------------

_VARIABLE_LABELS = {"format": "format", "pillar": "pillar", "hook_type": "hook type"}
LEARNING_LIST_LIMIT = 200
EXPERIMENT_LIST_LIMIT = 100


async def _fetch_in_workspace(doc_cls: Any, workspace_id: str, doc_id: str, kind: str) -> Any:
    try:
        oid = PydanticObjectId(doc_id)
    except Exception as exc:  # noqa: BLE001
        raise NotFound(kind, doc_id) from exc
    doc = await doc_cls.find_one({"_id": oid, "workspace": workspace_id})
    if doc is None:
        raise NotFound(kind, doc_id)
    return doc


def _experiment_response(doc: _ExperimentDoc) -> SocialExperimentResponse:
    return SocialExperimentResponse(
        id=str(doc.id),
        workspace_id=doc.workspace,
        profile_id=doc.profile,
        hypothesis=doc.hypothesis,
        variable=doc.variable,
        arm_a=doc.arm_a,
        arm_b=doc.arm_b,
        metric=doc.metric,
        keep_rule=doc.keep_rule,
        keep_threshold=doc.keep_threshold,
        min_posts_per_arm=doc.min_posts_per_arm,
        start=iso_utc(doc.start),
        end=iso_utc(doc.end),
        verdict=doc.verdict,
        closed_at=iso_utc(doc.closed_at),
        created_at=iso_utc(doc.createdAt),
    )


def _learning_response(doc: _LearningDoc) -> SocialLearningResponse:
    return SocialLearningResponse(
        id=str(doc.id),
        workspace_id=doc.workspace,
        profile_id=doc.profile,
        text=doc.text,
        source_experiment=doc.source_experiment,
        evidence=doc.evidence,
        status=doc.status,
        approved_at=iso_utc(doc.approved_at),
        retired_at=iso_utc(doc.retired_at),
        created_at=iso_utc(doc.createdAt),
        updated_at=iso_utc(doc.updatedAt),
    )


async def _approved_learnings(workspace_id: str, profile: str) -> list[str]:
    """The newest approved learnings' texts: the only learnings any prompt ever sees."""
    docs = (
        await _LearningDoc.find(
            {"workspace": workspace_id, "profile": profile, "status": "approved"}
        )
        .sort([("approved_at", -1), ("_id", -1)])
        .limit(MAX_APPROVED_LEARNINGS)
        .to_list()
    )
    return [d.text for d in docs]


async def unknown_learning_ids(workspace_id: str, profile: str, ids: list[str]) -> list[str]:
    """The ``ids`` that name no learning of this workspace and brand (any status),
    sorted. A string that is not an ObjectId is unknown. The blueprint draft save
    uses this; it is the only learning read outside this module."""
    oids = {i: PydanticObjectId(i) for i in ids if PydanticObjectId.is_valid(i)}
    found: set[str] = set()
    if oids:
        docs = await _LearningDoc.find(
            {"_id": {"$in": list(oids.values())}, "workspace": workspace_id, "profile": profile}
        ).to_list()
        found = {str(d.id) for d in docs}
    return sorted(i for i in ids if i not in oids or str(oids[i]) not in found)


async def _running_experiment(
    workspace_id: str, profile: str, now: datetime
) -> _ExperimentDoc | None:
    """The profile's running experiment while ``now`` is inside its window."""
    doc = await _ExperimentDoc.find_one(
        {"workspace": workspace_id, "profile": profile, "verdict": "running"}
    )
    if doc is None or not _aware(doc.start) <= now < _aware(doc.end):
        return None
    return doc


async def _next_arm(exp: _ExperimentDoc) -> str:
    """The arm with fewer of this experiment's daily drafts since its start; A on a tie."""
    query = {
        "workspace": exp.workspace,
        "profile": exp.profile,
        "experiment_id": str(exp.id),
        "source": "daily",
        "createdAt": {"$gte": exp.start},
    }
    count_a = await _IdeaDoc.find({**query, exp.variable: exp.arm_a}).count()
    count_b = await _IdeaDoc.find({**query, exp.variable: exp.arm_b}).count()
    return exp.arm_b if count_b < count_a else exp.arm_a


async def create_experiment(
    ctx: RequestContext, body: CreateExperimentRequest, profile_id: str | None = None
) -> SocialExperimentResponse:
    """Start an experiment. 404 without a profile, 409 while another one is running."""
    body = CreateExperimentRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    profile = await _require_profile_doc(workspace_id, profile_id)
    profile_key = str(profile.id)
    running = await _ExperimentDoc.find_one(
        {"workspace": workspace_id, "profile": profile_key, "verdict": "running"}
    )
    if running is not None:
        raise ConflictError(
            "social.experiment_running", "Close the running experiment before starting another"
        )
    start = body.start or datetime.now(UTC)
    end = body.end or start + timedelta(days=EXPERIMENT_DAYS)
    if end <= start:
        raise ValidationError("social.experiment_window", "The experiment must end after it starts")
    doc = _ExperimentDoc(
        workspace=workspace_id,
        profile=profile_key,
        hypothesis=body.hypothesis,
        variable=body.variable,
        arm_a=body.arm_a,
        arm_b=body.arm_b,
        metric=body.metric,
        keep_rule=body.keep_rule,
        keep_threshold=body.keep_threshold,
        min_posts_per_arm=body.min_posts_per_arm,
        start=start,
        end=end,
    )
    await doc.insert()
    # no-event: Growth › Social has no realtime subscriber; the dashboard re-fetches.
    return _experiment_response(doc)


async def list_experiments(
    ctx: RequestContext, profile_id: str | None = None
) -> SocialExperimentListResponse:
    workspace_id = _require_workspace(ctx)
    profile = await _profile_doc(workspace_id, profile_id)
    if profile is None:
        return SocialExperimentListResponse(items=[])
    docs = (
        await _ExperimentDoc.find({"workspace": workspace_id, "profile": str(profile.id)})
        .sort([("start", -1), ("_id", -1)])
        .limit(EXPERIMENT_LIST_LIMIT)
        .to_list()
    )
    return SocialExperimentListResponse(items=[_experiment_response(d) for d in docs])


def _fmt(value: float | None) -> str:
    return "no data" if value is None else f"{value:.2f}"


def _close_learning(
    doc: _ExperimentDoc, arms: list[dict[str, Any]], min_posts_met: bool
) -> tuple[str, str]:
    """The text and evidence of the learning a keep / no-difference close proposes."""
    label = _VARIABLE_LABELS.get(doc.variable, doc.variable)
    a, b = arms
    if doc.verdict == "no_difference":
        text = (
            f'{label.capitalize()} "{doc.arm_a}" and "{doc.arm_b}" made no clear difference '
            f"to {doc.metric} ({_fmt(a['metric_average'])} vs {_fmt(b['metric_average'])})."
        )
    else:
        win, lose = (a, b) if doc.verdict == "keep_a" else (b, a)
        text = (
            f'Prefer {label} "{win["value"]}" over "{lose["value"]}": {doc.metric} '
            f"{_fmt(win['metric_average'])} vs {_fmt(lose['metric_average'])}."
        )
    evidence = (
        f"Experiment: {doc.hypothesis} Arm A {doc.arm_a}: {a['posts']} posts, average "
        f"{_fmt(a['metric_average'])}. Arm B {doc.arm_b}: {b['posts']} posts, average "
        f"{_fmt(b['metric_average'])}. Minimum {doc.min_posts_per_arm} posts per arm "
        f"{'met' if min_posts_met else 'not met'}. Keep rule: {doc.keep_rule or 'none'} "
        f"(threshold {doc.keep_threshold:g})."
    )
    return text[:MAX_LEARNING_CHARS], evidence[:MAX_EVIDENCE_CHARS]


async def close_experiment(
    ctx: RequestContext, experiment_id: str, body: CloseExperimentRequest
) -> CloseExperimentResponse:
    """Close a running experiment with a verdict. A keep or no-difference verdict proposes
    one learning stating the result and its evidence; it is only ``proposed``."""
    body = CloseExperimentRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    doc = await _fetch_in_workspace(
        _ExperimentDoc, workspace_id, experiment_id, "social_experiment"
    )
    if doc.verdict != "running":
        raise ConflictError("social.experiment_closed", "This experiment is already closed")
    doc.verdict = body.verdict
    doc.closed_at = datetime.now(UTC)
    await doc.save()
    learning = None
    if body.verdict != "stopped":
        arms, met = await _experiment_arms(workspace_id, doc)
        text, evidence = _close_learning(doc, arms, met)
        learning = _LearningDoc(
            workspace=workspace_id,
            profile=doc.profile,
            text=text,
            evidence=evidence,
            source_experiment=str(doc.id),
        )
        await learning.insert()
    # no-event: Growth › Social has no realtime subscriber; the dashboard re-fetches.
    return CloseExperimentResponse(
        experiment=_experiment_response(doc),
        learning=_learning_response(learning) if learning else None,
    )


# --- the weekly review ------------------------------------------------------------------


async def _post_rows(
    workspace_id: str, profile: _ProfileDoc, ideas: list[_IdeaDoc]
) -> list[dict[str, Any]]:
    """Review rows for published ideas: snapshot, clicks, rates and repo uniques."""
    if not ideas:
        return []
    ids = [str(d.id) for d in ideas]
    snaps: dict[str, list[PostMetrics]] = {}
    for m in await _MetricDoc.find(
        {"workspace": workspace_id, "idea": {"$in": ids}, **_X_ROWS}
    ).to_list():
        snaps.setdefault(m.idea, []).append(
            PostMetrics(
                workspace_id=m.workspace,
                idea_id=m.idea,
                x_post_id=m.x_post_id,
                age_bucket=m.age_bucket,
                captured_at=_aware(m.captured_at),
                **{k: getattr(m, k) for k in METRIC_FIELDS},
            )
        )
    clicks = await link_clicks(workspace_id, ids)
    days = [_aware(d.published_at).date() for d in ideas if d.published_at]
    day_uniques: dict[str, int] = {}
    repos = [r for r in profile.github_repos or () if is_repo_slug(r)]
    if repos and days:
        for row in await _RepoMetricDoc.find(
            {
                "workspace": workspace_id,
                "repo": {"$in": repos},
                "day": {
                    "$gte": min(days).isoformat(),
                    "$lt": (max(days) + timedelta(days=7)).isoformat(),
                },
            }
        ).to_list():
            day_uniques[row.day] = day_uniques.get(row.day, 0) + row.uniques
    rows = []
    for d in ideas:
        idea_id = str(d.id)
        published = _aware(d.published_at) if d.published_at else None
        info = {
            "idea_id": idea_id,
            "hook": d.hook,
            "format": d.format,
            "pillar": d.pillar,
            "hook_type": d.hook_type,
            "experiment_id": d.experiment_id,
            "published_url": d.published_url,
            "published_at": iso_utc(published),
        }
        uniques = review.uniques_after(day_uniques, published.date()) if published else 0
        rows.append(
            review.post_row(
                info, review.pick_snapshot(snaps.get(idea_id, [])), clicks.get(idea_id, 0), uniques
            )
        )
    return rows


async def _experiment_arms(
    workspace_id: str, exp: _ExperimentDoc
) -> tuple[list[dict[str, Any]], bool]:
    profile = await _require_profile_doc(workspace_id, exp.profile)
    ideas = await _IdeaDoc.find(
        {
            "workspace": workspace_id,
            "profile": exp.profile,
            "experiment_id": str(exp.id),
            "published_at": {"$ne": None},
        }
    ).to_list()
    rows = await _post_rows(workspace_id, profile, ideas)
    return review.arm_table(
        rows,
        variable=exp.variable,
        arm_a=exp.arm_a,
        arm_b=exp.arm_b,
        metric=exp.metric,
        min_posts_per_arm=exp.min_posts_per_arm,
    )


async def get_review(
    ctx: RequestContext, profile_id: str | None = None, week: str | None = None
) -> SocialReviewResponse:
    """One ISO week (UTC) of a profile's published X posts, read on request. Pure read."""
    workspace_id = _require_workspace(ctx)
    try:
        monday = review.parse_week(week, datetime.now(UTC).date())
    except ValueError as exc:
        raise ValidationError("social.week_invalid", str(exc)) from exc
    profile = await _profile_doc(workspace_id, profile_id)
    if profile is None:
        raise NotFound("social_profile")
    profile_key = str(profile.id)
    start = datetime.combine(monday, datetime.min.time(), tzinfo=UTC)
    end = start + timedelta(days=7)
    ideas = (
        await _IdeaDoc.find(
            {
                "workspace": workspace_id,
                "profile": profile_key,
                "published_at": {"$gte": start, "$lt": end},
            }
        )
        .sort([("published_at", 1), ("_id", 1)])
        .to_list()
    )
    rows = await _post_rows(workspace_id, profile, ideas)
    exp = await _ExperimentDoc.find_one(
        {"workspace": workspace_id, "profile": profile_key, "verdict": "running"}
    )
    if exp is None:
        exp = (
            await _ExperimentDoc.find({"workspace": workspace_id, "profile": profile_key})
            .sort([("start", -1), ("_id", -1)])
            .first_or_none()
        )
    experiment = None
    if exp is not None:
        arms, met = await _experiment_arms(workspace_id, exp)
        experiment = {"experiment": _experiment_response(exp), "arms": arms, "min_posts_met": met}
    repos = [r for r in profile.github_repos or () if is_repo_slug(r)]
    repo_rows = []
    if repos:
        repo_rows = [
            (r.repo, r.day, r.stars, r.uniques)
            for r in await _RepoMetricDoc.find(
                {
                    "workspace": workspace_id,
                    "repo": {"$in": repos},
                    "day": {
                        "$gte": (monday - timedelta(days=7)).isoformat(),
                        "$lt": (monday + timedelta(days=7)).isoformat(),
                    },
                }
            ).to_list()
        ]
    return SocialReviewResponse.model_validate(
        {
            "profile_id": profile_key,
            "week": review.week_label(monday),
            "start": iso_utc(start),
            "end": iso_utc(end),
            "posts": rows,
            "tags": review.tag_averages(rows),
            "experiment": experiment,
            "repos": review.repo_weeks(repo_rows, monday),
        }
    )


# --- learnings ---------------------------------------------------------------------------


async def list_learnings(
    ctx: RequestContext, profile_id: str | None = None, status: str | None = None
) -> SocialLearningListResponse:
    workspace_id = _require_workspace(ctx)
    profile = await _profile_doc(workspace_id, profile_id)
    if profile is None:
        return SocialLearningListResponse(items=[])
    query: dict[str, Any] = {"workspace": workspace_id, "profile": str(profile.id)}
    if status is not None:
        query["status"] = status
    docs = (
        await _LearningDoc.find(query)
        .sort([("createdAt", -1), ("_id", -1)])
        .limit(LEARNING_LIST_LIMIT)
        .to_list()
    )
    return SocialLearningListResponse(items=[_learning_response(d) for d in docs])


_LEARNING_MOVES = {("proposed", "approved"), ("proposed", "retired"), ("approved", "retired")}


async def update_learning(
    ctx: RequestContext, learning_id: str, body: UpdateLearningRequest
) -> SocialLearningResponse:
    """Edit a proposed or approved learning's text, and/or approve, reject or retire it.
    Status only moves forward; 409 otherwise, and on any edit of a retired learning."""
    body = UpdateLearningRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    doc = await _fetch_in_workspace(_LearningDoc, workspace_id, learning_id, "social_learning")
    if doc.status == "retired":
        raise ConflictError("social.learning_retired", "A retired learning cannot change")
    if body.status is not None and body.status != doc.status:
        if (doc.status, body.status) not in _LEARNING_MOVES:
            raise ConflictError(
                "social.learning_transition", f"A {doc.status} learning cannot become {body.status}"
            )
        doc.status = body.status
        now = datetime.now(UTC)
        if body.status == "approved":
            doc.approved_at = now
        else:
            doc.retired_at = now
    if body.text is not None:
        doc.text = body.text
    await doc.save()
    # no-event: Growth › Social has no realtime subscriber; the dashboard re-fetches.
    return _learning_response(doc)


async def propose_learnings(
    ctx: RequestContext, profile_id: str | None = None, week: str | None = None
) -> SocialLearningListResponse:
    """One model call over the week's review: at most three learnings stored as
    ``proposed``. Any with an em or en dash is dropped. 503 with no ``LearningsFn``."""
    from pocketpaw_ee.cloud.growth.researcher import ResearchUnavailable
    from pocketpaw_ee.cloud.growth.social import learnings as social_learnings
    from pocketpaw_ee.cloud.growth.social.ideas import has_dash

    workspace_id = _require_workspace(ctx)
    learnings_fn = social_learnings.resolve_learnings_fn()
    if learnings_fn is None:
        raise CloudError(
            503, "social.learnings_unavailable", "Learnings are not configured on this deployment"
        )
    data = await get_review(ctx, profile_id, week)
    profile = await _require_profile_doc(workspace_id, data.profile_id)
    try:
        proposed = await learnings_fn(_profile_to_domain(profile), data.model_dump())
    except ResearchUnavailable as exc:
        raise CloudError(502, "social.learnings_failed", f"Learnings failed: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        logger.warning("growth social: learnings run failed ws=%s", workspace_id, exc_info=True)
        raise CloudError(502, "social.learnings_failed", "The learnings run failed") from exc
    docs: list[_LearningDoc] = []
    for item in list(proposed)[:MAX_PROPOSED_LEARNINGS]:
        text = item.text.strip()[:MAX_LEARNING_CHARS]
        evidence = item.evidence.strip()[:MAX_EVIDENCE_CHARS]
        if not text or has_dash(text) or has_dash(evidence):
            continue
        doc = _LearningDoc(
            workspace=workspace_id, profile=data.profile_id, text=text, evidence=evidence
        )
        await doc.insert()
        docs.append(doc)
    # no-event: Growth › Social has no realtime subscriber; the dashboard re-fetches.
    return SocialLearningListResponse(items=[_learning_response(d) for d in docs])


# ---------------------------------------------------------------------------
# Reply cards (X): drafted only; a person posts each by hand from its intent link
# ---------------------------------------------------------------------------

REPLY_LIST_LIMIT = 200
# Cards made this recently block their post from a second card before any insert
# (the posts read are at most 24 h old); the unique index is the backstop.
REPLY_SEEN_WINDOW = timedelta(days=2)


def _reply_to_domain(doc: _ReplyDoc) -> ReplyCard:
    return ReplyCard(
        id=str(doc.id),
        workspace_id=doc.workspace,
        profile_id=doc.profile,
        target_post_id=doc.target_post_id,
        platform=doc.platform,
        target_url=doc.target_url,
        author=doc.author,
        context=doc.context,
        draft_text=doc.draft_text,
        intent_url=doc.intent_url,
        why=doc.why,
        status=doc.status,
        blueprint_version=doc.blueprint_version,
        origin=doc.origin,
        created_at=doc.createdAt,
        updated_at=doc.updatedAt,
    )


def _reply_to_response(r: ReplyCard) -> ReplyDraftResponse:
    return ReplyDraftResponse(
        id=r.id,
        workspace_id=r.workspace_id,
        profile_id=r.profile_id,
        platform=r.platform,
        target_post_id=r.target_post_id,
        target_url=r.target_url,
        author=r.author,
        context=r.context,
        draft_text=r.draft_text,
        intent_url=r.intent_url,
        why=r.why,
        status=r.status,
        blueprint_version=r.blueprint_version,
        origin=r.origin,
        created_at=iso_utc(r.created_at),
        updated_at=iso_utc(r.updated_at),
    )


async def _own_x_handles(workspace_id: str, profile: str) -> set[str]:
    """The profile's connected X usernames (a read of its Postiz org), lowercased, so
    its own posts get no card. Empty when Postiz is off or the read fails."""
    postiz = resolve_postiz()
    if postiz is None:
        return set()
    try:
        org = await _postiz_org(workspace_id, profile)
        rows = await postiz.list_integrations(decrypt(org.api_key_enc)) if org else []
    except Exception:  # noqa: BLE001
        logger.warning("reply drafts: reading connected accounts failed", exc_info=True)
        return set()
    return {
        str(r["profile"]).lstrip("@").lower()
        for r in rows
        if isinstance(r, dict) and r.get("identifier") == "x" and r.get("profile")
    }


async def _draft_replies(
    workspace_id: str, profile_id: str, now: datetime
) -> tuple[list[_ReplyDoc], int]:
    """The reply cards this profile is owed right now, and how many drafts were dropped."""
    from pocketpaw_ee.cloud.growth.social import replies as social_replies

    draft_fn = social_replies.resolve_reply_draft_fn()
    doc = await _require_profile_doc(workspace_id, profile_id)
    handles = list(doc.reply_watch_handles or ())
    queries = list(doc.reply_queries or ())
    if draft_fn is None or not doc.active or doc.onboarding_completed_at is None:
        return [], 0
    if not (handles or queries):
        return [], 0
    profile_key = str(doc.id)
    scope = {"workspace": workspace_id, "profile": profile_key}
    # Agent-made cards have their own daily cap (AGENT_CARDS_PER_DAY).
    today = {**scope, "origin": {"$ne": "agent"}, "createdAt": {"$gte": _day_start(now)}}
    left = doc.reply_cards_per_day - await _ReplyDoc.find(today).count()
    if left <= 0:
        return [], 0
    since_seen = now - REPLY_SEEN_WINDOW
    recent = await _ReplyDoc.find({**scope, "createdAt": {"$gte": since_seen}}).to_list()
    candidates = await social_replies.find_candidates(
        workspace_id,
        handles,
        queries,
        now=now,
        own_handles=await _own_x_handles(workspace_id, profile_key),
        skip_ids={d.target_post_id for d in recent},
        limit=left,
    )
    if not candidates:
        return [], 0

    changes = await _gather_changes(list(doc.github_repos or ()), now - timedelta(hours=24))
    bp = await social_blueprint.approved_for(workspace_id, profile_key)
    extra: dict[str, Any] = {"blueprint": bp} if bp is not None else {}
    generated = await draft_fn(_profile_to_domain(doc), candidates, changes=changes, **extra)
    targets = {c.post_id: c for c in candidates}
    docs: list[_ReplyDoc] = []
    dropped = 0
    for reply in generated:
        target = targets.pop(reply.post_id, None)
        if target is None:
            continue
        source = social_replies.reply_source_text(target.text, changes)
        if social_replies.check_reply(reply.text, source):
            dropped += 1
            continue
        card = _ReplyDoc(
            workspace=workspace_id,
            profile=profile_key,
            platform="x",
            target_post_id=target.post_id,
            target_url=target.url,
            author=target.author,
            context=target.text,
            draft_text=reply.text,
            intent_url=social_replies.intent_url(target.post_id, reply.text),
            why=reply.why,
            status="new",
            source_text=source,
            blueprint_version=bp.version if bp is not None else None,
        )
        try:
            await card.insert()
        except DuplicateKeyError:
            continue  # another run carded this post first; a post never gets two cards
        docs.append(card)
    if dropped:
        logger.info("reply drafts: dropped %d draft(s) for profile=%s", dropped, profile_key)
    return docs, dropped


async def draft_replies_for_profile(
    workspace_id: str, profile_id: str, *, now: datetime | None = None
) -> list[ReplyCard]:
    """Draft this profile's reply cards now, within its ``reply_cards_per_day``.

    Skips (returns []) an inactive or not-yet-onboarded profile and one with no watch
    handle or query. Drafts that break ``replies.check_reply`` are dropped. Every card
    is stored as ``new``: nothing here posts."""
    docs, _ = await _draft_replies(workspace_id, profile_id, now or datetime.now(UTC))
    # no-event: Growth › Social has no realtime subscriber; the reply list re-fetches.
    return [_reply_to_domain(d) for d in docs]


async def run_reply_drafts(now: datetime | None = None) -> dict[str, int]:
    """Draft reply cards for every active, onboarded profile with a watch handle or query.
    One failing profile never stops the rest. Runs from the growth worker's cron."""
    from pocketpaw_ee.cloud.growth.social import replies as social_replies

    now = now or datetime.now(UTC)
    counts = {"profiles": 0, "drafted": 0, "dropped": 0, "failed": 0}
    if social_replies.resolve_reply_draft_fn() is None:
        return counts
    # global-read: the sweep runs for every workspace; each doc carries its own tenant.
    docs = await _ProfileDoc.find(
        {
            "active": True,
            "onboarding_completed_at": {"$ne": None},
            "archived_at": None,
            "$or": [
                {"reply_watch_handles.0": {"$exists": True}},
                {"reply_queries.0": {"$exists": True}},
            ],
        }
    ).to_list()
    counts["profiles"] = len(docs)
    for doc in docs:
        try:
            made, dropped = await _draft_replies(doc.workspace, str(doc.id), now)
            counts["drafted"] += len(made)
            counts["dropped"] += dropped
        except Exception:  # noqa: BLE001
            counts["failed"] += 1
            logger.warning("reply drafts: profile=%s failed", doc.id, exc_info=True)
    logger.info(
        "reply drafts: profiles=%d drafted=%d dropped=%d failed=%d",
        counts["profiles"],
        counts["drafted"],
        counts["dropped"],
        counts["failed"],
    )
    # no-event: Growth › Social has no realtime subscriber; the reply list re-fetches.
    return counts


async def draft_replies(
    ctx: RequestContext, profile_id: str | None = None
) -> ReplyDraftListResponse:
    """Draft this product's reply cards now. 503 with no reply drafter, 404 with no
    profile, 409 before onboarding, while inactive or with nothing to watch, 502 when
    the run fails; an empty list once today's cards are used up."""
    from pocketpaw_ee.cloud.growth.researcher import ResearchUnavailable
    from pocketpaw_ee.cloud.growth.social import replies as social_replies

    workspace_id = _require_workspace(ctx)
    if social_replies.resolve_reply_draft_fn() is None:
        raise CloudError(
            503, "social.replies_unavailable", "Reply drafting is not configured on this deployment"
        )
    doc = await _require_profile_doc(workspace_id, profile_id)
    if doc.onboarding_completed_at is None:
        raise ConflictError(
            "social.onboarding_incomplete", "Finish the Social setup before drafting replies"
        )
    if not doc.active:
        raise ConflictError(
            "social.profile_inactive", "Turn this product on before drafting its replies"
        )
    if not (doc.reply_watch_handles or doc.reply_queries):
        raise ConflictError(
            "social.no_reply_sources", "Add an X handle to watch or a search to draft replies"
        )
    try:
        made = await draft_replies_for_profile(workspace_id, str(doc.id))
    except ResearchUnavailable as exc:
        raise CloudError(502, "social.replies_failed", f"Reply drafting failed: {exc}") from exc
    except CloudError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("reply drafts: run failed for ws=%s", workspace_id, exc_info=True)
        raise CloudError(502, "social.replies_failed", "The reply drafting run failed") from exc
    # no-event: Growth › Social has no realtime subscriber; the reply list re-fetches.
    return ReplyDraftListResponse(items=[_reply_to_response(r) for r in made])


async def list_replies(
    ctx: RequestContext, *, profile_id: str | None = None, status: str | None = None
) -> ReplyDraftListResponse:
    """One profile's reply cards, newest first, optionally one status."""
    workspace_id = _require_workspace(ctx)
    doc = await _profile_doc(workspace_id, profile_id)
    if doc is None:
        return ReplyDraftListResponse(items=[])
    reply_query: dict[str, Any] = {"workspace": workspace_id, "profile": str(doc.id)}
    if status is not None:
        reply_query["status"] = status
    docs = (
        await _ReplyDoc.find(reply_query)
        .sort([("createdAt", -1), ("_id", -1)])
        .limit(REPLY_LIST_LIMIT)
        .to_list()
    )
    return ReplyDraftListResponse(items=[_reply_to_response(_reply_to_domain(d)) for d in docs])


TODAY_RECENT_WINDOW = timedelta(days=14)
TODAY_PICK_A_BRAND = "This workspace has several Growth brands. Call again with a brand_id."
_TODAY_RECENT_CAP = 1000


async def _require_action(ctx: RequestContext, action: str) -> str:
    """The caller's workspace once ``ctx.user_id`` holds ``action`` there; the
    same RBAC check (role, then per-member override) the routes' guard runs.
    For callers with no route guard in front (the MCP tools)."""
    from pocketpaw_ee.cloud.models.user import User as _UserDoc
    from pocketpaw_ee.guards import rbac
    from pocketpaw_ee.guards.deps import check_workspace_action

    workspace_id = _require_workspace(ctx)
    try:
        user = await _UserDoc.get(PydanticObjectId(ctx.user_id))
    except Exception:  # noqa: BLE001 — a malformed id is no user
        user = None
    if user is None:
        raise Forbidden("social.no_user", "Could not resolve the calling user")
    try:
        await check_workspace_action(user, workspace_id, action)
    except rbac.Forbidden as exc:
        raise Forbidden(exc.code, f"You do not have the {action} permission") from exc
    return workspace_id


async def get_today_for_agent(
    ctx: RequestContext, profile_id: str | None = None, *, now: datetime | None = None
) -> dict[str, Any]:
    """Growth's reply-card day for an agent (the public and in-process MCP tools).

    Always ``brands`` (id, name). With ``profile_id``, or when the workspace has
    exactly one brand, also ``brand`` (several brands and no id add a ``note``
    asking for one): its watch list, today's (UTC) cards and the
    target post ids of cards made in the last 14 days. Read-only; needs
    ``growth.read``; a foreign or unknown ``profile_id`` is NotFound."""
    workspace_id = await _require_action(ctx, "growth.read")
    docs = (
        await _ProfileDoc.find({"workspace": workspace_id, "archived_at": None})
        .sort([("createdAt", 1), ("_id", 1)])
        .limit(PROFILE_LIST_LIMIT)
        .to_list()
    )
    result: dict[str, Any] = {"brands": [{"id": str(d.id), "name": d.company_name} for d in docs]}
    if profile_id is None and len(docs) != 1:
        if docs:
            result["note"] = TODAY_PICK_A_BRAND
        return result
    doc = await _require_profile_doc(workspace_id, profile_id) if profile_id else docs[0]
    now = _aware(now or datetime.now(UTC))
    cards = (
        await _ReplyDoc.find(
            {
                "workspace": workspace_id,
                "profile": str(doc.id),
                "createdAt": {"$gte": now - TODAY_RECENT_WINDOW},
            }
        )
        .sort([("createdAt", -1), ("_id", -1)])
        .limit(_TODAY_RECENT_CAP)
        .to_list()
    )
    day = _day_start(now)
    result["brand"] = {
        "id": str(doc.id),
        "name": doc.company_name,
        "watch": {
            "handles": list(doc.reply_watch_handles),
            "searches": list(doc.reply_queries),
            "cards_per_day": doc.reply_cards_per_day,
        },
        "today": [
            {
                "target_url": c.target_url,
                "author": c.author,
                "status": c.status,
                "origin": c.origin,
            }
            for c in cards
            if _aware(c.createdAt) >= day
        ],
        "recent_target_post_ids": [c.target_post_id for c in cards],
    }
    return result


AGENT_CARDS_PER_CALL = 20
# Agent cards per brand per UTC day; separate from ``reply_cards_per_day``.
AGENT_CARDS_PER_DAY = 40
_X_HOSTS = frozenset(
    f"{sub}{host}" for sub in ("", "www.", "mobile.") for host in ("x.com", "twitter.com")
)
_X_STATUS_PATH = re.compile(r"^/([A-Za-z0-9_]{1,15})/status/(\d{1,25})/?$")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _x_status(url: str) -> tuple[str, str] | None:
    """``(handle, post_id)`` of an https x.com / twitter.com status URL, else None."""
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc.lower() not in _X_HOSTS:
        return None
    m = _X_STATUS_PATH.match(parts.path)
    return (m.group(1), m.group(2)) if m else None


def _plain(value: Any, cap: int) -> str:
    """Untrusted card text as stored: a string, control characters dropped, trimmed, capped."""
    return _CONTROL.sub("", value if isinstance(value, str) else "").strip()[:cap]


async def add_agent_reply_cards(
    ctx: RequestContext,
    profile_id: str,
    cards: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Store reply cards an agent found (the public and in-process MCP tools).

    Each card is ``{post_url, author, gist, angle, draft_text?}`` and is stored as a
    ``new`` card with ``origin="agent"``; nothing here posts. Needs ``growth.write``;
    a foreign or unknown ``profile_id`` is NotFound. A card with a post that already
    has one (stored, or earlier in this call) is skipped; a bad one is rejected with a
    reason (``bad_url``, ``missing_field``, the ``check_reply`` reasons, ``too_many``
    past ``AGENT_CARDS_PER_CALL``, ``daily_cap`` past ``AGENT_CARDS_PER_DAY``)."""
    from pocketpaw_ee.cloud.growth.social import replies as social_replies

    workspace_id = await _require_action(ctx, "growth.write")
    if not profile_id:
        raise NotFound("social_profile")
    doc = await _require_profile_doc(workspace_id, profile_id)
    profile_key = str(doc.id)
    now = _aware(now or datetime.now(UTC))
    left = (
        AGENT_CARDS_PER_DAY
        - await _ReplyDoc.find(
            {
                "workspace": workspace_id,
                "profile": profile_key,
                "origin": "agent",
                "createdAt": {"$gte": _day_start(now)},
            }
        ).count()
    )
    added = skipped = 0
    rejected: list[dict[str, str]] = []
    seen: set[str] = set()
    for i, card in enumerate(cards):
        card = card if isinstance(card, dict) else {}
        post_url = _plain(card.get("post_url"), 300)

        def reject(reason: str, post_url: str = post_url) -> None:
            rejected.append({"post_url": post_url, "reason": reason})

        if i >= AGENT_CARDS_PER_CALL:
            reject("too_many")
            continue
        status = _x_status(post_url)
        if status is None:
            reject("bad_url")
            continue
        handle, post_id = status
        gist = _plain(card.get("gist"), 500)
        angle = _plain(card.get("angle"), 300)
        author = _plain(card.get("author"), 1000).lstrip("@").strip()[:64]
        if not (gist and angle and author):
            reject("missing_field")
            continue
        draft = _plain(card.get("draft_text"), 10_000)
        if draft and (reasons := social_replies.check_reply(draft, source_text=gist)):
            reject("; ".join(reasons))
            continue
        if post_id in seen:
            skipped += 1
            continue
        seen.add(post_id)
        if left <= 0:
            reject("daily_cap")
            continue
        row = _ReplyDoc(
            workspace=workspace_id,
            profile=profile_key,
            platform="x",
            target_post_id=post_id,
            target_url=f"https://x.com/{handle}/status/{post_id}",
            author=author,
            context=gist,
            draft_text=draft,
            intent_url=social_replies.intent_url(post_id, draft),
            why=angle,
            status="new",
            source_text=gist,
            origin="agent",
        )
        try:
            await row.insert()
        except DuplicateKeyError:
            skipped += 1  # the post already has a card; a post never gets two
            continue
        added += 1
        left -= 1
    # no-event: the Growth UI re-fetches its reply cards.
    return {"added": added, "skipped_duplicate": skipped, "rejected": rejected}


async def update_agent_watch_list(
    ctx: RequestContext,
    profile_id: str,
    add_handles: Any = (),
    remove_handles: Any = (),
    add_searches: Any = (),
    remove_searches: Any = (),
) -> dict[str, Any]:
    """Edit a brand's reply-card watch list for an agent (the public and in-process
    MCP tools). Removes apply first, then adds, appended in order after the kept
    entries. Handles are trimmed, lose a leading ``@``, are lowercased and compared
    ignoring case; searches are trimmed and compared exactly (the profile DTO's
    rules). A handle that is not an X handle, a search past
    ``MAX_REPLY_QUERY_CHARS`` or a non-string goes to ``invalid``; an add past
    ``MAX_REPLY_WATCH_HANDLES`` / ``MAX_REPLY_QUERIES`` goes to ``over_cap``.
    Neither is saved. Needs ``growth.write``; a foreign or unknown ``profile_id``
    is NotFound. Nothing posts."""
    workspace_id = await _require_action(ctx, "growth.write")
    if not profile_id:
        raise NotFound("social_profile")
    doc = await _require_profile_doc(workspace_id, profile_id)
    invalid: list[Any] = []
    over_cap: list[str] = []

    def handle(raw: Any) -> str | None:
        value = raw.strip().lstrip("@").lower() if isinstance(raw, str) else ""
        if X_HANDLE.match(value):
            return value
        invalid.append(raw)
        return None

    def search(raw: Any) -> str | None:
        value = raw.strip() if isinstance(raw, str) else None
        if value is None or len(value) > MAX_REPLY_QUERY_CHARS:
            invalid.append(raw)
            return None
        return value or None

    def edit(current: list[str], adds: Any, removes: Any, norm, key, cap: int) -> list[str]:
        drop = {key(v) for v in map(norm, removes or ()) if v}
        out = [v for v in current if key(v) not in drop]
        for value in map(norm, adds or ()):
            if not value or key(value) in {key(v) for v in out}:
                continue
            if len(out) >= cap:
                over_cap.append(value)
                continue
            out.append(value)
        return out

    handles = edit(
        list(doc.reply_watch_handles or ()),
        add_handles,
        remove_handles,
        handle,
        str.lower,
        MAX_REPLY_WATCH_HANDLES,
    )
    searches = edit(
        list(doc.reply_queries or ()),
        add_searches,
        remove_searches,
        search,
        str,
        MAX_REPLY_QUERIES,
    )
    if handles != doc.reply_watch_handles or searches != doc.reply_queries:
        # Only these two fields, so a concurrent profile edit is not overwritten.
        await doc.set({"reply_watch_handles": handles, "reply_queries": searches})
    # no-event: the Growth UI re-fetches the profile.
    return {"handles": handles, "searches": searches, "over_cap": over_cap, "invalid": invalid}


async def update_reply(
    ctx: RequestContext, reply_id: str, body: UpdateReplyRequest
) -> ReplyDraftResponse:
    """Edit a card's text (re-checked, intent link rebuilt; 422 with the reasons when it
    breaks the rules) and/or set its status. A malformed or foreign id is a 404."""
    from pocketpaw_ee.cloud.growth.social import replies as social_replies

    body = UpdateReplyRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    try:
        oid = PydanticObjectId(reply_id)
    except Exception as exc:  # noqa: BLE001
        raise NotFound("social_reply", reply_id) from exc
    doc = await _ReplyDoc.find_one({"_id": oid, "workspace": workspace_id})
    if doc is None:
        raise NotFound("social_reply", reply_id)
    if body.draft_text is not None:
        reasons = social_replies.check_reply(body.draft_text, doc.source_text or doc.context)
        if reasons:
            raise ValidationError(
                "social.reply_rejected",
                "That reply breaks the drafting rules: " + "; ".join(reasons),
                {"reasons": reasons},
            )
        doc.draft_text = body.draft_text
        doc.intent_url = social_replies.intent_url(doc.target_post_id, body.draft_text)
    if body.status is not None:
        doc.status = body.status
    await doc.save()
    # no-event: Growth › Social has no realtime subscriber; the reply list re-fetches.
    return _reply_to_response(_reply_to_domain(doc))


async def update_idea(
    ctx: RequestContext, idea_id: str, body: UpdateIdeaRequest
) -> SocialIdeaResponse:
    """Move an idea's review status, edit its copy, pick which media goes with the
    post (``media_choice``: poster or reel), and/or replace its poster with
    an edited one (from /studio/vector), sanitised like a generated poster."""
    from pocketpaw_ee.cloud.growth.social.ideas import MAX_EDITED_POSTER_CHARS, clean_svg

    body = UpdateIdeaRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    doc = await _fetch_idea_in_workspace(workspace_id, idea_id)
    if body.poster_svg is not None:
        poster = clean_svg(body.poster_svg, MAX_EDITED_POSTER_CHARS)
        if not poster:
            raise ValidationError("social.poster_invalid", "That poster is not a usable SVG")
        doc.poster_svg = poster
    fields = (
        "status",
        "hook",
        "on_screen_text",
        "caption",
        "script",
        "hashtags",
        "media_choice",
        "pillar",
        "hook_type",
    )
    for name in fields:
        value = getattr(body, name)
        if value is not None:
            setattr(doc, name, value)
    await doc.save()
    # no-event: Growth › Social has no realtime subscriber; Blitz re-fetches.
    return _idea_to_response(_idea_to_domain(doc))


async def get_idea(ctx: RequestContext, idea_id: str) -> SocialIdeaResponse:
    doc = await _fetch_idea_in_workspace(_require_workspace(ctx), idea_id)
    return _idea_to_response(_idea_to_domain(doc))


async def make_media(
    ctx: RequestContext, idea_id: str, body: MakeMediaRequest
) -> SocialIdeaResponse:
    """Have the ideas agent draw a poster (SVG) or a reel (HyperFrames HTML) for one idea."""
    from pocketpaw_ee.cloud.growth.researcher import ResearchUnavailable
    from pocketpaw_ee.cloud.growth.social import ideas as social_ideas

    body = MakeMediaRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    media_fn = social_ideas.resolve_media_fn()
    if media_fn is None:
        raise CloudError(
            503, "social.media_unavailable", "Poster and reel drafts are not configured here"
        )
    doc = await _fetch_idea_in_workspace(workspace_id, idea_id)
    profile_doc = await _profile_doc(workspace_id, doc.profile or None)
    if profile_doc is None:
        raise NotFound("social_profile")
    try:
        made = await media_fn(_profile_to_domain(profile_doc), _idea_to_domain(doc), body.kind)
    except ResearchUnavailable as exc:
        raise CloudError(502, "social.media_failed", f"Drawing the {body.kind} failed") from exc
    if not made:
        raise CloudError(502, "social.media_failed", f"The {body.kind} came back unusable")
    if body.kind == "poster":
        doc.poster_svg = made
    else:
        doc.reel_html = made
    await doc.save()
    # no-event: Growth › Social has no realtime subscriber; the card re-renders from the response.
    return _idea_to_response(_idea_to_domain(doc))


def list_meme_formats() -> MemeFormatListResponse:
    from pocketpaw_ee.cloud.growth.social.memes import MEME_FORMATS

    return MemeFormatListResponse(
        items=[MemeFormatResponse(id=i, name=n, layout=lay) for i, n, lay in MEME_FORMATS]
    )


async def create_character(
    ctx: RequestContext, body: CreateCharacterRequest, profile_id: str | None = None
) -> SocialProfileResponse:
    """Have the agent draw an original vector mascot and keep it on the profile."""
    import secrets

    from pocketpaw_ee.cloud.growth.researcher import ResearchUnavailable
    from pocketpaw_ee.cloud.growth.social import memes
    from pocketpaw_ee.cloud.growth.social.ideas import clean_svg

    body = CreateCharacterRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    draw = memes.resolve_character_fn()
    if draw is None:
        raise CloudError(503, "social.characters_unavailable", "Characters are not configured here")
    doc = await _require_profile_doc(workspace_id, profile_id)
    if len(doc.characters or []) >= memes.MAX_CHARACTERS:
        raise ConflictError(
            "social.character_limit", f"A social can keep {memes.MAX_CHARACTERS} characters"
        )
    try:
        svg = clean_svg(
            await draw(_profile_to_domain(doc), body.name.strip(), body.description.strip())
        )
    except ResearchUnavailable as exc:
        raise CloudError(502, "social.character_failed", "Drawing the character failed") from exc
    if not svg:
        raise CloudError(502, "social.character_failed", "The character came back unusable")
    character = {
        "id": secrets.token_hex(6),
        "name": body.name.strip() or "Character",
        "description": body.description.strip(),
        "svg": svg,
    }
    await _ProfileDoc.find_one({"_id": doc.id, "workspace": workspace_id}).update(
        {"$push": {"characters": character}, "$set": {"updatedAt": datetime.now(UTC)}}
    )
    # no-event: Growth › Social has no realtime subscriber; Create re-renders from the response.
    return await get_profile(ctx, str(doc.id))


async def delete_character(
    ctx: RequestContext, character_id: str, profile_id: str | None = None
) -> SocialProfileResponse:
    workspace_id = _require_workspace(ctx)
    doc = await _require_profile_doc(workspace_id, profile_id)
    await _ProfileDoc.find_one({"_id": doc.id, "workspace": workspace_id}).update(
        {"$pull": {"characters": {"id": character_id}}, "$set": {"updatedAt": datetime.now(UTC)}}
    )
    # no-event: Growth › Social has no realtime subscriber; Create re-renders from the response.
    return await get_profile(ctx, str(doc.id))


async def make_meme(
    ctx: RequestContext, body: MakeMemeRequest, profile_id: str | None = None
) -> SocialIdeaResponse:
    """Draw a meme (character + format layout as SVG) and file it as a new Blitz idea."""
    from pocketpaw_ee.cloud.growth.researcher import ResearchUnavailable
    from pocketpaw_ee.cloud.growth.social import memes
    from pocketpaw_ee.cloud.growth.social.ideas import clean_svg

    body = MakeMemeRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    make = memes.resolve_meme_fn()
    if make is None:
        raise CloudError(503, "social.memes_unavailable", "Memes are not configured here")
    if body.format and body.format not in memes.MEME_FORMAT_IDS:
        raise ValidationError("social.unknown_format", f"Unknown meme format {body.format!r}")
    doc = await _profile_doc(workspace_id, profile_id)
    if doc is None or doc.onboarding_completed_at is None:
        raise ConflictError(
            "social.onboarding_incomplete", "Finish the Social setup before making memes"
        )
    character = None
    if body.character_id:
        character = next(
            (c for c in doc.characters or [] if c.get("id") == body.character_id), None
        )
        if character is None:
            raise NotFound("social_character", body.character_id)
    try:
        made = await make(
            _profile_to_domain(doc),
            character,
            body.format,
            body.mention_business,
            body.prompt,
            body.platform,
        )
    except ResearchUnavailable as exc:
        raise CloudError(502, "social.meme_failed", "Making the meme failed") from exc
    meme_svg = clean_svg(made.svg) if made is not None else ""
    if not meme_svg:
        raise CloudError(502, "social.meme_failed", "The meme came back unusable")
    bp = await social_blueprint.approved_for(workspace_id, str(doc.id))
    pick = await _play_picker(workspace_id, str(doc.id), bp, datetime.now(UTC))
    idea = _IdeaDoc(
        workspace=workspace_id,
        profile=str(doc.id),
        format="meme",
        hook=made.hook,
        caption=made.caption,
        why=made.why,
        platform=body.platform,
        poster_svg=meme_svg,
        status="new",
        play_id=pick(body.platform),
    )
    await idea.insert()
    # no-event: Growth › Social has no realtime subscriber; Blitz re-fetches.
    return _idea_to_response(_idea_to_domain(idea))


# ---------------------------------------------------------------------------
# Pulse
# ---------------------------------------------------------------------------

PULSE_COOLDOWN_SECONDS = 600


async def _pulse_doc(workspace_id: str, profile: str) -> _PulseDoc | None:
    return await _PulseDoc.find_one({"workspace": workspace_id, "profile": profile})


async def _pulse_themes(workspace_id: str, profile: str) -> list[dict[str, Any]]:
    doc = await _pulse_doc(workspace_id, profile)
    return list(doc.themes) if doc else []


def _pulse_response(doc: _PulseDoc | None) -> SocialPulseResponse:
    if doc is None:
        return SocialPulseResponse(sources=[], themes=[], refreshed_at=None)
    return SocialPulseResponse(
        sources=[PulseSourceModel(**s) for s in doc.sources],
        themes=[PulseThemeResponse(**t) for t in doc.themes],
        refreshed_at=iso_utc(doc.refreshed_at),
    )


async def get_pulse(ctx: RequestContext, profile_id: str | None = None) -> SocialPulseResponse:
    workspace_id = _require_workspace(ctx)
    profile = await _require_profile_doc(workspace_id, profile_id)
    return _pulse_response(await _pulse_doc(workspace_id, str(profile.id)))


def _pulse_sources(body_sources: Any, doc: _PulseDoc | None) -> tuple[Any, ...] | None:
    from pocketpaw_ee.cloud.growth.social import pulse as social_pulse

    if body_sources is not None:
        cleaned = [social_pulse.clean_source(s.platform, s.kind, s.value) for s in body_sources]
        return tuple(s for s in cleaned if s is not None)
    if doc and doc.sources:
        return tuple(social_pulse.PulseSource(**s) for s in doc.sources)
    return None


async def _rebuild_pulse(
    doc: _PulseDoc, brief: Any, sources: tuple[Any, ...] | None, *, manual: bool
) -> _PulseDoc:
    """Run the Pulse for ``brief`` and replace ``doc``'s themes. Evidence not seen in the previous
    Pulse is marked ``new``. Raises CloudError (503 no provider, 502 failed or no themes)."""
    from pocketpaw_ee.cloud.growth.researcher import ResearchUnavailable
    from pocketpaw_ee.cloud.growth.social import pulse as social_pulse

    build = social_pulse.resolve_pulse_fn()
    if build is None:
        raise CloudError(503, "social.pulse_unavailable", "Market research is not configured here")
    try:
        result = await build(brief, sources or None)
    except social_pulse.PulseUnavailable as exc:
        raise CloudError(503, "social.pulse_unavailable", str(exc)) from exc
    except ResearchUnavailable as exc:
        raise CloudError(502, "social.pulse_failed", "Reading the market failed") from exc
    if not result.themes:
        raise CloudError(502, "social.pulse_failed", "No clear themes came back; try other sources")
    seen = {ev.get("url") for t in doc.themes for ev in t.get("evidence") or []}
    themes = []
    for theme in result.themes:
        evidence = [
            {**ev, "new": bool(seen) and ev.get("url") not in seen} for ev in theme["evidence"]
        ]
        themes.append({**theme, "evidence": evidence})
    now = datetime.now(UTC)
    doc.sources = [s.__dict__ for s in result.sources]
    doc.themes = themes
    doc.refreshed_at = now
    if manual:
        doc.manual_refreshed_at = now
    await doc.save()
    return doc


def _check_cooldown(doc: _PulseDoc | None, sources: tuple[Any, ...] | None, changed: bool) -> None:
    if doc is None or doc.refreshed_at is None or changed:
        return
    last = doc.refreshed_at if doc.refreshed_at.tzinfo else doc.refreshed_at.replace(tzinfo=UTC)
    if (datetime.now(UTC) - last).total_seconds() < PULSE_COOLDOWN_SECONDS:
        raise ConflictError(
            "social.pulse_cooldown", "The Pulse was just refreshed; try again in a few minutes"
        )


async def refresh_pulse(
    ctx: RequestContext, body: RefreshPulseRequest, profile_id: str | None = None
) -> SocialPulseResponse:
    """Read the market (Reddit / X) and replace this social's Pulse. In-request, ~1 min."""
    from pocketpaw_ee.cloud.growth.social import pulse as social_pulse

    body = RefreshPulseRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    if social_pulse.resolve_pulse_fn() is None:
        raise CloudError(503, "social.pulse_unavailable", "Market research is not configured here")
    profile_doc = await _profile_doc(workspace_id, profile_id)
    if profile_doc is None or profile_doc.onboarding_completed_at is None:
        raise ConflictError("social.onboarding_incomplete", "Finish the Social setup first")
    key = str(profile_doc.id)
    doc = await _pulse_doc(workspace_id, key)
    sources = _pulse_sources(body.sources, doc)
    changed = body.sources is not None and [s.__dict__ for s in sources or ()] != (
        doc.sources if doc else []
    )
    _check_cooldown(doc, sources, changed)
    doc = doc or _PulseDoc(workspace=workspace_id, profile=key)
    brief = social_pulse.social_brief(_profile_to_domain(profile_doc))
    doc = await _rebuild_pulse(doc, brief, sources, manual=True)
    # no-event: Growth › Social has no realtime subscriber; the Pulse page re-renders.
    return _pulse_response(doc)


# --- Hunt (ICP) market pulse: same Pulse, keyed "icp:<icp_id>", read for outreach ---


def _hunt_key(icp_id: str) -> str:
    return f"icp:{icp_id}"


def _icp_brief(workspace_id: str, icp: Any) -> Any:
    from pocketpaw_ee.cloud.growth.social import pulse as social_pulse

    return social_pulse.hunt_brief(
        workspace_id, icp.name, icp.criteria, icp.geography, icp.exclusions
    )


async def get_hunt_pulse(ctx: RequestContext, icp_id: str) -> SocialPulseResponse:
    from pocketpaw_ee.cloud.growth import service as growth_service

    workspace_id = _require_workspace(ctx)
    await growth_service.get_icp(ctx, icp_id)
    return _pulse_response(await _pulse_doc(workspace_id, _hunt_key(icp_id)))


async def refresh_hunt_pulse(
    ctx: RequestContext, icp_id: str, body: RefreshPulseRequest
) -> SocialPulseResponse:
    """Read what people matching this ICP say on Reddit / X: themes with why they matter for the
    hunt, outreach angles, and companies the posts name as having the need."""
    from pocketpaw_ee.cloud.growth import service as growth_service

    body = RefreshPulseRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    icp = await growth_service.get_icp(ctx, icp_id)
    key = _hunt_key(icp_id)
    doc = await _pulse_doc(workspace_id, key)
    sources = _pulse_sources(body.sources, doc)
    changed = body.sources is not None and [s.__dict__ for s in sources or ()] != (
        doc.sources if doc else []
    )
    _check_cooldown(doc, sources, changed)
    doc = doc or _PulseDoc(workspace=workspace_id, profile=key)
    doc = await _rebuild_pulse(doc, _icp_brief(workspace_id, icp), sources, manual=True)
    # no-event: growth has no realtime subscriber in v1; the Hunt page re-renders.
    return _pulse_response(doc)


async def add_pulse_companies(
    ctx: RequestContext, icp_id: str, body: AddPulseCompaniesRequest
) -> AddPulseCompaniesResponse:
    """File the companies a hunt theme names as prospects (company-level only, with the source
    post as evidence). Companies with no stated website are skipped and reported."""
    from pocketpaw_ee.cloud.growth import service as growth_service
    from pocketpaw_ee.cloud.growth.dto import CreateProspectRequest

    body = AddPulseCompaniesRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    icp = await growth_service.get_icp(ctx, icp_id)
    doc = await _pulse_doc(workspace_id, _hunt_key(icp_id))
    themes = doc.themes if doc else []
    if body.theme >= len(themes):
        raise NotFound("social_pulse_theme", str(body.theme))
    theme = themes[body.theme]
    added: list[str] = []
    skipped: list[str] = []
    for company in theme.get("companies") or []:
        if not company.get("domain"):
            skipped.append(company.get("name", ""))
            continue
        await growth_service.upsert_by_domain(
            workspace_id,
            CreateProspectRequest(
                company=company.get("name", ""),
                domain=company["domain"],
                source="discovery",
                project_id=icp.project_id,
                profile_id=icp.profile_id,  # the hunt's brand
                icp_id=icp.id,
                research_brief=(
                    f"From the {icp.name} market pulse, {theme.get('title', '')}: "
                    f"{company.get('reason', '')}"
                )[:2000],
                source_urls=[company["url"]] if company.get("url") else [],
            ),
        )
        added.append(company.get("name", ""))
    # no-event: upsert_by_domain owns the prospect writes; the Hunt page re-renders.
    return AddPulseCompaniesResponse(added=added, skipped=skipped)


# --- Daily refresh ---

PULSE_STALE_HOURS = 20
PULSE_ACTIVE_DAYS = 7


async def refresh_due_pulses(now: datetime | None = None) -> dict[str, int]:
    """Re-read every Pulse a person refreshed in the last week that is older than a day, with its
    saved sources. One failure never stops the sweep. Runs from the growth worker's cron."""
    from datetime import timedelta

    from pocketpaw_ee.cloud.growth import service as growth_service
    from pocketpaw_ee.cloud.growth.social import pulse as social_pulse

    now = now or datetime.now(UTC)
    if social_pulse.resolve_pulse_fn() is None:
        return {"due": 0, "refreshed": 0, "failed": 0, "skipped": 0}
    # global-read: the sweep runs for every workspace; each doc carries its own tenant.
    docs = await _PulseDoc.find(
        {
            "manual_refreshed_at": {"$gte": now - timedelta(days=PULSE_ACTIVE_DAYS)},
            "refreshed_at": {"$lte": now - timedelta(hours=PULSE_STALE_HOURS)},
        }
    ).to_list()
    refreshed = failed = skipped = 0
    for doc in docs:
        try:
            if doc.profile.startswith("icp:"):
                icp = await growth_service.get_icp_system(doc.workspace, doc.profile[4:])
                brief = _icp_brief(doc.workspace, icp)
            else:
                profile = await _require_profile_doc(doc.workspace, doc.profile)
                if profile.archived_at is not None:
                    skipped += 1
                    continue
                brief = social_pulse.social_brief(_profile_to_domain(profile))
            await _rebuild_pulse(doc, brief, _pulse_sources(None, doc), manual=False)
            refreshed += 1
        except Exception:  # noqa: BLE001
            failed += 1
            logger.warning("pulse sweep: %s failed", doc.profile, exc_info=True)
    logger.info(
        "pulse sweep: due=%d refreshed=%d failed=%d skipped=%d",
        len(docs),
        refreshed,
        failed,
        skipped,
    )
    return {"due": len(docs), "refreshed": refreshed, "failed": failed, "skipped": skipped}


async def use_pulse_suggestion(
    ctx: RequestContext, body: UsePulseSuggestionRequest, profile_id: str | None = None
) -> SocialIdeaResponse:
    """File one of a theme's post suggestions as an idea (to Blitz, or approved to Content)."""
    body = UsePulseSuggestionRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    profile = await _require_profile_doc(workspace_id, profile_id)
    doc = await _pulse_doc(workspace_id, str(profile.id))
    themes = doc.themes if doc else []
    if body.theme >= len(themes):
        raise NotFound("social_pulse_theme", str(body.theme))
    theme = themes[body.theme]
    suggestions = theme.get("suggestions") or []
    if body.suggestion >= len(suggestions):
        raise NotFound("social_pulse_suggestion", str(body.suggestion))
    s = suggestions[body.suggestion]
    reddit = s.get("platform") == "reddit"
    bp = await social_blueprint.approved_for(workspace_id, str(profile.id))
    pick = await _play_picker(workspace_id, str(profile.id), bp, datetime.now(UTC))
    idea = _IdeaDoc(
        workspace=workspace_id,
        profile=str(profile.id),
        format="reddit_post" if reddit else "x_post",
        hook=s.get("hook") or theme.get("title", ""),
        caption=s.get("caption") or "",
        why=f"From your market pulse, {theme.get('title', '')}: {theme.get('why', '')}"[:400],
        platform="reddit" if reddit else "x",
        subreddit=s.get("subreddit") or "",
        status=body.status,
        play_id=pick("reddit" if reddit else "x"),
    )
    await idea.insert()
    # no-event: Growth › Social has no realtime subscriber; Blitz / Content re-fetch.
    return _idea_to_response(_idea_to_domain(idea))


SOCIAL_CALENDAR_ID = "growth-social"
_PLATFORM_NAMES = {"x": "X", "reddit": "Reddit"}


def _calendar_ctx(ctx: RequestContext, workspace_id: str) -> Any:
    from pocketpaw_ee.calendar._context import RequestContext as CalendarContext

    return CalendarContext(workspace_id=workspace_id, user_id=ctx.user_id or "")


def _event_title(doc: _IdeaDoc) -> str:
    where = _PLATFORM_NAMES.get(doc.platform, "Social")
    if doc.platform == "reddit" and doc.subreddit:
        where = f"Reddit r/{doc.subreddit}"
    return f"{where} post: {doc.hook}"[:500]


def _event_description(doc: _IdeaDoc) -> str:
    parts = [doc.caption, *doc.script]
    if doc.hashtags:
        parts.append(" ".join(doc.hashtags))
    return "\n\n".join(p for p in parts if p)[:5000]


async def schedule_ideas(ctx: RequestContext, body: ScheduleIdeasRequest) -> SocialIdeaListResponse:
    """Give approved ideas a date and mark each with a /calendar event (created,
    or moved when the idea was already scheduled). Nothing is posted."""
    from datetime import timedelta

    from pocketpaw_ee.calendar import service as calendar_service
    from pocketpaw_ee.calendar.dto import CreateEventRequest, UpdateEventRequest

    body = ScheduleIdeasRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    docs = [await _fetch_idea_in_workspace(workspace_id, item.idea_id) for item in body.items]
    not_approved = [d for d in docs if d.status != "approved"]
    if not_approved:
        raise ConflictError("social.idea_not_approved", "Only approved ideas can be scheduled")

    cal_ctx = _calendar_ctx(ctx, workspace_id)
    length = timedelta(minutes=body.duration_minutes)
    for doc, item in zip(docs, body.items, strict=True):
        starts = (
            item.scheduled_at if item.scheduled_at.tzinfo else item.scheduled_at.replace(tzinfo=UTC)
        )
        moved = False
        if doc.calendar_event_id:
            try:
                await calendar_service.update_event(
                    cal_ctx,
                    doc.calendar_event_id,
                    UpdateEventRequest(
                        starts_at=starts, ends_at=starts + length, timezone=body.timezone
                    ),
                )
                moved = True
            except NotFound:
                moved = False
        if not moved:
            event = await calendar_service.create_event(
                cal_ctx,
                CreateEventRequest(
                    calendar_id=SOCIAL_CALENDAR_ID,
                    title=_event_title(doc),
                    description=_event_description(doc),
                    starts_at=starts,
                    ends_at=starts + length,
                    timezone=body.timezone,
                ),
            )
            doc.calendar_event_id = event.id
        doc.scheduled_at = starts
        await doc.save()
    # no-event: Growth › Social has no realtime subscriber; /calendar got its own event.
    return SocialIdeaListResponse(items=[_idea_to_response(_idea_to_domain(d)) for d in docs])


async def unschedule_idea(ctx: RequestContext, idea_id: str) -> SocialIdeaResponse:
    """Clear an idea's date and delete its /calendar event."""
    from pocketpaw_ee.calendar import service as calendar_service

    workspace_id = _require_workspace(ctx)
    doc = await _fetch_idea_in_workspace(workspace_id, idea_id)
    if doc.calendar_event_id:
        try:
            await calendar_service.delete_event(
                _calendar_ctx(ctx, workspace_id), doc.calendar_event_id
            )
        except NotFound:
            pass
    doc.scheduled_at = None
    doc.calendar_event_id = ""
    await doc.save()
    # no-event: Growth › Social has no realtime subscriber; /calendar dropped its event.
    return _idea_to_response(_idea_to_domain(doc))


async def rename_profile(
    ctx: RequestContext, profile_id: str | None, body: RenameProfileRequest
) -> SocialProfileResponse:
    """Set the brand's display name (``company_name``). 404 when there is no profile."""
    body = RenameProfileRequest.model_validate(body)
    doc = await _require_profile_doc(_require_workspace(ctx), profile_id)
    doc.company_name = body.name
    await doc.save()
    # no-event: Growth › Social has no realtime subscriber; the brand switcher re-fetches.
    return _profile_to_response(_profile_to_domain(doc))


# ponytail: a fixed window, since a post may be scheduled any time ahead; widen it
# (or page by date) if brands schedule further out than a year.
ARCHIVE_POSTS_LOOKAHEAD = timedelta(days=366)


def _err_code(exc: Exception) -> str:
    return exc.code if isinstance(exc, PostizError) else type(exc).__name__


async def _delete_queued_posts(workspace_id: str, profile: str) -> None:
    """Delete the brand's posts still queued in Postiz (state ``QUEUE``); published,
    errored and draft posts stay. One delete per Postiz group, since a delete removes
    the whole group. Every failure is logged by code and skipped."""
    postiz = resolve_postiz()
    org = await _postiz_org(workspace_id, profile) if postiz else None
    if postiz is None or org is None:
        return
    now = datetime.now(UTC)
    try:
        api_key = decrypt(org.api_key_enc)
        raw = await postiz.list_posts(
            api_key,
            (now - POSTS_LOOKBACK).isoformat(),
            (now + ARCHIVE_POSTS_LOOKAHEAD).isoformat(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("brand archive: postiz posts not listed (%s)", _err_code(exc))
        return
    groups: set[str] = set()
    for post in raw:
        post_id, group = str(post.get("id") or ""), str(post.get("group") or "")
        if not post_id or post.get("deletedAt") or post.get("state") != "QUEUE":
            continue
        if group and group in groups:
            continue
        try:
            await postiz.delete_post(api_key, post_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "brand archive: postiz post %s not deleted (%s)", post_id, _err_code(exc)
            )
            continue
        groups.add(group)


async def archive_profile(ctx: RequestContext, profile_id: str) -> SocialProfileResponse:
    """Archive a brand: stamp ``archived_at`` (the first stamp is kept), delete its
    posts still queued in Postiz, then unschedule every scheduled, unpublished idea of
    it through ``unschedule_idea``. A repeat re-runs both clean-ups, and one failure
    never stops the rest. Outreach is untouched."""
    workspace_id = _require_workspace(ctx)
    doc = await _require_profile_doc(workspace_id, profile_id)
    if doc.archived_at is None:
        doc.archived_at = datetime.now(UTC)
        await doc.save()
    await _delete_queued_posts(workspace_id, str(doc.id))
    scheduled = await _IdeaDoc.find(
        {
            "workspace": workspace_id,
            "profile": str(doc.id),
            "scheduled_at": {"$ne": None},
            "published_at": None,
        }
    ).to_list()
    for idea in scheduled:
        try:
            await unschedule_idea(ctx, str(idea.id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("brand archive: idea %s not unscheduled (%s)", idea.id, _err_code(exc))
    # no-event: Growth › Social has no realtime subscriber; the brand switcher re-fetches.
    return _profile_to_response(_profile_to_domain(doc))


# ---------------------------------------------------------------------------
# Accounts (Postiz)
# ---------------------------------------------------------------------------


TELEGRAM_CODE_TTL = timedelta(minutes=55)
_TELEGRAM_CONNECT = re.compile(r"^/connect(?:@\w+)?\s+(\S+)\s*$")


def _enabled_platforms() -> set[str]:
    from pocketpaw.config import get_settings

    raw = get_settings().postiz_platforms or ""
    chosen = {p.strip() for p in raw.split(",") if p.strip()}
    return chosen or {i for i, _ in SOCIAL_ACCOUNT_PLATFORMS}


def _account_platforms() -> list[SocialAccountPlatformResponse]:
    enabled = _enabled_platforms()
    return [
        SocialAccountPlatformResponse(id=i, label=label, available=i in enabled)
        for i, label in SOCIAL_ACCOUNT_PLATFORMS
    ]


def _account_response(raw: dict[str, Any]) -> SocialAccountResponse | None:
    account_id = str(raw.get("id") or "")
    if not account_id:
        return None
    username = raw.get("profile")
    picture = raw.get("picture")
    platform = str(raw.get("identifier") or "")
    return SocialAccountResponse(
        id=account_id,
        platform=platform,
        name=str(raw.get("name") or ""),
        username=username if isinstance(username, str) and username else None,
        picture=picture if isinstance(picture, str) and picture else None,
        disabled=bool(raw.get("disabled")),
        can_post=platform in POSTABLE_PLATFORMS,
        needs_channel=platform in CHANNEL_PLATFORMS,
    )


def _require_postiz() -> PostizClient:
    postiz = resolve_postiz()
    if postiz is None:
        raise CloudError(
            503,
            "social.accounts_unavailable",
            "Social account connections aren't set up on this deployment.",
        )
    return postiz


def _upstream(exc: PostizError) -> CloudError:
    logger.warning("social accounts: postiz failed (%s): %s", exc.code, exc.message)
    return CloudError(
        502, "social.accounts_upstream", "The social account service didn't respond. Try again."
    )


def _require_encryption() -> None:
    """Fail before Postiz makes an org whose key could not be stored."""
    encrypt("")


async def _postiz_org(workspace_id: str, profile: str) -> _PostizOrgDoc | None:
    return await _PostizOrgDoc.find_one({"workspace": workspace_id, "profile": profile})


async def _ensure_postiz_org(
    postiz: PostizClient, workspace_id: str, profile: _ProfileDoc
) -> _PostizOrgDoc:
    profile_key = str(profile.id)
    org = await _postiz_org(workspace_id, profile_key)
    if org is not None:
        return org
    _require_encryption()
    try:
        org_id, api_key = await postiz.create_org(
            f"{workspace_id}:{profile_key}", profile.company_name or "PocketPaw"
        )
    except PostizError as exc:
        raise _upstream(exc) from None
    doc = _PostizOrgDoc(
        workspace=workspace_id,
        profile=profile_key,
        postiz_org_id=org_id,
        api_key_enc=encrypt(api_key),
    )
    try:
        await doc.insert()
    except DuplicateKeyError:
        winner = await _postiz_org(workspace_id, profile_key)
        if winner is None:
            raise
        return winner
    # no-event: Growth › Social has no realtime subscriber; the Accounts page re-fetches.
    return doc


async def _integrations(postiz: PostizClient, org: _PostizOrgDoc) -> list[dict[str, Any]]:
    try:
        return await postiz.list_integrations(decrypt(org.api_key_enc))
    except PostizError as exc:
        raise _upstream(exc) from None


async def list_accounts(
    ctx: RequestContext, profile_id: str | None = None
) -> SocialAccountListResponse:
    workspace_id = _require_workspace(ctx)
    profile = await _require_profile_doc(workspace_id, profile_id)
    platforms = _account_platforms()
    postiz = resolve_postiz()
    if postiz is None:
        return SocialAccountListResponse(items=[], platforms=platforms, configured=False)
    org = await _postiz_org(workspace_id, str(profile.id))
    if org is None:
        return SocialAccountListResponse(items=[], platforms=platforms, configured=True)
    items = [a for a in map(_account_response, await _integrations(postiz, org)) if a]
    return SocialAccountListResponse(items=items, platforms=platforms, configured=True)


async def connect_account(
    ctx: RequestContext,
    profile_id: str | None,
    body: ConnectSocialAccountRequest,
    origin: str,
) -> ConnectSocialAccountResponse:
    body = ConnectSocialAccountRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    label = dict(SOCIAL_ACCOUNT_PLATFORMS).get(body.platform)
    if label is None:
        raise ValidationError(
            "social.platform_not_supported", f"Connecting {body.platform!r} isn't supported."
        )
    postiz = _require_postiz()
    if body.platform not in _enabled_platforms():
        raise ValidationError(
            "social.platform_unavailable", f"{label} isn't set up on this deployment yet."
        )
    bot_name = ""
    if body.platform == "telegram":
        _, bot_name = _telegram_bot()
    profile = await _require_profile_doc(workspace_id, profile_id)
    org = await _ensure_postiz_org(postiz, workspace_id, profile)
    redirect = f"{origin.rstrip('/')}{body.return_to or '/growth/social/accounts'}"
    try:
        if body.platform == "telegram":
            code = await postiz.connect_state(decrypt(org.api_key_enc), body.platform, redirect)
        else:
            url = await postiz.connect_url(decrypt(org.api_key_enc), body.platform, redirect)
    except PostizPlatformUnavailable:
        raise ValidationError(
            "social.platform_unavailable", f"{label} isn't set up on this deployment yet."
        ) from None
    except PostizError as exc:
        raise _upstream(exc) from None
    if body.platform != "telegram":
        return ConnectSocialAccountResponse(url=url)
    await org.set(
        {
            "telegram_code": code,
            "telegram_code_expires_at": datetime.now(UTC) + TELEGRAM_CODE_TTL,
            "telegram_chat_id": None,
        }
    )
    # no-event: Growth › Social has no realtime subscriber; the Accounts page polls the check.
    return ConnectSocialAccountResponse(
        url=None,
        telegram=TelegramConnectCode(
            code=code, bot_name=bot_name, expires_at=iso_utc(org.telegram_code_expires_at) or ""
        ),
    )


def _telegram_bot() -> tuple[str, str]:
    from pocketpaw.config import get_settings

    settings = get_settings()
    token = (settings.postiz_telegram_bot_token or "").strip()
    name = (settings.postiz_telegram_bot_name or "").strip().lstrip("@")
    if not (token and name):
        raise CloudError(
            503, "social.telegram_unavailable", "Telegram isn't set up on this deployment yet."
        )
    return token, name


async def _pending_telegram(workspace_id: str, profile: str, code: str) -> _PostizOrgDoc | None:
    return await _PostizOrgDoc.find_one(
        {
            "workspace": workspace_id,
            "profile": profile,
            "telegram_code": code,
            "telegram_code_expires_at": {"$gt": datetime.now(UTC)},
        }
    )


def _telegram_connects(updates: list[dict[str, Any]]) -> dict[str, str]:
    found: dict[str, str] = {}
    for update in updates:
        message = update.get("message") or update.get("channel_post")
        if not isinstance(message, dict):
            continue
        match = _TELEGRAM_CONNECT.match(str(message.get("text") or ""))
        chat = message.get("chat")
        if match and isinstance(chat, dict) and chat.get("id") is not None:
            found[match.group(1)] = str(chat["id"])
    return found


async def _sweep_telegram(token: str) -> None:
    fetch = resolve_telegram_updates()
    try:
        updates = await fetch(token)
    except PostizError as exc:
        raise _upstream(exc) from None
    now = datetime.now(UTC)
    collection = _PostizOrgDoc.get_pymongo_collection()
    for code, chat_id in _telegram_connects(updates).items():
        # global-read: telegram sweep records every pending code so confirming
        # updates can't drop another tenant's
        await collection.update_many(
            {"telegram_code": code, "telegram_code_expires_at": {"$gt": now}},
            {"$set": {"telegram_chat_id": chat_id}},
        )
    # no-event: Growth › Social has no realtime subscriber; the Accounts page polls the check.
    ids = [u["update_id"] for u in updates if isinstance(u.get("update_id"), int)]
    if not ids:
        return
    try:
        await fetch(token, offset=max(ids) + 1)
    except PostizError as exc:
        logger.warning("social accounts: telegram confirm failed (%s): %s", exc.code, exc.message)


async def check_telegram(
    ctx: RequestContext, profile_id: str | None, body: CheckTelegramRequest
) -> CheckTelegramResponse:
    body = CheckTelegramRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    profile = await _require_profile_doc(workspace_id, profile_id)
    profile_key = str(profile.id)
    org = await _pending_telegram(workspace_id, profile_key, body.code)
    if org is None:
        raise NotFound("telegram_code", body.code)
    token, _ = _telegram_bot()
    postiz = _require_postiz()
    if not org.telegram_chat_id:
        await _sweep_telegram(token)
        org = await _pending_telegram(workspace_id, profile_key, body.code)
        if org is None:
            raise NotFound("telegram_code", body.code)
    if not org.telegram_chat_id:
        return CheckTelegramResponse(status="pending", account=None)
    try:
        raw = await postiz.complete_connect("telegram", body.code, org.telegram_chat_id)
    except PostizError as exc:
        raise _upstream(exc) from None
    await org.set(
        {"telegram_code": None, "telegram_code_expires_at": None, "telegram_chat_id": None}
    )
    # no-event: Growth › Social has no realtime subscriber; the Accounts page re-fetches.
    account = _account_response(
        {**raw, "identifier": raw.get("identifier") or raw.get("providerIdentifier")}
    )
    return CheckTelegramResponse(status="connected", account=account)


async def disconnect_account(ctx: RequestContext, profile_id: str | None, account_id: str) -> None:
    workspace_id = _require_workspace(ctx)
    profile = await _require_profile_doc(workspace_id, profile_id)
    postiz = resolve_postiz()
    org = await _postiz_org(workspace_id, str(profile.id)) if postiz else None
    if postiz is None or org is None:
        raise NotFound("social_account", account_id)
    if not any(str(i.get("id")) == account_id for i in await _integrations(postiz, org)):
        raise NotFound("social_account", account_id)
    try:
        await postiz.delete_integration(decrypt(org.api_key_enc), account_id)
    except PostizError as exc:
        raise _upstream(exc) from None
    # no-event: Growth › Social has no realtime subscriber; the Accounts page re-fetches.


async def _owned_accounts(
    workspace_id: str, profile: _ProfileDoc, postiz: PostizClient, account_id: str
) -> tuple[_PostizOrgDoc, dict[str, dict[str, Any]]]:
    org = await _postiz_org(workspace_id, str(profile.id))
    if org is None:
        raise NotFound("social_account", account_id)
    return org, {str(i.get("id")): i for i in await _integrations(postiz, org)}


def _platform_label(platform: str) -> str:
    return dict(SOCIAL_ACCOUNT_PLATFORMS).get(platform, platform)


async def list_channels(
    ctx: RequestContext, profile_id: str | None, account_id: str
) -> SocialChannelListResponse:
    workspace_id = _require_workspace(ctx)
    postiz = _require_postiz()
    profile = await _require_profile_doc(workspace_id, profile_id)
    org, owned = await _owned_accounts(workspace_id, profile, postiz, account_id)
    integration = owned.get(account_id)
    if integration is None:
        raise NotFound("social_account", account_id)
    platform = str(integration.get("identifier") or "")
    if platform not in CHANNEL_PLATFORMS:
        raise ValidationError(
            "social.channels_unsupported", f"{_platform_label(platform)} has no channels to pick."
        )
    try:
        output = await postiz.trigger_tool(decrypt(org.api_key_enc), account_id, "channels")
    except PostizError as exc:
        raise _upstream(exc) from None
    items = [
        SocialChannelResponse(id=str(c["id"]), name=str(c.get("name") or c["id"]))
        for c in (output if isinstance(output, list) else [])
        if isinstance(c, dict) and c.get("id")
    ]
    return SocialChannelListResponse(items=items)


MEDIA_NOT_PUBLIC = "Media must be at a public http(s) address. Upload it here first."
POST_SETTINGS: dict[str, dict[str, Any]] = {"x": {"who_can_reply_post": "everyone"}}


def _media_not_public() -> ValidationError:
    return ValidationError("social.media_not_public", MEDIA_NOT_PUBLIC)


def _media_storage_unavailable() -> CloudError:
    return CloudError(
        503,
        "social.media_storage_unavailable",
        "Media posting needs a public bucket (S3_PUBLIC_BUCKET).",
    )


async def upload_media(
    ctx: RequestContext, profile_id: str | None, data: bytes
) -> SocialMediaResponse:
    from pocketpaw.uploads.factory import build_public_adapter

    workspace_id = _require_workspace(ctx)
    profile = await _require_profile_doc(workspace_id, profile_id)
    mime = sniff_media_mime(data[:512])
    if mime is None or mime not in MEDIA_EXTENSIONS:
        raise ValidationError(
            "social.media_unsupported_type",
            "Upload a PNG, JPEG, WebP or GIF image, or an MP4 video.",
        )
    cap = max_bytes_for_mime(mime)
    if len(data) > cap:
        raise ValidationError(
            "social.media_too_large",
            f"{kind_for_mime(mime).capitalize()}s are capped at {cap // (1024 * 1024)} MB.",
        )
    adapter = build_public_adapter()
    if adapter is None:
        raise _media_storage_unavailable()
    digest = hashlib.sha256(data).hexdigest()
    key = f"growth-social/{workspace_id}/{profile.id}/{digest}.{MEDIA_EXTENSIONS[mime]}"
    url = adapter.public_url(key)
    if not url or not is_public_media_url(url):
        raise _media_storage_unavailable()

    async def _body() -> AsyncIterator[bytes]:
        yield data

    await adapter.put(key, _body(), mime)
    return SocialMediaResponse(id=digest, path=url, kind=kind_for_mime(mime))


def _check_post_media(body: CreateSocialPostRequest) -> bool:
    """Refuse private or mixed media; True when the post carries a video."""
    for item in body.media:
        if not is_public_media_url(item.path):
            raise _media_not_public()
    kinds = [media_kind(m.path) for m in body.media]
    if "video" in kinds and len(kinds) > 1:
        raise ValidationError(
            "social.media_mixed", "Attach one video on its own, or up to 4 images."
        )
    return "video" in kinds


LINK_ROUTE = "/api/v1/go"
_LINE_SPACES = re.compile(r"[ \t]+")


def link_base_url() -> str:
    """``POCKETPAW_GROWTH_LINK_BASE_URL``, else the public base + the mounted route."""
    from pocketpaw.config import get_settings

    base = (get_settings().growth_link_base_url or "").strip().rstrip("/")
    return base or f"{public_base_url()}{LINK_ROUTE}"


async def create_tracked_link(
    workspace_id: str, profile: str, idea: str, target_url: str
) -> _LinkDoc:
    """The idea's tracked link for ``target_url``, reused when it already exists."""
    if not is_web_url(target_url):
        raise ValidationError("social.link_url_invalid", "Only http(s) links can be tracked.")
    found = await _LinkDoc.find_one(
        {"workspace": workspace_id, "idea": idea, "target_url": target_url}
    )
    if found is not None:
        return found
    for _ in range(5):
        try:
            # no-event: Growth › Social has no realtime subscriber; links are read with ideas.
            return await _LinkDoc(
                code=new_code(),
                workspace=workspace_id,
                profile=profile,
                idea=idea,
                target_url=target_url,
            ).insert()
        except DuplicateKeyError:
            continue
    raise ConflictError("social.link_code_taken", "Could not mint a short link, try again.")


async def record_click(
    code: str, user_agent: str | None, now: datetime | None = None
) -> str | None:
    """The stored target for ``code`` (None when unknown). Counts the click unless a
    preview bot made it. Nothing about the requester is stored."""
    if not valid_code(code):
        return None
    # global-read: the public short code is the only key a click carries; it names one link.
    doc = await _LinkDoc.find_one({"code": code})
    if doc is None:
        return None
    if not is_preview_bot(user_agent):
        day = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%d")
        # no-event: a click counter; nothing subscribes.
        await _LinkDoc.find_one({"_id": doc.id}).update(
            {"$inc": {"clicks": 1, f"clicks_by_day.{day}": 1}}
        )
    return doc.target_url


async def link_clicks(workspace_id: str, idea_ids: list[str]) -> dict[str, int]:
    """Total tracked-link clicks per idea, within ``workspace_id`` only."""
    totals: dict[str, int] = {}
    for link in await _LinkDoc.find(
        {"workspace": workspace_id, "idea": {"$in": idea_ids}}
    ).to_list():
        totals[link.idea] = totals.get(link.idea, 0) + link.clicks
    return totals


async def _track_first_link(
    workspace_id: str, profile: str, idea: str, content: str, parts: list[str]
) -> tuple[str, list[str]]:
    """Swap the post's first URL for a tracked link posted as a reply part."""
    urls = extract_urls(content)
    if not urls:
        return content, parts
    link = await create_tracked_link(workspace_id, profile, idea, urls[0])
    tracked = f"{link_base_url()}/{link.code}"
    lines = content.replace(urls[0], "", 1).split("\n")
    text = "\n".join(_LINE_SPACES.sub(" ", line).strip() for line in lines).strip()
    if not text:
        # The post was only the link: keep it in the body, tracked.
        return tracked, parts
    return text, [*parts, f"Link: {tracked}"]


async def create_post(
    ctx: RequestContext, profile_id: str | None, body: CreateSocialPostRequest
) -> CreateSocialPostResponse:
    body = CreateSocialPostRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    has_video = _check_post_media(body)
    postiz = _require_postiz()
    profile = await _require_profile_doc(workspace_id, profile_id)
    idea: _IdeaDoc | None = None
    if body.idea_id is not None:
        idea = await _fetch_idea_in_workspace(workspace_id, body.idea_id)
        if idea.profile != str(profile.id):
            raise NotFound("social_idea", body.idea_id)
    org, owned = await _owned_accounts(workspace_id, profile, postiz, body.targets[0].account_id)
    platforms: dict[str, str] = {}
    for target in body.targets:
        if target.account_id not in owned:
            raise NotFound("social_account", target.account_id)
        platform = str(owned[target.account_id].get("identifier") or "")
        if platform not in POSTABLE_PLATFORMS:
            raise ValidationError(
                "social.post_platform_unsupported",
                f"Posting to {_platform_label(platform)} isn't supported yet.",
            )
        if platform in CHANNEL_PLATFORMS and not target.channel:
            raise ValidationError(
                "social.channel_required",
                f"Pick a channel to post to in {_platform_label(platform)}.",
            )
        platforms[target.account_id] = platform
    content, parts = body.content, list(body.parts)
    if idea is not None:
        content, parts = await _track_first_link(
            workspace_id, str(profile.id), str(idea.id), content, parts
        )
    media = [{"id": m.id, "path": m.path} for m in body.media]
    thread = [{"content": part, "image": []} for part in parts]
    skipped = {a for a, p in platforms.items() if has_video and p not in VIDEO_PLATFORMS}
    posts = []
    for target in body.targets:
        platform = platforms[target.account_id]
        settings: dict[str, Any] = {"__type": platform, **POST_SETTINGS.get(platform, {})}
        if target.channel:
            settings["channel"] = target.channel
        first = {"content": content, "image": [] if target.account_id in skipped else media}
        posts.append(
            {
                "integration": {"id": target.account_id},
                "value": [first, *thread],
                "settings": settings,
            }
        )
    when = body.scheduled_at or datetime.now(UTC)
    payload = {
        "type": "now" if body.scheduled_at is None else "schedule",
        "date": when.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "shortLink": False,
        "tags": [],
        "posts": posts,
    }
    try:
        created = await postiz.create_posts(decrypt(org.api_key_enc), payload)
    except PostizError as exc:
        raise _upstream(exc) from None
    # no-event: Growth › Social has no realtime subscriber; the composer polls the posts list.
    post_ids = {str(c.get("integration")): str(c["postId"]) for c in created if c.get("postId")}
    items = [
        SocialPostCreated(
            account_id=a, platform=platforms[a], post_id=post_ids[a], media_skipped=a in skipped
        )
        for a in platforms
        if a in post_ids
    ]
    if not items:
        raise _upstream(PostizError("postiz.bad_response", "Postiz created no post."))
    if idea is not None:
        # no-event: Growth › Social has no realtime subscriber; Blitz re-fetches.
        await _IdeaDoc.find_one({"_id": idea.id, "workspace": workspace_id}).update(
            {"$addToSet": {"post_ids": {"$each": [i.post_id for i in items]}}}
        )
    return CreateSocialPostResponse(items=items)


POST_STATES = {"QUEUE": "queued", "PUBLISHED": "published", "ERROR": "error", "DRAFT": "draft"}
POSTS_LOOKBACK = timedelta(days=7)
POSTS_LOOKAHEAD = timedelta(days=1)


def _post_response(raw: dict[str, Any]) -> SocialPostResponse | None:
    post_id = str(raw.get("id") or "")
    if not post_id or raw.get("deletedAt"):
        return None
    integration = raw.get("integration") if isinstance(raw.get("integration"), dict) else {}
    raw_state = str(raw.get("state") or "")
    state = POST_STATES.get(raw_state, raw_state.lower())
    url, error, published = raw.get("releaseURL"), raw.get("error"), raw.get("publishDate")
    return SocialPostResponse(
        id=post_id,
        account_id=str(integration.get("id") or ""),
        platform=str(integration.get("providerIdentifier") or ""),
        account_name=str(integration.get("name") or ""),
        content=str(raw.get("content") or ""),
        state=state,
        url=url if isinstance(url, str) and url else None,
        error=error if isinstance(error, str) and error else None,
        published_at=published if state == "published" and isinstance(published, str) else None,
    )


async def list_posts(
    ctx: RequestContext, profile_id: str | None = None, ids: str | None = None
) -> SocialPostListResponse:
    workspace_id = _require_workspace(ctx)
    postiz = _require_postiz()
    profile = await _require_profile_doc(workspace_id, profile_id)
    org = await _postiz_org(workspace_id, str(profile.id))
    if org is None:
        return SocialPostListResponse(items=[])
    now = datetime.now(UTC)
    try:
        raw = await postiz.list_posts(
            decrypt(org.api_key_enc),
            (now - POSTS_LOOKBACK).isoformat(),
            (now + POSTS_LOOKAHEAD).isoformat(),
        )
    except PostizError as exc:
        raise _upstream(exc) from None
    wanted = {i.strip() for i in (ids or "").split(",") if i.strip()} or None
    raw = sorted(raw, key=lambda p: str(p.get("publishDate") or ""), reverse=True)
    items = [p for p in map(_post_response, raw) if p and (wanted is None or p.id in wanted)]
    return SocialPostListResponse(items=items)


# ---------------------------------------------------------------------------
# Post metrics (published record + X metric snapshots)
# ---------------------------------------------------------------------------

PUBLISHED_LOOKBACK = timedelta(days=30)
METRIC_LATE_DAYS = 3
# ponytail: one global cap per run, first come first served; per-org budgets if one
# brand's backlog ever starves the others.
POSTIZ_STATS_MAX_CALLS = 50
# X snapshot rows; rows written before ``platform`` existed have no key and are X.
_X_ROWS: dict[str, Any] = {"platform": {"$in": ["x", None]}}
_X_STATUS_URL = re.compile(r"^https?://(?:[\w-]+\.)?(?:x|twitter)\.com/(?:[^/?#]+/)*status/(\d+)")


def x_status_id(url: Any) -> str:
    """The numeric post id in an x.com / twitter.com ``.../status/<id>`` URL, else ''."""
    m = _X_STATUS_URL.match(url) if isinstance(url, str) else None
    return m.group(1) if m else ""


def _parse_iso(value: Any, default: datetime) -> datetime:
    try:
        return _aware(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except ValueError:
        return default


def due_bucket(published_at: datetime, now: datetime) -> int | None:
    """The one age bucket a snapshot taken ``now`` belongs to: the largest bucket the post
    has reached. Smaller missed buckets are never back-filled (their numbers would be
    today's, not that age's), so each bucket's snapshot is taken in its own window."""
    age = now - _aware(published_at)
    reached = [b for b in METRIC_AGE_BUCKETS if age >= timedelta(days=b)]
    return reached[-1] if reached else None


_ProfilePosts = dict[tuple[str, str], tuple[str, dict[str, dict[str, Any]]] | None]


async def _profile_posts(
    postiz: PostizClient, workspace_id: str, profile: str, now: datetime, cache: _ProfilePosts
) -> tuple[str, dict[str, dict[str, Any]]] | None:
    """``(api_key, {post_id: post})`` for one profile's Postiz org, read once per sweep
    and shared by its steps; None when the profile has no org. The window reaches back
    far enough for both the published lookup and the last metrics bucket."""
    key = (workspace_id, profile)
    if key not in cache:
        org = await _postiz_org(workspace_id, profile)
        if org is None:
            cache[key] = None
        else:
            api_key = decrypt(org.api_key_enc)
            back = max(
                PUBLISHED_LOOKBACK, timedelta(days=METRIC_AGE_BUCKETS[-1] + METRIC_LATE_DAYS)
            )
            raw = await postiz.list_posts(
                api_key, (now - back).isoformat(), (now + POSTS_LOOKAHEAD).isoformat()
            )
            cache[key] = (api_key, {str(p.get("id")): p for p in raw if p.get("id")})
    return cache[key]


async def _fill_published(
    postiz: PostizClient,
    workspace_id: str,
    profile: str,
    docs: list[_IdeaDoc],
    now: datetime,
    cache: _ProfilePosts,
) -> int:
    """Record the live X post of each idea Postiz reports as published. Returns how many."""
    read = await _profile_posts(postiz, workspace_id, profile, now, cache)
    if read is None:
        return 0
    _, posts = read
    filled = 0
    for doc in docs:
        for pid in doc.post_ids:
            post = posts.get(pid) or {}
            x_id = x_status_id(post.get("releaseURL"))
            if post.get("state") != "PUBLISHED" or not x_id:
                continue
            # no-event: Growth › Social has no realtime subscriber; Blitz re-fetches.
            await _IdeaDoc.find_one({"_id": doc.id, "workspace": workspace_id}).update(
                {
                    "$set": {
                        "published_url": post["releaseURL"],
                        "published_at": _parse_iso(post.get("publishDate"), now),
                        "x_post_id": x_id,
                    }
                }
            )
            filled += 1
            break
    return filled


async def _snapshot_workspace(
    metrics_fn: Any, workspace_id: str, docs: list[_IdeaDoc], now: datetime
) -> tuple[int, int]:
    """Store each idea's due bucket that is not stored yet. Returns (due, stored)."""
    ids = [str(d.id) for d in docs]
    stored = {
        (m.idea, m.age_bucket)
        for m in await _MetricDoc.find(
            {"workspace": workspace_id, "idea": {"$in": ids}, **_X_ROWS}
        ).to_list()
    }
    due: list[tuple[_IdeaDoc, int]] = []
    for doc in docs:
        bucket = due_bucket(doc.published_at, now) if doc.published_at else None
        if bucket is not None and (str(doc.id), bucket) not in stored:
            due.append((doc, bucket))
    if not due:
        return 0, 0
    read = await metrics_fn(workspace_id, sorted({d.x_post_id for d, _ in due}))
    saved = 0
    for doc, bucket in due:
        counts = read.get(doc.x_post_id)
        if not counts:
            continue  # unread (cap, error, deleted post): never store zeros for it
        try:
            await _MetricDoc(
                workspace=workspace_id,
                profile=doc.profile,
                idea=str(doc.id),
                x_post_id=doc.x_post_id,
                age_bucket=bucket,
                captured_at=now,
                **{k: int(counts.get(k, 0)) for k in METRIC_FIELDS},
            ).insert()
            saved += 1
        except DuplicateKeyError:
            pass  # another run stored this bucket first; snapshots are never overwritten
    # no-event: an append-only metrics log; nothing listens, the Today strip re-fetches.
    return len(due), saved


async def _postiz_due(
    postiz: PostizClient,
    workspace_id: str,
    profile: str,
    docs: list[_IdeaDoc],
    now: datetime,
    cache: _ProfilePosts,
) -> list[tuple[str, _IdeaDoc, str, str, datetime, int]]:
    """``(api_key, idea, post_id, provider, published_at, bucket)`` for each published
    post of these ideas on a platform Postiz has stats for (not X) whose due bucket is
    not stored yet, from one shared posts-list read."""
    from pocketpaw_ee.cloud.growth.social.metrics import POSTIZ_STATS_PLATFORMS

    read = await _profile_posts(postiz, workspace_id, profile, now, cache)
    if read is None:
        return []
    api_key, posts = read
    stored = {
        (m.idea, m.postiz_post_id, m.age_bucket)
        for m in await _MetricDoc.find(
            {
                "workspace": workspace_id,
                "idea": {"$in": [str(d.id) for d in docs]},
                "platform": {"$nin": ["x", None]},
            }
        ).to_list()
    }
    due = []
    for doc in docs:
        for pid in doc.post_ids:
            post = posts.get(pid) or {}
            integration = post.get("integration")
            platform = (
                str(integration.get("providerIdentifier") or "")
                if isinstance(integration, dict)
                else ""
            )
            if post.get("state") != "PUBLISHED" or platform not in POSTIZ_STATS_PLATFORMS:
                continue
            published = _parse_iso(post.get("publishDate"), now)
            bucket = due_bucket(published, now)
            if bucket is not None and (str(doc.id), pid, bucket) not in stored:
                due.append((api_key, doc, pid, platform, published, bucket))
    return due


async def _run_postiz_metrics(
    postiz: PostizClient, now: datetime, counts: dict[str, int], cache: _ProfilePosts
) -> None:
    """The non-X step: snapshot the published non-X posts of every idea with Postiz
    ``post_ids`` created recently enough for a post to still have a bucket due. Every
    profile's due posts are pooled and shuffled, then read until ``POSTIZ_STATS_MAX_CALLS``
    calls are spent (failed calls count). A label Postiz did not send, or sent with a
    non-numeric total, is stored as None, never 0; a post with no known label gets no
    row."""
    from pocketpaw_ee.cloud.growth.social.metrics import postiz_counts

    window = PUBLISHED_LOOKBACK + timedelta(days=METRIC_AGE_BUCKETS[-1] + METRIC_LATE_DAYS)
    # global-read: the sweep runs for every workspace; each doc carries its own tenant.
    ideas = await _IdeaDoc.find(
        {"post_ids.0": {"$exists": True}, "createdAt": {"$gte": now - window}}
    ).to_list()
    groups: dict[tuple[str, str], list[_IdeaDoc]] = {}
    for doc in ideas:
        groups.setdefault((doc.workspace, doc.profile), []).append(doc)
    due: list[tuple[str, _IdeaDoc, str, str, datetime, int]] = []
    for (workspace_id, profile), docs in groups.items():
        try:
            due += await _postiz_due(postiz, workspace_id, profile, docs, now, cache)
        except Exception:  # noqa: BLE001
            counts["failed"] += 1
            logger.warning("post metrics: postiz stats %s failed", workspace_id, exc_info=True)
    counts["postiz_due"] += len(due)
    # ponytail: a random order so posts that keep answering empty cannot hold the cap
    # forever; it still re-asks them daily. Remember the last empty answer if they pile up.
    random.shuffle(due)
    for api_key, doc, pid, platform, published, bucket in due[:POSTIZ_STATS_MAX_CALLS]:
        try:
            got = postiz_counts(await postiz.post_analytics(api_key, pid, bucket))
        except PostizError as exc:
            logger.warning("post metrics: stats for a %s post failed (%s)", platform, exc.code)
            continue
        if not got:
            continue  # no stats (unsupported, not ready, lost): never store zeros
        try:
            await _MetricDoc(
                workspace=doc.workspace,
                profile=doc.profile,
                idea=str(doc.id),
                platform=platform,
                postiz_post_id=pid,
                published_at=published,
                age_bucket=bucket,
                captured_at=now,
                **{k: got.get(k) for k in METRIC_FIELDS},
            ).insert()
            counts["postiz_stored"] += 1
        except DuplicateKeyError:
            pass  # another run stored this bucket first; snapshots are never overwritten
    # no-event: an append-only metrics log; nothing listens, the Today strip re-fetches.


async def run_post_metrics(now: datetime | None = None) -> dict[str, int]:
    """Record what got published and snapshot its metrics, for every workspace.

    Step A: X ideas with Postiz ``post_ids`` and no ``x_post_id`` (created in the last
    ``PUBLISHED_LOOKBACK``) get ``published_url`` / ``published_at`` / ``x_post_id`` from
    the published Postiz post, when Postiz is configured. Step B: X ideas published within
    the last 28 + ``METRIC_LATE_DAYS`` days get one snapshot of their ``due_bucket`` when
    that bucket is not stored yet, read in one batched call per workspace. Step C (needs
    Postiz, not the X fn): every published post of a recent idea on a platform Postiz
    has stats for (not X) gets its due bucket from ``post_analytics``, at most
    ``POSTIZ_STATS_MAX_CALLS`` calls a run. A failing profile or workspace never stops
    the rest. Read-only towards X. Runs from the growth worker's 07:00 UTC cron."""
    from pocketpaw_ee.cloud.growth.social import metrics as social_metrics

    now = now or datetime.now(UTC)
    counts = {
        "filled": 0,
        "workspaces": 0,
        "due": 0,
        "stored": 0,
        "failed": 0,
        "postiz_due": 0,
        "postiz_stored": 0,
    }
    postiz = resolve_postiz()
    cache: _ProfilePosts = {}
    if postiz is not None:
        try:
            await _run_postiz_metrics(postiz, now, counts, cache)
        except Exception:  # noqa: BLE001
            counts["failed"] += 1
            logger.warning("post metrics: postiz stats step failed", exc_info=True)
    metrics_fn = social_metrics.resolve_metrics_fn()
    if metrics_fn is None:
        return counts

    if postiz is not None:
        # global-read: the sweep runs for every workspace; each doc carries its own tenant.
        pending = await _IdeaDoc.find(
            {
                "platform": "x",
                "post_ids.0": {"$exists": True},
                "x_post_id": {"$in": ["", None]},
                "createdAt": {"$gte": now - PUBLISHED_LOOKBACK},
            }
        ).to_list()
        groups: dict[tuple[str, str], list[_IdeaDoc]] = {}
        for doc in pending:
            groups.setdefault((doc.workspace, doc.profile), []).append(doc)
        for (workspace_id, profile), docs in groups.items():
            try:
                counts["filled"] += await _fill_published(
                    postiz, workspace_id, profile, docs, now, cache
                )
            except Exception:  # noqa: BLE001
                counts["failed"] += 1
                logger.warning("post metrics: lookup %s failed", workspace_id, exc_info=True)

    # global-read: the sweep runs for every workspace; each doc carries its own tenant.
    published = await _IdeaDoc.find(
        {
            "platform": "x",
            "x_post_id": {"$gt": ""},
            "published_at": {
                "$gte": now - timedelta(days=METRIC_AGE_BUCKETS[-1] + METRIC_LATE_DAYS)
            },
        }
    ).to_list()
    by_workspace: dict[str, list[_IdeaDoc]] = {}
    for doc in published:
        by_workspace.setdefault(doc.workspace, []).append(doc)
    counts["workspaces"] = len(by_workspace)
    for workspace_id, docs in by_workspace.items():
        try:
            due, saved = await _snapshot_workspace(metrics_fn, workspace_id, docs, now)
            counts["due"] += due
            counts["stored"] += saved
        except Exception:  # noqa: BLE001
            counts["failed"] += 1
            logger.warning("post metrics: workspace=%s failed", workspace_id, exc_info=True)
    logger.info(
        "post metrics: filled=%d workspaces=%d due=%d stored=%d failed=%d "
        "postiz_due=%d postiz_stored=%d",
        counts["filled"],
        counts["workspaces"],
        counts["due"],
        counts["stored"],
        counts["failed"],
        counts["postiz_due"],
        counts["postiz_stored"],
    )
    return counts


async def latest_metrics(workspace_id: str, idea_ids: list[str]) -> dict[str, PostMetrics]:
    """The most recently captured snapshot of each idea, within ``workspace_id`` only."""
    latest: dict[str, _MetricDoc] = {}
    rows = await _MetricDoc.find(
        {"workspace": workspace_id, "idea": {"$in": idea_ids}, **_X_ROWS}
    ).to_list()
    for m in rows:
        if m.idea not in latest or _aware(m.captured_at) > _aware(latest[m.idea].captured_at):
            latest[m.idea] = m
    return {
        idea: PostMetrics(
            workspace_id=m.workspace,
            idea_id=m.idea,
            x_post_id=m.x_post_id,
            age_bucket=m.age_bucket,
            captured_at=m.captured_at,
            **{k: getattr(m, k) for k in METRIC_FIELDS},
        )
        for idea, m in latest.items()
    }


class _LiveIdeaRow(BaseModel):
    """Projection: the idea fields ``live_posts`` reads, never the text or media."""

    id: PydanticObjectId = Field(alias="_id")
    platform: str = ""
    published_at: datetime | None = None
    format: str = ""
    play_id: str | None = None


class _LiveMetricRow(BaseModel):
    workspace: str
    idea: str
    platform: str = "x"
    x_post_id: str = ""
    postiz_post_id: str | None = None
    published_at: datetime | None = None
    age_bucket: int
    captured_at: datetime
    impressions: int | None = 0
    likes: int | None = 0
    replies: int | None = 0
    reposts: int | None = 0
    quotes: int | None = 0
    bookmarks: int | None = 0


class _LiveLinkRow(BaseModel):
    idea: str
    clicks_by_day: dict[str, int] = Field(default_factory=dict)


async def live_posts(workspace_id: str, profile_id: str) -> list[LivePost]:
    """Every published idea of one brand (an idea with no platform counts as ``x``)
    with its X snapshots and its tracked links' clicks per UTC day, plus one entry per
    Postiz-measured post (its idea, its provider's channel via ``postiz_channel``,
    its own publish time and snapshots, its idea's format and play_id, no clicks),
    within ``workspace_id`` only. So
    an X idea cross-posted to a LinkedIn Page counts once on X and once on LinkedIn.
    A pure read; ``live`` does the math."""
    from pocketpaw_ee.cloud.growth.social.metrics import postiz_channel

    # ponytail: reads the brand's whole published history; add a window if it grows large.
    ideas = (
        await _IdeaDoc.find(
            {"workspace": workspace_id, "profile": profile_id, "published_at": {"$ne": None}}
        )
        .project(_LiveIdeaRow)
        .to_list()
    )
    ids = [str(d.id) for d in ideas]

    def _snapshot(m: _LiveMetricRow) -> PostMetrics:
        return PostMetrics(
            workspace_id=m.workspace,
            idea_id=m.idea,
            x_post_id=m.x_post_id,
            age_bucket=m.age_bucket,
            captured_at=_aware(m.captured_at),
            **{k: getattr(m, k) for k in METRIC_FIELDS},
        )

    snaps: dict[str, list[PostMetrics]] = {}
    for m in (
        await _MetricDoc.find({"workspace": workspace_id, "idea": {"$in": ids}, **_X_ROWS})
        .project(_LiveMetricRow)
        .to_list()
    ):
        snaps.setdefault(m.idea, []).append(_snapshot(m))
    postiz: dict[tuple[str, str], list[_LiveMetricRow]] = {}
    for m in (
        await _MetricDoc.find(
            {"workspace": workspace_id, "profile": profile_id, "platform": {"$nin": ["x", None]}}
        )
        .project(_LiveMetricRow)
        .to_list()
    ):
        postiz.setdefault((m.idea, m.postiz_post_id or ""), []).append(m)
    # A Postiz entry follows its idea's play_id and format, published on X or not.
    by_id = {str(d.id): d for d in ideas}
    missing = [i for i, _ in postiz if i not in by_id and PydanticObjectId.is_valid(i)]
    if missing:
        for d in (
            await _IdeaDoc.find(
                {
                    "workspace": workspace_id,
                    "profile": profile_id,
                    "_id": {"$in": [PydanticObjectId(i) for i in missing]},
                }
            )
            .project(_LiveIdeaRow)
            .to_list()
        ):
            by_id[str(d.id)] = d
    clicks: dict[str, list[dict[str, int]]] = {}
    for link in (
        await _LinkDoc.find({"workspace": workspace_id, "idea": {"$in": ids}})
        .project(_LiveLinkRow)
        .to_list()
    ):
        clicks.setdefault(link.idea, []).append(dict(link.clicks_by_day))
    return [
        LivePost(
            workspace_id=workspace_id,
            idea_id=str(d.id),
            platform=d.platform or "x",
            published_at=_aware(d.published_at),
            snapshots=tuple(snaps.get(str(d.id), ())),
            link_clicks=tuple(clicks.get(str(d.id), ())),
            format=d.format,
            play_id=d.play_id,
        )
        for d in ideas
        if d.published_at is not None  # excluded by the query; narrows the type
    ] + [
        LivePost(
            workspace_id=workspace_id,
            idea_id=idea,
            platform=postiz_channel(rows[0].platform),
            # Rows written by the Postiz step carry published_at; the fallback is
            # the bucket's start, at most a day late.
            published_at=_aware(
                rows[0].published_at or rows[0].captured_at - timedelta(days=rows[0].age_bucket)
            ),
            snapshots=tuple(_snapshot(m) for m in rows),
            format=by_id[idea].format if idea in by_id else "",
            play_id=by_id[idea].play_id if idea in by_id else None,
        )
        for (idea, _), rows in postiz.items()
    ]


async def latest_repo_stars(
    workspace_id: str, repos: tuple[str, ...]
) -> list[tuple[int, datetime]]:
    """``(stars, captured_at)`` of each repo's newest stored day, within
    ``workspace_id`` only; a repo with no rows (or not an ``owner/name``) is left out."""
    out = []
    for repo in repos:
        if not is_repo_slug(repo):
            continue
        doc = (
            await _RepoMetricDoc.find({"workspace": workspace_id, "repo": repo})
            .sort([("day", -1)])
            .first_or_none()
        )
        if doc is not None:
            out.append((doc.stars, _aware(doc.captured_at)))
    return out


# ---------------------------------------------------------------------------
# Setup checklist
# ---------------------------------------------------------------------------

SETUP_ACCOUNTS_TIMEOUT_S = 4.0


async def _has_accounts(ctx: RequestContext, profile_id: str) -> bool:
    """At least one enabled account, read through the Accounts list route's own lookup.
    Any failure or a read slower than ``SETUP_ACCOUNTS_TIMEOUT_S`` is "not yet": a status
    row is never fatal."""
    try:
        resp = await asyncio.wait_for(list_accounts(ctx, profile_id), SETUP_ACCOUNTS_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "setup status: reading accounts failed for profile=%s (%s)",
            profile_id,
            type(exc).__name__,
        )
        return False
    return any(not a.disabled for a in resp.items)


async def setup_status(ctx: RequestContext, profile_id: str | None = None) -> SetupStatusResponse:
    """The brand's "Set up" rows in ``SETUP_KEYS`` order. Done always wins over skipped."""
    from pocketpaw_ee.cloud.growth.social import blueprint as social_blueprint

    workspace_id, profile = await require_profile(ctx, profile_id)
    done = {
        "scan": profile.analyzed_at is not None,
        "blueprint": await social_blueprint.approved_for(workspace_id, profile.id) is not None,
        "accounts": await _has_accounts(ctx, profile.id),
        "repos": bool(profile.github_repos),
    }
    # The switch alone drafts nothing: the worker needs an approved plan to write
    # from and an account to post to.
    done["daily_drafts"] = profile.active and done["blueprint"] and done["accounts"]
    skipped = set(profile.setup_skipped)
    return SetupStatusResponse(
        rows=[
            SetupStatusRow(
                key=key, state="done" if done[key] else "skipped" if key in skipped else "todo"
            )
            for key in SETUP_KEYS
        ]
    )


async def skip_setup(
    ctx: RequestContext, body: SkipSetupRequest, profile_id: str | None = None
) -> SetupStatusResponse:
    """Skip (or with ``skipped: false`` un-skip) one checklist row; idempotent."""
    body = SkipSetupRequest.model_validate(body)
    workspace_id, profile = await require_profile(ctx, profile_id)
    op = "$addToSet" if body.skipped else "$pull"
    await _ProfileDoc.find_one(
        {"_id": PydanticObjectId(profile.id), "workspace": workspace_id}
    ).update({op: {"setup_skipped": body.key}})
    # no-event: Growth › Social has no realtime subscriber; the checklist re-fetches.
    return await setup_status(ctx, profile.id)


# ---------------------------------------------------------------------------
# By-hand tasks
# ---------------------------------------------------------------------------
# A brand holds at most MAX_TASKS_PER_PROFILE; ticking one adds or removes today's
# UTC date in ``done_on`` (newest MAX_TASK_DONE_DAYS kept). "now" is injectable.


def _task_today(now: datetime | None) -> date:
    return _aware(now or datetime.now(UTC)).astimezone(UTC).date()


def _task_to_domain(doc: _TaskDoc) -> SocialTask:
    return SocialTask(
        id=str(doc.id),
        workspace_id=doc.workspace,
        profile_id=doc.profile,
        title=doc.title,
        repeat=doc.repeat,
        link=doc.link,
        weekday=doc.weekday,
        done_on=tuple(doc.done_on),
        created_at=doc.createdAt,
    )


def _task_to_response(t: SocialTask, today: date) -> SocialTaskResponse:
    return SocialTaskResponse(
        id=t.id,
        profile_id=t.profile_id,
        title=t.title,
        link=t.link,
        repeat=t.repeat,  # type: ignore[arg-type]
        weekday=t.weekday,
        due_today=t.due_on(today),
        done_today=t.done_on_day(today),
    )


async def _fetch_task_in_workspace(workspace_id: str, task_id: str) -> _TaskDoc:
    try:
        oid = PydanticObjectId(task_id)
    except Exception as exc:  # noqa: BLE001
        raise NotFound("social_task", task_id) from exc
    doc = await _TaskDoc.find_one({"_id": oid, "workspace": workspace_id})
    if doc is None:
        raise NotFound("social_task", task_id)
    return doc


async def list_tasks(
    ctx: RequestContext, profile_id: str | None = None, now: datetime | None = None
) -> SocialTaskListResponse:
    """One brand's by-hand tasks, oldest first. A foreign profile is a 404."""
    workspace_id = _require_workspace(ctx)
    profile = await _require_profile_doc(workspace_id, profile_id)
    docs = (
        await _TaskDoc.find({"workspace": workspace_id, "profile": str(profile.id)})
        .sort([("createdAt", 1), ("_id", 1)])
        .limit(MAX_TASKS_PER_PROFILE)
        .to_list()
    )
    today = _task_today(now)
    items = [_task_to_response(_task_to_domain(d), today) for d in docs]
    return SocialTaskListResponse(items=items)


async def create_task(
    ctx: RequestContext, body: CreateSocialTaskRequest, now: datetime | None = None
) -> SocialTaskResponse:
    body = CreateSocialTaskRequest.model_validate(body)
    workspace_id = _require_workspace(ctx)
    profile = await _require_profile_doc(workspace_id, body.profile_id)
    profile_key = str(profile.id)
    # ponytail: count-then-insert can let two racing creates reach 21; harmless for a to-do list.
    count = await _TaskDoc.find({"workspace": workspace_id, "profile": profile_key}).count()
    if count >= MAX_TASKS_PER_PROFILE:
        raise ValidationError(
            "social.task_limit",
            f"A brand can have at most {MAX_TASKS_PER_PROFILE} by-hand tasks. "
            "Delete one to add another.",
        )
    doc = _TaskDoc(
        workspace=workspace_id,
        profile=profile_key,
        title=body.title,
        link=body.link,
        repeat=body.repeat,
        weekday=body.weekday,
    )
    await doc.insert()
    # no-event: Growth › Social has no realtime subscriber; Today re-fetches.
    return _task_to_response(_task_to_domain(doc), _task_today(now))


async def update_task(
    ctx: RequestContext, task_id: str, body: UpdateSocialTaskRequest, now: datetime | None = None
) -> SocialTaskResponse:
    """Edit a task. Switching to daily clears ``weekday`` (sending one with it is a
    422); weekly without one is a 422."""
    body = UpdateSocialTaskRequest.model_validate(body)
    doc = await _fetch_task_in_workspace(_require_workspace(ctx), task_id)
    sent = body.model_fields_set
    if body.title is not None:
        doc.title = body.title
    if "link" in sent:
        doc.link = body.link
    repeat = body.repeat or doc.repeat
    weekday = body.weekday if "weekday" in sent else doc.weekday
    if repeat == "daily":
        if "weekday" in sent and body.weekday is not None:
            raise ValidationError("social.task_weekday_daily", "A daily task takes no weekday.")
        weekday = None
    elif weekday is None:
        raise ValidationError(
            "social.task_weekday_required", "A weekly task needs a weekday (0 = Monday)."
        )
    doc.repeat, doc.weekday = repeat, weekday
    await doc.save()
    # no-event: Growth › Social has no realtime subscriber; Today re-fetches.
    return _task_to_response(_task_to_domain(doc), _task_today(now))


async def delete_task(ctx: RequestContext, task_id: str) -> None:
    doc = await _fetch_task_in_workspace(_require_workspace(ctx), task_id)
    await doc.delete()
    # no-event: Growth › Social has no realtime subscriber; Today re-fetches.


async def mark_task_done(
    ctx: RequestContext, task_id: str, body: MarkSocialTaskDoneRequest, now: datetime | None = None
) -> SocialTaskResponse:
    """Tick (``done: true``) or untick today's UTC date on a task. Idempotent."""
    body = MarkSocialTaskDoneRequest.model_validate(body)
    doc = await _fetch_task_in_workspace(_require_workspace(ctx), task_id)
    today = _task_today(now)
    days = set(doc.done_on)
    if body.done:
        days.add(today)
    else:
        days.discard(today)
    doc.done_on = sorted(days)[-MAX_TASK_DONE_DAYS:]
    await doc.save()
    # no-event: Growth › Social has no realtime subscriber; Today re-fetches.
    return _task_to_response(_task_to_domain(doc), today)


__all__ = [
    "close_experiment",
    "create_experiment",
    "get_review",
    "list_experiments",
    "list_learnings",
    "propose_learnings",
    "update_learning",
    "create_tracked_link",
    "link_base_url",
    "link_clicks",
    "record_click",
    "latest_metrics",
    "run_post_metrics",
    "check_telegram",
    "connect_account",
    "create_post",
    "upload_media",
    "list_channels",
    "list_posts",
    "disconnect_account",
    "list_accounts",
    "analyze_profile",
    "complete_onboarding",
    "create_profile",
    "create_character",
    "delete_character",
    "get_idea",
    "add_pulse_companies",
    "get_hunt_pulse",
    "get_pulse",
    "refresh_due_pulses",
    "refresh_hunt_pulse",
    "refresh_pulse",
    "use_pulse_suggestion",
    "list_meme_formats",
    "make_meme",
    "list_profiles",
    "make_media",
    "schedule_ideas",
    "unschedule_idea",
    "generate_ideas",
    "draft_daily",
    "draft_daily_for_profile",
    "run_daily_drafts",
    "run_repo_metrics",
    "repo_metrics",
    "metrics_summary",
    "get_profile",
    "list_ideas",
    "update_idea",
    "list_tasks",
    "create_task",
    "update_task",
    "delete_task",
    "mark_task_done",
    "upsert_profile",
    "setup_status",
    "skip_setup",
]
