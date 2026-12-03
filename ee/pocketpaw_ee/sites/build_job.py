# ee/pocketpaw_ee/sites/build_job.py — the ephemeral-build lane's WORKER SIDE: the arq
# job that carries ONE site build from scaffold to verified artifact, plus the enqueue
# helper that starts one.
#
# Created 2026-08-10 (SL-2 slice 2). The lane's two halves already existed and had no
# way to meet: ``daytona_runner.run_build`` could produce a verdict and nothing consumed
# it, ``build_state`` could decide what to write and nothing called it. This is the
# module that joins them, and it is the FIRST caller ``run_build`` has ever had.
#
# Edited 2026-08-10 (SL-3): THIS MODULE NOW HAS A PRODUCTION CALLER, and it finishes the
# publish rather than only recording a verdict. ``service._enqueue_static_build`` queues a
# build for the engines whose artifact can be deployed from this lane, and on a clean
# build the job materialises the artifact and calls ``service.deploy_prebuilt_site`` — the
# SAME deploy tail the inline path runs (concierge embed → deploy → canonical upsert →
# knowledge sync + screenshot). One deploy implementation, two places the build can have
# happened.
#
# THE DEPLOY RUNS BEFORE THE ROW SETTLES. ``built`` must never mean "built but not
# serving": a client reads that as done. So a deploy failure after a clean build settles
# as :data:`RUNG_DEPLOY_FAILED` instead — its own rung, because nothing about the user's
# build was wrong and blaming it would send them to debug a site that compiles.
#
# ``deploy_inputs=None`` KEEPS THE SLICE-2 SHAPE REACHABLE: build, classify, record, deploy
# nothing. That is not dead code — a build queued to verify an artifact is a real use of
# this lane, and it is what the fault-ladder tests drive.
#
# Edited 2026-08-24 (SP-2): THE LANE GREW A SECOND JOB — :func:`run_site_preview_build`,
# for the DRAFT PREVIEW the native editor shadow-renders. Preview used to build inline in
# the API container (``service._build_native_artifact`` → ``generator.build`` → ``bun``),
# which in the deployed container fails and surfaces as ``sites.generator_failed``. It now
# rides the same sandbox this module already drives.
#
# IT IS A SEPARATE JOB RATHER THAN A FLAG ON ``run_site_build``, and the reason is the
# thing a preview does NOT have: a Site row. ``run_site_build`` opens by loading one
# (``load_build_site``) and every step after that writes to it — ``mark_build_running``,
# ``_record``, and the ``claim_build_queued`` its enqueue depends on. A DRAFT that was
# never published has no Site row at all, which is precisely why ``get_native_artifact``
# works on one. Threading "sometimes there is no row" through the publish job would put a
# None-check on every write in the lane's most load-bearing function, to serve a caller
# that also wants a different OUTPUT (``{body_html, css}`` in the artifact store, not a
# deploy) and a different SINGLE-FLIGHT KEY (the content hash, not the site).
#
# THE SINGLE-FLIGHT KEY IS THE CONTENT HASH, AND IT IS THE arq JOB ID. The publish lane
# guards with a conditional write to the Site row because that is the state it owns; with
# no row, this lane spends the id instead: ``_preview_job_id`` is deterministic over
# ``(pocket_id, content_hash)``, so arq itself refuses a second enqueue of a render that
# is already in flight. That is not a lucky reuse of a refusal — it is the same guard,
# keyed on the thing that actually distinguishes one preview build from another. Without
# it a client polling a 15s build every 2s would open a sandbox per poll.
#
# ``_mint_job_id``'s warning about deterministic ids still stands and is answered rather
# than ignored: a completed job's RESULT holds the id for ``keep_result`` (an hour), so a
# refused enqueue is inspected (:func:`_preview_job_outcome`) instead of assumed to be in
# flight. A build that already FINISHED and left the store empty is reported as failed,
# with its reason — not as a build that is still coming. Re-enqueueing there instead
# would put a polling client in a rebuild loop, one sandbox per build duration, on inputs
# that just failed. The exception is a result the site did not cause: an aborted job, an
# infrastructure failure (``sandbox_unavailable:*``: capacity stayed full, no sandbox), or
# a job that raised. That result is freed and the render queued again, a bounded number of
# times per render per hour per sandbox image rev (:func:`_clear_retryable_result`);
# otherwise a full org would pin every render that hit it to "capacity full" for the
# hour, long after a slot freed. That budget stops POLL loops, so an explicit build
# (``force``: the agent's ``run_site_build``) clears an infra result without spending it,
# at most once per pocket per :data:`FORCE_GUARD_SECONDS`.
#
# A JOB THAT RAISED IS REPORTED FOR WHAT IT RAISED (:func:`raised_job_reason`): arq's own
# timeout, arq refusing a run past ``max_tries`` (only capacity ``Retry``s spend tries), a
# sandbox the job never got (:class:`SandboxUnavailableError`), a supersede (only when
# :func:`was_superseded`; any other cancel is :data:`JOB_CANCELLED_REASON`), or our own
# crash (:data:`RUNG_JOB_CRASHED`). Each read of one logs its class and a redacted message once,
# and both jobs log their traceback before re-raising (:func:`_logs_its_raise`).
#
# WHICH ENGINES ARRIVE HERE IS DECIDED IN ``service.build_runs_async``, not here, and it is
# react-only today. The reason is the artifact, not the queue: an adapter-cloudflare build
# (ripple, dynamic svelte) emits pages rendered by a ``_worker.js`` whose imports sit
# outside the tarred directory, so the artifact cannot serve — which is why ``truth_lane``
# refuses to preview one. Widen that predicate only together with the artifact.
#
# ┌───────────────────────────────────────────────────────────────────────────────────┐
# │ WHY A DEDICATED ARQ FUNCTION AND NOT THE WORKSPACE-JOBS REGISTRY.                  │
# └───────────────────────────────────────────────────────────────────────────────────┘
#
# The registry route (``jobs.service.dispatch_job`` → ``execute_workspace_job`` →
# ``resolve_job``) is the established way to run durable work here, and the D1 provision
# job rides it. Three facts ruled it out for a build, in increasing order of weight:
#
#   1. ITS RESULT CONTRACT IS A POCKET-SPEC WRITEBACK. ``execute_workspace_job`` passes
#      a job's return through ``validate_job_result`` (state-only) and merges it into the
#      POCKET's rippleSpec, then stamps ``<action>_status``. A build's outcome belongs on
#      the SITE row (``build_status`` / ``build_reason``); riding the registry would mean
#      inventing a meaningless pocket partial to satisfy a contract we do not want.
#
#   2. ITS FAILURE PATH DELIBERATELY DESTROYS THE REASON. ``_safe_failure_message``
#      collapses any non-``CloudError`` raise to the fixed string ``"job failed"`` —
#      correct there, because a workspace-custom job's exception text is untrusted. But
#      SL-2 exists precisely to record WHICH rung failed, and a generic message is the
#      unactionable ``failed`` the whole slice is meant to eliminate.
#
#   3. THE TIMEOUT WOULD BE WRONG, AND IT IS ALREADY WRONG AT THE DEFAULTS. Every
#      registry job shares ONE budget: ``jobs.domain.job_timeout_seconds()``
#      (``POCKETPAW_JOB_TIMEOUT_SECONDS``, default 900s). A build needs
#      :func:`site_build_job_timeout_seconds` — the widest per-engine build budget plus
#      ``run_build``'s own exec slack plus the phases that sit outside the sandbox plus
#      the bounded memory-admission wait — 1290s at today's defaults, i.e. ALREADY
#      over the shared 900s. An arq cancellation at 900s kills the job before the
#      in-sandbox ``timeout(1)`` fires, so the sentinel is never written and a
#      healthy-but-slow build classifies as
#      ``infra_lost``: exactly the mis-report ``daytona_build``'s evidence design exists
#      to prevent. A dedicated ``arq.worker.func(timeout=...)`` derived from the same env
#      knob keeps the two coupled, which no registry job can do.
#
# It registers into the SAME worker process (``chat/runs/worker.py`` ``WorkerSettings``),
# which is the one arq entrypoint that is actually deployed — ``docs/internal/
# 2026-05-resumable-runs-deploy.md`` gives the start command and the dynamic-sites
# runbook confirms the provision job rides it. ``cloud/jobs/worker.py`` is not a second
# worker; it is the registry's entrypoint function, registered into that same settings
# class. So this costs no new deploy artifact, exactly like workspace jobs.
#
# ── THE ORDER OF THE BODY IS THE CONTRACT ───────────────────────────────────────────
#
#   1. SCAFFOLD LOCALLY (``_runner.generate``). Cheap, offline, no install — and doing
#      it here rather than in the sandbox means a scaffold failure costs no sandbox.
#   2. READ THE TREE into the ``{path: contents}`` map ``run_build`` uploads.
#   3. BUILD IN A FRESH SANDBOX (``run_build``), which installs, builds, tars, and
#      classifies against the sentinel.
#   4. GATE ON ``BuildRunResult.ok`` — never on ``classification.deployable``. That flag
#      is derived from the sentinel alone and stays True when the download returns zero
#      bytes, so gating on it would deploy nothing over something that was working. This
#      is wiring contract #1 from the SG-7 fault-ladder findings, discharged here.
#   5. SETTLE via ``build_state.settle`` and persist ``build_status`` + ``build_reason``.
#
# A THROWAWAY TEMP DIR, NOT THE PER-POCKET BUILD HOME. ``GeneratorClient`` scaffolds into
# a stable ``build_home()/<pocket_id>/`` so ``bun install`` caches (PERF-3). This lane
# must not: that directory carries the PREVIOUS build's ``node_modules`` and
# ``.svelte-kit``, and step 2 uploads what step 1 leaves on disk — so the cache would put
# a stale artifact and a 500 MB dependency tree on the wire. Its per-pocket lock is also
# per-PROCESS, and the worker is a different process from the web app, so the lock does
# not serialise us against a concurrent local build anyway. The install we pay for lives
# in the sandbox; there is nothing here worth caching.
#
# ``building`` COVERS THE SCAFFOLD, not just the sandbox. ``build_state``'s vocabulary
# says ``building`` means "a sandbox exists", and strictly the scaffold happens before
# one does. The row flips on CONSUMPTION instead, because the distinction that earns a
# state is "is this still waiting in the queue" — that is what ``queued`` was added for —
# and a fourth state for a step measured in single-digit seconds would buy a UI nothing.
# The staleness window covers the scaffold either way.
#
# ┌───────────────────────────────────────────────────────────────────────────────────┐
# │ ``build_reason`` IS ALWAYS ``"<rung>:<cause>"`` AND NEVER RAW STDERR.              │
# └───────────────────────────────────────────────────────────────────────────────────┘
#
# Both halves come from closed sets: the rung is a ``BuildOutcome`` (or one of the
# pre-sandbox rungs below), and the cause is ``BuildClassification.reason``, which the
# F7 ladder already proves is a lowercase machine-readable identifier for every
# condition the classifier can reach. ONE format rather than "rung, plus a cause when
# the user is to blame" so a consumer parses one shape.
#
# The stderr tail is NEVER one of those halves. A build's error text is the user's own
# code and can carry anything a config file can — a pasted token, an absolute path, a
# customer's source. It goes to the log, which is where an operator needs it, and the
# row carries only the fixed name. Same reasoning as ``jobs/worker.py``'s
# ``_safe_failure_message``, reached from the opposite direction: it had to throw the
# detail away, this has a bounded vocabulary to keep instead.
#
# AMENDED 2026-09-24 (PP-2) — ONE READER MAY NOW SEE PARSED BUILD TEXT: the authoring
# agent, which has to fix the code it wrote. The rule is exactly this:
#   * ``build_reason`` / ``Site.build_reason`` / the preview result's ``reason`` / every
#     ``/status`` and UI field stay ``"<rung>:<cause>"`` — unchanged, no stderr, ever.
#   * The PREVIEW job result's ``diagnostics`` (and the ``sandbox-<hash>`` record in
#     ``verify_store``) may carry file / line / col / message entries PARSED from the
#     stderr tail and from the browser harness — but only after
#     ``verify_diagnostics.finalize``: ``redact_output``, sandbox paths made relative,
#     ``site_key_*`` scrubbed, capped at 2 KB with a ``truncated`` marker.
#   * Those diagnostics are read only by ``verify.verify_site`` and returned only in
#     agent tool results. ``verify.status_summary`` reads counts, never messages.
#   * The PUBLISH job (``run_site_build``) is untouched: its stderr still goes to the
#     log alone.
#
# ┌───────────────────────────────────────────────────────────────────────────────────┐
# │ THE PER-SITE CAPTURE KEY IS SCRUBBED BEFORE THE INPUT LEAVES THIS PROCESS.         │
# └───────────────────────────────────────────────────────────────────────────────────┘
#
# ``daytona_runner``'s header records this as an obligation owed by whoever adds the
# lane's first caller — which is this module. A svelte scaffold substitutes the real
# per-site ``captureSignedKey`` into ``src/routes/api/submit/+server.ts``, and a canary
# build found it there and in the compiled server bundle. The decision that the key's
# exposure is acceptable rests entirely on it living only in a container that is then
# destroyed; uploading it into a third-party sandbox (and, before that, into a Redis
# payload) is a different question than the one this lane was cleared for.
#
# So :func:`scrub_build_input` blanks it, in BOTH the enqueue helper (so it never enters
# Redis) and the job (so a direct caller cannot skip the scrub). This costs nothing that
# is served: the compiled server route is absent from the deployable artifact on the
# svelte track, and react emits no server route at all. If lead capture comes back, the
# key must be injected at DEPLOY (wrangler ``[vars]``) rather than restored here.
#
# Edited 2026-09-04 (fix/queue-lanes, backend-perf C1): BOTH LANES NOW ENQUEUE ONTO
# THEIR OWN QUEUE, :data:`SITE_BUILD_QUEUE_NAME`, instead of arq's default. Nothing
# about a build changed; what changed is which ``max_jobs`` ceiling it competes for.
# Sharing the default queue meant sharing ONE cluster-wide limit of 10 with chat runs,
# workspace jobs and both /ship jobs, so ten concurrent publishes left chat with no
# slot at all and the eleventh request hung silently for up to half an hour.
#
# Three call sites move together and MUST stay together: both enqueues and the
# :func:`_preview_job_outcome` status read. arq scopes a job id to a queue, so a read
# left pointing at the default queue would find nothing, report ``building`` forever,
# and the client would poll a job that finished minutes ago.
#
# Edited 2026-09-24 (PP-2, feat/sites-verify-pipeline): THE PREVIEW JOB NOW VERIFIES.
#   * After a clean build, ``run_site_preview_build`` STORES the draft artifact first
#     (``run_build``'s ``on_artifact`` hook), then runs the paw-sites browser harness in
#     the SAME sandbox (``after_build`` → ``browser_check.run_in_sandbox``). The draft
#     preview is therefore up while the browser check runs, and a browser failure never
#     un-stores it: the page still compiled, and the editor still wants to show it.
#   * A newly accepted preview / html-verify job ABORTS the pocket's previous one
#     (:func:`_supersede_previous_job`, a per-pocket Redis pointer; the worker sets
#     ``allow_abort_jobs``). A render whose job was aborted is re-queued, not read as
#     failed, when its source comes back (:func:`_clear_retryable_result`).
#   * Each job logs its queue wait and its build / browser elapsed ms
#     (``sites.verify: layer=…``).
#   * Its result gains ``layers`` ({build, browser}), ``diagnostics`` ({errors, warnings})
#     and ``checked_at``, and the same report is written to ``verify_store`` under
#     ``sandbox-<content_hash>`` so a later ``verify_site`` of unchanged source spends no
#     sandbox. A UI pre-warm therefore warms the agent's verdict too.
#   * NEW job :func:`run_site_html_verify` for html, which has no build: generate the
#     raw tree locally, open a sandbox, run only the harness. Its id is deterministic over
#     ``(pocket_id, content_hash)`` for the same single-flight reason the preview job's is.
#   * :func:`site_preview_job_timeout_seconds` sizes the preview function's arq timeout
#     as the build budget PLUS ``browser_check.BROWSER_CHECK_BUDGET_SECONDS``, so arq
#     never reaps a job that is still inside its browser step.
#   * :func:`wait_for_preview_result` is the verify pipeline's way to block on a job:
#     ``arq.jobs.Job.result(timeout, poll_delay)`` on this lane's queue.
# The stderr rule below was amended to say exactly where build text may now go.
#
# Changes (2026-10-01, CN-4): the lazy arq pool getter is gone; the pool is the
# process-wide one in _core.redis_client (get_arq_pool), closed on shutdown.
"""SL-2 — the site-build arq job and its enqueue helper."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import math
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from arq.constants import result_key_prefix
from arq.jobs import Job, JobStatus
from arq.worker import JobExecutionFailed, Retry

from pocketpaw_ee.cloud._core.redis_client import get_arq_pool
from pocketpaw_ee.sites import admission, capacity
from pocketpaw_ee.sites import service as sites_service
from pocketpaw_ee.sites.build_state import BuildStatus, settle
from pocketpaw_ee.sites.daytona_build import resolve_build_timeout_seconds
from pocketpaw_ee.sites.daytona_runner import (
    EXEC_TIMEOUT_SLACK_SECONDS,
    BuildRunResult,
    run_build,
)
from pocketpaw_ee.sites.engines import needs_node_build, normalize_engine, static_output_rel
from pocketpaw_ee.sites.notify import notify_site, site_label
from pocketpaw_ee.sites.publish_gate import PublishBlocked
from pocketpaw_ee.sites.sandbox_reaper import label_value
from pocketpaw_ee.sites.verify_diagnostics import finalize, parse_build_stderr

logger = logging.getLogger(__name__)

#: The name the enqueue writes and ``WorkerSettings`` registers. Pinned as a constant
#: rather than left to ``__qualname__`` for the same reason ``execute_workspace_job``
#: pins its own: an enqueue name and a registration name that drift produce a job that
#: sits in Redis forever with no worker willing to claim it, and no error anywhere.
ARQ_FUNCTION_NAME = "run_site_build"

#: The preview lane's own registered name (SP-2). Separate from the publish job's for the
#: same reason the function is: a worker that registered one name for both would run a
#: preview payload through the publish job's signature.
PREVIEW_ARQ_FUNCTION_NAME = "run_site_preview_build"

#: PP-2 — the html verify job's registered name. html has no build, so its browser
#: check cannot ride the preview job; it gets its own sandbox job instead.
HTML_VERIFY_ARQ_FUNCTION_NAME = "run_site_html_verify"

#: The dedicated arq queue both site-build lanes ride (backend-perf C1).
#:
#: Before this, every lane the cluster runs — chat runs, workspace jobs, both
#: /ship jobs and both site builds — shared ONE queue and therefore ONE
#: ``max_jobs`` ceiling, default 10. Ten concurrent publishes left zero slots for
#: chat, and job 11 did not error: it sat in Redis behind a ``job_timeout`` of up
#: to 30 minutes while the user watched an SSE stream emit nothing. Builds are the
#: lane that bursts (a publish storm is one customer pressing Publish on ten sites)
#: and the lane that is slowest (1020s of budget at today's defaults), so builds are
#: what starves everything else rather than the other way round.
#:
#: A queue is only half a lane; the other half is a consumer. The settings live in
#: ``pocketpaw_ee.sites.build_worker`` and the process that runs both lanes in one
#: container is ``pocketpaw_ee.cloud.worker_supervisor``. Enqueueing here with no
#: consumer running is WORSE than sharing a queue: the job waits forever and
#: nothing anywhere says so.
#:
#: Namespaced, unlike ``GROWTH_QUEUE_NAME`` ("growth"), because arq uses this
#: string as the Redis key verbatim and this database also holds the realtime
#: bridge's keys. The growth name is left alone rather than made consistent —
#: renaming a live queue strands whatever is already sitting in it.
SITE_BUILD_QUEUE_NAME = "arq:queue:sites"

#: Engines this lane can build. Every one needs a per-site Node build AND emits its
#: output into a SUBDIRECTORY — ``artifact_tar_command`` refuses an engine whose output
#: is the project root, because an include-list cannot then exclude ``node_modules``.
#: html satisfies neither and needs no build at all, so it never belongs here. project
#: rides only the PREVIEW job (``project_build``); its publish deploys the stored draft.
#: ``tests/ee/sites/test_build_job.py`` fails if ``engines.py`` gains a buildable engine
#: this tuple misses, which is the drift a hand-written list would otherwise hide.
BUILDABLE_ENGINES: tuple[str, ...] = ("ripple", "svelte", "react", "project")

#: Added to the widest in-sandbox budget (plus ``run_build``'s own exec slack) to size
#: the arq function timeout. Covers everything OUTSIDE the sandbox's clock: the local
#: scaffold, sandbox create + wait, the upload, the artifact download, teardown.
#: Measured overhead is ~5s per build (react: 8.7s total against a 2.9s build), so this
#: is generous by two orders of magnitude on purpose — the same posture as
#: ``build_state.STALE_MARGIN``. An arq timeout's job is to reap a wedged job, and if it
#: fires first the sentinel is lost and a real verdict becomes ``infra_lost``.
OUT_OF_SANDBOX_MARGIN_SECONDS = 300

#: Directory names pruned from the uploaded tree. NOT belt-and-braces: a scaffold shares
#: a filesystem with whatever else wrote there, and both of these are the kind of thing
#: that turns a 200 KB upload into a 500 MB one (``node_modules``) or leaks history into
#: a sandbox (``.git``). Pruned during the walk rather than filtered after it, so a large
#: tree costs nothing to skip. The sandbox runs its own install; there is nothing here we
#: want to carry over.
SKIPPED_TREE_DIRS: frozenset[str] = frozenset({"node_modules", ".git"})

#: The generator-input key holding the per-site capture secret — see the module header
#: for why it never reaches a sandbox.
_SECRET_INPUT_KEYS: tuple[str, ...] = ("captureSignedKey",)

# ---------------------------------------------------------------------------
# Rungs this job reaches on its OWN, before the lane's classifier sees anything
# ---------------------------------------------------------------------------
#
# Deliberately NOT folded into ``BuildOutcome``. Those four describe what happened to a
# build that ran; these describe why one never did, and giving them borrowed names would
# make ``infra_lost`` mean both "we lost the container" (retry it) and "the engine cannot
# build here" (a routing bug — retrying it forever is the harm).

#: The engine cannot build in this lane at all. A routing bug, not a build failure.
RUNG_ENGINE_NOT_BUILDABLE = "engine_not_buildable"
#: The local scaffold raised. Nothing was billed and no sandbox was created.
RUNG_SCAFFOLD_FAILED = "scaffold_failed"
#: The scaffold reported success and wrote nothing. The empty-deploy failure, caught one
#: step earlier than ``artifact_empty`` catches it — before a sandbox exists to pay for.
RUNG_SCAFFOLD_EMPTY = "scaffold_empty"
#: ``run_build`` raised rather than returning a verdict: Daytona unconfigured, or the
#: sandbox could not be created. Nothing ran, so it is ours and retryable.
RUNG_SANDBOX_UNAVAILABLE = "sandbox_unavailable"
#: Daytona's build of the box image failed; every create fails until it changes.
IMAGE_BUILD_FAILED_REASON = f"{RUNG_SANDBOX_UNAVAILABLE}:{capacity.IMAGE_BUILD_FAILED_CAUSE}"
#: The classification cleared the build and the download delivered no bytes. Distinct
#: from the sentinel's ``artifact_empty`` because this one is a property of the TRANSFER,
#: so it is worth another attempt.
#:
#: Updated 2026-08-11: ``run_build`` now verifies the bytes and reports that same
#: condition as ``infra_lost:artifact_empty``, so this rung is no longer reached from that
#: path. It remains the guard for any OTHER result carrying ``deployable`` with no bytes —
#: see :func:`resolve_build_settlement` for why that is kept rather than removed.
RUNG_ARTIFACT_MISSING = "artifact_missing"
#: The enqueue itself failed after the row was already stamped ``queued``. Written by the
#: enqueue helper so the row lands TERMINAL instead of pinned in flight.
RUNG_ENQUEUE_FAILED = "enqueue_failed"
#: SL-3. The build produced a deployable artifact and the DEPLOY failed. Deliberately its
#: own rung rather than folded into ``build_failed``: nothing about the user's build was
#: wrong, so blaming it would send them to debug a site that compiles. Retryable — a
#: failed wrangler run or an unreachable Cloudflare is worth another publish.
RUNG_DEPLOY_FAILED = "deploy_failed"
#: SP-2. The preview build was clean and the artifact could not be turned into
#: ``{body_html, css}`` — a tar that unpacked to no ``index.html``, or a store write that
#: raised. Its own rung for the same reason :data:`RUNG_DEPLOY_FAILED` is: the user's
#: build compiled, so naming this a build failure would send them to debug working code.
RUNG_PREVIEW_UNREADABLE = "preview_unreadable"
#: A preview / html-verify job raised something we did not plan for: a bug on our side.
#: Not ``sandbox_unavailable`` (we may well have had one) and never the site's fault, so
#: it is budgeted like any raise and its user-facing sentence says so
#: (``capacity.JOB_CRASHED_REASON``).
RUNG_JOB_CRASHED = "job_crashed"
#: A job cancelled by something other than a newer edit: arq aborting it on a stale
#: abort mark, a worker shutdown or deploy. Budgeted like any raise (``raised``).
JOB_CANCELLED_REASON = f"{RUNG_JOB_CRASHED}:cancelled"


class SandboxUnavailableError(RuntimeError):
    """A preview / html-verify job's sandbox step raised for a reason other than
    capacity (Daytona unconfigured or refusing, a box that never started, a failed
    upload). Raised ``from`` the original so the worker log keeps it; its own message is
    the original's class and redacted text, because arq stores it in Redis. Read back as
    ``sandbox_unavailable:no_sandbox`` (:func:`raised_job_reason`)."""

    @classmethod
    def wrapping(cls, exc: BaseException) -> SandboxUnavailableError:
        """The wrapper for ``exc``: :class:`SandboxImageBuildFailedError` when Daytona's
        image build failed (logged at ERROR here, once per job, since only the job's
        raise wraps), else this class."""
        message = f"{type(exc).__name__}: {capacity.redact(str(exc), cap=_RAISED_LOG_CAP)}"
        if not capacity.is_image_build_failed(exc):
            return cls(message)
        logger.error(
            "sites: Daytona's build of the sandbox image failed and is cached, so every "
            "create fails until the image changes. Fix: bump PAW_DAYTONA_IMAGE_REV and "
            "restart the web service and the worker. (%s)",
            message,
        )
        return SandboxImageBuildFailedError(message)


class SandboxImageBuildFailedError(SandboxUnavailableError):
    """A create failed because Daytona's (cached) build of the box image failed
    (``SandboxState.BUILD_FAILED``). A subclass, so it survives arq's pickle into Redis
    and reads back as ``sandbox_unavailable:image_build_failed``, which is not retried."""


@dataclass(frozen=True)
class BuildSettlement:
    """What one attempt's verdict writes to the Site row.

    ``status`` is ``None`` when the attempt must STAY IN FLIGHT (a retryable rung with
    attempts left) — ``settle``'s contract, carried through unchanged, because writing a
    terminal status between attempts invites a second sandbox on top of the retry.
    ``reason`` is still populated in that case: it is what a log line needs even when
    nothing is persisted.
    """

    status: BuildStatus | None
    reason: str


def _settlement(
    rung: str,
    cause: str,
    *,
    retryable: bool,
    attempts_left: int,
) -> BuildSettlement:
    """Pair a rung with the status ``settle`` says it should leave on the row."""
    return BuildSettlement(
        status=settle(rung, retryable=retryable, attempts_left=attempts_left),
        reason=f"{rung}:{cause}",
    )


def resolve_build_settlement(result: BuildRunResult, *, attempts_left: int = 0) -> BuildSettlement:
    """Turn a finished ``run_build`` into the status + reason to persist.

    GATES ON ``result.ok``, NOT on ``result.classification.deployable``. The two disagree
    in exactly one case and it is the dangerous one: the sentinel promised bytes and the
    download delivered none, so ``deployable`` still reads True while ``ok`` reads False.
    A caller that trusted ``deployable`` would settle that row as ``built`` and hand a
    zero-byte artifact to the deploy, replacing a working site with a blank one.

    That case gets its OWN rung rather than the classifier's ``completed_ok``, because
    "the build worked and the bytes did not arrive" is retryable while ``completed_ok``
    is not — and a rung that lies about retryability either burns a publish that a second
    attempt would have fixed, or retries something no attempt can fix.

    Updated 2026-08-11: THE ``deployable``-BUT-NOT-``ok`` CASE NO LONGER ARRIVES FROM
    ``run_build``. That runner verifies the downloaded bytes itself and demotes the
    classification, so an empty download now reaches here already named
    ``infra_lost:artifact_empty`` — and a TRUNCATED one, which used to settle as ``built``
    because nothing compared the promise against what arrived, reaches here as
    ``infra_lost:artifact_truncated``. Both are more precise than this rung could be, so
    the first branch handles them.

    THE ``artifact_missing`` BRANCH STAYS ANYWAY, and not as decoration: this function's
    contract is over a ``BuildRunResult``, not over "a result that came from ``run_build``".
    A result assembled anywhere else — a future caller, a partial re-implementation, a test
    — can still carry ``deployable`` with no bytes, and the branch is what stops that being
    settled as ``built``. Deleting it would make the safe reading depend on an invariant
    held one module away.
    """
    classification = result.classification
    if result.ok:
        return _settlement(
            classification.outcome,
            classification.reason,
            retryable=classification.retryable,
            attempts_left=attempts_left,
        )
    if classification.deployable:
        return _settlement(
            RUNG_ARTIFACT_MISSING,
            "download_delivered_no_bytes",
            retryable=True,
            attempts_left=attempts_left,
        )
    return _settlement(
        classification.outcome,
        classification.reason,
        retryable=classification.retryable,
        attempts_left=attempts_left,
    )


def site_build_job_timeout_seconds() -> int:
    """The arq ``job_timeout`` for :func:`run_site_build`.

    The WIDEST engine's budget, not a per-call one: ``arq.worker.func`` takes a single
    number evaluated once at worker import, so a value sized on the narrowest engine
    would cancel the widest engine's healthy builds. See the module header for why this
    must not be the shared workspace-jobs timeout.

    Reads the same env knobs ``resolve_build_timeout_seconds`` reads, so an operator who
    lengthens a slow engine's build lengthens this too — on the next worker restart,
    which a deploy does anyway.
    """
    widest = max(resolve_build_timeout_seconds(engine) for engine in BUILDABLE_ENGINES)
    # Plus the longest ``admission.memory_lease`` wait, which runs before the build's
    # clock: an arq timeout that ate into the build budget would lose the sentinel.
    # ALWAYS added, whether or not admission is on. The arq registrations evaluate this
    # once at import while callers evaluate it later; making it depend on the admission
    # env var lets the two disagree inside one process (a test, or a worker whose env
    # changed). With admission off it only raises the ceiling on a wedged job.
    admission_wait = math.ceil(admission.MAX_WAIT_SECONDS)
    return widest + EXEC_TIMEOUT_SLACK_SECONDS + OUT_OF_SANDBOX_MARGIN_SECONDS + admission_wait


def site_preview_job_timeout_seconds() -> int:
    """The arq timeout for the preview job and the html verify job (PP-2).

    The build budget plus the in-sandbox browser step's own budget, read from the same
    knobs as :func:`site_build_job_timeout_seconds` so lengthening a slow engine's build
    lengthens this too.
    """
    from pocketpaw_ee.sites.browser_check import BROWSER_CHECK_BUDGET_SECONDS

    return site_build_job_timeout_seconds() + BROWSER_CHECK_BUDGET_SECONDS


def is_buildable_engine(engine: str | None) -> bool:
    """Can this lane build ``engine`` at all?

    Two independent conditions, both from ``engines.py``: the engine must need a Node
    build, and its output must land in a subdirectory. An engine failing either has no
    business reaching a sandbox — ``artifact_tar_command`` would refuse it anyway, but it
    would refuse it after the job had already been consumed and the row moved to
    ``building``, so the check belongs before any of that.
    """
    return needs_node_build(engine) and static_output_rel(engine) != "."


def scrub_build_input(generator_input: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``generator_input`` with the per-site capture secret blanked.

    See the module header for the full reasoning. Returns a NEW dict and never mutates
    the caller's — a publish holds the same input for its own local path, and quietly
    blanking a shared dict would strip the key from a build that is entitled to it.

    Only ``siteConfig`` is copied, because it is the only key mutated. A key the caller
    never set stays unset, so this does not add ``captureSignedKey: ""`` to an input that
    had no ``siteConfig`` at all.
    """
    raw_config = generator_input.get("siteConfig")
    if not isinstance(raw_config, dict):
        return dict(generator_input)
    site_config = dict(raw_config)
    for key in _SECRET_INPUT_KEYS:
        if site_config.get(key):
            site_config[key] = ""
    scrubbed = dict(generator_input)
    scrubbed["siteConfig"] = site_config
    return scrubbed


