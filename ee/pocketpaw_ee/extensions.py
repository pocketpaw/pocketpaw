"""Entry-point provider classes for the OSS-EE extension surfaces.

Core (`pocketpaw`) defines the Protocols in `pocketpaw.extensions` and discovers
implementations via `importlib.metadata.entry_points`; the entry-points that
point at these classes are declared in `pyproject.toml`. This module collects
every `pocketpaw_ee` provider in one place: the cloud event bus, embeddings,
Mongo memory backend, capabilities, auth, routes (`mount_cloud`), the
lifecycle hook, storage, models, the pocket writer, the connector state store,
Composio tools, the per-workspace store bridge (delegating to the OSS
`build_workspace_store` so the path allowlist stays in OSS), the agent extension
(including the per-tenant agent cwd jail, which fails closed in cloud), and one
`pocketpaw.mcp_servers` provider per in-process MCP server the
claude_agent_sdk cloud backend gets (each class docstring says what it exposes
and whether it is ambient, opt-in or surface-scoped).

Heavy `pocketpaw_ee` imports happen lazily inside methods, so loading this
module (which the registry does on first access) stays cheap and cycle-free.

`CloudLifecycleHook.on_startup` opens the cloud DB, seeds admin/workspace and
the default + code agents, fires a one-shot Fabric read-model backfill, then
starts the loops that cannot wait for `mount_cloud`'s lifespan: meeting-job
recovery, the pocket refresh scheduler, the temporal sweep, the 5-minute
sweeper (`_sweeps`, incl. partner tiers), the xproc consumer, local-site
re-serve and the dev-server reaper; with several web processes the scheduled
ones run under a Redis lease. `on_shutdown` stops them and closes the arq pool
and Redis clients. `CloudAuthProvider.redeem_dashboard_ws_ticket` lets the OSS
dashboard socket redeem a first-frame ws_ticket without importing EE.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import suppress
from typing import Any

_run_sweeper_logger = logging.getLogger(__name__)

# Heartbeat cadence for the sweep loop below. 300s is the historical value and
# stays the default; it was hardcoded, while every sibling sweeper in the
# codebase (fabric_ingest, mandates, decisions) already reads its interval from
# env. Made configurable for the same reason they are: this loop is the ONLY
# thing between a finished run and a visible charge, so an operator tuning
# billing latency should not have to edit source.
#
# The floor is deliberate. Each tick queries unbilled runs, iterates every
# provisioned tenant and, in the LiteLLM cutover modes, calls the proxy admin API
# once per tenant. A one-second interval would hammer the proxy rather than speed
# anything up, so a lower value is clamped and logged rather than honoured.
_DEFAULT_SWEEP_INTERVAL_SECONDS = 300
_MIN_SWEEP_INTERVAL_SECONDS = 30
_ENV_SWEEP_INTERVAL = "POCKETPAW_SWEEPER_INTERVAL_SECONDS"


def _sweep_interval_seconds() -> int:
    """Read the sweep cadence from env, default 300s, floored at 30s."""
    raw = os.environ.get(_ENV_SWEEP_INTERVAL, "").strip()
    if not raw:
        return _DEFAULT_SWEEP_INTERVAL_SECONDS
    try:
        value = int(raw)
    except ValueError:
        _run_sweeper_logger.warning(
            "%s=%r is not an int — falling back to %ds",
            _ENV_SWEEP_INTERVAL,
            raw,
            _DEFAULT_SWEEP_INTERVAL_SECONDS,
        )
        return _DEFAULT_SWEEP_INTERVAL_SECONDS
    if value < _MIN_SWEEP_INTERVAL_SECONDS:
        _run_sweeper_logger.warning(
            "%s=%d is below the %ds floor — clamping. Each tick hits the proxy "
            "admin API once per provisioned tenant.",
            _ENV_SWEEP_INTERVAL,
            value,
            _MIN_SWEEP_INTERVAL_SECONDS,
        )
        return _MIN_SWEEP_INTERVAL_SECONDS
    return value


_sweeper_task: asyncio.Task[None] | None = None
_xproc_consumer_task: asyncio.Task[None] | None = None
# CN-6: held so the one-shot Fabric read-model backfill isn't GC'd mid-run.
_fabric_read_model_task: asyncio.Task[None] | None = None
# With several web processes (POCKETPAW_REALTIME_BUS=redis-streams) the sweeps
# run on one process per cluster, and the jail GC on one process per HOST since
# it reclaims local disk. ``None`` means no lease: this process runs them all.
_sweep_lease: Any = None
_jail_lease: Any = None


def _sweeps() -> tuple[list[Any], list[Any]]:
    """(cluster-wide sweeps, per-host sweeps), in run order.

    Each runs in its own try, so one failing cannot suppress the rest:
    - ``sweep_stale_runs``: interrupt queued/running runs that stopped beating.
    - ``sweep_unbilled_runs``: BC-3 metering of newly-terminal runs (self-gated
      off in the WU-F ``live`` cutover mode).
    - ``run_cutover_sweep``: WU-F per-tenant LiteLLM spend (off/shadow/live).
    - ``sweep_pending_sites``: log paid sites stuck pending (visibility only).
    - ``sweep_site_renewals``: charge wallet-paid site plans that came due; an
      unaffordable site drops to the free floor and stays live. Also releases
      plan-carried sites past the workspace's current site allowance.
    - ``sweep_partner_tiers``: PH-15 monthly Paw Partners tier review (lowers a
      tier the active sold sites no longer earn); acts once per partner per month.
      After the renewals, so a site that just lapsed no longer counts.
    - ``sweep_subscription_grace``: M5 dunning, revoke plans held past grace.
    - ``sweep_draft_workers``: retry pending site-draft cleanups, reap draft Workers
      idle past their TTL, delete unregistered ``paw-draft-*`` scripts (no-op unless
      PAW_SITES_DRAFT_WORKERS is on).
    - ``sweep_do_usage``: daily Durable Object usage per site from Cloudflare GraphQL
      analytics; flips ``do_throttled`` past the plan's ceiling. Fails open; at most
      once an interval; no-op unless PAW_SITES_DURABLE_OBJECTS is on.
    - ``sweep_slug_redirects``: delete the redirect Worker of a renamed site's old
      address once its 30-day hold ends, freeing the name.
    - ``sweep_do_teardowns``: retry DO teardowns a site delete could not finish, with
      backoff, then hand them to an operator (same flag).
    - ``sweep_expired_holds``: release site AI budget holds whose call died.
    - ``backfill_tenant_keys`` (tick only): mint LiteLLM tenant keys for up to 50
      live workspaces with none, since workspace create never retries a failed
      mint. Skipped on the boot pass, where a down proxy would hold startup.
    - ``sweep_agent_jails`` (per host): ART-3 TTL/LRU GC of idle agent jails,
      never one backing a queued/running run.
    """
    from pocketpaw_ee.cloud.agent_jail_gc import sweep_agent_jails
    from pocketpaw_ee.cloud.billing.service import sweep_subscription_grace
    from pocketpaw_ee.cloud.chat.runs.sweeper import sweep_stale_runs
    from pocketpaw_ee.cloud.llm_provisioning.cutover_sweeper import run_cutover_sweep
    from pocketpaw_ee.cloud.llm_provisioning.service import backfill_tenant_keys
    from pocketpaw_ee.cloud.metering.sweeper import sweep_unbilled_runs
    from pocketpaw_ee.cloud.partners.service import sweep_partner_tiers
    from pocketpaw_ee.site_ai.budget import sweep_expired_holds
    from pocketpaw_ee.sites.do_metering import sweep_do_teardowns, sweep_do_usage
    from pocketpaw_ee.sites.draft_worker import sweep_draft_workers
    from pocketpaw_ee.sites.pending_sweeper import sweep_pending_sites
    from pocketpaw_ee.sites.renewal_sweeper import sweep_site_renewals
    from pocketpaw_ee.sites.slug_redirect import sweep_slug_redirects

    cluster = [
        sweep_stale_runs,
        sweep_unbilled_runs,
        run_cutover_sweep,
        sweep_pending_sites,
        sweep_site_renewals,
        sweep_partner_tiers,
        sweep_subscription_grace,
        sweep_draft_workers,
        sweep_do_usage,
        sweep_slug_redirects,
        sweep_do_teardowns,
        sweep_expired_holds,
        backfill_tenant_keys,
    ]
    return cluster, [sweep_agent_jails]


# Sweeps that only run on the interval, never on the boot pass.
_TICK_ONLY_SWEEPS = frozenset({"backfill_tenant_keys"})


async def _run_sweeps(*, boot: bool = False) -> None:
    from pocketpaw_ee.cloud._core.lease import may_run
    from pocketpaw_ee.cloud._core.periodic import sweep_tick

    cluster, per_host = _sweeps()
    interval = _sweep_interval_seconds()
    for lease, fns in ((_sweep_lease, cluster), (_jail_lease, per_host)):
        if not may_run(lease):
            continue
        for fn in fns:
            if boot and fn.__name__ in _TICK_ONLY_SWEEPS:
                continue
            try:
                async with sweep_tick(fn.__name__, interval):
                    await fn()
            except Exception:
                _run_sweeper_logger.exception("%s tick failed", fn.__name__)


async def _sweeper_loop() -> None:
    interval = _sweep_interval_seconds()
    _run_sweeper_logger.info("sweeper loop started (interval=%ds)", interval)
    while True:
        await asyncio.sleep(interval)
        await _run_sweeps()


async def start_run_sweeper() -> None:
    """Sweep once on boot (catching what the prior process left: orphaned runs,
    unbilled runs, renewals and grace deadlines that came due while it was down,
    idle jails), then tick every ``_sweep_interval_seconds``. See ``_sweeps``.

    With the multi-worker switch the leases are taken before the boot pass, so
    the boot pass (billing writes included) also runs on one process only.
    """
    global _sweeper_task, _sweep_lease, _jail_lease
    from pocketpaw_ee.cloud._core.lease import gate

    _sweep_lease = gate("run_sweeper")
    _jail_lease = gate("agent_jail_gc", per_host=True)
    for lease in (_sweep_lease, _jail_lease):
        if lease is not None:
            await lease.start()
    await _run_sweeps(boot=True)
    _sweeper_task = asyncio.create_task(_sweeper_loop())


async def stop_run_sweeper() -> None:
    global _sweeper_task, _sweep_lease, _jail_lease
    if _sweeper_task is not None:
        _sweeper_task.cancel()
        with suppress(asyncio.CancelledError):
            await _sweeper_task
        _sweeper_task = None
    for lease in (_sweep_lease, _jail_lease):
        if lease is not None:
            await lease.stop()
    _sweep_lease = _jail_lease = None


async def start_xproc_consumer() -> None:
    """Start the cross-process bus/WS bridge consumer in the web process.

    No-op when ``POCKETPAW_REDIS_URL`` is unset — without Redis no Tier 2
    worker can publish to the bridge, and the existing in-process bus
    handles every emit locally. This keeps Tier 0 deployments quiet.
    """
    import os

    if not os.environ.get("POCKETPAW_REDIS_URL", "").strip():
        return
    from pocketpaw_ee.cloud._core.realtime.xproc import run_consumer

    global _xproc_consumer_task
    _xproc_consumer_task = asyncio.create_task(run_consumer())


async def stop_xproc_consumer() -> None:
    global _xproc_consumer_task
    if _xproc_consumer_task is not None:
        _xproc_consumer_task.cancel()
        with suppress(asyncio.CancelledError):
            await _xproc_consumer_task
        _xproc_consumer_task = None


class CloudEventBusProvider:
    """`pocketpaw.event_bus` — the process-wide async pub/sub bus."""

    def get_event_bus(self) -> Any:
        from pocketpaw_ee.cloud.shared.events import event_bus

        return event_bus


class CloudEmbeddingProvider:
    """`pocketpaw.embeddings` — KB text/image embedder factory."""

    def build_embedder(self, settings: Any) -> Any:
        from pocketpaw_ee.cloud.embeddings import build_embedder

        return build_embedder(settings)


class MongoMemoryBackendProvider:
    """`pocketpaw.memory_backends` — MongoDB-backed memory store."""

    name = "mongodb"

    def build(self, settings: Any) -> Any:
        from pocketpaw_ee.cloud.memory.mongo_store import MongoMemoryStore

        return MongoMemoryStore()


class CloudCapabilityProvider:
    """`pocketpaw.capabilities` — features the cloud product force-enables."""

    def capabilities(self) -> dict[str, bool]:
        from pocketpaw_ee.cloud import features

        return {"chat_titles_enabled": features.chat_titles_enabled()}


class CloudAuthProvider:
    """`pocketpaw.auth` — FastAPI auth dependencies for cloud-mounted routes."""

    def current_optional_user(self) -> Any:
        from pocketpaw_ee.cloud.auth.core import current_optional_user

        return current_optional_user

    async def redeem_dashboard_ws_ticket(self, ticket: str) -> bool:
        from pocketpaw_ee.cloud.auth.ws_tickets import redeem_dashboard_ws_ticket

        return await redeem_dashboard_ws_ticket(ticket)

    async def member_workspaces(self, user_id: str) -> list[tuple[str, str]]:
        from pocketpaw_ee.cloud.workspace import service as workspace_service

        return await workspace_service.member_workspaces(user_id)

    async def ensure_personal_workspace(self, user_id: str) -> str:
        # The license gate the POST /workspaces route runs, then the same create().
        from pocketpaw_ee.cloud.license import require_license
        from pocketpaw_ee.cloud.workspace import service as workspace_service

        await require_license()
        return await workspace_service.ensure_personal_workspace(user_id)

    def sign_in_url(self, return_to: str) -> str:
        from urllib.parse import quote

        from pocketpaw_ee.cloud._core.public_url import public_base_url
        from pocketpaw_ee.cloud.auth.social.router import _safe_next

        next_path = quote(_safe_next(return_to), safe="")
        return f"{public_base_url()}/api/v1/auth/social/google/login?next={next_path}"


class CloudRouteProvider:
    """`pocketpaw.routes` — mounts the multi-tenant cloud API."""

    def mount(self, app: Any) -> None:
        from pocketpaw_ee.cloud import mount_cloud

        mount_cloud(app)


# Lease-wrapped loops CloudLifecycleHook started, by name (see ``_core/lease.py``).
_LEASED: dict[str, Any] = {}


async def _stop_leased(name: str) -> None:
    item = _LEASED.pop(name, None)
    if item is not None:
        await item.stop()


class CloudLifecycleHook:
    """`pocketpaw.lifecycle` — cloud DB init + admin/workspace seeding +
    chat-title listener registration, run on dashboard startup."""

    async def on_startup(self) -> None:
        import logging
        import os

        logger = logging.getLogger(__name__)

        from pocketpaw_ee.cloud.db import init_cloud_db

        mongo_uri = os.environ.get("CLOUD_MONGODB_URI", "mongodb://localhost:27017/paw-enterprise")
        await init_cloud_db(mongo_uri)

        from pocketpaw_ee.cloud.auth.core import (
            ensure_default_agent_all_workspaces,
            seed_admin,
            seed_workspace,
        )

        admin = await seed_admin()
        await seed_workspace(admin)
        # Back-fill the pocketpaw agent for workspaces that predate agent seeding.
        await ensure_default_agent_all_workspaces()
        # Back-fill the dedicated /code agent (exclusive file-tool set) beside it
        # so an existing workspace resolves /code turns without a first-turn seed.
        from pocketpaw_ee.cloud.agents.service import (
            ensure_code_agent_all_workspaces,
            ensure_growth_researcher_agent_all_workspaces,
            ensure_growth_writer_agent_all_workspaces,
        )

        await ensure_code_agent_all_workspaces()
        await ensure_growth_researcher_agent_all_workspaces()
        await ensure_growth_writer_agent_all_workspaces()

        # Persist Haiku-generated chat titles into MongoDB.
        try:
            from pocketpaw_ee.cloud.sessions.title_listener import (
                register as register_title_listener,
            )

            register_title_listener()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Cloud chat-title listener registration failed: %s", exc)

        # Every loop this hook starts below runs on one process when the web
        # tier is several (POCKETPAW_REALTIME_BUS=redis-streams): see _LEASED.
        from pocketpaw_ee.cloud._core.lease import leased

        # Meeting reminders: re-schedule the APScheduler jobs of future meetings
        # from Mongo. Leased, so N processes do not each recover every job and
        # send N reminders. The lease's stop is a no-op: the scheduler also holds
        # jobs scheduled by requests on this process, which must keep firing.
        try:
            from pocketpaw_ee.cloud.meetings.scheduling.reminders import start_reminder_loop

            async def _recover_meeting_jobs() -> None:
                start_reminder_loop()

            async def _keep_meeting_jobs() -> None:
                return None

            _LEASED["meeting_reminders"] = leased(
                "meeting_reminders", _recover_meeting_jobs, _keep_meeting_jobs
            )
            await _LEASED["meeting_reminders"].start()
            logger.info("Meeting reminder + auto-start loop started")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to start meeting reminder loop: %s", exc)

        # Re-index meeting transcripts that were ingested under an older
        # KB-extraction pipeline (pre-VTT-cleaner). Fire-and-forget, gated
        # by per-row version markers so repeated boots are no-ops.
        try:
            import asyncio

            from pocketpaw_ee.cloud.meetings.service import reindex_outdated_transcripts

            async def _reindex_meeting_transcripts() -> None:
                try:
                    summary = await reindex_outdated_transcripts()
                    if summary.get("republished"):
                        logger.info(
                            "Meeting transcript KB reindex complete: %s",
                            summary,
                        )
                except Exception:
                    logger.exception("meeting transcript reindex failed")

            asyncio.create_task(_reindex_meeting_transcripts())
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to schedule transcript reindex: %s", exc)

        # CN-6: backfill the Fabric read model from the journal (Person objects
        # journaled before the projection existed). One-shot, idempotent
        # upserts; a cancel at shutdown just means the next boot redoes it.
        global _fabric_read_model_task

        async def _sync_fabric_read_model() -> None:
            try:
                from pocketpaw.fabric import default_journal_store

                mirrored = await default_journal_store().sync_read_model()
                logger.info("Fabric read model synced from journal: %d objects", mirrored)
            except Exception:
                logger.exception("Fabric read-model backfill failed")

        _fabric_read_model_task = asyncio.create_task(_sync_fabric_read_model())
        # Pocket interval-refresh scheduler (RFC 04 M3). A single asyncio
        # task that periodically re-runs pocket data sources whose refresh
        # policy includes `"interval"`. Self-gated on
        # POCKETPAW_POCKET_REFRESH_SCHEDULER_ENABLED (default OFF — a
        # pytest run never spawns it; a multi-replica deploy runs it on
        # exactly one replica). The task lives at module scope inside the
        # scheduler so this no-`app` lifecycle hook can still own it.
        try:
            from pocketpaw_ee.cloud._core import sweep_runtime
            from pocketpaw_ee.cloud.pockets.refresh_scheduler import (
                start_scheduler,
                stop_scheduler,
            )

            _LEASED["pocket_refresh"] = leased("pocket_refresh", start_scheduler, stop_scheduler)
            await _LEASED["pocket_refresh"].start()
            # These two sweeps start HERE, not in mount_cloud, so the lifespan
            # that records the rest never sees them. Marked by hand under the
            # name /api/v1/automations/status looks them up by, so that endpoint
            # cannot report them running when this call raised above.
            sweep_runtime.mark_started("_start_pocket_refresh")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Pocket interval-refresh scheduler start failed: %s", exc)

        # RFC 03 v2 temporal trigger sweep scheduler (Wave 3d). A single
        # asyncio task that periodically sweeps every pocket with a
        # ``type: temporal`` trigger, detects rising edges, and
        # dispatches the trigger's action through the Wave 3a gate.
        # Self-gated on ``POCKETPAW_TEMPORAL_SWEEP_ENABLED`` (default
        # OFF — a pytest run never spawns it; a multi-replica deploy
        # runs it on exactly one replica). The task lives at module
        # scope inside the scheduler so this no-``app`` lifecycle hook
        # can still own it.
        try:
            from pocketpaw_ee.cloud._core import sweep_runtime
            from pocketpaw_ee.cloud._core.temporal_scheduler import (
                start_scheduler as start_temporal_scheduler,
            )
            from pocketpaw_ee.cloud._core.temporal_scheduler import (
                stop_scheduler as stop_temporal_scheduler,
            )

            _LEASED["temporal_sweeps"] = leased(
                "temporal_sweeps", start_temporal_scheduler, stop_temporal_scheduler
            )
            await _LEASED["temporal_sweeps"].start()
            sweep_runtime.mark_started("_start_temporal_sweeps")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Temporal sweep scheduler start failed: %s", exc)

        # Stale-run sweeper. Marks queued/running ChatRunDocs whose backend
        # process died as ``interrupted`` so clients render a retry instead
        # of subscribing to a stream nobody is writing to. One pass at boot
        # to catch runs left behind by the prior process, then a 5-minute
        # tick.
        try:
            await start_run_sweeper()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Run sweeper start failed: %s", exc)

        # Notification outbox: sends queued owner email / signed webhooks /
        # Slack, retrying with backoff. Safe on every process (atomic claims).
        try:
            from pocketpaw_ee.cloud.notifications.outbox import start_outbox_sweeper

            await start_outbox_sweeper()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Notification outbox sweeper start failed: %s", exc)

        # Cross-process bus/WS bridge consumer. Tier 2's arq worker can't
        # reach this process's InProcessBus or WsManager directly; it XADDs
        # envelopes to a shared Redis stream and the consumer dispatches
        # them locally. No-op without POCKETPAW_REDIS_URL.
        try:
            await start_xproc_consumer()
        except Exception as exc:  # noqa: BLE001
            logger.warning("xproc consumer start failed: %s", exc)

        # Re-serve locally-deployed Paw Sites. In LOCAL deploy mode the static
        # server binds an ephemeral port and is only started during publish, so
        # after this restart every prior site's stored url points at a dead
        # port even though its files survived on disk. reserve_local_sites()
        # (re)starts the shared server and rewrites every deployed site's url to
        # the fresh live base so previously-published local sites are openable
        # again with no manual re-publish. Unscoped (all workspaces) — this is
        # the automatic boot path. A no-op when real Cloudflare creds are present
        # (the CF path owns its own URLs). Guarded so a failure here never blocks
        # boot. Mirrors this lifecycle hook's other best-effort boot reconcilers
        # (run sweeper, xproc consumer) rather than mount_cloud's
        # ``@app.on_event("startup")``, which is silently dropped under
        # ``FastAPI(lifespan=...)`` (the host's default).
        try:
            from pocketpaw_ee.sites.service import reserve_local_sites

            reconciled = await reserve_local_sites()
            if reconciled:
                logger.info("Re-served %d local Paw Site(s) after restart", reconciled)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Local Paw Sites re-serve failed (non-fatal): %s", exc)

        # Paw Sites live Vite dev-server reaper (Phase 2 / P2a). The DevServerManager
        # runs one long-lived `vite dev` per pocket being edited (HMR preview); the
        # idle reaper stops servers idle past DEV_SERVER_IDLE_SECONDS so editor
        # sessions that walk away never leak processes. Best-effort, like the other
        # boot reconcilers — a failure here must not block boot. The manager itself
        # is lazily created on the first dev-preview call; starting the reaper here
        # just ensures the idle sweep is ticking. on_shutdown stops it + every server.
        try:
            from pocketpaw_ee.sites.dev_server import start_dev_server_reaper

            await start_dev_server_reaper()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Paw Sites dev-server reaper start failed (non-fatal): %s", exc)

    async def on_shutdown(self) -> None:
        import logging

        logger = logging.getLogger(__name__)
        # Shut down the meeting APScheduler if it was started, and hand the
        # recovery lease to a sibling.
        try:
            from pocketpaw_ee.cloud.meetings.scheduling.reminders import shutdown_scheduler

            await _stop_leased("meeting_reminders")
            await shutdown_scheduler()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Meeting scheduler shutdown error: %s", exc)

        # NOTE: this method runs only because the host lifecycle calls it --
        # see dashboard_lifecycle.shutdown_event. It was called by nothing at
        # all until 2026-09-05, and the comment that used to sit here said
        # "most cloud teardown is handled inside mount_cloud's own shutdown
        # hook", which was wrong twice over: mount_cloud's shutdown hooks were
        # themselves dropped, and a reader checking whether teardown was
        # covered found a sentence saying yes.
        #
        # mount_cloud now owns its own teardown through the composed lifespan
        # (_install_cloud_lifespan). What is cancelled below is what THIS hook
        # started in on_startup.
        import logging

        logger = logging.getLogger(__name__)
        try:
            from pocketpaw_ee.cloud._core import sweep_runtime

            await _stop_leased("pocket_refresh")
            sweep_runtime.mark_stopped("_start_pocket_refresh")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Pocket interval-refresh scheduler stop failed: %s", exc)

        try:
            await _stop_leased("temporal_sweeps")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Temporal sweep scheduler stop failed: %s", exc)

        try:
            await stop_run_sweeper()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Run sweeper stop failed: %s", exc)

        try:
            from pocketpaw_ee.cloud.notifications.outbox import stop_outbox_sweeper

            await stop_outbox_sweeper()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Notification outbox sweeper stop failed: %s", exc)

        try:
            await stop_xproc_consumer()
        except Exception as exc:  # noqa: BLE001
            logger.warning("xproc consumer stop failed: %s", exc)

        # Stop the Paw Sites dev-server reaper AND terminate every running `vite dev`
        # so no editor preview process outlives the web process (P2a resource safety).
        try:
            from pocketpaw_ee.sites.dev_server import stop_dev_servers

            await stop_dev_servers()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Paw Sites dev-server stop failed: %s", exc)

        # Close the process-wide arq enqueue pool (chat runs, jobs, site build and
        # delete, ship, growth all share it) if this web process ever built one.
        # No-op otherwise.
        try:
            from pocketpaw_ee.cloud._core.redis_client import close_arq_pool

            await close_arq_pool()
        except Exception as exc:  # noqa: BLE001
            logger.warning("arq pool close failed: %s", exc)

        # Last: the shared and blocking Redis clients. Everything above that
        # still talks to Redis has stopped by now.
        try:
            from pocketpaw_ee.cloud._core.redis_client import close_redis

            await close_redis()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Redis client close failed: %s", exc)
        return None


class CloudStorageBackend:
    """`pocketpaw.storage_backends` — the EE Mongo-backed upload store."""

    name = "cloud"

    def adapter(self) -> Any:
        from pocketpaw_ee.cloud.uploads.router import _ADAPTER

        return _ADAPTER

    def meta(self) -> Any:
        from pocketpaw_ee.cloud.uploads.router import _META

        return _META


class CloudModelProvider:
    """`pocketpaw.models` — cloud Beanie document classes resolved by name.

    Core looks up ``Agent`` (the only cloud model it references after the
    Phase 3b split — the agent pool / per-agent loop cache). Other cloud
    entities are imported directly within `pocketpaw_ee`.
    """

    def get_model(self, name: str) -> type | None:
        if name == "Agent":
            from pocketpaw_ee.cloud.models.agent import Agent

            return Agent
        return None


class CloudPocketWriter:
    """`pocketpaw.pockets` — persists agent-created pockets to MongoDB."""

    async def create_pocket_and_session(
        self,
        spec: dict,
        session_key: str,
        user_id: str | None,
        workspace_id: str | None,
    ) -> str | None:
        from pocketpaw_ee.cloud.pockets import service as pockets_service

        return await pockets_service.create_pocket_and_session(
            spec, session_key, user_id, workspace_id
        )


class CloudTasksMcpProvider:
    """`pocketpaw.mcp_servers` — the Mission Control Tasks in-process server."""

    def build_server(self) -> tuple[str, Any] | None:
        from pocketpaw_ee.agent.mcp_servers.tasks import build_tasks_context_server

        return build_tasks_context_server()

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.tasks import TASK_TOOL_IDS

        return list(TASK_TOOL_IDS)


class CloudConnectorsMcpProvider:
    """`pocketpaw.mcp_servers` — the connector-execution in-process server.

    Exposes ``list_connector_actions`` + ``connector_execute`` so the cloud
    chat agent can READ from a pocket's bound connectors (GitHub issues/PRs,
    Gmail search, …). Read-first: write actions are blocked until v2. Ambient
    (not opt-in) so the M3-derived connector skills can reach it.
    """

    def build_server(self) -> tuple[str, Any] | None:
        from pocketpaw_ee.agent.mcp_servers.connectors import build_connectors_context_server

        return build_connectors_context_server()

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.connectors import CONNECTOR_TOOL_IDS

        return list(CONNECTOR_TOOL_IDS)


class CloudMeetingsMcpProvider:
    """`pocketpaw.mcp_servers` — the meetings in-process server.

    Exposes schedule / list / cancel / search / find-transcript / send-bot
    tools so the agent can run Zoom + Google Meet meetings (and dispatch a
    Recall.ai recording bot) natively from chat.
    """

    def build_server(self) -> tuple[str, Any] | None:
        from pocketpaw_ee.agent.mcp_servers.meetings import build_meetings_context_server

        return build_meetings_context_server()

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.meetings import MEETING_TOOL_IDS

        return list(MEETING_TOOL_IDS)


class CloudPlannerMcpProvider:
    """`pocketpaw.mcp_servers` — the cloud Project Planner in-process
    server (``pocketpaw_planner``). Hosts ``plan_project`` only.

    Stays **opt-in** via ``OPT_IN_MCP_SERVERS`` — Mission Control's
    project-level planner is dead weight in the context of agents that
    never plan a project. The sibling ``CloudPocketPlannerMcpProvider``
    handles the ambient pocket planner.
    """

    def build_server(self) -> tuple[str, Any] | None:
        from pocketpaw_ee.agent.mcp_servers.planner import build_planner_context_server

        return build_planner_context_server()

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.planner import PLANNER_TOOL_IDS

        return list(PLANNER_TOOL_IDS)


class CloudPocketPlannerMcpProvider:
    """`pocketpaw.mcp_servers` — the pocket-create planner in-process
    server (``pocketpaw_pocket_planner``). Hosts ``plan_pocket`` only.

    Intentionally ambient — the bundled ``pocketpaw-pocket-planner``
    skill must be reachable from any cloud agent that hits the
    plan-pointer kit branch on pocket_specialist create. Splitting
    this off from the project planner is what restores the per-server
    OPT_IN gate for ``plan_project`` (see PR #1223 R2).
    """

    def build_server(self) -> tuple[str, Any] | None:
        from pocketpaw_ee.agent.mcp_servers.planner import (
            build_pocket_planner_context_server,
        )

        return build_pocket_planner_context_server()

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.planner import POCKET_PLANNER_TOOL_IDS

        return list(POCKET_PLANNER_TOOL_IDS)


class CloudPocketMcpProvider:
    """`pocketpaw.mcp_servers` — the cloud pocket-context in-process server."""

    def build_server(self) -> tuple[str, Any] | None:
        from pocketpaw_ee.agent.mcp_servers.pockets import build_pocket_context_server

        return build_pocket_context_server()

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.pockets import POCKET_TOOL_IDS

        return list(POCKET_TOOL_IDS)


class CloudPawBarActionsMcpProvider:
    """`pocketpaw.mcp_servers` — the Paw Bar per-verb action tools (C1).

    Builds nothing on a normal run: ``build_pawbar_actions_server`` returns None
    unless the active context is a CONCIERGE run bound to a widget
    (``current_pawbar_run()`` set by ``run_core``), so on every other surface this
    provider is a no-op and the tool set is empty. ``tool_ids`` mirrors the same
    per-run context so the SDK allowlist only ever gains the current widget's
    verbs — which the ``_concierge_profile`` allow-list then keeps past the
    concierge lockdown.

    Since the escape hatch (slice 3) that context also exists for a concierge
    widget that declares NO actions, because every site concierge carries the
    built-in ``pawbar_request_human`` tool. That tool raises a handoff and does
    nothing else, so the surface stays zero-authority."""

    def build_server(self) -> tuple[str, Any] | None:
        from pocketpaw_ee.agent.mcp_servers.pawbar import build_pawbar_actions_server

        return build_pawbar_actions_server()

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.pawbar import pawbar_tool_ids

        return list(pawbar_tool_ids())


class CloudDecisionsMcpProvider:
    """`pocketpaw.mcp_servers` — the decision-graph in-process server.

    Wires the three read tools (decisions_get / decisions_find /
    decisions_trace) shipped in RFC 07 Slice 2. The narrator
    `decisions_explain` tool is intentionally Slice 3 — not registered
    here yet so the SDK surface tracks what the substrate actually
    supports.
    """

    def build_server(self) -> tuple[str, Any] | None:
        from pocketpaw_ee.agent.mcp_servers.decisions import build_decisions_context_server

        return build_decisions_context_server()

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.decisions import DECISIONS_TOOL_IDS

        return list(DECISIONS_TOOL_IDS)


class CloudPocketSpecialistMcpProvider:
    """`pocketpaw.mcp_servers` — the pocket specialist (create/edit) server."""

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.pocket_specialist.mcp_tool import (
                SERVER_NAME,
                build_pocket_specialist_server,
            )

            return SERVER_NAME, build_pocket_specialist_server()
        except ImportError:
            # claude_agent_sdk not installed — the specialist server is
            # unavailable, same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.pocket_specialist.mcp_tool import POCKET_SPECIALIST_TOOL_IDS

        return list(POCKET_SPECIALIST_TOOL_IDS)


class CloudForesightMcpProvider:
    """`pocketpaw.mcp_servers` — the cloud Foresight scenario CRUD + run server.

    Closes the bug where the bundled ``foresight-create-sim`` skill told
    the chat agent to call the loopback REST surface with
    ``$WORKSPACE_ID`` / ``$USER_ID`` env vars the ``claude_agent_sdk``
    backend never sets. The typed MCP tools close over the chat session's
    workspace id (read from ``ee.cloud.chat.agent_service`` ContextVars)
    so the agent literally cannot save to the wrong workspace.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.foresight import build_foresight_server

            return build_foresight_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.foresight import FORESIGHT_TOOL_IDS

        return list(FORESIGHT_TOOL_IDS)


class CloudSitesMcpProvider:
    """`pocketpaw.mcp_servers` — the Paw Sites publish in-process server
    (``pocketpaw_sites_manager``). Hosts ``publish`` only.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) so the bundled
    ``pocketpaw-create-site`` skill can call it on any cloud chat agent that
    hits a "publish this pocket as a site" request without an explicit opt-in —
    the same regime the pocket specialist + pocket planner use.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.sites import build_sites_manager_server

            return build_sites_manager_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.sites import SITES_TOOL_IDS

        return list(SITES_TOOL_IDS)


class CloudTimelineMcpProvider:
    """`pocketpaw.mcp_servers` — the /studio/editor timeline server
    (``pocketpaw_timeline``). Hosts ``edit_timeline`` + ``export_timeline``.

    Ambient like the media provider: the tools refuse on their own when no
    editor is open (the timeline ContextVar is unset on every other surface),
    so ambient registration costs nothing and the STUDIO_EDITOR profile is what
    actually scopes them onto the surface.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.timeline import build_timeline_server

            return build_timeline_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.timeline import TIMELINE_TOOL_IDS

        return list(TIMELINE_TOOL_IDS)


class CloudCraftMcpProvider:
    """`pocketpaw.mcp_servers` — the craft studio server (``pocketpaw_craft``).
    Hosts ``edit_vector`` / ``edit_photo`` / ``edit_design``. Ambient and inert
    off-surface exactly like the timeline provider: each tool refuses when its
    app's projection is not bound, and each STUDIO_<APP> profile scopes its one
    tool onto its surface.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.craft import build_craft_server

            return build_craft_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.craft import CRAFT_TOOL_IDS

        return list(CRAFT_TOOL_IDS)


class CloudSurfacesMcpProvider:
    """`pocketpaw.mcp_servers` — the open-surface server (``pocketpaw_surfaces``).
    Hosts ``open_surface``, which only returns an envelope run_core promotes to
    an ``open_surface`` chat event; the browser does the opening.

    Ambient, NOT in ``ALWAYS_ALLOWED_MCP_SERVERS``: reachable on every surface
    with no MCP allowlist (the GENERIC / default profile) and on /studio/editor,
    whose allowlist names it; filtered out of the other allowlisted surfaces.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.surfaces import build_surfaces_server

            return build_surfaces_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.surfaces import SURFACES_TOOL_IDS

        return list(SURFACES_TOOL_IDS)


class CloudRoomsMcpProvider:
    """`pocketpaw.mcp_servers` — the chat-rooms READ server (``pocketpaw_rooms``).
    Hosts ``list_rooms`` + ``read_room``: the user's own PocketPaw channels,
    groups and DMs, through the same group/message services the chat API uses.

    Ambient, NOT in ``ALWAYS_ALLOWED_MCP_SERVERS``: reachable on every surface
    with no MCP allowlist (GENERIC, CHAT, HOME, ...) and filtered out of every
    allowlisted one, the public concierge included.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.rooms import build_rooms_server

            return build_rooms_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.rooms import ROOMS_TOOL_IDS

        return list(ROOMS_TOOL_IDS)


class CloudMediaMcpProvider:
    """`pocketpaw.mcp_servers` — the STUDIO media-generation in-process server
    (``pocketpaw_media``). Hosts ``image_generate`` + ``video_generate``.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) so the bundled ``studio`` skill can
    call it on any cloud chat agent that hits a "generate an image / make a
    video" request without an explicit opt-in — the same regime the sites
    manager + pocket specialist use. The cloud chat agent runs on the
    claude_agent_sdk backend, which only sees in-process MCP servers (a plain
    BaseTool is invisible to it), so media generation MUST be surfaced here.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.media import build_media_server

            return build_media_server()
        except ImportError:
            # claude_agent_sdk not installed — the media server is unavailable,
            # same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.media import MEDIA_TOOL_IDS

        return list(MEDIA_TOOL_IDS)


