# publish_site: puts a site live through ``sites.service.publish_pocket`` and
# returns its live URL, or "building" (with the previous live URL on a re-publish)
# while the publish's build is still in flight, per ``sites_view.site_status``.
# It never passes ``purchase_authorized``, so the publish cannot start a recurring
# charge. Another workspace's site is "not found".

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult, ToolAnnotations

from pocketpaw_ee.cloud.public_mcp import agent_run
from pocketpaw_ee.cloud.public_mcp.results import error_result, tool_result
from pocketpaw_ee.cloud.public_mcp.tools.sites_view import (
    find_site,
    safe_url,
    site_name,
    site_status,
)

TITLE = "Publish site"
DESCRIPTION = (
    "Publishes a site in Paw Sites to its public web address, replacing the live "
    "version if it was published before, and returns the live URL."
)
ANNOTATIONS = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)


async def run(pctx, site_id: str) -> CallToolResult:
    site = await find_site(pctx.workspace_id, site_id)
    if site is None:
        return error_result("Site not found.")
    from pocketpaw_ee.sites import service as sites_service

    try:
        doc = await sites_service.publish_pocket(
            workspace_id=pctx.workspace_id, user_id=pctx.user_id, pocket_id=site.pocket_id
        )
    except Exception as exc:
        message = agent_run.refusal_message(exc)
        if message is None:
            raise
        return error_result(message)
    url = safe_url(getattr(doc, "url", None)) if getattr(doc, "deployed", False) else None
    if url is None or site_status(doc) != "published":
        # The build behind the publish is still running. On a re-publish the old
        # version keeps serving at ``url`` until it finishes.
        summary = f"Publishing {site_name(site)} has started."
        if url:
            summary += f" The previous version stays live at {url} until it finishes."
        summary += f" Call get_site with {site_id} to follow it."
        return tool_result(
            summary,
            {"site_id": site_id, "live_url": None, "previous_live_url": url, "status": "building"},
        )
    return tool_result(
        f"{site_name(site)} is live at {url}.",
        {"site_id": site_id, "live_url": url, "status": "published"},
    )


def register(mcp, call) -> None:
    @mcp.tool(
        name="publish_site",
        title=TITLE,
        description=DESCRIPTION,
        annotations=ANNOTATIONS,
        structured_output=False,
    )
    async def publish_site(site_id: str, ctx: Context) -> CallToolResult:
        return await call("publish_site", ctx, lambda pctx: run(pctx, site_id))
