# ee/pocketpaw_ee/sites/badge.py — the FREE-TIER ATTRIBUTION BADGE: the
# server-rendered "Made with Paw Sites" pill every un-upgraded site carries,
# linking to the Paw Sites builder (BADGE_HREF). Removing it is what the paid
# per-site plan sells, so this module is an enforcement gate, not decoration.
#
# Shape mirrors ``paw_bar/embed.py``: inject into the built static tree between
# build and deploy, so the artifact that lands is already correct. The failure
# posture is the inverse: the badge FAILS CLOSED. An undecodable or unwritable page
# raises ``BadgeInjectionError`` and the publish aborts before deploy, because a
# badge that fails open is bypassed by making injection fail. The one non-fatal
# case is an empty/missing output root, which the deploy resolves its upload source
# from too (``resolve_static_output_rel``), so nothing ships from it either.
#
# LOCK / LOOK / GUARD. The anchor and every child that draws it (mark, paw paths,
# gradient stops, text) carry an inline ``!important`` lock on each property that
# could hide them; inline ``!important`` outranks the customer's own stylesheet,
# which we build from. A scoped ``<style>`` carries the look (``:hover``, the
# paw's shine sweep, reduced motion), which is harmless to restyle. The guard
# rule neutralises the pseudo-element overlay, the one vector with no element to
# lock. The badge is markup, never a script, and
# the mark is inline SVG, so nothing is fetched.
#
# Every injected badge is wrapped in sentinels, and ``strip_badge`` also matches
# the older un-sentinelled shape, so a republish replaces whatever badge a page
# carried. The partner co-brand reuses the same builders via ``text``/``href``/
# ``label``. Gated PER SITE in ``badge_required``, off ``SitePlanTier.badge_removal``.

from __future__ import annotations

import html
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

# The attribute stamped on the injected badge. Presence of this string in a page
# means "already badged" — the idempotence check on every re-publish. Same
# contract as ``paw_bar.embed.EMBED_MARKER``, deliberately a different string so
# the two features can never satisfy each other's check.
BADGE_MARKER = "data-paw-badge"

# The sentinels wrapping every injected badge. They exist so a LATER version can
# remove an EARLIER one without knowing anything about the markup between them:
# the badge is a thing we restyle, and the first version had no way to be
# replaced, so a republished site kept whatever badge it was first given.
BADGE_OPEN = "<!--paw-badge-->"
BADGE_CLOSE = "<!--/paw-badge-->"

# Removal patterns. The sentinelled one covers this version onward; the two legacy
# ones cover the un-sentinelled badge already deployed to live sites.
#
# EACH IS TEMPERED AND BOUNDED, and the first draft was neither. ``.*?`` between
# our own delimiters looks safe because "only our markup has our marker" — but the
# match does not have to START at our markup. A page carrying one stray
# ``<!--paw-badge-->`` (a customer who pasted it, or an imported page that already
# had one) matched from THAT open forward to OUR badge's close, and everything
# between was deleted: a 3,127-byte page came out at 26 bytes, the whole body gone.
#
# The tempered group ``(?:(?!<open>)[\s\S])`` cannot cross a second opening
# delimiter, so a stray open can no longer swallow the region up to our real badge
# — the match fails there and succeeds on our badge alone, leaving their content
# untouched. The ``{0,N}`` bound is the backstop: our whole snippet is ~9KB, so
# nothing legitimate approaches this, and a pattern that somehow still ran away
# would drop a bounded region rather than a page.
#
# The customer cannot USE any of this — a stripped page is immediately re-injected,
# so there is no bypass here, only the risk of destroying their content.
_MAX_BADGE_SPAN = 16384


def _tempered(open_pat: str, close_pat: str, guard: str) -> re.Pattern[str]:
    """``open … close``, unable to cross another ``guard``, bounded in length."""
    return re.compile(
        open_pat + r"(?:(?!" + guard + r")[\s\S]){0," + str(_MAX_BADGE_SPAN) + r"}?" + close_pat
    )