class CloudGameMcpProvider:
    """`pocketpaw.mcp_servers` — the GAME world-composition in-process server
    (``pocketpaw_game``). Hosts ``create_game_world`` and the composed-world
    tools (``game_world_read``, ``game_world_merge``, ``game_play``,
    ``game_describe``) and the playtest-pin tools (``game_pins_list``,
    ``game_pin_replay``, ``game_pin_resolve``).

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``), like media: the cloud chat agent
    only sees in-process MCP servers, so the bundled ``game`` skill needs it
    here. The /game surface profile allow-lists the tool ids.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.game import build_game_server

            return build_game_server()
        except ImportError:
            # claude_agent_sdk not installed — no in-process servers at all.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.game import GAME_TOOL_IDS

        return list(GAME_TOOL_IDS)


class CloudSiteMediaMcpProvider:
    """`pocketpaw.mcp_servers` — the SITE-authoring media server
    (``pocketpaw_site_media``). Hosts ``generate_site_image`` and
    ``generate_site_video``, thin wrappers over ``sites.media_generation`` (which
    the builder UI's ``/sites/by-pocket/{id}/assets/generate`` route shares).

    Separate from ``CloudMediaMcpProvider`` because a site asset needs a
    different SINK: media.py writes the private adapter and hands back a
    backend-relative ``/api/v1/media/<name>``, which resolves against the
    published site's own domain and 404s. This one writes ``sites.public_assets``
    and returns absolute public URLs (a video also gets its poster frame), skips the
    chat-canvas gallery pocket, and records the generation in the /studio history
    tagged ``source="sites"``.

    Ambient like the media server. NOTE that the /sites allow-list entry does not
    confine it: ``allow_mcp_tool_ids`` is None (= unrestricted) on every surface
    spec that sets no profile, so this is reachable from /chat as well. The tools
    guard themselves instead, by refusing a pocket the caller's workspace does not
    own. Do not read the allow-list entry as a boundary.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.site_media import build_site_media_server

            return build_site_media_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.site_media import SITE_MEDIA_TOOL_IDS

        return list(SITE_MEDIA_TOOL_IDS)


class CloudOtherHandMcpProvider:
    """`pocketpaw.mcp_servers` — the Otherhand illustration server
    (``pocketpaw_other_hand``). Hosts ``illustrate`` only.

    Ambient like the media server, and gated where it matters instead: the
    Otherhand surface allow-lists the tool id, so no other surface's agent can
    reach it, and a per-workspace daily budget bounds what it can spend even
    there. Registering it here rather than per-surface keeps one road for every
    in-process server; the surface profile is the door.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.other_hand import build_other_hand_server

            return build_other_hand_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.other_hand import OTHER_HAND_TOOL_IDS

        return list(OTHER_HAND_TOOL_IDS)


class CloudBrowserMcpProvider:
    """`pocketpaw.mcp_servers` — the /browser surface's agentic browser
    (``pocketpaw_browser``). Hosts navigate / snapshot / click / type / scroll /
    screenshot / close.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) like every sibling in-process server
    — ``OPT_IN_MCP_SERVERS`` is a per-AGENT lever, and the browser is scoped per
    SURFACE: the BROWSER ``SurfaceProfile`` allows these ids and every other
    surface DENIES them, so /chat (where send-capable connector tools live)
    cannot reach the browser at all.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.browser import build_browser_server

            return build_browser_server()
        except ImportError:
            # claude_agent_sdk not installed — same degrade as the siblings.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.browser import BROWSER_TOOL_IDS

        return list(BROWSER_TOOL_IDS)


