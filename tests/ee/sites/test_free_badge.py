# tests/ee/sites/test_free_badge.py — a free site cannot ship without its badge.
# Created 2026-08-13 (feat/sites-free-badge). What this pins shut: the badge is the
# ONLY difference between the free tier and the paid per-site tier, so every way it
# could quietly not happen is a way to get the paid product for nothing. Four
# layers, matching where it can break:
#   * Pure injection (no I/O): the badge lands before </body>, a page with no
#     </body> still gets one, a second pass is a no-op, every page in a tree gets
#     one.
#   * The lock: it is server-rendered markup rather than a script, and every
#     property an author stylesheet would use to hide it is inline + !important.
#     A badge that a customer's own CSS can hide is not an enforcement mechanism.
#   * FAILURE-CLOSED on every page that ships: an unreadable/undecodable page and
#     an unwritable page each RAISE, and one bad page aborts the whole publish.
#     This is the inversion from ``_embed_concierge_bar`` (which logs and
#     continues) and it is the heart of the feature — if injection could fail
#     soft, the exploit is to make it fail. An EMPTY root is the one survivable
#     case, because the deploy resolves its upload source from that same root, so
#     nothing ships from it either; those two tests pin the reasoning so nobody
#     "restores" a raise that would protect no site.
#   * The gate: basic is badged, pro/business are not, and an unknown or missing
#     tier is BADGED (fail-closed on the gate too, so a typo can't buy a free
#     removal).
#
# Updated 2026-09-23 (feat/sites-badge-switch, VS-3): the owner's ``badge_hidden``
# preference. ``_Doc`` only sets the attribute when a test passes it, so every
# older fixture still models a row written before the field existed. New cases:
# entitled + shown is stamped, entitled + hidden ships clean, a free site that
# somehow holds hidden=True is still stamped, and a legacy doc behaves as before.
# The mutation that drops ``badge_hidden`` from the stamper's rule fails
# ``test_an_entitled_site_that_shows_the_badge_is_stamped``.
#
# Updated 2026-10-02 (feat/partners-cobrand, PH-5): the partner co-brand mark.
# ``_Doc`` gains ``partner_client_id`` (absent unless passed). New cases: the
# default builder call is unchanged, the co-brand text and partners href land
# (escaped, ASCII-only, never a tag), a paid non-partner site stays clean, a
# partner rung with no footer name (whitespace-only included) or a lapsed one falls
# back, a sold site moved to a monthly rung and hidden ships clean, a long name is
# shortened on screen but whole in the aria-label, and a republish swaps badge <->
# co-brand in both directions.

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pocketpaw_ee.cloud.billing import site_plans as site_plan_catalog
from pocketpaw_ee.sites import badge
from pocketpaw_ee.sites import service as sites_service

# --------------------------------------------------------------------------- #
# Layer 1 — injection (pure)
# --------------------------------------------------------------------------- #


def test_the_badge_lands_before_the_closing_body():
    page = "<!doctype html><html><body><h1>Atlas AC</h1></body></html>"

    out = badge.inject_into_html(page, badge.build_badge_html())

    assert out is not None
    assert out.index("<a ") < out.index("</body>")
    assert out.endswith("</body></html>")


def test_the_last_closing_body_wins():
    """A page can mention the string in a code sample; the real closing tag is the
    final one. Injecting at the FIRST match buries the badge inside the sample,
    where a <code> block renders it as text rather than a badge.

    The assertion has to be "after the first </body>", not "before the last one" —
    the latter is true even when the badge lands in the sample, which is how the
    ``rfind``->``find`` mutation escaped this test's first version."""
    page = "<html><body><code></body></code><p>real content</p></body></html>"

    out = badge.inject_into_html(page, badge.build_badge_html())

    assert out is not None
    # Count ANCHORS, not markers — the marker is also the look block's selector,
    # so it legitimately appears several times in one injection.
    assert out.count(f"<a {badge.BADGE_MARKER}") == 1
    assert out.index(f"<a {badge.BADGE_MARKER}") > out.lower().index("</body>")


def test_a_page_without_a_body_tag_still_gets_a_badge():
    """Fragments and hand-written partials have no </body>. Appending beats
    skipping — an unbadged page is the one outcome this module does not accept."""
    out = badge.inject_into_html("<h1>Atlas AC</h1>", badge.build_badge_html())

    assert out is not None
    assert badge.BADGE_MARKER in out


def test_rebadging_with_the_SAME_badge_is_a_no_op():
    """The steady state on every re-publish. Returning None (not the unchanged
    page) is what lets the caller skip the write."""
    once = badge.inject_into_html("<body>hi</body>", badge.build_badge_html())
    assert once is not None

    assert badge.inject_into_html(once, badge.build_badge_html()) is None


def test_an_OUTDATED_badge_is_replaced_not_kept():
    """The stale-badge bug, reported live: a site republished after the badge was
    restyled kept the badge it was first given.

    Skip-if-present is correct for the concierge bar, whose snippet never
    changes. The badge is markup we iterate on, and PERF-3 builds into a STABLE
    per-pocket working dir, so an already-injected page comes back around on the
    next publish. Skipping it pins the first badge a site ever got, forever."""
    old = (
        '<a data-paw-badge="1" href="https://pocketpaw.dev" '
        'style="background:#111;">Built with PocketPaw</a>'
    )
    page = f"<html><body><h1>site</h1>{old}</body></html>"

    out = badge.inject_into_html(page, badge.build_badge_html())

    assert out is not None, "an outdated badge must be replaced, not skipped"
    assert "background:#111" not in out
    assert out.count(f"<a {badge.BADGE_MARKER}") == 1
    assert "backdrop-filter" in out


