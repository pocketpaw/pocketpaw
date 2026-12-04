# Pre-publish abuse screening for sites published from the public MCP endpoint.
#
# ``check(site, pocket) -> list[str]`` returns plain refusal reasons, empty when the
# site may go live. It refuses a page that asks for a password or a card number
# (input type=password, autocomplete cc-*, a name/id like card, cvv, cvc), and a
# site whose title, name or slug names a well-known brand (phishing bait). It reads
# the html source map of the draft (``pocket["source"]``) and, for built engines,
# whatever ``sites.verify`` serves for the current content.
#
# This is separate from ``sites.publish_gate`` on purpose: that gate is a quality
# check the owner may override with ``confirm_placeholders``; this one has no
# override. It runs on the public MCP publish only, not on chat publishes.

from __future__ import annotations

import logging
import re
from html.parser import HTMLParser
from typing import Any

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
_CARD_NAME_RE = re.compile(r"card|cvv|cvc", re.IGNORECASE)

PASSWORD_REASON = "The page asks visitors for a password."
CARD_REASON = "The page asks visitors for card details."


def _words(text: str) -> str:
    return " ".join(re.sub(r"[-_./]+", " ", text.lower()).split())


def brand_in(text: str | None) -> str | None:
    match = _BRAND_RE.search(_words(text or ""))
    return match.group(1) if match else None


class _Inputs(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.reasons: set[str] = set()
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        if tag not in ("input", "select", "textarea"):
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        if a.get("type", "").lower() == "password":
            self.reasons.add(PASSWORD_REASON)
        if a.get("autocomplete", "").lower().startswith("cc-"):
            self.reasons.add(CARD_REASON)
        if _CARD_NAME_RE.search(a.get("name", "")) or _CARD_NAME_RE.search(a.get("id", "")):
            self.reasons.add(CARD_REASON)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


def scan_html(html: str) -> tuple[set[str], str]:
    """(reasons, title) for one page."""
    parser = _Inputs()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - a malformed page is still screened as far as it parsed
        logger.debug("publish_safety: html parse stopped early", exc_info=True)
    return parser.reasons, parser.title.strip()


def _pages(pocket: dict[str, Any] | None, pocket_id: str) -> list[str]:
    if not pocket:
        return []
    texts: list[str] = []
    source = pocket.get("source")
    if isinstance(source, dict):
        texts += [v for v in source.values() if isinstance(v, str)]
    elif isinstance(source, str):
        texts.append(source)
    try:
        from pocketpaw_ee.sites import verify

        files, _routes, _reason = verify._served_files(
            pocket, pocket_id, verify.publish_content_hash(pocket), None
        )
    except Exception:  # noqa: BLE001 - the source map above is still screened
        files = None
    for path, body in (files or {}).items():
        if not str(path).endswith((".html", ".htm", ".svelte", ".jsx", ".tsx")):
            continue
        if isinstance(body, bytes):
            body = body.decode("utf-8", "ignore")
        if isinstance(body, str):
            texts.append(body)
    return texts


def check(site: Any, pocket: dict[str, Any] | None = None) -> list[str]:
    """Plain reasons this site may not go live, or [] when it may."""
    reasons: set[str] = set()
    from urllib.parse import urlparse

    url = str(getattr(site, "url", "") or "")
    host = (urlparse(url).hostname or "") if url else ""
    titles = [getattr(site, "name", "") or "", getattr(site, "slug", "") or "", host]
    for page in _pages(pocket, str(getattr(site, "pocket_id", "") or "")):
        found, title = scan_html(page)
        reasons |= found
        titles.append(title)
    if pocket:
        titles.append(str(pocket.get("name") or pocket.get("title") or ""))
    for text in titles:
        brand = brand_in(text)
        if brand:
            reasons.add(f'The site uses the name of a well-known brand ("{brand}").')
            break
    return sorted(reasons)