class CloudFilesMcpProvider:
    """`pocketpaw.mcp_servers` — the uploaded-files in-process server
    (``pocketpaw_files``). Hosts ``list_uploads`` + ``read_upload``.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``), because the capability it adds is
    one every chat agent is already assumed to have: answering a question about
    a file the user uploaded. Attachments are inlined into the prompt only for
    the turn they were attached to, so without these tools a document is
    unreachable from the very next turn on — and the claude_agent_sdk backend,
    whose Read/Glob/Bash point at a local jail while the files sit in S3, would
    go looking on disk and report that no file exists. Gating that behind an
    opt-in would leave the default chat agent with the same hole.

    The cloud chat agent runs on the claude_agent_sdk backend, which only sees
    in-process MCP servers (a plain BaseTool is invisible to it), so these MUST
    be surfaced here.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.files import build_files_server

            return build_files_server()
        except ImportError:
            # claude_agent_sdk not installed — the files server is unavailable,
            # same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.files import FILES_TOOL_IDS

        return list(FILES_TOOL_IDS)


class CloudStockImagesMcpProvider:
    """`pocketpaw.mcp_servers` — the stock-photo search in-process server
    (``pocketpaw_stock``). Hosts ``search_stock_images`` only.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) so the bundled
    ``pocketpaw-create-svelte-site`` skill can source real photography for a
    generated marketing site without an explicit opt-in — the same regime the
    sites manager + media + deliver servers use. The cloud chat agent runs on
    the claude_agent_sdk backend, which only sees in-process MCP servers (a
    plain BaseTool is invisible to it), so stock search MUST be surfaced here.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.stock_images import build_stock_server

            return build_stock_server()
        except ImportError:
            # claude_agent_sdk not installed — the stock server is unavailable,
            # same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.stock_images import STOCK_TOOL_IDS

        return list(STOCK_TOOL_IDS)