def test_replacing_leaves_the_page_otherwise_intact():
    page = "<html><body><h1>site</h1><p>copy</p></body></html>"
    first = badge.inject_into_html(page, badge.build_badge_html())
    assert first is not None

    # A second pass with a DIFFERENT badge must swap only the badge.
    swapped = badge.inject_into_html(first, "<a data-paw-badge='1'>v2</a>")

    assert swapped is not None
    assert "<h1>site</h1><p>copy</p>" in swapped
    assert swapped.count("<h1>") == 1
    assert "backdrop-filter" not in swapped


def test_a_stray_open_sentinel_does_not_swallow_the_page():
    """The strip patterns' worst case, and it was live: a page carrying ONE stray
    ``<!--paw-badge-->`` matched from THAT open forward to our badge's close and
    deleted everything between. A 3,127-byte page came out at 26 bytes.

    The match does not have to start at our markup — that is the assumption
    "only our markup has our marker" quietly makes and does not earn."""
    page = (
        "<html><body>"
        + badge.BADGE_OPEN
        + "<h1>customer content</h1>"
        + "x" * 200
        + badge.build_badge_html()
        + "</body></html>"
    )

    out = badge.strip_badge(page)

    assert "customer content" in out
    assert "x" * 200 in out
    assert badge.BADGE_MARKER not in out  # our real badge still went


def test_a_fake_anchor_does_not_swallow_the_page():
    """Same shape on the legacy anchor: an element wearing our marker with no
    nearby ``</a>`` used to match forward to some distant one."""
    page = (
        '<body><a data-paw-badge="1">x</a>'
        "<h1>customer content</h1>"
        '<a href="/y">their link</a>' + badge.build_badge_html() + "</body>"
    )

    out = badge.strip_badge(page)

    assert "customer content" in out
    assert "their link" in out


def test_a_customer_style_block_survives():
    page = "<body>" + badge.build_badge_html() + "<style>body{color:red}</style><p>copy</p></body>"

    out = badge.strip_badge(page)

    assert "body{color:red}" in out
    assert "<p>copy</p>" in out
    assert badge.BADGE_MARKER not in out


def test_the_strip_span_is_bounded():
    """The backstop. Even a correctly-delimited region cannot remove an unbounded
    amount of a page — a runaway drops a bounded region, never the document.

    The size here is a FIXED 200KB, deliberately not ``_MAX_BADGE_SPAN + n``: a
    test that scales with the constant it guards moves with the mutation and
    reports "bounded" for any bound at all, which is exactly how the first
    version of this passed while the bound was raised to ten million."""
    huge = badge.BADGE_OPEN + ("y" * 200_000) + badge.BADGE_CLOSE
    page = f"<body>{huge}<p>after</p></body>"

    out = badge.strip_badge(page)

    assert "y" * 100 in out, "a region larger than the bound must be left alone"
    assert "<p>after</p>" in out


def test_an_element_wearing_our_attribute_with_another_value_survives():
    """The legacy anchor requires ``="1"`` — the value this module has always
    emitted — so it is a positive identification of OUR markup rather than
    "anything carrying our attribute name"."""
    page = '<body><a data-paw-badge="mine" href="/x">customer link</a><p>copy</p></body>'

    out = badge.strip_badge(page)

    assert "customer link" in out
    assert "<p>copy</p>" in out


def test_our_own_badge_is_still_fully_stripped():
    """The hardening must not cost the thing the patterns exist for."""
    page = "<body><p>hi</p>" + badge.build_badge_html() + "</body>"

    assert badge.strip_badge(page) == "<body><p>hi</p></body>"


def test_a_stale_badge_is_replaced_across_a_whole_tree(tmp_path):
    """The republish path, not just one page."""
    old = '<a data-paw-badge="1" style="background:#111;">Built with PocketPaw</a>'
    for name in ("index.html", "about.html"):
        (tmp_path / name).write_text(f"<body>x{old}</body>", encoding="utf-8")

    changed = badge.inject_into_tree(tmp_path)

    assert len(changed) == 2
    for name in ("index.html", "about.html"):
        page = (tmp_path / name).read_text(encoding="utf-8")
        assert "background:#111" not in page
        assert page.count(f"<a {badge.BADGE_MARKER}") == 1


def test_every_page_in_the_tree_gets_a_badge(tmp_path):
    (tmp_path / "index.html").write_text("<body>home</body>", encoding="utf-8")
    (tmp_path / "about.html").write_text("<body>about</body>", encoding="utf-8")
    nested = tmp_path / "blog"
    nested.mkdir()
    (nested / "post.html").write_text("<body>post</body>", encoding="utf-8")
    (tmp_path / "styles.css").write_text("body{color:red}", encoding="utf-8")

    changed = badge.inject_into_tree(tmp_path)

    assert len(changed) == 3
    for name in ("index.html", "about.html", "blog/post.html"):
        assert badge.BADGE_MARKER in (tmp_path / name).read_text(encoding="utf-8")
    assert badge.BADGE_MARKER not in (tmp_path / "styles.css").read_text(encoding="utf-8")


def test_a_second_publish_rewrites_nothing_but_still_succeeds(tmp_path):
    (tmp_path / "index.html").write_text("<body>home</body>", encoding="utf-8")
    badge.inject_into_tree(tmp_path)

    assert badge.inject_into_tree(tmp_path) == []


