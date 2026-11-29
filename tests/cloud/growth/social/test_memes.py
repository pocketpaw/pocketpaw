# tests/cloud/growth/social/test_memes.py — meme label fitting with no model: the brief carries
# the fit rule, and ``parse_meme`` squeezes a ``<text>`` whose estimated width runs past the
# drawing's bounds (``textLength`` + ``lengthAdjust``) while leaving everything it cannot
# measure safely (tspans, transforms, lists of x, no viewBox) exactly as drawn.

from __future__ import annotations

import re

from pocketpaw_ee.cloud.growth.social.memes import _MEME_BRIEF, fit_svg_text, parse_meme

_LONG = "When the client says the invoice is late but it was paid last Tuesday"

_FIXTURE = (
    '{"hook": "h", "caption": "c", "why": "w"}\n'
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1080 1080">'
    '<rect width="1080" height="1080" fill="white"/>'
    f'<text x="540" y="90" font-size="64" text-anchor="middle">{_LONG}</text>'
    '<text x="40" y="200" font-size="48">Me:</text>'
    f'<text x="40" y="300" style="font-size: 56px">{_LONG}</text>'
    f'<text x="540" y="400" font-size="64" text-anchor="middle"><tspan>{_LONG}</tspan></text>'
    f'<text x="540" y="500" font-size="64" transform="rotate(5)">{_LONG}</text>'
    f'<text x="540" y="600" font-size="64" textLength="900">{_LONG}</text>'
    "</svg>"
)


def _texts(svg: str) -> list[str]:
    return re.findall(r"<text\b[^>]*>", svg)


def test_the_brief_tells_the_model_to_fit_labels():
    assert "fit" in _MEME_BRIEF.lower() and "font-size" in _MEME_BRIEF


def test_overflowing_labels_are_squeezed_into_the_drawing():
    made = parse_meme(_FIXTURE)
    assert made is not None
    centred, short, styled, tspan, rotated, sized = _texts(made.svg)
    # Centred at 540 in a 1080 box: at most the width minus a margin either side.
    length = float(re.search(r'textLength="([\d.]+)"', centred).group(1))
    assert 900 <= length < 1080
    assert 'lengthAdjust="spacingAndGlyphs"' in centred
    # Start-anchored at x=40: what is left to the right edge, minus the margin.
    length = float(re.search(r'textLength="([\d.]+)"', styled).group(1))
    assert length < 1080 - 40
    assert "textLength" not in short
    for untouched in (tspan, rotated):
        assert "textLength" not in untouched
    assert sized.count("textLength") == 1 and "lengthAdjust" not in sized


def test_nothing_changes_without_a_viewbox_or_for_a_list_of_x():
    no_box = f'<svg><text x="10" font-size="64">{_LONG}</text></svg>'
    assert fit_svg_text(no_box) == no_box
    many_x = f'<svg viewBox="0 0 100 100"><text x="1 2 3" font-size="64">{_LONG}</text></svg>'
    assert fit_svg_text(many_x) == many_x


def test_text_with_a_quoted_angle_bracket_or_a_transformed_group_is_left_alone():
    quoted = (
        '<svg viewBox="0 0 1080 1080"><text x="40" data-x="a>b" font-size="64">'
        f"{_LONG}</text></svg>"
    )
    assert fit_svg_text(quoted) == quoted
    grouped = (
        '<svg viewBox="0 0 1080 1080"><g transform="scale(0.5)"><g>'
        f'<text x="40" font-size="64">{_LONG}</text></g></g>'
        f'<text x="40" font-size="64">{_LONG}</text></svg>'
    )
    fitted = fit_svg_text(grouped)
    assert fitted.count("textLength") == 1
    assert fitted.index("textLength") > fitted.index("</g></g>")


def test_a_label_just_over_the_width_is_not_stretched():
    # 80 chars x 20 x 0.6 = 960 against 940 of room: under the 110% slack.
    label = "a" * 80
    svg = f'<svg viewBox="0 0 1000 1000"><text x="30" font-size="20">{label}</text></svg>'
    assert fit_svg_text(svg) == svg