def read_generated_tree(project_dir: str) -> dict[str, str | bytes]:
    """Read a scaffolded project into the ``{relative_path: contents}`` map to upload.

    Bytes, never decoded text: a scaffold carries binary members (an imported site's
    assets, a lockfile), and ``run_build`` accepts either — so decoding would only create
    a way to fail on a file we do not need to read.

    Paths are POSIX-relative because they are joined onto the sandbox's project dir.
    A Windows-separated key would land as a single file with backslashes in its name and
    the build would fail looking for a directory that was never created.

    Symlinks are skipped rather than followed: the target is a file this function never
    inspected, and uploading it would put something outside the scaffold into the sandbox.
    """
    root = Path(project_dir)
    files: dict[str, str | bytes] = {}
    for current, dirnames, filenames in os.walk(root):
        # Prune, don't filter — descending into a cached node_modules to discard it is
        # the cost this exists to avoid.
        dirnames[:] = [name for name in dirnames if name not in SKIPPED_TREE_DIRS]
        for name in filenames:
            path = Path(current, name)
            if path.is_symlink() or not path.is_file():
                continue
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


# ---------------------------------------------------------------------------
# The job
# ---------------------------------------------------------------------------


async def run_site_build(
    ctx: dict[str, Any],
    workspace_id: str,
    site_id: str,
    generator_input: dict[str, Any],
    engine: str,
    timeout_seconds: int,
    *,
    deploy_inputs: dict[str, Any] | None = None,
    attempts_left: int = 0,
    _runner: Any = None,
    _client: Any = None,
    _deployer: Any = None,
) -> None:
    """arq job: scaffold, build in an ephemeral sandbox, and record the outcome.

    ``ctx`` is the arq worker context and is unused — every input the build needs is in
    the payload. ``timeout_seconds`` is passed rather than re-derived so the budget the
    enqueue measured its staleness window against is the SAME number the sandbox is held
    to; two independent reads of an env var can disagree across a config change and leave
    a live build outside its own window.

    ``attempts_left`` is what the caller has, not what it wishes it had — no retry loop
    exists in this lane, so it is 0 on every real enqueue and a retryable rung settles
    immediately. It is a parameter rather than a literal so ``settle``'s stay-in-flight
    branch is reachable the day an attempt loop lands, and testable before then.

    ``deploy_inputs`` is what the publish captured, carried through so the DEPLOY runs
    with the inputs of the publish that queued it rather than with whatever the pocket's
    draft has become since. When it is None the job builds and records the outcome and
    deploys nothing — the shape slice 2 shipped, still reachable and still tested,
    because a build whose result is only being verified is a real use of this lane.

    ``_runner`` / ``_client`` / ``_deployer`` are the test-injection seams (the convention
    the rest of ``sites`` uses): a generator runner exposing ``generate``, a Daytona
    client, and the deploy callback. None means the real thing.

    NEVER RAISES FOR A BUILD OUTCOME — a failed build, a timeout and a lost sandbox are
    all results, and the row is where they get recorded. It DOES re-raise when the sandbox
    could not be reached at all, after writing a terminal row: that is a condition an
    operator needs in the worker log, and the row is what keeps the site republishable
    meanwhile.
    """
    site = await sites_service.load_build_site(workspace_id, site_id)
    if site is None:
        # The site was deleted, or the id is bogus. Nothing to record on, and nothing to
        # be gained by raising — mirrors ``execute_workspace_job``'s missing-doc no-op.
        logger.warning("sites.build: no site %s in workspace %s — no-op", site_id, workspace_id)
        return

    if not is_buildable_engine(engine):
        # Refused before the row leaves ``queued``-or-``building`` for a sandbox: this is
        # a routing bug, and spending a sandbox to discover it would bill for a mistake
        # that was knowable from the payload.
        await _record(
            site,
            publishing=deploy_inputs is not None,
            _settlement(
                RUNG_ENGINE_NOT_BUILDABLE,
                normalize_engine(engine),
                retryable=False,
                attempts_left=attempts_left,
            ),
        )
        logger.error("sites.build: engine %r cannot build in this lane (site %s)", engine, site_id)
        return

    await sites_service.mark_build_running(site)

    # SL-4 — decided ONCE, from the payload, and used by both the tar's include-list and
    # the deploy's unpack. Deriving it twice is how the two end up disagreeing, and a
    # disagreement here unpacks an artifact into a directory the deployer does not read.
    from pocketpaw_ee.sites.generator_client import expected_static_output_rel

    artifact_rel = expected_static_output_rel(engine, generator_input)

    work_dir = tempfile.mkdtemp(prefix=f"paw-build-{site_id}-")
    try:
        try:
            project_dir = await _scaffold(generator_input, work_dir, runner=_runner)
        except Exception as exc:
            # The generator's own stderr can name paths and carry the user's content, so
            # the row gets the rung and the log gets the detail. A STRUCTURED refusal
            # (PP-2) names its closed-set code as the cause instead of the generic one.
            logger.exception("sites.build: scaffold failed for site %s", site_id)
            await _record(
                site,
                publishing=deploy_inputs is not None,
                _settlement(
                    RUNG_SCAFFOLD_FAILED,
                    scaffold_failure_cause(exc),
                    retryable=False,
                    attempts_left=attempts_left,
                ),
            )
            return

        files = read_generated_tree(project_dir)
        if not files:
            logger.error("sites.build: scaffold of site %s produced no files", site_id)
            await _record(
                site,
                publishing=deploy_inputs is not None,
                _settlement(
                    RUNG_SCAFFOLD_EMPTY,
                    "no_files_generated",
                    retryable=False,
                    attempts_left=attempts_left,
                ),
            )
            return

        logger.info(
            "sites.build: site %s scaffolded %d files (%d bytes) for a %s build",
            site_id,
            len(files),
            sum(len(contents) for contents in files.values()),
            normalize_engine(engine),
        )

        try:
            result = await run_build(
                files,
                engine=normalize_engine(engine),
                timeout_seconds=timeout_seconds,
                client=_client,
                artifact_rel=artifact_rel,
                labels=sandbox_labels(ctx, str(getattr(site, "pocket_id", "") or "")),
                **_publish_lease_hooks(ctx, site),
            )
        except Exception as exc:
            if capacity.is_capacity_error(exc):
                # The org is full, not down: wait for a slot (row stays ``queued``),
                # and only settle once the retry budget is spent.
                await _publish_capacity_wait(ctx, site, site_id, attempts_left)
                return
            # Nothing ran: Daytona unconfigured, or the sandbox could not be created.
            # Record it (so the site is immediately republishable and the row says why)
            # and re-raise so the worker log carries the real exception.
            logger.exception("sites.build: no sandbox for site %s", site_id)
            await _record(
                site,
                publishing=deploy_inputs is not None,
                _settlement(
                    RUNG_SANDBOX_UNAVAILABLE,
                    "run_build_raised",
                    retryable=True,
                    attempts_left=attempts_left,
                ),
            )
            raise
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    settlement = resolve_build_settlement(result, attempts_left=attempts_left)
    _log_outcome(site_id, result, settlement)

    # SL-3: a build that produced a deployable artifact still has to become a LIVE site.
    # The deploy runs BEFORE the row settles, so ``built`` never means "built but not
    # serving" — a status a client would reasonably read as done.
    if settlement.status == "built" and deploy_inputs is not None:
        try:
            await _deploy_built_artifact(
                result.artifact,
                engine=engine,
                deploy_inputs=deploy_inputs,
                deployer=_deployer,
                output_rel=artifact_rel,
            )
        except PublishBlocked as refusal:
            # The publish gate refused the built tree. Not a crash and not retryable:
            # nothing deployed, and the owner reads the findings on the build status.
            from pocketpaw_ee.sites import publish_gate

            logger.info("sites.build: publish gate refused site %s after a clean build", site_id)
            publish_gate.record_blocked(str(deploy_inputs.get("pocket_id") or ""), refusal.details)
            await _record(
                site,
                publishing=deploy_inputs is not None,
                _settlement(
                    RUNG_DEPLOY_FAILED,
                    "publish_blocked",
                    retryable=False,
                    attempts_left=attempts_left,
                ),
            )
            return
        except Exception:
            # The build worked and the deploy did not, so this is NOT a build failure —
            # but from the publisher's side nothing went live, and the row is the only
            # place that can say so. A terminal status is also what keeps the site
            # republishable; leaving ``built`` on a site that never deployed would read
            # as success forever.
            logger.exception("sites.build: deploy failed for site %s after a clean build", site_id)
            await _record(
                site,
                publishing=deploy_inputs is not None,
                _settlement(
                    RUNG_DEPLOY_FAILED,
                    "deploy_raised",
                    retryable=True,
                    attempts_left=attempts_left,
                ),
            )
            raise

    await _record(site, settlement, publishing=deploy_inputs is not None)
    if settlement.status == "built" and deploy_inputs is not None:
        await notify_site(
            site,
            kind="site_published",
            event_id=_build_event_id(site),
            title="Your site is live",
            body=f"{site_label(site)}: the new version is published.",
        )


