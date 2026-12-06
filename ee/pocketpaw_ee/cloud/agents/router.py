"""Agents domain — FastAPI router.

Updated 2026-04-19 (feat/cluster-d-agent-scope-picker): added
``GET /agents/{id}/scope`` + ``PATCH /agents/{id}/scope`` for the
ScopePicker UI. PATCH re-validates and re-normalises the payload server
side — the frontend normaliseScope helper is treated as a UX nicety, not
a security boundary.

Updated 2026-05-07 (fix/rbac-guards-fabric-instinct-agent-knowledge): the
five knowledge mutation endpoints (POST text/url/urls/upload, DELETE) now
require ``require_agent_owner_or_admin`` — same guard as PATCH/DELETE agent
CRUD. Previously they had no RBAC guard beyond ``require_license``, so any
workspace member could inject content into any agent's knowledge base.

Updated 2026-07-30 (Paw Bar inbox D5): ``GET /agents/{id}/knowledge`` now returns
``visible_to_site_visitors`` beside ``items``. A concierge run reads its own
``agent:<id>`` KB scope, so knowledge attached to a site-bound agent is reachable
by anonymous site visitors; the flag lets the Knowledge tab badge that instead of
leaving it silent. Derived from the real widget→agent binding
(``agents_service.is_visible_to_site_visitors``), and failure-soft — a badge must
never break the list.

Updated 2026-06-28 (feat/aiam-agent-revoke, AW-4): added
``PATCH /agents/{id}/disable`` and ``PATCH /agents/{id}/enable`` for the agent
soft-disable / revoke-everywhere flow. Both carry the SAME owner/admin guard
(``require_agent_owner_or_admin``) + ``current_user_id`` as DELETE — symmetric
tenant-scope protection, so a cross-workspace / non-owner caller cannot revoke
or restore an agent it doesn't own.

Updated 2026-07-31 (AL-1, agent ledger spine): added
``GET /agents/{id}/ledger?window=30d`` — the agent's own track record: counts by
kind, the outcome ratio, attributed value, and the recent rows. It reads the
per-workspace ``agent_ledger`` store and NOTHING else. That single-source rule is
the whole point: the previous way to answer "what did this agent do for me" was
to assemble numbers from paw_bar_events, the run docs, and Instinct by hand,
which is exactly how a dashboard ends up disagreeing with the ledger it claims
to summarize.

Ops metrics (tokens, cost, latency, model mix) are deliberately NOT in this
response. They live in the run docs / usage tracker, are read federated where
they already are, and copying them into an analytics payload is the two-meters
bug we have paid for once already.

Carries the same visibility gate as the knowledge reads
(``agents_service.ensure_can_read``): a track record is at least as revealing as
the config that produced it, so another member cannot read a private agent's.

Updated 2026-07-15 (fix/agent-visibility-enforcement, ASG-7): the READ endpoints
now enforce agent visibility. ``GET /agents/{id}`` routes through
``agents_service.get_for_viewer`` (404 for another user's private agent);
``GET /agents`` passes ``viewer_user_id`` so the list hides others' private
agents; and the three knowledge READS (``/knowledge``, ``/knowledge/{id}``,
``/knowledge/search``) call ``agents_service.ensure_can_read`` before hitting kb.
Previously any licensed workspace member could read any agent's config / KB by
id. ``GET /agents/{id}/scope`` was already owner-gated and is unchanged.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from fastapi import File as FastAPIFile
from starlette.responses import Response

from pocketpaw_ee.cloud.agents import service as agents_service
from pocketpaw_ee.cloud.agents.dto import (
    CreateAgentRequest,
    DiscoverRequest,
    ScopeAssignmentRequest,
    ScopeAssignmentResponse,
    UpdateAgentRequest,
    agent_to_dict,
)
from pocketpaw_ee.cloud.license import require_license
from pocketpaw_ee.cloud.shared.deps import (
    current_user_id,
    current_workspace_id,
    require_action_any_workspace,
    require_agent_owner_or_admin,
)

router = APIRouter(prefix="/agents", tags=["Agents"], dependencies=[Depends(require_license)])

# ---------------------------------------------------------------------------
# Backends discovery
# ---------------------------------------------------------------------------


@router.get("/backends")
async def list_available_backends():
    """List available agent backends with their display names."""
    from pocketpaw.agents.registry import get_backend_info, list_backends

    results = []
    for name in list_backends():
        try:
            info = get_backend_info(name)
            results.append(
                {
                    "name": name,
                    "displayName": info.display_name if info else name,
                    "available": info is not None,
                }
            )
        except Exception:
            results.append({"name": name, "displayName": name, "available": False})
    return results


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


@router.post("", dependencies=[Depends(require_action_any_workspace("agent.create"))])
async def create_agent(
    body: CreateAgentRequest,
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
) -> dict:
    ctx = agents_service.legacy_ctx(user_id, workspace_id)
    return agent_to_dict(await agents_service.create(ctx, workspace_id, body))


@router.get("")
async def list_agents(
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
    query: str | None = Query(default=None, max_length=agents_service.QUERY_MAX_LEN),
) -> list[dict]:
    # Visibility gate: pass the caller as ``viewer_user_id`` so another user's
    # private agents are filtered out of the tenant list.
    items = await agents_service.list_agents(
        workspace_id, query=query, viewer_user_id=user_id, limit=agents_service.LIST_LIMIT
    )
    return [agent_to_dict(a) for a in items]


@router.get("/{agent_id}")
async def get_agent(
    agent_id: str,
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
) -> dict:
    # Visibility gate: a non-owner cannot read another user's private agent by
    # id — surfaces as 404 so the id never confirms the agent's existence.
    return agent_to_dict(await agents_service.get_for_viewer(agent_id, workspace_id, user_id))


@router.get("/uname/{slug}")
async def get_by_slug(
    slug: str,
    workspace_id: str = Depends(current_workspace_id),
) -> dict:
    return agent_to_dict(await agents_service.get_by_slug(workspace_id, slug))


@router.patch("/{agent_id}", dependencies=[Depends(require_agent_owner_or_admin)])
async def update_agent(
    agent_id: str,
    body: UpdateAgentRequest,
    user_id: str = Depends(current_user_id),
) -> dict:
    ctx = agents_service.legacy_ctx(user_id)
    return agent_to_dict(await agents_service.update(ctx, agent_id, body))


@router.delete("/{agent_id}", status_code=204, dependencies=[Depends(require_agent_owner_or_admin)])
async def delete_agent(
    agent_id: str,
    user_id: str = Depends(current_user_id),
) -> Response:
    ctx = agents_service.legacy_ctx(user_id)
    await agents_service.delete(ctx, agent_id)
    return Response(status_code=204)


@router.patch(
    "/{agent_id}/disable",
    dependencies=[Depends(require_agent_owner_or_admin)],
)
async def disable_agent(
    agent_id: str,
    user_id: str = Depends(current_user_id),
) -> dict:
    """Soft-disable an agent — revoke it everywhere at once (AW-4).

    Same owner/admin guard as DELETE: symmetric tenant-scope protection.
    """
    ctx = agents_service.legacy_ctx(user_id)
    return agent_to_dict(await agents_service.disable(ctx, agent_id))


@router.patch(
    "/{agent_id}/enable",
    dependencies=[Depends(require_agent_owner_or_admin)],
)
async def enable_agent(
    agent_id: str,
    user_id: str = Depends(current_user_id),
) -> dict:
    """Re-enable a soft-disabled agent (AW-4)."""
    ctx = agents_service.legacy_ctx(user_id)
    return agent_to_dict(await agents_service.enable(ctx, agent_id))


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


@router.post("/discover")
async def discover_agents(
    body: DiscoverRequest,
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
) -> list[dict]:
    ctx = agents_service.legacy_ctx(user_id, workspace_id)
    items = await agents_service.discover(ctx, workspace_id, body)
    return [agent_to_dict(a) for a in items]


# ---------------------------------------------------------------------------
# Knowledge
# ---------------------------------------------------------------------------


@router.post(
    "/{agent_id}/knowledge/text",
    dependencies=[Depends(require_agent_owner_or_admin)],
)
async def ingest_text(agent_id: str, body: dict):
    """Ingest plain text into agent's knowledge base."""
    import logging

    from pocketpaw_ee.cloud.agents.knowledge import KnowledgeService

    text = body.get("text", "")
    source = body.get("source", "manual")
    if not text:
        return {"error": "No text provided"}
    try:
        return await KnowledgeService.ingest_text(agent_id, text, source)
    except Exception as exc:
        logging.getLogger(__name__).error("Knowledge ingest failed: %s", exc, exc_info=True)
        return {"error": str(exc)}