# --------------------------------------------------------------------------- #
# Layer 2 — the lock (server-rendered, not CSS-hideable)
# --------------------------------------------------------------------------- #


def test_the_badge_is_markup_not_a_script():
    """Server-rendered is the spec's word. A JS-blocked visitor still sees it, and
    there is no loader that can 404 the enforcement away."""
    out = badge.build_badge_html()

    assert "<script" not in out.lower()
    assert "<a " in out


def test_nothing_in_the_badge_is_fetched():
    """A strict CSP or a blocked host must not leave a hole where the brand goes,
    so the mark is an inline SVG and there is no src/href to an asset."""
    out = badge.build_badge_html()

    assert "<svg" in out
    assert "<img" not in out.lower()
    assert 'src="' not in out
    assert "@import" not in out
    # The only URL in the snippet is the badge's own link target.
    assert out.count("http") == 1


@pytest.mark.parametrize(
    "prop",
    [
        "display",
        "visibility",
        "opacity",
        "position",
        "z-index",
        "width",
        "height",
        "transform",
        "filter",
        "clip-path",
        "pointer-events",
    ],
)
def test_every_hiding_vector_is_locked_important(prop):
    """The realistic attack is not editing our artifact — customers never touch it.
    It is a rule in the customer's OWN stylesheet, which we build from. A
    style-attribute !important is the strongest author-origin declaration, so it
    outranks even #id .class {display:none !important}.

    Asserted against the ANCHOR, not the whole snippet: the look block carries
    unlocked declarations by design, and scanning the snippet finds whichever copy
    comes first — which passes while the lock is gone."""
    anchor = badge.build_badge_anchor()

    assert f"{prop}:" in anchor
    start = anchor.index(f"{prop}:")
    assert "!important" in anchor[start : start + 40]


def test_the_lock_lives_on_the_element_not_the_stylesheet():
    """The <style> block is beatable by a later author rule; the style attribute is
    not. If a locked property ever migrates into the block, enforcement silently
    becomes a suggestion.

    The GUARD rule is the one sanctioned exception — a pseudo-element has no
    element to carry a style attribute, so it can only be defended from the
    stylesheet."""
    assert "!important" not in badge._LOOK_CSS
    assert "!important" in badge._GUARD_CSS


# --------------------------------------------------------------------------- #
# Layer 2b — the CHILD lock (the bypass this module shipped with)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "prop",
    ["display", "visibility", "opacity", "font-size", "color", "position", "transform"],
)
def test_the_text_is_locked_too(prop):
    """Two ordinary lines used to defeat the whole feature:

        a[data-paw-badge] span { display:none }

    The anchor stayed fixed, opaque and at max z-index — an empty pill carrying
    nothing. A child with no inline style is styleable by ANY author rule, without
    even needing !important, so locking only the container locked nothing."""
    span = badge.build_badge_anchor().split("<span")[1]

    assert f"{prop}:" in span
    start = span.index(f"{prop}:")
    assert "!important" in span[start : start + 40]


@pytest.mark.parametrize(
    "prop",
    [
        "display",
        "visibility",
        "opacity",
        "width",
        "height",
        "max-width",
        # The mark is FILLED, so its paint IS the mark rather than styling
        # applied to it. The fills live on the paths — see the tests below.
        "stroke",
        "fill-rule",
    ],
)
def test_the_mark_is_locked_too(prop):
    """``max-width`` earns its place: a locked ``width`` is still beaten by
    ``max-width:0``, so locking one without the other locks nothing."""
    svg = badge.build_badge_anchor().split("<svg")[1].split(">")[0]

    assert f"{prop}:" in svg
    start = svg.index(f"{prop}:")
    assert "!important" in svg[start : start + 40]


def test_no_element_in_the_badge_is_left_unlocked():
    """The general form of the bug, so a future child element cannot repeat it.
    Covers both paw paths and every gradient stop: an unlocked stop is
    ``a[data-paw-badge] stop{stop-color:transparent}`` away from an empty mark."""
    anchor = badge.build_badge_anchor()

    tags = list(re.finditer(r"<(a|svg|path|span|stop)\b([^>]*)>", anchor))
    kinds = [t.group(1) for t in tags]
    assert kinds.count("path") == 2 and kinds.count("stop") == 13
    for tag in tags:
        assert "style=" in tag.group(2), f"<{tag.group(1)}> ships with no inline lock"
        assert "!important" in tag.group(2)


def test_a_pseudo_element_overlay_is_neutralised():
    """The one vector with no element to lock — ::after painted over the badge.

    Asserted against the EMITTED snippet, not against ``_GUARD_CSS``: a constant
    can be perfectly correct and simply not reach the page, which is exactly what
    the "guard is dropped" mutation does."""
    out = badge.build_badge_html()

    assert "::before" in out
    assert "::after" in out
    assert "content:none!important" in out


def test_the_hover_moves_colour_not_position():
    """``transform`` is locked, so a hover LIFT cannot work — a locked transform
    can't be re-enabled for one state. The lock is worth more than the animation;
    this pins the trade rather than leaving a dead rule that looks like a bug."""
    out = badge.build_badge_html()
    hover = out.split(":hover{")[1].split("}")[0]

    assert "transform" not in hover
    assert "background" in hover


def test_motion_is_optional():
    assert "prefers-reduced-motion" in badge.build_badge_html()


