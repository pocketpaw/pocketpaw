# get_site: one site's status, links and last build error. A site outside the
# caller's workspace answers "not found", never "forbidden".

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult

from pocketpaw_ee.cloud.public_mcp.results import READ_ONLY, error_result, tool_result
from pocketpaw_ee.cloud.public_mcp.tools.sites_view import build_error, find_site, site_summary

TITLE = "Get site"
DESCRIPTION = (
    "Shows one site's status (building, ready, failed or published), its preview "
    "URL, its live URL, and the last build error if the build failed."
)


async def run(pctx, site_id: str) -> CallToolResult:
    site = await find_site(pctx.workspace_id, site_id)
    if site is None:
        return error_result("Site not found.")
    data = {**site_summary(site), "build_error": build_error(site)}
    summary = f"{data['name']} is {data['status']}."
    if data["live_url"]:
        summary += f" Live at {data['live_url']}."
    if data["build_error"]:
        summary += f" {data['build_error']}"
    return tool_result(summary, data)


def register(mcp, call) -> None:
    @mcp.tool(
        name="get_site",
        title=TITLE,
        description=DESCRIPTION,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def get_site(site_id: str, ctx: Context) -> CallToolResult:
        return await call("get_site", ctx, lambda pctx: run(pctx, site_id))