@router.post(
    "/{agent_id}/knowledge/url",
    dependencies=[Depends(require_agent_owner_or_admin)],
)
async def ingest_url(agent_id: str, body: dict):
    """Fetch and ingest a URL into agent's knowledge base."""
    from pocketpaw_ee.cloud.agents.knowledge import KnowledgeService

    url = body.get("url", "")
    if not url:
        return {"error": "No URL provided"}
    return await KnowledgeService.ingest_url(agent_id, url)


@router.post(
    "/{agent_id}/knowledge/urls",
    dependencies=[Depends(require_agent_owner_or_admin)],
)
async def ingest_urls(agent_id: str, body: dict):
    """Batch ingest multiple URLs."""
    from pocketpaw_ee.cloud.agents.knowledge import KnowledgeService

    urls = body.get("urls", [])
    results = []
    for url in urls:
        result = await KnowledgeService.ingest_url(agent_id, url)
        results.append(result)
    return results


@router.get("/{agent_id}/knowledge/search")
async def search_knowledge(
    agent_id: str,
    q: str = Query(..., min_length=1),
    limit: int = 5,
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
):
    """Search agent's knowledge base."""
    from pocketpaw_ee.cloud.agents.knowledge import KnowledgeService

    # Visibility gate: a non-owner cannot read a private agent's knowledge.
    await agents_service.ensure_can_read(agent_id, workspace_id, user_id)
    results = await KnowledgeService.search(agent_id, q, limit)
    return {"results": results}


