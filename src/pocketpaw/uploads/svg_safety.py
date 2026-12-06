# svg_safety.py — decides whether uploaded bytes may be stored as image/svg+xml.
#
# An SVG is a document, not a picture: it can carry script, event handlers,
# javascript: links, embedded HTML and external fetches. The upload pipeline
# only records ``image/svg+xml`` for bytes that pass ``svg_problem``; anything
# else is stored as application/octet-stream and can only ever download.
#
# Validate-and-reject, never sanitize-and-rewrite: we never serialize a cleaned
# copy, so a parser/serializer mismatch cannot reintroduce a payload. The parse
# is stdlib expat, which is what defusedxml wraps. The only DOCTYPE allowed is
# the bare SVG one Illustrator writes (root ``svg``, public id
# ``-//W3C//DTD SVG...``, no internal subset); anything else is refused as it
# opens, before an entity is declared or expanded (no XXE, no billion laughs).
# Any named entity other than the five XML ones is refused before parsing,
# because expat silently drops an undeclared one inside an attribute while a
# browser that knows a DTD (Firefox maps XHTML's) would expand it. Processing
# instructions (xml-stylesheet) are refused, and nesting is capped at
# ``_MAX_DEPTH`` so a hostile file cannot make the parse slow.
# Encoding is pinned to UTF-8 so expat and the browser read the same characters.
#
# ``may_be_svg`` says which bytes need the check (the SVG type, or an XML type
# holding an ``<svg`` element) and ``stored_mime`` applies it to bytes already
# in memory, so every writer that records a mime shares one decision.
#
# This is one layer. The download rails also serve every non-inline type with
# ``attachment`` + nosniff + a script-free sandbox CSP (config.download_headers).

from __future__ import annotations

import re
import xml.parsers.expat

SVG_MIME = "image/svg+xml"

#: Larger SVGs are not parsed; they are stored download-only.
SVG_MAX_BYTES = 1024 * 1024

#: What bytes that may not render are recorded as.
OPAQUE_MIME = "application/octet-stream"

_MAX_DEPTH = 256

#: An ``<svg>`` element (optionally prefixed) in an XML file.
_SVG_ROOT = re.compile(rb"<(?:[\w.-]+:)?svg[\s/>]")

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
_EXTERNAL_CSS = re.compile(r"@import|url\s*\((?![\s'\"]*#)", re.I)
# Browsers drop whitespace and control characters inside a URL scheme.
_URL_NOISE = re.compile(r"[\x00-\x20\x7f]+")
# A named entity reference other than the five XML predefines.
_NAMED_ENTITY = re.compile(rb"&(?!(?:amp|lt|gt|quot|apos);)[A-Za-z_:][\w.:-]*;")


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

    if _NAMED_ENTITY.search(data):
        return "named entity other than the XML five"

    parser = xml.parsers.expat.ParserCreate(namespace_separator=" ")
    depth = 0
    style_depth = 0
    style_text: list[str] = []

    def xml_decl(_version, encoding, _standalone):
        if encoding and encoding.lower() not in ("utf-8", "utf8"):
            raise _Unsafe(f"declared encoding {encoding!r}")

    def refuse(what):
        def handler(*_args):
            raise _Unsafe(what)

        return handler

    def start(name, attrs):
        nonlocal depth, style_depth
        ns, local = _local(name)
        if depth == 0 and local != "svg":
            raise _Unsafe(f"root element is {local!r}, not svg")
        depth += 1
        if depth > _MAX_DEPTH:
            raise _Unsafe(f"nesting too deep (over {_MAX_DEPTH})")
        if local in _BANNED_ELEMENTS or ns == _XHTML_NS:
            raise _Unsafe(f"element {local!r}")
        for attr, value in attrs.items():
            _check_attr(local, attr, value)
        if local == "style":
            style_depth += 1

    def end(name):
        nonlocal depth, style_depth
        depth -= 1
        if _local(name)[1] == "style":
            style_depth -= 1
            if _EXTERNAL_CSS.search("".join(style_text)):
                raise _Unsafe("external url() or @import in <style>")
            style_text.clear()

    def chars(text):
        if style_depth:
            style_text.append(text)

    def doctype(name, _sysid, pubid, has_internal_subset):
        # Only the bare SVG DOCTYPE Illustrator writes. With no internal subset
        # it declares nothing, and neither expat nor a browser fetches the DTD.
        if has_internal_subset or name != "svg" or not (pubid or "").startswith("-//W3C//DTD SVG"):
            raise _Unsafe("DOCTYPE other than a bare SVG one")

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


def may_be_svg(mime: str, sample: bytes) -> bool:
    """Whether bytes claiming ``mime`` must pass ``svg_problem`` before that type
    is recorded: the SVG type itself, or an XML type with an ``<svg`` in ``sample``."""
    base = mime.split(";", 1)[0].strip().lower()
    if base == SVG_MIME:
        return True
    is_xml = base in ("text/xml", "application/xml") or base.endswith("+xml")
    return is_xml and bool(_SVG_ROOT.search(sample))


def stored_mime(mime: str, data: bytes) -> str:
    """The type to record for ``data``: ``mime``, unless it is an SVG that fails
    validation, which is recorded as ``OPAQUE_MIME`` and can only download.
    Parses, so call it through ``asyncio.to_thread`` from a coroutine."""
    if may_be_svg(mime, data) and svg_problem(data):
        return OPAQUE_MIME
    return mime