class CloudInspoMcpProvider:
    """`pocketpaw.mcp_servers` — the design-research in-process server
    (``pocketpaw_inspo``). Hosts ``research_page_design`` and
    ``get_reference_design_system``.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) for the same reason stock is: the
    /sites authoring agent runs on the claude_agent_sdk backend, which sees only
    in-process MCP servers, and the create preamble names these tools
    unconditionally. An opt-in here would put the preamble back in the state
    where it commands a tool the agent may not have.

    Registration is not reachability. ``surface_registry`` unions
    ``INSPO_TOOL_IDS`` into the /sites allow-list, and every surface that pins
    its own list without naming them cannot call them.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.inspo import build_inspo_server

            return build_inspo_server()
        except ImportError:
            # claude_agent_sdk not installed — same degrade as the siblings.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.inspo import INSPO_TOOL_IDS

        return list(INSPO_TOOL_IDS)


class CloudReferoMcpProvider:
    """`pocketpaw.mcp_servers` — the Refero design-research in-process server
    (``pocketpaw_refero``). Hosts ``search_styles`` / ``get_style`` /
    ``search_screens`` / ``view_reference``, plus ``propose_styles`` (the new-site
    style grid run_core renders from the call; it refuses without a token).

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) so the bundled site-authoring skills
    can ground a generated page in a real shipped design system without an
    explicit opt-in — the same regime the stock-images + icons + palette servers
    use. The cloud chat agent runs on the claude_agent_sdk backend, which only
    sees in-process MCP servers (a plain BaseTool is invisible to it), so design
    research MUST be surfaced here as well as through the BaseTools in
    ``pocketpaw.tools.builtin.refero``.

    Ambient does NOT mean reachable everywhere: a surface with a restrictive
    allow-list sees these ids only if it names them, and ``/sites`` is the one
    that does.

    Registering the server costs nothing when Refero is unconfigured — the tools
    exist but return empty results, exactly like stock images with no provider
    key. That is deliberate: the alternative, hiding the server when no token is
    set, makes the tool surface differ between deploys and turns a missing
    setting into "the model hallucinated a tool".
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.refero import build_refero_server

            return build_refero_server()
        except ImportError:
            # claude_agent_sdk not installed — the refero server is unavailable,
            # same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.refero import REFERO_TOOL_IDS

        return list(REFERO_TOOL_IDS)