_SENTINELLED_RE = _tempered(re.escape(BADGE_OPEN), re.escape(BADGE_CLOSE), re.escape(BADGE_OPEN))
_LEGACY_STYLE_RE = _tempered(
    r"<style>(?=[^<]*a\[" + re.escape(BADGE_MARKER) + r"\])", r"</style>", r"<style[\s>]"
)
# ``="1"`` is the value this module has always emitted, so requiring it is a
# positive identification rather than "any element wearing our attribute name".
_LEGACY_ANCHOR_RE = _tempered(r"<a\s+" + re.escape(BADGE_MARKER) + r'="1"', r"</a>", r"<a[\s>]")

# Where the badge points: the Paw Sites builder in Paw OS, so a visitor who
# likes the site can make their own. This constant is the single place it
# changes (the sites' own hostname is a separate, still-open decision).
BADGE_HREF = "https://os.pocketpaw.xyz/sites"

BADGE_TEXT = "Made with Paw Sites"

_HTML_SUFFIXES = (".html", ".htm")

# PH-5: where a partner-sold site's co-brand mark points — the Paw Partners page.
PARTNERS_HREF = "https://pocketpaw.xyz/partners"

# THE LOCK. The properties an author stylesheet would reach for to hide the badge,
# inline and ``!important``. A style-attribute ``!important`` is the strongest
# author-origin declaration in the cascade — it beats ``#id .cls {display:none
# !important}`` in the customer's own stylesheet, which is the realistic attack
# (they never touch our built artifact, but we build FROM their source).
#
# ``transform`` is locked, and that is a deliberate cost: it rules out a hover
# LIFT, because a locked transform cannot be re-enabled for one state. Losing
# ``transform:scale(0)`` as a hiding vector is worth more than the animation, so
# the hover below moves colour and shadow instead of position. Do not trade the
# lock back for the lift.
_LOCKED_STYLE = (
    "position:fixed!important;"
    "right:16px!important;"
    "bottom:16px!important;"
    "z-index:2147483647!important;"
    "display:inline-flex!important;"
    "visibility:visible!important;"
    "opacity:1!important;"
    "width:auto!important;"
    "height:auto!important;"
    "max-width:none!important;"
    "max-height:none!important;"
    "min-width:0!important;"
    "clip-path:none!important;"
    "transform:none!important;"
    "filter:none!important;"
    "pointer-events:auto!important;"
    "font-size:12px!important;"
    "text-indent:0!important;"
)

# THE CHILD LOCK, and the reason it exists is a bug this module shipped with.
#
# Locking the anchor alone is not enough, and the gap was invisible because every
# locked property still reported "visible". The mark and the text are separate
# elements INSIDE the anchor, and an element with no inline style is styleable by
# any author rule — it does not even need ``!important``:
#
#     a[data-paw-badge] span { display:none }
#     a[data-paw-badge] svg  { display:none }
#
# Two ordinary lines left the anchor fixed, opaque, at max z-index, and carrying
# nothing: an empty pill. Enforcement that only defends the container is not
# enforcement, so the children now carry the same treatment.
_CHILD_LOCK = (
    "visibility:visible!important;"
    "opacity:1!important;"
    "position:static!important;"
    "transform:none!important;"
    "filter:none!important;"
    "clip-path:none!important;"
    "max-width:none!important;"
    "max-height:none!important;"
)

# ``color`` and ``font-size`` are hiding vectors on TEXT specifically —
# ``color:transparent`` and ``font-size:0`` each erase the wording while leaving a
# perfectly "visible" element behind. ``letter-spacing`` collapses it the same way.
_SPAN_LOCK = _CHILD_LOCK + (
    "display:inline!important;"
    "font-size:12px!important;"
    "line-height:1!important;"
    "color:#f4f6f8!important;"
    "letter-spacing:.01em!important;"
    "text-indent:0!important;"
    "white-space:nowrap!important;"
)

