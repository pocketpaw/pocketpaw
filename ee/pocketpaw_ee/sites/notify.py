# ee/pocketpaw_ee/sites/notify.py — bell rows for a site's own lifecycle: an async
# publish that failed or went live, a custom domain that settled, and a site plan that
# could not renew or lapsed.
#
# Every row goes through the canonical notifications service (``create_many``, external
# delivery through the outbox) with ``source = {type: "site", id: <site_id>}``. The
# recipients are the site owner plus the workspace owners/admins, the same set the
# billing alerts use (``workspace_service.list_admin_ids``), de-duplicated.
#
# ONE ROW PER EVENT. Before creating, the event's token (``<kind>:<event_id>``) is
# claimed with one conditional ``$push`` onto ``Site.notified_events`` (kept to the last
# 50). A retried job or a second poll loses the claim and sends nothing. Tokens are array
# values, not dict keys, because a hostname's dots would read as a Mongo path.
#
# NEVER RAISES. The publish, the domain poll or the renewal has already happened by the
# time this runs; a broken notification path is logged and swallowed.

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_KEEP_TOKENS = 50


def site_label(site: Any) -> str:
    """The site's name as a body prefix: plain, one line, bounded."""
    name = " ".join(str(getattr(site, "name", "") or "").split())
    return name[:80] or "Your site"


async def notify_site(site: Any, *, kind: str, event_id: str, title: str, body: str) -> None:
    try:
        from pocketpaw_ee.cloud.models.site import Site as _SiteDoc
        from pocketpaw_ee.cloud.notifications import service as notifications_service
        from pocketpaw_ee.cloud.notifications.domain import NotificationSource
        from pocketpaw_ee.cloud.workspace import service as workspace_service

        workspace_id = str(site.workspace)
        admins = await workspace_service.list_admin_ids(workspace_id)
        recipients = list(dict.fromkeys(r for r in [str(site.owner or ""), *admins] if r))
        if not recipients:
            return
        token = f"{kind}:{event_id}"
        claimed = await _SiteDoc.get_pymongo_collection().update_one(
            {"_id": site.id, "notified_events": {"$ne": token}},
            {"$push": {"notified_events": {"$each": [token], "$slice": -_KEEP_TOKENS}}},
        )
        if not claimed.modified_count:
            return
        await notifications_service.create_many(
            workspace_id=workspace_id,
            recipients=recipients,
            kind=kind,
            title=title,
            body=body,
            source=NotificationSource(type="site", id=str(site.id)),
        )
    except Exception:  # noqa: BLE001 - see the header
        logger.warning(
            "sites.notify: could not send %s for site %s",
            kind,
            getattr(site, "id", "?"),
            exc_info=True,
        )