def _publish_lease_hooks(ctx: Any, site: Any) -> dict[str, Any]:
    """``run_build``'s admission hooks for a publish: while the build waits for a memory
    lease the Site row reads ``queued`` / ``waiting_for_capacity`` (clock re-stamped, so
    the wait never reads as stale), then ``building`` once admitted. Both writes are
    conditional on the row still naming this job, so a newer publish is never clobbered."""
    job_id = ctx.get("job_id") if isinstance(ctx, dict) else None

    async def on_wait() -> None:
        await sites_service.mark_build_waiting(site, job_id=job_id, reason=capacity.WAITING_REASON)

    async def on_admit() -> None:
        await sites_service.mark_build_admitted(site, job_id=job_id)

    return {"on_lease_wait": on_wait, "on_lease_admit": on_admit}


async def _publish_capacity_wait(ctx: Any, site: Any, site_id: str, attempts_left: int) -> None:
    """Re-queue a publish refused for capacity, or settle it once the budget is spent.

    Raises ``Retry`` while tries remain, after stamping the row ``queued`` /
    ``waiting_for_capacity`` (re-stamping its clock, so the wait never reads as a stale
    build). The stamp is conditional on the row still naming THIS job: a newer publish
    that claimed the row means this one is superseded, and it stops without writing."""
    delay = capacity.next_retry_delay(ctx)
    if delay is not None:
        job_id = ctx.get("job_id") if isinstance(ctx, dict) else None
        if not await sites_service.mark_build_waiting(
            site, job_id=job_id, reason=capacity.WAITING_REASON
        ):
            logger.info("sites.build: site %s build %s superseded — not retrying", site_id, job_id)
            return
        logger.warning(
            "sites.build: Daytona capacity full for site %s; retrying in %.0fs (try %s)",
            site_id,
            delay,
            ctx.get("job_try"),
        )
        raise Retry(defer=delay)
    logger.warning("sites.build: Daytona capacity still full for site %s; giving up", site_id)
    await _record(
        site,
        publishing=True,
        _settlement(
            RUNG_SANDBOX_UNAVAILABLE,
            capacity.CAPACITY_CAUSE,
            retryable=True,
            attempts_left=attempts_left,
        ),
    )


