# growth_get_today: the caller's Growth brands and, for one brand, its reply-card
# watch list, today's (UTC) cards and the target post ids of the last 14 days.
# A thin read over ``growth.social.service.get_today_for_agent`` (needs the
# ``growth:read`` scope and the ``growth.read`` workspace permission). The
# workspace comes from the token only. A brand outside the caller's workspace
# answers "not found"; a permission refusal is a tool error. Nothing here posts.

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult

from pocketpaw_ee.cloud.public_mcp.results import READ_ONLY, clean, error_result, tool_result

TITLE = "Get today's Growth reply cards"
DESCRIPTION = (
    "Lists your Growth brands. For one brand (brand_id, or your only brand) it also "
    "shows who you watch on X, today's reply cards with their status, and the post "
    "ids that already got a card in the last 14 days. Read-only."
)


def today_summary(data: dict) -> str:
    """Plain-words first line for a ``get_today_for_agent`` result."""
    brands = data["brands"]
    brand = data.get("brand")
    if brand is None:
        if not brands:
            return "This workspace has no Growth brands yet."
        names = "; ".join(f"{clean(b['name'], 80) or 'Unnamed'} ({b['id']})" for b in brands[:20])
        return f"{len(brands)} brand(s): {names}. {data.get('note', '')}".strip()
    today = brand["today"]
    new = sum(1 for c in today if c["status"] == "new")
    return (
        f"{clean(brand['name'], 80) or 'Unnamed'}: {len(today)} reply card(s) today, {new} new; "
        f"watching {len(brand['watch']['handles'])} handle(s) and "
        f"{len(brand['watch']['searches'])} search(es)."
    )


async def run(pctx, brand_id: str | None) -> CallToolResult:
    from datetime import UTC, datetime

    from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind
    from pocketpaw_ee.cloud._core.errors import Forbidden, NotFound
    from pocketpaw_ee.cloud.growth.social import service

    ctx = RequestContext(
        user_id=pctx.user_id,
        workspace_id=pctx.workspace_id,
        request_id="public-mcp-growth",
        scope=ScopeKind.WORKSPACE,
        started_at=datetime.now(UTC),
    )
    try:
        data = await service.get_today_for_agent(ctx, brand_id or None)
    except NotFound:
        return error_result("Brand not found.")
    except Forbidden:
        return error_result("You do not have permission to read Growth in this workspace.")
    return tool_result(today_summary(data), data)


def register(mcp, call) -> None:
    @mcp.tool(
        name="growth_get_today",
        title=TITLE,
        description=DESCRIPTION,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def growth_get_today(ctx: Context, brand_id: str | None = None) -> CallToolResult:
        return await call("growth_get_today", ctx, lambda pctx: run(pctx, brand_id))