# THE MARK PAINT. The mark is a rainbow paw with a gloss highlight: two copies of
# the same path, one filled with each gradient. The paint IS the mark:
# ``fill:transparent`` erases it and ``fill-rule:nonzero`` fills the toe and door
# cutouts into a blob. Presentation attributes lose to any author rule on
# specificity alone, so the paint is locked inline on every path (an inherited
# value from the <svg> loses to ``a[data-paw-badge] path{fill:transparent}``).
# Each url() fill carries a fallback colour, so a gradient ref that fails to
# resolve still paints: solid for the rainbow, nothing for the gloss.
_SHAPE_PAINT = "fill-opacity:1!important;fill-rule:evenodd!important;stroke:none!important;"
_RAINBOW_ID = "paw-badge-rainbow"
_GLOSS_ID = "paw-badge-gloss"
_SHINE_ID = "paw-badge-shine"
_CLIP_ID = "paw-badge-clip"
_SHAPE_ID = "paw-badge-paw"
_RAINBOW_FILL = "fill:url(#paw-badge-rainbow) #ff5f6d!important;"
_GLOSS_FILL = "fill:url(#paw-badge-gloss) transparent!important;"

# ``max-width`` is in the common set for a reason the mark makes obvious: a locked
# ``width`` is still beaten by ``max-width:0``, so locking one without the other
# locks nothing. ``flex:none`` stops a flex parent shrinking it to zero. The box
# is 17px tall and keeps the mark's 208:227 aspect, so it is 15.6px wide.
_MARK_LOCK = (
    _CHILD_LOCK + "display:block!important;"
    "width:15.6px!important;"
    "height:17px!important;"
    "min-width:15.6px!important;"
    "min-height:17px!important;"
    "flex:none!important;" + _SHAPE_PAINT
)

# The paths draw the mark, so each carries its own lock: ``display:none`` or
# ``opacity:0`` aimed at a path would empty the svg while the svg itself stays
# locked and "visible".
_RAINBOW_LOCK = _CHILD_LOCK + "display:inline!important;" + _RAINBOW_FILL + _SHAPE_PAINT
_GLOSS_LOCK = _CHILD_LOCK + "display:inline!important;" + _GLOSS_FILL + _SHAPE_PAINT


def _stop(offset: str, color: str, opacity: str = "1") -> str:
    """A gradient stop with its paint locked inline. Left as attributes,
    ``a[data-paw-badge] stop{stop-color:transparent}`` would erase the mark."""
    return (
        f'<stop offset="{offset}" style="stop-color:{color}!important;'
        f'stop-opacity:{opacity}!important;"/>'
    )


# Diagonal rainbow, then a white gloss that is hard-edged at .45/.46 so the shine
# covers the top half only.
_MARK_DEFS = (
    "<defs>"
    f'<linearGradient id="{_RAINBOW_ID}" x1="0" y1="0" x2="1" y2="1">'
    + _stop("0", "#ff5f6d")
    + _stop(".25", "#ffc371")
    + _stop(".5", "#3ee68f")
    + _stop(".75", "#2fb8ff")
    + _stop("1", "#a46bff")
    + "</linearGradient>"
    f'<linearGradient id="{_GLOSS_ID}" x1="0" y1="0" x2="0" y2="1">'
    + _stop("0", "#fff", ".65")
    + _stop(".45", "#fff", ".08")
    + _stop(".46", "#fff", "0")
    + "</linearGradient>"
    f'<linearGradient id="{_SHINE_ID}">'
    + _stop("0", "#fff", "0")
    + _stop(".42", "#fff", "0")
    + _stop(".5", "#fff", ".85")
    + _stop(".58", "#fff", "0")
    + _stop("1", "#fff", "0")
    + "</linearGradient>"
    # The shine is clipped to the paw by reusing the rainbow path (``<use>``, not a
    # third 2KB copy of the path); its clip-rule attribute keeps the cutouts open.
    f'<clipPath id="{_CLIP_ID}"><use href="#{_SHAPE_ID}"/></clipPath>'
    "</defs>"
)