@router.get("/{agent_id}/knowledge")
async def list_knowledge(
    agent_id: str,
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
):
    """List all knowledge articles for an agent.

    ``visible_to_site_visitors`` (Paw Bar inbox D5) is ``True`` when a paw-bar
    widget binds this agent to a published Paw Site. A concierge run reads its own
    ``agent:<id>`` scope, so on such an agent EVERYTHING listed here is readable by
    anonymous visitors — the flag exists so the Knowledge surface can say that
    before an owner attaches something private. It is a label, not a gate: it
    never changes what this endpoint returns to its (already owner/admin-scoped)
    caller, which the ``ensure_can_read`` visibility gate below still governs.

    ``site_id`` / ``foreign`` name that site ("" / False when there is none). The
    editor then renders the site's own knowledge view (``…/knowledge/index`` and
    the source routes), so the agent and Paw Bar → Knowledge are one store.
    """
    from pocketpaw_ee.cloud.agents.knowledge import KnowledgeService

    # Visibility gate: a non-owner cannot read a private agent's knowledge.
    await agents_service.ensure_can_read(agent_id, workspace_id, user_id)
    try:
        articles = await KnowledgeService.list_articles(agent_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to list knowledge: {exc}")
    visible = await agents_service.is_visible_to_site_visitors(agent_id)
    # ponytail: a second widget scan when bound; fold into one lookup if it shows up.
    site = await agents_service.bound_site(agent_id) if visible else {}
    return {
        "items": articles,
        "visible_to_site_visitors": visible,
        "site_id": site.get("site_id", ""),
        "foreign": site.get("foreign", False),
    }


@router.get("/{agent_id}/knowledge/{article_id}")
async def get_knowledge_article(
    agent_id: str,
    article_id: str,
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
):
    """Fetch the full body of a single knowledge article."""
    from pocketpaw_ee.cloud.agents.knowledge import KnowledgeService

    # Visibility gate: a non-owner cannot read a private agent's knowledge.
    await agents_service.ensure_can_read(agent_id, workspace_id, user_id)
    try:
        return await KnowledgeService.get_article(agent_id, article_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=404, detail=f"Article not found: {exc}")


# ---------------------------------------------------------------------------
# Profile Picture Upload
# ---------------------------------------------------------------------------


@router.post("/{agent_id}/profile-pic")
async def upload_profile_pic(
    agent_id: str,
    request: Request,
    file: UploadFile = FastAPIFile(...),
    user_id: str = Depends(current_user_id),
):
    """Upload a profile picture for an agent."""
    import uuid
    from pathlib import Path

    from fastapi import HTTPException

    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    # The extension comes from the validated type, never the client filename:
    # these files are served publicly from our origin by a StaticFiles mount
    # that picks Content-Type from the extension, so "x.svg" or "x.html" sent
    # as image/png would otherwise be stored XSS.
    ext_for_type = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
    ext = ext_for_type.get(file.content_type or "")
    if ext is None:
        raise HTTPException(status_code=400, detail="Only JPEG, PNG, and WebP images are allowed")

    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size must be under 5 MB")

    # Save to ~/.pocketpaw/uploads/avatars/
    upload_dir = Path.home() / ".pocketpaw" / "uploads" / "avatars"
    upload_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{agent_id}-{uuid.uuid4().hex[:8]}{ext}"
    dest = upload_dir / filename
    dest.write_bytes(content)

    # Build full URL using the request's base URL
    base = str(request.base_url).rstrip("/")
    avatar_url = f"{base}/uploads/avatars/{filename}"

    # Update the agent's avatar field
    ctx = agents_service.legacy_ctx(user_id)
    await agents_service.update(ctx, agent_id, UpdateAgentRequest(avatar=avatar_url))

    return {"url": avatar_url}


@router.post(
    "/{agent_id}/knowledge/upload",
    dependencies=[Depends(require_agent_owner_or_admin)],
)
async def upload_and_ingest(
    agent_id: str,
    file: UploadFile = FastAPIFile(...),  # noqa: B008
):
    """Upload a file and ingest into agent's knowledge base.

    Supports: .pdf, .txt, .md, .csv, .json, .docx, .png, .jpg, .jpeg, .webp
    """
    import tempfile
    from pathlib import Path

    from pocketpaw_ee.cloud.agents.knowledge import KnowledgeService

    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    suffix = Path(file.filename).suffix.lower()
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        content = await file.read()
        tmp.write(content)
        tmp_path = tmp.name

    try:
        try:
            result = await KnowledgeService.ingest_file(agent_id, tmp_path, source=file.filename)
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=f"Knowledge ingestion failed: {exc}")
        if not isinstance(result, dict):
            result = {"result": result}
        result["originalName"] = file.filename
        result["size"] = len(content)
        return result
    finally:
        import os

        os.unlink(tmp_path)


