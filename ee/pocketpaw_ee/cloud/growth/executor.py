# ee/pocketpaw_ee/cloud/growth/executor.py — apply an approved growth send.
#
# The apply-on-approve half of the /growth send gate. ``growth.propose`` files
# an Instinct Action carrying a ``_growth_send`` blob; after a human approves
# it, the ee instinct router fires ``execute_approved_growth_send`` here —
# exactly mirroring ``ship.executor.execute_approved_ship_action``. This is the
# ONLY code path that may flip a draft to ``approved`` and start its delivery.
#
# Guard sequence (order matters, mirroring ship):
#   1. Read the ``_growth_send`` blob. Missing → return (no chain was opened).
#      Schema mismatch → mark_failed + close: a stale pending Action approved
#      after a deploy must fail LOUD, not dispatch misinterpreted.
#   2. Idempotency — a blob already carrying an ``outcome``, or an Action
#      already terminal, does NOT re-fire. Bulk re-approve / retry can never
#      double-dispatch an outbound message.
#   3. Re-check RBAC at execute time, not just at propose: the proposer must
#      STILL hold ``growth.manage`` in the blob's workspace. A since-demoted
#      or since-removed proposer's approved send FAILS CLOSED (learned from
#      admin_proposals via ship: revocation happens between propose and
#      approve). The proposer id is resolved from the ACTION's trigger, NOT
#      the blob's ``requested_by`` — see ``_resolve_proposer`` (security
#      review F2): a blob-supplied id would let whoever wrote the blob choose
#      whose role gets checked.
#   3a. Refuse when the blob's ``recipient`` (the address the human saw in
#      the tray) no longer matches ``domain.dispatch_recipient`` for the live
#      prospect: nobody approved the new address.
#   3b. Refuse when no growth worker consumes the ``growth`` queue. The
#      deployed worker container runs only the chat and site-build lanes
#      (``cloud/worker_supervisor.py``), so an enqueued dispatch would wait in
#      Redis forever while the Action reads "executed". Unless
#      ``POCKETPAW_GROWTH_WORKER_ENABLED`` says a growth worker is deployed
#      (``arq pocketpaw_ee.cloud.growth.worker.WorkerSettings``), the Action is
#      failed with that reason. A send that step 5 will mock-deliver skips this
#      check: it never touches the queue.
#   4. Flip the draft proposed→approved through the service's gate seam
#      (``gate_transition`` — the only caller allowed onto a gate-owned edge).
#      A draft that moved meanwhile (rejected / already approved) fails the
#      action instead of dispatching.
#   5. Deliver. In a workspace with ``growth_mock_delivery`` on, an email or
#      WhatsApp draft is handed to ``growth.mock_delivery`` (an in-process fake
#      send; nothing is enqueued). Otherwise enqueue ``growth.dispatch``
#      ``{draft_id, channel, action_id}`` (job id ``growth-send:<action_id>``)
#      on the dedicated ``growth`` arq queue, through
#      the process-wide pool from ``_core.redis_client.get_arq_pool``; enqueue
#      failure → ``store.mark_failed(error=...)``.
#   6. Back-write the outcome (``InstinctStore.update_parameters``), mark the
#      Action executed/failed, close the Decision-Graph chain exactly once.
#
# A FAILED SEND MOVES THE DRAFT. The refusals a user can fix (proposer no
# longer authorized, recipient changed, no growth worker, enqueue error) send
# the draft back to ``draft`` with the reason as ``send_error``
# (``service.gate_send_failed``), so it never sits ``proposed`` behind a dead
# Action and can be proposed again. Tamper / malformed-blob refusals leave the
# draft alone: that blob is not trusted to name a draft.
#
# CONCURRENCY: same per-action ``asyncio.Lock`` as ship — two concurrent
# invocations on ONE approved action must not double-flip / double-enqueue.
#
# NEVER RAISES — a failure here must not break the approve response. Every
# terminal path goes through the single ``_fail`` chokepoint or the one success
# path, never both.

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from pocketpaw_ee.cloud.growth.domain import (
    GROWTH_DISPATCH_JOB_NAME,
    GROWTH_QUEUE_NAME,
    MOCK_DELIVERY_CHANNELS,
    dispatch_recipient,
    same_recipient,
)
from pocketpaw_ee.cloud.growth.propose import GROWTH_SEND_PARAM_KEY, GROWTH_SEND_SCHEMA

