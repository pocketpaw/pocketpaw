# growth_update_watch_list: an agent loads X handles and saved searches into one
# Growth brand's reply-card watch list (or drops some) in one call. A thin write
# over ``growth.social.service.update_agent_watch_list`` (needs the
# ``growth:write`` scope and the ``growth.write`` workspace permission), which
# applies removes before adds and holds the 50-handle / 5-search caps. Marked
# destructive like ``edit_site``: a remove drops saved entries. ``limits`` caps it
# at 10 calls an hour per caller. The workspace comes from the token only; a brand
# outside it answers "not found". Nothing here posts.

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult, ToolAnnotations

from pocketpaw_ee.cloud.public_mcp.results import error_result, tool_result

TITLE = "Update Growth watch list"
DESCRIPTION = (
    "Adds or removes the X handles and saved X searches one Growth brand watches "
    "for reply cards. Removes apply before adds. Handles may start with @ and are "
    "stored lowercase. At most 50 handles and 5 searches (200 characters each); "
    "anything past a cap is listed in over_cap and anything malformed in invalid, "
    "and neither is saved. Nothing is posted."
)
# Same as edit_site: a remove drops saved entries.
ANNOTATIONS = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)


def watch_summary(data: dict) -> str:
    """Plain-words first line for an ``update_agent_watch_list`` result."""
    h, q = len(data["handles"]), len(data["searches"])
    parts = [f"Watching {h} handle{'' if h == 1 else 's'} and {q} search{'' if q == 1 else 'es'}"]
    if data["over_cap"]:
        parts.append(f"{len(data['over_cap'])} over the cap")
    if data["invalid"]:
        parts.append(f"{len(data['invalid'])} invalid")
    return "; ".join(parts) + "."


async def run(
    pctx,
    brand_id: str,
    add_handles: list[str] | None,
    remove_handles: list[str] | None,
    add_searches: list[str] | None,
    remove_searches: list[str] | None,
) -> CallToolResult:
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
        data = await service.update_agent_watch_list(
            ctx,
            brand_id,
            add_handles=add_handles or (),
            remove_handles=remove_handles or (),
            add_searches=add_searches or (),
            remove_searches=remove_searches or (),
        )
    except NotFound:
        return error_result("Brand not found.")
    except Forbidden:
        return error_result("You do not have permission to edit this Growth watch list.")
    return tool_result(watch_summary(data), data)


def register(mcp, call) -> None:
    @mcp.tool(
        name="growth_update_watch_list",
        title=TITLE,
        description=DESCRIPTION,
        annotations=ANNOTATIONS,
        structured_output=False,
    )
    async def growth_update_watch_list(
        ctx: Context,
        brand_id: str,
        add_handles: list[str] | None = None,
        remove_handles: list[str] | None = None,
        add_searches: list[str] | None = None,
        remove_searches: list[str] | None = None,
    ) -> CallToolResult:
        return await call(
            "growth_update_watch_list",
            ctx,
            lambda pctx: run(
                pctx, brand_id, add_handles, remove_handles, add_searches, remove_searches
            ),
        )
