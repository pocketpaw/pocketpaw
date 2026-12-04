# The one seam between the public Paw Sites tools and our site agent.
#
# ``start_site_run`` starts a chat turn on the sites surface through
# ``agent_router.start_agent_turn``, the same chokepoint Paw OS chat uses, so the
# credit, plan, guest and daily-turn gates and the metering all apply unchanged. Each
# call opens a fresh chat session for the turn; that session's id is the ``build_id``.
# With a ``site_id`` the turn runs on the sites edit surface for that site's pocket.
# Without one it runs on the create surface, where the agent's own create tool mints
# the draft Site mid-run, stamped with the session (``Site.generation_session_id``,
# see ``sites.generation``). ``site_for_build`` follows that stamp back: it checks
# the session belongs to the token's workspace, then finds the site carrying it.
#
# ``refusal_message`` turns a refused run or publish into a plain sentence plus a
# billing link. Raw error text never leaves here.

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pocketpaw_ee.cloud._core.errors import CloudError, DailyTurnLimitError
from pocketpaw_ee.cloud.public_mcp.auth import PublicMcpContext
from pocketpaw_ee.cloud.public_mcp.tools.sites_view import (
    billing_page_url,
    find_site,
    workspace_sites,
)


class SiteNotFound(Exception):
    """The site or build is not one of the token's workspace."""


@dataclass(frozen=True)
class SiteRun:
    build_id: str
    site_id: str | None


async def _site_for_session(workspace_id: str, session_id: str) -> Any | None:
    for site in await workspace_sites(workspace_id):
        if getattr(site, "generation_session_id", None) == session_id:
            return site
    return None


async def site_for_build(ctx: PublicMcpContext, build_id: str) -> Any | None:
    """The site a ``create_site`` build made, or None while the agent has not made
    it yet. Raises ``SiteNotFound`` when the build is not this workspace's."""
    from pocketpaw_ee.cloud.sessions import service as sessions_service

    try:
        session = await sessions_service.get(
            sessions_service.legacy_ctx(ctx.user_id, ctx.workspace_id), build_id
        )
    except CloudError:
        raise SiteNotFound(build_id) from None
    if session.workspace != ctx.workspace_id:
        raise SiteNotFound(build_id)
    return await _site_for_session(ctx.workspace_id, session.id)


async def start_site_run(ctx: PublicMcpContext, prompt: str, site_id: str | None = None) -> SiteRun:
    """Start the site agent on ``prompt`` and return at once. For a new site
    ``site_id`` is None unless the agent already minted it. Raises ``SiteNotFound``
    when ``site_id`` is not a site of the token's workspace."""
    from pocketpaw_ee.cloud.chat import agent_router
    from pocketpaw_ee.cloud.chat.agent_schemas import CloudAgentChatRequest
    from pocketpaw_ee.cloud.sessions import service as sessions_service
    from pocketpaw_ee.cloud.sessions.dto import CreateSessionRequest

    pocket_id = None
    if site_id:
        site = await find_site(ctx.workspace_id, site_id)
        if site is None:
            raise SiteNotFound(site_id)
        pocket_id = site.pocket_id
    session = await sessions_service.create(
        sessions_service.legacy_ctx(ctx.user_id, ctx.workspace_id),
        ctx.workspace_id,
        CreateSessionRequest(title="Paw Sites", pocket_id=pocket_id, surface="chat"),
    )
    body = CloudAgentChatRequest(
        content=prompt,
        surface="sites",
        surface_meta={"pocket_id": pocket_id} if pocket_id else {},
    )
    await agent_router.start_agent_turn("session", session.id, body, ctx.user_id, ctx.workspace_id)
    if not site_id:
        minted = await _site_for_session(ctx.workspace_id, session.id)
        site_id = minted.id if minted is not None else None
    return SiteRun(build_id=session.id, site_id=site_id)


def refusal_message(exc: BaseException) -> str | None:
    """A plain sentence for a refusal a person can act on, or None for anything
    else (the caller answers with a generic message)."""
    if not isinstance(exc, CloudError):
        return None
    link = billing_page_url()
    tail = f" Top up or change plan in Paw OS: {link}" if link else ""
    code: Any = exc.code or ""
    if isinstance(exc, DailyTurnLimitError) or code.endswith("daily_limit"):
        return "This workspace reached its daily limit for site builds. Try again tomorrow." + tail
    if code.startswith(("credits.", "billing.", "byok", "guest_")):
        return "This workspace is out of credits for site builds." + tail
    if code.startswith("plan."):
        return "Paw Sites is not included in this workspace's plan." + tail
    if code == "sites.publish_blocked":
        return (
            "The site was not published: the pre-publish checks found placeholder text, "
            "made-up contact details or a form that does not work. Fix them in Paw OS first."
        )
    return None
