# Abuse limits for the public MCP write tools.
#
# ``check(ctx, action)`` returns None (go ahead) or a plain refusal that says when
# to retry. Every count goes through the canonical daily meter,
# ``metering.service.try_spend`` on ``daily_usage``, so the limits hold across
# every web process:
#   * create_site: 5 per UTC hour and 20 per UTC day per caller (user, workspace,
#     client), plus 20 per UTC day per (user, workspace) so registering a new
#     client does not reset the budget;
#   * edit_site: 20 per UTC hour per (user, workspace);
#   * publish_site: 10 per UTC day per workspace, whoever calls;
#   * growth_update_watch_list: 10 per UTC hour per caller.
# Claims are all-or-nothing: when a later claim refuses, the earlier ones of the
# same call are refunded. ``server._call`` checks the ``PRECHECKED`` tools before
# the tool runs; ``publish_site`` checks only after its site lookup succeeds, so a bogus
# site id never spends the quota. A counter storage failure refuses (fail
# closed): these are third-party callers. The caps are constants, not env knobs:
# the dup ratchet forbids new env-read daily caps, and there is no Entitlements
# field for them yet.

from __future__ import annotations

from datetime import UTC, datetime

from pocketpaw_ee.cloud.metering import service as metering
from pocketpaw_ee.cloud.metering.domain import DailyMeter

CREATES_PER_HOUR = 5
CREATES_PER_DAY = 20
USER_CREATES_PER_DAY = 20
EDITS_PER_HOUR = 20
PUBLISHES_PER_DAY = 10
WATCH_EDITS_PER_HOUR = 10
# Checked by ``server._call`` before the tool runs; publish checks itself.
PRECHECKED = frozenset({"create_site", "edit_site", "growth_update_watch_list"})

_LATER_TODAY = "Try again after midnight UTC."


def _hour() -> str:
    # ponytail: a fixed UTC-hour bucket keyed through the daily meter's ``day``
    # field, not a sliding window; up to 2x the hourly cap across an hour boundary.
    return datetime.now(UTC).strftime("%Y-%m-%dT%H")


def _in_minutes() -> str:
    return f"Try again in {60 - datetime.now(UTC).minute} minutes."


async def _claim_all(claims: list[tuple[str, str, DailyMeter, int, str, str]]) -> str | None:
    """Claim each (subject_type, subject_id, meter, cap, day, message) in order;
    on the first refusal give the earlier ones back and return its message."""
    done = []
    for subject_type, subject_id, meter, cap, day, message in claims:
        ok = await metering.try_spend(
            subject_type=subject_type, subject_id=subject_id, meter=meter, cap=cap, day=day
        )
        if not ok:
            for st, sid, m, d in done:
                await metering.refund(subject_type=st, subject_id=sid, meter=m, amount=1, day=d)
            return message
        done.append((subject_type, subject_id, meter, day))
    return None


async def check(ctx, action: str) -> str | None:
    """None when ``ctx`` may run ``action`` now, else the message to show."""
    caller = f"{ctx.user_id}|{ctx.workspace_id}|{ctx.client_id}"
    person = f"{ctx.user_id}|{ctx.workspace_id}"
    hour, day = _hour(), metering.today()
    if action == "create_site":
        return await _claim_all(
            [
                (
                    "user",
                    caller,
                    DailyMeter.PUBLIC_MCP_CREATES_HOUR,
                    CREATES_PER_HOUR,
                    hour,
                    f"You have created {CREATES_PER_HOUR} sites from this app in the last "
                    f"hour. {_in_minutes()}",
                ),
                (
                    "user",
                    caller,
                    DailyMeter.PUBLIC_MCP_CREATES_DAY,
                    CREATES_PER_DAY,
                    day,
                    f"You have created {CREATES_PER_DAY} sites from this app today. "
                    + _LATER_TODAY,
                ),
                (
                    "user",
                    person,
                    DailyMeter.PUBLIC_MCP_USER_CREATES_DAY,
                    USER_CREATES_PER_DAY,
                    day,
                    f"You have created {USER_CREATES_PER_DAY} sites from connected apps "
                    f"today. {_LATER_TODAY}",
                ),
            ]
        )
    if action == "edit_site":
        return await _claim_all(
            [
                (
                    "user",
                    person,
                    DailyMeter.PUBLIC_MCP_EDITS_HOUR,
                    EDITS_PER_HOUR,
                    hour,
                    f"You have edited sites {EDITS_PER_HOUR} times from connected apps in "
                    f"the last hour. {_in_minutes()}",
                )
            ]
        )
    if action == "growth_update_watch_list":
        return await _claim_all(
            [
                (
                    "user",
                    caller,
                    DailyMeter.PUBLIC_MCP_WATCH_EDITS_HOUR,
                    WATCH_EDITS_PER_HOUR,
                    hour,
                    f"You have changed Growth watch lists {WATCH_EDITS_PER_HOUR} times from "
                    f"this app in the last hour. {_in_minutes()}",
                )
            ]
        )
    if action == "publish_site":
        return await _claim_all(
            [
                (
                    "workspace",
                    ctx.workspace_id,
                    DailyMeter.PUBLIC_MCP_PUBLISHES_DAY,
                    PUBLISHES_PER_DAY,
                    day,
                    f"This workspace has published {PUBLISHES_PER_DAY} times today from "
                    f"connected apps. {_LATER_TODAY}",
                )
            ]
        )
    return None