@router.delete(
    "/{agent_id}/knowledge",
    status_code=204,
    dependencies=[Depends(require_agent_owner_or_admin)],
)
async def clear_knowledge(agent_id: str):
    """Clear all knowledge for an agent."""
    from pocketpaw_ee.cloud.agents.knowledge import KnowledgeService

    await KnowledgeService.clear(agent_id)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Scope assignment — read + write the scope tag list on an agent.
# Both endpoints require the caller to be the agent owner or a workspace
# admin (``require_agent_owner_or_admin``). PATCH additionally re-runs the
# scope validator server-side via ``ScopeAssignmentRequest`` so a direct
# API call cannot bypass the frontend ScopePicker's normaliseScope guard.
# ---------------------------------------------------------------------------


@router.get(
    "/{agent_id}/scope",
    response_model=ScopeAssignmentResponse,
    dependencies=[Depends(require_agent_owner_or_admin)],
)
async def get_agent_scope(agent_id: str) -> ScopeAssignmentResponse:
    """Return the scope tags currently assigned to an agent.

    Empty list means "no scope narrowing" — the agent sees everything in
    its workspace. Non-empty list bounds retrieval + fabric queries.
    """
    scopes = await agents_service.get_scopes(agent_id)
    return ScopeAssignmentResponse(agent_id=agent_id, scopes=scopes)


@router.patch(
    "/{agent_id}/scope",
    response_model=ScopeAssignmentResponse,
    dependencies=[Depends(require_agent_owner_or_admin)],
)
async def set_agent_scope(
    agent_id: str,
    body: ScopeAssignmentRequest,
) -> ScopeAssignmentResponse:
    """Replace the agent's scope assignment (full-list swap).

    The request body is validated + normalised by
    ``ScopeAssignmentRequest``; the service re-applies the validator so a
    fleet installer calling ``set_scopes`` directly gets the same
    guarantees.
    """
    updated = await agents_service.set_scopes(agent_id, body.scopes)
    return ScopeAssignmentResponse(agent_id=agent_id, scopes=updated)


# ---------------------------------------------------------------------------
# Agent ledger — the track record (AL-1)
# ---------------------------------------------------------------------------


