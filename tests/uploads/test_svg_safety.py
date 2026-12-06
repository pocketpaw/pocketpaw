# Tests for svg_safety.svg_problem: which bytes may be stored as image/svg+xml.
#
# One case per payload class an SVG can carry, plus the bypasses that beat the
# old regex sanitizer (<svg/onload>, <set to="javascript:">, entity-encoded
# javascript:, the xml-stylesheet PI), and real editor exports that must pass.

from __future__ import annotations

import pytest

from pocketpaw.uploads.svg_safety import SVG_MAX_BYTES, svg_problem

NS = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'


def _svg(body: str, attrs: str = "") -> bytes:
    return f"<svg {NS} {attrs}>{body}</svg>".encode()


UNSAFE = {
    "script element": _svg("<script>alert(1)</script>"),
    "script cdata": _svg("<script><![CDATA[alert(1)]]></script>"),
    "onload on root": _svg("", 'onload="alert(1)"'),
    "slash-onload": b"<svg/onload=alert(1)>",
    "onclick on child": _svg('<rect onclick="alert(1)"/>'),
    "uppercase handler": _svg('<rect ONMOUSEOVER="alert(1)"/>'),
    "javascript href": _svg('<a href="javascript:alert(1)"><text>x</text></a>'),
    "javascript xlink:href": _svg('<a xlink:href="javascript:alert(1)"><text>x</text></a>'),
    "entity-encoded javascript": _svg('<a href="&#106;avascript:alert(1)">x</a>'),
    "tab-split javascript": _svg('<a href="java&#9;script:alert(1)">x</a>'),
    "set to javascript": _svg(
        '<a><set attributeName="href" to="javascript:alert(1)"/><text>x</text></a>'
    ),
    "animate xlink:href": _svg('<a><animate attributeName="xlink:href" values="#a"/></a>'),
    "external image href": _svg('<image href="https://evil.example/pixel.png"/>'),
    "external use": _svg('<use xlink:href="https://evil.example/sprite.svg#a"/>'),
    "data svg href": _svg('<image href="data:image/svg+xml;base64,PHN2Zy8+"/>'),
    "data html href": _svg('<a href="data:text/html,&lt;script&gt;alert(1)&lt;/script&gt;">x</a>'),
    "foreignObject": _svg("<foreignObject><div>hi</div></foreignObject>"),
    "xhtml namespace": _svg('<h:img xmlns:h="http://www.w3.org/1999/xhtml" src="x"/>'),
    "iframe": _svg("<iframe/>"),
    "embed": _svg("<embed/>"),
    "object": _svg("<object/>"),
    "doctype": b'<!DOCTYPE svg [<!ENTITY x "y">]>' + _svg("&x;"),
    "xxe": b'<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]>' + _svg("&x;"),
    "billion laughs": (
        b'<!DOCTYPE svg [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
        b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>' + _svg("<text>&c;</text>")
    ),
    "xml-stylesheet PI": b'<?xml-stylesheet type="text/xsl" href="data:,x"?>' + _svg(""),
    "style @import": _svg("<style>@import url(https://evil.example/a.css);</style>"),
    "style external url": _svg("<style>rect{fill:url(https://evil.example/a)}</style>"),
    "xhtml public doctype + &colon;": (
        b'<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Strict//EN" '
        b'"http://www.w3.org/TR/xhtml1/DTD/xhtml1-strict.dtd">'
        + _svg('<a><set attributeName="xlink&colon;href" to="javascript&colon;alert(1)"/></a>')
    ),
    "svg public doctype + &colon;": (
        b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
        b'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
        + _svg('<a><set attributeName="xlink&colon;href" to="javascript&colon;alert(1)"/></a>')
    ),
    "doctype naming another root": (
        b'<!DOCTYPE html PUBLIC "-//W3C//DTD SVG 1.1//EN" "svg11.dtd">' + _svg("")
    ),
    "system-only doctype": b'<!DOCTYPE svg SYSTEM "svg11.dtd">' + _svg(""),
    "svg public doctype with an internal subset": (
        b'<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "svg11.dtd" '
        b'[<!ATTLIST svg data-x CDATA "1">]>' + _svg("")
    ),
    "nesting past the depth cap": _svg("<g>" * 300 + "</g>" * 300),
    "internal subset, comment only": b"<!DOCTYPE svg [<!-- x -->]>" + _svg(""),
    "ATTLIST default onload": (
        b'<!DOCTYPE svg [<!ATTLIST svg onload CDATA "alert(1)">]>' + _svg("")
    ),
    "undefined entity via external DTD": (
        b'<!DOCTYPE svg SYSTEM "file:///etc/passwd">' + _svg("<text>&foo;</text>")
    ),
    "style split by child": _svg("<style>@import url(https://evil.example/a.css);<g/></style>"),
    "external DTD + internal subset": (
        b'<!DOCTYPE svg SYSTEM "http://evil.example/x.dtd" [<!ENTITY a "b">]>' + _svg("&a;")
    ),
    "attribute external url": _svg('<rect fill="url(https://evil.example/a#g)"/>'),
    "xml:base": _svg('<use xml:base="https://evil.example/" href="#a"/>'),
    "non-svg root": b"<html><body>hi</body></html>",
    "malformed": b"<svg><g></svg>",
    "utf-16 bom": "﻿<svg/>".encode("utf-16"),
    "latin-1 declaration": b'<?xml version="1.0" encoding="ISO-8859-1"?><svg/>',
    "svgz (gzip)": b"\x1f\x8b\x08\x00\x00\x00\x00\x00",
}