# THE SHINE. A narrow white band, rotated 20 degrees, that the look CSS slides
# across the paw. Decoration, so deliberately NOT locked: hiding it is harmless,
# and it must stay free of ``_CHILD_LOCK``'s ``transform:none``, which would pin
# it. Its REST position (no CSS, or reduced motion) is parked off the mark to the
# right; the 3x-wide rect carries the band at its middle, and the animation
# translates it -100% (band left of the mark) back to rest.
_MARK_SHINE = (
    f'<g clip-path="url(#{_CLIP_ID})"><g transform="rotate(20 104 113.5)">'
    f'<rect data-paw-shine x="104" y="-60" width="624" height="347" fill="url(#{_SHINE_ID})"/>'
    "</g></g>"
)

# THE LOOK. Everything below is presentation and degrades safely: a customer who
# restyles it still has a visible badge, because the lock above is what keeps it
# on the page.
#
# Why a <style> block at all, when the lock is inline: ``:hover`` and
# ``prefers-reduced-motion`` cannot be expressed in a style attribute. Splitting
# them is what buys a badge that looks considered instead of stamped on, without
# weakening the part that enforces.
#
# Scoped to the marker attribute so it cannot touch the customer's own elements,
# and every declaration is a single rule — no resets, no ``*`` selectors.
_LOOK_CSS = (
    "a[data-paw-badge]{"
    "align-items:center;gap:7px;padding:7px 13px 7px 8px;border-radius:999px;"
    "background:rgba(15,17,21,.78);"
    "-webkit-backdrop-filter:blur(14px) saturate(140%);"
    "backdrop-filter:blur(14px) saturate(140%);"
    "border:1px solid rgba(255,255,255,.16);"
    "color:#f4f6f8;"
    "font-family:ui-sans-serif,system-ui,-apple-system,'Segoe UI',sans-serif;"
    "font-weight:500;line-height:1;letter-spacing:.01em;text-decoration:none;"
    "box-shadow:0 1px 2px rgba(0,0,0,.28),0 8px 24px -6px rgba(0,0,0,.45);"
    "transition:background .18s ease,border-color .18s ease,box-shadow .18s ease;"
    "}"
    "a[data-paw-badge]:hover{"
    "background:rgba(22,25,31,.9);"
    "border-color:rgba(255,255,255,.3);"
    "box-shadow:0 1px 2px rgba(0,0,0,.3),0 12px 32px -6px rgba(0,0,0,.55);"
    "}"
    "a[data-paw-badge]:focus-visible{"
    "outline:2px solid #0A84FF;outline-offset:2px;"
    "}"
    # The shine sweeps for the first 15% (~0.9s) of a 6s cycle, then rests off the
    # mark; hover runs the same cycle faster. fill-box makes -100% one rect width.
    "a[data-paw-badge] [data-paw-shine]{"
    "transform-box:fill-box;animation:paw-badge-shine 6s ease-in-out infinite;"
    "}"
    "a[data-paw-badge]:hover [data-paw-shine]{animation-duration:2s;}"
    "@keyframes paw-badge-shine{0%{transform:translateX(-100%)}15%,to{transform:none}}"
    "@media(prefers-reduced-motion:reduce){"
    "a[data-paw-badge],a[data-paw-badge] [data-paw-shine]{transition:none;animation:none;}"
    "}"
)

# THE GUARD. One vector that CANNOT be locked inline, because it has no element to
# put a style attribute on: a pseudo-element painted over the badge —
# ``a[data-paw-badge]::after{content:"";position:absolute;inset:0;background:#fff}``
# — covers it as cheaply as the child bypass did.
#
# So this rule lives in the stylesheet by necessity, not by preference, and it is
# the ONE place ``!important`` is allowed outside the element lock. It is emitted
# LAST in the document, so it beats an author rule of equal specificity on order.
#
# It is NOT airtight, and that is worth stating plainly rather than discovering
# later: a higher-specificity author rule (``body a[data-paw-badge]::after``) with
# ``!important`` still wins. Neither this nor any CSS can stop a customer script
# appending an overlay at runtime. The badge raises the cost of removal; it does
# not make removal impossible, and nothing rendered inside a page the customer
# controls ever could.
_GUARD_CSS = (
    "a[data-paw-badge]::before,a[data-paw-badge]::after"
    "{content:none!important;display:none!important;}"
)