@router.get("/{agent_id}/ledger")
async def get_agent_ledger(
    agent_id: str,
    window: str = Query(default="30d"),
    limit: int = Query(default=50, ge=1, le=200),
    workspace_id: str = Depends(current_workspace_id),
    user_id: str = Depends(current_user_id),
) -> dict:
    """What this agent actually achieved, over ``window``.

    ``window`` accepts ``24h`` / ``7d`` / ``30d`` / ``2w`` / ``all``. A window
    that cannot be parsed is a 422 rather than a silent fallback to the default:
    an analytics surface that quietly answers a different question than the one
    asked is worse than one that refuses.

    The response is assembled from ONE source (this workspace's agent ledger),
    with each aggregate computed in SQL over the same filter, so the counts, the
    outcome ratio, and the value total can never disagree with each other or
    with the rows listed beneath them.
    """
    from pocketpaw.agent_ledger.models import WindowParseError, window_start
    from pocketpaw.stores import get_agent_ledger_store

    # Visibility gate: same guard as the knowledge reads — a private agent's
    # record is not another member's to read.
    await agents_service.ensure_can_read(agent_id, workspace_id, user_id)

    try:
        since = window_start(window)
    except WindowParseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    store = get_agent_ledger_store(workspace_id=workspace_id or None)
    scope = {"agent_id": agent_id, "workspace_id": workspace_id or "", "since": since}
    counts = await store.counts_by_kind(**scope)
    outcomes = await store.counts_by_outcome(**scope)
    value_by_currency = await store.value_by_currency(**scope)
    recent = await store.query(**scope, limit=limit)
    # Day-bucketed activity for the trend line, aggregated over the SAME filter as
    # every other number in this payload — so the shape of the line can never
    # disagree with the totals printed above it. A chart drawn from a different
    # read than its own headline is the two-meters bug in a nicer hat.
    # The store fills gaps with zeros: a series of only the days that had rows
    # draws a straight line across a silent week and calls it activity.
    series = await store.activity_by_day(**scope, days=_series_days(window))

    # Ratios are reported over the rows that actually carry a verdict, and the
    # denominator ships with them. "60% solved" out of five is a different claim
    # from "60% solved" out of five hundred, and a board that hides which one it
    # means teaches its reader to over-trust it.
    decided = sum(outcomes.values())
    outcome_ratio = (
        {status: round(count / decided, 4) for status, count in outcomes.items()} if decided else {}
    )

    # One currency → a headline total. More than one → no headline, because
    # adding cents to pence produces a number that is wrong invisibly. The
    # per-currency breakdown is always the authoritative field.
    single_currency = next(iter(value_by_currency)) if len(value_by_currency) == 1 else ""

    return {
        "agent_id": agent_id,
        "window": window,
        "since": since,
        "counts_by_kind": counts,
        "total_events": sum(counts.values()),
        "outcome": {
            "counts": outcomes,
            "decided": decided,
            "ratio": outcome_ratio,
        },
        "value": {
            "by_currency": value_by_currency,
            "currency": single_currency,
            "total_cents": value_by_currency.get(single_currency, 0) if single_currency else 0,
        },
        "recent": [row.model_dump() for row in recent],
        # Oldest-first [{day, count}] for the trend line. Named ``series`` rather
        # than ``sparkline`` because the shape is the data's business, not the
        # chart's.
        "series": series,
    }


def _series_days(window: str) -> int:
    """How many daily points the trend line should carry for ``window``.

    Not simply "the window in days": a 24h window has ONE day-bucket, which is a
    dot rather than a line, so it gets a week of context around today instead of
    a chart that cannot show change. And ``all`` is capped at 90 — an unbounded
    line is unreadable long before it is expensive, and the honest answer to "show
    me two years" is a rollup, which v1 deliberately does not have yet.
    """
    key = (window or "").strip().lower()
    return {"24h": 7, "7d": 7, "2w": 14, "30d": 30}.get(key, 90 if key == "all" else 30)


# How many approved actions the reconcile scan reads before it stops. A cap is
# required — the comparison is a full scan by nature — and the response NAMES it
# rather than silently truncating, because a capped count that looks like a total
# would report false drift and train an owner to ignore the alarm.
_RECONCILE_SCAN_CAP = 2000


def _action_stamp(action: Any) -> str:
    """When an action's APPROVAL happened, as an ISO-UTC string.

    ``approved_at`` rather than ``created_at``: the ledger row is written at the
    moment of the click, so comparing against creation time would count an action
    proposed last month and approved today as outside a 7-day window while its
    ledger row sits inside it — reporting drift that does not exist. Falls back to
    creation only when the field is missing (a legacy row), and to the epoch when
    neither parses, which puts an undatable action inside every window rather than
    silently outside them all.
    """
    from datetime import UTC, datetime

    stamp = getattr(action, "approved_at", None) or getattr(action, "created_at", None)
    if not isinstance(stamp, datetime):
        return datetime.min.replace(tzinfo=UTC).isoformat()
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC).isoformat()