def test_the_badge_links_out_and_names_itself():
    out = badge.build_badge_html()

    assert badge.BADGE_HREF in out
    assert badge.BADGE_TEXT == "Made with Paw Sites"
    assert badge.BADGE_TEXT in out
    assert 'rel="noopener noreferrer nofollow"' in out
    assert "aria-label=" in out
    # The mark is decorative — the accessible name comes from the label + text,
    # so a screen reader announces the badge once, not once per shape in the paw.
    assert 'aria-hidden="true"' in out


# --------------------------------------------------------------------------- #
# Layer 3 — failure-closed (the inversion from the concierge bar)
# --------------------------------------------------------------------------- #


def test_a_missing_build_tree_is_survivable(tmp_path):
    """The deliberate exception to fail-closed, and the reasoning is load-bearing:
    this root is the SAME path the deploy resolves its upload source from, so no
    tree means nothing ships from it either. Raising here would protect no site
    and would turn every stubbed-build publish test into a failure."""
    assert badge.inject_into_tree(tmp_path / "nope") == []


def test_a_tree_with_no_html_is_survivable(tmp_path):
    """Same argument: no HTML at the root the deploy uploads from means no page
    goes live, badged or otherwise."""
    (tmp_path / "styles.css").write_text("body{}", encoding="utf-8")

    assert badge.inject_into_tree(tmp_path) == []


def test_the_badge_is_pure_ascii():
    """The invariant the latin-1 fallback rests on. If the badge ever gains a
    non-ASCII character — a curly quote in the wording, an en dash in the CSS —
    writing it back into a latin-1 page corrupts that page. This test is what
    stops that, so it is not cosmetic."""
    badge.build_badge_html().encode("ascii")  # raises if anything is non-ASCII


def test_a_non_utf8_page_is_badged_byte_preserving(tmp_path):
    """This used to RAISE, which made an imported windows-1252 site permanently
    unpublishable with no operator override — worse than what it prevented.
    sites/import crawls real sites, so non-UTF-8 pages are ordinary, not hostile."""
    original = "<html><body><p>caf\xe9 r\xe9sum\xe9</p></body></html>".encode("latin-1")
    (tmp_path / "index.html").write_bytes(original)

    changed = badge.inject_into_tree(tmp_path)

    assert len(changed) == 1
    out = (tmp_path / "index.html").read_bytes()
    # the badge landed...
    assert badge.BADGE_MARKER.encode() in out
    # ...and every original byte survived it
    assert b"caf\xe9 r\xe9sum\xe9" in out
    assert out.decode("latin-1").startswith("<html><body><p>")


def test_an_unreadable_page_still_raises(tmp_path, monkeypatch):
    """Undecodable is survivable; UNREADABLE is not. A page we cannot open at all
    would ship unbadged, which is the thing this module exists to prevent."""
    (tmp_path / "index.html").write_text("<body>x</body>", encoding="utf-8")

    def _boom(self, *a, **kw):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "read_bytes", _boom)

    with pytest.raises(badge.BadgeInjectionError):
        badge.inject_into_tree(tmp_path)


