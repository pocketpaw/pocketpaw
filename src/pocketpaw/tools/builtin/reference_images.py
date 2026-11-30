# Reference images — turn a screenshot (a design reference, or a render of the
# agent's own draft) into image blocks a vision model can actually read.
#
# Site research hands the agent pictures, not just text: the shared pattern across
# good references (light page, calm headline, a large product visual) rarely shows
# up in a written description, and the same goes for the agent's own draft.
#
# WHY TILES: a full-page screenshot is ~1280 x 6000-12000px. The model API caps
# an image's long edge and quietly downsamples anything past ~1568px, so one tall
# image arrives as an unreadable sliver. Cutting it into a few near-landscape
# tiles keeps every section legible at a bounded, predictable token cost.
#
# BUDGET: the Claude Agent SDK reads each CLI message into a 1 MB buffer, so one
# result's base64 tiles stay under ``MAX_RESULT_BYTES``: quality 72, a tile that
# would overflow is retried at 55, then tiling stops (the first tile always
# survives, downscaled if it must be).
#
# ``to_jpeg`` is the untiled counterpart: one width-normalised JPEG of the whole
# capture, for storing a screenshot the USER sees (preview_site), never sent to
# the model.
#
# FETCHING: only from hosts the caller names (``host_allowed``). These URLs come
# back from third-party archives, and a helper that fetched any URL it was handed
# would be an SSRF primitive on the API host. ``clean_https_url`` is the strict
# parse both the fetch and the chat media allow-list use: no backslash, userinfo,
# port, whitespace or control characters, re-serialized from the parsed parts.

from __future__ import annotations

import base64
import io
import logging
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

logger = logging.getLogger(__name__)

# Tests inject an ``httpx.MockTransport`` here.
_TRANSPORT: httpx.BaseTransport | None = None
_TIMEOUT_SECONDS = 20.0

# Bytes accepted off the wire before decoding. A full-page capture is a few MB
# at most; anything bigger is not a screenshot.
_MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024

# The model reads an image's long edge at ~1568px; wider only costs tokens.
_MAX_EDGE = 1568
# Screenshots are normalised to this width before tiling, so text keeps roughly
# the size it has in a desktop browser.
_BASE_WIDTH = 1280

# Budget for one result: total base64 characters across its tiles. Well under
# the SDK's 1 MB per-message buffer, leaving room for the JSON envelope and text.
MAX_RESULT_BYTES = 700_000
_JPEG_QUALITY = 72
_JPEG_FALLBACK_QUALITY = 55
# Smallest long edge the first tile is shrunk to while fitting it in the budget.
_MIN_EDGE = 256


class ReferenceImageError(RuntimeError):
    """The image could not be fetched or decoded."""


_MAX_URL = 2048
_HOST_RE = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+\Z")


def clean_https_url(url: Any, allowed_hosts: tuple[str, ...] | None = None) -> str | None:
    """``url`` re-serialized from its parsed parts, or None when it is not a plain
    https URL (on ``allowed_hosts``, equal to or under one, when given).

    Strict on purpose, because Python and a browser do not always agree on the
    host: a backslash (``https://evil.com\\@images.refero.design/``), userinfo,
    an explicit port, whitespace, control or non-ASCII characters are all refused
    rather than interpreted. The fragment is dropped.
    """
    if not isinstance(url, str) or not url or len(url) > _MAX_URL or not url.isascii():
        return None
    if "\\" in url or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    netloc = parts.netloc
    if parts.scheme != "https" or "@" in netloc or ":" in netloc:
        return None
    host = netloc.lower()
    if not _HOST_RE.fullmatch(host):
        return None
    if allowed_hosts is not None and not any(
        host == h or host.endswith("." + h) for h in allowed_hosts
    ):
        return None
    return urlunsplit(("https", host, parts.path, parts.query, ""))


def host_allowed(url: str, allowed_hosts: tuple[str, ...]) -> bool:
    """A strict https URL (``clean_https_url``) on a host equal to or under one of
    ``allowed_hosts``."""
    return clean_https_url(url, allowed_hosts) is not None


async def fetch_image(url: str, allowed_hosts: tuple[str, ...]) -> bytes:
    """Download an image from an allow-listed host. Raises ``ReferenceImageError``."""
    clean = clean_https_url(url, allowed_hosts)
    if clean is None:
        try:
            where = urlsplit(url).hostname
        except ValueError:
            where = None
        raise ReferenceImageError(f"refusing to fetch an image from {where!r}")
    kwargs: dict[str, Any] = {"timeout": _TIMEOUT_SECONDS, "follow_redirects": False}
    if _TRANSPORT is not None:
        kwargs["transport"] = _TRANSPORT
    try:
        async with httpx.AsyncClient(**kwargs) as client:
            response = await client.get(clean)
    except httpx.HTTPError as exc:
        raise ReferenceImageError(f"image fetch failed: {exc}") from exc
    if response.status_code != 200:
        raise ReferenceImageError(f"image fetch returned HTTP {response.status_code}")
    if not response.headers.get("content-type", "").startswith("image/"):
        raise ReferenceImageError("the URL did not return an image")
    if len(response.content) > _MAX_DOWNLOAD_BYTES:
        raise ReferenceImageError("the image is too large to read")
    return response.content