# The paw mark: the Paw OS brand mark (paw with a house-door cutout), inlined.
# Inline because the page is served from the edge with no asset pipeline of ours
# behind it: an <img src> would be a second request to a host this site does not
# own, and a CSP or an offline viewer would leave a broken box where the brand goes.
#
# Copied verbatim from paw-enterprise ``src/lib/components/brand/PawMark.svelte``:
# one evenodd path on a 208x227 grid, so the toe pads and the door are true
# cutouts. Do not redraw or "tidy" the path; matching the product's mark is the
# point. It is split across literals only for line length; the test pins the
# whole string. Two things are deliberately NOT copied: ``xmlns`` (inline SVG in
# HTML needs none, and it would be a second URL in the snippet) and
# ``fill="currentColor"`` (a presentation attribute any author rule beats; the
# paint lives in the inline locks above).
#
# Not airtight (see the guard note above): CSS can replace the path's geometry
# (the ``d`` property), and a customer element earlier in the DOM with the same
# gradient id would win the ``url(#...)`` lookup. No inline lock pins either.
_MARK_D = (
    "M100.231 0.303503C106.365 -0.932781 116.772 1.78523 122.18 5.24483C133.773 12.6626 "
    "139.212 21.7545 142.771 35.4699C142.936 35.3795 143.1 35.2897 143.263 35.201C150.697 "
    "31.1403 155.387 28.5795 164.198 28.7001C180.709 28.9263 193.341 40.7007 197.252 "
    "58.0794C198.887 65.3445 198.771 70.7834 199.289 78.0019L201.4 104.964C202.789 121.557 "
    "204.098 138.156 205.331 154.762L206.479 168.898C206.524 169.415 206.571 169.949 206.618 "
    "170.496L206.623 170.552L206.624 170.56C206.861 173.277 207.122 176.277 207.087 "
    "178.803C206.842 191.676 201.96 203.921 193.51 212.875C186.885 219.883 176.872 225.628 "
    "167.645 226.044C164.23 226.198 163.386 226.285 163.277 226.326C163.836 226.36 163.165 "
    "226.368 163.277 226.326C162.858 226.3 161.749 226.259 159.103 226.212L159.068 "
    "170.204L103.553 132L47.966 170.435L47.9688 226.21C47.9688 226.21 47.9688 227 40.7219 "
    "226.306C33.4749 225.612 29 223.776 24.3883 221.146C13.6495 215.022 5.54201 204.519 "
    "1.8169 191.906C0.536499 187.562 -0.0746744 183.016 0.00727109 178.453C0.0380007 175.422 "
    "0.396511 171.865 0.642347 168.81L1.91535 153.279L5.67517 107.17C6.42747 98.2695 7.19229 "
    "89.3646 7.86265 80.4552C8.2462 75.3512 8.04817 69.6719 8.79536 64.6941C9.53116 59.5111 "
    "11.0312 54.4941 13.2369 49.8381C21.2477 32.8682 36.8338 25.1829 53.8136 30.3421C57.7242 "
    "31.5298 60.9053 33.4493 64.4722 35.4876C65.9683 28.538 68.8865 22.0518 73.0082 "
    "16.518C79.899 7.27159 89.3728 1.4926 100.231 0.303503Z M102.079 23.3994C113.241 21.9369 "
    "120.158 33.8879 122.115 44.6203C124.708 58.8434 120.258 84.044 105.176 87.4163C80.7785 "
    "89.9545 75.2471 27.2988 102.079 23.3994Z M161.273 51.4293C164.227 51.1227 167.693 "
    "52.0379 170.114 53.9208C187.893 67.75 173.35 105.648 155.164 109.863C151.456 110.207 "
    "147.787 109.794 144.897 107.056C133.184 95.9604 138.372 72.4734 146.639 60.8572C150.508 "
    "55.4205 155.369 52.1917 161.273 51.4293Z M43.0541 52.2344C68.5365 50.0661 80.0554 "
    "106.851 55.2669 109.957C41.4026 110.448 31.6322 92.4527 29.4089 79.52C27.4327 68.0262 "
    "30.9782 54.51 43.0541 52.2344Z M84 185H125V226H84Z"
)
_MARK_SVG = (
    '<svg width="15.6" height="17" viewBox="0 0 208 227" aria-hidden="true" '
    f'focusable="false" style="{_MARK_LOCK}">'
    f"{_MARK_DEFS}"
    f'<path id="{_SHAPE_ID}" fill-rule="evenodd" clip-rule="evenodd" '
    f'style="{_RAINBOW_LOCK}" d="{_MARK_D}"/>'
    f'<path fill-rule="evenodd" clip-rule="evenodd" style="{_GLOSS_LOCK}" d="{_MARK_D}"/>'
    f"{_MARK_SHINE}"
    "</svg>"
)


