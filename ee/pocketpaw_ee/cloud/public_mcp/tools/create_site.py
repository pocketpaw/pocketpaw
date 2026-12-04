# create_site: starts our site agent on a description and answers at once with a
# ``build_id`` (and the site id if the agent already made the site) and "building".
# ``get_site`` takes the build_id until the site exists. The run, its gates and its
# metering are ``agent_run.start_site_run``'s.

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult, ToolAnnotations

from pocketpaw_ee.cloud.public_mcp import agent_run
from pocketpaw_ee.cloud.public_mcp.results import clean, error_result, tool_result
from pocketpaw_ee.cloud.public_mcp.tools.sites_view import MAX_TEXT

TITLE = "Create site"
DESCRIPTION = (
    "Starts building a new Paw Sites website from a description, with an optional "
    "name. The build runs in the background; get_site shows its progress."
)
ANNOTATIONS = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


def prompt_for(description: str, name: str | None) -> str:
    prompt = f"Build me a website: {description.strip()}"
    if name and clean(name):
        prompt += f"\n\nName the site: {clean(name)}"
    return prompt


async def run(pctx, description: str, name: str | None) -> CallToolResult:
    if not description.strip():
        return error_result("Describe the site to build.")
    if len(description) > MAX_TEXT:
        return error_result(f"Keep the description under {MAX_TEXT:,} characters.")
    try:
        started = await agent_run.start_site_run(pctx, prompt_for(description, name))
    except Exception as exc:
        message = agent_run.refusal_message(exc)
        if message is None:
            raise
        return error_result(message)
    summary = (
        f"The site build has started. Call get_site with build_id {started.build_id} to follow it."
    )
    return tool_result(
        summary,
        {"build_id": started.build_id, "site_id": started.site_id, "status": "building"},
    )


def register(mcp, call) -> None:
    @mcp.tool(
        name="create_site",
        title=TITLE,
        description=DESCRIPTION,
        annotations=ANNOTATIONS,
        structured_output=False,
    )
    async def create_site(
        description: str, ctx: Context, name: str | None = None
    ) -> CallToolResult:
        return await call("create_site", ctx, lambda pctx: run(pctx, description, name))