def test_an_unwritable_page_raises_rather_than_being_skipped(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<body>home</body>", encoding="utf-8")

    def _boom(self, *a, **kw):
        raise OSError("read-only file system")

    monkeypatch.setattr(Path, "write_bytes", _boom)

    with pytest.raises(badge.BadgeInjectionError):
        badge.inject_into_tree(tmp_path)


def test_one_bad_page_stops_the_whole_publish(tmp_path, monkeypatch):
    """Not "the good pages ship badged and the bad one slips through" — the publish
    aborts, so the site does not go live half-enforced."""
    (tmp_path / "a.html").write_text("<body>a</body>", encoding="utf-8")
    (tmp_path / "b.html").write_text("<body>b</body>", encoding="utf-8")

    real = Path.write_bytes

    def _boom_on_b(self, data, *a, **kw):
        if self.name == "b.html":
            raise OSError("read-only file system")
        return real(self, data, *a, **kw)

    monkeypatch.setattr(Path, "write_bytes", _boom_on_b)

    with pytest.raises(badge.BadgeInjectionError):
        badge.inject_into_tree(tmp_path)


# --------------------------------------------------------------------------- #
# Layer 4 — the gate (which tiers must carry it)
# --------------------------------------------------------------------------- #


def test_the_base_tier_is_badged():
    """This is what free means, and it is the only thing the paid tier sells."""
    tier = site_plan_catalog.get_site_plan(site_plan_catalog.BASE_SITE_PLAN_KEY)

    assert tier is not None
    assert tier.badge_removal is False
    assert badge.badge_required(badge_removal=tier.badge_removal) is True


@pytest.mark.parametrize("key", ["pro", "business"])
def test_the_paid_tiers_may_drop_the_badge(key):
    tier = site_plan_catalog.get_site_plan(key)

    assert tier is not None
    assert tier.badge_removal is True
    assert badge.badge_required(badge_removal=tier.badge_removal) is False


def test_an_unknown_tier_is_badged():
    """``get_site_plan`` deliberately does not substitute a floor, so the caller's
    fail-closed default is what a typo lands on. A misspelled tier must not buy a
    free badge removal."""
    assert site_plan_catalog.get_site_plan("stduio") is None
    assert badge.badge_required(badge_removal=False) is True


def test_a_site_with_no_tier_at_all_is_badged():
    """A FIRST publish reaches the stamper before its Site doc exists, so "no tier"
    is the single most common case on the path — and it must mean free."""
    assert site_plan_catalog.get_site_plan(None) is None
    assert badge.badge_required(badge_removal=False) is True


# --------------------------------------------------------------------------- #
# Layer 5 — the publish path (gate + injection wired together)
# --------------------------------------------------------------------------- #


def _site_doc_returning(monkeypatch, doc):
    """Point ``_stamp_free_badge``'s tier lookup at ``doc`` without a database."""

    async def _find_one(*_a, **_kw):
        return doc

    monkeypatch.setattr(sites_service._SiteDoc, "find_one", _find_one)


class _Doc:
    """A Site row's billing fields. ``subscription_status`` is required here on
    purpose: a fixture carrying only ``plan_tier`` models a site that never paid,
    and pretending that is a paid site is how the cancelled-site hole hides."""

    _UNSET = object()

    def __init__(
        self,
        plan_tier,
        subscription_status="active",
        concierge_enabled=True,
        badge_hidden=_UNSET,
        partner_client_id=None,
    ):
        self.plan_tier = plan_tier
        self.partner_client_id = partner_client_id
        self.subscription_status = subscription_status
        self.concierge_enabled = concierge_enabled
        # Absent unless passed, so the default fixture is a LEGACY row: a Site
        # document written before ``badge_hidden`` existed.
        if badge_hidden is not _Doc._UNSET:
            self.badge_hidden = badge_hidden


@pytest.mark.asyncio
async def test_a_first_publish_badges_before_it_deploys(tmp_path, monkeypatch):
    """The case the whole feature turns on: a brand-new site reaches the stamper
    BEFORE its Site doc is inserted, so the tier lookup finds nothing. That must
    resolve to free-and-badged, not to skip."""
    _site_doc_returning(monkeypatch, None)
    (tmp_path / "index.html").write_text("<body>home</body>", encoding="utf-8")

    await sites_service._stamp_free_badge(
        workspace_id="w1",
        site_id="6512c1f0e4b0a1b2c3d4e5f6",
        project_dir=str(tmp_path),
        engine="html",
    )

    assert badge.BADGE_MARKER in (tmp_path / "index.html").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_a_basic_tier_site_is_badged(tmp_path, monkeypatch):
    _site_doc_returning(monkeypatch, _Doc("free"))
    (tmp_path / "index.html").write_text("<body>home</body>", encoding="utf-8")

    await sites_service._stamp_free_badge(
        workspace_id="w1",
        site_id="6512c1f0e4b0a1b2c3d4e5f6",
        project_dir=str(tmp_path),
        engine="html",
    )

    assert badge.BADGE_MARKER in (tmp_path / "index.html").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_a_paid_site_ships_clean(tmp_path, monkeypatch):
    """What the customer actually bought — a paid tier WITH a paying subscription."""
    _site_doc_returning(monkeypatch, _Doc("pro", subscription_status="active"))
    (tmp_path / "index.html").write_text("<body>home</body>", encoding="utf-8")

    await sites_service._stamp_free_badge(
        workspace_id="w1",
        site_id="6512c1f0e4b0a1b2c3d4e5f6",
        project_dir=str(tmp_path),
        engine="html",
    )

    assert badge.BADGE_MARKER not in (tmp_path / "index.html").read_text(encoding="utf-8")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["cancelled", "none", "pending"])
async def test_a_paid_tier_that_stopped_paying_gets_its_badge_back(tmp_path, monkeypatch, status):
    """Cancellation sets subscription_status and LEAVES plan_tier on "pro" —
    nothing resets it — so gating the stamp on the tier alone meant a cancelled
    site never saw a badge again. "none" is the same hole and is the LIVE state
    today, because no Dodo product is configured and a paid publish records its
    tier without taking money."""
    _site_doc_returning(monkeypatch, _Doc("pro", subscription_status=status))
    (tmp_path / "index.html").write_text("<body>home</body>", encoding="utf-8")

    await sites_service._stamp_free_badge(
        workspace_id="w1",
        site_id="6512c1f0e4b0a1b2c3d4e5f6",
        project_dir=str(tmp_path),
        engine="html",
    )

    assert badge.BADGE_MARKER in (tmp_path / "index.html").read_text(encoding="utf-8")


async def _stamp(tmp_path, monkeypatch, doc) -> str:
    """Run the stamper over a one-page tree for ``doc`` and return the page."""
    _site_doc_returning(monkeypatch, doc)
    (tmp_path / "index.html").write_text("<body>home</body>", encoding="utf-8")
    await sites_service._stamp_free_badge(
        workspace_id="w1",
        site_id="6512c1f0e4b0a1b2c3d4e5f6",
        project_dir=str(tmp_path),
        engine="html",
    )
    return (tmp_path / "index.html").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_an_entitled_site_that_shows_the_badge_is_stamped(tmp_path, monkeypatch):
    """VS-3: entitlement only PERMITS removal. An owner who chose to show the badge
    gets it. Dropping ``badge_hidden`` from the stamper's rule fails this test."""
    page = await _stamp(tmp_path, monkeypatch, _Doc("pro", badge_hidden=False))
    assert badge.BADGE_MARKER in page


@pytest.mark.asyncio
async def test_an_entitled_site_that_hides_the_badge_ships_clean(tmp_path, monkeypatch):
    page = await _stamp(tmp_path, monkeypatch, _Doc("pro", badge_hidden=True))
    assert badge.BADGE_MARKER not in page


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tier", "status"), [("free", "active"), ("pro", "cancelled"), ("pro", "none")]
)
async def test_hidden_on_a_site_not_entitled_is_still_stamped(tmp_path, monkeypatch, tier, status):
    """The flag can only ADD the badge. A free or lapsed site holding
    ``badge_hidden=True`` (a stale row, a self-host write, a lapsed plan) is badged."""
    page = await _stamp(
        tmp_path, monkeypatch, _Doc(tier, subscription_status=status, badge_hidden=True)
    )
    assert badge.BADGE_MARKER in page


