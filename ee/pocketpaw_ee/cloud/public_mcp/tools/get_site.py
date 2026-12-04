# get_site: one site's status, links and last build error, by ``site_id`` or by
# the ``build_id`` create_site returned. A build whose site the agent has not made
# yet reads as building (or waiting / failed once its run ended) with no links; a
# waiting site or build says to finish it in Paw OS, with the link. A site or build
# outside the caller's workspace answers "not found", never "forbidden".

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult

from pocketpaw_ee.cloud.public_mcp import agent_run
from pocketpaw_ee.cloud.public_mcp.results import READ_ONLY, error_result, tool_result
from pocketpaw_ee.cloud.public_mcp.tools.sites_view import (
    build_error,
    find_site,
    site_summary,
    waiting_note,
)

TITLE = "Get site"
DESCRIPTION = (
    "Shows one site's status (building, ready, failed or published), its preview "
    "URL, its live URL, and the last build error if the build failed. Takes a "
    "site_id, or the build_id from create_site."
)


async def run(pctx, site_id: str | None, build_id: str | None) -> CallToolResult:
    if site_id:
        site = await find_site(pctx.workspace_id, site_id)
    elif build_id:
        try:
            site = await agent_run.site_for_build(pctx, build_id)
        except agent_run.SiteNotFound:
            return error_result("Site not found.")
        if site is None:
            status = await agent_run.build_state(pctx, build_id)
            summary = {
                "building": "The site is still starting; call get_site again in a minute.",
                "waiting": waiting_note(None),
                "failed": "The build ended without making a site. Try create_site again.",
            }[status]
            return tool_result(
                summary,
                {
                    "build_id": build_id,
                    "site_id": None,
                    "status": status,
                    "preview_url": None,
                    "live_url": None,
                },
            )
    else:
        return error_result("Give a site_id or a build_id.")
    if site is None:
        return error_result("Site not found.")
    data = {**site_summary(site), "build_error": build_error(site)}
    if build_id and not site_id:
        data["build_id"] = build_id
    summary = f"{data['name']} is {data['status']}."
    if data["status"] == "waiting":
        summary += " " + waiting_note(data["id"])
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
    async def get_site(
        ctx: Context, site_id: str | None = None, build_id: str | None = None
    ) -> CallToolResult:
        return await call("get_site", ctx, lambda pctx: run(pctx, site_id, build_id))
