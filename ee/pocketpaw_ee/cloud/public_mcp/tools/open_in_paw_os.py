# open_in_paw_os: a link to the Sites page in Paw OS, or to one site's builder
# page (paw-enterprise route ``/sites/[siteId]``). Another workspace's site is
# "not found".

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult

from pocketpaw_ee.cloud.public_mcp.results import READ_ONLY, error_result, tool_result
from pocketpaw_ee.cloud.public_mcp.tools.sites_view import (
    find_site,
    site_name,
    site_page_url,
    sites_page_url,
)

TITLE = "Open in Paw OS"
DESCRIPTION = (
    "Gives a link to your sites in the Paw OS app, or to one site's page there when "
    "a site id is given."
)


async def run(pctx, site_id: str | None) -> CallToolResult:
    if not site_id:
        url = sites_page_url()
        if url is None:
            return error_result("The Paw OS link is not configured.")
        return tool_result(f"Your sites in Paw OS: {url}", {"url": url})
    site = await find_site(pctx.workspace_id, site_id)
    if site is None:
        return error_result("Site not found.")
    url = site_page_url(site.id)
    if url is None:
        return error_result("The Paw OS link is not configured.")
    return tool_result(f"{site_name(site)} in Paw OS: {url}", {"url": url, "site_id": site.id})


def register(mcp, call) -> None:
    @mcp.tool(
        name="open_in_paw_os",
        title=TITLE,
        description=DESCRIPTION,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def open_in_paw_os(ctx: Context, site_id: str | None = None) -> CallToolResult:
        return await call("open_in_paw_os", ctx, lambda pctx: run(pctx, site_id))
