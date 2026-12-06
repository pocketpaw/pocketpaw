# svg_safety.py — decides whether uploaded bytes may be stored as image/svg+xml.
#
# An SVG is a document, not a picture: it can carry script, event handlers,
# javascript: links, embedded HTML and external fetches. The upload pipeline
# only records ``image/svg+xml`` for bytes that pass ``svg_problem``; anything
# else is stored as application/octet-stream and can only ever download.
#
# Validate-and-reject, never sanitize-and-rewrite: we never serialize a cleaned
# copy, so a parser/serializer mismatch cannot reintroduce a payload. The parse
# is stdlib expat, which is what defusedxml wraps: a DOCTYPE with an internal
# subset is refused as it opens, before any entity is declared or expanded (no
# XXE, no billion laughs); entity declarations and processing instructions
# (xml-stylesheet) are refused too. A bare public DOCTYPE (Illustrator) passes.
# Encoding is pinned to UTF-8 so expat and the browser read the same characters.
#
# This is one layer. The download rails also serve every non-inline type with
# ``attachment`` + nosniff + a script-free sandbox CSP (config.download_headers).

from __future__ import annotations

import re
import xml.parsers.expat

SVG_MIME = "image/svg+xml"

#: Larger SVGs are not parsed; they are stored download-only.
SVG_MAX_BYTES = 1024 * 1024

_XHTML_NS = "http://www.w3.org/1999/xhtml"
_XML_NS = "http://www.w3.org/XML/1998/namespace"

# Elements that run script, embed another document, or play media. Matched on
# the local name in any namespace.
_BANNED_ELEMENTS = frozenset(
    {"script", "foreignobject", "iframe", "embed", "object", "handler", "listener"}
    | {"audio", "video", "frame", "frameset", "applet", "base", "meta", "link"}
)
_ANIMATION_ELEMENTS = frozenset({"set", "animate", "animatemotion", "animatetransform"})

# The only hrefs allowed: same-document fragments and inline raster images.
_RASTER_DATA_URL = re.compile(r"data:image/(?:png|jpeg|gif|webp);base64,[a-z0-9+/=]*", re.I)
# A url(...) that is not a same-document fragment, or a CSS @import.
_EXTERNAL_CSS = re.compile(r"@import|url\s*\(\s*['\"]?(?!\s*#)", re.I)
# Browsers drop whitespace and control characters inside a URL scheme.
_URL_NOISE = re.compile(r"[\x00-\x20\x7f]+")


class _Unsafe(Exception):
    pass


def _local(name: str) -> tuple[str, str]:
    """(namespace, lowercase local name) from expat's ``"ns local"`` form."""
    ns, _, local = name.rpartition(" ")
    return ns, local.lower()


def _check_attr(element: str, name: str, value: str) -> None:
    ns, local = _local(name)
    squashed = _URL_NOISE.sub("", value).lower()
    if local.startswith("on"):
        raise _Unsafe(f"event handler attribute {local!r}")
    if "javascript:" in squashed or "vbscript:" in squashed:
        raise _Unsafe(f"script URL in {local!r}")
    if ns == _XML_NS and local == "base":
        raise _Unsafe("xml:base")
    if local == "href" and not (
        squashed.startswith("#") or _RASTER_DATA_URL.fullmatch(_URL_NOISE.sub("", value))
    ):
        raise _Unsafe("external or non-fragment href")
    if element in _ANIMATION_ELEMENTS and local == "attributename":
        if squashed.rpartition(":")[2] == "href":
            raise _Unsafe("animation targets href")
    if _EXTERNAL_CSS.search(value):
        raise _Unsafe(f"external url() or @import in {local!r}")


def svg_problem(data: bytes) -> str | None:
    """Why ``data`` may not be served as ``image/svg+xml``, or ``None`` if it may."""
    if len(data) > SVG_MAX_BYTES:
        return f"larger than {SVG_MAX_BYTES} bytes"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "UTF-16 is not accepted"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return "not UTF-8"

    parser = xml.parsers.expat.ParserCreate(namespace_separator=" ")
    stack: list[str] = []
    style_text: list[str] = []

    def xml_decl(_version, encoding, _standalone):
        if encoding and encoding.lower() not in ("utf-8", "utf8"):
            raise _Unsafe(f"declared encoding {encoding!r}")

    def refuse(what):
        def handler(*_args):
            raise _Unsafe(what)

        return handler

    def start(name, attrs):
        ns, local = _local(name)
        if not stack and local != "svg":
            raise _Unsafe(f"root element is {local!r}, not svg")
        if local in _BANNED_ELEMENTS or ns == _XHTML_NS:
            raise _Unsafe(f"element {local!r}")
        for attr, value in attrs.items():
            _check_attr(local, attr, value)
        stack.append(local)

    def end(_name):
        if stack.pop() == "style":
            if _EXTERNAL_CSS.search("".join(style_text)):
                raise _Unsafe("external url() or @import in <style>")
            style_text.clear()

    def chars(text):
        if "style" in stack:
            style_text.append(text)

    def doctype(_name, _sysid, _pubid, has_internal_subset):
        # Illustrator writes <!DOCTYPE svg PUBLIC ...>. With no internal subset
        # it declares nothing and neither expat nor a browser fetches the DTD;
        # an internal subset is where entities (XXE, billion laughs) live.
        if has_internal_subset:
            raise _Unsafe("DOCTYPE with an internal subset")

    parser.XmlDeclHandler = xml_decl
    parser.StartDoctypeDeclHandler = doctype
    parser.EntityDeclHandler = refuse("entity declaration")
    parser.ProcessingInstructionHandler = refuse("processing instruction")
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.ExternalEntityRefHandler = refuse("external entity")
    parser.SkippedEntityHandler = refuse("undefined entity")
    try:
        parser.Parse(data, True)
    except _Unsafe as exc:
        return str(exc)
    except xml.parsers.expat.ExpatError as exc:
        return f"not well-formed XML ({exc})"
    return None