@pytest.mark.parametrize("payload", UNSAFE.values(), ids=UNSAFE.keys())
def test_unsafe_svg_is_refused(payload: bytes) -> None:
    assert svg_problem(payload) is not None


def test_oversize_svg_is_refused() -> None:
    padding = "<!--" + "x" * SVG_MAX_BYTES + "-->"
    assert "larger" in svg_problem(_svg(padding))


INKSCAPE = b"""<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<!-- Created with Inkscape (http://www.inkscape.org/) -->
<svg width="210mm" height="297mm" viewBox="0 0 210 297" version="1.1" id="svg5"
   inkscape:version="1.2" sodipodi:docname="logo.svg"
   xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
   xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"
   xmlns="http://www.w3.org/2000/svg" xmlns:svg="http://www.w3.org/2000/svg"
   xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
   xmlns:cc="http://creativecommons.org/ns#" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <sodipodi:namedview id="namedview7" pagecolor="#ffffff" inkscape:zoom="0.5"/>
  <defs id="defs2"><linearGradient id="g"><stop offset="0" style="stop-color:#000"/>
  </linearGradient></defs>
  <metadata><rdf:RDF><cc:Work rdf:about=""><dc:format>image/svg+xml</dc:format>
  <dc:type rdf:resource="http://purl.org/dc/dcmitype/StillImage"/></cc:Work></rdf:RDF>
  </metadata>
  <g inkscape:label="Layer 1" inkscape:groupmode="layer" id="layer1">
    <rect style="fill:url(#g);stroke:none" width="50" height="50" x="10" y="10"/>
  </g>
</svg>"""

FIGMA = b"""<svg width="120" height="40" viewBox="0 0 120 40" fill="none"
 xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">
<rect width="120" height="40" fill="url(#pattern0)"/>
<path d="M10 10H20V20H10Z" fill="#1877F2"/>
<defs><pattern id="pattern0" patternContentUnits="objectBoundingBox" width="1" height="1">
<use xlink:href="#image0" transform="scale(0.01)"/></pattern>
<image id="image0" width="100" height="100" xlink:href="data:image/png;base64,iVBORw0KGgo="/>
</defs>
<style>.a{fill:#fff}</style>
</svg>"""

ILLUSTRATOR = b"""<?xml version="1.0" encoding="utf-8"?>
<!-- Generator: Adobe Illustrator 27.0.0, SVG Export Plug-In . SVG Version: 6.00 Build 0)  -->
<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">
<svg version="1.1" id="Layer_1" xmlns="http://www.w3.org/2000/svg"
 xmlns:xlink="http://www.w3.org/1999/xlink" x="0px" y="0px" viewBox="0 0 100 100"
 style="enable-background:new 0 0 100 100;" xml:space="preserve">
<style type="text/css">.st0{fill:#1877F2;}</style>
<rect class="st0" width="100" height="100"/>
</svg>"""

SAFE = {
    "illustrator export": ILLUSTRATOR,
    "minimal": b'<svg xmlns="http://www.w3.org/2000/svg"/>',
    "no namespace": b"<svg><circle r='4'/></svg>",
    "utf-8 bom + prolog": b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?><svg/>',
    "inkscape export": INKSCAPE,
    "figma export": FIGMA,
    "local fragment link": _svg('<a href="#top"><text>x</text></a>'),
    "quoted fragment url()": _svg(
        """<style>.a{fill:url('#g')}</style><rect fill='url("#g")' style="fill:url( '#g' )"/>"""
    ),
    "nesting at the depth cap": _svg("<g>" * 255 + "</g>" * 255),
}


@pytest.mark.parametrize("payload", SAFE.values(), ids=SAFE.keys())
def test_clean_svg_is_accepted(payload: bytes) -> None:
    assert svg_problem(payload) is None


def test_deep_nesting_with_lots_of_text_is_refused_quickly() -> None:
    """100k nested elements with text between them used to cost O(depth) per
    text callback; the depth cap stops the parse early."""
    import time

    payload = _svg("<style>" + "<a>\n" * 100_000 + "</a>" * 100_000 + "</style>")
    start = time.monotonic()
    assert "deep" in (svg_problem(payload) or "")
    assert time.monotonic() - start < 2
