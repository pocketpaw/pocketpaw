# edit_site: runs our site agent again on one site with a change request (marked
# destructive: it rewrites the draft). Another workspace's site is "not found".
# The run is ``agent_run.start_site_run``'s.

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult, ToolAnnotations

from pocketpaw_ee.cloud.public_mcp import agent_run
from pocketpaw_ee.cloud.public_mcp.results import error_result, tool_result
from pocketpaw_ee.cloud.public_mcp.tools.sites_view import MAX_TEXT

TITLE = "Edit site"
DESCRIPTION = (
    "Changes an existing site in Paw Sites from a plain-words instruction, such as "
    "new copy, a new section or a different color. The change builds in the background."
)
# Destructive: the change rewrites the site's draft.
ANNOTATIONS = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)


async def run(pctx, site_id: str, instruction: str) -> CallToolResult:
    if not instruction.strip():
        return error_result("Say what to change.")
    if len(instruction) > MAX_TEXT:
        return error_result(f"Keep the instruction under {MAX_TEXT:,} characters.")
    try:
        await agent_run.start_site_run(pctx, instruction.strip(), site_id=site_id)
    except agent_run.SiteNotFound:
        return error_result("Site not found.")
    except Exception as exc:
        message = agent_run.refusal_message(exc)
        if message is None:
            raise
        return error_result(message)
    return tool_result(
        f"The change has started. Call get_site with {site_id} to follow it.",
        {"site_id": site_id, "status": "building"},
    )


def register(mcp, call) -> None:
    @mcp.tool(
        name="edit_site",
        title=TITLE,
        description=DESCRIPTION,
        annotations=ANNOTATIONS,
        structured_output=False,
    )
    async def edit_site(site_id: str, instruction: str, ctx: Context) -> CallToolResult:
        return await call("edit_site", ctx, lambda pctx: run(pctx, site_id, instruction))