async def _deploy_built_artifact(
    artifact: bytes | None,
    *,
    engine: str,
    deploy_inputs: dict[str, Any],
    deployer: Any = None,
    output_rel: str | None = None,
) -> None:
    """Materialise the artifact into a project-dir shape and run the deploy tail.

    THE ARTIFACT IS UNPACKED THROUGH ``artifact_preview.unpack_artifact``, not through a
    second extractor written here. That function is hardened against the two things a tar
    from customer content will eventually contain — a member that escapes its root
    (``../``, absolute, drive-qualified, a symlink) and a zip bomb — and every one of
    those guards has a mutation proving it fires. Hand-rolling an extractor for the deploy
    path would mean the deploy got the unproven copy.

    The tree is extracted UNDER the engine's static-output rel, because the deploy targets
    resolve their source as ``<project_dir>/<static_output_rel>`` while the tar is rooted
    AT that directory's contents. Extracting flat would deploy an empty dir.

    ``output_rel`` IS THE SAME PREDICTION THE TAR USED (SL-4), passed down rather than
    recomputed. svelte has two output dirs and the deploy targets probe for them in a
    fixed order (``engines.resolve_static_output_rel``), so extracting an adapter-static
    tree under the nominal ``.svelte-kit/cloudflare`` would still be FOUND — by accident,
    because the probe falls through to it — while reporting the wrong adapter to anything
    that asks. Threading the one value the tar was built from keeps the pack and the
    unpack unable to disagree. ``None`` keeps the nominal value, so react is unchanged.

    ── THE SERVER-ENTRY REFUSAL (the obligation this docstring used to only record) ─────

    ``unpack_artifact``'s skip list DROPS ``_worker.js``. That list is written for a
    PREVIEW, where a worker is noise the preview server cannot run anyway — and it was
    harmless here only while this path was react-only, since react emits no server entry.
    Widening the gate past react is exactly the event the previous version of this
    docstring warned about, so the warning is now a check.

    An artifact carrying a server entry is REFUSED rather than unpacked, because for an
    engine whose worker IS the site, silently dropping it deploys a shell that cannot
    start — a working site replaced by a broken one, with every status reporting success.
    Refusing settles the row as a deploy failure instead, which is recoverable and true.

    It should be unreachable: ``service.build_runs_async`` keeps dynamic svelte and ripple
    out of this lane precisely because their artifacts are worker-rendered. "Unreachable"
    is the reason to check it, not a reason to skip it — the gate reads a prediction, and
    this reads what actually arrived.
    """
    if not artifact:
        # ``settle`` only reaches ``built`` via ``BuildRunResult.ok``, which requires
        # bytes, so this is unreachable rather than tolerated — and it is checked anyway,
        # because "deploy whatever arrived" is how an empty deploy happens.
        raise RuntimeError("refusing to deploy an empty artifact")

    from pocketpaw_ee.sites import artifact_preview
    from pocketpaw_ee.sites import service as _service
    from pocketpaw_ee.sites.engines import static_output_rel

    _refuse_server_entry(artifact, engine=engine, site_id=deploy_inputs.get("site_id"))

    rel = output_rel or static_output_rel(engine)
    deploy = deployer or _service.deploy_prebuilt_site
    project_dir = tempfile.mkdtemp(prefix="paw-deploy-")
    try:
        unpacked = artifact_preview.unpack_artifact(artifact, Path(project_dir, rel))
        logger.info(
            "sites.build: materialised %d entries (%d bytes) under %s for the deploy of site %s",
            unpacked.entries,
            unpacked.bytes_written,
            rel,
            deploy_inputs.get("site_id"),
        )
        await deploy(project_dir=project_dir, deploy_inputs=deploy_inputs)
    finally:
        shutil.rmtree(project_dir, ignore_errors=True)


def _refuse_server_entry(artifact: bytes, *, engine: str, site_id: Any) -> None:
    """Raise when the artifact carries a ``_worker.js`` the unpack would silently drop.

    Reads the tar's MEMBER NAMES only — no extraction, no decompression of contents beyond
    what the index needs — so this cannot itself become the zip-bomb surface
    ``unpack_artifact`` is hardened against.

    ``_worker.js`` is matched as a path COMPONENT rather than a filename, because
    adapter-cloudflare emits it as a DIRECTORY (``_worker.js/chunks/0.js``) once an app is
    large enough. ``engines.resolve_emits_server_worker`` had to learn the same thing from
    the other side; a check keyed on a file would report "no worker" for exactly the
    biggest, most broken-if-dropped sites.

    An UNREADABLE archive is not this function's failure to report: ``verify_artifact``
    already rejects one upstream with a reason of its own, so re-raising here would
    relabel a known condition. Pass and let the unpack speak.
    """
    import tarfile
    from io import BytesIO

    try:
        with tarfile.open(fileobj=BytesIO(artifact), mode="r:gz") as tar:
            names = tar.getnames()
    except Exception:  # noqa: BLE001 — see the docstring; not our condition to report
        return
    for name in names:
        if any(part == "_worker.js" for part in name.replace("\\", "/").split("/")):
            raise RuntimeError(
                f"refusing to deploy a {normalize_engine(engine)} artifact carrying a "
                f"server entry ({name}) — the unpack would drop it and deploy a shell "
                f"that cannot start (site {site_id})"
            )


async def _scaffold(generator_input: dict[str, Any], out_dir: str, *, runner: Any = None) -> str:
    """Run the pure scaffold step and return the generated project dir.

    Scrubbed AGAIN here, not only at the enqueue: a direct caller (a test, a future
    re-drive of a stored payload) must not be able to skip the scrub by not going through
    the helper. Doing it twice is free; doing it once in the wrong place is a leak.
    """
    if runner is None:
        from pocketpaw_ee.sites.generator_client import _SubprocessRunner

        runner = _SubprocessRunner()
    generated = await runner.generate(scrub_build_input(generator_input), out_dir)
    return str(generated["projectDir"])


async def _record(site: Any, settlement: BuildSettlement, *, publishing: bool = False) -> None:
    """Persist a settlement, or persist NOTHING when the attempt stays in flight.

    ``status is None`` is the stay-in-flight case, and writing anything there would be
    the bug ``settle`` returns an optional to prevent: a terminal status between attempts
    reads to ``should_enqueue`` as "free to re-publish" and invites a second sandbox on
    top of the retry.
    """
    if settlement.status is None:
        logger.info(
            "sites.build: %s stays in flight (%s) — no status written",
            site.id,
            settlement.reason,
        )
        return
    await sites_service.record_build_outcome(
        site, status=settlement.status, reason=settlement.reason
    )
    if publishing and settlement.status == "failed":
        await notify_site(
            site,
            kind="site_publish_failed",
            event_id=_build_event_id(site),
            title="Your site couldn't publish",
            body=f"{site_label(site)}: {_publish_failure_line(settlement.reason)}",
        )


def _build_event_id(site: Any) -> str:
    """One publish = one job id; an arq re-run of the same job keeps it."""
    return str(getattr(site, "build_job_id", None) or getattr(site, "build_started_at", ""))


def _publish_failure_line(reason: str) -> str:
    """A plain line for the bell. The rung itself never reaches the body."""
    rung = reason.split(":", 1)[0]
    if reason == f"{RUNG_DEPLOY_FAILED}:publish_blocked":
        return "the publish check stopped it. Open the site to see why."
    if rung == RUNG_DEPLOY_FAILED:
        return "it built, but going live failed. Try publishing again."
    if rung in (RUNG_SANDBOX_UNAVAILABLE, RUNG_ENQUEUE_FAILED, RUNG_JOB_CRASHED):
        return "the build server wasn't available. Try publishing again."
    return "the build failed. Open the site to see what went wrong."


def _log_outcome(site_id: str, result: BuildRunResult, settlement: BuildSettlement) -> None:
    """Log the verdict, its timings, and the stderr tail the row must not carry."""
    classification = result.classification
    logger.info(
        "sites.build: site %s → %s (%s) artifact=%dB timings=%s",
        site_id,
        settlement.status,
        settlement.reason,
        result.artifact_bytes,
        result.timings.as_dict(),
    )
    if classification.stderr_tail and settlement.status != "built":
        # The one place the build's own error text belongs: an operator (or the user,
        # via a support path) needs it to act, and the row cannot carry it safely.
        logger.warning(
            "sites.build: site %s stderr tail (%s): %s",
            site_id,
            settlement.reason,
            classification.stderr_tail,
        )


# ---------------------------------------------------------------------------
# The enqueue
# ---------------------------------------------------------------------------

# The process-wide arq pool (one pool, closed on shutdown) lives in
# _core.redis_client. ``_get_pool`` is this module's name for it: callers and
# tests monkeypatch it here.
_get_pool = get_arq_pool


def _mint_job_id(site_id: str) -> str:
    """A unique arq job id, minted BEFORE the enqueue so it can be persisted with the
    queued stamp in one write.

    Deliberately NOT deterministic per site. arq refuses an enqueue whose id already has
    a job or a RESULT in Redis (results live for ``keep_result``, an hour by default), so
    a stable id would silently refuse every rebuild for an hour after a build finished —
    a single-flight guard we did not ask for, enforced in the wrong layer, and invisible
    because the refusal is a ``None`` return rather than an error.
    """
    return f"site-build-{site_id}-{uuid.uuid4().hex}"