class BadgeInjectionError(RuntimeError):
    """A page that should have been badged was not.

    Raised — never swallowed — so ``publish_pocket`` aborts before deploy. See the
    failure-posture note at the top of this module: silently continuing here hands
    out an unbadged free site, which is the exact outcome the badge exists to
    prevent.
    """


def badge_required(*, badge_removal: bool) -> bool:
    """Whether this site must carry the badge.

    One line today, and deliberately its own function: this is the single
    chokepoint every caller asks, so when per-site entitlements arrive (step 2 of
    the build order) the plumbing changes here and nowhere else.

    ``badge_removal`` comes off the site's ``SitePlanTier``. It defaults to False
    everywhere it is resolved, so an unknown/absent/misspelled tier means BADGED —
    fail-closed on the gate as well as on the injection.
    """
    return not badge_removal


def _ascii_escape(value: str) -> str:
    """HTML-escape ``value`` and spell any non-ASCII as a character reference.

    ASCII is load-bearing, not tidy: ``inject_into_tree`` writes a non-UTF-8 page
    back as latin-1, and a co-brand name in Devanagari (or the middle dot in the
    co-brand text) would not encode — the publish would abort. ``&#183;`` renders
    exactly like ``·``. ASCII input comes back unchanged, so the default badge is
    byte-identical.
    """
    return html.escape(value).encode("ascii", "xmlcharrefreplace").decode("ascii")


def build_badge_anchor(
    *, text: str = BADGE_TEXT, href: str = BADGE_HREF, label: str | None = None
) -> str:
    """Just the anchor — the element that carries the lock.

    Split out from ``build_badge_html`` so the lock can be asserted against the
    ELEMENT rather than the whole snippet. Searching the snippet for
    ``display:`` finds whichever copy comes first, and the look block legitimately
    carries unlocked declarations, so a test scanning the whole string measures
    the wrong one and passes while the lock is gone.

    EVERY element here carries a lock — anchor, mark and text. The children are
    not decoration inside a locked box: they are the badge, and an unlocked child
    is a two-line bypass (see ``_CHILD_LOCK``).

    ``text`` / ``href`` / ``label`` (label defaults to the text) are how the
    partner co-brand mark reuses this element; the defaults are the free badge.
    """
    text = _ascii_escape(text)
    label = text if label is None else _ascii_escape(label)
    return (
        f'<a {BADGE_MARKER}="1" href="{_ascii_escape(href)}" target="_blank" '
        f'rel="noopener noreferrer nofollow" '
        f'aria-label="{label}" '
        f'style="{_LOCKED_STYLE}">{_MARK_SVG}'
        f'<span style="{_SPAN_LOCK}">{text}</span></a>'
    )


