# Growth › Social's catalog commands: the reply-card tools an agent uses on both
# MCP doors, each declared once here and served by the door adapters
# (``agent/mcp_servers/_commands.py`` for the in-process ``pocketpaw_growth``
# server, ``cloud/public_mcp/server.py`` for the public door). ``catalog.py``
# lists this module.
#
#   * ``growth_get_today`` (read): brands, and for one brand its watch list,
#     today's reply cards and the post ids carded in the last 14 days;
#   * ``growth_add_reply_cards`` (write): ``origin="agent"`` suggestion cards a
#     person posts by hand; public limit 10 calls an hour per caller;
#   * ``growth_update_watch_list`` (destructive: a remove drops saved entries):
#     X handles and saved searches; public limit 10 calls an hour per caller.
#
# Each ``run`` calls ``growth.social.service``, which self-gates RBAC through
# ``_require_action(ctx, <rbac>)`` and answers a foreign or unknown brand with
# NotFound ("Brand not found."). The service is imported inside ``run`` so the
# catalog stays light to import. Summaries use counts and ids only, never brand
# names or other user-written text. Nothing here posts.

from __future__ import annotations

from typing import Any

from pocketpaw_ee.cloud._core.commands import Command, Limit
from pocketpaw_ee.cloud.growth.social.dto import (
    AddReplyCardsRequest,
    GetTodayRequest,
    UpdateWatchListRequest,
)
from pocketpaw_ee.cloud.metering.domain import DailyMeter

NOT_FOUND = "Brand not found."


async def _get_today(ctx: Any, body: GetTodayRequest) -> dict:
    from pocketpaw_ee.cloud.growth.social import service

    return await service.get_today_for_agent(ctx, body.brand_id or None)


async def _add_reply_cards(ctx: Any, body: AddReplyCardsRequest) -> dict:
    from pocketpaw_ee.cloud.growth.social import service

    cards = [c.model_dump() for c in body.cards]
    return await service.add_agent_reply_cards(ctx, body.brand_id, cards)


async def _update_watch_list(ctx: Any, body: UpdateWatchListRequest) -> dict:
    from pocketpaw_ee.cloud.growth.social import service

    return await service.update_agent_watch_list(
        ctx,
        body.brand_id,
        add_handles=body.add_handles or (),
        remove_handles=body.remove_handles or (),
        add_searches=body.add_searches or (),
        remove_searches=body.remove_searches or (),
    )


def today_summary(data: dict) -> str:
    """Plain-words first line for a ``get_today_for_agent`` result."""
    brands = data["brands"]
    brand = data.get("brand")
    if brand is None:
        if not brands:
            return "This workspace has no Growth brands yet."
        ids = ", ".join(b["id"] for b in brands[:20])
        return f"{len(brands)} brand(s): {ids}. {data.get('note', '')}".strip()
    today = brand["today"]
    new = sum(1 for c in today if c["status"] == "new")
    return (
        f"Brand {brand['id']}: {len(today)} reply card(s) today, {new} new; "
        f"watching {len(brand['watch']['handles'])} handle(s) and "
        f"{len(brand['watch']['searches'])} search(es)."
    )


def add_summary(data: dict) -> str:
    """Plain-words first line for an ``add_agent_reply_cards`` result."""
    parts = [f"Added {data['added']} reply card(s)"]
    if data["skipped_duplicate"]:
        parts.append(f"{data['skipped_duplicate']} already had a card")
    if data["rejected"]:
        parts.append(f"{len(data['rejected'])} rejected")
    return "; ".join(parts) + "."


def watch_summary(data: dict) -> str:
    """Plain-words first line for an ``update_agent_watch_list`` result."""
    h, q = len(data["handles"]), len(data["searches"])
    parts = [f"Watching {h} handle{'' if h == 1 else 's'} and {q} search{'' if q == 1 else 'es'}"]
    if data["over_cap"]:
        parts.append(f"{len(data['over_cap'])} over the cap")
    if data["invalid"]:
        parts.append(f"{len(data['invalid'])} invalid")
    return "; ".join(parts) + "."


BOTH_DOORS = frozenset({"agent", "public"})

COMMANDS: tuple[Command, ...] = (
    Command(
        name="growth_get_today",
        title="Get today's Growth reply cards",
        description=(
            "Lists your Growth brands. For one brand (brand_id, or your only brand) it also "
            "shows who you watch on X (handles, searches, cards_per_day), today's reply "
            "cards (target_url, author, status, origin) and recent_target_post_ids, the "
            "posts that already got a card in the last 14 days. With several brands and no "
            "brand_id it returns the list and a note. Read-only."
        ),
        input=GetTodayRequest,
        run=_get_today,
        rbac="growth.read",
        effect="read",
        scope="growth:read",
        doors=BOTH_DOORS,
        surface="growth",
        summary=today_summary,
        errors={
            "NotFound": NOT_FOUND,
            "Forbidden": "You do not have permission to read Growth in this workspace.",
        },
    ),
    Command(
        name="growth_add_reply_cards",
        title="Add Growth reply cards",
        description=(
            "Adds X posts worth replying to as reply cards on one Growth brand's Today list. "
            "Each card needs the post's x.com status URL, its author, a short gist of the "
            "post and the angle to reply from; a draft reply is optional. A person reviews "
            "and posts each card by hand; nothing is posted. Posts that already have a card "
            "are skipped. Returns added, skipped_duplicate and rejected (post_url, reason). "
            "At most 20 cards a call and 40 a day per brand."
        ),
        input=AddReplyCardsRequest,
        run=_add_reply_cards,
        rbac="growth.write",
        effect="write",
        scope="growth:write",
        limit=Limit(
            meter=DailyMeter.PUBLIC_MCP_REPLY_CARDS_HOUR,
            cap=10,
            window="hour",
            subject="caller",
            message=(
                "You have added Growth reply cards {cap} times from this app in the last hour."
            ),
        ),
        doors=BOTH_DOORS,
        surface="growth",
        summary=add_summary,
        errors={
            "NotFound": NOT_FOUND,
            "Forbidden": "You do not have permission to add Growth reply cards here.",
        },
    ),
    Command(
        name="growth_update_watch_list",
        title="Update Growth watch list",
        description=(
            "Adds or removes the X handles and saved X searches one Growth brand watches "
            "for reply cards. Removes apply before adds. Handles may start with @ and are "
            "stored lowercase. At most 50 handles and 5 searches (200 characters each); "
            "anything past a cap is listed in over_cap and anything malformed in invalid, "
            "and neither is saved. Returns the handles and searches after the change. "
            "Nothing is posted."
        ),
        input=UpdateWatchListRequest,
        run=_update_watch_list,
        rbac="growth.write",
        effect="destructive",
        scope="growth:write",
        limit=Limit(
            meter=DailyMeter.PUBLIC_MCP_WATCH_EDITS_HOUR,
            cap=10,
            window="hour",
            subject="caller",
            message=(
                "You have changed Growth watch lists {cap} times from this app in the last hour."
            ),
        ),
        doors=BOTH_DOORS,
        surface="growth",
        summary=watch_summary,
        errors={
            "NotFound": NOT_FOUND,
            "Forbidden": "You do not have permission to edit this Growth watch list.",
        },
    ),
)