async def enqueue_site_build(
    site: Any,
    *,
    engine: str,
    generator_input: dict[str, Any],
    deploy_inputs: dict[str, Any] | None = None,
    timeout_seconds: int | None = None,
    _pool_override: Any = None,
) -> str | None:
    """Enqueue a build for ``site``; return the job id, or ``None`` when one is in flight.

    The workspace and site id are read OFF THE DOC rather than taken as parameters. That
    is a tenancy decision, not a convenience: a caller that could pass a workspace
    alongside a doc could pass a mismatched pair, and the job would then load — and write
    — under the workspace it was told rather than the one the row belongs to.

    Order, and why each step is where it is:

      1. CLAIM the slot: stamp ``queued`` + the clock + the job id in ONE CONDITIONAL
         write, BEFORE the enqueue. Conditional because the gate and the stamp used to be
         two steps — read ``should_enqueue``, then write — and every publish arriving
         between them read the same pre-stamp row, passed the gate correctly, and opened
         its own sandbox: 8 concurrent publishes of one site produced 8 sandboxes. The
         precondition (``build_state.claim_precondition``) puts the decision inside the
         write so the database picks one winner; the losers return ``None`` having written
         nothing. Before the enqueue, because a worker that claimed the job first would
         write a terminal status and then have this stamp land on top of it, pinning a
         finished build in ``queued`` forever. One write, because the job id is minted here
         rather than read back off the enqueue, so there is no second write to race with
         the job.
      2. ENQUEUE. On ANY failure — a dead Redis, or arq refusing the id — roll the row to
         a terminal status and re-raise. Skipping the rollback is what pins a row in
         ``queued`` behind an enqueue that never happened, and the claim would then refuse
         every publish of this site until the staleness window lapsed.

    ``timeout_seconds`` defaults to the engine's resolved budget and is passed on to the
    job, so the window the guard measures and the budget the sandbox is held to are one
    number decided once.
    """
    workspace_id = site.workspace
    site_id = str(site.id)
    timeout = (
        timeout_seconds if timeout_seconds is not None else resolve_build_timeout_seconds(engine)
    )

    # The claim IS the gate. There is deliberately no ``should_enqueue`` pre-check in
    # front of it: a second reader of the same rule would be free but would also invite
    # the next reader of this code to believe the read is what protects the site, which is
    # the belief that cost 8 sandboxes. One gate, and it is the conditional write.
    job_id = _mint_job_id(site_id)
    claimed = await sites_service.claim_build_queued(site, job_id=job_id, timeout_seconds=timeout)
    if not claimed:
        logger.info(
            "sites.build: site %s already has a build in flight (%s) — not enqueueing",
            site_id,
            getattr(site, "build_status", None),
        )
        return None

    try:
        pool = _pool_override or await _get_pool()
        job = await pool.enqueue_job(
            ARQ_FUNCTION_NAME,
            workspace_id,
            site_id,
            scrub_build_input(generator_input),
            normalize_engine(engine),
            timeout,
            _job_id=job_id,
            _queue_name=SITE_BUILD_QUEUE_NAME,
            # Rides as a kwarg so the positional payload stays exactly what slice 2
            # shipped, and a build queued for verification alone (no deploy) simply omits
            # it. arq forwards any non-underscore kwarg to the function.
            deploy_inputs=deploy_inputs,
        )
        if job is None:
            # arq returns None when the id already exists. With a uuid-tailed id that
            # should be impossible, so treat it as a failed enqueue rather than assuming
            # a build is coming — a row left in ``queued`` for a job nobody will run is
            # the exact failure the rollback below exists to prevent.
            raise RuntimeError(f"arq refused job id {job_id!r} — a job with that id exists")
    except Exception:
        logger.exception("sites.build: enqueue failed for site %s", site_id)
        # Best-effort, and its own suppression: the raise below is what the caller acts
        # on, and a rollback that failed must not replace it with a second error.
        with contextlib.suppress(Exception):
            await sites_service.record_build_outcome(
                site,
                status="failed",
                reason=f"{RUNG_ENQUEUE_FAILED}:pool_or_enqueue_raised",
            )
        raise

    logger.info("sites.build: queued build %s for site %s (%ds budget)", job_id, site_id, timeout)
    return job_id


# ---------------------------------------------------------------------------
# The PREVIEW lane (SP-2) — same sandbox, no Site row, and the artifact becomes
# ``{body_html, css}`` in the native-artifact store instead of a deploy.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PreviewBuildEnqueue:
    """What :func:`enqueue_preview_build` tells its caller to put on the wire.

    ``status`` reuses the publish lane's vocabulary verbatim (``queued`` / ``building`` /
    ``failed``) because the frontend already codes to it, and SL-3's contract that an
    UNRECOGNISED status means in-progress only holds while nobody mints a second
    vocabulary for the same idea.

    ``reason`` is populated on ``failed`` only, and carries a RUNG — never stderr. The
    same rule ``Site.build_reason`` follows, for the same reason: this value crosses to a
    client, and a build's error text is the user's own content.

    ``previous_attempt`` is ``True`` when that ``failed`` is a stored infrastructure
    result this call did not retry (budget spent, a forced retry inside its guard, a
    sticky image failure without force): an earlier attempt's outcome, not this one's.
    """

    job_id: str
    status: str
    reason: str | None = None
    previous_attempt: bool = False


def _preview_job_id(pocket_id: str, content_hash: str) -> str:
    """The arq id for one pocket's one render — and, being unique per render, the lane's
    single-flight guard.

    DELIBERATELY DETERMINISTIC, which is the opposite of :func:`_mint_job_id` and for a
    reason that inverts its argument. There the id names a SITE, so a stable one refuses
    every rebuild of that site for as long as a result lives. Here it names the exact
    ``(pocket, render inputs)`` pair the store is keyed on, so "a job with this id already
    exists" is exactly the question the caller is asking: is this render already being
    built? A uuid tail would answer "no" every time and open a sandbox per poll.

    The content hash is a sha256 hex digest, so the id is bounded and contains nothing
    that needs escaping.
    """
    return f"site-preview-{pocket_id}-{content_hash}"


#: How much of a raised job's message reaches a log line.
_RAISED_LOG_CAP = 300
#: arq's ``JobExecutionFailed`` text when a job is picked up past ``max_tries``.
_MAX_TRIES_TEXT = "retries exceeded"
#: (job id, finish time) pairs whose raise was already logged by this process.
_LOGGED_RAISES: dict[tuple[str, Any], None] = {}
_LOGGED_RAISES_CAP = 1024


def raised_job_reason(exc: BaseException | None, *, superseded: bool = False) -> str:
    """The ``"<rung>:<cause>"`` for a preview / html-verify job that RAISED ``exc``.

    * ``TimeoutError`` (arq's ``asyncio.wait_for`` hit the function timeout) →
      ``timed_out:job_timeout``.
    * ``JobExecutionFailed("max N retries exceeded")`` → ``sandbox_unavailable:capacity``.
      Only a capacity ``Retry`` spends a try on these functions, so arq refusing the
      next pickup is a capacity wait that ran out (a worker restart mid-wait re-runs
      the job and spends one more, which is how the last try never gets to settle).
    * :class:`SandboxImageBuildFailedError` → ``sandbox_unavailable:image_build_failed``.
    * any other :class:`SandboxUnavailableError` → ``sandbox_unavailable:no_sandbox``.
    * ``CancelledError`` → :data:`SUPERSEDED_REASON` only when ``superseded`` (the
      caller checked :func:`was_superseded`), else :data:`JOB_CANCELLED_REASON`.
    * anything else → ``job_crashed:unhandled_exception``.
    """
    if isinstance(exc, asyncio.CancelledError):
        return SUPERSEDED_REASON if superseded else JOB_CANCELLED_REASON
    if isinstance(exc, TimeoutError):
        return capacity.JOB_TIMEOUT_REASON
    if isinstance(exc, JobExecutionFailed) and _MAX_TRIES_TEXT in str(exc):
        return f"{RUNG_SANDBOX_UNAVAILABLE}:{capacity.CAPACITY_CAUSE}"
    if isinstance(exc, SandboxImageBuildFailedError):
        return IMAGE_BUILD_FAILED_REASON
    if isinstance(exc, SandboxUnavailableError):
        return f"{RUNG_SANDBOX_UNAVAILABLE}:{capacity.NO_SANDBOX_CAUSE}"
    return capacity.JOB_CRASHED_REASON


def _log_raised_result(job_id: str, info: Any, *, superseded: bool = False) -> None:
    """WARNING, once per job result in this process, naming what a failed job raised:
    class and redacted, capped message. The worker's traceback is in the worker log
    (:func:`_logs_its_raise`); this line is what the API side sees."""
    key = (job_id, getattr(info, "finish_time", None))
    if key in _LOGGED_RAISES:
        return
    if len(_LOGGED_RAISES) >= _LOGGED_RAISES_CAP:
        _LOGGED_RAISES.pop(next(iter(_LOGGED_RAISES)))
    _LOGGED_RAISES[key] = None
    exc = info.result
    logger.warning(
        "sites.preview: job %s raised %s (reported as %s): %s",
        job_id,
        type(exc).__name__,
        raised_job_reason(exc, superseded=superseded),
        capacity.redact(str(exc), cap=_RAISED_LOG_CAP),
    )


def _logs_its_raise(lane: str) -> Any:
    """Log a job's unexpected raise with its traceback before arq records it.

    arq stores the exception and logs it on its own logger, which our log pipeline does
    not surface, so a crash used to be visible nowhere. ``Retry`` (a capacity wait),
    cancellation (an abort, arq's timeout, a worker shutdown) and
    :class:`SandboxUnavailableError` (already logged where it is raised) pass through.

    arq's timeout reaches the body as a cancellation, so a ``TimeoutError`` escaping it is
    OUR code's (an SDK call or await with its own deadline). It is re-raised as a
    ``RuntimeError`` from the original, so ``timed_out:job_timeout`` only ever means
    arq's limit and this reads as ``job_crashed``."""

    def wrap(fn: Any) -> Any:
        @functools.wraps(fn)
        async def run(ctx: Any, pocket_id: str, *args: Any, **kwargs: Any) -> Any:
            try:
                return await fn(ctx, pocket_id, *args, **kwargs)
            except (Retry, SandboxUnavailableError):
                raise
            except Exception as exc:
                job_id = ctx.get("job_id") if isinstance(ctx, dict) else None
                logger.exception("sites.%s: job %s for pocket %s crashed", lane, job_id, pocket_id)
                if isinstance(exc, TimeoutError):
                    raise RuntimeError("the job body raised TimeoutError") from exc
                raise

        return run

    return wrap


async def _preview_job_outcome(pool: Any, job_id: str) -> tuple[str, str | None]:
    """Read a REFUSED enqueue: is that id an in-flight build, or one that already ended?

    Looked up on the module by :func:`enqueue_preview_build` (the ``_default_prewarm_scheduler``
    convention) so a test can substitute it without faking arq's Redis surface.

    Three answers, and the middle one is why this function exists at all:

      * still queued / running → ``building``. The polling case, and the common one.
        A running job still waiting for a memory lease (``admission.is_waiting``) reads
        ``queued`` / ``waiting_for_capacity``, the same as one deferred for capacity.
      * COMPLETE → the store missed, so whatever that job did it did not leave a usable
        artifact: report ``failed`` with its rung. Reporting ``building`` here would spin
        a client forever on a build that is over; re-enqueueing would rebuild identical
        inputs on a loop.
      * gone (a result that expired between the enqueue and this read) → ``building``.
        A pure race, and the next poll enqueues cleanly because the id is free again.
    """
    job = Job(job_id, pool, _queue_name=SITE_BUILD_QUEUE_NAME)
    status = await job.status()
    if status is JobStatus.deferred:
        # Nothing on this lane enqueues with a delay, so a deferred job is one that
        # ``preview_capacity_outcome`` put back to wait for a Daytona slot.
        return "queued", capacity.WAITING_REASON
    if status is JobStatus.in_progress and await admission.is_waiting(pool, label_value(job_id)):
        # Running, but still queued for room in the sites memory budget.
        return "queued", capacity.WAITING_REASON
    if status is not JobStatus.complete:
        return "building", None
    info = await job.result_info()
    if info is None:
        return "building", None
    if not info.success:
        # The job raised. Report what it raised; the exception text can name paths, so
        # only the rung travels, and the class + redacted text go to the log.
        superseded = await _result_superseded(pool, job_id, info)
        _log_raised_result(job_id, info, superseded=superseded)
        return "failed", raised_job_reason(info.result, superseded=superseded)
    result = info.result
    if isinstance(result, dict):
        return str(result.get("status") or "failed"), result.get("reason")
    return "failed", "preview_result_unreadable"