class CloudFigmaMcpProvider:
    """`pocketpaw.mcp_servers` — the Figma design-read in-process server
    (``pocketpaw_figma``). Hosts ``figma_inspect`` / ``figma_screenshot`` /
    ``figma_assets`` for the /sites builder agent.

    Ambient like refero, reachable only where an allow-list names it (/sites).
    The tools refuse without a workspace ``figma`` grant and read only file keys
    the owner pasted in the current chat session, so registering it costs a deploy
    without a Figma app nothing.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.figma import build_figma_server

            return build_figma_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.figma import FIGMA_TOOL_IDS

        return list(FIGMA_TOOL_IDS)


class CloudIconsMcpProvider:
    """`pocketpaw.mcp_servers` — the icon-search in-process server
    (``pocketpaw_icons``). Hosts ``search_icons`` only.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) so the bundled
    ``pocketpaw-create-svelte-site`` skill can source real open-source icons for
    a generated marketing site without an explicit opt-in — the same regime the
    stock-images + sites manager + media servers use. The cloud chat agent runs
    on the claude_agent_sdk backend, which only sees in-process MCP servers (a
    plain BaseTool is invisible to it), so icon search MUST be surfaced here.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.icons import build_icons_server

            return build_icons_server()
        except ImportError:
            # claude_agent_sdk not installed — the icons server is unavailable,
            # same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.icons import ICON_TOOL_IDS

        return list(ICON_TOOL_IDS)


