# ee/pocketpaw_ee/instinct/closers.py — the per-kind approve dispatch and
# reject close for one gated Instinct Action, shared by every bulk path.
#
# Two callers decide on Actions in bulk: the Instinct router's
# ``bulk_approve_actions`` / ``bulk_reject_actions`` and the Mission Control
# façade (``mission_control.service.agent_bulk_approve`` / ``agent_bulk_reject``),
# which is what the Approvals tray calls. Both run THESE functions per item, so
# a gated kind wired here behaves the same whichever surface the human used.
#
#   * ``check_decision_allowed`` — the per-item gate run BEFORE anything flips:
#     every gated kind's tenancy guard (a blob claiming another workspace, or
#     none, is refused) and, on approve, the early-access check for Belt work.
#     Raises the guard's ``Forbidden``. The façade calls it per item and refuses
#     just that item; the router keeps its explicit per-kind assert calls (a
#     structural test reads them off the handlers) and fails the whole batch.
#   * ``execute_approved_gated`` — emits ``human.corrected(accepted)`` with the
#     ``agent.proposed`` id as causation, then runs that kind's executor, which
#     owns the chain close. Executor errors propagate: the router logs them as
#     non-fatal, the façade reports them per item. ``_pocket_write`` is NOT
#     handled here (each caller runs the Instinct bridge itself).
#   * ``close_rejected_action`` — emits ``human.corrected(rejected)`` and
#     ``decision.completed(rejected)``, plus the kind's reject side effect (belt
#     run terminal, plan / growth draft flip, artifact discard). No executor runs.
#
# The router helpers are read off the router module at call time (lazy import:
# the router imports this module), so a test that patches ``router._emit_*``
# still sees its patch here.

from __future__ import annotations

import importlib
import logging
from typing import Any

logger = logging.getLogger(__name__)


def _router() -> Any:
    from pocketpaw_ee.instinct import router

    return router


def _approve_dispatch(r: Any) -> list[tuple[Any, Any, str, str]]:
    """(blob accessor, causation fn, executor module, executor attr) in the
    order the router's bulk-approve has always matched them."""
    proposed = r._code_change_proposed_event_id
    return [
        (
            r._code_change_blob,
            proposed,
            "pocketpaw_ee.cloud.belt.executor",
            "execute_approved_change",
        ),
        (
            r._external_action_blob,
            proposed,
            "pocketpaw_ee.cloud.external_actions.executor",
            "execute_approved_external_action",
        ),
        (
            r._fabric_objects_blob,
            proposed,
            "pocketpaw_ee.cloud.fabric_proposals.executor",
            "execute_approved_fabric_objects",
        ),
        (
            r._ship_action_blob,
            proposed,
            "pocketpaw_ee.cloud.ship.executor",
            "execute_approved_ship_action",
        ),
        (
            r._growth_send_blob,
            proposed,
            "pocketpaw_ee.cloud.growth.executor",
            "execute_approved_growth_send",
        ),
        (
            r._pocket_create_blob,
            proposed,
            "pocketpaw_ee.cloud.pocket_proposals.executor",
            "execute_approved_pocket_create",
        ),
        (
            r._instinct_rule_blob,
            proposed,
            "pocketpaw_ee.cloud.instinct_rule_proposals.executor",
            "execute_approved_instinct_rule",
        ),
        (
            r._fabric_conflict_blob,
            proposed,
            "pocketpaw_ee.cloud.fabric_conflicts.executor",
            "execute_approved_fabric_conflict",
        ),
        (
            r._belt_plan_blob,
            r._belt_plan_proposed_event_id,
            "pocketpaw_ee.cloud.mandates.executor",
            "execute_approved_plan",
        ),
        (
            r._artifact_change_blob,
            proposed,
            "pocketpaw_ee.versions.instinct_executor",
            "execute_approved_change",
        ),
        (
            r._admin_action_blob,
            proposed,
            "pocketpaw_ee.cloud.admin_proposals.executor",
            "execute_approved_admin_action",
        ),
    ]


async def check_decision_allowed(action: Any, workspace_id: str, *, approving: bool) -> None:
    """Raise unless the caller's workspace may decide on ``action``.

    Runs ``_assert_gated_workspaces`` (every gated kind's tenancy guard) and,
    when ``approving``, ``_assert_early_access_for_belt``. Call it before the
    store flips the Action, so a refused item stays pending.
    """
    r = _router()
    r._assert_gated_workspaces(action, workspace_id)
    if approving:
        await r._assert_early_access_for_belt(action, workspace_id)