def _store_preview_artifact(
    artifact: bytes,
    *,
    engine: str,
    pocket_id: str,
    content_hash: str,
    output_rel: str,
    store: Any,
) -> None:
    """Turn the built tar into ``{body_html, css}`` and cache it under the content hash,
    together with the full static tree + its preview token for the draft preview
    origin (``preview_origin``) when the store can hold them.

    The preview lane's answer to :func:`_deploy_built_artifact`, and it borrows that
    function's two hard-won decisions rather than re-deciding them: the tar is unpacked
    through ``artifact_preview.unpack_artifact`` (the extractor whose path-escape and
    zip-bomb guards each have a mutation proving they fire), and it is unpacked UNDER
    ``output_rel`` — the same rel the tar was PACKED from — because the reader probes for
    the engine's static output dir and a flat extraction leaves it nothing to find.

    THE SERVER-ENTRY REFUSAL THE DEPLOY MAKES IS DELIBERATELY ABSENT. There it matters
    because dropping ``_worker.js`` deploys a shell that cannot start. Here nothing is
    deployed and the reader only ever opens ``index.html``, which is the same file the
    inline arm build read off disk — so a worker-rendered site previews exactly as
    poorly as it did before this lane existed, and no worse.

    Synchronous, and deliberately: every step is blocking work (untar, read, write) and
    the store seam (``service._default_artifact_store``) is sync — the same one
    ``get_native_artifact`` reads through, so an S3 or other backend swapped in there is
    picked up here for free. An ``async def`` with no awaits would only add indirection.

    Raises on an unreadable tree or a failed read; the caller settles that as
    :data:`RUNG_PREVIEW_UNREADABLE`.
    """
    from pocketpaw_ee.sites import artifact_preview, preview_origin
    from pocketpaw_ee.sites.engines import resolve_static_output_rel

    project_dir = tempfile.mkdtemp(prefix="paw-preview-")
    try:
        unpacked = artifact_preview.unpack_artifact(artifact, Path(project_dir, output_rel))
        body_html, css = sites_service._read_native_artifact(project_dir, engine)
        # The FULL static tree for the draft preview origin, re-packed from the
        # guarded extraction (so no link, escape or ``_worker.js`` reaches the store).
        dist = (
            preview_origin.pack_dir(
                Path(project_dir, resolve_static_output_rel(project_dir, engine))
            )
            if preview_origin.store_supports_preview(store)
            else None
        )
        logger.info(
            "sites.preview: materialised %d entries (%d bytes) under %s for pocket %s",
            unpacked.entries,
            unpacked.bytes_written,
            output_rel,
            pocket_id,
        )
    finally:
        shutil.rmtree(project_dir, ignore_errors=True)
    # Draft files + token BEFORE the body/css entry: a reader that sees the entry
    # must also see the preview URL, or it would rebuild a draft that just landed.
    if dist is not None:
        preview_origin.publish_draft(store, pocket_id, content_hash, dist)
    store.write(pocket_id, content_hash, body_html, css)


def _now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


def _layer(status: str, reason: str = "") -> dict[str, str]:
    return {"status": status, "reason": reason} if reason else {"status": status}


def _build_layer(result: BuildRunResult, settlement: BuildSettlement) -> dict[str, str]:
    """The build layer's verdict from a finished ``run_build`` (PP-2).

    Only a build the classifier blames on the USER (``build_failed``) is ``failed``. A
    timeout or a lost sandbox is ours, so the build is ``unverified`` — reporting it as
    the author's failure would send the agent to fix code that may be fine.
    """
    if settlement.status == "built":
        return _layer("passed")
    classification = result.classification
    if classification.outcome == "build_failed" and classification.blames_user:
        return _layer("failed", settlement.reason)
    if classification.outcome == "timed_out":
        return _layer("unverified", "timeout")
    return _layer("unverified", "sandbox_unavailable")


def _sandbox_report(
    content_hash: str,
    *,
    build: dict[str, str],
    browser: dict[str, str],
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The build + browser layers and their FINALIZED diagnostics (redacted, capped)."""
    clean_errors, clean_warnings = finalize(errors, warnings or [])
    return {
        "content_hash": content_hash,
        "layers": {"build": build, "browser": browser},
        "diagnostics": {"errors": clean_errors, "warnings": clean_warnings},
        "checked_at": _now_iso(),
    }


def _write_sandbox_report(
    pocket_id: str, content_hash: str, report: dict[str, Any], store: Any
) -> None:
    """Best-effort write of the job's report to ``verify_store``."""
    from pocketpaw_ee.sites import verify_store

    try:
        target = store if store is not None else verify_store.default_verify_store()
        target.write(pocket_id, verify_store.sandbox_key(content_hash), report)
    except Exception:  # noqa: BLE001 — a lost record costs a re-verify, nothing more
        logger.warning("sites.preview: could not record the verify report for %s", pocket_id)


def scaffold_failure_cause(exc: BaseException) -> str:
    """The ``<cause>`` half of a ``scaffold_failed`` rung (PP-2, closing PP-4's gap).

    A structured generator refusal names its code — ``reserved_path``,
    ``dependency_policy``, ``engine_unsupported``, ``invalid_input`` — which is a closed
    set paw-sites owns (contract §3), so it is safe on the row and in ``/status``. Any
    other raise stays ``generator_raised``: its text is not a bounded vocabulary.
    """
    from pocketpaw_ee.sites.generator_client import (
        AUTHOR_FIXABLE_GENERATOR_CODES,
        GeneratorRefused,
    )

    if isinstance(exc, GeneratorRefused) and exc.code in AUTHOR_FIXABLE_GENERATOR_CODES:
        return exc.code
    return "generator_raised"


def _scaffold_error_entry(exc: BaseException) -> dict[str, Any]:
    """A scaffold refusal as a diagnostic.

    ``GeneratorRefused`` carries paw-sites' structured ``{error, code}`` (contract §3) — a
    deliberate refusal written for the author, so it is a STATIC-layer error. Anything
    else is reported by class name only: its text is not known to be safe.
    """
    from pocketpaw_ee.sites.generator_client import GeneratorRefused

    if isinstance(exc, GeneratorRefused):
        return {"layer": "static", "code": exc.code, "message": exc.message}
    return {"layer": "build", "code": "scaffold_failed", "message": type(exc).__name__}


@_logs_its_raise("preview")
async def run_site_preview_build(
    ctx: dict[str, Any],
    pocket_id: str,
    content_hash: str,
    generator_input: dict[str, Any],
    engine: str,
    timeout_seconds: int,
    *,
    _runner: Any = None,
    _client: Any = None,
    _store: Any = None,
    _verify_store: Any = None,
    _harness: Any = None,
) -> dict[str, Any]:
    """arq job: build a pocket's ARMED draft in a sandbox, browser-check it, and cache
    the native artifact.

    The same five steps :func:`run_site_build` runs — scaffold, refuse an empty tree,
    build, classify, act on the verdict — with the last step writing ``{body_html, css}``
    to the native-artifact store instead of deploying. ``ctx`` is unused; everything the
    build needs rides the payload.

    ``content_hash`` is carried rather than recomputed. It is the store key AND this
    job's id, and it was computed in the web process from the pocket read that decided to
    enqueue. Recomputing it here from the payload would let a source that changed between
    the enqueue and the run write this build's output under the NEW hash — caching a
    render of the old source as if it were the new one.

    RETURNS THE SETTLEMENT RATHER THAN WRITING IT. With no Site row there is nowhere to
    record, so the outcome lives in the arq result — which is what a refused enqueue
    reads (:func:`_preview_job_outcome`) to tell a poller "this render already failed"
    instead of spinning it. The returned ``reason`` is a rung and never stderr, because
    it crosses to a client.

    PP-2: the result ALSO carries ``layers`` / ``diagnostics`` / ``checked_at`` — the
    build and browser verdicts and their scrubbed, capped diagnostics (see the module
    header's amended stderr rule) — and writes the same report to ``verify_store``. Those
    fields are for ``verify.verify_site`` only; the UI path
    (:func:`_preview_job_outcome`) reads ``status`` / ``reason`` and nothing else.
    ``_harness`` substitutes the in-sandbox browser hook and ``_verify_store`` the report
    store (tests).

    NEVER RAISES FOR A BUILD OUTCOME, matching the publish job: a failed build, a timeout
    and a lost sandbox are results. It DOES raise :class:`SandboxUnavailableError` when
    the sandbox could not be reached at all — the worker log is where that condition
    belongs, and ``_preview_job_outcome`` maps it back to ``sandbox_unavailable:no_sandbox``.
    Any other raise is logged with its traceback (:func:`_logs_its_raise`) and read back
    as ``job_crashed`` (:func:`raised_job_reason`).
    """
    if normalize_engine(engine) == "project":
        # The project engine has no scaffold and its own bundle/record shape.
        from pocketpaw_ee.sites import project_build

        return await project_build.run_project_preview_build(
            ctx,
            pocket_id,
            content_hash,
            generator_input,
            timeout_seconds,
            _client=_client,
            _store=_store,
            _verify_store=_verify_store,
        )
    if not is_buildable_engine(engine):
        # A routing bug — ``service.get_native_artifact`` gates on ``has_native_edit_lane``
        # and every engine that passes it also builds here. Checked anyway rather than
        # spending a sandbox to discover the day that stops being true.
        logger.error(
            "sites.preview: engine %r cannot build in this lane (pocket %s)", engine, pocket_id
        )
        return {
            "status": "failed",
            "reason": f"{RUNG_ENGINE_NOT_BUILDABLE}:{normalize_engine(engine)}",
        }

    from pocketpaw_ee.sites import browser_check
    from pocketpaw_ee.sites.generator_client import expected_static_output_rel

    artifact_rel = expected_static_output_rel(engine, generator_input)
    store = _store if _store is not None else sites_service._default_artifact_store()
    harness = _harness if _harness is not None else browser_check.run_in_sandbox
    _log_queue_wait("preview", pocket_id, ctx)
    # Whether ``_on_artifact`` stored the draft: None = never ran, True = stored,
    # False = raised (settled below as RUNG_PREVIEW_UNREADABLE).
    stored_early: list[bool] = []

    async def _on_artifact(artifact: bytes) -> None:
        # The draft preview goes into the store as soon as the build is clean, BEFORE
        # the browser check: the editor shows the draft a browser-check sooner, and a
        # browser failure never withheld the artifact anyway (it is stored either way).
        try:
            _store_preview_artifact(
                artifact,
                engine=engine,
                pocket_id=pocket_id,
                content_hash=content_hash,
                output_rel=artifact_rel,
                store=store,
            )
        except Exception:
            stored_early.append(False)
            raise
        stored_early.append(True)

    async def _after_build(client: Any, sandbox_id: str, static_dir: str) -> Any:
        started = time.monotonic()
        try:
            return await harness(client, sandbox_id, static_dir=static_dir)
        finally:
            logger.info(
                "sites.verify: layer=browser pocket=%s elapsed_ms=%d",
                pocket_id,
                (time.monotonic() - started) * 1000,
            )

    work_dir = tempfile.mkdtemp(prefix=f"paw-preview-{pocket_id}-")
    try:
        try:
            project_dir = await _scaffold(generator_input, work_dir, runner=_runner)
        except Exception as exc:
            logger.exception("sites.preview: scaffold failed for pocket %s", pocket_id)
            report = _sandbox_report(
                content_hash,
                build=_layer("failed", f"{RUNG_SCAFFOLD_FAILED}:{scaffold_failure_cause(exc)}"),
                browser=_layer("skipped", "build_failed"),
                errors=[_scaffold_error_entry(exc)],
            )
            _write_sandbox_report(pocket_id, content_hash, report, _verify_store)
            return {
                "status": "failed",
                "reason": f"{RUNG_SCAFFOLD_FAILED}:{scaffold_failure_cause(exc)}",
                **report,
            }

        files = read_generated_tree(project_dir)
        if not files:
            logger.error("sites.preview: scaffold of pocket %s produced no files", pocket_id)
            return {"status": "failed", "reason": f"{RUNG_SCAFFOLD_EMPTY}:no_files_generated"}

        try:
            result = await run_build(
                files,
                engine=normalize_engine(engine),
                timeout_seconds=timeout_seconds,
                client=_client,
                artifact_rel=artifact_rel,
                image=browser_check.verify_image(),
                after_build=_after_build,
                on_artifact=_on_artifact,
                labels=sandbox_labels(ctx, pocket_id),
            )
        except Exception as exc:
            if capacity.is_capacity_error(exc):
                return await preview_capacity_outcome(ctx, pocket_id, content_hash, lane="preview")
            logger.exception("sites.preview: no sandbox for pocket %s", pocket_id)
            raise SandboxUnavailableError.wrapping(exc) from exc
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    settlement = resolve_build_settlement(result)
    _log_outcome(f"preview:{pocket_id}", result, settlement)
    timings = getattr(result, "timings", None)
    if timings is not None:
        logger.info(
            "sites.verify: layer=build pocket=%s status=%s elapsed_ms=%d",
            pocket_id,
            settlement.status,
            float(getattr(timings, "total_seconds", 0.0) or 0.0) * 1000,
        )

    build_layer = _build_layer(result, settlement)
    errors: list[dict[str, Any]] = []
    if build_layer["status"] == "failed":
        errors = parse_build_stderr(result.classification.stderr_tail)
        browser_layer = _layer("skipped", "build_failed")
    elif build_layer["status"] == "unverified":
        browser_layer = _layer("unverified", build_layer.get("reason", "sandbox_unavailable"))
    else:
        browser = result.post_build
        if isinstance(browser, browser_check.BrowserCheckResult):
            browser_layer = browser.as_dict()
            errors = list(browser.errors)
        else:
            browser_layer = _layer("unverified", "harness_lost")
    report = _sandbox_report(content_hash, build=build_layer, browser=browser_layer, errors=errors)
    _write_sandbox_report(pocket_id, content_hash, report, _verify_store)

    if settlement.status != "built":
        # ``settle`` can answer None to keep a publish attempt in flight between retries.
        # This lane has no attempt loop and no row to leave in flight, so the caller gets
        # a terminal answer — a poller with nothing coming must not be told to keep
        # waiting.
        return {"status": settlement.status or "failed", "reason": settlement.reason, **report}

    try:
        if stored_early == [False]:
            raise RuntimeError("the early artifact store raised")
        if not stored_early:
            # The runner did not call the hook (a runner without it, or a test double):
            # store here, after the browser check, exactly as before.
            _store_preview_artifact(
                result.artifact or b"",
                engine=engine,
                pocket_id=pocket_id,
                content_hash=content_hash,
                output_rel=artifact_rel,
                store=store,
            )
    except Exception:
        logger.exception(
            "sites.preview: pocket %s built cleanly and the artifact could not be read",
            pocket_id,
        )
        return {
            "status": "failed",
            "reason": f"{RUNG_PREVIEW_UNREADABLE}:read_or_store_raised",
            **report,
        }

    return {"status": "built", "reason": settlement.reason, **report}


@_logs_its_raise("verify")
async def run_site_html_verify(
    ctx: dict[str, Any],
    pocket_id: str,
    content_hash: str,
    generator_input: dict[str, Any],
    *,
    _runner: Any = None,
    _client: Any = None,
    _verify_store: Any = None,
    _harness: Any = None,
) -> dict[str, Any]:
    """arq job (PP-2): browser-check an html site.

    html has no build, so the build layer is ``skipped`` and the job is: generate the raw
    tree locally (the generator injects the importmap and strips
    ``paw.dependencies.json``), upload it to a fresh sandbox, run the harness, tear the
    sandbox down (``browser_check.run_standalone``).

    Raises :class:`SandboxUnavailableError` when no sandbox could be created, like the
    preview job, so a waiting verify reads ``sandbox_unavailable:no_sandbox`` off the
    failed job.
    """
    from pocketpaw_ee.sites import browser_check

    _log_queue_wait("html_verify", pocket_id, ctx)
    standalone = _harness if _harness is not None else browser_check.run_standalone
    work_dir = tempfile.mkdtemp(prefix=f"paw-verify-{pocket_id}-")
    try:
        try:
            project_dir = await _scaffold(generator_input, work_dir, runner=_runner)
        except Exception as exc:
            logger.exception("sites.verify: html scaffold failed for pocket %s", pocket_id)
            report = _sandbox_report(
                content_hash,
                build=_layer("failed", f"{RUNG_SCAFFOLD_FAILED}:{scaffold_failure_cause(exc)}"),
                browser=_layer("skipped", "build_failed"),
                errors=[_scaffold_error_entry(exc)],
            )
            _write_sandbox_report(pocket_id, content_hash, report, _verify_store)
            return {
                "status": "failed",
                "reason": f"{RUNG_SCAFFOLD_FAILED}:{scaffold_failure_cause(exc)}",
                **report,
            }
        files = read_generated_tree(project_dir)
        if not files:
            return {"status": "failed", "reason": f"{RUNG_SCAFFOLD_EMPTY}:no_files_generated"}
        try:
            browser = await standalone(
                files,
                static_rel=static_output_rel("html"),
                client=_client,
                labels=sandbox_labels(ctx, pocket_id),
            )
        except Exception as exc:
            if capacity.is_capacity_error(exc):
                return await preview_capacity_outcome(
                    ctx, pocket_id, content_hash, lane="html_verify"
                )
            logger.exception("sites.verify: no sandbox for html pocket %s", pocket_id)
            raise SandboxUnavailableError.wrapping(exc) from exc
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    report = _sandbox_report(
        content_hash,
        build=_layer("skipped", "no_build_step"),
        browser=browser.as_dict(),
        errors=list(browser.errors),
    )
    _write_sandbox_report(pocket_id, content_hash, report, _verify_store)
    return {"status": "checked", "reason": f"browser:{browser.status}", **report}


def sandbox_labels(ctx: Any, pocket_id: str) -> dict[str, str]:
    """Daytona labels naming the pocket and arq job a sandbox belongs to.

    ``paw_job`` lets a re-run of the same job delete the box its first attempt left
    (``sandbox_reaper.delete_job_leftovers``), and lets an operator map a box in the
    Daytona console back to a job. Empty values are left out.
    """
    job_id = ctx.get("job_id") if isinstance(ctx, dict) else None
    labels = {"paw_pocket": pocket_id, "paw_job": str(job_id or "")}
    return {k: v for k, v in labels.items() if v}


def _log_queue_wait(lane: str, pocket_id: str, ctx: Any) -> None:
    """Log how long the job sat in the queue (arq's ``enqueue_time`` → now)."""
    enqueued = ctx.get("enqueue_time") if isinstance(ctx, dict) else None
    if enqueued is None:
        return
    try:
        from datetime import UTC, datetime

        waited = (datetime.now(UTC) - enqueued).total_seconds()
    except Exception:  # noqa: BLE001 — a log line is never worth a failed job
        return
    logger.info(
        "sites.verify: layer=queue_wait lane=%s pocket=%s elapsed_ms=%d",
        lane,
        pocket_id,
        max(0.0, waited) * 1000,
    )


#: The reason a waiter reads off a job aborted because a newer edit replaced it.
SUPERSEDED_REASON = "superseded"

#: Redis key holding the id of the newest preview / html-verify job per pocket.
_CURRENT_JOB_KEY = "paw:sites:preview-current:{pocket_id}"
#: Long enough to outlive any job on this lane; the key is only a supersede pointer.
_CURRENT_JOB_TTL_SECONDS = 3600
#: Set by :func:`_supersede_previous_job` on the job it aborted (value: the pocket id),
#: so a stored ``CancelledError`` can tell a real supersede from any other cancel.
_SUPERSEDED_JOB_KEY = "paw:sites:preview-superseded:{job_id}"


async def _supersede_previous_job(pool: Any, pocket_id: str, job_id: str) -> str | None:
    """Make ``job_id`` the pocket's current job and ABORT the one it replaces.

    Called only after a NEW job was accepted, so the replaced job is a render of
    source the pocket no longer has: building it spends a sandbox (and a slot of
    ``max_jobs``) on a preview nobody will view. arq aborts a queued job before it
    starts and cancels a running one (the runner's ``finally`` still deletes its
    sandbox). Returns the aborted job id, or ``None``. Never raises: a failed abort
    costs one wasted build, which is the behaviour before this existed.
    """
    key = _CURRENT_JOB_KEY.format(pocket_id=pocket_id)
    try:
        previous = await pool.getset(key, job_id)
        await pool.expire(key, _CURRENT_JOB_TTL_SECONDS)
    except Exception:  # noqa: BLE001
        logger.debug("sites.preview: no supersede pointer for %s", pocket_id, exc_info=True)
        return None
    if isinstance(previous, bytes):
        previous = previous.decode("utf-8", "replace")
    if not previous or previous == job_id:
        return None
    # The record goes in BEFORE the abort: the worker can cancel the job inside the
    # abort's wait, and a reader then must already find it. It is only read for a
    # stored CancelledError, so a record for an abort that never lands is harmless.
    try:
        await pool.set(
            _SUPERSEDED_JOB_KEY.format(job_id=previous), pocket_id, ex=_CURRENT_JOB_TTL_SECONDS
        )
    except Exception:  # noqa: BLE001
        logger.debug("sites.preview: no supersede record for %s", previous, exc_info=True)
    try:
        await Job(previous, pool, _queue_name=SITE_BUILD_QUEUE_NAME).abort(timeout=0.01)
    except TimeoutError:
        pass  # the abort is requested; we do not wait for the worker to act on it
    except Exception:  # noqa: BLE001
        logger.warning("sites.preview: could not abort superseded job %s", previous)
        return None
    logger.info(
        "sites.preview: pocket %s superseded job %s with %s (aborted)",
        pocket_id,
        previous,
        job_id,
    )
    return previous


def _text(value: Any) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value or "")


