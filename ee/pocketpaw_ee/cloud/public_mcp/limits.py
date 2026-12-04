# Abuse limits for the public MCP write tools, checked before a tool runs.
#
# ``check(ctx, action)`` returns None (go ahead) or a plain refusal that says when
# to retry. Every count goes through the canonical daily meter,
# ``metering.service.try_spend`` on ``daily_usage``, so the limits hold across
# every web process:
#   * create_site: 5 per UTC hour and 20 per UTC day per caller (user, workspace,
#     client). The hourly claim is refunded when the daily one refuses, so a
#     refused call never eats the next hour's budget.
#   * publish_site: 10 per UTC day per workspace, whoever calls.
# Other tools are not counted here (the per-minute rate limit in ``server`` and the
# workspace turn cap still bound them). A counter storage failure refuses (fail
# closed): these are third-party callers, not the product's own chat.
# The caps are constants, not env knobs: the dup ratchet forbids new env-read
# daily caps, and these have no Entitlements field yet.

from __future__ import annotations

from datetime import UTC, datetime

from pocketpaw_ee.cloud.metering import service as metering
from pocketpaw_ee.cloud.metering.domain import DailyMeter

CREATES_PER_HOUR = 5
CREATES_PER_DAY = 20
PUBLISHES_PER_DAY = 10

_LATER_TODAY = "Try again after midnight UTC."


def _hour() -> str:
    # ponytail: a fixed UTC-hour bucket keyed through the daily meter's ``day``
    # field, not a sliding window; up to 2x the hourly cap across an hour boundary.
    return datetime.now(UTC).strftime("%Y-%m-%dT%H")


def _minutes_to_next_hour() -> int:
    now = datetime.now(UTC)
    return 60 - now.minute


async def check(ctx, action: str) -> str | None:
    """None when ``ctx`` may run ``action`` now, else the message to show."""
    if action == "create_site":
        caller = f"{ctx.user_id}|{ctx.workspace_id}|{ctx.client_id}"
        hour = _hour()
        if not await metering.try_spend(
            subject_type="user",
            subject_id=caller,
            meter=DailyMeter.PUBLIC_MCP_CREATES_HOUR,
            cap=CREATES_PER_HOUR,
            day=hour,
        ):
            return (
                f"You have created {CREATES_PER_HOUR} sites from this app in the last hour. "
                f"Try again in {_minutes_to_next_hour()} minutes."
            )
        if not await metering.try_spend(
            subject_type="user",
            subject_id=caller,
            meter=DailyMeter.PUBLIC_MCP_CREATES_DAY,
            cap=CREATES_PER_DAY,
        ):
            await metering.refund(
                subject_type="user",
                subject_id=caller,
                meter=DailyMeter.PUBLIC_MCP_CREATES_HOUR,
                amount=1,
                day=hour,
            )
            return f"You have created {CREATES_PER_DAY} sites from this app today. {_LATER_TODAY}"
        return None
    if action == "publish_site":
        if not await metering.try_spend(
            subject_type="workspace",
            subject_id=ctx.workspace_id,
            meter=DailyMeter.PUBLIC_MCP_PUBLISHES_DAY,
            cap=PUBLISHES_PER_DAY,
        ):
            return (
                f"This workspace has published {PUBLISHES_PER_DAY} times today from "
                f"connected apps. {_LATER_TODAY}"
            )
        return None
    return None