@pytest.mark.asyncio
async def test_a_legacy_entitled_doc_without_the_field_ships_clean(tmp_path, monkeypatch):
    """A row from before VS-3 has no ``badge_hidden``; it must behave as today."""
    doc = _Doc("pro")
    assert not hasattr(doc, "badge_hidden")
    page = await _stamp(tmp_path, monkeypatch, doc)
    assert badge.BADGE_MARKER not in page


@pytest.mark.asyncio
async def test_an_unbadgeable_page_aborts_the_publish(tmp_path, monkeypatch):
    """The enforcement, end to end: the stamper does NOT swallow, so publish_pocket
    raises and the site never reaches the deploy."""
    _site_doc_returning(monkeypatch, None)
    (tmp_path / "index.html").write_text("<body>home</body>", encoding="utf-8")

    def _unwritable(self, *a, **kw):
        raise OSError("read-only file system")

    monkeypatch.setattr(Path, "write_bytes", _unwritable)

    with pytest.raises(badge.BadgeInjectionError):
        await sites_service._stamp_free_badge(
            workspace_id="w1",
            site_id="6512c1f0e4b0a1b2c3d4e5f6",
            project_dir=str(tmp_path),
            engine="html",
        )


def _tag(name: str) -> str:
    """The attributes of the first ``<name ...>`` tag in the anchor."""
    return _tags(name)[0]


def _tags(name: str) -> list[str]:
    """The attributes of every ``<name ...>`` tag in the anchor."""
    return re.findall(rf"<{name}\b([^>]*)>", badge.build_badge_anchor())


_PAW_LOCK = (
    "display:inline!important",
    "visibility:visible!important",
    "opacity:1!important",
    "transform:none!important",
    "fill-opacity:1!important",
    "fill-rule:evenodd!important",
    "stroke:none!important",
)


def test_the_marks_fill_and_stroke_are_locked_inline():
    """The paint is the mark, so it is locked inline on BOTH paw paths: an
    inherited value loses to any author rule aimed at the path itself
    (``a[data-paw-badge] path{fill:transparent}``). Each url() fill carries a
    fallback, so a gradient ref that fails to resolve still paints the rainbow
    layer solid instead of leaving nothing."""
    rainbow, gloss = _tags("path")

    assert "fill:url(#paw-badge-rainbow) #ff5f6d!important" in rainbow
    assert "fill:url(#paw-badge-gloss) transparent!important" in gloss
    for tag in (rainbow, gloss):
        assert "stroke:none!important" in tag
        assert "fill-rule:evenodd!important" in tag
        assert "fill-opacity:1!important" in tag
    assert "stroke:none!important" in _tag("svg")


def test_the_shine_does_not_loosen_the_paw_lock():
    """The shine is decoration and deliberately unlocked (it needs transform to
    move). That must not leak onto the paw: both paw paths still carry the full
    child lock, transform included."""
    paths = _tags("path")

    assert len(paths) == 2
    for tag in paths:
        for decl in _PAW_LOCK:
            assert decl in tag, f"a paw path lost {decl}"
    shine = _tag("rect")
    assert "data-paw-shine" in shine
    assert "style=" not in shine


def test_every_gradient_stop_is_locked():
    """Stop colours are the rainbow. As attributes, one author rule erases them."""
    stops = _tags("stop")

    assert len(stops) == 13
    for tag in stops:
        assert re.search(r"stop-color:#[0-9a-f]+!important", tag), tag
        assert re.search(r"stop-opacity:[.0-9]+!important", tag), tag
        assert "stop-color=" not in tag


def test_the_rainbow_and_gloss_are_the_approved_gradients():
    svg = badge.build_badge_anchor().split("<svg")[1].split("</svg>")[0]
    rainbow = svg.split('id="paw-badge-rainbow" x1="0" y1="0" x2="1" y2="1">')[1]
    rainbow = rainbow.split("</linearGradient>")[0]
    gloss = svg.split('id="paw-badge-gloss" x1="0" y1="0" x2="0" y2="1">')[1]
    gloss = gloss.split("</linearGradient>")[0]

    assert re.findall(r'offset="([^"]+)" style="stop-color:(#\w+)', rainbow) == [
        ("0", "#ff5f6d"),
        (".25", "#ffc371"),
        (".5", "#3ee68f"),
        (".75", "#2fb8ff"),
        ("1", "#a46bff"),
    ]
    assert re.findall(
        r'offset="([^"]+)" style="stop-color:#fff!important;stop-opacity:([.0-9]+)', gloss
    ) == [
        ("0", ".65"),
        (".45", ".08"),
        (".46", "0"),
    ]


def test_the_shine_sweeps_and_honours_reduced_motion():
    """The sweep lives in the look CSS (not SMIL) so reduced motion can stop it,
    and the band's rest position is off the mark, so stopping it leaves no
    static streak."""
    look = badge._LOOK_CSS
    reduced = look.split("@media(prefers-reduced-motion:reduce){")[1]

    assert "@keyframes paw-badge-shine{0%{transform:translateX(-100%)}" in look
    assert "animation:paw-badge-shine 6s ease-in-out infinite" in look
    assert "transform-box:fill-box" in look
    assert "a[data-paw-badge]:hover [data-paw-shine]{" in look
    assert "[data-paw-shine]" in reduced and "animation:none" in reduced
    # Rest = off-mark: the band sits at the rect's middle, x=104+312, right of the
    # 208-wide paw.
    assert 'x="104" y="-60" width="624"' in _tag("rect")
    assert "<animate" not in badge.build_badge_html()