def build_badge_html(
    *, text: str = BADGE_TEXT, href: str = BADGE_HREF, label: str | None = None
) -> str:
    """The full badge snippet: the scoped look, then the locked anchor.

    No script, and nothing fetched — the mark is an inline SVG, so the badge is
    complete the moment the HTML arrives and survives a blocked CDN, a strict CSP
    and a reader with JavaScript off. Those are the same conditions under which a
    script-injected badge quietly disappears, which is why this one is markup.
    """
    anchor = build_badge_anchor(text=text, href=href, label=label)
    return f"{BADGE_OPEN}<style>{_LOOK_CSS}{_GUARD_CSS}</style>{anchor}{BADGE_CLOSE}"


def strip_badge(page: str) -> str:
    """Remove any badge this module has ever injected, leaving the page otherwise
    byte-identical.

    Two patterns, because the badge outlived its first markup:
      * SENTINELLED — everything between the comment markers. Every badge from
        this version on is wrapped, so removal never has to understand the markup
        inside and a future restyle costs nothing here.
      * LEGACY — the un-sentinelled shapes already deployed: the scoped style
        block and the anchor. Both are matched on our own marker only, so nothing
        of the customer's can be caught by them.

    Regex over HTML is normally a bad idea; it is bounded here because this only
    ever matches markup THIS module wrote, whose shape is known exactly.
    """
    page = _SENTINELLED_RE.sub("", page)
    page = _LEGACY_STYLE_RE.sub("", page)
    page = _LEGACY_ANCHOR_RE.sub("", page)
    return page


def inject_into_html(page: str, badge: str) -> str | None:
    """Return ``page`` carrying the CURRENT badge, or ``None`` if it already does.

    REPLACES rather than skips. Skip-if-present is what
    ``paw_bar.embed.inject_into_html`` does, and it is right there — that snippet
    never changes. The badge is markup we iterate on, and PERF-3 builds into a
    STABLE per-pocket working dir, so an already-injected page comes back around
    on the next publish. Skipping it pinned the first badge a site was ever given,
    permanently, which is exactly how a restyle reached a republished site and
    changed nothing.

    Still returns ``None`` when the page already carries this exact badge, so the
    steady-state re-publish writes nothing and the caller's "changed" count stays
    honest.

    The insertion point is the LAST ``</body>``: a page can mention the string in
    an inline script or a code sample, and the real closing tag is the final one.
    A page with no ``</body>`` at all (a fragment, a hand-written partial) gets
    the badge appended rather than skipped — an unbadged page is the one outcome
    this module does not accept.
    """
    stripped = strip_badge(page)
    idx = stripped.lower().rfind("</body>")
    if idx == -1:
        updated = f"{stripped}{badge}"
    else:
        updated = f"{stripped[:idx]}{badge}{stripped[idx:]}"
    # No surrounding whitespace, and that is load-bearing rather than tidy:
    # ``strip_badge`` removes exactly the sentinelled block, so any newline added
    # around it would survive the strip and make the round-trip differ from the
    # original by one character — which reads as "changed" on every single
    # re-publish and rewrites every page forever.
    return None if updated == page else updated