async def was_superseded(pool: Any, job_id: str) -> bool:
    """True only when :func:`_supersede_previous_job` aborted ``job_id`` AND the job is
    not its pocket's current one again (an undo can bring a render back, and arq can then
    abort the new run before start on the stale mark). Any other cancel (a worker
    shutdown, a deploy) is not a newer edit. Never raises; unreadable reads False."""
    try:
        pocket_id = _text(await pool.get(_SUPERSEDED_JOB_KEY.format(job_id=job_id)))
        if not pocket_id:
            return False
        current = _text(await pool.get(_CURRENT_JOB_KEY.format(pocket_id=pocket_id)))
    except Exception:  # noqa: BLE001
        return False
    return current != job_id


async def _result_superseded(pool: Any, job_id: str, info: Any) -> bool:
    """:func:`was_superseded` for a stored result that is a ``CancelledError``."""
    if info.success or not isinstance(info.result, asyncio.CancelledError):
        return False
    return await was_superseded(pool, job_id)


async def _preview_superseded(ctx: Any, pocket_id: str) -> bool:
    """True when a newer job replaced this one as the pocket's current preview /
    html-verify job (the :func:`_supersede_previous_job` pointer). Never raises; an
    unreadable pointer reads as "not superseded", the pre-existing behaviour."""
    if not isinstance(ctx, dict):
        return False
    job_id, redis = ctx.get("job_id"), ctx.get("redis")
    if not job_id or redis is None:
        return False
    try:
        current = await redis.get(_CURRENT_JOB_KEY.format(pocket_id=pocket_id))
    except Exception:  # noqa: BLE001
        return False
    if isinstance(current, bytes):
        current = current.decode("utf-8", "replace")
    return bool(current) and current != job_id


def _superseded_result() -> dict[str, Any]:
    superseded = {"status": "unverified", "reason": SUPERSEDED_REASON}
    return {
        "status": "failed",
        "reason": SUPERSEDED_REASON,
        "layers": {"build": superseded, "browser": superseded},
    }


async def preview_capacity_outcome(
    ctx: Any, pocket_id: str, content_hash: str, *, lane: str
) -> dict[str, Any]:
    """A preview / html-verify / project job whose sandbox create hit the org limit.

    Superseded (a newer edit owns the pocket) → stop with the superseded result. Tries
    left → raise ``Retry`` so arq re-runs it after a jittered delay; meanwhile the job
    reads as ``queued`` / ``waiting_for_capacity`` (:func:`_preview_job_outcome`).
    Budget spent → ``failed`` / ``sandbox_unavailable:capacity``. That result is NOT
    written to ``verify_store``: a cached capacity miss would stop the next verify of
    the same source from trying again."""
    if await _preview_superseded(ctx, pocket_id):
        logger.info("sites.%s: pocket %s job superseded — not retrying", lane, pocket_id)
        return _superseded_result()
    delay = capacity.next_retry_delay(ctx)
    if delay is not None:
        logger.warning(
            "sites.%s: Daytona capacity full for pocket %s; retrying in %.0fs (try %s)",
            lane,
            pocket_id,
            delay,
            ctx.get("job_try"),
        )
        raise Retry(defer=delay)
    logger.warning("sites.%s: Daytona capacity still full for pocket %s", lane, pocket_id)
    reason = f"{RUNG_SANDBOX_UNAVAILABLE}:{capacity.CAPACITY_CAUSE}"
    if lane == "html_verify":
        build = _layer("skipped", "no_build_step")
    else:
        build = _layer("unverified", reason)
    report = _sandbox_report(
        content_hash, build=build, browser=_layer("unverified", reason), errors=[]
    )
    return {"status": "failed", "reason": reason, **report}


#: How many times one job id's stored result may be cleared and re-queued in a window,
#: per kind (:func:`_retry_kind`). A job that RAISED may be a deterministic fault (a code
#: bug, a bad verify image, a Daytona 4xx, an arq timeout the site's build causes), so it
#: gets two more tries. A settled ``sandbox_unavailable:*`` gets three: under a full org
#: each new job already waits through the capacity budget, and the cap stops a
#: permanently broken Daytona config from looping. Spent → the failure is reported.
RETRY_LIMITS: dict[str, int] = {"raised": 2, "sandbox_unavailable": 3}
#: The window the per-id retry counter lives for: arq's result lifetime, so a render
#: that is still failing an hour later gets a fresh budget.
RETRY_WINDOW_SECONDS = 3600
_RETRY_COUNTER_PREFIX = "sites:preview-retry:"
#: An explicit build clears an infra result at most once per pocket in this window
#: (:func:`_claim_forced_retry`), so an agent calling it in a loop cannot open a sandbox
#: create per call when the failure settles in under a second.
FORCE_GUARD_SECONDS = 15
_FORCE_GUARD_PREFIX = "sites:preview-force:"


def _retry_kind(info: Any, *, superseded: bool = False) -> str | None:
    """Which retry rule a stored result falls under, or ``None`` for none (sticky).

      * ``"aborted"``: superseded by a newer edit (a ``CancelledError`` the caller found
        :func:`was_superseded`). The source came back to this render (an undo), so it is
        wanted after all. Not budgeted: an abort only happens when another job took the
        pocket.
      * ``"raised"``: the job raised anything else (a crash, arq's timeout, a sandbox it
        never got, a cancel nothing superseded). Budgeted (:data:`RETRY_LIMITS`).
      * ``"sandbox_unavailable"``: it settled ``failed`` under that rung (capacity stayed
        full, no sandbox, generator missing), or arq refused it past ``max_tries`` after
        capacity retries (read as ``sandbox_unavailable:capacity``). The site never ran.
        Budgeted.

    ``sandbox_unavailable:image_build_failed``, raised or settled, is sticky: Daytona has
    cached a failed build of the box image, so a retry fails the same way at once (only
    an explicit build retries it, :func:`_forced_kind`). Anything else, above all a
    failure of the site's own code (``build_failed``, ``scaffold_failed``, …), is sticky:
    rebuilding identical inputs would fail again."""
    if not info.success:
        if isinstance(info.result, asyncio.CancelledError) and superseded:
            return "aborted"
        reason = raised_job_reason(info.result)
        if reason == IMAGE_BUILD_FAILED_REASON:
            return None
        if reason == f"{RUNG_SANDBOX_UNAVAILABLE}:{capacity.CAPACITY_CAUSE}":
            return "sandbox_unavailable"
        return "raised"
    result = info.result
    if not isinstance(result, dict) or result.get("status") != "failed":
        return None
    reason = str(result.get("reason") or "")
    if reason == IMAGE_BUILD_FAILED_REASON:
        return None
    if reason.split(":", 1)[0] == RUNG_SANDBOX_UNAVAILABLE:
        return "sandbox_unavailable"
    return None


