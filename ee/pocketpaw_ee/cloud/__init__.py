"""PocketPaw Enterprise Cloud — domain-driven architecture.

``mount_cloud(app)`` is the cloud's single entry point (reached through the
``pocketpaw.routes`` entry-point). It mounts every domain router under
``/api/v1`` (each domain keeps a thin router over a service that owns its
Beanie writes), installs the CSRF and EE auth-bridge middleware (the bridge
grants OSS ``full_access`` only to platform superusers), runs
``init_realtime()``, and only then registers the bus subscribers and bridges
that need the singleton bus: upload -> KB indexing, pocket outcomes, audit
mirroring into the SQLite store, the Discover index sync (site templates ->
listings), tasks/meeting/lead/alert notifications, push fan-out, the Mission
Control activity buffer, and built-in plus entry-point workspace jobs. Studio
templates (``/api/v1/studio-templates``) and Discover (``/api/v1/discover``,
which also lists public studio templates) mount next to site templates. Public
routes that must stay unauthenticated (the Dodo webhook, share-link GETs) are
mounted separately from their authenticated siblings.

Background loops are collected as lifespan hooks and run by
``_install_cloud_lifespan`` inside the host's lifespan (after Mongo is open).
The scheduled ones (decisions reconciler and action sweeper, cycle snapshots,
member and Fabric ingest, the websandbox reaper, mandate autopilot and cadence
scheduler, the 30-minute Discover reindex) are gated on
``POCKETPAW_CLOUD_SCHEDULER_ENABLED=true`` (the mandate cadence scheduler also
starts alone under ``POCKETPAW_MANDATE_SCHEDULER_ENABLED=true``) and start
through ``_core/lease.py``:
with ``POCKETPAW_REALTIME_BUS=redis-streams`` (several web processes) only the
lease holder runs each one, once per cluster, or once per host for the decisions
loops that write a local SQLite file. The same knob turns on the cross-process
socket broadcast and presence registry (``_core/realtime/``), whose start/stop
hooks are registered here too. Hook names follow ``_start_<x>`` / ``_stop_<x>``:
the lifespan derives the automations-status running mark from them. With the
scheduler flag off, one fire-and-forget Discover reindex runs at startup
instead. The craft factory's headless develop station is wired by a startup
hook when ``POCKETPAW_MANDATE_DISPATCHER=headless`` and
``POCKETPAW_FACTORY_DEVELOP=claude`` (``belt/develop_station.wire_from_env``,
which refuses a multi-tenant process without
``POCKETPAW_FACTORY_DEDICATED_HOST=1``).

Domains: auth, workspace, chat, pockets, sessions, agents, kb, knowledge,
mission_control, cycles, tasks.
Each has router.py (thin), service.py (logic), schemas.py (validation).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

_logger = logging.getLogger(__name__)


def _wire_oss_cache_invalidation() -> None:
    """Relay the OSS core's per-process cache drops (settings, skills) to the
    other web processes over the realtime broadcast. The OSS side cannot import
    EE, so it exposes ``pocketpaw.cache_invalidation.set_remote_invalidator``
    and EE fills it in here. Receivers run the local half only, so nothing is
    relayed twice. With broadcast off ``broadcast_invalidate_soon`` is a no-op.
    """
    from pocketpaw import cache_invalidation
    from pocketpaw_ee.cloud._core.realtime.broadcast import (
        broadcast_invalidate_soon,
        register_invalidator,
    )

    register_invalidator(
        cache_invalidation.SETTINGS,
        lambda _key: cache_invalidation.clear_settings_cache(local_only=True),
    )
    register_invalidator(
        cache_invalidation.SKILLS,
        lambda _key: cache_invalidation.reload_skills(local_only=True),
    )
    cache_invalidation.set_remote_invalidator(lambda name: broadcast_invalidate_soon(name, ""))


def _install_cloud_lifespan(
    app: FastAPI,
    startup_hooks: list[Callable[[], Awaitable[None]]],
    shutdown_hooks: list[Callable[[], Awaitable[None]]],
) -> None:
    """Run the cloud's startup/shutdown hooks from the app's lifespan.

    These used to be ``@app.on_event(...)`` handlers, and none of them ever ran.
    ``Router.startup()`` / ``Router.shutdown()`` are the only readers of
    ``on_startup`` / ``on_shutdown``, and only ``_DefaultLifespan`` calls them --
    which Starlette installs only when the app was built with no ``lifespan=``.
    Both host factories DO pass one (``src/pocketpaw/dashboard.py`` and
    ``src/pocketpaw/api/serve.py``), so every handler registered that way was
    collected into a list nothing reads. Sixteen background loops sat in that
    list, including the Daytona sandbox reaper, which is why the bug cost money
    for as long as it lasted.

    ``app.router.lifespan_context`` is whatever the host passed, or Starlette's
    ``_DefaultLifespan`` when it passed nothing. Wrapping it composes with either
    shape, so the OSS core needs no change and no knowledge of the cloud.

    ORDERING IS LOAD-BEARING. The cloud hooks run INSIDE the host's lifespan:
    after host startup, before host shutdown. Every one of these loops reads
    Mongo, and Mongo is opened by ``CloudLifecycleHook.on_startup``, which the
    host lifespan runs. Starting them first would give each loop a first tick
    against an uninitialised Beanie.

    A hook that raises is logged and skipped. A background sweep that cannot
    start must not take the web process down with it -- that is the difference
    between a degraded box and a restart loop.
    """
    if getattr(app.state, "_cloud_lifespan_installed", False):
        return
    app.state._cloud_lifespan_installed = True

    host_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def _cloud_lifespan(scoped_app: FastAPI):
        from pocketpaw_ee.cloud._core import sweep_runtime

        async with host_lifespan(scoped_app) as maybe_state:
            for hook in startup_hooks:
                name = getattr(hook, "__name__", repr(hook))
                try:
                    await hook()
                except Exception:
                    _logger.exception("Cloud startup hook %s failed", name)
                else:
                    # Marked only on success, and only here. That is what makes
                    # /api/v1/automations/status unable to report a sweep as
                    # running when its hook was dropped, raised, or never
                    # existed -- the failure mode that let this bug survive.
                    sweep_runtime.mark_started(name)
            try:
                yield maybe_state
            finally:
                for hook in reversed(shutdown_hooks):
                    name = getattr(hook, "__name__", repr(hook))
                    try:
                        await hook()
                    except Exception:
                        _logger.exception("Cloud shutdown hook %s failed", name)
                    finally:
                        sweep_runtime.mark_stopped(name.replace("_stop_", "_start_", 1))

    app.router.lifespan_context = _cloud_lifespan


# uvicorn's graceful-shutdown bound (src/pocketpaw/api/serve.py). The drain below
# gets the same budget so a stuck proxy call cannot stretch shutdown past it.
_LLM_DRAIN_TIMEOUT_SECONDS = 5.0


async def _drain_llm_provisioning(timeout: float = _LLM_DRAIN_TIMEOUT_SECONDS) -> None:
    """Let in-flight tenant-key mints and post-run spend ingests finish. Never raises.

    Both drains run together under one ``timeout``; a drain that raises is logged
    and does not stop the other. Work cut off here is not lost: the sweep loop
    backfills a missing key and bills unbilled spend on its next tick.
    """
    from pocketpaw_ee.cloud.llm_provisioning.run_end_trigger import drain_pending
    from pocketpaw_ee.cloud.llm_provisioning.service import drain_pending_mints

    try:
        results = await asyncio.wait_for(
            asyncio.gather(
                drain_pending_mints(timeout), drain_pending(timeout), return_exceptions=True
            ),
            timeout,
        )
    except TimeoutError:
        _logger.warning("LLM provisioning drain timed out after %.1fs", timeout)
        return
    for result in results:
        if isinstance(result, BaseException):
            _logger.warning("LLM provisioning drain failed", exc_info=result)


def init_realtime() -> None:
    """Initialise the realtime EventBus. Idempotent."""
    import logging
    import os

    from pocketpaw_ee.cloud._core.realtime.audience import AudienceResolver
    from pocketpaw_ee.cloud._core.realtime.bus import InProcessBus, set_bus, set_resolver
    from pocketpaw_ee.cloud.chat import group_service
    from pocketpaw_ee.cloud.chat.ws import manager as _conn_manager
    from pocketpaw_ee.cloud.workspace import service as workspace_service

    logger = logging.getLogger(__name__)

    resolver = AudienceResolver(
        group_members=group_service.list_member_ids,
        workspace_members=workspace_service.list_member_ids,
        workspace_admins=workspace_service.list_admin_ids,
        workspace_peers=workspace_service.list_peer_ids,
    )

    # ``redis-streams`` relays socket frames to every web process (needed for
    # uvicorn --workers N or several replicas); bus handlers still run once.
    # See ``_core/realtime/broadcast.py``. Anything else stays single-process.
    from pocketpaw_ee.cloud._core.realtime import broadcast

    mode = os.environ.get("POCKETPAW_REALTIME_BUS", "inprocess").strip().lower()
    if mode not in {"inprocess", "", "redis-streams"}:
        logger.warning(
            "POCKETPAW_REALTIME_BUS=%s is not recognised (use inprocess or redis-streams);"
            " falling back to inprocess",
            mode,
        )
    if mode == "redis-streams" and not os.environ.get("POCKETPAW_REDIS_URL", "").strip():
        logger.warning(
            "POCKETPAW_REALTIME_BUS=redis-streams needs POCKETPAW_REDIS_URL;"
            " falling back to inprocess"
        )
        mode = "inprocess"
    broadcast.configure(enabled=mode == "redis-streams")

    set_bus(InProcessBus(resolver=resolver, conn_manager=_conn_manager))
    set_resolver(resolver)


def mount_cloud(app: FastAPI) -> None:
    """Mount all cloud domain routers, the error handler, and the
    request-timing middleware."""
    from pocketpaw_ee.cloud._core.csrf import CSRFMiddleware, csrf_router
    from pocketpaw_ee.cloud._core.ee_auth_bridge import EEAuthBridgeMiddleware
    from pocketpaw_ee.cloud._core.http import add_error_handler
    from pocketpaw_ee.cloud._core.internal_token import ensure_internal_token
    from pocketpaw_ee.cloud._core.request_log import RequestLogMiddleware

    # Boot-time secret for the loopback internal bypass on the
    # pocket-specialist spec-merge endpoint (PR #1222 R1 fix). Generated
    # or loaded from ``~/.pocketpaw/internal-token`` (0600). Exported as
    # ``POCKETPAW_INTERNAL_TOKEN`` so the pocket-specialist subprocess
    # inherits it. Idempotent on restart; safe to call before any
    # routers register because the merge endpoint reads the token
    # lazily on each request.
    ensure_internal_token()

    # Starlette's add_middleware is a stack — LAST registered runs OUTERMOST
    # on inbound. Effective order here:
    #   CSRF → RequestLog → EEAuthBridge → AuthMiddleware (OSS) → route handler.
    # All three cloud layers are pure ASGI. The bridge marks genuine
    # *platform admins* (``is_superuser``) as ``full_access`` before the OSS
    # AuthMiddleware reads it; workspace owners/admins are NOT granted
    # full_access — they stay subject to OSS require_scope (W4b escalation
    # fix). It also opens the per-request scope (user stash + read memo).
    app.add_middleware(EEAuthBridgeMiddleware)

    # Request-log middleware — times every request for /api/v1/_admin/perf
    # (``_core.timing``) and records it to ``request_logs`` for the /audit
    # page. A CSRF 403 short-circuits outside it, so rejected POSTs are
    # neither timed nor logged: the CSRF gate exists to be fast, not measured.
    app.add_middleware(RequestLogMiddleware)

    # CSRF middleware — outermost on inbound, runs before any route.
    # Cookie-auth callers must echo X-CSRF-Token; Bearer-auth callers
    # (Tauri, MCP, scripts) bypass entirely. See ``ee/cloud/_core/csrf.py``.
    app.add_middleware(CSRFMiddleware)

    # Draft preview origin — requests for ``<token>.<PAW_SITES_PREVIEW_BASE_URL host>``
    # go straight to the sites preview app. It must be the OUTERMOST layer: the core
    # app factories add AuthMiddleware, BodySizeLimit and CORS after this function
    # runs, and anything they wrap gets the API's 401s and rate limits. So it is not
    # added here; ``install_cors`` (called last by both factories) adds what
    # ``app.state.outermost_middleware`` lists after CORS. The preview host then never
    # touches a session, cookie, CSRF check or audit row.
    from pocketpaw_ee.sites.preview_origin import PreviewHostDispatch, check_preview_base

    check_preview_base()  # a refused base logs an ERROR and turns previews off
    outermost = list(getattr(app.state, "outermost_middleware", ()))
    if PreviewHostDispatch not in outermost:
        outermost.append(PreviewHostDispatch)
    # The integrations gateway is called by published sites from their own origins,
    # which the app-wide CORS list cannot know; this answers CORS for that one path
    # (no credentials) and leaves access control to the gateway's own origin gate.
    # Listed before PreviewHostDispatch: the last one added is the outermost, and the
    # preview host must stay outermost.
    from pocketpaw_ee.integrations.gateway import GatewayCors

    if GatewayCors not in outermost:
        outermost.insert(outermost.index(PreviewHostDispatch), GatewayCors)
    # Public Paw Sites MCP endpoint (/mcp + its RFC 9728 metadata). Outside the core
    # AuthMiddleware so a caller without a token gets the OAuth challenge, not a bare
    # 401; inside PreviewHostDispatch, which must stay outermost.
    from pocketpaw_ee.cloud.public_mcp.server import PublicMcpDispatch

    if PublicMcpDispatch not in outermost:
        outermost.insert(outermost.index(PreviewHostDispatch), PublicMcpDispatch)
    app.state.outermost_middleware = outermost

    # Global error handler — extracted to ee.cloud._core.http
    add_error_handler(app)

    # Eager-import ripple_sources so @register decorators run at startup
    # rather than on first pocket get(). Keeps ``_REGISTRY`` populated
    # for any startup self-checks that inspect it.
    # Same pattern for meeting providers: importing the package runs the
    # provider's `base.register(...)` side effect so the MeetingProvider
    # registry is populated before the first /api/v1/meetings request.
    import pocketpaw_ee.cloud.meetings.providers.livekit  # noqa: F401
    import pocketpaw_ee.cloud.meetings.providers.recall  # noqa: F401
    import pocketpaw_ee.cloud.ripple_sources  # noqa: F401

    # Import and mount domain routers
    from pocketpaw_ee.cloud.agent_activity.router import router as agent_activity_router
    from pocketpaw_ee.cloud.agents.router import router as agents_router
    from pocketpaw_ee.cloud.ai_visibility.router import router as ai_visibility_router
    from pocketpaw_ee.cloud.ai_visibility.router import site_router as ai_visibility_site_router
    from pocketpaw_ee.cloud.audit.router import router as audit_router
    from pocketpaw_ee.cloud.audit.router import workspace_router as audit_workspace_router
    from pocketpaw_ee.cloud.auth.router import router as auth_router
    from pocketpaw_ee.cloud.automations_status.router import (
        router as automations_status_router,
    )
    from pocketpaw_ee.cloud.billing.checkout_return import (
        router as billing_checkout_return_router,
    )
    from pocketpaw_ee.cloud.billing.router import router as billing_router
    from pocketpaw_ee.cloud.billing.webhooks import router as billing_webhooks_router
    from pocketpaw_ee.cloud.byok.router import router as byok_router
    from pocketpaw_ee.cloud.chat.router import router as chat_router
    from pocketpaw_ee.cloud.chat.runs.router import router as runs_router
    from pocketpaw_ee.cloud.codeagent.router import router as codeagent_router
    from pocketpaw_ee.cloud.codeconnect.router import router as codeconnect_router
    from pocketpaw_ee.cloud.codegit.router import router as codegit_router
    from pocketpaw_ee.cloud.codeproject.router import router as codeproject_router
    from pocketpaw_ee.cloud.codescaffold.router import router as codescaffold_router
    from pocketpaw_ee.cloud.connectors.router import router as connectors_router
    from pocketpaw_ee.cloud.credits.router import router as credits_router
    from pocketpaw_ee.cloud.cycles.router import router as cycles_router
    from pocketpaw_ee.cloud.daytona.router import router as daytona_router
    from pocketpaw_ee.cloud.deep_work_log.router import router as deep_work_log_router
    from pocketpaw_ee.cloud.discover.router import router as discover_router
    from pocketpaw_ee.cloud.discovery.router import router as discovery_router
    from pocketpaw_ee.cloud.early_access.router import router as early_access_router
    from pocketpaw_ee.cloud.entitlements.router import router as entitlements_router
    from pocketpaw_ee.cloud.foresight.router import router as foresight_router
    from pocketpaw_ee.cloud.herdr_cockpit.router import router as herdr_cockpit_router
    from pocketpaw_ee.cloud.jobs.router import router as jobs_router
    from pocketpaw_ee.cloud.license import get_license_info
    from pocketpaw_ee.cloud.meetings.providers.recall.webhooks import (
        router as meetings_webhooks_router,
    )
    from pocketpaw_ee.cloud.meetings.router import router as meetings_router
    from pocketpaw_ee.cloud.partners.router import pros_router
    from pocketpaw_ee.cloud.partners.router import router as partners_router
    from pocketpaw_ee.cloud.planner.router import router as planner_router
    from pocketpaw_ee.cloud.platform.router import router as platform_router
    from pocketpaw_ee.cloud.pockets.chat_router import router as pocket_chat_router
    from pocketpaw_ee.cloud.pockets.router import router as pockets_router
    from pocketpaw_ee.cloud.projects.router import router as projects_router
    from pocketpaw_ee.cloud.request_log.router import router as request_log_router
    from pocketpaw_ee.cloud.rules.router import router as rules_router
    from pocketpaw_ee.cloud.sessions.router import router as sessions_router
    from pocketpaw_ee.cloud.site_templates.router import router as site_templates_router
    from pocketpaw_ee.cloud.skills.router import router as skills_router
    from pocketpaw_ee.cloud.storage.router import router as storage_router
    from pocketpaw_ee.cloud.studio_templates.router import router as studio_templates_router
    from pocketpaw_ee.cloud.websandbox.router import router as websandbox_router
    from pocketpaw_ee.cloud.workspace.router import router as workspace_router

    app.include_router(auth_router, prefix="/api/v1")
    # CSRF token-mint endpoint sits alongside the rest of /auth/*.
    app.include_router(csrf_router, prefix="/api/v1")
    app.include_router(workspace_router, prefix="/api/v1")
    app.include_router(agents_router, prefix="/api/v1")
    app.include_router(audit_router, prefix="/api/v1")

    # The cross-tenant operator surface. Mounted on its own, like the Dodo
    # webhook router, because it is not part of any tenant's API: every route
    # under it takes its target workspace as an explicit parameter and is gated
    # by require_platform, never by workspace membership. The prefix IS the
    # audit boundary — see ee/pocketpaw_ee/cloud/platform/router.py.
    app.include_router(platform_router, prefix="/api/v1")
    # Paw Partners (PH-1) tenant routes; the operator switch lives under /platform.
    app.include_router(partners_router, prefix="/api/v1")
    # Find a Pro: the public, no-sign-in face of partners (directory, profile, apply).
    app.include_router(pros_router, prefix="/api/v1")
    # Early access: the public waitlist a visitor joins while signups are paused.
    app.include_router(early_access_router, prefix="/api/v1")
    app.include_router(audit_workspace_router, prefix="/api/v1")
    # Web Cursor sandbox registry (WC-1) — the (workspace, user, repo) -> sandbox
    # tenancy/auth oracle every later Web Cursor slice authorizes against.
    app.include_router(websandbox_router, prefix="/api/v1")
    # Code Mode durable-project registry (CM-2a) — the reap-surviving project the
    # redesigned /code surface deep-links to; opening one resolves a ready sandbox.
    app.include_router(codeproject_router, prefix="/api/v1")
    # Code Mode agent turn (CA-1) — stateless Ask over caller-supplied context.
    # Reaches no sandbox on purpose, which is how one endpoint serves BOTH the
    # Daytona and the in-tab WebContainer runtime.
    app.include_router(codeagent_router, prefix="/api/v1")
    # Code Mode GitHub connect (CM-3) — install-URL / callback / repo picker so a
    # user can open PRIVATE repos; the token is minted server-side, never in the VM.
    app.include_router(codeconnect_router, prefix="/api/v1")
    # Code Mode scaffolding (CS-1) — a prompt becomes a plan, and a plan becomes
    # a SOURCE MAP. Writes no directory and reaches no sandbox: the runtime
    # materializes the map, so one endpoint serves both runtimes.
    app.include_router(codescaffold_router, prefix="/api/v1")
    # Code Mode git proxy (CM-3d) — the VM's git remote points here (basic-auth
    # ticket, NOT the GitHub token); the broker mints a repo-scoped token
    # server-side and proxies push/fetch upstream. Ticket-authed, not license/RC
    # gated (git can't do OAuth); CSRF only fires on cookie auth, so it passes.
    app.include_router(codegit_router, prefix="/api/v1")
    app.include_router(request_log_router, prefix="/api/v1")
    app.include_router(deep_work_log_router, prefix="/api/v1")
    app.include_router(chat_router, prefix="/api/v1")
    app.include_router(runs_router, prefix="/api/v1")
    # Herdr cockpit telemetry (HR-10a) — ADMIN-gated, flag-gated read-only SSE
    # stream of herdr pane "dots" (GET /cockpit/stream) + on-demand pane preview
    # (GET /cockpit/pane/{id}/preview). Fails open when herdr is disabled/absent;
    # panes are NOT paw-workspace-scoped yet, hence ADMIN-only (see router).
    app.include_router(herdr_cockpit_router, prefix="/api/v1")
    # Agent activity (HR-12a) — the product-facing counterpart to the cockpit
    # above: GET /agent-activity, MEMBER-gated, one entry per agent in the
    # CALLER'S workspace with a run in the last 24h. Reads the durable
    # ChatRunDoc turn record through chat.runs.service, so it sees /chat agents
    # (which never appear as herdr panes) and stays correct across arq workers.
    app.include_router(agent_activity_router, prefix="/api/v1")
    app.include_router(connectors_router, prefix="/api/v1")
    # Discovery — zero-setup workspace-discovery TRIGGER
    # (POST /cloud/discovery/run). Workspace-scoped (no path param); fires the
    # orchestrator in the background and stages proposals as pending Instinct
    # Actions. Mounted next to connectors since discovery samples them.
    app.include_router(discovery_router, prefix="/api/v1")
    # Credit ledger (BC-1) — the workspace-scoped wallet read surface
    # (GET /credits/balance, GET /credits/history). Grant / debit are
    # in-process only (the billing subsystem calls the service directly).
    app.include_router(credits_router, prefix="/api/v1")
    # Billing (BC-2, the Gateway primitive) — the authenticated top-up surface
    # (POST /billing/topup → Dodo hosted checkout). The PUBLIC inbound webhook
    # (POST /billing/webhooks/dodo) is mounted SEPARATELY just below with NO auth
    # dependency — Dodo is the caller; trust is the Standard-Webhooks signature.
    app.include_router(billing_router, prefix="/api/v1")
    app.include_router(byok_router, prefix="/api/v1")
    app.include_router(billing_webhooks_router, prefix="/api/v1")
    # The post-checkout return hop (GET|POST /billing/checkout/return/{outcome}):
    # public like the webhook, since the gateway returns the buyer with a
    # cross-site navigation (Razorpay uses a form POST). Redirect-only, no state.
    app.include_router(billing_checkout_return_router, prefix="/api/v1")
    # Entitlements (BC-6, the Entitlement primitive) — the workspace-scoped
    # resolver (GET /entitlements -> the workspace's plan + features + monthly
    # credit allotment). The plan CATALOG read (GET /billing/plans) is on the
    # billing router above; this router carries only the per-workspace resolve.
    app.include_router(entitlements_router, prefix="/api/v1")
    # Storage (feat/billing-storage-caps) — the workspace-scoped S3 usage read
    # (GET /storage/usage -> used_bytes / max_bytes / remaining / percent).
    app.include_router(storage_router, prefix="/api/v1")
    app.include_router(pockets_router, prefix="/api/v1")
    # Site templates — save a site pocket as a private template, list / get /
    # delete them, and start a new site from one (POST /site-templates/{id}/use).
    app.include_router(site_templates_router, prefix="/api/v1")
    # Studio templates — publish a Studio generation as a template; a public one
    # is listed on Discover (POST/GET /studio-templates, PATCH/DELETE /{id}).
    app.include_router(studio_templates_router, prefix="/api/v1")
    # Discover (DS-1) — the public index of shareable items (GET /discover,
    # GET /discover/{id}, no sign-in, per-IP limited) plus signed-in use / report.
    app.include_router(discover_router, prefix="/api/v1")
    # AI visibility — the public free check (POST /tools/ai-check, no sign-in,
    # per-IP limited, Turnstile, daily spend cap) and the Staff site card
    # (/sites/{id}/ai-visibility GET, /questions, /check, /apply-fix).
    app.include_router(ai_visibility_router, prefix="/api/v1")
    app.include_router(ai_visibility_site_router, prefix="/api/v1")
    # Pocket chat — agent-driven pocket creation SSE stream (POST /pockets/chat).
    app.include_router(pocket_chat_router, prefix="/api/v1")
    app.include_router(projects_router, prefix="/api/v1")
    # Daytona workspace management — provision sandboxes for cloud projects.
    # The route prefix /api/v1/cloud/projects/{name}/workspace overlaps with
    # the OSS cloud_projects router (which owns /api/v1/cloud/projects), but
    # FastAPI resolves the longer match correctly.
    app.include_router(daytona_router, prefix="/api/v1")
    app.include_router(planner_router, prefix="/api/v1")
    app.include_router(sessions_router, prefix="/api/v1")
    app.include_router(cycles_router, prefix="/api/v1")
    # Governed Instinct rules (feat/instinct-guardrail-rules) — the UI-authored
    # guardrail surface: create / list / archive a governed rule + the
    # per-workspace authored-rule enforcement toggle (GET/PUT /rules/enforcement).
    # Admin-gated (rules.manage); the enforcement it toggles is the shipped gate
    # path in ee.cloud.pockets.instinct_dispatch — this router adds no new
    # enforcement logic.
    app.include_router(rules_router, prefix="/api/v1")
    app.include_router(automations_status_router, prefix="/api/v1")
    # Foresight — RFC 08 scenario-run surface (POST /foresight/scenarios,
    # GET /foresight/runs[/{id}]). Mounted alongside cycles so the
    # Mission Control rail can launch / inspect simulation runs from the
    # same surface as live cycles. Persistence lands in the
    # ``foresight_runs`` Mongo collection via ``ee.cloud.foresight.service``.
    app.include_router(foresight_router, prefix="/api/v1")
    # Workspace jobs — pp#1459. The status-poll surface
    # (GET /workspaces/{ws}/jobs/{job_id}); jobs are TRIGGERED through the
    # existing POST /pockets/{id}/actions/run kind=="job" branch, so there is
    # no dispatch route here. Built-in jobs are registered after init_realtime
    # below.
    app.include_router(jobs_router, prefix="/api/v1")
    # Skills — per-backend API-skill install (POST /skills/api-doc).
    app.include_router(skills_router, prefix="/api/v1")
    from pocketpaw_ee.cloud.media.router import router as media_router

    # /studio generated media — serve + list (EE layer).
    app.include_router(media_router, prefix="/api/v1")
    # Direct describe-to-media surface (paw-enterprise /studio): the composer +
    # gallery drive their typed StudioBackend client over these endpoints.
    from pocketpaw_ee.cloud.studio.router import router as studio_router

    app.include_router(studio_router, prefix="/api/v1")
    app.include_router(meetings_router, prefix="/api/v1")
    # Inbound Recall.ai webhook — no auth dependency (Svix-signed instead).
    app.include_router(meetings_webhooks_router, prefix="/api/v1")

    # Phase 1 PR-8: register the connector bus listener so local-mode
    # CLI actions (firebase, gcp, …) get picked up by the in-process
    # runtime. In multi-tenant deployments this becomes a cross-process
    # listener once connector events cross processes; the contract is identical.
    try:
        from pocketpaw.runtime.connector_bus import register_listener

        register_listener()
    except Exception:
        import logging as _logging

        _logging.getLogger(__name__).warning(
            "connector bus listener failed to register",
            exc_info=True,
        )

    from pocketpaw_ee.cloud.file_versions.router import router as file_versions_router
    from pocketpaw_ee.cloud.files.router import router as files_router
    from pocketpaw_ee.cloud.kb.knowledge_router import router as knowledge_router

    # Pocket journal SSE stream — feeds the RippleGraphWidget (Cluster B §11).
    # Lives alongside pockets_router rather than inside it so the main pocket
    # CRUD router stays focused on documents while the stream has its own
    # lifecycle (long-lived connection, polling loop, separate error paths).
    from pocketpaw_ee.cloud.pockets.journal_stream_router import (
        router as pockets_journal_stream_router,
    )

    app.include_router(pockets_journal_stream_router, prefix="/api/v1")

    from pocketpaw_ee.cloud.decisions.router import router as decisions_router
    from pocketpaw_ee.cloud.fabric_ingest.router import router as fabric_ingest_router
    from pocketpaw_ee.cloud.growth.router import router as growth_router
    from pocketpaw_ee.cloud.growth.social.links_router import router as growth_links_router
    from pocketpaw_ee.cloud.growth.social.router import router as growth_social_router
    from pocketpaw_ee.cloud.growth.webhooks import router as growth_webhooks_router
    from pocketpaw_ee.cloud.instinct_approvals.router import router as instinct_approvals_router
    from pocketpaw_ee.cloud.kb.router import router as kb_router
    from pocketpaw_ee.cloud.leads.notifications_router import (
        router as lead_notifications_router,
    )
    from pocketpaw_ee.cloud.leads.router import router as leads_router
    from pocketpaw_ee.cloud.livekit.companion import router as companion_voice_router
    from pocketpaw_ee.cloud.livekit.router import router as livekit_router
    from pocketpaw_ee.cloud.member_day_digest.router import router as member_day_digest_router
    from pocketpaw_ee.cloud.mission_control.router import router as mission_control_router
    from pocketpaw_ee.cloud.notifications.router import router as notifications_router
    from pocketpaw_ee.cloud.outcomes.router import router as outcomes_router
    from pocketpaw_ee.cloud.push.router import router as push_router
    from pocketpaw_ee.cloud.tasks.router import router as tasks_router
    from pocketpaw_ee.cloud.uploads.router import router as uploads_router
    from pocketpaw_ee.cloud.uploads.share_router import (
        public_share_router,
        share_router,
    )
    from pocketpaw_ee.fabric.router import router as fabric_router
    from pocketpaw_ee.fleet.router import router as fleet_router
    from pocketpaw_ee.game.router import router as game_router
    from pocketpaw_ee.instinct.router import router as instinct_router
    from pocketpaw_ee.integrations.router import public_router as integrations_public_router
    from pocketpaw_ee.integrations.router import router as integrations_router
    from pocketpaw_ee.paw_bar.catalog_routes import router as paw_bar_catalog_router
    from pocketpaw_ee.paw_bar.knowledge_routes import router as paw_bar_knowledge_router
    from pocketpaw_ee.paw_bar.router import router as paw_bar_router
    from pocketpaw_ee.site_ai.router import public_router as site_ai_public_router
    from pocketpaw_ee.site_ai.router import router as site_ai_router
    from pocketpaw_ee.sites.files_router import router as site_files_router
    from pocketpaw_ee.sites.router import router as sites_router
    from pocketpaw_ee.sites.secrets_router import router as site_secrets_router

    app.include_router(kb_router, prefix="/api/v1")
    app.include_router(knowledge_router, prefix="/api/v1")
    app.include_router(uploads_router, prefix="/api/v1")
    # FL-12b public share links. ``share_router`` (POST/DELETE /files/{id}/share)
    # is owner + license gated; ``public_share_router`` (GET /share/{token}) is
    # DELIBERATELY unauthenticated — the token is the capability. Both are dark
    # unless POCKETPAW_SHARE_LINKS_ENABLED=true.
    app.include_router(share_router, prefix="/api/v1")
    app.include_router(public_share_router, prefix="/api/v1")
    app.include_router(notifications_router, prefix="/api/v1")
    # Web Push — VAPID public key + subscribe/unsubscribe (pocketpaw#1391).
    app.include_router(push_router, prefix="/api/v1")
    app.include_router(tasks_router, prefix="/api/v1")
    app.include_router(files_router, prefix="/api/v1")
    # file_versions (ART-1) — versioned file-write storage spine. Shares the
    # /files prefix with files_router (GET /files, /tree, /browse) but only
    # adds POST /files/write, PUT /files/{id}, GET /files/{id}/versions[/{vid}]
    # — no method+path collisions with the existing listing routes.
    app.include_router(file_versions_router, prefix="/api/v1")
    app.include_router(mission_control_router, prefix="/api/v1")
    app.include_router(livekit_router, prefix="/api/v1")
    # Companion voice spike: 404 unless COMPANION_VOICE is set.
    app.include_router(companion_voice_router, prefix="/api/v1")
    # Companion pet agent: onboarding create + lookup (CM-3).
    from pocketpaw_ee.cloud.companion.router import router as companion_agent_router

    app.include_router(companion_agent_router, prefix="/api/v1")
    # Pocket outcomes — GET /api/v1/outcomes count surface (RFC 05 M2b.2).
    app.include_router(outcomes_router, prefix="/api/v1")
    # Decision graph — Slice 1 ships only GET /api/v1/decisions/_ping;
    # the real REST surface (get/find/trace/downstream/timeline/explain)
    # lands in RFC 07 Slice 2.
    app.include_router(decisions_router, prefix="/api/v1")
    # Instinct approvals — RFC 03 v2 template-level approval queue
    # (Wave 3a). The dispatch wrapper persists rows when the OSS
    # ``resolve_instinct`` returns ``ESCALATE_APPROVAL``; this router
    # exposes the operator-facing read + decision surface.
    app.include_router(instinct_approvals_router, prefix="/api/v1")

    # Member-day digest — VIP Onboarding Phase B chunk 6. Gated GET
    # /api/v1/member-day-digest returns the AUTHENTICATED caller's OWN
    # structured "your day" digest (the chunk-5 service) for the intent
    # board. No member_id param — a caller can only fetch their own.
    app.include_router(member_day_digest_router, prefix="/api/v1")

    # Paw Sites — RFC 12 capture surface. Public POST /sites/{id}/capture
    # (origin-pinned + per-site signed key, no user auth — the edge Queue
    # drains here) and authed GET /sites/{id}/leads (plan-gated + RBAC +
    # workspace-scoped) for the Leads view.
    app.include_router(leads_router, prefix="/api/v1")
    # Per-site owner notifications: recipients + confirm link, per-event sinks,
    # signed site webhook, send-test. Admin-gated; the confirm link is public.
    app.include_router(lead_notifications_router, prefix="/api/v1")
    # Growth — G-1 prospect store (/growth outbound engine, first slice).
    # License-gated, workspace-scoped CRUD under /growth/prospects; cross-tenant
    # ids 404 inside the service. Later slices add ingestion, drafts, and
    # Instinct-gated sends (the dedicated ``growth`` arq queue seam lives in
    # ``growth/worker.py``).
    app.include_router(growth_router, prefix="/api/v1")
    # Growth › Social — setup wizard profile, website analysis and Blitz ideas
    # under /growth/social. Same license gate and growth.read / growth.write RBAC.
    app.include_router(growth_social_router, prefix="/api/v1")
    # Growth inbound webhooks (G-6) — POST /growth/webhooks/msg91. Mounted
    # SEPARATELY from growth_router because MSG91 is the caller: no license
    # gate, no RBAC, no RequestContext. Trust is the shared-secret HMAC in
    # ``growth/webhooks.py``, which FAILS CLOSED (bad, missing, or
    # unconfigured signature ⇒ 403) — a forged inbound reply would flip
    # ``prospect.opted_in`` and unlock business-initiated sends to a number
    # that never consented.
    app.include_router(growth_webhooks_router, prefix="/api/v1")
    # Growth › Social tracked links — GET /api/v1/go/{code}, the 302 behind the
    # link posted in the reply under each post. Public on purpose (the clicker
    # has no session): strict code pattern before any DB read, redirects only to
    # the stored URL, bare 404 otherwise, nothing about the requester stored.
    app.include_router(growth_links_router, prefix="/api/v1")
    # Sites control plane — RFC 12 Task 3.5. POST /sites/publish (compile +
    # smoke-gate + WfP deploy), GET /sites, and the custom-domain pair
    # (Cloudflare for SaaS) the Domains panel drives.
    app.include_router(sites_router, prefix="/api/v1")
    # Game worlds: wake a Pocket type="game" into a live GameWorld and run it
    # (start / beat / events / snapshot / reputation / seed_example). 503s when
    # soul_protocol.profiles.game is not importable.
    app.include_router(game_router, prefix="/api/v1")
    # Per-site secrets: names + status out, owner-only writes, values never returned.
    app.include_router(site_secrets_router, prefix="/api/v1")
    # Sites integrations: owner routes (connections, site bindings, orders) and the
    # public ones (OAuth callback, the site gateway, provider webhooks), each with
    # its own credential. See ``pocketpaw_ee.integrations.router``.
    app.include_router(integrations_router, prefix="/api/v1")
    app.include_router(integrations_public_router, prefix="/api/v1")
    # Site AI apps: owner settings/presets/budget/usage (session + sites.ai_manage).
    app.include_router(site_ai_router, prefix="/api/v1")
    # Site AI apps: the site-facing API (site gates, no session). See site_ai/chat.py.
    app.include_router(site_ai_public_router, prefix="/api/v1")
    # A project site's files (list / read / write / patch / delete) for the builder's
    # Code view; the same service functions the agent's project file tools call.
    app.include_router(site_files_router, prefix="/api/v1")

    # Model Catalog — MCG-1. License-gated, tenant-independent reads of the
    # models a self-hosted LiteLLM proxy serves: GET /catalog/models (filtered by
    # modality/provider/q/capability) and GET /catalog/models/{id}. The proxy is
    # the source of truth (read via /v1/models + /model/info, mapped to
    # ModelCatalogEntry, TTL-cached in-process); models.dev enriches logo/desc
    # best-effort. Thin adapter over ee.catalog.service.
    from pocketpaw_ee.catalog.router import router as catalog_router

    app.include_router(catalog_router, prefix="/api/v1")

    # Temporal sweeps — RFC 03 v2 Wave 3d. Read-only inspect endpoint
    # for the persisted (trigger, row) state matrix; the actual sweep
    # is driven by the in-process scheduler at
    # ``cloud._core.temporal_scheduler`` and the per-pocket dispatcher
    # at ``cloud.pockets.temporal_dispatcher``. No "sweep now" route in
    # v0 (deferred).
    from pocketpaw_ee.cloud.temporal_sweeps.router import router as temporal_sweeps_router

    app.include_router(temporal_sweeps_router, prefix="/api/v1")

    # Belt & Pulley console — the /belt develop-station read + repo-admin
    # surface (feat/belt-console-backend SC-1 + SC-2). GET/POST /belt/repos for
    # repo discovery + admin-gated add, GET /belt/runs + /belt/runs/{id} for the
    # runs read model. The apply-on-approve executor + the propose MCP server
    # live elsewhere; this is the page's read/bind surface.
    from pocketpaw_ee.cloud.belt.router import router as belt_console_router

    app.include_router(belt_console_router, prefix="/api/v1")

    # Security control plane — the /api/v1/security/* proxy to shield, the
    # same-box Go daemon that serves an egress-decision control API on a UNIX
    # socket (feat/sec-5-security-proxy SEC-5). GET decisions/stats/config,
    # PATCH config, POST decisions/{id}/resolve — every route OWNER-gated
    # (security.manage). Degrades to a typed available:false (reads) / 409
    # (writes) when shield is absent, so the /security page renders without it.
    from pocketpaw_ee.cloud.security.router import router as security_router

    app.include_router(security_router, prefix="/api/v1")

    # Agent health — the /api/v1/lens/* proxy to paw-lens (the internal trace
    # store), scoped to the caller's workspace; {"enabled": false} when unset.
    from pocketpaw_ee.cloud.lens.router import router as lens_router

    app.include_router(lens_router, prefix="/api/v1")

    # Belt MANDATES — the standing-JOB primitive (feat/belt-mandates). The
    # /belt/mandates surface: charter CRUD, patrol intake (feedback), sightings
    # read, manual shift trigger (foreman → plan gate), and the pawprints feed.
    # The plan-gate apply-on-approve executor lives in ee.cloud.mandates.executor
    # and is fired from the Instinct router's approve path on a ``belt_plan`` blob.
    from pocketpaw_ee.cloud.mandates.router import router as belt_mandates_router

    app.include_router(belt_mandates_router, prefix="/api/v1")

    # /ship managed deploys (SHIP-3, feat/ship-3-cloud-entity). The
    # workspace-scoped /api/v1/ship surface: provision a box, register + deploy
    # an app, route a domain, create a database, read logs + box health. The two
    # DELETEs PARK a teardown for approval and never execute one.
    from pocketpaw_ee.cloud.ship.router import router as ship_router

    app.include_router(ship_router, prefix="/api/v1")

    # Otherhand page snapshots (feat/other-hand-surface, Otherhand v1). One
    # route: POST /api/v1/other-hand/pages/{page_id}/snapshot writes the page's
    # PNG to a workspace-scoped scratch path and returns it. That path is how
    # the agent SEES the page — it stamps onto the next chat turn's surface meta
    # and the other_hand handler puts it in the preamble for the agent to Read,
    # because this pipeline cannot carry an image to the model any other way.
    from pocketpaw_ee.cloud.other_hand.router import router as other_hand_router

    app.include_router(other_hand_router, prefix="/api/v1")

    # Files Tab v2 — /api/v1/files/tree + /api/v1/files/browse. Mounted
    # inline (instead of via build_router's ctx_factory) so the routes can
    # use the canonical `Depends(current_active_user)` auth chain without
    # resolving fastapi-users dependencies manually from the Request.
    from typing import Any

    from fastapi import APIRouter as _APIRouter
    from fastapi import Depends as _Depends
    from fastapi import HTTPException as _HTTPException
    from fastapi import Query as _Query

    from pocketpaw_ee.cloud.auth.core import current_active_user as _current_active_user
    from pocketpaw_ee.cloud.files.abac_config import load_rules as _load_abac_rules
    from pocketpaw_ee.cloud.files.browse import browse_mount as _browse_mount
    from pocketpaw_ee.cloud.files.dto import RequestContext as _RequestContext
    from pocketpaw_ee.cloud.files.errors import FilesError as _FilesError
    from pocketpaw_ee.cloud.files.errors import MountNotFound as _MountNotFound
    from pocketpaw_ee.cloud.files.mounts_config import load_mounts as _load_mounts
    from pocketpaw_ee.cloud.files.providers.kb import KbProvider as _KbProvider
    from pocketpaw_ee.cloud.files.providers.uploads import UploadsProvider as _UploadsProvider
    from pocketpaw_ee.cloud.files.registry import ProviderRegistry as _ProviderRegistry
    from pocketpaw_ee.cloud.files.tree import CachedTreeBuilder as _CachedTreeBuilder
    from pocketpaw_ee.cloud.models.user import User as _User
    from pocketpaw_ee.cloud.uploads.mongo_store import MongoFileStore as _UploadsStore

    class _NoopKbService:
        async def list_documents(self, workspace_id: str, *, limit: int = 500):
            return []

        async def get_document(self, doc_id: str, *, workspace_id: str):
            raise KeyError(doc_id)

    _files_registry = _ProviderRegistry(configs=_load_mounts())
    _files_registry.register(_UploadsProvider(store=_UploadsStore()))
    _files_registry.register(_KbProvider(service=_NoopKbService()))
    _files_rules = _load_abac_rules()
    _files_tree_builder = _CachedTreeBuilder(registry=_files_registry, rules=_files_rules)

    def _files_ctx_from_user(user: _User) -> _RequestContext:
        role = ""
        for ws in getattr(user, "workspaces", []) or []:
            ws_id = getattr(ws, "workspace", None) or getattr(ws, "workspace_id", None)
            if ws_id == user.active_workspace:
                role = getattr(ws, "role", "") or ""
                break
        return _RequestContext(
            user_id=str(user.id),
            workspace_id=user.active_workspace,
            attributes={"role": role},
        )

    _files_v2 = _APIRouter(prefix="/files", tags=["Files"])

    @_files_v2.get("/tree")
    async def _files_get_tree(
        workspace_id: str | None = _Query(None),
        user: _User = _Depends(_current_active_user),
    ) -> dict[str, Any]:
        ctx = _files_ctx_from_user(user)
        if workspace_id is not None and workspace_id != ctx.workspace_id:
            raise _HTTPException(status_code=403, detail="files.workspace_mismatch")
        tree, warnings = await _files_tree_builder.build(ctx=ctx, collect_warnings=True)
        return {**tree.model_dump(), "warnings": warnings}

    @_files_v2.get("/browse")
    async def _files_get_browse(
        mount: str | None = _Query(None),
        path: str | None = _Query(None),
        cursor: str | None = _Query(None),
        limit: int = _Query(50, ge=1, le=500),
        workspace_id: str | None = _Query(None),
        user: _User = _Depends(_current_active_user),
    ) -> dict[str, Any]:
        ctx = _files_ctx_from_user(user)
        if workspace_id is not None and workspace_id != ctx.workspace_id:
            raise _HTTPException(status_code=403, detail="files.workspace_mismatch")
        # OSS path-shape fallback (2026-06-10). This route shadows the OSS
        # GET /files/browse?path=…, which the localFs web bridge — and through
        # it the /code IDE file tree — depends on. When no mount is given,
        # delegate to the OSS handler so both call shapes serve from one path.
        # The caller is already authenticated via current_active_user above.
        if mount is None:
            from pocketpaw.api.v1.files import browse_files as _oss_browse_files

            oss_resp = await _oss_browse_files(path=path if path is not None else "~")
            return oss_resp.model_dump()
        variables = {"workspace_id": ctx.workspace_id or ""}
        try:
            page = await _browse_mount(
                ctx=ctx,
                registry=_files_registry,
                rules=_files_rules,
                mount_path=mount,
                variables=variables,
                cursor=cursor,
                limit=limit,
                filters={},
            )
        except _MountNotFound:
            raise _HTTPException(status_code=404, detail="files.mount_not_found") from None
        except _FilesError as e:
            raise _HTTPException(status_code=e.http_status, detail=e.code) from e
        return page.model_dump()

    app.include_router(_files_v2, prefix="/api/v1")
    # paw_bar lives outside ee/cloud/ but is mounted alongside the cloud
    # routers so the admin UI (paw-enterprise /pockets/<id> Paw Bar tab) can
    # reach /api/v1/paw-bar/* without a second app setup entry point.
    app.include_router(paw_bar_router, prefix="/api/v1")
    app.include_router(paw_bar_knowledge_router, prefix="/api/v1")
    app.include_router(paw_bar_catalog_router, prefix="/api/v1")

    # Fabric / Fleet / Instinct also live outside ee/cloud/ (pocketpaw_ee.
    # {fabric,fleet,instinct}). Their logic split into the OSS core in Phase 2,
    # but the HTTP routers stay enterprise — they depend on cloud auth — so the
    # OSS core no longer mounts them. They ride along here, like paw_bar
    # above, instead of through the core's mount_v1_routers().
    app.include_router(fabric_router, prefix="/api/v1")
    # Transform surface (feat/real-pipeline-s1): author/list/run-now the
    # workspace's connector→Fabric ingest mappings. Rides next to fabric —
    # same license + plan gates, fabric.read/write per route.
    app.include_router(fabric_ingest_router, prefix="/api/v1")
    app.include_router(fleet_router, prefix="/api/v1")
    app.include_router(instinct_router, prefix="/api/v1")

    # Calendar router declares its own full prefix (/api/v1/calendar) so it
    # is mounted without an additional prefix here. See ee/calendar/router.py.
    from pocketpaw_ee.calendar import router as calendar_router

    app.include_router(calendar_router)

    # User search endpoint — used by group settings, pocket sharing
    from pocketpaw_ee.cloud.models.user import User as UserModel
    from pocketpaw_ee.cloud.shared.deps import (
        current_user,
        current_workspace_id,
        require_action_any_workspace,
    )

    # Admin perf endpoint — dumps the in-memory request-timing buffer
    # populated by ``_core.request_log.RequestLogMiddleware`` (Phase 0). The Phase 11
    # perf pass uses this to identify hot endpoints from production load
    # before optimizing. Gated on ``admin.perf`` (owner-only) — per-route
    # timing reveals traffic patterns and shouldn't be visible to every
    # admin in a workspace.
    @app.get("/api/v1/_admin/perf", tags=["Admin"])
    async def perf_report(
        _user: UserModel = Depends(require_action_any_workspace("admin.perf")),
    ) -> dict[str, Any]:
        from pocketpaw_ee.cloud._core.timing import percentiles, snapshot

        snap = snapshot()
        return {
            "endpoints": [
                {
                    "method": method,
                    "path": path,
                    "count": len(samples),
                    "p50_ms": round(percentiles(samples)[0.5], 2),
                    "p95_ms": round(percentiles(samples)[0.95], 2),
                    "p99_ms": round(percentiles(samples)[0.99], 2),
                }
                for (method, path), samples in sorted(
                    snap.items(),
                    key=lambda kv: percentiles(kv[1])[0.95],
                    reverse=True,
                )
            ],
            "total_endpoints": len(snap),
        }

    @app.get("/api/v1/users", tags=["Users"])
    async def search_users(
        search: str = "",
        limit: int = 10,
        user: UserModel = Depends(current_user),
        workspace_id: str = Depends(current_workspace_id),
    ):
        import re

        query = {"workspaces.workspace": workspace_id}
        if search:
            pattern = re.compile(re.escape(search), re.IGNORECASE)
            query["$or"] = [
                {"email": {"$regex": pattern}},
                {"full_name": {"$regex": pattern}},
            ]
        users = await UserModel.find(query).limit(limit).to_list()
        return [
            {
                "_id": str(u.id),
                "email": u.email,
                "name": u.full_name,
                "fullName": u.full_name,
                "avatar": u.avatar,
                "profilePic": u.avatar,
                "status": u.status,
            }
            for u in users
        ]

    # Serve agent avatars, and ONLY agent avatars.
    #
    # This mount used to be rooted at ~/.pocketpaw/uploads — the whole tree —
    # while its comment said "avatars". Avatars are a subdirectory, so every
    # other thing any subsystem writes under that root was served too, over a
    # prefix the auth middleware exempts: the customer "My Files" store, file
    # versions, websandbox durability, per-project build files, site
    # screenshots, agent deliverables, meeting artifacts, the thumbnail cache,
    # the remote-materialisation cache, and _idx.jsonl (an index listing id,
    # storage_key, filename, mime, size, owner_id and chat_id for every
    # OSS-path upload and agent-delivered artifact).
    #
    # Keys are uuid4 so the bulk of it was capability-based rather than
    # enumerable, but _idx.jsonl turned that subset into a list, and every URL
    # that ever leaked was a permanent unrevocable bearer token with no
    # workspace attached — it ignored the soft-delete tombstone and survived the
    # user leaving the workspace.
    #
    # The mount is now the avatars directory itself. Nothing else is reachable,
    # and _idx.jsonl stops being served without moving it (which would strand
    # the indexes on existing deployments). StaticFiles normalises "..' and
    # compares the realpath against the root, so the narrowed mount cannot be
    # walked back up.
    #
    # Agent avatars are the ONLY consumer: ee/pocketpaw_ee/cloud/agents/router.py
    # is the one place that builds a root-level "/uploads/..." URL, and it builds
    # exactly "{base}/uploads/avatars/{filename}". USER avatars are unaffected —
    # they live in the sibling ~/.pocketpaw/avatars and are served by the
    # authenticated GET /api/v1/auth/avatar/{filename}. Everything else addresses
    # bytes through /api/v1/uploads/{id}, which enforces a signed 5-minute grant.
    #
    # Gated by tests/cloud/test_uploads_mount_scope.py.
    from pathlib import Path

    from fastapi.staticfiles import StaticFiles

    avatars_dir = Path.home() / ".pocketpaw" / "uploads" / "avatars"
    avatars_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/uploads/avatars", StaticFiles(directory=str(avatars_dir)), name="uploads")

    # Paw Bar glass app (A1) — the iframe served by GET /api/v1/paw-bar/frame loads
    # pawbar.js + pawbar.css from THIS root-absolute mount. The dir is configurable
    # (PAWBAR_APP_DIR) so the built Vite/Svelte dist can be dropped in at deploy/smoke
    # time; it defaults under ~/.pocketpaw and is created empty so the mount always
    # binds (an empty dir just 404s the asset until the real bundle is copied in).
    # PAWBAR_APP_MOUNT and the dir resolver are imported from the router so the
    # mount path, the frame HTML's <script src>, and the ?v= cache-buster all read
    # the same config and can never drift. PawBarAssets adds the Cache-Control
    # policy (immutable only for the current ?v=).
    from pocketpaw_ee.paw_bar.router import PAWBAR_APP_MOUNT, PawBarAssets, pawbar_app_dir

    pawbar_dir = pawbar_app_dir()
    pawbar_dir.mkdir(parents=True, exist_ok=True)
    app.mount(
        PAWBAR_APP_MOUNT,
        PawBarAssets(directory=str(pawbar_dir)),
        name="pawbar-app",
    )

    # Mount WebSocket at root path (not under /api/v1 prefix)
    # so frontend can connect to ws://host/ws/cloud?token=...
    from pocketpaw_ee.cloud.chat.router import websocket_endpoint

    app.add_api_websocket_route("/ws/cloud", websocket_endpoint)

    # Web Cursor terminal WS (WC-3) — one PTY-over-WS shell per session, bound to
    # the owning sandbox's Daytona VM. Mounted at root (not /api/v1) so the SPA
    # connects to ws://host/ws/websandbox/<row_id>?token=<ws_ticket>.
    from pocketpaw_ee.cloud.websandbox.ws import terminal_websocket_endpoint

    app.add_api_websocket_route("/ws/websandbox/{row_id}", terminal_websocket_endpoint)

    # License endpoint (no auth)
    @app.get("/api/v1/license", tags=["License"])
    async def license_info():
        return get_license_info()

    # Register cross-domain event handlers + agent bridge
    from pocketpaw_ee.cloud.shared.event_handlers import register_event_handlers

    register_event_handlers()

    from pocketpaw_ee.cloud.shared.agent_bridge import register_agent_bridge

    register_agent_bridge()

    # Wire the /growth discovery cron's research loop. Until this call the
    # seam is empty and the sweep is a deliberate no-op — see
    # ``growth/discovery.py``. The agent itself still has to be seeded per
    # workspace; a workspace without it stays idle rather than failing.
    from pocketpaw_ee.cloud.growth.discovery import set_production_research_fn
    from pocketpaw_ee.cloud.growth.researcher import (
        agent_prospect_research,
        agent_research,
        set_production_prospect_research_fn,
    )
    from pocketpaw_ee.cloud.growth.writer import agent_write_drafts, set_production_writer_fn

    set_production_research_fn(agent_research)
    set_production_prospect_research_fn(agent_prospect_research)
    set_production_writer_fn(agent_write_drafts)

    from pocketpaw_ee.cloud.growth.social.analyst import (
        agent_analyze,
        set_production_analyze_fn,
    )
    from pocketpaw_ee.cloud.growth.social.changes import (
        github_changes,
        set_production_changes_fn,
    )
    from pocketpaw_ee.cloud.growth.social.ideas import (
        agent_generate_ideas,
        agent_make_media,
        set_production_ideas_fn,
        set_production_media_fn,
    )

    set_production_analyze_fn(agent_analyze)
    set_production_ideas_fn(agent_generate_ideas)
    set_production_changes_fn(github_changes)
    set_production_media_fn(agent_make_media)

    from pocketpaw_ee.cloud.growth.social.replies import (
        agent_draft_replies,
        set_production_reply_draft_fn,
    )

    set_production_reply_draft_fn(agent_draft_replies)

    from pocketpaw_ee.cloud.growth.social.learnings import (
        agent_propose_learnings,
        set_production_learnings_fn,
    )

    set_production_learnings_fn(agent_propose_learnings)

    from pocketpaw_ee.cloud.growth.social.memes import (
        agent_draw_character,
        agent_make_meme,
        set_production_character_fn,
        set_production_meme_fn,
    )

    set_production_character_fn(agent_draw_character)
    set_production_meme_fn(agent_make_meme)

    from pocketpaw_ee.cloud.growth.social.pulse import (
        agent_build_pulse,
        agent_prospect_signals,
        set_production_pulse_fn,
        set_production_signals_fn,
    )

    set_production_pulse_fn(agent_build_pulse)
    set_production_signals_fn(agent_prospect_signals)

    # NOTE: Composio is wired per-backend via ``pocketpaw_ee.cloud.composio.providers``
    # — each agent backend (claude_sdk, openai_agents, google_adk,
    # deep_agents) calls ``build_tools_for_backend()`` in its own tool-build
    # path to fetch Composio tools using the official provider package for
    # that SDK. No cloud-bootstrap registration is needed.

    # Initialise the realtime EventBus eagerly, at MOUNT time rather than at
    # startup. It only sets module-level singletons (bus + resolver) with no
    # async work, and doing it here means a service that calls ``emit(...)``
    # between mount and startup does not fail with "EventBus not initialized".
    #
    # This used to be the workaround for the bug ``_install_cloud_lifespan`` now
    # fixes: startup handlers registered here never fired, so anything that had
    # to happen at boot had to happen at mount instead. The hooks below DO run
    # now, but this stays eager because "before any request" is a stronger
    # guarantee than "at startup" and costs nothing.
    init_realtime()

    # Register built-in workspace jobs (pp#1459) into the process-wide job
    # registry. Must run AFTER ``init_realtime`` so a job's writeback emit has
    # a bus to publish onto — same lifecycle ordering as the listeners below.
    from pocketpaw_ee.cloud.jobs.builtin import register_builtins

    register_builtins()

    # Discover + register WORKSPACE-CUSTOM jobs declared by installed packages
    # under the ``pocketpaw.jobs`` entry-point group (the SAFE plugin path — no
    # runtime import of user-supplied code, just installed-package metadata).
    # Runs AFTER ``register_builtins()`` so a custom job may overwrite a built-in
    # of the same name (last-writer-wins). Degrades to a no-op when no custom job
    # package is installed — same as the OSS core's optional-provider discovery.
    from pocketpaw_ee.cloud.jobs.plugins import load_entrypoint_jobs

    load_entrypoint_jobs()

    # Bridge ``AuditLogger`` (JSONL) writes into ``AuditStore`` (SQLite).
    # Cloud writers across the EE codebase (pockets/action_executor,
    # pockets/source_executor, pockets/service, skills/service,
    # agent/pocket_router) all call ``get_audit_logger().log(...)``, but the
    # ``GET /api/v1/audit`` reader (``ee.cloud.audit.service``) reads from
    # ``get_audit_store()`` — a totally separate sink. Without this bridge
    # the reader returned 0 rows for every query (#1202). Idempotent via a
    # module-level flag so re-mounting (tests) does not double-mirror.
    from pocketpaw_ee.cloud.audit.listeners import register_audit_bridge

    register_audit_bridge()

    # Register in-process bus subscribers (Stage 1.B "Files as Knowledge").
    # The FileReady listener drives KB indexing for every workspace upload.
    # Must run after ``init_realtime`` because subscriptions go on the
    # singleton bus that init_realtime installs.
    from pocketpaw_ee.cloud.uploads.listeners import register_upload_listeners

    register_upload_listeners()

    # Discover index (DS-1): register the built-in sources (site templates) and
    # keep listings in sync with site-template events. Same constraint as the
    # upload listeners: subscribe AFTER init_realtime installed the bus.
    from pocketpaw_ee.cloud.discover.listeners import register_discover_listeners
    from pocketpaw_ee.cloud.discover.sources import register_builtin_sources

    register_builtin_sources()
    register_discover_listeners()

    # Pocket outcomes ledger subscriber (RFC 05 M2b.2). Appends every
    # ``pocket.outcome`` event to its workspace-scoped JSONL ledger so
    # ``GET /api/v1/outcomes`` can count business outcomes. Same
    # constraint as the upload listeners — subscribe AFTER init_realtime
    # installed the singleton bus.
    from pocketpaw_ee.cloud._core.realtime.bus import get_bus as _get_bus
    from pocketpaw_ee.cloud.outcomes import service as _outcomes_service

    _get_bus().subscribe("pocket.outcome", _outcomes_service.record_outcome)

    # Decision graph projection (RFC 07 Slice 1 + RFC 09 Slice 1b).
    # Lazy-init the singleton DecisionGraph + projection so
    # `GET /api/v1/decisions/_ping` and the in-process Python API
    # (`get_decision_graph()`) work from process start. Pass
    # `rebuild_from_journal=True` so a cold process boot folds any
    # pre-existing chain events the journal already holds (RFC 09
    # Slice 1b § "Bootstrap replay verification"). Warm restarts skip
    # the replay because the projection's cursor is persisted in
    # decisions.db.
    from pocketpaw_ee.cloud.decisions.service import init_decisions_projection

    init_decisions_projection(rebuild_from_journal=True)

    # ---- Lifespan hooks -------------------------------------------------
    # Collected here and run from the composed lifespan installed at the end of
    # this function. They used to be ``@app.on_event("startup"/"shutdown")``,
    # which Starlette drops on the floor for any app built with ``lifespan=`` --
    # which is both of ours. See ``_install_cloud_lifespan``.
    _startup_hooks: list[Callable[[], Awaitable[None]]] = []
    _shutdown_hooks: list[Callable[[], Awaitable[None]]] = []

    def on_startup(fn: Callable[[], Awaitable[None]]) -> Callable[[], Awaitable[None]]:
        _startup_hooks.append(fn)
        return fn

    def on_shutdown(fn: Callable[[], Awaitable[None]]) -> Callable[[], Awaitable[None]]:
        _shutdown_hooks.append(fn)
        return fn

    # Every scheduled background loop below starts through ``leased``: with the
    # multi-worker switch (POCKETPAW_REALTIME_BUS=redis-streams) only the process
    # holding the loop's Redis lease runs it; otherwise it starts as before.
    from pocketpaw_ee.cloud._core.lease import leased

    # Cross-process socket broadcast (POCKETPAW_REALTIME_BUS=redis-streams).
    # Joins this process's own consumer group at startup and destroys it on a
    # clean shutdown; a crashed process's group is reaped by its siblings.
    # The presence registry heartbeats this process's sockets into Redis so
    # the other processes can see them (``_core/realtime/presence.py``).
    from pocketpaw_ee.cloud._core.realtime import broadcast as _realtime_broadcast
    from pocketpaw_ee.cloud._core.realtime import presence as _realtime_presence

    _wire_oss_cache_invalidation()

    if _realtime_broadcast.is_enabled():

        @on_startup
        async def _start_realtime_broadcast() -> None:
            await _realtime_broadcast.start()
            await _realtime_presence.start()

        @on_shutdown
        async def _stop_realtime_broadcast() -> None:
            await _realtime_presence.stop()
            await _realtime_broadcast.stop()

    # Decision-graph reconciler + abandon-path sweeper (RFC 09 Slice 4).
    #
    # The reconciler is a 60s background loop that drains the journal
    # from the projection's cursor and replays any chain events the
    # hot-path co-location missed. The sweeper is an hourly background
    # loop that closes Decision chains for parked Instinct Actions older
    # than the configurable TTL (default 30 days). Both are gated on
    # the same scheduler env flag the daily-snapshot scheduler uses so
    # test runs do not spawn background loops that outlive the test.
    # Production deployments set ``POCKETPAW_CLOUD_SCHEDULER_ENABLED=
    # true`` to flip them on.
    import os as _os_slice4_decisions

    if _os_slice4_decisions.environ.get("POCKETPAW_CLOUD_SCHEDULER_ENABLED", "").lower() == "true":
        from pocketpaw_ee.cloud.decisions._action_sweeper import (
            start_action_sweeper,
            stop_action_sweeper,
        )
        from pocketpaw_ee.cloud.decisions.reconciler import (
            start_reconciler,
            stop_reconciler,
        )

        # One runner per HOST, not per cluster: both write this host's own
        # ~/.soul/decisions.db and journal.db.
        _decisions_reconciler = leased(
            "decisions_reconciler",
            lambda: start_reconciler(app),
            lambda: stop_reconciler(app),
            per_host=True,
        )
        _decisions_sweeper = leased(
            "decisions_sweeper",
            lambda: start_action_sweeper(app),
            lambda: stop_action_sweeper(app),
            per_host=True,
        )

        @on_startup
        async def _start_decisions_reconciler() -> None:
            await _decisions_reconciler.start()

        @on_shutdown
        async def _stop_decisions_reconciler() -> None:
            await _decisions_reconciler.stop()

        @on_startup
        async def _start_decisions_sweeper() -> None:
            await _decisions_sweeper.start()

        @on_shutdown
        async def _stop_decisions_sweeper() -> None:
            await _decisions_sweeper.stop()

    # Tasks → notifications fan-out. When a Task is proposed to a human
    # assignee, drop an in-app notification so they see it even without
    # Mission Control open. Agent assignees skip this path — they pick
    # up work via the claim flow.
    from pocketpaw_ee.cloud.tasks.listeners import register_task_listeners

    register_task_listeners()

    # Planner — when a plan is generated, auto-execute unblocked tasks

    # Meeting bridges — meeting.* events → in-app notifications, and
    # calendar.event.created → auto-create a recall-source Meeting when
    # the calendar event carries a Zoom/Meet URL. Source-agnostic on
    # the notification side (LiveKit meetings get notifications too when
    # they emit meeting.scheduled).
    from pocketpaw_ee.cloud.meetings.bridges.calendar import (
        register_meeting_calendar_listeners,
    )
    from pocketpaw_ee.cloud.meetings.bridges.notifications import (
        register_meeting_notification_listeners,
    )

    register_meeting_notification_listeners()
    register_meeting_calendar_listeners()

    # Leads bridge — lead.captured → an in-app notification for the workspace
    # owner/admins. A form submitted on a published Paw Site used to be silent
    # (the Leads view polled and nobody was told); this is the first link in the
    # site-lead → outreach funnel.
    from pocketpaw_ee.cloud.leads.bridges.notifications import (
        register_lead_notification_listeners,
    )

    register_lead_notification_listeners()

    # OSS operational alerts → workspace bell (T-10). The OSS AlertManager
    # publishes SystemEvent(event_type="alert") on the in-process pocketpaw
    # MessageBus (budget_exhausted / error_spike / channel_disconnect / …);
    # without this bridge those events die in the OSS ring buffer and never
    # become Notification rows — no bell, no Slack/webhook delivery. The
    # bridge fans each alert to the DEFAULT (first-created / operator)
    # workspace's admins only — instance-scoped alerts have no tenant
    # attribution, see notifications/bridges/alerts.py for the full
    # workspace-resolution rationale. Subscribes on the OSS bus (not the
    # realtime EventBus), the same seam the session-title listener uses,
    # so it has no init_realtime ordering constraint — kept with the other
    # bridge registrations for locality.
    from pocketpaw_ee.cloud.notifications.bridges.alerts import (
        register_alert_notification_listeners,
    )

    register_alert_notification_listeners()

    # Instinct-approval bridge (T-5) — instinct.approval.created → a PERSISTED
    # in-app notification for the workspace owner + admins, so a decision that
    # authorises a whole class of future writes reaches an owner who was
    # offline when it was requested. Distinct from the push listener below,
    # which notifies the REQUESTER over web-push/WS and persists nothing.
    # Pinned by tests/cloud/test_instinct_approvals_governance.py — deleting
    # this call fails that test rather than silently unwiring the bridge.
    from pocketpaw_ee.cloud.instinct_approvals.bridges.notifications import (
        register_instinct_approval_notification_listeners,
    )

    register_instinct_approval_notification_listeners()

    # Push notifications fan-out (#1393) — ``notification.new`` (every
    # persisted notification, so the OS surface can't drift from the bell)
    # plus ``agent.stream_end`` (the one product event that persists no
    # notification row) → ``dispatch.notify``, which forks WS-vs-Web-Push so a
    # user with both the desktop app and a browser tab open is notified exactly
    # once. Same constraint as every other bus subscriber: register AFTER
    # init_realtime installed the singleton bus.
    from pocketpaw_ee.cloud.push.listeners import register_push_event_listeners

    register_push_event_listeners()

    # In-process daily-snapshot scheduler — opt-in via env var.
    #
    # Default OFF in tests + dev (each pytest run would otherwise spawn a
    # background loop that outlives the test). Production deployments set
    # ``POCKETPAW_CLOUD_SCHEDULER_ENABLED=true`` to flip it on. Hosts that
    # prefer external cron / Kubernetes CronJob / Celery beat (see the
    # ``ee.cloud.cycles.snapshot_job`` docstring) leave the flag unset
    # and dispatch the same ``snapshot_all_active`` callable from their
    # platform scheduler.
    import os as _os

    if _os.environ.get("POCKETPAW_CLOUD_SCHEDULER_ENABLED", "").lower() == "true":
        from pocketpaw_ee.cloud.cycles.scheduler import (
            start_in_process_scheduler,
            stop_in_process_scheduler,
        )

        _cycle_scheduler = leased(
            "cycle_scheduler",
            lambda: start_in_process_scheduler(app),
            lambda: stop_in_process_scheduler(app),
        )

        @on_startup
        async def _start_cycle_scheduler() -> None:
            await _cycle_scheduler.start()

        @on_shutdown
        async def _stop_cycle_scheduler() -> None:
            await _cycle_scheduler.stop()

    # Per-user member-ingest sweep (VIP Onboarding Phase B). Every 5 minutes
    # (POCKETPAW_MEMBER_INGEST_INTERVAL_SECONDS override) it backfills/
    # incrementally syncs each consented member's Gmail + Calendar into their
    # private ``user:{member_id}`` KB scope. Same scheduler gate as the
    # cycle/decisions loops so pytest runs never spawn a background loop that
    # outlives the test; production sets POCKETPAW_CLOUD_SCHEDULER_ENABLED=true.
    if _os.environ.get("POCKETPAW_CLOUD_SCHEDULER_ENABLED", "").lower() == "true":
        from pocketpaw_ee.cloud.member_ingest.scheduler import (
            start_member_ingest,
            stop_member_ingest,
        )

        _member_ingest = leased(
            "member_ingest", lambda: start_member_ingest(app), lambda: stop_member_ingest(app)
        )

        @on_startup
        async def _start_member_ingest() -> None:
            await _member_ingest.start()

        @on_shutdown
        async def _stop_member_ingest() -> None:
            await _member_ingest.stop()

    # Generic Firestore→Fabric ingest sweep. Every 5 minutes
    # (POCKETPAW_FABRIC_INGEST_INTERVAL_SECONDS override) it mirrors each
    # workspace's configured Firestore collections into Fabric objects (backfill
    # on first sight of a source, incremental thereafter). The per-deployment
    # mapping lives in FabricIngestConfig; nothing domain-specific is in code.
    # Same scheduler gate as the cycle/decisions/member-ingest loops so pytest
    # runs never spawn a background loop that outlives the test; production sets
    # POCKETPAW_CLOUD_SCHEDULER_ENABLED=true.
    if _os.environ.get("POCKETPAW_CLOUD_SCHEDULER_ENABLED", "").lower() == "true":
        from pocketpaw_ee.cloud.fabric_ingest.scheduler import (
            start_fabric_ingest,
            stop_fabric_ingest,
        )

        _fabric_ingest = leased(
            "fabric_ingest", lambda: start_fabric_ingest(app), lambda: stop_fabric_ingest(app)
        )

        @on_startup
        async def _start_fabric_ingest() -> None:
            await _fabric_ingest.start()

        @on_shutdown
        async def _stop_fabric_ingest() -> None:
            await _fabric_ingest.stop()

    # Web Cursor idle-TTL reaper (WC-2, feat/websandbox-vm-provision). Every
    # ~5 minutes (POCKETPAW_WEBSANDBOX_REAP_INTERVAL_SECONDS) it reclaims
    # dropped browser-IDE sandboxes: rows in ``ready``/``opening`` whose
    # ``updated_at`` is older than the idle TTL
    # (POCKETPAW_WEBSANDBOX_IDLE_TTL_SECONDS, default 1800) get their Daytona VM
    # stopped+deleted and the row marked ``reaped``. Same scheduler gate as the
    # cycle/decisions/ingest loops so pytest runs never spawn a background loop
    # that outlives the test; production sets POCKETPAW_CLOUD_SCHEDULER_ENABLED=
    # true. ``start_websandbox_reaper`` also honors its own
    # POCKETPAW_WEBSANDBOX_REAPER_ENABLED off-switch (default true).
    if _os.environ.get("POCKETPAW_CLOUD_SCHEDULER_ENABLED", "").lower() == "true":
        from pocketpaw_ee.cloud.websandbox.provision import (
            start_websandbox_reaper,
            stop_websandbox_reaper,
        )

        _websandbox_reaper = leased(
            "websandbox_reaper",
            lambda: start_websandbox_reaper(app),
            lambda: stop_websandbox_reaper(app),
        )

        @on_startup
        async def _start_websandbox_reaper() -> None:
            await _websandbox_reaper.start()

        @on_shutdown
        async def _stop_websandbox_reaper() -> None:
            await _websandbox_reaper.stop()

    # Discover reindex (DS-1 hardening). Every 30 minutes it re-syncs the public
    # Discover index from site templates: repairs a missed or failed event sync
    # and refreshes ``live_url`` (sites emit no rename / unpublish / delete
    # events). Same scheduler gate and lease as the loops above.
    if _os.environ.get("POCKETPAW_CLOUD_SCHEDULER_ENABLED", "").lower() == "true":
        from pocketpaw_ee.cloud.discover.listeners import (
            start_discover_reindex,
            stop_discover_reindex,
        )

        _discover_reindex = leased(
            "discover_reindex",
            lambda: start_discover_reindex(app),
            lambda: stop_discover_reindex(app),
        )

        @on_startup
        async def _start_discover_reindex() -> None:
            await _discover_reindex.start()

        @on_shutdown
        async def _stop_discover_reindex() -> None:
            await _discover_reindex.stop()

    else:
        # No scheduler: one fire-and-forget backfill pass at startup, so
        # templates that were public before this deploy still get listed. Not
        # leased: the pass is idempotent, so several processes running it is
        # harmless. The hook returns at once (off the startup critical path).
        from pocketpaw_ee.cloud.discover.listeners import (
            start_discover_backfill,
            stop_discover_backfill,
        )

        @on_startup
        async def _start_discover_backfill() -> None:
            await start_discover_backfill(app)

        @on_shutdown
        async def _stop_discover_backfill() -> None:
            await stop_discover_backfill(app)

    # Mandate autopilot reconciler (feat/belt-autopilot). The persisted
    # ``MandateDoc.autopilot.on`` flag is the source of truth for whether a
    # mandate's autopilot SHOULD run; the background loop itself is
    # process-local. At startup the reconciler re-derives the loops from the
    # persisted flags (run_immediate=False — a boot never storms a cycle per
    # mandate; the first cycle lands after the normal interval). At shutdown
    # every registered loop is cancelled + awaited so the process exits without
    # orphaned tasks. Same scheduler gate as the cycle/decisions loops so pytest
    # runs never spawn a background loop that outlives the test.
    if _os.environ.get("POCKETPAW_CLOUD_SCHEDULER_ENABLED", "").lower() == "true":
        from pocketpaw_ee.cloud.mandates.autopilot import autopilot_singleton

        # The holder runs every mandate's loop; a toggle handled on another
        # process reaches it through the ``mandate.autopilot`` invalidation.
        _mandate_autopilot = autopilot_singleton()

        @on_startup
        async def _start_mandate_autopilot() -> None:
            await _mandate_autopilot.start()

        @on_shutdown
        async def _stop_mandate_autopilot() -> None:
            await _mandate_autopilot.stop()

    # Mandate cadence scheduler: one sweeper loop that fires
    # ``service.trigger_shift`` for each ACTIVE mandate whose charter cadence is
    # DUE (daily, weekly, continuous; manual never). It starts with every other
    # background loop under POCKETPAW_CLOUD_SCHEDULER_ENABLED, or ALONE under
    # POCKETPAW_MANDATE_SCHEDULER_ENABLED, so a Belt host can run unattended
    # shifts without turning on the ingest/cycle loops. pytest sets neither, so
    # no test spawns a loop that outlives it. Reconcile starts with
    # run_immediate=False (a boot never storms a tick).
    if (
        _os.environ.get("POCKETPAW_CLOUD_SCHEDULER_ENABLED", "").lower() == "true"
        or _os.environ.get("POCKETPAW_MANDATE_SCHEDULER_ENABLED", "").lower() == "true"
    ):
        from pocketpaw_ee.cloud.mandates.scheduler import (
            reconcile_scheduler,
            shutdown_scheduler,
        )

        _mandate_scheduler = leased("mandate_scheduler", reconcile_scheduler, shutdown_scheduler)

        @on_startup
        async def _start_mandate_scheduler() -> None:
            await _mandate_scheduler.start()

        @on_shutdown
        async def _stop_mandate_scheduler() -> None:
            await _mandate_scheduler.stop()

    # Craft factory: the headless develop station (system claude CLI). Off unless
    # POCKETPAW_MANDATE_DISPATCHER=headless and POCKETPAW_FACTORY_DEVELOP=claude;
    # NOT behind the scheduler gate, because plan approvals dispatch on any host.
    # A startup hook, not a mount-time call: it must run after Mongo is open so
    # its multi-tenant refusal (is_multi_tenant_cloud) sees the real signal.
    from pocketpaw_ee.cloud.belt.develop_station import wire_from_env as _wire_factory_develop

    @on_startup
    async def _start_factory_develop() -> None:
        _wire_factory_develop()

    # Mission Control activity buffer — per-workspace ring buffer fed by
    # agent.* bus events. Same constraint as the upload listeners: subscribe
    # AFTER init_realtime installed the singleton bus.
    from pocketpaw_ee.cloud.activity.buffer import register_activity_listeners

    register_activity_listeners()

    # Start/stop agent pool with app lifecycle.
    #
    # Chat persistence: the cloud ``/agent`` HTTP path writes through the
    # ``persist_*_for_scope`` helpers (chat/runs) with an explicit
    # ``workspace_id``. ``MongoMemoryStore.save`` is the writer for the
    # OSS-bus / dashboard-WebSocket path — it writes the message row,
    # auto-creates/touches the linked Session, and receives attachments via
    # ``InboundMessage.metadata["attachments"]``. The old
    # ``ee.cloud.shared.chat_persistence`` bus subscriber was removed because
    # it dual-wrote every turn.
    @on_startup
    async def _start_agent_pool():
        from pocketpaw.agents.pool import get_agent_pool

        await get_agent_pool().start()

    @on_shutdown
    async def _stop_agent_pool():
        from pocketpaw.agents.pool import get_agent_pool

        await get_agent_pool().stop()

    # Defence-in-depth drain. ``dashboard_lifecycle.shutdown_event`` also
    # drains, with a bound; this one covers a host that mounts the cloud without
    # going through that lifecycle. ``drain()`` is idempotent, so a second call
    # on an already-drained executor returns immediately.
    @on_shutdown
    async def _drain_chat_runs() -> None:
        from pocketpaw_ee.cloud.chat.runs.executor import InProcessExecutor, get_executor

        executor = get_executor()
        if isinstance(executor, InProcessExecutor):
            await executor.drain()

    # Background LiteLLM work (tenant-key mints from workspace create, post-run
    # spend ingests) is held in module sets; give it a bounded chance to finish
    # before the loop closes. Registered last, so it runs first on shutdown.
    @on_shutdown
    async def _drain_llm_provisioning_tasks() -> None:
        await _drain_llm_provisioning()

    # Install LAST: the closure captures the lists, so every hook above has to
    # be in them before this runs.
    _install_cloud_lifespan(app, _startup_hooks, _shutdown_hooks)