def inject_into_tree(
    root: Path, *, text: str = BADGE_TEXT, href: str = BADGE_HREF, label: str | None = None
) -> list[Path]:
    """Badge every HTML page under ``root``; return the pages rewritten.

    ``text`` / ``href`` / ``label`` go straight to ``build_badge_html`` (the
    partner co-brand mark); because every variant shares the marker and the
    sentinels, injecting one replaces whichever the page carried before.

    FAILURE-CLOSED ON EVERY PAGE THAT WILL SHIP, which is what separates this from
    ``paw_bar.embed.inject_into_tree`` (that one logs and skips, because a bar is
    worth less than a deploy):

      * an unreadable or unwritable page RAISES — that page exists, the deploy
        will upload it, and it would go out unbadged. This is the whole
        enforcement.

    An UNDECODABLE page does not raise, and used to. It is badged through a
    byte-preserving latin-1 round-trip instead — see the read block below. A
    non-UTF-8 page is an ordinary imported one, not an attack, and raising made
    that site permanently unpublishable with no override.

    ...but NOT on an empty root, and the distinction is deliberate rather than a
    softening. ``root`` here is ``project_dir / resolve_static_output_rel(...)`` —
    the SAME path ``sites.local_server`` and the Cloudflare deploy resolve their
    upload source from. So if there is no tree, or a tree with no HTML in it, the
    deploy has nothing to ship from that root either: there is no state where the
    badge finds nothing and a real page still goes live. Raising there would not
    protect a single site; it would only turn every stubbed-build test into a
    publish failure. It logs at WARNING and returns instead.

    Do not "restore" the raise without first checking that the deploy still reads
    this same root — the argument above is the only thing making it safe.

    An already-badged page is skipped SILENTLY and counts as a success: that is
    the steady state on re-publish, and logging it would bury real failures under
    a line per page per deploy.
    """
    if not root.is_dir():
        logger.warning(
            "sites badge: no built static tree at %s — nothing to badge (the deploy "
            "reads this same root, so nothing ships from it either)",
            root,
        )
        return []

    badge = build_badge_html(text=text, href=href, label=label)
    changed: list[Path] = []
    seen_pages = 0

    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in _HTML_SUFFIXES:
            continue
        seen_pages += 1
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise BadgeInjectionError(f"unreadable page {path} — refusing to deploy") from exc

        # UTF-8 first, latin-1 as a BYTE-PRESERVING fallback rather than a raise.
        #
        # The raise was the wrong tool here. A page that will not decode as UTF-8 is
        # not an attack — it is an ordinary imported page (sites/import crawls real
        # sites, which are full of windows-1252) — and refusing it meant that site
        # could never publish again, with no operator override anywhere. A
        # permanent, un-overridable publish failure is a worse outcome than the one
        # it was protecting against.
        #
        # latin-1 round-trips ANY byte sequence exactly (every byte maps to one
        # code point and back), and the badge is pure ASCII, so writing back in the
        # same codec reproduces the original bytes with ASCII spliced in. That is
        # safe for every ASCII-compatible encoding — utf-8, latin-1, windows-1252,
        # the whole ISO-8859 family. ``test_the_badge_is_pure_ascii`` pins the
        # assumption the fallback rests on for the default badge, and
        # ``_ascii_escape`` keeps it true for caller-supplied text (a partner's
        # co-brand name in any script, the middle dot) —
        # ``test_a_hostile_cobrand_name_is_escaped_and_ascii`` pins that half. A raw
        # non-ASCII character would either abort the publish here
        # (``UnicodeEncodeError``) or be written as a latin-1 byte into a page whose
        # real codec may not be latin-1.
        try:
            page, codec = raw.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            page, codec = raw.decode("latin-1"), "latin-1"
            logger.info(
                "sites badge: %s is not UTF-8 — badging it byte-preserving as latin-1",
                path,
            )

        updated = inject_into_html(page, badge)
        if updated is None:
            continue
        try:
            path.write_bytes(updated.encode(codec))
        except (OSError, UnicodeEncodeError) as exc:
            raise BadgeInjectionError(f"unwritable page {path} — refusing to deploy") from exc
        changed.append(path)

    if seen_pages == 0:
        logger.warning(
            "sites badge: no HTML pages under %s — nothing to badge (same root the "
            "deploy uploads from, so nothing ships from it either)",
            root,
        )

    return changed


__all__ = [
    "BADGE_HREF",
    "BADGE_MARKER",
    "BADGE_TEXT",
    "PARTNERS_HREF",
    "BadgeInjectionError",
    "badge_required",
    "build_badge_anchor",
    "build_badge_html",
    "inject_into_html",
    "inject_into_tree",
]