class CloudFxMcpProvider:
    """`pocketpaw.mcp_servers` — the paw-fx effects-registry in-process server
    (``pocketpaw_fx``). Hosts ``search_effects`` / ``get_effect`` /
    ``list_effect_categories``. Ambient (NOT in ``OPT_IN_MCP_SERVERS``), same
    regime as icons: pure read over a local registry dir, no identity.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.fx import build_fx_server

            return build_fx_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.fx import FX_TOOL_IDS

        return list(FX_TOOL_IDS)


class CloudPaletteMcpProvider:
    """`pocketpaw.mcp_servers` — the palette-extraction in-process server
    (``pocketpaw_palette``). Hosts ``extract_palette`` only.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) so the bundled
    ``pocketpaw-create-svelte-site`` skill can derive a coherent color system
    from a brand photo/logo for a generated marketing site without an explicit
    opt-in — the same regime the icons + stock-images + sites manager + media
    servers use. The cloud chat agent runs on the claude_agent_sdk backend,
    which only sees in-process MCP servers (a plain BaseTool is invisible to
    it), so palette extraction MUST be surfaced here.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.palette import build_palette_server

            return build_palette_server()
        except ImportError:
            # claude_agent_sdk not installed — the palette server is
            # unavailable, same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.palette import PALETTE_TOOL_IDS

        return list(PALETTE_TOOL_IDS)


class CloudAskMcpProvider:
    """`pocketpaw.mcp_servers` — the interactive ``ask_user`` in-process server
    (``pocketpaw_ask``). Hosts ``ask_user`` only.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``), same regime as the icons + palette
    + stock-images site-authoring servers. The cloud chat agent runs on the
    claude_agent_sdk backend, which only sees in-process MCP servers
    (the harness ``AskUserQuestion`` tool is NOT exposed to it), so an
    interactive question tool MUST be surfaced here. It matters most on surfaces
    where inline Ripple is OFF (e.g. /sites svelte-create): without it the agent
    can only ask clarifying questions as plain text. run_core turns a call to
    this tool into an ``ask_user_question`` stream frame the client renders as
    clickable option chips.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.ask import build_ask_server

            return build_ask_server()
        except ImportError:
            # claude_agent_sdk not installed — the ask server is unavailable,
            # same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.ask import ASK_TOOL_IDS

        return list(ASK_TOOL_IDS)


class CloudLensMcpProvider:
    """`pocketpaw.mcp_servers` — the agent-health read server (``pocketpaw_lens``).
    Hosts lens_overview / lens_runs / lens_run / lens_issues / lens_monitors.

    SURFACE-SCOPED, neither ambient nor ``OPT_IN_MCP_SERVERS``: it is in core's
    ``SURFACE_SCOPED_MCP_SERVERS``, so a backend registers it only when the run's
    surface grants its tool ids (the ``agent_health`` surface). Normal chats do
    not load it.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.lens import build_lens_server

            return build_lens_server()
        except ImportError:
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.lens import LENS_TOOL_IDS

        return list(LENS_TOOL_IDS)


class CloudDeliverMcpProvider:
    """`pocketpaw.mcp_servers` — the artifact-delivery in-process server
    (``pocketpaw_deliver``). Hosts ``deliver_artifact`` only (ART-4).

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) so any cloud chat agent can deliver
    a file it built — a report, an export, a zipped bundle — to the tenant's
    blob storage and hand the user a real download URL, without an explicit
    opt-in. Same regime the sites manager + media + pocket specialist use: the
    cloud chat agent runs on the claude_agent_sdk backend, which only sees
    in-process MCP servers, so the deliver path MUST be surfaced here.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.deliver import build_deliver_server

            return build_deliver_server()
        except ImportError:
            # claude_agent_sdk not installed — the deliver server is
            # unavailable, same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.deliver import DELIVER_TOOL_IDS

        return list(DELIVER_TOOL_IDS)


class CloudLoomMcpProvider:
    """`pocketpaw.mcp_servers` — the loom codebase-orientation MCP server.

    Registers the external loom binary (``loom mcp -model <worldmodel.json>``)
    as a STDIO MCP server — server name ``loom``, 5 read tools (orient /
    locate / why / what_depends_on / boundaries). Unlike the sibling
    providers, ``build_server`` returns a stdio CONFIG DICT, not an
    in-process SDK server object (Path A): the claude_agent_sdk's
    ``mcp_servers`` option accepts stdio configs natively and the pocketpaw
    registration loop passes the dict through untouched.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) — the /belt surface scopes
    access via its profile allowlist; surfaces whose allowlists don't name
    the loom tool ids simply never see them. ``build_loom_server`` returns
    None (loop skips it) when ``loom_model_path`` is unset or the binary is
    missing, so chat keeps working with orientation simply absent.
    """

    def build_server(self) -> tuple[str, Any] | None:
        from pocketpaw_ee.agent.mcp_servers.loom import build_loom_server

        return build_loom_server()

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.loom import LOOM_TOOL_IDS

        return list(LOOM_TOOL_IDS)


class CloudBeltMcpProvider:
    """`pocketpaw.mcp_servers` — the Belt & Pulley code-change gate in-process
    server (``pocketpaw_belt``). Hosts ``belt_propose_change`` only.

    The develop station agent on the /belt surface produces a unified diff and
    proposes it THROUGH Instinct (the human approve/reject layer) via this tool.
    On approval the ee instinct router fires
    ``ee.cloud.belt.executor.execute_approved_change`` to apply the diff in a
    fresh worktree and open a PR — the captain still merges on GitHub.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) — the /belt surface scopes access
    via its profile allowlist, the same regime the sibling loom / media / sites
    servers use. ``build_belt_server`` returns None — and the loop skips it —
    when the claude_agent_sdk isn't installed, so chat never breaks.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.belt import build_belt_server

            return build_belt_server()
        except ImportError:
            # claude_agent_sdk not installed — the belt server is unavailable,
            # same as the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.belt import BELT_TOOL_IDS

        return list(BELT_TOOL_IDS)