logger = logging.getLogger(__name__)

# Per-action locks serializing the read-check-write window. Keyed on the Action
# id; module-level is right because the executor is only ever driven from the
# web process's approve path (mirrors ship.executor).
_LOCKS: dict[str, asyncio.Lock] = {}


# Opt-in: set only where a growth worker actually consumes the ``growth`` queue.
GROWTH_WORKER_ENV = "POCKETPAW_GROWTH_WORKER_ENABLED"
NO_GROWTH_WORKER_REASON = (
    "no growth worker is running on this deployment, so the send cannot be dispatched"
)
# Refusals about the blob itself, not the draft. The read-side heal in
# ``service._heal_stuck_drafts`` skips Actions failed with these.
SCHEMA_MISMATCH_REASON = "growth send blob schema mismatch — refusing to dispatch"
NO_WORKSPACE_REASON = "growth send carries no workspace — undispatchable"
MISSING_FIELDS_REASON = "growth send blob is missing draft_id/channel — undispatchable"
UNTRUSTED_PROPOSER_REASON = "growth send has no trustworthy proposer — refusing to dispatch"
TAMPER_REASONS: frozenset[str] = frozenset(
    {SCHEMA_MISMATCH_REASON, NO_WORKSPACE_REASON, MISSING_FIELDS_REASON, UNTRUSTED_PROPOSER_REASON}
)
RECIPIENT_CHANGED_REASON = (
    "the address changed since this was proposed; nothing was sent. Propose again"
)


async def _recipient_changed(workspace_id: str, blob: dict[str, Any], channel: str) -> bool:
    """True when the blob names a ``recipient`` the live prospect no longer has.

    The human approved the address shown in the tray (the blob's
    ``recipient``). If the prospect was edited since, sending would reach an
    address nobody approved. A blob without ``recipient`` (filed before it
    existed) is not checked.
    """
    approved = str(blob.get("recipient") or "")
    if not approved:
        return False
    from pocketpaw_ee.cloud.growth import service as growth_service

    prospect = await growth_service.get_prospect_for_dispatch(
        workspace_id, str(blob.get("prospect_id") or "")
    )
    return not same_recipient(channel, approved, dispatch_recipient(channel, prospect))