def test_the_colour_is_not_a_presentation_attribute():
    """Any author rule beats a presentation attribute on specificity alone, so a
    paw colour carried as ``fill=``/``stroke=``/``stop-color=`` is one line from
    gone. Only the decorative shine rect may carry one."""
    for name in ("svg", "path", "stop"):
        for tag in _tags(name):
            for attr in (" fill=", " stroke=", " stop-color="):
                assert attr not in tag, f"<{name}> carries {attr.strip()} as an attribute"
    for tag in _tags("path"):
        assert 'fill-rule="evenodd" clip-rule="evenodd"' in tag


def test_the_mark_is_the_paw_os_brand_mark():
    """The mark is the Paw OS brand mark (paw with a house-door cutout), copied
    verbatim from paw-enterprise ``PawMark.svelte``: one evenodd path on a
    208x227 grid, drawn twice (rainbow, then gloss) and reused as the shine's clip.
    Pinned so a redraw from memory, or a Lucide glyph, cannot come back unnoticed."""
    svg = badge.build_badge_anchor().split("<svg")[1].split("</svg>")[0]

    assert 'viewBox="0 0 208 227"' in svg
    assert "<circle" not in svg, "the old Lucide glyph's toes are back"
    ds = re.findall(r' d="([^"]*)"', svg)
    assert len(ds) == 2 and ds[0] == ds[1], "the two layers must be the same path"
    d = ds[0]
    assert d.startswith("M100.231 0.303503C106.365 -0.932781 116.772 1.78523")
    assert d.endswith("M84 185H125V226H84Z"), "the door cutout is missing"
    assert len(d) == 1997, "the path was edited, not copied"
    assert '<clipPath id="paw-badge-clip"><use href="#paw-badge-paw"/></clipPath>' in svg
    assert 'id="paw-badge-paw"' in _tag("path")


def test_the_mark_keeps_its_aspect_inside_the_17px_box():
    """208:227 in a 17px-tall box is 15.6px wide. Width, height and both minimums
    are locked together, so ``max-width:0`` still cannot collapse it."""
    tag = _tag("svg")

    for decl in ("width:15.6px", "min-width:15.6px", "height:17px", "min-height:17px"):
        assert f"{decl}!important" in tag
    assert "max-width:none!important" in tag


def test_a_lucide_era_sentinelled_badge_is_replaced_on_republish():
    """Live sites carry the previous badge: sentinel-wrapped, a stroked Lucide
    paw on the 24x24 grid, "Built with PocketPaw". A republish must swap it for
    the current one, not stack a second badge next to it."""
    old = (
        f"{badge.BADGE_OPEN}<style>a[data-paw-badge]{{gap:7px;}}</style>"
        '<a data-paw-badge="1" href="https://os.pocketpaw.xyz/sites" '
        'style="position:fixed!important;"><svg width="17" height="17" '
        'viewBox="0 0 24 24" style="stroke:#0A84FF!important;fill:none!important;">'
        '<circle cx="11" cy="4" r="2"/></svg>'
        '<span style="display:inline!important;">Built with PocketPaw</span></a>'
        f"{badge.BADGE_CLOSE}"
    )
    page = f"<html><body><p>hi</p>{old}</body></html>"

    out = badge.inject_into_html(page, badge.build_badge_html())

    assert out is not None
    assert out.count(f"<a {badge.BADGE_MARKER}") == 1
    assert "0 0 24 24" not in out
    assert "Built with PocketPaw" not in out
    assert badge.BADGE_TEXT in out
    assert "<p>hi</p>" in out


# --------------------------------------------------------------------------- #
# Layer 6 — the partner co-brand mark (PH-5)
# --------------------------------------------------------------------------- #

_COBRAND = "Made by Sharma Prints &#183; Paw Sites by PocketPaw"


def test_the_default_call_is_still_the_free_badge():
    """Parameterising the builders must not move a byte of the default badge."""
    assert badge.build_badge_html() == badge.build_badge_html(
        text=badge.BADGE_TEXT, href=badge.BADGE_HREF
    )
    assert f'aria-label="{badge.BADGE_TEXT}"' in badge.build_badge_anchor()
    assert f'href="{badge.BADGE_HREF}"' in badge.build_badge_anchor()


def test_a_hostile_cobrand_name_is_escaped_and_ascii():
    out = badge.build_badge_html(
        text="Made by <script>alert(1)</script> · शर्मा", href=badge.PARTNERS_HREF
    )
    out.encode("ascii")  # the latin-1 fallback rests on this
    assert "<script>" not in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out
    assert "&#183;" in out


def _partner_profile(monkeypatch, footer_name):
    from types import SimpleNamespace

    from pocketpaw_ee.cloud.partners import service as partners_service

    async def _profile(_workspace_id):
        return SimpleNamespace(status="active", footer_name=footer_name)

    monkeypatch.setattr(partners_service, "partner_profile_for_workspace", _profile)


def _sold(**kw):
    return _Doc("site_year", partner_client_id="client-1", **kw)