class CloudCodeMcpProvider:
    """`pocketpaw.mcp_servers` — the Code Mode delegate in-process server
    (``pocketpaw_code``). Hosts the four /code file tools: ``readFile`` /
    ``search`` / ``listDir`` / ``writeFile``.

    The main chat agent drives the /code surface and reaches the user's project
    through these tools, one call at a time. No handler opens a file: each parks
    on a future while the BROWSER runs the matching file-session verb and posts
    the result back to ``POST /codeagent/resolve``, because a WebContainer
    project lives in the tab and has no server-side row a backend could reach.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``), the same regime as the sibling belt
    / loom / media servers: the /code surface scopes access via its profile,
    which allows these tool ids and DENIES the file/shell built-ins outright.
    ``build_code_server`` returns None — and the loop skips it — when the
    claude_agent_sdk isn't installed, so chat never breaks.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.code import build_code_server

            return build_code_server()
        except ImportError:
            # claude_agent_sdk not installed — same degrade path as the other
            # in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.code import CODE_TOOL_IDS

        return list(CODE_TOOL_IDS)


class CloudExternalActionsMcpProvider:
    """`pocketpaw.mcp_servers` — the gated external-action proposal in-process
    server (``pocketpaw_external_actions``). Hosts ``propose_external_action``
    only.

    A chat agent proposes a call to an external system through a bound connector
    THROUGH Instinct (the human approve/reject layer) via this tool. On approval
    the ee instinct router fires
    ``ee.cloud.external_actions.executor.execute_approved_external_action`` to
    make the connector call — the tool itself never executes anything (propose
    only).

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) — surfaces scope access via their
    profile allowlist, the same regime the sibling belt / loom / media / sites
    servers use. ``build_external_actions_server`` returns None — and the loop
    skips it — when the claude_agent_sdk isn't installed, so chat never breaks.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.external_actions import (
                build_external_actions_server,
            )

            return build_external_actions_server()
        except ImportError:
            # claude_agent_sdk not installed — the server is unavailable, same as
            # the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.external_actions import (
            EXTERNAL_ACTIONS_TOOL_IDS,
        )

        return list(EXTERNAL_ACTIONS_TOOL_IDS)


class CloudShipMcpProvider:
    """`pocketpaw.mcp_servers` — the /ship managed-deploy in-process server
    (``pocketpaw_ship``). Hosts the deploy verbs a chat agent may drive.

    Reads and reversible writes (list / provision / create app / deploy / add
    domain / create db / logs / metrics) execute through
    ``ee.cloud.ship.service``. The DESTRUCTIVE verbs do not: ``ship_request_
    destroy`` files an Instinct proposal and a PROD deploy proposes rather than
    deploying, so a teardown only ever happens after a human approves it and the
    ee instinct router fires
    ``ee.cloud.ship.executor.execute_approved_ship_action``.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) — surfaces scope access via their
    profile allowlist, the same regime the sibling belt / loom / external-action
    servers use. ``build_ship_server`` returns None — and the loop skips it —
    when the claude_agent_sdk isn't installed, so chat never breaks.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.ship import build_ship_server

            return build_ship_server()
        except ImportError:
            # claude_agent_sdk not installed — same posture as the siblings.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.ship import SHIP_TOOL_IDS

        return list(SHIP_TOOL_IDS)


class CloudGrowthMcpProvider:
    """`pocketpaw.mcp_servers` — the /growth outbound in-process server
    (``pocketpaw_growth``). Hosts the prospect + draft verbs the chat agent on
    the /growth rail may drive.

    Reads (prospect list / one prospect with its drafts / draft list / LinkedIn
    queue) and AUTHORING writes (upsert a researched prospect, write a draft,
    revise a draft still in ``draft``) execute through
    ``ee.cloud.growth.service``. The OUTBOUND verbs do not, and there is no tool
    that sends: ``growth_propose_send`` / ``growth_propose_send_batch`` file
    Instinct proposals and return ``status="proposed"``. Nothing reaches
    ``approved`` or ``sent`` from here — those are ``GATE_OWNED_TARGETS``,
    walked only by ``ee.cloud.growth.executor`` after a human approval and by
    the dispatch worker. The tools carry the same per-action RBAC tiers as the
    HTTP routes (read / write / manage), so a proposal the executor could never
    approve is never filed.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) — surfaces scope access via their
    profile allowlist, the same regime the sibling belt / ship / external-action
    servers use. ``build_growth_server`` returns None — and the loop skips it —
    when the claude_agent_sdk isn't installed, so chat never breaks.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.growth import build_growth_server

            return build_growth_server()
        except ImportError:
            # claude_agent_sdk not installed — same posture as the siblings.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.growth import GROWTH_TOOL_IDS

        return list(GROWTH_TOOL_IDS)


class CloudWorkspaceAdminMcpProvider:
    """`pocketpaw.mcp_servers` — the workspace-administration in-process server
    (``pocketpaw_workspace_admin``, feat/workspace-admin-tools WA-1).

    Lets the cloud chat agent perform workspace administration, gated by the
    EXISTING RBAC system (``guards/``). Hosts two tools in WA-1: ``members_list``
    (READ, gated at ``workspace.view`` — any member) and ``member_update_role``
    (WRITE, gated at ``workspace.member.role_change`` — ADMIN). The write is
    NEVER applied inline — an admin mutation is human-gated through Instinct. WA-1
    ships the read fully; the write authorizes (fail-closed ADMIN gate) and
    returns a pending envelope without mutating, because the Instinct
    approve→execute spine for admin actions isn't wired yet (see the module
    header on ``agent.mcp_servers.workspace_admin``).

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) — the same regime the sibling
    connectors / belt / external_actions servers use; the RBAC gate is the
    security boundary, not registration. ``build_admin_server`` returns None —
    and the registration loop skips it — when the claude_agent_sdk isn't
    installed, so chat never breaks.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.workspace_admin import build_admin_server

            return build_admin_server()
        except ImportError:
            # claude_agent_sdk not installed — the server is unavailable, same as
            # the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.workspace_admin import ADMIN_TOOL_IDS

        return list(ADMIN_TOOL_IDS)


class CloudFabricMcpProvider:
    """`pocketpaw.mcp_servers` — Fabric ontology access in-process server
    (``pocketpaw_fabric``). Hosts the reads ``fabric_query`` + ``fabric_stats``
    and, since feat/paw-cli C2, the modification tools ``fabric_link_create``
    / ``fabric_link_delete`` (MEMBER tier — mirroring the fabric.write REST
    routes) and ``fabric_type_update`` (RBAC-gated on ``fabric.admin``,
    mirroring the ADMIN schema routes).

    On the claude_agent_sdk backend, registry tools (BaseTool) never reach the
    agent — only MCP servers do — so this server is the cloud chat agent's only
    path to the Fabric ontology. All tools are workspace-scoped via the chat
    ContextVars and every write is audited via record_tool_call.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) — surfaces scope access via their
    profile allowlist, the same regime the sibling belt / external-actions /
    media servers use. ``build_fabric_server`` returns None — and the loop
    skips it — when the claude_agent_sdk isn't installed, so chat never breaks.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.fabric import build_fabric_server

            return build_fabric_server()
        except ImportError:
            # claude_agent_sdk not installed — the server is unavailable, same as
            # the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.fabric import FABRIC_TOOL_IDS

        return list(FABRIC_TOOL_IDS)


