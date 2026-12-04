# create_site: starts our site agent on a description and answers within a few
# seconds with the new site's id (once the agent has minted it) and "building".
# The run, its gates and its metering are ``agent_run.start_site_run``'s.

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult, ToolAnnotations

from pocketpaw_ee.cloud.public_mcp import agent_run
from pocketpaw_ee.cloud.public_mcp.results import clean, error_result, tool_result

TITLE = "Create site"
DESCRIPTION = (
    "Starts building a new Paw Sites website from a description, with an optional "
    "name. The build runs in the background and usually takes a few minutes; "
    "get_site shows its progress."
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
    try:
        site_id = await agent_run.start_site_run(pctx, prompt_for(description, name))
    except Exception as exc:
        message = agent_run.refusal_message(exc)
        if message is None:
            raise
        return error_result(message)
    if site_id is None:
        summary = (
            "The site build has started. It shows up in list_sites as building within a "
            "minute; then get_site follows its progress."
        )
    else:
        summary = f"The site build has started. Call get_site with {site_id} to follow it."
    return tool_result(summary, {"site_id": site_id, "status": "building"})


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
