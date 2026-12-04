# How a site looks to public MCP callers: status in five words (a draft the agent
# is still writing reads as building, one whose run ended on a question it could not
# ask anyone reads as waiting), links, and a plain-words build error. Reads
# go through the sites service's tenant-scoped ``list_for_workspace`` only; nothing
# here returns site content or keys. Names are cleaned to one capped line, and a
# link is returned only when it is https (http for a loopback host, for local dev).

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from pocketpaw_ee.cloud.notifications.email import app_base_url
from pocketpaw_ee.cloud.public_mcp.results import clean
from pocketpaw_ee.sites.build_state import TERMINAL_STATUSES

_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def safe_url(url: str | None) -> str | None:
    if not url:
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme == "https" and parsed.hostname:
        return url
    if parsed.scheme == "http" and parsed.hostname in _LOOPBACK:
        return url
    return None


def site_name(site: Any) -> str:
    return clean(site.name, 120) or "Untitled site"


def sites_page_url() -> str | None:
    return safe_url(f"{app_base_url()}/sites")


def site_page_url(site_id: str) -> str | None:
    return safe_url(f"{app_base_url()}/sites/{site_id}")


def site_status(site: Any) -> str:
    """building | waiting | ready | failed | published. An unknown build status
    reads as building, the same direction ``build_wire_state`` takes."""
    build = getattr(site, "build_status", "none") or "none"
    provision = getattr(site, "provision_status", "none") or "none"
    if build == "failed" or provision == "failed":
        return "failed"
    generation = getattr(site, "generation", None)
    if generation == "waiting" and not site.deployed:
        return "waiting"  # the run ended on a question (``sites.generation``)
    if generation == "generating" and not site.deployed:
        return "building"  # the agent is still writing it
    if (build != "none" and build not in TERMINAL_STATUSES) or provision == "provisioning":
        return "building"
    if site.deployed and site.url:
        return "published"
    return "ready"


def build_error(site: Any) -> str | None:
    if site_status(site) != "failed":
        return None
    reason = getattr(site, "build_reason", None) or ""
    if "publish_blocked" in reason:
        return "The publish was stopped by the pre-publish checks."
    if getattr(site, "provision_status", "") == "failed":
        return "Setting up the site's database failed."
    return "The last build failed."


def site_summary(site: Any) -> dict[str, Any]:
    return {
        "id": site.id,
        "name": site_name(site),
        "status": site_status(site),
        "preview_url": site_page_url(site.id),
        "live_url": safe_url(site.url) if site.deployed else None,
    }


async def workspace_sites(workspace_id: str) -> list[Any]:
    from pocketpaw_ee.sites import service as sites_service

    return await sites_service.list_for_workspace(workspace_id)


async def find_site(workspace_id: str, site_id: str) -> Any | None:
    # ponytail: O(n) scan of the workspace's sites; add a public tenant-scoped
    # get to the sites service if workspaces grow past a few hundred sites.
    for site in await workspace_sites(workspace_id):
        if site.id == site_id:
            return site
    return None


def billing_page_url() -> str | None:
    return safe_url(f"{app_base_url()}/settings/billing")


def waiting_note(site_id: str | None) -> str:
    """The plain words for a build that stopped to ask something."""
    url = site_page_url(site_id) if site_id else sites_page_url()
    note = "The build stopped to ask a question. Finish it in Paw OS"
    return f"{note}: {url}" if url else f"{note}."


MAX_TEXT = 10_000
