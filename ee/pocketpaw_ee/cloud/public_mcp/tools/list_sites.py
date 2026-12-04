# list_sites: the caller's workspace sites, newest first, as summary rows.

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult

from pocketpaw_ee.cloud.public_mcp.results import READ_ONLY, tool_result
from pocketpaw_ee.cloud.public_mcp.tools.sites_view import site_summary, workspace_sites

TITLE = "List sites"
DESCRIPTION = (
    "Lists the sites in your Paw Sites workspace, newest first, with each site's "
    "id, name, status, preview URL and live URL."
)


async def run(pctx) -> CallToolResult:
    sites = [site_summary(s) for s in await workspace_sites(pctx.workspace_id)]
    summary = f"{len(sites)} site(s)." if sites else "This workspace has no sites yet."
    if sites:
        summary += " " + "; ".join(f"{s['name']} ({s['status']})" for s in sites[:20])
    return tool_result(summary, {"sites": sites})


def register(mcp, call) -> None:
    @mcp.tool(
        name="list_sites",
        title=TITLE,
        description=DESCRIPTION,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def list_sites(ctx: Context) -> CallToolResult:
        return await call("list_sites", ctx, run)