@router.get("/analytics/reconcile")
async def reconcile_agent_ledger(
    window: str = Query(default="30d"),
    workspace_id: str = Depends(current_workspace_id),
) -> dict:
    """Does the ledger agree with the systems it claims to mirror? (AL-4)

    Every emitter in this design is FAIL-SOFT: a ledger failure is swallowed so
    it can never cost an operator their approve click, a visitor their answer, or
    a workspace its billing. The price of that promise is silence — a broken
    emitter looks exactly like a quiet week. This endpoint is how the promise is
    paid back, and it is the reason fail-soft was an acceptable trade at all.

    It compares the ledger against the system that holds the same facts
    independently:

    * ``approved`` — Instinct's own approved actions vs ``paw.action.approved``
      rows. Instinct is authoritative: it is where a human actually clicked.
    * ``delivered`` — the approvals carrying a customer reply (the paw-bar
      decisions that reach a visitor) vs ``paw.action.delivered`` rows.

    ``delta = source - ledger``. POSITIVE means the ledger is BEHIND: an emitter
    is failing silently, and ``behind`` names which check. NEGATIVE means the
    ledger holds rows the source cannot account for — a duplicate or a mis-keyed
    write, which is a different and worse bug — so it is reported rather than
    clamped to zero.

    Workspace-scoped with no ``agent_id`` filter on purpose: an emitter that
    breaks breaks for every agent at once, and a per-agent question would require
    the owner to already suspect which one.
    """
    from pocketpaw.agent_ledger.models import (
        KIND_ACTION_APPROVED,
        KIND_ACTION_DELIVERED,
        WindowParseError,
        window_start,
    )
    from pocketpaw.instinct.models import ActionStatus
    from pocketpaw.stores import get_agent_ledger_store, get_instinct_store
    from pocketpaw_ee.paw_bar.decision_loop import CUSTOMER_REPLY_KEY

    try:
        since = window_start(window)
    except WindowParseError as exc:
        # Same refusal as the ledger read above: a 422, never a silent fallback to
        # the default window. This must also catch an OVER-LARGE window —
        # ``timedelta`` raises OverflowError rather than ValueError past its own
        # cap, which escaped this handler as a 500 until ``parse_window`` started
        # bounding the amount before constructing one.
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    ws = workspace_id or ""
    ledger = get_agent_ledger_store(workspace_id=workspace_id or None)
    instinct = get_instinct_store(workspace_id=workspace_id or None)

    counts = await ledger.counts_by_kind(workspace_id=ws, since=since)

    # The source side. ``list_actions`` is the read the dashboard's own feeds use,
    # so this compares against what an operator would actually see rather than
    # against a private query shape only this endpoint knows.
    approved = await instinct.list_actions(
        status=ActionStatus.APPROVED,
        workspace_id=workspace_id or None,
        limit=_RECONCILE_SCAN_CAP,
    )
    in_window = [a for a in approved if since is None or _action_stamp(a) >= since]
    # A delivered row exists only where the approval carried a customer reply.
    # Comparing EVERY approval against deliveries would report a permanent,
    # meaningless deficit for every non-paw-bar agent in the workspace — an alarm
    # that is always ringing is an alarm nobody hears.
    delivered_source = sum(1 for a in in_window if CUSTOMER_REPLY_KEY in (a.parameters or {}))

    checks: dict[str, dict[str, Any]] = {
        "approved": {"source": len(in_window), "ledger": counts.get(KIND_ACTION_APPROVED, 0)},
        "delivered": {"source": delivered_source, "ledger": counts.get(KIND_ACTION_DELIVERED, 0)},
    }
    for name, pair in checks.items():
        pair["delta"] = pair["source"] - pair["ledger"]
        pair["behind"] = name if pair["delta"] > 0 else ""

    drifting = [name for name, pair in checks.items() if pair["delta"] != 0]

    return {
        "window": window,
        "since": since,
        "workspace_id": ws,
        "checks": checks,
        # The one field a caller can act on without reading the rest.
        "healthy": not drifting,
        "drifting": drifting,
        "scanned_cap": _RECONCILE_SCAN_CAP,
        "capped": len(approved) >= _RECONCILE_SCAN_CAP,
    }