def to_tiles(data: bytes, *, max_tiles: int = 4, tile_ratio: float = 1.25) -> list[bytes]:
    """Normalise a screenshot and cut it into at most ``max_tiles`` JPEG tiles.

    The image is scaled to at most ``_BASE_WIDTH`` wide, then cut top to bottom
    into tiles ``tile_ratio`` times as tall as they are wide (a mobile capture
    passes a larger ratio). A page taller than ``max_tiles`` tiles keeps its top
    ``max_tiles`` — the fold and the first sections are where design decisions
    live. Each tile is then capped at ``_MAX_EDGE`` on its long edge. The base64
    total stays under ``MAX_RESULT_BYTES``: a tile that would overflow is retried
    at a lower quality, then dropped along with the rest (never the first tile,
    which is downscaled instead), so a busy page can come back with fewer tiles.
    Raises ``ReferenceImageError`` when the bytes are not a readable image.
    """
    try:
        from PIL import Image
    except ImportError as exc:  # pillow is a core dependency; this is belt and braces
        raise ReferenceImageError("image support is not installed") from exc

    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001 — any decode failure is "not an image"
        raise ReferenceImageError("could not decode the image") from exc

    image = image.convert("RGB")
    if image.width > _BASE_WIDTH:
        height = round(image.height * _BASE_WIDTH / image.width)
        image = image.resize((_BASE_WIDTH, height), Image.Resampling.LANCZOS)

    tile_height = max(1, round(image.width * tile_ratio))
    tiles: list[bytes] = []
    total = 0
    top = 0
    while top < image.height and len(tiles) < max(1, max_tiles):
        tile = image.crop((0, top, image.width, min(image.height, top + tile_height)))
        if max(tile.size) > _MAX_EDGE:
            tile.thumbnail((_MAX_EDGE, _MAX_EDGE), Image.Resampling.LANCZOS)
        encoded = _encode(tile, _JPEG_QUALITY)
        if total + _b64_len(encoded) > MAX_RESULT_BYTES:
            encoded = _encode(tile, _JPEG_FALLBACK_QUALITY)
        if total + _b64_len(encoded) > MAX_RESULT_BYTES:
            if tiles:
                break  # the budget is spent; the top of the page is what matters
            encoded = _shrink_to_fit(tile, MAX_RESULT_BYTES)
        tiles.append(encoded)
        total += _b64_len(encoded)
        top += tile_height
    return tiles


# A stored capture keeps at most this much page height; past it is the long tail.
_MAX_STORED_HEIGHT = 12_000
_STORED_QUALITY = 80


def to_jpeg(data: bytes) -> bytes:
    """One JPEG of a whole screenshot, at most ``_BASE_WIDTH`` wide and
    ``_MAX_STORED_HEIGHT`` tall (the top is kept). Raises ``ReferenceImageError``
    when the bytes are not a readable image."""
    try:
        from PIL import Image
    except ImportError as exc:  # pillow is a core dependency; this is belt and braces
        raise ReferenceImageError("image support is not installed") from exc
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # noqa: BLE001 — any decode failure is "not an image"
        raise ReferenceImageError("could not decode the image") from exc
    # Crop BEFORE converting or resizing: a tall full-page capture is mostly tail,
    # and an RGB copy of all of it costs ~100 MB. The kept source height is the one
    # that scales to ``_MAX_STORED_HEIGHT`` at the stored width.
    scale = min(1.0, _BASE_WIDTH / image.width) if image.width else 1.0
    keep = min(image.height, max(1, round(_MAX_STORED_HEIGHT / scale)))
    if keep < image.height:
        image = image.crop((0, 0, image.width, keep))
    image = image.convert("RGB")
    if image.width > _BASE_WIDTH:
        height = max(1, round(image.height * _BASE_WIDTH / image.width))
        image = image.resize((_BASE_WIDTH, height), Image.Resampling.LANCZOS)
    return _encode(image, _STORED_QUALITY)


def _encode(tile: Any, quality: int) -> bytes:
    buffer = io.BytesIO()
    tile.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


def _b64_len(data: bytes) -> int:
    return 4 * ((len(data) + 2) // 3)


def _shrink_to_fit(tile: Any, budget: int) -> bytes:
    """Downscale a tile at the fallback quality until its base64 fits ``budget``."""
    from PIL import Image

    encoded = _encode(tile, _JPEG_FALLBACK_QUALITY)
    while _b64_len(encoded) > budget and max(tile.size) > _MIN_EDGE:
        size = (max(1, round(tile.width * 0.8)), max(1, round(tile.height * 0.8)))
        tile = tile.resize(size, Image.Resampling.LANCZOS)
        encoded = _encode(tile, _JPEG_FALLBACK_QUALITY)
    return encoded


def image_blocks(tiles: list[bytes]) -> list[dict[str, Any]]:
    """MCP ``image`` content blocks for a list of JPEG tiles."""
    return [
        {"type": "image", "data": base64.b64encode(t).decode("ascii"), "mimeType": "image/jpeg"}
        for t in tiles
    ]


__all__ = [
    "MAX_RESULT_BYTES",
    "ReferenceImageError",
    "clean_https_url",
    "fetch_image",
    "host_allowed",
    "image_blocks",
    "to_jpeg",
    "to_tiles",
]