def _forced_kind(info: Any, *, superseded: bool = False) -> str | None:
    """:func:`_retry_kind`, plus ``image_build_failed``, which only an explicit build
    retries: the cached image may have been fixed since (a rev bump, a Daytona fix)."""
    kind = _retry_kind(info, superseded=superseded)
    if kind is not None:
        return kind
    reason = (
        raised_job_reason(info.result)
        if not info.success
        else info.result.get("reason")
        if isinstance(info.result, dict)
        else None
    )
    return "image_build_failed" if reason == IMAGE_BUILD_FAILED_REASON else None


def _retry_counter_key(job_id: str) -> str:
    """The retry counter for ``job_id`` under the current sandbox image rev, so a rev bump
    (the fix for a bad cached image) starts every render on a fresh budget."""
    from pocketpaw_ee.cloud.daytona.image import image_rev

    return f"{_RETRY_COUNTER_PREFIX}{image_rev()}:{job_id}"


async def _claim_forced_retry(pool: Any, pocket_id: str) -> bool:
    """Take the pocket's forced-retry slot (Redis ``SET NX EX`` for
    :data:`FORCE_GUARD_SECONDS`). ``False`` inside the window or when the pool cannot do
    it, which the caller reads as "do not force", like :func:`_spend_retry`."""
    try:
        key = _FORCE_GUARD_PREFIX + pocket_id
        return bool(await pool.set(key, "1", nx=True, ex=FORCE_GUARD_SECONDS))
    except Exception:  # noqa: BLE001
        return False


async def _spend_retry(pool: Any, job_id: str, kind: str) -> bool:
    """Count one clear of ``job_id`` (Redis INCR, TTL :data:`RETRY_WINDOW_SECONDS` set on
    the first) and say whether it is within :data:`RETRY_LIMITS`. Raises when the pool
    has no counter, which the caller reads as "do not retry"."""
    key = _retry_counter_key(job_id)
    count = int(await pool.incr(key))
    if count == 1:
        await pool.expire(key, RETRY_WINDOW_SECONDS)
    return count <= RETRY_LIMITS[kind]


async def _clear_retryable_result(pool: Any, job_id: str) -> bool:
    """Free a job id whose stored result is retryable (:func:`_retry_kind`), so the same
    render can be queued again instead of reading "failed" for the hour arq keeps the
    result. ``True`` when a result was cleared. Never raises.

    No loop follows from this. Only a COMPLETE job leaves a result, so a render that is
    queued, deferred for capacity or running is never cleared, and arq refuses a second
    job with the same id: every poll while the new job waits attaches to it. And the
    budgeted kinds are capped per id per window (:func:`_spend_retry`); without a Redis
    counter they are not retried at all. Past the cap the failure is reported as is."""
    cleared, _kept = await _clear_or_keep(pool, job_id)
    return cleared


async def _clear_or_keep(
    pool: Any, job_id: str, *, force_pocket: str | None = None, stale_success: bool = False
) -> tuple[bool, bool]:
    """:func:`_clear_retryable_result` for the preview lane: ``(cleared, kept)``, where
    ``kept`` means an infrastructure result stayed (the caller replays an earlier attempt).

    ``force_pocket`` (an explicit build) clears any :func:`_forced_kind` result without
    spending the budget, once per pocket per guard window (:func:`_claim_forced_retry`);
    inside the window, or when the guard is unavailable, the budget rule applies as usual.

    ``stale_success`` (the caller found that render's preview files gone, e.g. purged on
    publish) clears a SUCCESSFUL ``built`` result too: it describes files that no longer
    exist, so replaying it would answer ``built`` with nothing to open. The caller bounds
    how often it asks (``service._claim_preview_retry``).
    """
    try:
        info = await Job(job_id, pool, _queue_name=SITE_BUILD_QUEUE_NAME).result_info()
        if (
            stale_success
            and info is not None
            and info.success
            and isinstance(info.result, dict)
            and info.result.get("status") == "built"
        ):
            logger.info("sites.preview: %s built files are gone; clearing its result", job_id)
            await pool.delete(result_key_prefix + job_id)
            return True, False
        sup = info is not None and await _result_superseded(pool, job_id, info)
        kind = None if info is None else _retry_kind(info, superseded=sup)
        forced = (
            None if info is None or force_pocket is None else _forced_kind(info, superseded=sup)
        )
        if forced not in (None, "aborted") and await _claim_forced_retry(pool, force_pocket):
            if not info.success:
                _log_raised_result(job_id, info, superseded=sup)
            logger.info("sites.preview: explicit build clears %s result for %s", forced, job_id)
            await pool.delete(result_key_prefix + job_id)
            return True, False
        if kind is None:
            return False, info is not None and _forced_kind(info, superseded=sup) is not None
        if not info.success and kind != "aborted":
            _log_raised_result(job_id, info, superseded=sup)
        if kind != "aborted" and not await _spend_retry(pool, job_id, kind):
            last = type(info.result).__name__ if not info.success else info.result.get("reason")
            logger.warning(
                "sites.preview: %s retry budget spent for %s (last: %s)", kind, job_id, last
            )
            return False, True
        await pool.delete(result_key_prefix + job_id)
    except Exception:  # noqa: BLE001
        return False, False
    return True, False


def html_verify_job_id(pocket_id: str, content_hash: str) -> str:
    """Deterministic, like :func:`_preview_job_id`, for the same single-flight reason."""
    return f"site-verify-html-{pocket_id}-{content_hash}"


async def enqueue_html_verify(
    *,
    pocket_id: str,
    content_hash: str,
    generator_input: dict[str, Any],
    _pool_override: Any = None,
) -> PreviewBuildEnqueue:
    """Queue the html browser check, or report that one with this id already exists.

    Raises when the queue cannot take the job, exactly like :func:`enqueue_preview_build`
    — a silent "queued" for a job nobody will run is the failure both refuse to produce.
    """
    job_id = html_verify_job_id(pocket_id, content_hash)
    pool = _pool_override or await _get_pool()

    async def _enqueue() -> Any:
        return await pool.enqueue_job(
            HTML_VERIFY_ARQ_FUNCTION_NAME,
            pocket_id,
            content_hash,
            scrub_build_input(generator_input),
            _job_id=job_id,
            _queue_name=SITE_BUILD_QUEUE_NAME,
        )

    job = await _enqueue()
    # Same retry rule as the preview lane: an aborted or infrastructure-failed result is
    # freed and queued again; anything else attaches to the job that owns the id.
    if job is None and await _clear_retryable_result(pool, job_id):
        job = await _enqueue()
    if job is None:
        return PreviewBuildEnqueue(job_id=job_id, status="building")
    await _supersede_previous_job(pool, pocket_id, job_id)
    return PreviewBuildEnqueue(job_id=job_id, status="queued")


async def wait_for_preview_result(
    pool: Any, job_id: str, *, timeout: float, poll_delay: float = 0.5
) -> dict[str, Any]:
    """Block until this lane's job ``job_id`` has a result and return it (PP-2).

    ``arq.jobs.Job.result`` on :data:`SITE_BUILD_QUEUE_NAME`: raises ``TimeoutError``
    when the job does not finish inside ``timeout`` (the job keeps running and its report
    lands in ``verify_store`` for the next call), and re-raises the job's own exception
    when the job failed (:func:`raised_job_reason` names it). Looked up
    on the module by ``verify`` so a test can substitute it without faking arq's Redis.
    """
    job = Job(job_id, pool, _queue_name=SITE_BUILD_QUEUE_NAME)
    try:
        result = await job.result(timeout=timeout, poll_delay=poll_delay)
    except asyncio.CancelledError:
        # arq re-raises a cancelled job's CancelledError here; it is not this task being
        # cancelled, which ``cancelling()`` tells apart (a real cancellation still
        # propagates). Superseded only when a newer edit really replaced the job.
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise
        if await was_superseded(pool, job_id):
            return _superseded_result()
        cancelled = {"status": "unverified", "reason": JOB_CANCELLED_REASON}
        return {
            "status": "failed",
            "reason": JOB_CANCELLED_REASON,
            "layers": {"build": cancelled, "browser": cancelled},
        }
    if isinstance(result, dict):
        return result
    return {"status": "failed", "reason": "preview_result_unreadable"}


async def enqueue_preview_build(
    *,
    pocket_id: str,
    content_hash: str,
    engine: str,
    generator_input: dict[str, Any],
    timeout_seconds: int | None = None,
    force: bool = False,
    rebuild_stale: bool = False,
    _pool_override: Any = None,
) -> PreviewBuildEnqueue:
    """Queue a preview build for one render, or report the one already running.

    ``force`` marks an EXPLICIT build request (the agent's ``run_site_build``), never a
    poll or a write-triggered verify: a stored infrastructure failure is retried even past
    the poll budget (:func:`_clear_or_keep`). The site's own failures stay sticky.
    ``rebuild_stale`` says the caller found this render built but its preview files gone:
    a stored success result is freed and the build queued again.

    No claim write, because there is no row to claim: the deterministic job id IS the
    single-flight guard (see :func:`_preview_job_id`). arq refuses a duplicate id by
    returning ``None``, and that refusal is inspected rather than assumed — a render that
    already finished and left the store empty comes back ``failed``, not ``building``.

    THE FAILURE MODE THIS EXISTS TO PREVENT IS A SILENT ONE. A dead Redis, or an arq that
    cannot take the job, must NOT return a job id and a ``queued`` status — a client that
    got one would poll a build nobody will run, forever, with the endpoint reporting
    progress the whole time. So an enqueue failure RAISES, and the service turns it into
    an error the user sees.
    """
    if not is_buildable_engine(engine):
        raise RuntimeError(
            f"engine {normalize_engine(engine)!r} cannot build in the preview lane "
            f"(pocket {pocket_id})"
        )

    timeout = (
        timeout_seconds if timeout_seconds is not None else resolve_build_timeout_seconds(engine)
    )
    job_id = _preview_job_id(pocket_id, content_hash)
    pool = _pool_override or await _get_pool()

    async def _enqueue() -> Any:
        return await pool.enqueue_job(
            PREVIEW_ARQ_FUNCTION_NAME,
            pocket_id,
            content_hash,
            scrub_build_input(generator_input),
            normalize_engine(engine),
            timeout,
            _job_id=job_id,
            _queue_name=SITE_BUILD_QUEUE_NAME,
        )

    job = await _enqueue()
    # A render whose last job was aborted as superseded, or failed for infrastructure
    # (``sandbox_unavailable:*``), is queued again rather than reported failed: the site
    # was never at fault. A failure of the site's own code stays sticky below.
    kept = False
    if job is None:
        cleared, kept = await _clear_or_keep(
            pool,
            job_id,
            force_pocket=pocket_id if force else None,
            stale_success=rebuild_stale,
        )
        if cleared:
            job = await _enqueue()
    if job is None:
        status, reason = await _preview_job_outcome(pool, job_id)
        logger.info(
            "sites.preview: pocket %s render %s already has a job (%s) — not enqueueing",
            pocket_id,
            content_hash[:12],
            status,
        )
        return PreviewBuildEnqueue(
            job_id=job_id,
            status=status,
            reason=reason,
            previous_attempt=kept and status == "failed",
        )

    logger.info(
        "sites.preview: queued build %s for pocket %s (%ds budget)", job_id, pocket_id, timeout
    )
    await _supersede_previous_job(pool, pocket_id, job_id)
    return PreviewBuildEnqueue(job_id=job_id, status="queued")


__all__ = [
    "ARQ_FUNCTION_NAME",
    "BUILDABLE_ENGINES",
    "FORCE_GUARD_SECONDS",
    "HTML_VERIFY_ARQ_FUNCTION_NAME",
    "OUT_OF_SANDBOX_MARGIN_SECONDS",
    "PREVIEW_ARQ_FUNCTION_NAME",
    "RUNG_ARTIFACT_MISSING",
    "RUNG_ENGINE_NOT_BUILDABLE",
    "RUNG_DEPLOY_FAILED",
    "RUNG_ENQUEUE_FAILED",
    "RUNG_JOB_CRASHED",
    "RUNG_PREVIEW_UNREADABLE",
    "IMAGE_BUILD_FAILED_REASON",
    "JOB_CANCELLED_REASON",
    "RUNG_SANDBOX_UNAVAILABLE",
    "RUNG_SCAFFOLD_EMPTY",
    "RUNG_SCAFFOLD_FAILED",
    "SKIPPED_TREE_DIRS",
    "BuildSettlement",
    "PreviewBuildEnqueue",
    "SandboxImageBuildFailedError",
    "SandboxUnavailableError",
    "enqueue_html_verify",
    "enqueue_preview_build",
    "html_verify_job_id",
    "enqueue_site_build",
    "is_buildable_engine",
    "raised_job_reason",
    "read_generated_tree",
    "resolve_build_settlement",
    "run_site_build",
    "run_site_html_verify",
    "run_site_preview_build",
    "scrub_build_input",
    "site_build_job_timeout_seconds",
    "site_preview_job_timeout_seconds",
    "wait_for_preview_result",
    "was_superseded",
]