@pytest.mark.asyncio
async def test_a_partner_sold_site_carries_the_cobrand_mark(tmp_path, monkeypatch):
    _partner_profile(monkeypatch, "Sharma Prints")
    page = await _stamp(tmp_path, monkeypatch, _sold())

    assert _COBRAND in page
    assert f'href="{badge.PARTNERS_HREF}"' in page
    assert badge.BADGE_TEXT not in page
    assert page.count(badge.BADGE_OPEN) == 1


@pytest.mark.asyncio
async def test_the_cobrand_mark_ignores_the_hidden_switch(tmp_path, monkeypatch):
    """Partner rungs grant badge removal; the co-brand is checked first, so a sold
    site holding ``badge_hidden=True`` still carries its shop's credit."""
    _partner_profile(monkeypatch, "Sharma Prints")
    page = await _stamp(tmp_path, monkeypatch, _sold(badge_hidden=True))
    assert _COBRAND in page


@pytest.mark.asyncio
async def test_a_hostile_footer_name_ships_escaped(tmp_path, monkeypatch):
    _partner_profile(monkeypatch, "<script>alert(1)</script>")
    page = await _stamp(tmp_path, monkeypatch, _sold())

    assert "<script>" not in page
    assert "Made by &lt;script&gt;alert(1)&lt;/script&gt; &#183; Paw Sites" in page


@pytest.mark.asyncio
async def test_a_paid_non_partner_site_still_ships_clean(tmp_path, monkeypatch):
    _partner_profile(monkeypatch, "Sharma Prints")
    page = await _stamp(tmp_path, monkeypatch, _Doc("site", badge_hidden=True))
    assert badge.BADGE_MARKER not in page


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "doc",
    [
        _Doc("site", partner_client_id="client-1", badge_hidden=False),  # not a partner rung
        _Doc("site_year", badge_hidden=False),  # partner rung, never sold
    ],
)
async def test_only_a_sold_partner_rung_gets_the_cobrand(tmp_path, monkeypatch, doc):
    _partner_profile(monkeypatch, "Sharma Prints")
    page = await _stamp(tmp_path, monkeypatch, doc)
    assert badge.BADGE_TEXT in page and "Made by" not in page


@pytest.mark.asyncio
@pytest.mark.parametrize("blank", ["", "   ", " \t\n "])
async def test_a_blank_footer_name_falls_back_to_the_ordinary_rule(tmp_path, monkeypatch, blank):
    """Whitespace-only is blank: no "Made by  ·" pill, the ordinary rule applies
    (a paid, hidden partner rung ships clean)."""
    _partner_profile(monkeypatch, blank)
    assert badge.BADGE_MARKER not in await _stamp(tmp_path, monkeypatch, _sold())


@pytest.mark.asyncio
async def test_a_long_footer_name_is_shortened_on_screen_but_whole_for_screen_readers(
    tmp_path, monkeypatch
):
    """The pill is fixed and nowrap, so a long name would run off a phone."""
    name = "Mahalakshmi Printers & Graphics"
    _partner_profile(monkeypatch, name)
    page = await _stamp(tmp_path, monkeypatch, _sold())

    label = re.search(r'aria-label="([^"]*)"', page).group(1)
    shown = re.search(r"<span [^>]*>([^<]*)</span>", page).group(1)
    assert label == "Made by Mahalakshmi Printers &amp; Graphics &#183; Paw Sites by PocketPaw"
    assert shown == "Made by Mahalakshmi&#8230; &#183; Paw Sites by PocketPaw"


@pytest.mark.asyncio
async def test_a_partner_site_moved_to_a_monthly_rung_and_hidden_ships_clean(tmp_path, monkeypatch):
    """Still holding a client id, but off the partner rungs: the ordinary paid rule
    applies, so an owner who hid the badge gets nothing — no co-brand, no badge."""
    _partner_profile(monkeypatch, "Sharma Prints")
    page = await _stamp(
        tmp_path, monkeypatch, _Doc("site", partner_client_id="client-1", badge_hidden=True)
    )
    assert badge.BADGE_MARKER not in page


async def _restamp(tmp_path, monkeypatch, doc) -> str:
    """Stamp the EXISTING page again (a republish onto the stable working dir)."""
    _site_doc_returning(monkeypatch, doc)
    await sites_service._stamp_free_badge(
        workspace_id="w1",
        site_id="6512c1f0e4b0a1b2c3d4e5f6",
        project_dir=str(tmp_path),
        engine="html",
    )
    return (tmp_path / "index.html").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_a_lapsed_partner_site_gets_the_free_badge_back(tmp_path, monkeypatch):
    _partner_profile(monkeypatch, "Sharma Prints")
    assert _COBRAND in await _stamp(tmp_path, monkeypatch, _sold())

    page = await _restamp(tmp_path, monkeypatch, _sold(subscription_status="cancelled"))

    assert badge.BADGE_TEXT in page
    assert "Made by" not in page
    assert page.count(badge.BADGE_OPEN) == 1


@pytest.mark.asyncio
async def test_selling_a_free_site_swaps_its_badge_for_the_cobrand(tmp_path, monkeypatch):
    _partner_profile(monkeypatch, "Sharma Prints")
    assert badge.BADGE_TEXT in await _stamp(tmp_path, monkeypatch, _Doc("free"))

    page = await _restamp(tmp_path, monkeypatch, _sold())

    assert _COBRAND in page
    assert badge.BADGE_TEXT not in page
    assert page.count(badge.BADGE_OPEN) == 1
