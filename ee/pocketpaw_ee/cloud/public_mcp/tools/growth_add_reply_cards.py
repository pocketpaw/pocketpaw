# growth_add_reply_cards: an agent hands over X posts worth replying to, and each
# becomes a ``new`` reply card on the brand's Growth Today, marked
# ``origin="agent"``. A thin write over
# ``growth.social.service.add_agent_reply_cards`` (needs the ``growth:write`` scope
# and the ``growth.write`` workspace permission), which validates every card, skips
# posts that already have one and enforces the per-call and per-day caps. The
# workspace comes from the token only; a brand outside it answers "not found".
# It only adds suggestion cards: nothing here posts, approves or marks a card posted.

from mcp.server.fastmcp import Context
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field

from pocketpaw_ee.cloud.public_mcp.results import error_result, tool_result

TITLE = "Add Growth reply cards"
DESCRIPTION = (
    "Adds X posts worth replying to as reply cards on one Growth brand's Today list. "
    "Each card needs the post's x.com status URL, its author, a short gist of the "
    "post and the angle to reply from; a draft reply is optional. A person reviews "
    "and posts each card by hand. Posts that already have a card are skipped. At "
    "most 20 cards a call and 40 a day per brand."
)
ANNOTATIONS = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


class ReplyCardIn(BaseModel):
    post_url: str = Field("", description="https://x.com/<handle>/status/<id>")
    author: str = Field("", description="The post author's X handle. Required.")
    gist: str = Field("", description="What the post says, in plain text. Required.")
    angle: str = Field("", description="Why and how to reply. Required.")
    draft_text: str | None = Field(None, description="Optional reply draft, 280 chars max.")


def add_summary(data: dict) -> str:
    """Plain-words first line for an ``add_agent_reply_cards`` result."""
    parts = [f"Added {data['added']} reply card(s)"]
    if data["skipped_duplicate"]:
        parts.append(f"{data['skipped_duplicate']} already had a card")
    if data["rejected"]:
        parts.append(f"{len(data['rejected'])} rejected")
    return "; ".join(parts) + "."


async def run(pctx, brand_id: str, cards: list[ReplyCardIn]) -> CallToolResult:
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
        data = await service.add_agent_reply_cards(ctx, brand_id, [c.model_dump() for c in cards])
    except NotFound:
        return error_result("Brand not found.")
    except Forbidden:
        return error_result("You do not have permission to add Growth reply cards here.")
    return tool_result(add_summary(data), data)


def register(mcp, call) -> None:
    @mcp.tool(
        name="growth_add_reply_cards",
        title=TITLE,
        description=DESCRIPTION,
        annotations=ANNOTATIONS,
        structured_output=False,
    )
    async def growth_add_reply_cards(
        ctx: Context, brand_id: str, cards: list[ReplyCardIn]
    ) -> CallToolResult:
        return await call("growth_add_reply_cards", ctx, lambda pctx: run(pctx, brand_id, cards))
