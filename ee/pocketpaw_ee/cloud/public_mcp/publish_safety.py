# Best-effort pre-publish abuse screening for sites published from the public MCP
# endpoint. It catches the obvious phishing shapes, not every one.
#
# ``check(site, pocket) -> list[str]`` returns plain refusal reasons, empty when the
# site may go live. It refuses:
#   * a password input, or a card field (autocomplete cc-number / cc-csc, a name
#     or id with cvv, cvc or card-number) on any page;
#   * a well-known brand (title, name, slug, live host or visible page text)
#     together with a form posting to another origin. A brand alone never
#     refuses ("Apple Valley Dental" publishes fine).
# It reads the pocket's source map and whatever ``sites.verify`` serves for the
# current content. It FAILS CLOSED: no pocket, or an error reading the served
# files, refuses with ``UNCHECKED``.
#
# ``screen(site)`` is what ``publish_site`` hands to ``sites.service.publish_pocket``
# as its ``screen`` hook: the publish runs it on the very pocket it is about to
# publish (no check/publish race) and the file reads run off the event loop.
# Refusal is :class:`PublishUnsafe`. Separate from ``sites.publish_gate`` on
# purpose: that is an owner-overridable quality gate; this has no override. It
# runs on the public MCP publish only, not on chat publishes.

from __future__ import annotations

import asyncio
import logging
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

BRANDS = (
    "paypal",
    "apple",
    "google",
    "microsoft",
    "amazon",
    "netflix",
    "facebook",
    "instagram",
    "bank of",
    "chase",
    "wells fargo",
    "coinbase",
    "binance",
    "metamask",
)
_BRAND_RE = re.compile(r"\b(" + "|".join(re.escape(b) for b in BRANDS) + r")\b")
_CARD_NAME_RE = re.compile(r"cvv|cvc|card[-_]?number", re.IGNORECASE)
_CARD_AUTOCOMPLETE = ("cc-number", "cc-csc")

PASSWORD_REASON = "The page asks visitors for a password."
CARD_REASON = "The page asks visitors for card details."
UNCHECKED = "PocketPaw couldn't check this site before publishing. Try again in a minute."


class PublishUnsafe(Exception):
    """The screen refused the publish; ``str(exc)`` is the plain message."""


def _words(text: str) -> str:
    return " ".join(re.sub(r"[-_./]+", " ", text.lower()).split())


def brand_in(text: str | None) -> str | None:
    match = _BRAND_RE.search(_words(text or ""))
    return match.group(1) if match else None


class _Page(HTMLParser):
    def __init__(self, site_host: str) -> None:
        super().__init__(convert_charrefs=True)
        self.site_host = site_host
        self.capture: set[str] = set()
        self.foreign_form = False
        self.title = ""
        self.text: list[str] = []
        self._in: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag in ("title", "script", "style"):
            self._in.append(tag)
        if tag == "form":
            host = urlparse(a.get("action", "").strip()).hostname
            if host and host != self.site_host:
                self.foreign_form = True
        if tag not in ("input", "select", "textarea"):
            return
        if a.get("type", "").lower() == "password":
            self.capture.add(PASSWORD_REASON)
        if a.get("autocomplete", "").lower().strip() in _CARD_AUTOCOMPLETE:
            self.capture.add(CARD_REASON)
        if _CARD_NAME_RE.search(a.get("name", "")) or _CARD_NAME_RE.search(a.get("id", "")):
            self.capture.add(CARD_REASON)

    def handle_endtag(self, tag: str) -> None:
        if self._in and self._in[-1] == tag:
            self._in.pop()

    def handle_data(self, data: str) -> None:
        if not self._in:
            self.text.append(data)
        elif self._in[-1] == "title":
            self.title += data


def scan_html(html: str, site_host: str = "") -> _Page:
    page = _Page(site_host)
    try:
        page.feed(html)
        page.close()
    except Exception:  # noqa: BLE001 - a malformed page is still screened as far as it parsed
        logger.debug("publish_safety: html parse stopped early", exc_info=True)
    return page


def _pages(pocket: dict[str, Any], pocket_id: str) -> list[str]:
    """Every page body to screen. Raises when the served files can't be read."""
    from pocketpaw_ee.sites import verify

    texts: list[str] = []
    source = pocket.get("source")
    if isinstance(source, dict):
        texts += [v for v in source.values() if isinstance(v, str)]
    elif isinstance(source, str):
        texts.append(source)
    files, _routes, _reason = verify._served_files(
        pocket, pocket_id, verify.publish_content_hash(pocket), None
    )
    for path, body in (files or {}).items():
        if not str(path).endswith((".html", ".htm", ".svelte", ".jsx", ".tsx")):
            continue
        if isinstance(body, bytes):
            body = body.decode("utf-8", "ignore")
        if isinstance(body, str):
            texts.append(body)
    return texts


def check(site: Any, pocket: dict[str, Any] | None) -> list[str]:
    """Plain reasons this site may not go live, or [] when it may. Blocking."""
    if not pocket:
        return [UNCHECKED]
    url = str(getattr(site, "url", "") or "")
    host = (urlparse(url).hostname or "") if url else ""
    try:
        bodies = _pages(pocket, str(getattr(site, "pocket_id", "") or ""))
    except Exception:  # noqa: BLE001 - fail closed: unread content is not screened content
        logger.warning("publish_safety: could not read the site's files", exc_info=True)
        return [UNCHECKED]
    capture: set[str] = set()
    foreign_form = False
    names = [
        getattr(site, "name", "") or "",
        getattr(site, "slug", "") or "",
        host,
        str(pocket.get("name") or pocket.get("title") or ""),
    ]
    for body in bodies:
        page = scan_html(body, host)
        capture |= page.capture
        foreign_form = foreign_form or page.foreign_form
        names += [page.title, " ".join(page.text)]
    reasons = set(capture)
    if capture or foreign_form:
        brand = next((b for b in map(brand_in, names) if b), None)
        if brand:
            reasons.add(f'The site uses the name of a well-known brand ("{brand}") on a form.')
    return sorted(reasons)


def screen(site: Any):
    """The ``publish_pocket(screen=...)`` hook for ``site``."""

    async def run(pocket: dict[str, Any] | None) -> None:
        reasons = await asyncio.to_thread(check, site, pocket)
        if reasons:
            raise PublishUnsafe(" ".join(reasons))

    return run