def _growth_worker_enabled() -> bool:
    return os.environ.get(GROWTH_WORKER_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _lock_for(action_id: str) -> asyncio.Lock:
    lock = _LOCKS.get(action_id)
    if lock is None:
        lock = asyncio.Lock()
        _LOCKS[action_id] = lock
    return lock


def _resolve_proposer(action: Any, blob: dict[str, Any]) -> str | None:
    """Resolve the proposer id to RE-CHECK, from the ACTION — not the blob.

    SECURITY (security review F2) — the blob's ``requested_by`` is data inside
    ``Action.parameters``. Trusting it for the authorization re-check made the
    guard self-referential: whoever could write the blob could also name whose
    role gets checked, so a forged blob naming a known admin would pass the
    re-check and dispatch. The trustworthy record is the Action's own trigger,
    written by ``store.propose`` into the audit row as
    ``f"{trigger.type}:{trigger.source}"`` — the in-process propose helper sets
    ``trigger.source`` from the authenticated caller, and the generic HTTP
    propose route can no longer mint a gated blob at all
    (``instinct.reserved_parameter_key``).

    Returns the proposer id, or ``None`` when it cannot be trusted:
      * no resolvable trigger source, or
      * the blob's ``requested_by`` DISAGREES with it — a tamper signal (the
        two are written from the same value by the propose helper), so we fail
        closed rather than pick a winner.
    """
    trigger = getattr(action, "trigger", None)
    trigger_source = str(getattr(trigger, "source", "") or "")
    if not trigger_source:
        return None
    claimed = str(blob.get("requested_by") or "")
    if claimed and claimed != trigger_source:
        logger.warning(
            "growth: blob requested_by=%r disagrees with the action's trigger "
            "source=%r — refusing to dispatch (tamper signal)",
            claimed,
            trigger_source,
        )
        return None
    return trigger_source


def _already_executed(action: Any, blob: dict[str, Any]) -> bool:
    """Idempotency guard — True when this growth send already fired.

    Either signal is sufficient: the blob carries a back-written ``outcome``,
    or the Action is already terminal. Re-invocation must never double-send.
    """
    if isinstance(blob.get("outcome"), dict):
        return True
    status = getattr(action, "status", None)
    status_value = getattr(status, "value", status)
    return str(status_value) in ("executed", "failed")


# The RBAC action an outbound send requires. Re-checked at EXECUTE time against
# the proposer's CURRENT role, not the role they held at propose (mirrors
# ship.executor's ``ship.manage`` re-check).
_GROWTH_RBAC_ACTION = "growth.manage"


async def _proposer_still_authorized(workspace_id: str, user_id: str) -> bool:
    """True when the proposer STILL holds ``growth.manage`` in this workspace.

    Mirrors ``ship.executor._proposer_still_authorized``: an approved send
    fires ONLY if the proposer holds the required role RIGHT NOW. Demoted or
    removed between proposing and approval → the approved send must NOT go
    out. Loads the proposer's User doc FRESH so ``.workspaces`` reflects the
    current role. Fails CLOSED on any resolution error.
    """
    if not workspace_id or not user_id:
        return False
    try:
        from beanie import PydanticObjectId

        from pocketpaw_ee.cloud.models.user import User as _UserDoc
        from pocketpaw_ee.guards.deps import check_workspace_action

        proposer = await _UserDoc.get(PydanticObjectId(user_id))
        if proposer is None:
            return False
        # Raises Forbidden when the CURRENT role is below the action minimum.
        await check_workspace_action(proposer, workspace_id, _GROWTH_RBAC_ACTION)
        return True
    except Exception:  # noqa: BLE001 — denial OR unresolvable proposer fails closed
        logger.warning(
            "growth: proposer no longer authorized for %s (workspace=%s) — failing closed",
            _GROWTH_RBAC_ACTION,
            workspace_id,
            exc_info=True,
        )
        return False


def _emit_chain_close(
    *,
    passed: bool,
    action_outcome: str,
    reason: str | None,
    correlation_id: UUID | None,
    workspace_id: str,
    user_id: str,
    causation_id: UUID | None,
) -> None:
    """Emit the ``decision.completed`` chain close. Best-effort, exactly once."""
    if correlation_id is None:
        return
    try:
        from soul_protocol.spec.journal import Actor

        from pocketpaw_ee.cloud.decisions.journal_writer import record_decision_completed

        actor = Actor(
            kind="agent",
            id=f"user:{user_id or 'unknown'}",
            scope_context=[f"workspace:{workspace_id}"],
        )
        payload: dict[str, Any] = {"passed": passed, "action_outcome": action_outcome}
        if reason:
            payload["reason"] = reason
        record_decision_completed(
            correlation_id=correlation_id,
            actor=actor,
            scope=[f"workspace:{workspace_id}"],
            payload=payload,
            causation_id=causation_id,
        )
    except Exception:  # noqa: BLE001 — chain close is best-effort
        logger.warning(
            "growth: decision.completed emit failed for correlation_id=%s — the "
            "reconciler will catch up",
            correlation_id,
            exc_info=True,
        )


async def _persist_outcome(
    *, store: Any, action_id: str, blob: dict[str, Any], status: str, detail: str
) -> None:
    """Back-write ``{status, detail, executed_at}`` onto the persisted blob.

    Written INSIDE the per-action lock so a concurrent second invocation's
    idempotency check sees it. Best-effort on the persistence itself — the
    Action's own terminal status is the authoritative record.
    """
    try:
        blob["outcome"] = {
            "status": status,
            "detail": detail[:500],
            "executed_at": datetime.now(UTC).isoformat(),
        }
        params = {GROWTH_SEND_PARAM_KEY: blob}
        await store.update_parameters(action_id, params)
    except Exception:  # noqa: BLE001 — structured outcome is best-effort
        logger.warning(
            "growth: failed to persist outcome onto action %s (the Action's "
            "terminal status still records it)",
            action_id,
            exc_info=True,
        )


async def _get_pool() -> Any:
    """Resolve the shared arq pool (one Redis; ``_queue_name`` selects the
    ``growth`` queue at enqueue). Module-level indirection so tests inject a
    fake pool by monkeypatching this function — the ship ``pool_factory`` seam
    by another name."""
    from pocketpaw_ee.cloud._core.redis_client import get_arq_pool

    return await get_arq_pool()


async def execute_approved_growth_send(
    action: Any,
    *,
    human_event_id: Any | None = None,
) -> None:
    """Flip the draft to ``approved`` and start its delivery.

    Called best-effort from the instinct router's approve paths (single AND
    bulk) after ``store.approve()`` succeeds — exactly like
    ``ship.executor.execute_approved_ship_action``. Never raises. See the
    module header for the guard sequence.
    """
    from pocketpaw.stores import get_instinct_store

    params = getattr(action, "parameters", None) or {}
    blob = params.get(GROWTH_SEND_PARAM_KEY)
    if not isinstance(blob, dict):
        # Not a growth-send Action — no chain was opened, nothing to close.
        return

    action_id = str(getattr(action, "id", "") or "")
    workspace_id = str(blob.get("workspace_id") or "")
    # F2 — the proposer comes off the ACTION's trigger, never the blob's
    # ``requested_by`` (see ``_resolve_proposer``). ``None`` means untrustworthy
    # → the guard sequence fails closed below. The chain actor uses the same
    # resolved value so a tampered blob can't relabel the audit trail either.
    proposer_id = _resolve_proposer(action, blob)
    requested_by = proposer_id or ""
    draft_id = str(blob.get("draft_id") or "")
    channel = str(blob.get("channel") or "")
    corr_raw = blob.get("correlation_id")
    try:
        correlation_id = UUID(str(corr_raw)) if corr_raw else None
    except (TypeError, ValueError):
        correlation_id = None
    causation_id = human_event_id if isinstance(human_event_id, UUID) else None

    store = get_instinct_store(workspace_id=workspace_id or None)

    async def _fail(reason: str, *, release_draft: bool = False) -> None:
        """The single failure chokepoint: outcome + terminal + chain close.
        ``release_draft`` also sends the draft back to ``draft`` with
        ``send_error`` (only for blobs already checked as trustworthy)."""
        if release_draft:
            try:
                from pocketpaw_ee.cloud.growth import service as growth_service

                await growth_service.gate_send_failed(
                    workspace_id, draft_id, reason, proposal_id=action_id
                )
            except Exception:  # noqa: BLE001 — the Action's failure is authoritative
                logger.warning("growth: draft %s release failed", draft_id, exc_info=True)
        await _persist_outcome(
            store=store, action_id=action_id, blob=blob, status="failed", detail=reason
        )
        try:
            await store.mark_failed(action_id, error=reason)
        except Exception:  # noqa: BLE001 — terminal marking is best-effort
            logger.warning("growth: mark_failed failed for action %s", action_id, exc_info=True)
        _emit_chain_close(
            passed=False,
            action_outcome="failed",
            reason=reason,
            correlation_id=correlation_id,
            workspace_id=workspace_id,
            user_id=requested_by,
            causation_id=causation_id,
        )

    async with _lock_for(action_id):
        # (1) Schema — a stale blob must fail loud, never run misinterpreted.
        if int(blob.get("schema") or 0) != GROWTH_SEND_SCHEMA:
            await _fail(SCHEMA_MISMATCH_REASON)
            return

        # (2) Idempotency — never double-dispatch an outbound message.
        if _already_executed(action, blob):
            logger.info("growth: action %s already executed — not re-firing", action_id)
            return

        # (3) Mandatory fields — fail closed on an unexecutable blob.
        if not workspace_id:
            await _fail(NO_WORKSPACE_REASON)
            return
        if not draft_id or not channel:
            await _fail(MISSING_FIELDS_REASON)
            return

        # (4) Authorization re-check at EXECUTE time; fails closed. The
        # proposer id is the ACTION's, not the blob's — an unresolvable or
        # contradicted claim never reaches the role check at all (F2).
        if proposer_id is None:
            await _fail(UNTRUSTED_PROPOSER_REASON)
            return
        if not await _proposer_still_authorized(workspace_id, proposer_id):
            await _fail("proposer is no longer authorized in this workspace", release_draft=True)
            return

        # (4b) The address the human approved must still be the one the send
        # would use. Checked before the draft flips, so nothing is queued.
        if await _recipient_changed(workspace_id, blob, channel):
            await _fail(RECIPIENT_CHANGED_REASON, release_draft=True)
            return

        # A mock-delivered send runs in this process and needs no worker.
        from pocketpaw_ee.cloud.growth import mock_delivery

        mock = channel in MOCK_DELIVERY_CHANNELS and await mock_delivery.is_mock_delivery_on(
            workspace_id
        )

        # Nothing consumes the growth queue unless a growth worker is deployed.
        # Checked before the draft flips, so nothing is queued.
        if not mock and not _growth_worker_enabled():
            logger.warning(
                "growth: refusing to enqueue draft %s: %s is not set, and the deployed "
                "worker runs no growth lane",
                draft_id,
                GROWTH_WORKER_ENV,
            )
            await _fail(NO_GROWTH_WORKER_REASON, release_draft=True)
            return

        # (5) Flip the draft proposed→approved through the gate seam. A draft
        # that moved meanwhile (rejected by hand, gone, already approved) must
        # fail the action, not dispatch.
        try:
            from pocketpaw_ee.cloud.growth import service as growth_service

            await growth_service.gate_transition(workspace_id, draft_id, "approved")
        except Exception as exc:  # noqa: BLE001 — never break the approve response
            logger.warning(
                "growth: draft %s could not be approved (%s)", draft_id, type(exc).__name__
            )
            await _fail(f"draft could not be approved ({type(exc).__name__})")
            return

        # (6) Deliver. A workspace in mock-delivery mode gets an in-process
        # fake send for email/WhatsApp instead of the real dispatch job;
        # everything else enqueues ``growth.dispatch`` on the growth queue.
        # ``_queue_name`` is arq's selector kwarg (a bare ``queue=`` would be
        # forwarded to the job function and crash it — see jobs/domain.py).
        if mock:
            mock_delivery.start_mock_delivery(workspace_id, draft_id, channel)
            detail = f"growth.mock_delivery started for draft {draft_id} ({channel})"
        else:
            try:
                pool = await _get_pool()
                # ``_job_id`` dedupes a double enqueue for one Action; the
                # action id lets the worker drop a job whose draft was
                # re-proposed since.
                await pool.enqueue_job(
                    GROWTH_DISPATCH_JOB_NAME,
                    draft_id,
                    channel,
                    action_id,
                    _queue_name=GROWTH_QUEUE_NAME,
                    _job_id=f"growth-send:{action_id}",
                )
            except Exception:  # noqa: BLE001 — enqueue failure is a failed outcome
                logger.exception("growth: dispatch enqueue failed for draft %s", draft_id)
                await _fail(
                    "the send could not be queued; nothing was sent. Propose again",
                    release_draft=True,
                )
                return
            detail = f"growth.dispatch enqueued for draft {draft_id} ({channel})"

        # (7) Success: outcome, terminal, chain close — exactly once.
        await _persist_outcome(
            store=store, action_id=action_id, blob=blob, status="executed", detail=detail
        )
        try:
            await store.mark_executed(action_id, outcome=detail)
        except Exception:  # noqa: BLE001 — terminal marking is best-effort
            logger.warning("growth: mark_executed failed for action %s", action_id, exc_info=True)
        _emit_chain_close(
            passed=True,
            action_outcome="landed",
            reason=None,
            correlation_id=correlation_id,
            workspace_id=workspace_id,
            user_id=requested_by,
            causation_id=causation_id,
        )


async def mark_growth_send_rejected(action: Any, reason: str) -> None:
    """Reflect an Instinct rejection onto the draft: proposed→rejected.

    Called best-effort from the instinct router's reject paths (single AND
    bulk) AFTER the Action itself is rejected — the dispatch executor never
    runs on reject, so no job is enqueued and nothing sends. The flip goes
    through the gate seam (``rejected`` is a legal target from ``proposed``
    per ``DRAFT_TRANSITIONS``); a draft that already moved is left alone.
    Never raises — a read-model nudge must not break the reject response.
    """
    params = getattr(action, "parameters", None) or {}
    blob = params.get(GROWTH_SEND_PARAM_KEY)
    if not isinstance(blob, dict):
        return
    workspace_id = str(blob.get("workspace_id") or "")
    draft_id = str(blob.get("draft_id") or "")
    if not workspace_id or not draft_id:
        return
    try:
        from pocketpaw_ee.cloud.growth import service as growth_service

        await growth_service.gate_transition(workspace_id, draft_id, "rejected")
    except Exception:  # noqa: BLE001 — best-effort; the Action's rejection is authoritative
        logger.debug(
            "growth: draft %s reject flip failed (non-fatal, reason=%r)",
            draft_id,
            reason,
            exc_info=True,
        )