class CloudInstinctMcpProvider:
    """`pocketpaw.mcp_servers` — read-only Instinct gate visibility in-process
    server (``pocketpaw_instinct``). Hosts ``instinct_pending`` +
    ``instinct_audit``.

    On the claude_agent_sdk backend, registry tools (BaseTool) never reach the
    agent — only MCP servers do — so this server is the cloud chat agent's only
    view into the Instinct gate (pending approvals + the decision audit log).
    READ-ONLY: it never approves, rejects, executes, or proposes. Gated
    proposing on this backend goes through ``pocketpaw_external_actions``
    (``propose_external_action``), not a wrapped InstinctProposeTool.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) — surfaces scope access via their
    profile allowlist, the same regime the sibling belt / external-actions /
    media servers use. ``build_instinct_server`` returns None — and the loop
    skips it — when the claude_agent_sdk isn't installed, so chat never breaks.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.instinct import build_instinct_server

            return build_instinct_server()
        except ImportError:
            # claude_agent_sdk not installed — the server is unavailable, same as
            # the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.instinct import INSTINCT_TOOL_IDS

        return list(INSTINCT_TOOL_IDS)


class CloudDaytonaMcpProvider:
    """`pocketpaw.mcp_servers` — the Daytona sandbox in-process server
    (``pocketpaw_daytona``). Hosts sandbox-aware read_file, write_file,
    edit_file, list_dir, shell, and run_python tools.

    When an agent is on the /code surface with a cloud project that has a
    Daytona sandbox provisioned, these tools let the agent read, write, edit
    files, run shell commands, and execute Python code — all inside the
    sandbox VM instead of the local filesystem.

    Ambient (NOT in ``OPT_IN_MCP_SERVERS``) — the /code surface scopes
    access via its profile allowlist, the same regime the sibling
    fabric / instinct / media servers use. ``build_daytona_server`` returns
    None — and the loop skips it — when the claude_agent_sdk isn't installed,
    so chat never breaks.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from pocketpaw_ee.agent.mcp_servers.daytona import build_daytona_server

            return build_daytona_server()
        except ImportError:
            # claude_agent_sdk not installed — the server is unavailable, same as
            # the other in-process servers.
            return None

    def tool_ids(self) -> list[str]:
        from pocketpaw_ee.agent.mcp_servers.daytona import DAYTONA_TOOL_IDS

        return list(DAYTONA_TOOL_IDS)


class CloudAgentExtension:
    """`pocketpaw.agent_extensions` — EE additions to the core agent runtime.

    Contributes the cloud pocket-specialist function tool to MCP-capable
    tool-list backends, cloud workspace/user/session identity to agent
    subprocess environments, (ART-2) a per-tenant agent working-directory
    jail so each cloud workspace's file ops stay isolated from every other,
    and Daytona-aware tool variants that route file/shell operations through
    a provisioned sandbox VM when active.
    """

    # Backends that receive ``PocketSpecialistTool`` as a native function
    # tool. Shell-CLI backends (codex_cli, opencode, copilot_sdk) use the
    # cloud_pocket_specialist_create CLI command instead; claude_agent_sdk
    # uses its own in-process specialist MCP server — surfacing the tool
    # through the function-tool bridge for either would advertise a name
    # their dispatcher can't resolve.
    _SPECIALIST_FUNCTION_TOOL_BACKENDS = frozenset({"deep_agents", "google_adk", "openai_agents"})
    # Same backends also receive Daytona-aware tools (read_file, write_file,
    # edit_file, list_dir, shell, run_python) that route through the sandbox
    # VM when a Daytona context is active. Because these tools use the EXACT
    # SAME names as the OSS builtins, they replace them in the ToolRegistry
    # via last-writer-wins registration.
    _DAYTONA_TOOL_BACKENDS = frozenset({"deep_agents", "google_adk", "openai_agents"})

    def agent_tools(self, backend: str) -> list[Any]:
        tools: list[Any] = []

        # Pocket specialist tool.
        if backend in self._SPECIALIST_FUNCTION_TOOL_BACKENDS:
            try:
                from pocketpaw_ee.agent.pocket_specialist.tool import PocketSpecialistTool

                tools.append(PocketSpecialistTool())
            except Exception:  # noqa: BLE001
                pass

        # Daytona-aware tools — replace OSS builtins with sandbox-routing
        # variants when Daytona is configured.
        if backend in self._DAYTONA_TOOL_BACKENDS:
            try:
                from pocketpaw_ee.cloud.daytona.tools import get_daytona_tools

                tools.extend(get_daytona_tools())
            except Exception:  # noqa: BLE001
                pass

        return tools

    def subprocess_env(self) -> dict[str, str]:
        try:
            from pocketpaw_ee.cloud.chat.agent_service import (
                current_session_mongo_id,
                current_user_id,
                current_workspace_id,
            )
        except Exception:  # noqa: BLE001
            return {}
        env: dict[str, str] = {}
        for var, fn in (
            ("POCKETPAW_WORKSPACE_ID", current_workspace_id),
            ("POCKETPAW_USER_ID", current_user_id),
            ("POCKETPAW_SESSION_ID", current_session_mongo_id),
        ):
            value = fn()
            if value:
                env[var] = str(value)
        return env

    def agent_cwd(self) -> str | None:
        """`pocketpaw.agent_extensions` — per-session agent working directory.

        In multi-tenant cloud each workspace gets its own agent cwd
        (``~/.pocketpaw/workspaces/<ws>/agent/<session>/``) so tenant file ops
        never co-mingle in the shared home dir; fails CLOSED when a cloud run
        has no resolvable workspace. Returns ``None`` off-cloud so the core
        agent keeps using ``settings.file_jail_path`` (ART-2)."""
        from pocketpaw_ee.cloud.agent_jail import resolve_agent_cwd

        return resolve_agent_cwd()


class CloudConnectorStateStoreProvider:
    """`pocketpaw.connector_state_stores` — durable connector state from the
    cloud DB.

    Backs the ConnectorRegistry's restart-survival seam with the
    ``WorkspaceConnector`` Beanie doc (namespaced ``ws:<workspace_id>`` /
    ``pocket:<pocket_id>`` scope keys; everything else delegates to the OSS
    file store). With this registered, ``registry.ensure_connected`` on a
    fresh process rehydrates a connector from its workspace row — a cloud
    execute needs no prior /connect call.
    """

    def get_state_store(self) -> Any:
        from pocketpaw_ee.cloud.connectors.state_provider import CloudConnectorStateStore

        return CloudConnectorStateStore()


class CloudComposioToolProvider:
    """`pocketpaw.composio_tools` — Composio integration tools for the
    parent cloud chat agent.

    Composio supplies 200+ pre-built OAuth integrations (Gmail, Slack,
    GitHub, Calendar, Drive, …). Tools are fetched per-stream via the
    official Composio provider package for the requesting backend and
    returned in that backend's native tool format. The pocket specialist
    deliberately does not receive Composio — the parent agent fetches the
    data and passes it down in the brief.
    """

    def build_tools(self, backend: str, settings: Any) -> list[Any]:
        from pocketpaw_ee.cloud.composio.providers import build_tools_for_backend

        return list(build_tools_for_backend(backend, settings=settings))


class CloudComposioMcpProvider:
    """`pocketpaw.mcp_servers` — Composio integrations for the
    ``claude_agent_sdk`` backend, exposed as an in-process MCP server.

    The other agent backends consume Composio as native function tools
    via ``CloudComposioToolProvider``; ``claude_agent_sdk`` instead
    discovers MCP servers, so Composio reaches it this way. ``build_server``
    runs once per ``_get_mcp_servers`` call (i.e. per stream) and the
    tools are bound to the active user via Composio's per-user sessions,
    so the server stays multi-tenant safe.
    """

    def build_server(self) -> tuple[str, Any] | None:
        try:
            from claude_agent_sdk import create_sdk_mcp_server

            from pocketpaw_ee.cloud.composio.providers import build_tools_for_backend
        except ImportError:
            # claude_agent_sdk / composio provider package not installed.
            return None
        try:
            tools = build_tools_for_backend("claude_agent_sdk")
        except Exception:  # noqa: BLE001
            return None
        if not tools:
            return None
        return "composio", create_sdk_mcp_server(name="composio", version="1.0.0", tools=tools)

    def tool_ids(self) -> list[str]:
        # Composio's tool set is per-user and per-toolkit (resolved at
        # session-build time), so it can't be statically enumerated.
        # ``mcp__composio`` is the server-level allowlist entry — it
        # permits every tool the in-process ``composio`` server exposes.
        return ["mcp__composio"]


class CloudStoreProvider:
    """``pocketpaw.stores`` — the workspace-keyed store provider (ISO-3).

    Activates the ``StoreProvider`` seam ISO-1 added but left dormant. The OSS
    factory consults this provider FIRST when building a workspace-keyed store;
    we return the standard per-workspace SQLite file store (Fabric / Instinct
    under ``~/.pocketpaw/workspaces/<id>/<name>.db``) by delegating to the OSS
    helper ``build_workspace_store``, so:

    * the file path AND the strict path-traversal allowlist stay defined ONCE,
      in OSS core — a provider can't drift from or weaken the guard; and
    * delegation is recursion-safe (``build_workspace_store`` never re-enters
      the provider seam).

    We return ``None`` for the legacy / no-workspace path (``workspace_id`` is
    ``None``) so the OSS factory keeps using its shared single-tenant singleton
    there — the cloud always carries a workspace, so on cloud this provider only
    ever serves the per-workspace branch. This is the one hook a future task
    swaps to back stores with a cloud DB or a per-tenant server, without
    touching core.
    """

    def get_store(self, name: str, *, workspace_id: str | None = None) -> Any:
        if workspace_id is None:
            # No workspace → let the OSS factory use its legacy shared singleton
            # (or fail closed under POCKETPAW_REQUIRE_WORKSPACE_SCOPE, which the
            # factory enforces before it ever consults a provider).
            return None
        from pocketpaw.stores import build_workspace_store

        return build_workspace_store(name, workspace_id)