async def execute_approved_gated(
    action: Any, *, user_id: str, workspace_id: str, note: str | None
) -> bool:
    """Run the executor for an approved Action's gated (non-pocket-write) blob.

    Returns True when a gated executor ran, False when the Action carries no
    such blob (the caller then falls through to its pocket-write path).
    """
    r = _router()
    for blob_of, causation_of, module_path, executor_attr in _approve_dispatch(r):
        blob = blob_of(action)
        if blob is None:
            continue
        human_event_id = r._emit_human_corrected(
            blob=blob,
            action=action,
            user_id=user_id,
            workspace_id=workspace_id,
            disposition="accepted",
            note=note,
            causation_override=causation_of(blob),
        )
        if blob_of is r._code_change_blob:
            # SC-2 — the approved/gate nudge; the executor publishes the terminal.
            await r._emit_belt_run_updated_safe(
                workspace_id=workspace_id,
                action_id=str(action.id),
                status="approved",
                stage="gate",
            )
        executor = getattr(importlib.import_module(module_path), executor_attr)
        await executor(action, human_event_id=human_event_id)
        return True
    return False


async def close_rejected_action(
    action: Any, *, user_id: str, workspace_id: str, reason: str
) -> bool:
    """Close a rejected Action's Decision-Graph chain and run its reject hook.

    Returns True when the Action carried a gated blob (and was closed), False
    when it has no chain to close. Never runs an executor; ``_ship_action`` has
    no reject close (matching the router).
    """
    r = _router()
    note = reason or None

    pocket_write = r._pocket_write_blob(action)
    if pocket_write is not None:
        r._emit_human_corrected(
            blob=pocket_write,
            action=action,
            user_id=user_id,
            workspace_id=workspace_id,
            disposition="rejected",
            note=note,
        )
        r._emit_decision_completed_rejected(
            blob=pocket_write,
            action=action,
            user_id=user_id,
            workspace_id=workspace_id,
            reason=reason,
        )
        return True

    proposed = r._code_change_proposed_event_id
    kinds: list[tuple[Any, Any]] = [
        (r._code_change_blob, proposed),
        (r._external_action_blob, proposed),
        (r._fabric_objects_blob, proposed),
        (r._pocket_create_blob, proposed),
        (r._instinct_rule_blob, proposed),
        (r._fabric_conflict_blob, proposed),
        (r._belt_plan_blob, r._belt_plan_proposed_event_id),
        (r._artifact_change_blob, proposed),
        (r._admin_action_blob, proposed),
        (r._growth_send_blob, proposed),
    ]
    for blob_of, causation_of in kinds:
        blob = blob_of(action)
        if blob is None:
            continue
        human_event_id = r._emit_human_corrected(
            blob=blob,
            action=action,
            user_id=user_id,
            workspace_id=workspace_id,
            disposition="rejected",
            note=note,
            causation_override=causation_of(blob),
        )
        r._emit_decision_completed_rejected(
            blob=blob,
            action=action,
            user_id=user_id,
            workspace_id=workspace_id,
            reason=reason,
            causation_override=human_event_id,
        )
        await _after_reject(r, blob_of, action, workspace_id=workspace_id, reason=reason)
        return True
    return False


async def _after_reject(
    r: Any, blob_of: Any, action: Any, *, workspace_id: str, reason: str
) -> None:
    """The kind-specific reject side effect, after the chain close."""
    if blob_of is r._code_change_blob:
        # SC-2 — terminal event for a rejected belt run.
        await r._emit_belt_run_updated_safe(
            workspace_id=workspace_id,
            action_id=str(action.id),
            status="rejected",
            stage="done",
        )
    elif blob_of is r._belt_plan_blob:
        await r._mark_plan_rejected_safe(action, reason)
    elif blob_of is r._artifact_change_blob:
        # BP-3 — discard the candidate; the published pointer is untouched.
        try:
            from pocketpaw_ee.versions import instinct_executor as artifact_executor

            await artifact_executor.discard_rejected_change(action)
        except Exception:
            logger.exception(
                "bulk-reject artifact-change discard failed for %s (non-fatal)",
                action.id,
            )
    elif blob_of is r._growth_send_blob:
        # G-4 — flip the draft proposed→rejected (best-effort) so /growth reflects it.
        await r._mark_growth_send_rejected_safe(action, reason)


__all__ = ["check_decision_allowed", "close_rejected_action", "execute_approved_gated"]
