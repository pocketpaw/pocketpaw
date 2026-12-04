# ee/pocketpaw_ee/sites/service.py — Sites control-plane orchestration and the
# sole owner of Site writes (EE cloud rule 2: only this module imports models.site).
#
# What lives here: publish / preview / editable lanes (``publish``,
# ``publish_pocket``, ``_deploy_site_doc``) and the three deploy targets they
# pick between (local, workers.dev via ``workers_deploy``, Workers-for-Platforms;
# a build carrying ``paw-build.json`` deploys through ``bundle_deploy`` and
# ``deploy_bundle``; a ``project`` pocket publishes its stored sandbox build that way,
# ``_deploy_project_site``, into WfP or, in workers mode, as an account-level Worker
# named and served like a wrangler site; its drafts / build logs are read here too); the
# dynamic-site provision seams the ``provision_site`` job calls; the build
# stamps applied between build and deploy (concierge bar, free badge or partner
# co-brand) and the AI-ready inputs (``_ai_ready_inputs``: training opt-in,
# per-site IndexNow key, canonical host); custom domains, slugs and renames; site
# plans, billing state and Paw Partners pay links; transfers, export, delete;
# owner settings (metadata, branding, AI visibility, client record).
#
# Invariants a reader must not break:
#   * One canonical Site row per (workspace, pocket_id), keyed on a derived
#     ``_id``; a republish upserts it and preserves domain/origin state.
#   * Every read is tenant-filtered on ``workspace``; cross-tenant lookups are
#     marked ``# global-read`` with a reason.
#   * Human-paced owner edits and background jobs write with targeted ``set()``,
#     never ``save()``, so a slow job cannot roll back a concurrent publish.
#   * The badge stamp fails CLOSED (an unbadgeable free site does not ship); the
#     concierge embed, AI-ready files, screenshots, favicon and KB sync fail open.
#   * Money flows compare-and-set their state transitions so a double submit or a
#     replayed webhook cannot charge, activate or pay a commission twice.
#
# History lives in ``git log -p``; design notes in docs/design/.
from __future__ import annotations

import asyncio
import hashlib
import html as html_lib
import json
import logging
import re
import secrets
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from dateutil.relativedelta import relativedelta
from pymongo.errors import DuplicateKeyError

from pocketpaw.money import MONEY_UNITS_ISO4217, convert_legacy_minor
from pocketpaw.sites_capture.contact_form import CONTACT_FORM_TYPE, default_event_mapping
from pocketpaw_ee.cloud._core.errors import (
    BadgeRemovalNotEntitled,
    BadRequest,
    CloudError,
    ConflictError,
    CustomDomainLimitError,
    CustomDomainNotEntitled,
    Forbidden,
    Internal,
    NotFound,
    ProjectDownloadNotEntitled,
    RateLimited,
    ValidationError,
    with_cause,
)
from pocketpaw_ee.cloud.leads.domain import lead_site_id
from pocketpaw_ee.cloud.models.lead import Lead as _LeadDoc
from pocketpaw_ee.cloud.models.site import Site as _SiteDoc
from pocketpaw_ee.cloud.models.site import SiteDomain as _SiteDomainDoc
from pocketpaw_ee.cloud.models.site import SiteInvoice as _SiteInvoiceDoc
from pocketpaw_ee.cloud.models.site_export import SiteExport as _SiteExportDoc
from pocketpaw_ee.cloud.models.site_rate_counter import SiteRateCounter as _SiteRateCounterDoc
from pocketpaw_ee.sites import bundle_deploy, preview_origin, project_zip
from pocketpaw_ee.sites.build_state import claim_precondition, stale_after
from pocketpaw_ee.sites.dependency_manifest import (
    DEPENDENCY_MANIFEST_PATH,
    parse_manifest,
    render_manifest,
    requires_sandbox,
)
from pocketpaw_ee.sites.domain import HostnameStatus
from pocketpaw_ee.sites.dto import (
    ANALYTICS_STATUS_NEVER_COUNTED,
    ANALYTICS_STATUS_NOT_ENTITLED,
    ANALYTICS_STATUS_OK,
    AuditFinding,
    AuditResponse,
    DevPreviewResponse,
    DomainStatusResponse,
    SiteAiVisibilityUpdate,
    SiteAnalyticsBreakdown,
    SiteAnalyticsResponse,
    SiteAnalyticsSeries,
    SiteAnalyticsSeriesPoint,
    SiteAnalyticsVisits,
    SiteBrandingUpdate,
    SiteClientResponse,
    SiteClientUpdate,
    SiteDataRowsResponse,
    SiteDataTableInfo,
    SiteDataTablesResponse,
    SiteDeleteQueuedResponse,
    SiteDeleteStatusResponse,
    SiteEntitlementsResponse,
    SiteExportResponse,
    SiteInvoiceCreate,
    SiteInvoiceOut,
    SiteMetadataUpdate,
    SitePreviewRefreshResponse,
    SitePreviewResponse,
    SiteResponse,
    SiteStatusResponse,
    SlugAvailability,
    utc_iso,
)
from pocketpaw_ee.sites.engines import (
    content_key,
    has_write_back_lane,
    is_source_engine,
    normalize_engine,
    site_capabilities,
    site_has_database,
    spec_is_dynamic,
    write_back_lane,
)
from pocketpaw_ee.sites.export import (
    ExportUnavailable,
    collect_leads,
    dump_tables,
    export_filename,
    export_key,
    render_bundle,
    retention_days,
    store_export,
)
from pocketpaw_ee.sites.generator_client import (
    BuildResult,
    GeneratorClient,
    SmokeGateFailed,
    svelte_source_is_dynamic,
)
from pocketpaw_ee.sites.html_paths import (
    html_path_is_referenced,
    html_path_rejection,
    is_reserved_html_path,
    normalize_html_path,
)
from pocketpaw_ee.sites.react_paths import (
    is_reserved_react_path,
    react_path_is_referenced,
    react_path_rejection,
)
from pocketpaw_ee.sites.svelte_paths import (
    is_reserved_svelte_path,
    svelte_path_is_referenced,
    svelte_path_rejection,
)

logger = logging.getLogger(__name__)

# The control plane reads the Worker bundle adapter-cloudflare emits here.
_WORKER_BUNDLE_REL = ".svelte-kit/cloudflare/_worker.js"

# The prerendered static site adapter-cloudflare emits (index.html + the
# ``_app/...`` assets) — the SAME tree ``_default_bundle_reader`` reads
# ``_worker.js`` from and ``local_server.persist_site`` copies to serve. NE-5b reads
# the armed build's index.html + CSS from here.
_CLOUDFLARE_BUILD_REL = ".svelte-kit/cloudflare"

# BP-2: the source pocket is the versionable artifact behind a site. The Branch
# primitive (BP-1) keys every version on (scope_type, scope_id); for a site the
# scope is the pocket it is published from.
_VERSION_SCOPE_TYPE = "pocket"

# Sites is a plan-gated feature: it unlocks with the "sites" plan feature (every
# tier, free included; a free workspace pays for paid site tiers from its wallet,
# and a plan string outside PLAN_FEATURES is still denied). NOTE: this used to be the "fabric"
# flag, but that flag was overloaded (it also gated the enterprise-only Fabric
# ontology), so Sites + Leads were decoupled onto their own "sites" flag. The REST
# router (sites/router.py) gates every endpoint with require_plan_feature("sites"),
# but the chat agent creates + publishes sites IN-PROCESS via the sites_manager MCP
# tools, which never pass through that HTTP router. Without a service-level gate a
# workspace the HTTP gate denies could create and deploy a live site that GET
# /sites then 403'd — a created-but-invisible resource. require_sites_plan() closes that
# asymmetry at the service chokepoint so the in-process write paths are gated
# identically to HTTP.
_SITES_PLAN_FEATURE = "sites"

# charge-first (review fix A): cap the serialized size of the deploy inputs a
# PENDING paid site stores on ``Site.pending_deploy_inputs``. A pathological
# rippleSpec / svelte source map (e.g. a huge inlined data blob) could otherwise
# bloat the Site doc toward Mongo's 16MB per-document hard limit. We reject well
# under that ceiling (4MB) so the captured snapshot — plus every other field on the
# Site doc — always fits, and the failure surfaces as a clear 422 at publish time
# rather than an opaque BSON write error (or a doc that can never be updated again).
_MAX_PENDING_DEPLOY_INPUT_BYTES = 4_000_000

# The rail every paid site is bought on, mirrored from ``billing.service`` so
# this module does not import billing just to compare a string. Mirrored and not
# re-exported: billing owns the vocabulary, and
# ``tests/cloud/sites/test_credits_publish.py`` pins the two copies equal so a
# rename in one cannot drift from the other.
#
# It is the ONLY value anything writes now. ``Site.billing_rail`` still reads
# ``"addon"`` / ``"subscription"`` / ``""`` on rows sold before Dodo was removed
# from sites, and those legacy values are exactly what keeps the renewal sweep
# off a site the gateway may still be billing.
_CREDITS_RAIL = "credits"
# The rail a site rides when the WORKSPACE PLAN carries it — Paw Go carries 1,
# Pro 3, Pro Max 10 — rather than the credit wallet buying it. Mirrored from
# ``billing.service.PLAN_BILLING_RAIL`` for the same reason ``_CREDITS_RAIL`` is,
# and pinned equal by the same test.
#
# A site on this rail holds ``staff`` capabilities, has no ``renewal_date`` and
# no ``period_paid_usd``, and is invisible to the renewal sweep. Nothing was
# bought, so there is no period to honour and no month to price a change against
# — which is why its tier changes take their own branch below rather than the
# credits arithmetic.
_PLAN_RAIL = "plan"
# PH-13: the year was paid by the partner's CLIENT through a one-time pay link.
# Mirrored from ``billing.service.CLIENT_BILLING_RAIL``. Never swept for a debit;
# lapses to free at ``renewal_date`` unless a new paid link extends it.
_CLIENT_RAIL = "client"
# The per-site rung a plan-carried site is granted. The workspace ladder's promise
# is "N sites, no badge, with the concierge", which is precisely what ``staff``
# is — so the number lives in one place (the plan catalog) and the CAPABILITIES
# live in another (this rung), rather than being spelled out a second time here.
# Change the rung the plans include and this is the line to change.
_PLAN_CARRIED_TIER_KEY = "staff"
# The rung a FOREIGN concierge is sold on — a Paw Bar embedded on a site the
# customer hosts themselves (``mint_foreign_site``). It is the same rung a
# plan-carried site gets and for the same reason: ``staff`` is the rung that
# SELLS THE CONCIERGE, and a concierge is the entire product here. Named
# separately from ``_PLAN_CARRIED_TIER_KEY`` despite holding the same string,
# because the two answer different questions — "what does the workspace plan
# include" and "what does a foreign concierge cost" — and a future ladder that
# splits them must not have to guess which call sites meant which. The PRICE is
# never written here; it is read off the catalog at mint time.
_FOREIGN_CONCIERGE_TIER_KEY = "staff"


def _default_bundle_reader(project_dir: str) -> bytes:
    return Path(project_dir, _WORKER_BUNDLE_REL).read_bytes()


def _extract_body_inner(html: str) -> str:
    """Return the INNER HTML of the built page's ``<body>`` (NE-5b).

    The prerendered ``index.html`` wraps the data-uid-stamped leaves + the embedded
    ``<script id="paw-edit-manifest">`` in ``<body>…</body>``; the native editor
    injects only that inner markup into a shadow root, so the ``<html>``/``<head>``
    chrome is stripped. Falls back to the whole document if (defensively) no body tag
    is present — a prerendered SvelteKit page always has one."""
    m = re.search(r"<body[^>]*>(.*)</body>", html, re.DOTALL | re.IGNORECASE)
    return (m.group(1) if m else html).strip()


_CSS_CHARSET_RE = re.compile(r"""@charset\s+(?:"[^"]*"|'[^']*')\s*;""", re.IGNORECASE)
_CSS_IMPORT_RE = re.compile(r"""@import\b(?:[^;"']|"[^"]*"|'[^']*')*;""", re.IGNORECASE)


def _hoist_css_imports(css: str) -> str:
    """Move every ``@import ...;`` statement to the top of ``css`` (order kept, moved
    not duplicated), behind the first ``@charset`` if one is present. CSS ignores an
    @import that follows any other rule, so a joined stylesheet must lead with them."""
    charset = _CSS_CHARSET_RE.search(css)
    css = _CSS_CHARSET_RE.sub("", css)
    imports = [m.group(0) for m in _CSS_IMPORT_RE.finditer(css)]
    if not imports and not charset:
        return css
    body = _CSS_IMPORT_RE.sub("", css).strip()
    head = ([charset.group(0)] if charset else []) + imports
    return "\n".join([*head, body] if body else head)


def _extract_css(html: str, cloudflare_dir: Path) -> str:
    """Concatenate the built page's CSS into ONE string the native editor injects as
    a single ``<style>`` (NE-5b).

    Collects, in document order: (1) any inline ``<style>…</style>`` blocks
    (SvelteKit can inline critical CSS), then (2) every ``<link rel="stylesheet">``
    stylesheet, read from disk under the built ``.svelte-kit/cloudflare/`` tree. The
    prerendered index links assets with either a RELATIVE (``./_app/…``) or ABSOLUTE
    (``/_app/…``) href, so both are resolved against the build dir. Each resolved
    path is contained to the build tree (a ``../`` traversal in a hand-authored
    component's link is refused) before it is read.

    A stylesheet link with an absolute ``https://`` or protocol-relative ``//`` href
    (a web-font stylesheet such as Google Fonts in ``<head>``) is not on disk: it is
    emitted as ``@import url("...");`` in its document position instead, since the
    native preview drops the page ``<head>``. Plain ``http://`` and other schemes
    are ignored. Finally every top-level ``@import`` is hoisted to the start of the
    joined CSS (``_hoist_css_imports``), because CSS ignores an @import that is not
    at the top of a sheet."""
    parts: list[str] = []
    for style in re.findall(r"<style[^>]*>(.*?)</style>", html, re.DOTALL | re.IGNORECASE):
        if style.strip():
            parts.append(style.strip())

    root = cloudflare_dir.resolve()
    for tag in re.findall(r"<link\b[^>]*>", html, re.IGNORECASE):
        if not re.search(r"""rel\s*=\s*["']?stylesheet""", tag, re.IGNORECASE):
            continue
        href_m = re.search(r"""href\s*=\s*["']([^"']+)["']""", tag, re.IGNORECASE)
        if not href_m:
            continue
        href = href_m.group(1).strip()
        if href.startswith("//"):
            href = "https:" + href
        if href.lower().startswith("https://"):
            url = html_lib.unescape(href)
            # Percent-encode anything that could close the url("...") token.
            for ch, enc in (("\\", "%5C"), ('"', "%22"), ("\n", "%0A"), ("\r", "%0D")):
                url = url.replace(ch, enc)
            parts.append(f'@import url("{url}");')
            continue
        if re.match(r"[a-z][a-z0-9+.-]*:", href, re.IGNORECASE):
            continue  # http:, data:, ... are neither remote-safe nor on disk
        rel = href.split("?", 1)[0].split("#", 1)[0]
        if rel.startswith("./"):
            rel = rel[2:]
        rel = rel.lstrip("/")
        if not rel:
            continue
        css_path = (cloudflare_dir / rel).resolve()
        # Refuse to read outside the built output tree (defensive — the hrefs come
        # from our own generator, but a component author controls the leaf markup).
        try:
            css_path.relative_to(root)
        except ValueError:
            continue
        if css_path.is_file():
            text = css_path.read_text(encoding="utf-8").strip()
            if text:
                parts.append(text)
    return _hoist_css_imports("\n".join(parts))


def _read_native_artifact(project_dir: str, engine: str = "svelte") -> tuple[str, str]:
    """Read the armed build's ``<body>`` inner HTML + concatenated CSS from the built
    static output (NE-5b) — the default ``_read_built`` seam.

    ``project_dir`` is the ``BuildResult.project_dir`` the generator returns. WHERE
    the built page lands is per-engine and is NOT this function's business to know:
    svelte writes ``.svelte-kit/cloudflare`` (or ``build`` for a static landing
    site) and react writes ``dist``, so the output dir is resolved through
    ``resolve_static_output_rel``, which probes the tree on disk. Hardcoding the
    SvelteKit path is what made this svelte-only (RX-2 widened it for react).

    Returns ``(body_html, css)``."""
    from pocketpaw_ee.sites.engines import resolve_static_output_rel

    out_dir = Path(project_dir, resolve_static_output_rel(project_dir, engine))
    html = (out_dir / "index.html").read_text(encoding="utf-8")
    return _extract_body_inner(html), _extract_css(html, out_dir)


# ---------------------------------------------------------------------------
# Native-artifact read-through cache (feat/sites-native-artifact-no-build).
#
# Viewing a svelte Paw Site in the native editor USED to run a full SvelteKit build
# on every ``GET /native-artifact`` call — fine on a fast laptop, 1-2 min on the prod
# Hetzner box. The cache below makes a VIEW a disk read: get_native_artifact hashes
# the pocket's current render inputs and serves a prior ``{body_html, css}`` from disk
# on a hit; a miss builds once, stores, and returns. Builds now happen only at publish
# and (pre-warmed in the background, then cached) at edit-arm — never on a plain view.
# The artifact SOURCE stays behind one seam (the store) so a later "compile in the
# client-side REPL" wave can swap where the render comes from without touching callers.
# ---------------------------------------------------------------------------


def _resolve_keeps_client_bundle(pocket: dict[str, Any]) -> bool:
    """Collapse a pocket's ``keepsClientBundle`` TRI-STATE to the bool the generator
    takes — the same resolution ``publish_pocket`` performs.

    Added 2026-08-26. This lived only inline in ``publish_pocket``, so the PREVIEW lane
    never asked the question and its build fell to ``build_generator_input``'s
    ``keeps_client_bundle=False`` default. paw-sites' ``reactPrerenderScript`` branches
    hard on that flag: False STRIPS Vite's module script and the modulepreload hints
    from dist/index.html, leaving the emitted chunk on disk unreferenced. So the editor
    previewed a JavaScript-less variant of a site that ships JavaScript when published —
    no hydration, no scroll reveals, no menu toggle — which the operator reads as broken
    CSS. Observed on a real react site: a 215KB ``index-*.js`` in ``dist/assets`` that
    ``index.html`` never referenced.

    SP-2 moved the preview build out to the Daytona lane but did not carry the flag, so
    the divergence survived that rewrite; it now rides ``generator_input`` like every
    other build input.

    ``None`` means the author declared nothing (every legacy pocket) and resolves to
    ``sites_keep_client_bundle_default``, which is **True**: sites ship their own
    JavaScript unless told otherwise. An explicit True/False is authorial and beats the
    setting in both directions.

    A shared helper rather than a second copy of the logic, because the failure mode
    here was exactly two call sites answering the same question differently — and a
    divergence between what you preview and what you publish stays invisible until
    someone diffs two builds byte by byte.

    ``pocket`` is the pocket WIRE dict, so the key is camelCase
    (``keeps_client_bundle`` is the Beanie/domain name)."""
    from pocketpaw.config import get_settings

    declared = pocket.get("keepsClientBundle")
    if declared is None:
        return bool(get_settings().sites_keep_client_bundle_default)
    return bool(declared)


def _artifact_content_hash(
    *,
    source: dict[str, Any],
    theme: dict[str, Any],
    builder_origin: str,
    gen_version: str,
    engine: str = "svelte",
    keeps_client_bundle: bool = False,
) -> str:
    """Fingerprint the inputs that determine a native artifact's rendered output — the
    source map, the theme, the builder origin (it changes the stamped
    data-uid + edit-bridge), the ENGINE (RX-2: the same source map builds to
    materially different HTML on the svelte and react tracks), and the generator
    version (a toolchain/dep bump changes the built HTML/CSS). A stable hash for an
    unchanged render; it changes the moment any input does, which is exactly when the
    cached artifact is stale and a rebuild is required. The store is already keyed per
    pocket by path, so this need only separate an unchanged render from a changed one
    within a pocket."""
    import hashlib

    h = hashlib.sha256()
    for part in (
        gen_version,
        engine,
        builder_origin or "",
        # Materially different HTML: with it false the prerender strips Vite's module
        # script, so the two variants differ by the whole JavaScript layer. A hash blind
        # to it would serve whichever variant was built first, forever.
        f"kcb={int(bool(keeps_client_bundle))}",
        json.dumps(source, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
        json.dumps(theme, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
    ):
        h.update(part.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


# Keep at most this many artifact files per pocket (current + previous by default), so
# the store never grows unbounded as a pocket is edited. Override PAW_SITES_ARTIFACT_KEEP.
_ARTIFACT_KEEP_DEFAULT = 2


def _artifact_keep() -> int:
    import os

    raw = os.environ.get("PAW_SITES_ARTIFACT_KEEP")
    try:
        n = int(raw) if raw else _ARTIFACT_KEEP_DEFAULT
    except (TypeError, ValueError):
        return _ARTIFACT_KEEP_DEFAULT
    return n if n > 0 else _ARTIFACT_KEEP_DEFAULT


class _FilesystemArtifactStore:
    """Default read-through store for get_native_artifact — persists a rendered
    ``{body_html, css}`` as a JSON file at ``artifact_home()/<pocket_id>/<hash>.json``.

    Tenant isolation: the path is keyed on ``pocket_id`` (resolved from a
    tenant-scoped pockets read), so one tenant's store dir is never addressable from
    another tenant's request. Reads and writes are best-effort — a missing / corrupt /
    partial file reads as a MISS (return ``None``) so a bad entry degrades to a rebuild
    rather than surfacing an error, and a failed write is swallowed (the render still
    returns, just uncached). This class is the injection seam (the ``_store`` param) so
    tests exercise the read-through logic with an in-memory fake and never touch disk."""

    def read(self, pocket_id: str, content_hash: str) -> tuple[str, str] | None:
        from pocketpaw_ee.sites.generator_client import artifact_home

        path = artifact_home() / pocket_id / f"{content_hash}.json"
        try:
            raw = path.read_text(encoding="utf-8")
        except (FileNotFoundError, NotADirectoryError, OSError):
            return None
        try:
            data = json.loads(raw)
            body_html = data["body_html"]
            css = data["css"]
        except (ValueError, KeyError, TypeError):
            return None
        if not isinstance(body_html, str) or not isinstance(css, str):
            return None
        return body_html, css

    def write(self, pocket_id: str, content_hash: str, body_html: str, css: str) -> None:
        import os
        import tempfile

        from pocketpaw_ee.sites.generator_client import artifact_home

        pocket_dir = artifact_home() / pocket_id
        try:
            pocket_dir.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(
                {
                    "body_html": body_html,
                    "css": css,
                    "stored_at": datetime.now(UTC).isoformat(),
                }
            )
            # Atomic write: a partial file must never read as a hit. Write a temp file in
            # the same dir, then os.replace (atomic on the same filesystem).
            fd, tmp = tempfile.mkstemp(dir=str(pocket_dir), suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(payload)
                os.replace(tmp, str(pocket_dir / f"{content_hash}.json"))
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError:
            # Best-effort cache — a write failure must not break the render path.
            logger.warning(
                "sites.artifact_store: write failed for pocket %s", pocket_id, exc_info=True
            )
            return
        self._evict(pocket_dir)

    # -- Draft preview origin (preview_origin.py) ---------------------------------
    # Beside ``<hash>.json`` a draft keeps ``<hash>.dist.tgz`` (its full served file
    # set) and ``<hash>.token`` (its preview capability token); the token's reverse
    # pointer lives in ``artifact_home()/_preview_tokens/<token>.json``. All three are
    # evicted together, per content hash.

    _TOKEN_DIR = "_preview_tokens"

    @staticmethod
    def _atomic_write(path: Path, data: bytes) -> None:
        import os
        import tempfile

        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, str(path))
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def write_dist(self, pocket_id: str, content_hash: str, data: bytes) -> bool:
        """Store a draft's packed files. True when they are on disk."""
        from pocketpaw_ee.sites.generator_client import artifact_home

        pocket_dir = artifact_home() / pocket_id
        try:
            self._atomic_write(pocket_dir / f"{content_hash}.dist.tgz", data)
        except OSError:
            logger.warning(
                "sites.artifact_store: dist write failed for pocket %s", pocket_id, exc_info=True
            )
            return False
        self._evict(pocket_dir)
        return True

    def read_dist(self, pocket_id: str, content_hash: str) -> bytes | None:
        from pocketpaw_ee.sites.generator_client import artifact_home

        try:
            return (artifact_home() / pocket_id / f"{content_hash}.dist.tgz").read_bytes()
        except OSError:
            return None

    def write_preview_token(self, pocket_id: str, content_hash: str, token: str) -> bool:
        """Record a draft's token (reverse pointer, then forward). True when both are
        written, i.e. the token now resolves."""
        from pocketpaw_ee.sites.generator_client import artifact_home

        home = artifact_home()
        pointer = json.dumps({"pocket_id": pocket_id, "content_hash": content_hash})
        try:
            # Pointer first: a token the forward file names must always resolve.
            self._atomic_write(home / self._TOKEN_DIR / f"{token}.json", pointer.encode())
            self._atomic_write(home / pocket_id / f"{content_hash}.token", token.encode())
        except OSError:
            logger.warning(
                "sites.artifact_store: token write failed for pocket %s", pocket_id, exc_info=True
            )
            return False
        return True

    def read_preview_token(self, pocket_id: str, content_hash: str) -> str | None:
        from pocketpaw_ee.sites.generator_client import artifact_home

        try:
            raw = (artifact_home() / pocket_id / f"{content_hash}.token").read_text("utf-8")
        except OSError:
            return None
        return raw.strip() or None

    def resolve_preview_token(self, token: str) -> tuple[str, str] | None:
        from pocketpaw_ee.sites.generator_client import artifact_home
        from pocketpaw_ee.sites.preview_origin import TOKEN_RE

        if not TOKEN_RE.fullmatch(token):
            return None
        try:
            data = json.loads(
                (artifact_home() / self._TOKEN_DIR / f"{token}.json").read_text("utf-8")
            )
            pocket_id, content_hash = data["pocket_id"], data["content_hash"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if not isinstance(pocket_id, str) or not isinstance(content_hash, str):
            return None
        # The token must still be the one this draft holds (evicted drafts 404).
        if self.read_preview_token(pocket_id, content_hash) != token:
            return None
        return pocket_id, content_hash

    def purge_previews(self, pocket_id: str) -> bool:
        """Delete every preview token (forward file and reverse pointer) and every
        draft file set of one pocket, so its preview URLs stop serving. Bundles
        (``<hash>.bundle.dist.tgz``) stay: publish deploys from them. True when done."""
        from pocketpaw_ee.sites.generator_client import artifact_home

        pocket_dir = artifact_home() / pocket_id
        ok = True
        try:
            entries = list(pocket_dir.iterdir())
        except OSError:
            return True
        for path in entries:
            name = path.name
            try:
                if name.endswith(".token"):
                    token = path.read_text("utf-8").strip()
                    path.unlink(missing_ok=True)
                    if token:
                        (pocket_dir.parent / self._TOKEN_DIR / f"{token}.json").unlink(
                            missing_ok=True
                        )
                elif name.endswith(".dist.tgz") and not name.endswith(".bundle.dist.tgz"):
                    path.unlink(missing_ok=True)
            except OSError:
                ok = False
        return ok

    def _evict(self, pocket_dir: Path) -> None:
        """Keep only the newest ``_artifact_keep()`` content hashes (current + previous
        by default) in the pocket dir — their ``.json``, ``.dist.tgz`` and ``.token``
        together — deleting the oldest by mtime. Best-effort."""
        groups: dict[str, list[Path]] = {}
        newest: dict[str, float] = {}
        try:
            for p in pocket_dir.iterdir():
                if not p.is_file() or not p.name.endswith((".json", ".dist.tgz", ".token")):
                    continue
                key = p.name.split(".", 1)[0]
                groups.setdefault(key, []).append(p)
                newest[key] = max(newest.get(key, 0.0), p.stat().st_mtime)
        except OSError:
            return
        ordered = sorted(groups, key=lambda k: newest[k], reverse=True)
        for stale_key in ordered[_artifact_keep() :]:
            for stale in groups[stale_key]:
                try:
                    if stale.name.endswith(".token"):
                        token = stale.read_text("utf-8").strip()
                        if token:
                            (pocket_dir.parent / self._TOKEN_DIR / f"{token}.json").unlink(
                                missing_ok=True
                            )
                    stale.unlink()
                except OSError:
                    pass


_DEFAULT_ARTIFACT_STORE = _FilesystemArtifactStore()


def _default_artifact_store() -> Any:
    """The process-wide default native-artifact store. Factored so
    ``get_native_artifact`` / the pre-warm resolve the same instance and tests can pass
    an in-memory ``_store`` instead.

    SP-4: a deployment may set ``PAW_SITES_ARTIFACT_STORE=s3`` to route artifacts through
    blob storage instead, so an artifact built on one replica serves from another and
    survives a redeploy (``artifact_store_s3``, same ``(pocket_id, content_hash)`` key).
    UNSET IS THE DEFAULT and returns the filesystem store below — OSS installs and local
    dev are byte-for-byte unchanged, and so is a box where the shared store cannot be
    built (``shared_artifact_store`` returns ``None`` rather than raising)."""
    from pocketpaw_ee.sites.artifact_store_s3 import shared_artifact_store

    return shared_artifact_store() or _DEFAULT_ARTIFACT_STORE


async def _build_native_artifact(
    *,
    theme: dict[str, Any],
    source: dict[str, Any],
    site_name: str,
    builder_origin: str,
    pocket_id: str,
    content_hash: str,
    engine: str = "svelte",
    keeps_client_bundle: bool = False,
    rebuild_stale: bool = False,
    _pool: Any | None = None,
) -> Any:
    """QUEUE the ARMED build for a native artifact in the ephemeral Daytona lane.

    Returns a ``build_job.PreviewBuildEnqueue`` — a job id plus ``queued`` /
    ``building`` / ``failed``. It does NOT return ``(body_html, css)``, and that is the
    whole of SP-2: this used to run ``generator.build`` inline, which shells out to
    ``bun``. On a laptop that works; in the deployed API container there is no toolchain,
    so every cold preview died as ``sites.generator_failed``. The publish path solved this
    at SL-3 by handing the build to a sandbox, and preview simply never adopted it.

    THE CALLER MUST HAVE CHECKED THE STORE FIRST. A cache HIT has to be served without
    reaching here — the store is what makes a VIEW a disk read, and measured in-sandbox
    build times are 8.70s (react) / 14.67s (svelte) before create, upload and teardown.
    An editor that queued one of those per keystroke would be unusable and expensive, in
    that order.

    ``content_hash`` is passed rather than recomputed because it is BOTH the store key
    the finished build writes under and the job id that makes this lane single-flight
    (``build_job._preview_job_id``). One value, decided once by the caller that read the
    pocket, so the render that gets built and the slot it lands in cannot disagree.

    ``engine`` selects the track — ``"svelte"`` or, since RX-2, ``"react"``. Both arm the
    same way (the generator stamps ``data-uid`` and embeds the manifest when
    ``builder_origin`` is set) and both emit a prerendered ``index.html``. Anything
    without a native edit lane never reaches here; the callers gate on
    ``has_native_edit_lane`` first.

    No ``smoke=False`` argument survives the move, and nothing is lost with it: the
    arm/preview gate skipped ``paw-sites``'s workerd SSR fail-check, and that check runs
    inside ``generator.build`` — which this path no longer calls. The lane scaffolds and
    then builds with ``bun`` in the sandbox, so there was never a smoke render to skip.

    Raises whatever the enqueue raises (a dead Redis, an arq that will not take the job).
    The callers turn that into a clean error rather than a job id nobody will run."""
    # Lazy import: keeps the sites service free of an eager arq/Redis dependency at
    # module load, and breaks the cycle (``build_job`` imports this module).
    from pocketpaw_ee.sites import build_job
    from pocketpaw_ee.sites.generator_client import build_generator_input

    generator_input = build_generator_input(
        engine=engine,
        theme=theme,
        # Transient, per-pocket-stable id — cosmetic here (it only rides the built page's
        # capture config, which the native editor ignores).
        site_id=_preview_id(pocket_id),
        title=site_name,
        capture_api_base=_capture_base(),
        # Minted per build and immediately scrubbed by ``build_job.scrub_build_input``
        # before the payload reaches Redis or a sandbox. A preview captures no leads, so
        # nothing downstream reads it.
        capture_signed_key=f"site_key_{secrets.token_urlsafe(24)}",
        # A svelte pocket has no rippleSpec, so this mirrors the prior inline call.
        ripple_spec={},
        source=source,
        builder_origin=builder_origin,
        # The site's own declaration that its client JS is load-bearing. Without it the
        # sandbox builds the no-JS variant of a site that ships JS when published.
        keeps_client_bundle=keeps_client_bundle,
    )
    return await build_job.enqueue_preview_build(
        pocket_id=pocket_id,
        content_hash=content_hash,
        engine=engine,
        generator_input=generator_input,
        rebuild_stale=rebuild_stale,
        _pool_override=_pool,
    )


async def _prewarm_native_artifact(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    builder_origin: str | None = None,
    _store: Any | None = None,
    _pool: Any | None = None,
) -> None:
    """QUEUE the ARMED native-artifact build for a pocket in the BACKGROUND so the next
    preview/arm is a read-through cache HIT instead of a wait.

    Fired after a source mutation (leaf edit / component edit) and after a LIVE svelte
    publish. It re-reads the pocket (source is the source of truth and may have just
    changed), computes the SAME content hash ``get_native_artifact`` uses, and — only
    if the store does not already hold that render — hands the build to the ephemeral
    lane. A mutation that lands identical source, or a re-publish of unchanged source,
    queues nothing.

    SP-2 MOVED THE BUILD OUT OF THIS PROCESS, and the pre-warm had to follow
    ``get_native_artifact`` rather than keep its own inline build. Two reasons, and the
    second is the one that matters: an inline ``bun`` build cannot run in the deployed
    API container at all, so a pre-warm left behind would have been a background failure
    fired on every edit and swallowed by ``_safe_prewarm``, warming nothing — the store
    would then miss forever and every view would wait for its own build. Sharing the lane
    also makes the two paths COLLAPSE onto one sandbox: the job id is the content hash
    (``build_job._preview_job_id``), so an edit's pre-warm and the view that follows it
    are the same job rather than two builds of one render.

    Best-effort by contract: callers schedule it through ``_safe_prewarm`` (which
    swallows + logs) so the edit / publish they own returns regardless of a pre-warm
    failure (an unreachable queue, a non-svelte pocket, a read error)."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.sites import generator_client
    from pocketpaw_ee.sites.engines import has_native_edit_lane, normalize_engine

    pocket = await pockets_service.get(pocket_id, user_id)
    # Only engines with a native shadow-render BUILD use this path (svelte, and
    # react since RX-2). ripple has no source map; html's served artifact IS its
    # source, so it is selected through its own srcdoc and never armed. Nothing to
    # pre-warm otherwise.
    engine = normalize_engine(pocket.get("engine"))
    if not has_native_edit_lane(engine) or not isinstance(pocket.get("source"), dict):
        return
    source = pocket["source"]
    ripple_spec = pocket.get("rippleSpec") or {}
    theme = (ripple_spec.get("theme") if isinstance(ripple_spec, dict) else {}) or {}
    site_name = (pocket.get("name") or "").strip() or "Untitled site"
    origin = await resolve_armed_builder_origin(workspace_id, pocket_id, builder_origin)

    # MT-1: the site's own declaration that its client JS is load-bearing, resolved the
    # SAME way publish resolves it. It rides BOTH the hash and the build below — the hash
    # because the two variants are different HTML, the build because that is the bug: this
    # lane passed nothing and silently built the no-JS variant of a site that ships JS.
    keeps_client_bundle = _resolve_keeps_client_bundle(pocket)
    store = _store or _default_artifact_store()
    content_hash = _artifact_content_hash(
        source=source,
        theme=theme,
        builder_origin=origin,
        gen_version=generator_client.generator_version(),
        engine=engine,
        keeps_client_bundle=keeps_client_bundle,
    )
    if store.read(pocket_id, content_hash) is not None:
        return  # already warm — no rebuild
    # PP-2 (closing PP-4's gap): a legacy pocket still carrying a generator-owned
    # build-shell file would be refused inside the sandbox — a whole sandbox spent on a
    # build that cannot succeed, fired in the background on every edit. The same
    # preflight ``get_native_artifact`` runs, but answered quietly: a pre-warm has no
    # caller to show a 422 to, and the next VIEW raises it where the user can see it.
    from pocketpaw_ee.sites.legacy_build_shell import generator_owned_keys_message

    if generator_owned_keys_message(engine, source) is not None:
        logger.info(
            "sites.prewarm: pocket %s carries a generator-owned build-shell file — "
            "not queueing a build that the generator would refuse",
            pocket_id,
        )
        return
    await _build_native_artifact(
        theme=theme,
        source=source,
        site_name=site_name,
        builder_origin=origin,
        pocket_id=pocket_id,
        content_hash=content_hash,
        engine=engine,
        keeps_client_bundle=keeps_client_bundle,
        _pool=_pool,
    )


async def _safe_prewarm(**kwargs: Any) -> None:
    """Run ``_prewarm_native_artifact`` swallowing ALL errors — pre-warm is best-effort
    and must never break the edit / publish that scheduled it."""
    try:
        await _prewarm_native_artifact(**kwargs)
    except Exception:  # noqa: BLE001 — pre-warm is best-effort, never a gate
        logger.warning(
            "sites.prewarm: native-artifact pre-warm failed for pocket %s",
            kwargs.get("pocket_id"),
            exc_info=True,
        )


# Background-task keepalive: asyncio holds only a WEAK ref to a bare create_task, so a
# fire-and-forget task can be garbage-collected mid-run. Hold a strong ref until done.
_PREWARM_TASKS: set[asyncio.Task[None]] = set()


def _default_prewarm_scheduler(coro: Any) -> None:
    """The production pre-warm scheduler — detach the coroutine as a background task on
    the running loop and return immediately (off the caller's critical path). With no
    running loop (a sync call site), close the coroutine and skip; pre-warm is
    best-effort. Tests patch this module attr to capture the coroutine instead."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        coro.close()
        return
    task = loop.create_task(coro)
    _PREWARM_TASKS.add(task)
    task.add_done_callback(_PREWARM_TASKS.discard)


def _schedule_native_prewarm(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    builder_origin: str | None = None,
    _store: Any | None = None,
    _pool: Any | None = None,
) -> None:
    """Fire a background native-artifact pre-warm for a pocket. A thin, non-async
    wrapper the mutation / publish call sites invoke; it never blocks or raises. The
    scheduler is looked up on the module (``_default_prewarm_scheduler``) so tests can
    patch it.

    SP-2 replaced the forwarded ``_generator`` / ``_read_built`` seams with ``_pool``.
    The pre-warm no longer builds in-process, so a fake generator has nothing to fake;
    the queue is the seam a test now substitutes."""
    _default_prewarm_scheduler(
        _safe_prewarm(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            builder_origin=builder_origin,
            _store=_store,
            _pool=_pool,
        )
    )


async def _turnstile_build_kwargs(workspace_id: str, pocket_id: str) -> dict[str, Any]:
    """``{"turnstile_site_key": ...}`` when the site has the ``turnstile``
    integration, else ``{}`` (so a build's kwargs stay as they were). Never raises."""
    try:
        from pocketpaw_ee.integrations.providers import turnstile

        key = await turnstile.site_key_for_build(workspace_id, pocket_id)
    except Exception:  # noqa: BLE001 - bot protection never blocks a publish
        logger.warning("sites: turnstile sitekey lookup failed", exc_info=True)
        key = ""
    return {"turnstile_site_key": key} if key else {}


async def _turnstile_after_publish(workspace_id: str, pocket_id: str, sitekey: str) -> None:
    try:
        from pocketpaw_ee.integrations.providers import turnstile

        await turnstile.after_publish(workspace_id, pocket_id, sitekey)
    except Exception:  # noqa: BLE001 - the site is already live
        logger.warning("sites: turnstile post-publish step failed", exc_info=True)


async def _turnstile_resync(site: Any) -> None:
    """A custom domain went live or was removed: re-domain the site's widget."""
    try:
        from pocketpaw_ee.integrations.providers import turnstile

        await turnstile.resync_site(site)
    except Exception:  # noqa: BLE001
        logger.warning("sites: turnstile domain re-sync failed", exc_info=True)


async def _build_or_cloud_error(
    generator: GeneratorClient, *, map_smoke_gate: bool = True, **build_kwargs: Any
) -> Any:
    """Run ``generator.build(...)`` and map any build/install/smoke failure to a
    ``CloudError`` so a publish never escapes as an UNHANDLED 500 (DEP-3).

    The generator shells out to the paw-sites generator (paw-sites-gen) + bun. In a
    misconfigured deploy (e.g. an image missing the toolchain — the bug this fix
    addresses) ``build()`` raises a bare ``FileNotFoundError`` (no such binary on
    PATH); on a non-zero generator step it raises ``RuntimeError``; a failed install
    or the workerd SSR fail-gate raises ``SmokeGateFailed`` (a ``RuntimeError``
    subclass). None of those are ``CloudError`` subclasses, so the cloud error
    handler (which maps ONLY ``CloudError``) would let them surface as an opaque 500
    with no machine-readable code. This maps them to ``Internal`` (``CloudError`` →
    500 with code ``sites.generator_failed``) so the API returns a clean envelope
    with a reason instead — and chains the cause for log context (the cause is never
    leaked in the client envelope). ``CloudError`` raised inside the build is
    re-raised unchanged so its own status/code/message stand.

    ``map_smoke_gate`` (default True) controls whether ``SmokeGateFailed`` is mapped
    too. The LIVE publish path (``_deploy_site_doc``) maps it — nothing downstream
    catches it there, so it would escape as a 500. The PREVIEW/edit path passes
    ``map_smoke_gate=False`` so ``SmokeGateFailed`` propagates RAW: the edit caller
    (``edit_svelte_component``) catches it to roll the component source back to its
    prior contents, a contract that must be preserved (mapping it to ``Internal``
    would silently break that rollback)."""
    from pocketpaw_ee.sites.generator_client import (
        GeneratorRefused,
        HostInstallRefused,
        SmokeGateFailed,
    )

    try:
        return await generator.build(**build_kwargs)
    except CloudError:
        # Already a clean envelope — let it stand (status/code/message preserved).
        raise
    except GeneratorRefused as exc:
        # PP-4: a deliberate generator refusal. reserved_path is the legacy
        # build-shell case (an authored package.json / vite.config / +layout.ts the
        # generator now owns): name the file, as a 422, because retrying cannot help.
        if exc.code == "reserved_path":
            from pocketpaw_ee.sites.legacy_build_shell import reserved_path_message

            raise with_cause(
                ValidationError("sites.generator_owned_file", reserved_path_message(exc.path)),
                exc,
            ) from exc
        # PP-2: the other author-fixable codes (a dependency policy violation, an
        # engine that cannot honour the request, bad input) are the author's to fix
        # too — a 422 carrying paw-sites' own message, which was written for them.
        from pocketpaw_ee.sites.generator_client import AUTHOR_FIXABLE_GENERATOR_CODES

        if exc.code in AUTHOR_FIXABLE_GENERATOR_CODES:
            raise with_cause(
                ValidationError(f"sites.generator_{exc.code}", exc.message), exc
            ) from exc
        logger.error("sites.publish: generator refused the input (%s)", exc.code, exc_info=True)
        raise with_cause(
            Internal(
                "sites.generator_failed",
                "Site generation failed — the publishing toolchain is unavailable "
                "or the build did not complete. See server logs for details.",
            ),
            exc,
        ) from exc
    except HostInstallRefused as exc:
        # PP-1: the pocket declares author packages and this build would have
        # installed them on the API host. A caller that routes correctly never gets
        # here (build_runs_async / edit_svelte_component divert such pockets), so
        # this is the last line — a 422 naming the reason, not a "toolchain
        # unavailable" 500 that would send someone hunting for a missing binary.
        raise with_cause(
            ValidationError("sites.author_dependencies_need_sandbox", str(exc)), exc
        ) from exc
    except SmokeGateFailed as exc:
        if not map_smoke_gate:
            # Preview/edit path: let the caller's rollback-on-SmokeGateFailed run.
            raise
        logger.error("sites.publish: generator smoke gate failed", exc_info=True)
        raise with_cause(
            Internal(
                "sites.generator_failed",
                "Site generation failed — the publishing toolchain is unavailable "
                "or the build did not complete. See server logs for details.",
            ),
            exc,
        ) from exc
    except (FileNotFoundError, RuntimeError, OSError) as exc:
        # Missing toolchain / non-zero generator step → a real server-side infra
        # failure, so a 5xx with a reason (not a 4xx — the request was well-formed).
        logger.error("sites.publish: generator build failed", exc_info=True)
        raise with_cause(
            Internal(
                "sites.generator_failed",
                "Site generation failed — the publishing toolchain is unavailable "
                "or the build did not complete. See server logs for details.",
            ),
            exc,
        ) from exc


def _refuse_generator_owned_source(engine: str, source: dict[str, Any] | None) -> None:
    """Raise a 422 naming any build-shell file the generator would refuse (PP-4).

    The runtime safety net until ``scripts/migrate_legacy_build_shell.py`` has run:
    the generator's refusal happens inside the build, where the async lane records only
    ``scaffold_failed:generator_raised``. Checking here, before anything is queued,
    lets the agent and the user see WHICH file and why.
    """
    from pocketpaw_ee.sites.legacy_build_shell import generator_owned_keys_message

    message = generator_owned_keys_message(engine, source)
    if message is not None:
        raise ValidationError("sites.generator_owned_file", message)


def _preview_id(pocket_id: str) -> str:
    """A STABLE per-pocket id for serving a preview build (the EDIT/arm path).

    A live publish derives a stable per-pocket ObjectId (``_live_object_id``); a
    preview must likewise serve at the SAME URL across repeated builds so the
    builder iframe can frame it once and just reload — otherwise every edit/arm
    builds at a new ``/<minted-id>/`` and the user never sees the change (the churn
    bug). ``local_server.persist_site`` overwrites ``<home>/<id>/`` in place, so a
    deterministic id derived from the pocket gives the same URL with fresh content
    on each preview build. Prefixed ``preview-`` so a preview dir never collides
    with a live site's dir."""
    return f"preview-{pocket_id}"


def _live_object_id(workspace_id: str, pocket_id: str) -> ObjectId:
    """A STABLE per-(workspace, pocket) ObjectId for the LIVE published site (PERF-1).

    Before PERF-1 ``publish`` minted ``ObjectId()`` per call, so every publish
    inserted a NEW Site doc at a NEW deploy folder / URL — one pocket accumulated 14
    Site docs, the gallery showed dupes, and ``pocket_status`` did an arbitrary
    ``find_one`` across them (the stale-live-link bug). Mirroring ``_preview_id``,
    the live site now has a STABLE identity derived deterministically from
    ``(workspace_id, pocket_id)``: the SAME 12-byte ObjectId every publish, so:

      * the deploy folder / URL is stable (``local_server.persist_site`` overwrites
        ``<home>/<id>/`` in place ⇒ same URL, fresh content);
      * the CF Worker ``script_name`` (== this id) is stable ⇒ ``put_worker``
        OVERWRITES the worker per pocket instead of orphaning the old one;
      * the Site doc ``_id`` is stable ⇒ publish UPSERTS ONE canonical doc per
        ``(workspace, pocket_id)`` rather than inserting a fresh row each time, and
        ``script_name == str(site.id)`` still holds.

    The id is the first 12 bytes of ``sha1(workspace_id:pocket_id)`` — a pure
    function of the pair, collision-resistant across the id space the same way a
    minted ObjectId is, and never colliding with a ``preview-<pocket>`` dir (those
    are strings, not ObjectId hex)."""
    import hashlib

    digest = hashlib.sha1(f"{workspace_id}:{pocket_id}".encode()).digest()
    return ObjectId(digest[:12])


def _foreign_object_id(workspace_id: str, pocket_id: str) -> ObjectId:
    """A STABLE per-(workspace, pocket) ObjectId for the FOREIGN concierge row.

    The THIRD id namespace in this module, beside ``_preview_id`` (a preview
    build's directory) and ``_live_object_id`` (a published site's Worker). It
    exists so that ONE pocket cannot end up with two foreign concierges and two
    $19 charges: ``_id`` is the one index MongoDB enforces natively, on every
    deployment, across every process, with nothing to declare and nothing a test
    double can fail to represent. A duplicate bind loses at the insert, which in
    ``mint_foreign_site`` happens BEFORE the debit — so the loser never reaches
    the charge at all, rather than being refunded afterwards.

    THE SALT IS THE WHOLE POINT. ``_live_object_id`` is
    ``sha1("<ws>:<pocket>")[:12]``; this is ``sha1("foreign:<ws>:<pocket>")[:12]``,
    a different preimage and therefore a different 12 bytes. That preserves what
    the mint was careful about from the start: a foreign row must never collide
    with, or overwrite, the published Worker doc for the same pocket. The two
    rows coexist deliberately, at two ids, and this derivation must never be
    given ``_live_object_id``'s preimage to "simplify" it.

    IT MAKES THE DEBIT KEY DETERMINISTIC, WHICH IS A DECISION AND NOT AN
    ACCIDENT. ``billing.site_plan_debit_key`` is
    ``site_plan:<site_id>:<tier>:<date>``, so with a derived id the key for a
    given (workspace, pocket) is now fixed for a given day and tier. The
    consequence: deleting a foreign concierge and binding it again the SAME day
    charges nothing. That is the correct reading rather than a leak — the
    customer bought that pocket's concierge for that month and a second debit
    inside it would be a double charge — and it is the same reading
    ``site_plan_debit_key`` already takes for a same-day tier flip-flop. A rebind
    on a LATER day lands on a new key and charges normally.

    Unlike ``_live_object_id`` this needs no ``_resolve_live_site_oid`` twin. That
    lookup exists because a TRANSFERRED site keeps the id it was minted with, and
    a foreign concierge cannot be transferred: ``transfer._check_not_paying``
    refuses any site with an active subscription, which a bought concierge always
    has.
    """
    import hashlib

    digest = hashlib.sha1(f"foreign:{workspace_id}:{pocket_id}".encode()).digest()
    return ObjectId(digest[:12])


# DS-2: the Worker binding name a dynamic site reads its D1 through. Must match
# the generator's wrangler.toml binding (``binding = "DB"``) so the compiled
# remote functions (which reference ``env.DB``) resolve.
_D1_BINDING_NAME = "DB"


# DS-3: the row cap for a table read. The data-view lists recent records, not a
# full export — a bounded read keeps the control-plane call cheap and the UI
# responsive. Overridable via PAW_SITES_DATA_ROW_LIMIT.
_DATA_ROW_LIMIT_DEFAULT = 200


def _data_row_limit() -> int:
    """The max rows a single table read returns (DS-3). Bounded so the operator
    data-view stays a recent-records list, not an unbounded export. Reads
    PAW_SITES_DATA_ROW_LIMIT (a positive int) and falls back to the default for an
    unset / malformed value."""
    import os

    raw = os.environ.get("PAW_SITES_DATA_ROW_LIMIT")
    try:
        n = int(raw) if raw else _DATA_ROW_LIMIT_DEFAULT
    except (TypeError, ValueError):
        return _DATA_ROW_LIMIT_DEFAULT
    return n if n > 0 else _DATA_ROW_LIMIT_DEFAULT


def _is_dynamic(pattern: str | None, ripple_spec: dict[str, Any] | None) -> bool:
    """Classify a pocket as a DYNAMIC site (DS-3, self-contained — does NOT depend
    on DS-2's copy of this helper).

    ``pattern == "dynamic"`` is authoritative (the create-dynamic-site tool stamps
    it). As a safety net — for a pocket that carries dynamic bindings but was not
    stamped — a spec declaring any top-level ``sources`` / ``actions`` (or
    ``auth``) is also dynamic, mirroring the generator's own classifier. Anything
    else (a static landing / brochure pocket) is NOT dynamic and has no D1 to
    read. The rule itself is ``engines.spec_is_dynamic``, shared with ``has_database``."""
    return spec_is_dynamic(pattern, ripple_spec)


def _dynamic_objects(ripple_spec: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The declared tables (the spec's top-level ``objects``) of a dynamic site.

    ``objects`` is an ARRAY of ``{name, fields, primaryKey}`` table definitions
    (the dynamic-site authoring shape — see the create-dynamic-site skill). The D1
    migration is derived from these, so they are the AUTHORITATIVE set of tables a
    control-plane read may touch. Returns only well-formed entries (a dict with a
    non-empty string ``name``); a spec with no ``objects`` returns an empty list."""
    if not isinstance(ripple_spec, dict):
        return []
    raw = ripple_spec.get("objects")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for obj in raw:
        if isinstance(obj, dict) and isinstance(obj.get("name"), str) and obj.get("name"):
            out.append(obj)
    return out


def _derive_d1_database_id(workspace_id: str, pocket_id: str) -> str:
    """A STABLE D1 database id for a dynamic site, derived from
    ``(workspace_id, pocket_id)`` (DS-3, self-contained).

    DS-2 (feat/sites-d1-bindings) introduces ``Site.d1_database_id`` and an
    identically-shaped derive helper for the DEPLOY (bind) path. This branch is
    off dev and does NOT have DS-2 yet, so to build green on its own it resolves
    the D1 id the SAME way: read the Site doc's ``d1_database_id`` when present
    (via getattr with an empty default), else derive it deterministically from the
    pair. The derivation must match DS-2's exactly so the READ targets the SAME
    database the DEPLOY bound; both hash ``"d1:{workspace}:{pocket}"`` into a UUID.

    Shaped like a Cloudflare D1 id (a UUID) so it slots into the query path
    unchanged once a real provisioner persists Cloudflare's returned id on the
    Site doc (the getattr read picks that up automatically)."""
    import hashlib
    import uuid

    digest = hashlib.sha1(f"d1:{workspace_id}:{pocket_id}".encode()).digest()
    return str(uuid.UUID(bytes=digest[:16]))


def _capture_base() -> str:
    import os

    return os.environ.get("PAW_CAPTURE_API_BASE", "http://localhost:8888/api/v1")


_LOCAL_BUILDER_ORIGIN = "http://localhost:8888"


#: A request Origin worth remembering as the editor's view origin: scheme://host[:port].
_VIEW_ORIGIN_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*://[^\s/?#]{1,200}$")


def _recorded_view_origin(pocket_id: str) -> str:
    from pocketpaw_ee.sites import verify_store

    try:
        record = verify_store.default_verify_store().read(pocket_id, verify_store.VIEW_ORIGIN_KEY)
    except Exception:  # noqa: BLE001 — a lost record falls through to the next rung
        return ""
    origin = record.get("origin") if isinstance(record, dict) else None
    return origin if isinstance(origin, str) and _VIEW_ORIGIN_RE.match(origin) else ""


def _record_view_origin(pocket_id: str, origin: str) -> None:
    """Remember the editor's request Origin for this pocket (only when it changed)."""
    from pocketpaw_ee.sites import verify_store

    if not _VIEW_ORIGIN_RE.match(origin) or _recorded_view_origin(pocket_id) == origin:
        return
    try:
        verify_store.default_verify_store().write(
            pocket_id, verify_store.VIEW_ORIGIN_KEY, {"origin": origin}
        )
    except Exception:  # noqa: BLE001
        logger.warning("sites: could not record the view origin for %s", pocket_id)


async def resolve_armed_builder_origin(
    workspace_id: str, pocket_id: str, request_origin: str | None = None
) -> str:
    """THE builder origin for every armed-hash computation of a pocket's draft.

    The origin is part of the native-artifact content hash, so two callers that pick
    different origins build the same edit twice (or three times). Every caller goes
    through here: the editor's native-artifact view, the post-edit pre-warm, the
    verify pipeline and ``preview_site``. Precedence:

      1. ``request_origin`` — the browser asking for the draft (and it is recorded);
      2. the origin the editor last viewed this draft with (``verify_store``);
      3. the Site row's stored ``builder_origin`` (``make_site_editable``);
      4. the configured ``PAW_SITES_BUILDER_ORIGIN`` (``_builder_origin``).

    So the agent-side callers (no request) build exactly the render the open editor
    reads. Never raises.
    """
    requested = (request_origin or "").strip()
    if requested:
        _record_view_origin(pocket_id, requested)
        return requested
    if viewed := _recorded_view_origin(pocket_id):
        return viewed
    try:
        doc = await _canonical_site_doc(workspace_id, pocket_id)
    except Exception:  # noqa: BLE001 — an origin guess is never worth a failed call
        doc = None
    stored = (getattr(doc, "builder_origin", "") or "").strip() if doc is not None else ""
    return stored or _builder_origin()


def _builder_origin() -> str:
    """The dashboard/builder origin an editable Paw Site postMessages its
    section rects to (SE-2b). The generated edit-bridge only accepts messages
    from this exact origin. Defaults to the local dashboard; overridable via
    PAW_SITES_BUILDER_ORIGIN. Used by ``make_site_editable`` when the caller does
    not pass an explicit origin.

    WARNS WHEN IT FALLS BACK. The default is correct only on a developer's own
    box, and its two failure modes in a real deployment are both SILENT:

      * the armed build's bridge posts to an origin the operator's browser will
        never deliver to, so click-to-edit dies with the page still rendering
        perfectly and nothing in the console;
      * this value is part of the native-artifact content hash, so publishes and
        edits with no request Origin (chat-agent / MCP) warm the cache under a
        hash no browser view will ever ask for — every view then stays a cold
        miss and rebuilds the whole site.

    Neither surfaces as an error, so an unset env reads exactly like a working
    one. Logging the fallback is what makes it findable.
    """
    import os

    configured = os.environ.get("PAW_SITES_BUILDER_ORIGIN", "").strip()
    if configured:
        return configured
    logger.warning(
        "PAW_SITES_BUILDER_ORIGIN is unset — falling back to %s. On any "
        "deployment where the dashboard is not that origin, editable sites arm "
        "against the wrong origin (click-to-edit silently does nothing) and the "
        "native-artifact cache never hits (every view triggers a full rebuild). "
        "Set it to the dashboard origin.",
        _LOCAL_BUILDER_ORIGIN,
    )
    return _LOCAL_BUILDER_ORIGIN


# The default logical form type. The generated /api/submit endpoint sends this
# constant as ``form_type`` (the static page wraps the whole spec in one form, so
# there is no per-form id at submit time), so the seeded mapping must key on it.
#
# Updated 2026-08-13: both this and the mapping below are now DERIVED from
# ``sites_capture.contact_form``, the single declaration of what a contact form
# is. They used to be restated here, and the restatement drifted from the form
# ``landing_assembler`` actually generates — the assembler emitted ``name="name"``
# while this mapping read ``{{ payload.full_name }}``, so every lead captured
# through the deterministic landing path stored an empty name and threw away the
# value the visitor typed. Nothing compared the two files, so nothing caught it.
# Derivation is the fix: a field rename is now one edit in one tuple.
_DEFAULT_FORM_TYPE = CONTACT_FORM_TYPE

# Default event mapping seeded at publish so a basic contact lead lands with NO
# manual Mongo edit. The interpolator drops any ``{{ payload.X }}`` whose key is
# absent from the submission (resolves to None), so a form that only sends
# {full_name, phone} still produces a Lead — the extra fields come back empty.
_DEFAULT_EVENT_MAPPING: dict[str, Any] = default_event_mapping()


def _default_allowed_origins() -> list[str]:
    """Origins a freshly published site may capture from before any custom domain
    is connected. ``origin_allowed`` does a host-only match and fails closed on an
    empty list, so we seed the local dev hosts here so the LOCAL smoke (the
    generated site served on localhost) lands a lead with no manual edit. Custom
    production domains are appended by ``add_domain`` when the freelancer connects
    one. Overridable via PAW_SITES_DEFAULT_ORIGINS (comma-separated hosts)."""
    import os

    raw = os.environ.get("PAW_SITES_DEFAULT_ORIGINS", "localhost,127.0.0.1")
    return [h.strip() for h in raw.split(",") if h.strip()]


def _cf_client():
    """Build the real Cloudflare client from settings (env). Injected in tests.

    C1 review fix — reads the required vars with ``os.environ.get`` and raises a
    ``ValidationError`` (CloudError → 422, mapped by the cloud error handler) when
    any is missing, instead of a raw ``KeyError`` (which surfaces as an unhandled
    500). ``add_domain`` calls this directly, so an unconfigured Cloudflare now
    returns a clean "Cloudflare is not configured" error rather than a 500.
    """
    import os

    from pocketpaw_ee.sites.cloudflare_client import CloudflareClient

    account_id = os.environ.get("PAW_CF_ACCOUNT_ID")
    api_token = os.environ.get("PAW_CF_API_TOKEN")
    zone_id = os.environ.get("PAW_CF_ZONE_ID")
    if not (account_id and api_token and zone_id):
        raise ValidationError("sites.cloudflare_unconfigured", "Cloudflare is not configured")

    return CloudflareClient(
        account_id=account_id,
        api_token=api_token,
        zone_id=zone_id,
        dispatch_namespace=os.environ.get("PAW_CF_DISPATCH_NAMESPACE", "paw-sites"),
        # The name a customer pastes at their own registrar. NOT defaulted here: it
        # must be a proxied record on our zone, only the operator knows which one, and
        # the value this used to derive from the zone id had no DNS records at all.
        # ``create_custom_hostname`` refuses when it is unset — see cloudflare_client.
        cname_target=os.environ.get("PAW_CF_CNAME_TARGET", ""),
    )


_data_token_warned = False


def _data_cf_client():
    """The Cloudflare client the Data dashboard reads and writes a site's stores with.

    Built from ``PAW_CF_DATA_API_TOKEN`` (D1 / KV / R2 edit only) so dashboard traffic
    never spends the publish token's rate budget; falls back to ``PAW_CF_API_TOKEN``
    with a one-time warning (fine in dev, not in production). Needs no zone id. A
    missing account id or token is a ``ValidationError`` (422), like ``_cf_client``."""
    import os

    from pocketpaw_ee.sites.cloudflare_client import CloudflareClient

    global _data_token_warned
    account_id = os.environ.get("PAW_CF_ACCOUNT_ID")
    api_token = os.environ.get("PAW_CF_DATA_API_TOKEN")
    if not api_token:
        api_token = os.environ.get("PAW_CF_API_TOKEN")
        if api_token and not _data_token_warned:
            _data_token_warned = True
            logger.warning(
                "PAW_CF_DATA_API_TOKEN is not set: the Sites Data dashboard is using the "
                "publish token, so its traffic shares the publish rate budget"
            )
    if not (account_id and api_token):
        raise ValidationError("sites.cloudflare_unconfigured", "Cloudflare is not configured")
    return CloudflareClient(
        account_id=account_id,
        api_token=api_token,
        zone_id=os.environ.get("PAW_CF_ZONE_ID", ""),
        dispatch_namespace=os.environ.get("PAW_CF_DISPATCH_NAMESPACE", "paw-sites"),
    )


def _local_mode() -> bool:
    """Whether publish() takes the LOCAL deploy branch (skip Cloudflare, serve the
    static site from localhost). True when PAW_SITES_LOCAL=1 is set explicitly, or
    when no Cloudflare account id is configured (a fresh dev box). The real CF path
    runs whenever creds are present — local mode is the fallback, not the default in
    a configured environment."""
    import os

    if os.environ.get("PAW_SITES_LOCAL") == "1":
        return True
    return not os.environ.get("PAW_CF_ACCOUNT_ID")


def _deploy_mode() -> str | None:
    """The EXPLICIT deploy target for a live publish, read from PAW_CF_DEPLOY_MODE
    (``local`` | ``workers`` | ``wfp``), or ``None`` when unset.

    A 3-way selector layered OVER the existing local/Cloudflare decision without
    disturbing it:
      * ``local``   → serve the static site from localhost (local_server.deploy_local).
      * ``workers`` → deploy as a regular Worker on the free workers.dev tier
                      (workers_deploy.deploy_workers — STATIC sites only; a dynamic
                      site raises rather than deploying a broken site). A
                      ``project`` bundle deploys here as an account-level Worker
                      through the HTTP API (``bundle_deploy``), never wrangler.
      * ``wfp``     → the Workers-for-Platforms dispatch-namespace path
                      (cloudflare_client.put_worker) — today's Cloudflare default.
      * UNSET (``None``) → PRESERVE today's behaviour: ``_local_mode()`` selects the
                      local branch, else the cf/put_worker (wfp) path. So nothing
                      changes for an environment that does not set the var.

    A value other than the three known modes is treated as UNSET (logged) so a typo
    degrades to the safe legacy behaviour rather than failing the publish.

    ``PAW_SITES_LOCAL=1`` beats all of it and answers ``local``: it is the explicit
    "never deploy to Cloudflare" switch, so a ``PAW_CF_DEPLOY_MODE`` that also reached
    the environment (a stray ``.env``) must not send a local run to workers.dev."""
    import os

    if os.environ.get("PAW_SITES_LOCAL") == "1":
        return "local"
    raw = (os.environ.get("PAW_CF_DEPLOY_MODE") or "").strip().lower()
    if not raw:
        return None
    if raw in ("local", "workers", "wfp"):
        return raw
    logger.warning(
        "sites: unknown PAW_CF_DEPLOY_MODE=%r — falling back to legacy local/wfp selection",
        raw,
    )
    return None


async def _promote_pocket_draft_to_published(
    *, pocket_id: str, workspace_id: str, author: str | None, content: dict[str, Any]
) -> None:
    """Promote a pocket's current draft version to ``published`` (BP-2).

    Called from ``publish`` after the build succeeds and BEFORE deploy: the
    published version pointer is the durable "this is the version that was
    published" record, independent of whether the deploy itself lands (published
    != live). Reads the current draft via the BP-1 versions service and flips it
    to published; when no draft row exists yet (a pocket published without ever
    going through ``merge_spec``, or a svelte pocket whose source map BP-1 does
    not version), it first writes a draft snapshot of ``content`` so a published
    pointer always lands.

    Lazy-imports the versions service so the sites entity does not take a hard
    import on the versions package and a fork without it degrades gracefully:
    versioning is an additive history/Branch layer over publish, never a gate on
    it, so a failure here is logged and swallowed — the deploy still proceeds.

    TODO(BP-3): the Instinct merge gate will replace this DIRECT promote — a
    publish will branch the draft for human review and the merge accept (not this
    call) will move the published pointer.
    """
    try:
        from pocketpaw_ee.versions import service as versions_service

        draft = await versions_service.get_draft(scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id)
        if draft is None:
            draft = await versions_service.write_draft(
                scope_type=_VERSION_SCOPE_TYPE,
                scope_id=pocket_id,
                workspace_id=workspace_id,
                content=content or {},
                author=author,
                # This branch only runs when a publish found no draft to
                # promote, so the row exists because of the publish and nothing
                # else. Saying so beats leaving the timeline's first line blank.
                label="Snapshot at publish",
            )
        await versions_service.publish(
            scope_type=_VERSION_SCOPE_TYPE,
            scope_id=pocket_id,
            workspace_id=workspace_id,
            version_id=str(draft.id),
        )
    except Exception:  # noqa: BLE001 — versioning must not break publish/deploy
        logger.warning(
            "versions: failed to promote draft→published for pocket %s — "
            "deploy proceeds, published version pointer skipped",
            pocket_id,
            exc_info=True,
        )


def _canonical_plan_tier(stored: str | None) -> str:
    """A stored ``Site.plan_tier`` under the name the catalog uses TODAY.

    Documents written before the 2026-08-22 rekey hold basic/pro/business. Every
    client matches this value against the keys served by ``GET /billing/site-plans``
    — to badge the current plan card, to decide what an upgrade costs — and the old
    names are not in that list, so shipping the raw string makes a paying site look
    like it is on no plan at all.

    Falls back to the raw value for anything the catalog does not know, and to ""
    for absent. Not to the floor: reporting a site as free because its tier string
    is unrecognised is a confident wrong answer, while the odd string at least
    tells whoever is reading a support ticket what is actually on the document.

    A module-level function rather than an inline expression because both the
    response mapper and the emitted ``SitePublished`` payload need the same answer,
    and an event that disagrees with the response it accompanies is the kind of
    drift nothing catches.
    """
    if not stored:
        return ""
    from pocketpaw_ee.cloud.billing import site_plans as _site_plans

    return _site_plans.canonical_site_tier_key(stored) or stored


def _to_response(
    doc: _SiteDoc,
    pattern: str = "",
    engine: str = "",
    capabilities: dict[str, bool] | None = None,
) -> SiteResponse:
    deployed_at = getattr(doc, "deployed_at", None)
    created_at = getattr(doc, "createdAt", None)
    return SiteResponse(
        id=str(doc.id),
        pocket_id=doc.pocket_id,
        name=doc.name,
        # Populated HERE and not only declared on the DTO. SG-9i shipped
        # ``build_status`` / ``build_job_id`` on the response with nothing ever
        # passing them, so every site read the field default forever; this builds
        # the DTO field by field, which is exactly how that gap survived review.
        description=getattr(doc, "description", "") or "",
        script_name=doc.script_name,
        deployed=doc.deployed,
        signed_key=doc.signed_key,
        url=doc.url,
        # VS-4: the address the site serves at, and the one it moves to next publish.
        slug=getattr(doc, "slug", None),
        slug_pending=getattr(doc, "slug_pending", None),
        # SE-2b: surface whether the site is editable (non-empty = carries the
        # edit-bridge) so the UI can show/hide the inline-edit affordance.
        builder_origin=getattr(doc, "builder_origin", ""),
        # P2b: ISO string of the last successful live deploy, or None before the
        # first deploy (pre-P2b rows read null via the getattr default).
        deployed_at=utc_iso(deployed_at),
        # When the row was made. The gallery orders by "most recent", and
        # ``deployed_at`` above is None for every draft — so without this the whole
        # draft half of a workspace had no ordering key and sorted alphabetically,
        # which put a site created a minute ago below one created last month. Read
        # via getattr for the same reason deployed_at is: a doc that predates the
        # field reads None rather than raising.
        created_at=utc_iso(created_at),
        # DS-1a: the source pocket's authoring pattern ("dynamic" | "landing" |
        # ...), resolved by the caller from Pocket.pattern (it lives on the pocket,
        # not the Site). "" when unset / unresolved so the gallery is empty-safe.
        pattern=pattern,
        # SR-9: the source pocket's authoring engine ("svelte" | "ripple"),
        # resolved by the caller from Pocket.engine (sibling of pattern above). ""
        # when unresolved, so the gallery's engine badge is empty-safe.
        engine=engine,
        # The site's edit/build flags (``engines.site_capabilities``), resolved by the
        # caller alongside ``engine``. None when the pocket was not resolved.
        capabilities=capabilities,
        # charge-first: the Dodo checkout link a PAID-tier publish returns, read
        # for a free/live publish and for any list/status read (those docs are
        # loaded from Mongo, where the PrivateAttr defaults to None).
        # The per-site billing state. Read straight off the doc — no extra query.
        # These were declared in the frontend and branched on, and never sent.
        #
        # ``plan_tier`` goes out under its CURRENT catalog name, not the raw
        # stored string. Documents written before the 2026-08-22 rekey hold
        # basic/pro/business, and the client matches this value against the keys
        # in ``GET /billing/site-plans`` to decide which card reads "Current". A
        # raw "pro" matches none of them, so a paying site's plan card would show
        # nothing selected while the entitlements endpoint — which resolves
        # through the catalog — reported "site" for the same site. Two endpoints
        # disagreeing about one site's plan is worse than either answer.
        #
        # An unrecognised value falls back to the raw string rather than to "" or
        # the floor: it is wrong either way, and the wrong value a human can read
        # is more useful to whoever gets the support ticket than a blank.
        plan_tier=_canonical_plan_tier(getattr(doc, "plan_tier", None)),
        subscription_status=getattr(doc, "subscription_status", None) or "none",
        renewal_date=utc_iso(getattr(doc, "renewal_date", None)),
        # What the current period has already been bought at, so the builder can
        # price a plan CHANGE correctly. Sent for every site, including free ones
        # (where it is 0), because the client subtracts against it unconditionally.
        period_paid_usd=int(getattr(doc, "period_paid_usd", 0) or 0),
        plan_cancels_at_period_end=bool(getattr(doc, "plan_cancels_at_period_end", False)),
        # VS-3: the owner's badge preference. getattr-defaulted True so a row that
        # predates the field reads the model default rather than raising.
        badge_hidden=bool(getattr(doc, "badge_hidden", True)),
        ai_training_allowed=bool(getattr(doc, "ai_training_allowed", False)),
        # DP0-4: the dynamic-site provision state (persisted) + the id of the job a
        # dynamic publish just enqueued (transient ``_provision_job_id`` PrivateAttr,
        # None for a static publish / any DB-loaded doc / a single-flight no-op).
        provision_status=getattr(doc, "provision_status", "none"),
        provision_job_id=getattr(doc, "_provision_job_id", None),
        # SI-4: the persisted import summary for an imported site; None for every
        # non-imported site (empty dict on the doc reads as None on the wire).
        import_report=getattr(doc, "import_report", None) or None,
        # SC-1: the screenshot of the site's live page the gallery card renders.
        # None until a capture lands (empty string on the doc, and every pre-SC-1
        # row via the getattr default, read as None on the wire).
        preview_image_url=getattr(doc, "preview_image_url", "") or None,
        # 2026-09-02: the site's own icon for the card's mark chip, as a data: URI.
        # None until a lookup lands (empty string on the doc, and every row that
        # predates the field via the getattr default, read as None on the wire) and
        # whenever the site declares no icon — the card falls back to the globe.
        favicon_url=getattr(doc, "favicon_url", "") or None,
        # A connected (foreign-origin) site — see SiteResponse.foreign_origin.
        foreign_origin=bool(getattr(doc, "foreign_origin", False)),
        allowed_origins=list(getattr(doc, "allowed_origins", None) or []),
        # The connected site's own page title; "" on every row that predates it.
        origin_title=getattr(doc, "origin_title", "") or "",
        # SL-3: the build lane's state, straight off the persisted row. These three
        # were declared on the DTO by SG-9i and never populated here, so every
        # response carried the DEFAULTS — ``build_status`` frozen at "none" no matter
        # what the row said. A client polling a build therefore watched a field that
        # could not change, which is indistinguishable from a build that never starts.
        #
        # Read with ``getattr`` defaults like every field above, so a pre-SG-9i row
        # reads as "no build" rather than raising.
        #
        # ``build_status`` is passed through VERBATIM — never normalised against a
        # known set. The wire's contract is that a client treats an unrecognised status
        # as in-progress, and mapping an unknown value to "none" here would break that
        # from the server side: it would tell a client "nothing is building" about a
        # build that is running under a status this deploy predates.
        build_status=getattr(doc, "build_status", "none"),
        build_reason=getattr(doc, "build_reason", None),
        build_job_id=getattr(doc, "build_job_id", None),
    )


async def require_sites_plan(workspace_id: str) -> None:
    """Raise cloud Forbidden('plan.feature_denied') unless the workspace's plan
    includes the Sites ("sites") feature.

    The shared plan gate for the in-process site write paths (publish + the
    create MCP handlers). Reads the plan with the SAME source of truth
    (``workspace_service.get_workspace_plan``) and the SAME feature table
    (``guards.abac.PLAN_FEATURES``) as the HTTP ``require_plan_feature("sites")``
    dependency, so a denied caller is denied identically whether it arrives
    over REST or through the chat agent. A missing workspace surfaces as NotFound
    (mirroring the HTTP gate), and the error message names the minimum plan that
    unlocks Sites. Imports are local to keep the sites service importable without
    eagerly pulling the cloud workspace/guards modules."""
    from pocketpaw_ee.cloud.workspace import service as workspace_service
    from pocketpaw_ee.guards.abac import PLAN_FEATURES

    plan = await workspace_service.get_workspace_plan(workspace_id)
    if plan is None:
        raise NotFound("workspace", workspace_id)
    if _SITES_PLAN_FEATURE not in PLAN_FEATURES.get(plan, set()):
        # Name the minimum plan that unlocks the feature, like the HTTP gate.
        # Walks the consumer ladder cheapest-first. Every tier carries ``sites``
        # today, so only a plan string outside PLAN_FEATURES lands here.
        needed = next(
            (
                p
                for p in ("free", "go", "pro", "pro_max", "enterprise")
                if _SITES_PLAN_FEATURE in PLAN_FEATURES.get(p, set())
            ),
            "go",
        )
        raise Forbidden(
            "plan.feature_denied",
            f"Sites requires the {needed.capitalize()} plan. Upgrade under "
            "Settings → Billing, or switch to a workspace that has it.",
        )


async def _emit_site_created(doc: _SiteDoc) -> None:
    """Publish ``SiteCreated`` for a freshly minted DRAFT Site doc.

    Deliberately UNGUARDED — the caller owns the try/except, so patching this in a
    test exercises that guard rather than replacing it. Lazy imports keep the sites
    service free of a hard cloud-realtime dependency, matching ``publish_pocket``.
    """
    from pocketpaw_ee.cloud._core.realtime.emit import emit
    from pocketpaw_ee.cloud._core.realtime.events import SiteCreated

    await emit(
        SiteCreated(
            data={
                "workspace_id": doc.workspace,
                "site_id": str(doc.id),
                "pocket_id": doc.pocket_id,
                "owner": doc.owner,
                # Always False on a fresh draft. Sent anyway so a listener can tell a
                # draft from a publish off the payload alone, with no second read.
                "deployed": False,
            }
        )
    )


async def create_draft_site(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    name: str = "",
    generation_session_id: str | None = None,
) -> _SiteDoc:
    """Mint the DRAFT Site doc for a freshly created site pocket so it lists in the
    /sites gallery BEFORE it is ever published (fix/sites-draft-visible).

    Draft-first create (pocketpaw#1744) persists a site POCKET but no Site doc — Site
    docs were only minted at PUBLISH — so a draft appeared in neither the gallery's
    All nor its Draft filter (``list_for_workspace`` reads Site docs, and a draft had
    none). This mints ONE canonical Site doc in a NOT-YET-DEPLOYED state so the draft
    lists naturally and reads as a draft everywhere (``pocket_status`` and the card
    badge key on ``deployed``, not on doc-existence — BP-2), while a plain create still
    does NOT deploy.

    Dedupe invariant (PERF-1/PERF-2): the doc is keyed on the SAME stable
    ``_id = _live_object_id(workspace_id, pocket_id)`` that ``publish`` upserts, so a
    later publish FINDS this draft and flips it in place (``deployed=True`` + url)
    instead of minting a second doc — exactly ONE Site doc per pocket across
    create → publish. IDEMPOTENT: if a Site doc already exists for the pocket (this
    draft on a duplicate create, or an already-published/live one), it is returned
    UNCHANGED — the mint never clobbers a live doc back to draft and never duplicates.

    NOT a deploy and NOT a billing event: a draft never builds, never contacts
    Cloudflare, and never opens a checkout / Dodo subscription (only ``publish`` does).
    It seeds the SAME capture defaults ``publish``'s first-insert seeds — a minted
    ``signed_key``, ``allowed_origins``, ``event_mapping`` — so when publish later takes
    the UPDATE branch over this draft (which preserves those fields), the built page's
    ``captureSignedKey`` matches the persisted doc and lead capture works on the first
    publish. ``publish`` reuses a stored non-empty ``signed_key``, so minting one here is
    what keeps the built key and the doc in sync (the same invariant
    ``test_republish_reuses_signed_key`` pins for a re-publish).

    REALTIME (fix/sites-draft-realtime): a FRESH mint emits ``SiteCreated`` so an
    already-open gallery gains the card on its own. This used to carry a
    ``# no-event`` opt-out reasoning that nothing downstream keys on a draft doc —
    true of the search index and soul memory, but the gallery is a listener too, and
    it was left with no signal at all. The per-run ``pocket_created`` SSE does not
    cover this: it reaches only the tab that owns that chat stream, so a draft
    created from /chat, a second tab, a teammate's session, or a zip/url import was
    invisible until someone pressed Refresh. The emit sits AFTER the idempotent early
    return above, so it fires once per real insert — a repeat create, or one against
    an already-live doc, stays silent.

    ``generation_session_id``: passed ONLY by the agent create tools' shared mint,
    with the chat session the creating run lives in. A fresh mint then starts as
    ``generation="generating"`` (see ``sites.generation``); every other caller
    (import, remix, the pockets path) leaves it None, and a repeat create never
    restamps an existing doc.
    """
    # Resolved, not derived: a TRANSFERRED site keeps the id it was minted with,
    # so a create against a moved pocket finds the real row instead of minting a
    # second one beside it. Identical to the derivation for every other site.
    oid = await _resolve_live_site_oid(workspace_id, pocket_id)
    # Idempotent + dedupe-safe: never mint a second doc for a pocket, and never reset
    # an already-published/live doc back to draft. If a doc already exists (this draft
    # on a repeat create, or a live one), return it untouched.
    existing = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
    if existing is not None:
        return existing

    doc = _SiteDoc(
        id=oid,
        workspace=workspace_id,
        pocket_id=pocket_id,
        owner=user_id,
        name=name.strip() if name else "",
        # Not deployed yet — a plain create stops at the draft. publish stamps
        # script_name (== the stable id) / url / deployed_at when it goes live.
        script_name="",
        deployed=False,
        url="",
        builder_origin="",
        # Seed the capture config publish's first-insert seeds so a first publish
        # (which finds this draft and takes the UPDATE branch, preserving these
        # fields) keeps a working signed_key + lead mapping. Minting the key here is
        # also what publish reuses, so the built captureSignedKey matches the doc.
        signed_key=f"site_key_{secrets.token_urlsafe(24)}",
        allowed_origins=_default_allowed_origins(),
        event_mapping=_DEFAULT_EVENT_MAPPING,
        # Only the agent create tools pass a session: the run in it is still
        # building this site. Read by the list / status reads alone.
        generation="generating" if generation_session_id else None,
        generation_session_id=generation_session_id or None,
    )
    await doc.insert()
    # The gallery IS a downstream listener, and a draft is the moment its card
    # appears — so this emits, where it used to carry a ``# no-event`` opt-out.
    # Guarded like every other post-insert side effect below: the Site doc is the
    # primary contract, and a realtime failure must never cost the user the site
    # they just asked for. ``emit`` already swallows publish errors; this also
    # catches the "no bus initialised" AssertionError, so a create that runs outside
    # a booted cloud (a script, a test tree without the bus fixture) still succeeds.
    try:
        await _emit_site_created(doc)
    except Exception:  # noqa: BLE001
        logger.warning(
            "create_draft_site: site.created emit failed (non-fatal) for pocket %s",
            pocket_id,
            exc_info=True,
        )
    # SC-2: this is the moment the draft becomes a card in the gallery, so it is the
    # moment to try to give that card a picture. A draft has no url, so the capture
    # shoots its MARKUP instead. Only on a fresh mint — the idempotent early return
    # above means a repeat create never re-shoots, and a live doc never gets a draft
    # picture. Wrapped like every other publish-tail side effect: a create must not
    # fail because a thumbnail could not be taken.
    _schedule_draft_screenshot(doc)
    return doc


def _normalize_origin_hosts(origins: list[str]) -> list[str]:
    """Reduce a list of origins to the bare, lowercased HOSTS ``origin_allowed``
    matches against (T1). ``origin_allowed`` strips scheme/port/path off the
    INBOUND ``Origin`` header and then tests bare-host membership in the stored
    list, so the stored list must itself be bare hosts — otherwise a caller who
    passes ``https://brewco.com:443`` would store a value the runtime match can
    never hit. Dedupes, preserves order, drops empties."""
    hosts: list[str] = []
    for origin in origins:
        host = origin.strip().lower()
        if "://" in host:
            host = host.split("://", 1)[1]
        host = host.split("/", 1)[0].split(":", 1)[0]
        if host and host not in hosts:
            hosts.append(host)
    return hosts


async def _discard_unpaid_foreign_site(site: _SiteDoc) -> None:
    """Remove a just-inserted foreign Site whose charge did not go through.

    A plain delete and deliberately NOT ``delete_cascade``: this row is seconds
    old and nothing has been built from it — no Worker, no hostname, no lead, no
    emitted event, no ledger entry (the debit is what failed). The cascade exists
    to unwind a LIVE site and would be the wrong tool and the slower one.

    Swallows its own failure, and only its own. The caller re-raises the charge
    error, which is the one the buyer needs to see; a delete that also failed would
    otherwise replace a clear "your wallet is short" with a Mongo error. What is
    left behind in that case is an unpaid row with ``subscription_status="none"``,
    which holds no paid capability — so the log line is for an operator, not an
    incident.
    """
    try:
        await site.delete()
    except Exception:  # noqa: BLE001
        logger.exception(
            "sites.mint_foreign: could not delete site %s after its charge failed — "
            "it is left UNPAID (subscription_status=none) and holds no paid "
            "capability, but it should be removed by hand",
            str(site.id),
        )


async def mint_foreign_site(
    *,
    workspace_id: str,
    pocket_id: str,
    owner: str,
    allowed_origins: list[str],
    name: str = "",
    scopes: list[str] | None = None,
) -> _SiteDoc:
    """BUY a Paw Bar concierge for a FOREIGN origin — a site PocketPaw does not host.

    A normal Site is created by ``publish`` for a pocket we render into a Worker.
    A foreign concierge instead embeds on a page the customer already owns (a
    Squarespace site, a hand-rolled marketing page). There is no Worker to deploy,
    so this mints a Site with ``script_name=""``, ``deployed=False`` and
    ``foreign_origin=True``, carrying the world-visible ``signed_key``, the
    ``allowed_origins`` the embed is valid from and the ``scopes`` a resolved
    request may exercise. It is resolved by that key, never by ``script_name``
    (``auth.site_keys.resolve_site_key``), so the empty script name is fine.

    IT IS A PURCHASE, AND THAT IS THE WHOLE POINT. The concierge is sold on the
    ``staff`` rung and nothing else grants it: ``concierge_entitled`` is
    ``tier.sells_concierge`` AND an active subscription. A row minted without both
    halves resolves to the free floor, and every visitor's first message is
    answered with a 403 by the key resolver — which is exactly what this primitive
    did for as long as it had no caller. So the mint stamps the tier, debits a
    month from the workspace credit wallet, and only then activates.

    ORDER, and each step's failure mode:

      1. Refuse a pocket the caller cannot access OR that belongs to another
         workspace, then refuse an origin this workspace has not PROVED it
         controls — or proved more than 30 days ago. All before any write: minting
         on someone else's domain is how a concierge becomes a crawler-for-hire,
         and minting on someone else's POCKET is how it becomes a reader of their
         knowledge.
      2. Insert the row UNPAID — tier stamped, subscription ``none``. It confers
         nothing; it exists so the debit has a stable ``site_id`` to key on.
      3. CHARGE. A refusal (a short wallet raises ``InsufficientCredits``, 402)
         DELETES the row and re-raises. Nothing may leave a paid tier with no money
         behind it, which is the state removing the gateway set out to end.
      4. Only then stamp the renewal + the period's price and flip the
         subscription ACTIVE, through the same ``_mark_subscription_active`` the
         hosted path uses.

    ON THE CREDITS RAIL, WITH NO PLAN SLOT. ``billing_rail`` is set explicitly so
    the monthly sweep finds it and the Dodo add-on cart does not; it is NOT the
    plan rail, so ``plan_site_slots`` does not count it and
    ``reconcile_plan_carried_sites`` never releases it. The sweep re-charges it
    without deploying anything — see ``foreign_origin`` on the model for how it
    tells this undeployed row apart from a broken one.

    A VERIFIED ORIGIN IS A FACT WITH A DATE, not a permanent license. Ownership
    records ``verified_at`` and expires nothing, because how long a proof stays
    good belongs to the feature acting on it. This feature's answer is the CRAWL's
    (``foreign_grounding.VERIFICATION_MAX_AGE``, 30 days), asked here rather than
    restated, so a month is never sold against a proof the first grounding run
    would refuse.

    IT ALWAYS TRIES TO MINT, AND CALLERS MUST NOT USE IT DIRECTLY. It has no
    resolve step: it buys a month every time it runs to completion.
    ``bind_foreign_concierge`` is the resolve-or-buy layer over this, and it is
    the entry point. Neither creates a concierge: that is the owner's explicit
    ``POST /paw-bar/admin/site/{id}/concierge`` (CR-12).

    A SECOND CALL FOR THE SAME POCKET NOW FAILS RATHER THAN CHARGING. The id is
    derived (``_foreign_object_id``), so the insert below hits the primary key and
    raises ``DuplicateKeyError`` — before the debit, so no money moves. That is
    the cross-process guard, and it is deliberately the PRIMARY key rather than a
    declared index: ``_id`` is enforced by every MongoDB, on every deployment,
    with nothing to migrate. The salt keeps it clear of ``_live_object_id``, so a
    foreign row still cannot collide with the published Worker doc for the same
    pocket. Callers handle the conflict by adopting the winner; see
    ``bind_foreign_concierge``.

    Args:
        workspace_id: Owning tenant, and the tenant whose wallet is debited.
        pocket_id: The pocket the concierge is grounded in (drives the KB scope
            ``pocket:<pocket_id>`` downstream).
        owner: The acting user. Recorded as the Site's ``owner``, used as the
            identity for the pocket ownership check, and attributed on the ledger
            row — so it must be a user who can access ``pocket_id``.
        allowed_origins: Origins the embed is valid from; normalized to bare hosts.
            EVERY one must already be verified for this workspace.
        name: Optional display name.
        scopes: Optional override of what the key may do; defaults to the Site
            model's concierge baseline when omitted.

    Returns:
        The inserted, PAID, active ``Site`` doc carrying its freshly-minted
        ``signed_key`` so the caller can hand the embed snippet back to the owner.

    Raises:
        Forbidden: ``pocket.access_denied`` when ``owner`` cannot access
            ``pocket_id`` or when that pocket belongs to another workspace;
            ``sites.origin_unverified`` when the workspace has not
            proved it controls one of ``allowed_origins``;
            ``sites.origin_verification_stale`` when it did, over 30 days ago.
        NotFound: when ``pocket_id`` does not exist.
        ValidationError: ``sites.origin_required`` when no usable origin is given.
        InsufficientCredits: (402) when the wallet cannot cover the month. No Site
            survives it.
    """
    from pocketpaw_ee.cloud.billing import service as billing_service
    from pocketpaw_ee.cloud.billing import site_plans
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.sites import foreign_grounding, ownership

    # Ownership gate — the SAME check every other pocket-touching path in this
    # service runs (see ``publish_pocket`` → ``pockets_service.get``). Run it BEFORE
    # minting the key / inserting the doc so a denied caller leaves no orphan Site
    # behind. It raises NotFound when the pocket is missing and
    # Forbidden("pocket.access_denied") when the caller cannot read it.
    #
    # IT IS NOT A TENANCY GATE, WHICH IS THE OTHER HALF. Its refusal reads
    # ``... and pocket.visibility == "private"``, so it denies a PRIVATE pocket
    # only — and the model's default is "workspace" (``cloud.models.pocket``), a
    # value that check never scopes to the SAME workspace. Left at one call, a
    # member of tenant A could mint a concierge against a default-visibility pocket
    # in tenant B. The read direction is the worse one: a concierge run is locked to
    # ``pocket:<pocket_id>`` taken off THIS row, so A's public bar would answer
    # ANONYMOUS visitors out of B's knowledge, and grounding would write into B's
    # scope on every sync.
    #
    # FIXED HERE RATHER THAN THERE. ``pockets_service.get``'s permissiveness is
    # deliberate and shared by many callers; narrowing it is a far larger decision
    # than this row. What is particular to a foreign mint is that it turns a pocket
    # into a PUBLIC, ANONYMOUS read surface, so it wants the same strict
    # (workspace, pocket) scope ``foreign_site_for_pocket`` already applies on the
    # way back out.
    #
    # FAIL-CLOSED, off the ``workspace`` key the wire dict carries
    # (``cloud.pockets.dto.pocket_to_wire_dict``). A missing or empty value refuses:
    # "this pocket did not say whose it is" is not a tenancy proof.
    #
    # THE SAME CODE AS THE ACCESS DENIAL, on purpose. A distinct code would confirm
    # to whoever guessed the id that the pocket is real and lives somewhere else,
    # which is an existence oracle the private-pocket refusal does not give away.
    pocket = await pockets_service.get(pocket_id, owner)
    if str(pocket.get("workspace") or "") != str(workspace_id):
        raise Forbidden(
            "pocket.access_denied",
            "You do not have access to this pocket",
        )

    hosts = _normalize_origin_hosts(allowed_origins)
    if not hosts:
        # ``origin_allowed`` fails closed on an empty list, so a site minted with no
        # usable origin could never serve its concierge anywhere — and it would
        # still have been charged for. Refuse before the money moves.
        raise ValidationError(
            "sites.origin_required",
            "A foreign concierge needs at least one origin to embed on.",
        )

    # PROOF OF CONTROL, PER ORIGIN, BEFORE ANY ROW EXISTS. Every host on the
    # allowlist is a host this concierge will answer on and a host whose pages the
    # grounding crawl fetches. An unverified one is someone naming a third party's
    # domain, so ALL of them must be proved rather than any of them: a single
    # unproved entry on an otherwise legitimate list is still a live embed on a
    # domain that is not the buyer's.
    #
    # AND THE PROOF MUST STILL BE FRESH, asked of the rule the CRAWL already owns
    # (``foreign_grounding.VERIFICATION_MAX_AGE`` — 30 days, argued there) rather
    # than a second number invented here. Without this the bind sells a concierge
    # on a proof its first grounding run then refuses: the buyer pays for a bar
    # that can never learn anything about the site it sits on, and nothing in the
    # purchase says why.
    #
    # TWO ARMS, TWO CODES, AND THEY MASK EACH OTHER. "Never proved" and "proved
    # too long ago" are different instructions to the owner, so they are different
    # codes. Delete the first arm and the second refuses in its place —
    # ``verification_is_fresh(None)`` is False — which means a test asserting only
    # the status is green against a deleted gate. Assert the code.
    for host in hosts:
        record = await ownership.verified_origin_record(workspace_id, host)
        if record is None:
            raise Forbidden(
                "sites.origin_unverified",
                f"This workspace has not proved that it controls '{host}'. "
                "Verify the domain first, then mint the concierge.",
            )
        if not foreign_grounding.verification_is_fresh(record):
            raise Forbidden(
                "sites.origin_verification_stale",
                f"The proof that this workspace controls '{host}' is more than "
                f"{foreign_grounding.VERIFICATION_MAX_AGE.days} days old. Verify "
                "the domain again, then mint the concierge.",
            )

    # The rung, and its price, read from the catalog rather than written here — the
    # ladder is allowed to re-price without this file changing. The guard is not
    # ceremony: if the rung ever stops selling the concierge or loses its price,
    # minting would charge nothing, or charge for a capability the resolver then
    # refuses, and a loud 422 beats either.
    tier = site_plans.site_scoped_tier(_FOREIGN_CONCIERGE_TIER_KEY)
    if tier is None or not tier.sells_concierge or tier.monthly_price_usd <= 0:
        raise ValidationError(
            "sites.foreign_concierge_unsellable",
            f"Site tier '{_FOREIGN_CONCIERGE_TIER_KEY}' does not sell a priced concierge.",
        )

    site = _SiteDoc(
        # DERIVED, not minted. The primary key is the cross-process guard against
        # one pocket buying two concierges: a duplicate bind fails HERE, at the
        # insert below, which is before the debit — so a loser never charges.
        id=_foreign_object_id(workspace_id, pocket_id),
        workspace=workspace_id,
        pocket_id=pocket_id,
        owner=owner,
        name=name,
        script_name="",
        deployed=False,
        url="",
        # The row is what makes this site chargeable-but-not-yet-paid: the tier and
        # the rail are stamped now (the debit's idempotency key is built from the
        # id this insert mints), while ``subscription_status`` stays at its "none"
        # default until the money has actually moved. ``concierge_entitled`` is the
        # AND of the two, so between here and the charge the row confers nothing.
        plan_tier=tier.key,
        billing_rail=_CREDITS_RAIL,
        foreign_origin=True,
        allowed_origins=hosts,
        signed_key=f"site_key_{secrets.token_urlsafe(24)}",
    )
    # Only override the model's default scope set when the caller asked to narrow
    # it, so the default stays the single source of truth.
    if scopes is not None:
        site.scopes = scopes
    await site.insert()

    period_start = datetime.now(UTC)
    try:
        await billing_service.charge_site_plan_credits(
            workspace_id=workspace_id,
            site_id=str(site.id),
            tier_key=tier.key,
            amount_usd=tier.monthly_price_usd,
            period_start=period_start,
            member_id=owner,
        )
    except Exception:
        # FAIL CLOSED. Anything that stops the debit — a short wallet, a ledger
        # error — must leave NO Site behind, because a row on a paid tier that
        # nobody paid for is precisely the state this rail exists to make
        # impossible, and here it would be indistinguishable from a real purchase.
        await _discard_unpaid_foreign_site(site)
        raise

    # The month is bought, so the row may now say so. All three fields ride the one
    # save inside ``_mark_subscription_active``: the renewal date the monthly sweep
    # selects on, the price this period has been paid (what a later tier change
    # prices against, so an upgrade does not charge a second full month), and the
    # status flip itself, which is the half of ``concierge_entitled`` nothing else
    # sets. ``period_start`` rather than a second ``now()`` — the date the wallet
    # was charged for is the date the next month is due from.
    _stamp_next_renewal(site, at=period_start)
    site.period_paid_usd = int(tier.monthly_price_usd)
    await _mark_subscription_active(site)

    logger.info(
        "sites.mint_foreign: site %s minted for workspace %s on %s ($%s/month from "
        "the credit wallet), origins=%s",
        str(site.id),
        workspace_id,
        tier.key,
        tier.monthly_price_usd,
        hosts,
    )
    return site


# ---------------------------------------------------------------------------
# Foreign concierge BINDING — one canonical concierge per pocket.
#
# ``mint_foreign_site`` is the always-mints primitive: every call inserts a fresh
# row and BUYS a month. That is correct for a primitive and wrong for a caller,
# because a repeat bind of the same pocket would then be a second concierge and a
# SECOND month. ``bind_foreign_concierge`` is the resolve-or-buy layer over it,
# and it is the function a router or a tool should reach for.
#
# ONE ROW IS WHAT MAKES ONE CHARGE. The wallet debit is keyed
# ``site_plan:<site_id>:<tier>:<date>`` (``billing.site_plan_debit_key``), so
# deduping the ROW is what dedupes the MONEY — there is no second idempotency
# mechanism to keep in step with this one. A bind that resolves an existing row
# does not re-charge at all; it must not, because that key carries the DATE and a
# re-charge on a later calendar day would go through.
#
# THE FOREIGN ROW IS FOUND BY ``foreign_origin``, NEVER BY THE CANONICAL
# RESOLVER. ``canonical_site_for_pocket`` answers "which published site is this
# pocket's live one" and would hand back the Worker doc when a pocket has both.
# Binding would then read that row's key, and a rotate would invalidate the embed
# of a site somebody is actually serving. The two rows coexist on purpose, and
# this lookup is the boundary between them.
#
# IDS STAY RANDOM. ``mint_foreign_site`` deliberately does not derive its id from
# (workspace, pocket) the way a published site does, so a foreign row can never
# collide with or overwrite a real Worker doc. Dedupe therefore has to come from
# a LOOKUP rather than from the id, which is what everything above is.
#
# TWO GUARDS, AND THEY PREVENT DIFFERENT THINGS. Read them as a pair or one of
# them looks redundant and gets deleted.
#
#   * THE PRIMARY KEY stops the DOUBLE CHARGE, across processes. The foreign row
#     is inserted at a DERIVED id (``_foreign_object_id``), so a second bind for
#     the same pocket loses at the insert — which in ``mint_foreign_site`` is
#     before the debit, so the loser never charges. This is the real dedupe, and
#     it holds between API workers, pods and machines. It is the primary key
#     rather than a declared partial index because mongomock ignores
#     ``partialFilterExpression`` and would enforce uniqueness on EVERY site row,
#     while ``_id`` is enforced natively by both the real driver and the double.
#
#   * ``_foreign_bind_lock`` stops a loser ADOPTING A ROW THE WINNER IS ABOUT TO
#     DELETE. The winner inserts, then charges; a charge that fails deletes the
#     row (``_discard_unpaid_foreign_site``). In between, an unserialised loser
#     catches the primary-key conflict, re-reads, and adopts a row that is one
#     step from being removed — so it returns a PHANTOM concierge: a Site its
#     caller was handed, that is not in the collection, that nobody was charged
#     for, carrying an embed key the resolver will never find. Measured with the
#     lock removed: outcomes ``['InsufficientCredits', 'Site']`` and that Site
#     absent from the collection. With the lock both callers fail honestly.
#
#     It serialises per (workspace, pocket) inside ONE interpreter and does not
#     span processes, so the phantom is still reachable across workers. It is not
#     a money error in either case (no charge happens on that path), which is why
#     the primary key above carries the billing guarantee and this carries the
#     consistency one.
#
# ONE CONSEQUENCE OF KEEPING BOTH, SAID OUT LOUD: with the lock in place the
# ``except DuplicateKeyError`` recovery below is unreachable IN-PROCESS, so the
# concurrency tests cannot exercise it. It is covered instead by two tests that
# drive the conflict directly through the mint seam. A branch that only a second
# process can reach still needs a test; it just cannot be a race test.
# ---------------------------------------------------------------------------

# One lock per (workspace, pocket). Never evicted: a deployment holds one entry
# per pocket ever bound, which is bounded by the tenant's pocket count and far
# below anything worth an eviction policy (the same shape as the admin-proposal
# executor's per-action locks).
_FOREIGN_BIND_LOCKS: dict[str, asyncio.Lock] = {}


def _foreign_bind_lock(workspace_id: str, pocket_id: str) -> asyncio.Lock:
    """The bind mutex for one (workspace, pocket).

    NOT the dedupe mechanism — the derived ``_id`` is (see the section header).
    What this prevents is a PHANTOM: the winner inserts, its charge fails, and it
    deletes the row; an unserialised loser catches the primary-key conflict in
    that window, re-reads, and adopts a row that is about to vanish. Its caller
    is handed a concierge that is not in the collection and was never paid for.
    Holding the mutex across the whole mint means the loser either sees a
    finished purchase or sees nothing and mints for itself.

    Keyed on both halves so two tenants binding pockets that happen to share an
    id never serialise against each other. Created on first use; there is no
    await between the lookup and the insert, so this is race-free without a lock
    of its own.
    """
    key = f"{workspace_id}:{pocket_id}"
    lock = _FOREIGN_BIND_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _FOREIGN_BIND_LOCKS[key] = lock
    return lock


async def foreign_site_for_pocket(workspace_id: str, pocket_id: str) -> _SiteDoc | None:
    """The one FOREIGN concierge row for (workspace, pocket), or ``None``.

    Filtered on ``foreign_origin`` so a PUBLISHED site for the same pocket is
    never returned — see the section header for why conflating the two would let
    a rotate invalidate a live site's embed key.

    Oldest ``_id`` wins when several exist. Rows minted before this slice landed
    (when every call was a fresh mint) can leave a pocket with more than one, and
    an arbitrary pick would make the SAME pocket resolve to different keys on
    different reads. Oldest-first also means the row the customer was first given
    a snippet for is the one that keeps working.
    """
    if not workspace_id or not pocket_id:
        return None
    docs = (
        await _SiteDoc.find(
            {"workspace": workspace_id, "pocket_id": pocket_id, "foreign_origin": True}
        )
        .sort("_id")
        .to_list()
    )
    return docs[0] if docs else None


async def bind_foreign_concierge(
    *,
    workspace_id: str,
    pocket_id: str,
    owner: str,
    allowed_origins: list[str],
    name: str = "",
    scopes: list[str] | None = None,
) -> _SiteDoc:
    """Resolve-or-buy the ONE foreign concierge for (workspace, pocket).

    The first call mints and charges through ``mint_foreign_site``; every call
    after it returns that same row and charges NOTHING. This is the entry point
    callers want — the mint is a primitive that buys a month unconditionally, so
    a UI that called it on every "connect" click would bill per click.

    NEITHER PATH CREATES A CONCIERGE (CR-12, captain rule). Both used to run the
    provisioning funnel and mint an agent; now a bought connection is just that,
    and its owner creates the concierge explicitly afterwards
    (``POST /paw-bar/admin/site/{id}/concierge``). Until then the row carries no
    ``concierge_created_at`` and every public seam treats it as off.

    The gates are INHERITED, not re-implemented: a pocket the caller cannot
    access, a pocket belonging to another workspace, and an origin the workspace
    has not proved it controls are all refused inside the mint, before any row or
    debit exists. A refused bind leaves nothing behind, exactly as a refused mint
    does. The resolve half inherits the TENANCY half for free —
    ``foreign_site_for_pocket`` is scoped to (workspace, pocket), so another
    tenant's pocket id resolves to nothing and falls through to the mint's
    refusal — but it asks the ACCESS question itself, because returning an
    existing row hands back a ``signed_key`` without ever reaching the mint.

    ``allowed_origins`` / ``name`` / ``scopes`` apply to the MINT only. An
    existing row is returned untouched: silently widening a live concierge's
    origin allowlist from a call that reads as "make sure this exists" is how a
    verified-origin gate gets walked around one bind at a time. Changing them is
    a deliberate edit, not a side effect of binding.

    Args:
        workspace_id: Owning tenant, and the wallet debited on a first bind.
        pocket_id: The pocket the concierge is grounded in.
        owner: The acting user; must be able to access ``pocket_id``.
        allowed_origins: Origins the embed is valid from (first bind only).
        name: Optional display name (first bind only).
        scopes: Optional scope override (first bind only).

    Returns:
        The single foreign ``Site`` doc for this pocket, paid and active.

    Raises:
        Whatever ``mint_foreign_site`` raises on a FIRST bind — Forbidden
        (``pocket.access_denied`` / ``sites.origin_unverified`` /
        ``sites.origin_verification_stale``), NotFound,
        ValidationError (``sites.origin_required``), InsufficientCredits.
    """
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    async with _foreign_bind_lock(workspace_id, pocket_id):
        existing = await foreign_site_for_pocket(workspace_id, pocket_id)
        if existing is not None:
            # THE RESOLVE ARM'S OWN POCKET GATE. The mint arm below inherits one;
            # this arm returns a row without ever reaching it, and that row carries
            # the ``signed_key``. ``foreign_site_for_pocket`` is scoped to
            # (workspace, pocket) so the tenancy half is already closed here — what
            # is missing is whether THIS caller may open the pocket, which for a
            # private one is a different question from being in the workspace.
            await pockets_service.get(pocket_id, owner)
            logger.info(
                "sites.bind_foreign: pocket %s in workspace %s already has concierge "
                "site %s - resolved, not re-bought",
                pocket_id,
                workspace_id,
                str(existing.id),
            )
            return existing

        minted = True
        try:
            site = await mint_foreign_site(
                workspace_id=workspace_id,
                pocket_id=pocket_id,
                owner=owner,
                allowed_origins=allowed_origins,
                name=name,
                scopes=scopes,
            )
        except DuplicateKeyError:
            # Lost the insert race to another PROCESS (in-process the lock above
            # makes this unreachable). No debit happened — the mint inserts before
            # it charges — so adopting the winner is simply correct.
            adopted = await foreign_site_for_pocket(workspace_id, pocket_id)
            if adopted is None:
                # The winner rolled back: its own charge failed and it deleted the
                # row (``_discard_unpaid_foreign_site``), freeing the id between
                # our conflict and our re-read. Nobody has a concierge and nobody
                # has been charged, so the buy is still owed. Once — a second
                # conflict here means a third party is minting in a loop, and a
                # retry loop on a path that spends money is worse than a 409.
                logger.info(
                    "sites.bind_foreign: lost the insert race for pocket %s then found "
                    "no winner (it rolled back); minting once more",
                    pocket_id,
                )
                site = await mint_foreign_site(
                    workspace_id=workspace_id,
                    pocket_id=pocket_id,
                    owner=owner,
                    allowed_origins=allowed_origins,
                    name=name,
                    scopes=scopes,
                )
            else:
                minted = False
                site = adopted
                logger.info(
                    "sites.bind_foreign: lost the insert race for pocket %s; adopted "
                    "site %s without charging",
                    pocket_id,
                    str(site.id),
                )

    if minted:
        # A connected site never deploys, so nothing else gives its card a title,
        # an icon and a picture. Background, never raises; the winner of a race
        # schedules its own, so an adopted row does not schedule a second.
        from pocketpaw_ee.sites import connected_card

        connected_card.schedule_connected_card(site)
    return site


async def rotate_foreign_concierge_key(*, workspace_id: str, pocket_id: str) -> _SiteDoc:
    """Retire this concierge's embed key and issue a new one.

    The ``signed_key`` is world-visible by design — it ships inside the snippet on
    a public page — so it leaks the way public things leak, and rotation is the
    only remedy. Afterwards the OLD key resolves to nothing
    (``auth.site_keys.resolve_site_key`` looks a key up directly), and the owner
    has to update the snippet on their page.

    Mints through ``Site.rotate_signed_key()`` rather than formatting a token
    here, so exactly one place knows what an embed key looks like.

    The row is otherwise untouched: same id, same tier, same subscription, same
    allowlist. A rotation is not a repurchase and must never read as one.

    Raises:
        NotFound: ``site`` — this pocket has no foreign concierge to rotate.
    """
    site = await foreign_site_for_pocket(workspace_id, pocket_id)
    if site is None:
        raise NotFound("site", f"foreign concierge for pocket {pocket_id}")
    site.rotate_signed_key()
    await site.save()
    logger.info(
        "sites.bind_foreign: rotated the embed key for site %s (workspace %s)",
        str(site.id),
        workspace_id,
    )
    return site


async def rebind_foreign_concierge(
    *,
    workspace_id: str,
    pocket_id: str,
    agent_id: str = "",
    widget_id: str = "",
    caller_is_admin: bool = False,
) -> str | None:
    """Point this concierge's bar at a different agent, leaving the row alone.

    ``agent_id`` names the replacement, and is tenancy-checked inside the funnel
    module before anything is written. It is REQUIRED: an empty one used to
    re-provision (clear the bind, mint the canonical agent), and a rebind that can
    mint an agent is a way to create a concierge nobody asked for (CR-12). The
    funnel module raises ``ValidationError`` for it.

    ``widget_id`` picks the bar explicitly when a pocket carries more than one;
    omitted, the pocket resolves it. The bar must belong to this site's pocket —
    enforced in the funnel module, since a widget lookup is workspace-scoped and
    an explicit id could otherwise name a colleague's published bar.

    ``caller_is_admin`` RELAXES ONE RULE AND NOTHING ELSE: a non-admin may only
    name an ``agent_id`` that already answers for a foreign concierge in this
    workspace. Defaults to False, so a caller that forgets to pass it gets the
    stricter path. See the block below for why the rule exists and why it is
    written as a refusal that can be loosened later.

    THE CREDENTIAL ROW IS NOT TOUCHED. Nothing here rewrites, deletes or re-mints
    the Site: the customer's embedded ``signed_key`` keeps resolving, the tier
    they bought stays bought, and the renewal date stays where it was. A rebind
    that stranded the row would silently turn a paid concierge into a 403 on the
    buyer's own live page.

    Returns the newly bound agent id, or ``None`` when there was no bar to bind.

    Raises:
        NotFound: ``site`` when the pocket has no foreign concierge; ``agent``
            when ``agent_id`` is not readable in this workspace.
        ValidationError: ``sites.agent_required`` when ``agent_id`` is empty.
        Forbidden: ``sites.agent_not_published`` when a non-admin names an agent
            that does not already front a foreign concierge here;
            ``sites.widget_pocket_mismatch`` when ``widget_id`` is another
            pocket's bar.
    """
    site = await foreign_site_for_pocket(workspace_id, pocket_id)
    if site is None:
        raise NotFound("site", f"foreign concierge for pocket {pocket_id}")

    from pocketpaw_ee.paw_bar.agent_provisioning import rebind_site_agent, widget_for_agent

    if agent_id and not caller_is_admin:
        # A PUBLIC CONCIERGE IS A PUBLISHING SURFACE. ``rebind_site_agent``'s own
        # gate asks whether the caller may READ this agent, and ``workspace``
        # visibility means every MEMBER may read every such agent in the tenant.
        # That is the wrong question here: a concierge run resolves
        # ``agent:<agent_id>``, so the agent named here answers ANONYMOUS visitors
        # on a public page. Pointing one at an agent that was never provisioned
        # for public answering publishes its knowledge, and "readable by members"
        # was never consent to that.
        #
        # The test is the BINDING, not the slug: an agent already fronting a
        # foreign concierge in this workspace has been published deliberately
        # once, so re-pointing another concierge at it changes nothing about who
        # can reach it.
        #
        # REVERSIBLE BY DESIGN. Loosening this later — a flag on the agent, an
        # explicit "may answer the public" opt-in — is safe. Tightening it after
        # customers have built on the loose behaviour is not, which is why the
        # refusal ships first and the escape hatch is a role rather than a
        # setting.
        holder = await widget_for_agent(agent_id, workspace_id)
        holder_site = (
            await foreign_site_for_pocket(workspace_id, str(getattr(holder, "pocket_id", "") or ""))
            if holder is not None
            else None
        )
        if holder_site is None:
            raise Forbidden(
                "sites.agent_not_published",
                "That agent does not answer for a foreign concierge yet. "
                "An admin can point a concierge at it.",
            )

    bound = await rebind_site_agent(site, workspace_id, agent_id=agent_id, widget_id=widget_id)
    logger.info(
        "sites.bind_foreign: rebound site %s to agent %s",
        str(site.id),
        bound or "<none>",
    )
    from pocketpaw_ee.sites import connected_card

    connected_card.schedule_connected_card(site)
    return bound


async def schedule_connected_cards_for_origin(workspace_id: str, host: str) -> int:
    """Refresh the card of every connected site in this workspace served on ``host``.

    Called after an origin is (re-)verified: a fresh proof is what lets the card
    refresh read the customer's page, so a site whose proof had gone stale picks up
    its title, icon and picture here. Returns how many were scheduled. Never raises
    to the caller's request: the verification already succeeded.
    """
    from pocketpaw_ee.sites import connected_card

    wanted = (host or "").strip().lower()
    if not workspace_id or not wanted:
        return 0
    try:
        docs = await _SiteDoc.find({"workspace": workspace_id, "foreign_origin": True}).to_list()
    except Exception:  # noqa: BLE001
        logger.warning("sites.connected_card: could not list connected sites", exc_info=True)
        return 0
    count = 0
    for doc in docs:
        hosts = {str(h).strip().lower() for h in (getattr(doc, "allowed_origins", None) or [])}
        if wanted in hosts:
            connected_card.schedule_connected_card(doc)
            count += 1
    return count


async def publish(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    ripple_spec: dict[str, Any] | None = None,
    theme: dict[str, Any],
    name: str = "",
    engine: str = "ripple",
    source: dict[str, str] | None = None,
    assets: dict[str, str] | None = None,
    pattern: str | None = None,
    builder_origin: str | None = None,
    keeps_client_bundle: bool = False,
    preview: bool = False,
    confirm_destructive_migrations: bool | list[str] = False,
    confirm_do_data_loss: list[str] | None = None,
    # The publish gate found no stored build to read: check the build made here.
    gate_built_output: bool = False,
    _generator: GeneratorClient | None = None,
    _cloudflare: Any | None = None,
    _bundle_reader: Callable[[str], bytes] = _default_bundle_reader,
    _local_deploy: Callable[[str, str], str] | None = None,
    _workers_deploy: Callable[[str, str], Any] | None = None,
) -> _SiteDoc:
    """Generate, smoke-gate, deploy, and persist a site. Raises SmokeGateFailed
    (from generator_client) if the workerd smoke render fails — the site is not
    deployed and not persisted as deployed.

    PREVIEW MODE (Branch primitive — the EDIT/arm path). When ``preview=True``,
    this builds + smoke-gates + locally serves a DRAFT preview but does NOT take
    the edit live: it does NOT promote the pocket's draft version to ``published``
    and it does NOT claim/overwrite the canonical live Site doc. It returns a
    transient Site-shaped object whose ``url`` is the preview URL (with
    ``deployed=False``) so the builder iframe can frame the working copy, while the
    pocket's draft survives for review (``get_draft`` stays non-None, the
    ``published`` pointer is unchanged) and ``request_publish_pocket`` can submit
    it. Only an approved review (the real ``publish``, ``preview=False``) deploys
    live + promotes. ``preview=True`` requires ``_local_mode()`` / no injected CF
    deploy claim — the preview build is served from localhost (never the CF live
    deploy); a CF-only preview build is still generated and smoke-gated but is not
    PUT into the dispatch namespace.

    The generate + deploy + upsert half lives in ``_deploy_site_doc`` (extracted so
    the charge-first webhook ``activate_site`` can run the SAME deferred deploy at
    payment-confirm time). It has two branches:
      * REAL Cloudflare (default when creds are present, or when a CF client is
        injected): PUT the Worker bundle into the dispatch namespace.
      * LOCAL fake-deploy (no CF creds / PAW_SITES_LOCAL=1, and no injected CF
        client): persist the built static site and serve it from localhost,
        storing that URL on the Site so the response is openable. Cloudflare is
        not contacted at all.

    ``name`` defaults to the source pocket's own display name when the caller
    omits it (the publish schema promises this). The fallback reads the pocket
    through the pockets service's PUBLIC ``get`` (a wire dict — no Beanie import,
    respecting entity isolation) and uses its ``name`` field; only when the pocket
    has no name does it fall back to "Untitled site". Callers that pre-resolve the
    name (e.g. ``publish_pocket``, which already holds the wire dict) pass it in,
    so the common path does not re-fetch.

    ``builder_origin`` (SE-2b) makes the site EDITABLE: when set, it rides
    ``siteConfig.builderOrigin`` so the paw-sites generator injects the gated
    edit-bridge, and it is persisted on the Site doc so a later component-edit
    republish can re-apply it. ``None`` (the default) publishes a normal,
    non-editable site (empty ``builder_origin`` on the doc, no bridge).

    Gated on the workspace's plan: Sites is the "sites" feature, so a workspace
    whose plan lacks it is rejected with Forbidden('plan.feature_denied') here —
    BEFORE any pocket read, generation, or deploy. Both ``publish_pocket`` (REST +
    MCP) and direct service callers funnel through ``publish``, so this one gate
    covers every in-process publish path."""
    # Plan gate FIRST — before any pocket read, name resolution, generation, or
    # deploy — so a denied caller is denied identically to the HTTP router's
    # require_plan_feature("sites") gate. Every in-process publish path (REST,
    # MCP publish, direct callers) funnels through here.
    await require_sites_plan(workspace_id)

    generator = _generator or GeneratorClient()

    # Default a blank name to the source pocket's own display name so the schema's
    # "defaults to the pocket's own name" promise is true at the source-of-truth
    # layer. Cross-entity read goes through the pockets service's PUBLIC function
    # (wire dict), never the Pocket Beanie model.
    site_name = name.strip() if name else ""
    if not site_name:
        from pocketpaw_ee.cloud.pockets import service as pockets_service

        pocket = await pockets_service.get(pocket_id, user_id)
        site_name = (pocket.get("name") or "").strip()
    if not site_name:
        site_name = "Untitled site"

    # PERF-1: the LIVE site has a STABLE per-(workspace, pocket) id (mirroring the
    # preview path's _preview_id), so re-publishing a pocket overwrites the SAME
    # deploy folder / URL / CF worker / Site doc in place instead of minting a fresh
    # one each call. A PREVIEW build still uses the freshly-minted ObjectId for its
    # transient (never-persisted) doc id and serves at the stable preview path.
    # Wave 3: resolved rather than derived, because a TRANSFERRED site keeps the id
    # it was minted with (that id is its live Worker's name and its public URL).
    # Byte-identical to the derivation for every site that has never moved.
    site_id = (
        str(ObjectId()) if preview else str(await _resolve_live_site_oid(workspace_id, pocket_id))
    )
    # PERF-1 fix (review finding): on a live RE-publish the upsert below preserves
    # the stored ``doc.signed_key``, so minting a fresh key here would bake a
    # ``captureSignedKey`` into the built HTML that no longer matches the doc the
    # capture endpoint verifies against — silently breaking lead capture on every
    # re-publish. Reuse the existing site's key when one is already stored; mint a
    # new key only for a first publish or a preview (which never persists a doc).
    signed_key = f"site_key_{secrets.token_urlsafe(24)}"
    if not preview:
        _existing = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
        if _existing is not None and _existing.signed_key:
            signed_key = _existing.signed_key

    # PREVIEW MODE (Branch primitive — EDIT/arm path): build + smoke-gate + locally
    # serve a DRAFT preview but do NOT take the edit live. The build runs the smoke
    # gate (a broken edit is caught BEFORE it can be served), then we serve the built
    # dir from localhost and return a TRANSIENT Site-shaped object (NOT persisted,
    # ``deployed=False``) carrying that preview URL. The pocket's draft version is
    # left untouched (no promote → ``get_draft`` stays non-None, the ``published``
    # pointer does not move), so the draft is reviewable and ``request_publish_pocket``
    # can submit it. The canonical live Site doc and its URL are not claimed or
    # overwritten — only an approved review (the real ``publish``, ``preview=False``)
    # deploys live + promotes.
    if preview:
        from pocketpaw_ee.sites import local_server

        # DEP-3: map a missing-toolchain / non-zero generator failure to a clean
        # CloudError so the preview/edit/arm path never 500s opaquely either, BUT
        # leave SmokeGateFailed RAW (map_smoke_gate=False) so edit_svelte_component's
        # rollback-on-SmokeGateFailed contract is preserved on this preview path.
        build = await _build_or_cloud_error(
            generator,
            map_smoke_gate=False,
            ripple_spec=ripple_spec,
            theme=theme,
            site_id=site_id,
            title=site_name,
            capture_api_base=_capture_base(),
            capture_signed_key=signed_key,
            engine=engine,
            source=source,
            builder_origin=builder_origin,
            keeps_client_bundle=keeps_client_bundle,
            pocket_id=pocket_id,
            # A preview/edit/arm build skips only the SSR fail-gate (smoke=False); a
            # live publish keeps it (see _deploy_site_doc). It still BUILDS fresh +
            # anchored output either way.
            smoke=False,
        )

        # Serve at a STABLE per-pocket preview id (NOT the freshly-minted ObjectId)
        # so repeated preview builds overwrite the same dir and serve at the SAME
        # url — the builder iframe frames it once and just reloads. The transient
        # doc still carries the minted ObjectId in its ``id``/``script_name`` (it is
        # never persisted), but the served path + url use the stable preview id.
        preview_id = _preview_id(pocket_id)
        # HE-4 parity with the LIVE deploy below: WHERE the built draft's servable
        # files sit is a per-engine fact (``static_output_rel``) — the SvelteKit
        # adapter output for ripple/svelte, the project root for html — so the real
        # deploy must be told the engine. Without it an html draft resolved
        # ``.svelte-kit/cloudflare``, which an html build never emits, and
        # ``deploy_local``'s fail-soft branch re-served the PRIOR deploy: the draft
        # showed the previous page and nothing surfaced an error. The injected test
        # seam stays 2-arg (a fake serves no real tree, so it ignores the engine),
        # exactly as ``_deploy_site_doc`` splits it.
        if _local_deploy is not None:
            preview_url = _local_deploy(preview_id, build.project_dir)
        else:
            preview_url = local_server.deploy_local(preview_id, build.project_dir, engine=engine)
        # SECOND, UNFIXED half of the draft-render bug — surfaced, not silenced.
        # Unlike the live deploy below, this path has NO deploy-mode fork: it
        # always serves from ``local_server``, which binds 127.0.0.1 inside THIS
        # process. On a dev box that is also the operator's machine, so the draft
        # frames fine and every local test passes. In a real deployment the browser
        # is somewhere else entirely and the URL is unreachable — the draft renders
        # broken in production for a reason no log ever mentioned. Giving the draft
        # a reachable URL off-box means deploying a preview worker per pocket
        # (cost, naming, teardown), which is a product call, not a bug fix. Until
        # that call is made, say so loudly at the moment we hand back the address.
        if not _local_mode() or _deploy_mode() not in (None, "local"):
            logger.warning(
                "sites: draft preview for pocket %s is served from this process's "
                "loopback (%s) — a browser off this host CANNOT load it, so the "
                "draft will render broken. The preview path has no workers/wfp "
                "deploy target yet (the live path does).",
                pocket_id,
                preview_url,
            )
        # SC-2: this build just put the pocket's current markup on disk, so a draft
        # capture here costs a file read rather than the 16s build the create-time
        # capture declines to spend — this is what fills in a ripple/svelte draft's
        # card at all. By POCKET, not by this object: a preview returns a transient,
        # never-persisted doc with nothing to record a picture on, while the real
        # draft doc is in Mongo under the stable per-pocket id. An already-LIVE site
        # resolves a doc WITH a url, which the draft capture declines — so previewing
        # a live site can never replace the picture of the page visitors see with a
        # picture of an unapproved edit.
        _schedule_draft_screenshot_for_pocket(workspace_id=workspace_id, pocket_id=pocket_id)
        return _SiteDoc(
            id=ObjectId(site_id),
            workspace=workspace_id,
            pocket_id=pocket_id,
            owner=user_id,
            name=site_name,
            script_name=site_id,
            deployed=False,  # a preview is NOT a live deploy
            signed_key=signed_key,
            url=preview_url,
            # Editable preview carries the bridge origin so the iframe can edit it.
            builder_origin=builder_origin or "",
            allowed_origins=_default_allowed_origins(),
            event_mapping=_DEFAULT_EVENT_MAPPING,
        )

    # BP-2 / #1345: promote the pocket's current draft version to ``published``
    # BEFORE deploy. ``_deploy_site_doc`` runs the smoke gate, so the version being
    # published is known-good; the published pointer is the durable "this is what
    # was published" record even if the deploy below fails (published != live — a
    # failed deploy just leaves the Site doc un-persisted, so the pocket reads
    # not-live while the published tag stands). The snapshot for the promote is the
    # engine's content: the rippleSpec for a ripple site, the {path: contents}
    # source map for a svelte site.
    version_content: dict[str, Any] = (source if is_source_engine(engine) else ripple_spec) or {}
    await _promote_pocket_draft_to_published(
        pocket_id=pocket_id,
        workspace_id=workspace_id,
        author=user_id,
        content=version_content,
    )

    # Generate + deploy + upsert the live Site doc. Extracted into a reusable helper
    # so the charge-first webhook (``activate_site``) can run the SAME deferred
    # deploy at payment-confirm time. ``publish`` (free path) calls it now.
    return await _deploy_site_doc(
        workspace_id=workspace_id,
        user_id=user_id,
        pocket_id=pocket_id,
        site_id=site_id,
        signed_key=signed_key,
        site_name=site_name,
        ripple_spec=ripple_spec,
        theme=theme,
        engine=engine,
        source=source,
        assets=assets,
        pattern=pattern,
        builder_origin=builder_origin,
        keeps_client_bundle=keeps_client_bundle,
        generator=generator,
        cloudflare=_cloudflare,
        bundle_reader=_bundle_reader,
        local_deploy=_local_deploy,
        workers_deploy=_workers_deploy,
        confirm_destructive_migrations=confirm_destructive_migrations,
        confirm_do_data_loss=confirm_do_data_loss,
        gate_built_output=gate_built_output,
    )


async def _deploy_project_site(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    site_id: str,
    signed_key: str,
    site_name: str,
    source: dict[str, str] | None,
    builder_origin: str | None,
    cloudflare: Any | None,
    local_deploy: Callable[[str, str], str] | None,
    confirm_destructive_migrations: bool | list[str] = False,
    confirm_do_data_loss: list[str] | None = None,
    _store: Any | None = None,
) -> _SiteDoc:
    """Publish a ``project`` pocket from its stored draft build.

    Nothing the author wrote runs here. A no-build tree (``project_build.is_no_build``)
    is staged from the CURRENT source right here, in-process, with the live site
    config (no sandbox, and no draft needed first). Anything else: the bundle the
    sandbox built for the CURRENT source (``project_build``) is materialized, and a
    source with no finished draft build is a 409 (open the preview, or run a build,
    then publish). Either way paw.js is (re)applied to the bundle's static pages with
    the live identity (``project_build.apply_paw_client_to_bundle``, idempotent), the
    lead-form capture placeholders are resolved
    (``project_build.apply_capture_tokens_to_bundle``), and the tree goes to
    ``_deploy_site_doc`` as a prebuilt dir, which deploys it through
    ``bundle_deploy`` + the binding provisioner: into the WfP namespace, or (workers
    mode / ``PAW_SITES_PROJECT_DEPLOY_TARGET=account``) as an account-level Worker; a
    no-build bundle is an assets-only Worker (``workerModules: []``). The site's plan
    is checked against the manifest first (``project_build.check_plan_allows``).

    The Site doc is ensured (inserted undeployed on a first publish) BEFORE the deploy,
    because the provisioner records the D1 / KV / R2 it creates on it. A ``d1``
    binding gets the site's real database, and the project's ``migrations/*.sql``
    (read from ``source``, the same files the bundle was built from) are applied to it
    before the Worker upload (``project_d1``).
    """
    import shutil
    import tempfile

    from pocketpaw_ee.cloud.entitlements import service as entitlements_service
    from pocketpaw_ee.sites import project_build

    files_source = source if isinstance(source, dict) else None
    files = project_build.project_files(files_source)
    turnstile_site_key = (await _turnstile_build_kwargs(workspace_id, pocket_id)).get(
        "turnstile_site_key", ""
    )
    site_config = _project_paw_config(site_id, signed_key, turnstile_site_key)
    if project_build.files_are_no_build(files):
        _manifest, staged, _ = project_build.no_build_bundle(files, site_config=site_config)
        bundle = preview_origin.pack_files(staged)
    else:
        content_hash = project_build.project_content_hash(files_source or {})
        store = _store or _default_artifact_store()
        bundle = store.read_dist(pocket_id, project_build.bundle_key(content_hash))
    if not bundle:
        raise ConflictError(
            "sites.project_build_required",
            "This project has no finished build of its current files. Open the preview "
            "(or run a build), wait for it to finish, then publish.",
        )
    work = tempfile.mkdtemp(prefix=f"paw-project-{site_id}-")
    try:
        try:
            manifest = project_build.materialize_bundle(bundle, Path(work))
        except ValueError as exc:
            raise ValidationError(
                "sites.bundle_invalid", f"The stored build cannot be deployed: {exc}"
            ) from exc
        # The Turnstile sitekey counts as baked only when paw.js (which carries it) shipped.
        shipped = project_build.apply_paw_client_to_bundle(
            Path(work), manifest, files_source, site_config
        )
        # A contact form's capture placeholders get the live identity, as on the html lane.
        project_build.apply_capture_tokens_to_bundle(Path(work), manifest, site_config)
        doc = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
        project_build.check_plan_allows(
            manifest,
            paid=entitlements_service.site_paid_backends_entitled(
                plan_tier=getattr(doc, "plan_tier", None),
                subscription_status=getattr(doc, "subscription_status", None),
            ),
            has_custom_domain=bool(getattr(doc, "domains", None)),
        )
        if doc is None:
            await _ensure_undeployed_site_doc(
                workspace_id=workspace_id,
                user_id=user_id,
                pocket_id=pocket_id,
                site_id=site_id,
                signed_key=signed_key,
                site_name=site_name,
                builder_origin=builder_origin,
            )
        return await _deploy_site_doc(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            site_id=site_id,
            signed_key=signed_key,
            site_name=site_name,
            ripple_spec=None,
            theme={},
            engine="project",
            source=source,
            pattern="landing",
            builder_origin=builder_origin,
            cloudflare=cloudflare,
            local_deploy=local_deploy,
            prebuilt_project_dir=work,
            confirm_destructive_migrations=confirm_destructive_migrations,
            confirm_do_data_loss=confirm_do_data_loss,
            turnstile_site_key=turnstile_site_key if shipped else "",
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


async def _ensure_undeployed_site_doc(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    site_id: str,
    signed_key: str,
    site_name: str,
    builder_origin: str | None,
) -> _SiteDoc:
    """The site's canonical doc, inserted undeployed (capture config seeded) when a
    first publish has none yet. An existing doc is returned untouched: the
    post-deploy upsert refreshes it, and a failed deploy must not change it."""
    oid = ObjectId(site_id)
    doc = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
    if doc is not None:
        return doc
    doc = _SiteDoc(
        id=oid,
        workspace=workspace_id,
        pocket_id=pocket_id,
        owner=user_id,
        name=site_name,
        script_name=site_id,
        # Nothing serves yet; the post-deploy upsert flips both.
        deployed=False,
        url="",
        signed_key=signed_key,
        builder_origin=builder_origin or "",
        allowed_origins=_default_allowed_origins(),
        event_mapping=_DEFAULT_EVENT_MAPPING,
    )
    try:
        await doc.insert()
    except DuplicateKeyError:
        # A concurrent publish of this site inserted it first.
        found = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
        if found is None:
            raise
        doc = found
    return doc


async def _deploy_site_doc(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    site_id: str,
    signed_key: str,
    site_name: str,
    ripple_spec: dict[str, Any] | None,
    theme: dict[str, Any],
    engine: str = "ripple",
    source: dict[str, str] | None = None,
    assets: dict[str, str] | None = None,
    pattern: str | None = None,
    builder_origin: str | None = None,
    keeps_client_bundle: bool = False,
    generator: GeneratorClient | None = None,
    cloudflare: Any | None = None,
    bundle_reader: Callable[[str], bytes] = _default_bundle_reader,
    local_deploy: Callable[[str, str], str] | None = None,
    # HE-4: the workers deployer is engine-aware (``deploy_workers(site_id,
    # project_dir, *, engine=..., d1_database_id=...)``), so the seam takes kwargs.
    workers_deploy: Callable[..., Any] | None = None,
    # SL-3: an ALREADY-BUILT project dir. When given, the inline build is SKIPPED and
    # everything after it (concierge embed → deploy → upsert → sync/screenshot) runs
    # verbatim. This is how the ephemeral build lane finishes a publish: the worker
    # built in a sandbox, materialised the artifact, and calls back in here rather than
    # growing a second copy of the deploy tail. One deploy path, two places the build
    # can have happened.
    prebuilt_project_dir: str | None = None,
    # ``publish_gate.check_built_output`` runs on the inline build before anything
    # deploys (the gate had no stored build of this content to read).
    gate_built_output: bool = False,
    # A project publish may run migrations that delete data the site holds only when
    # the owner confirmed it (``project_d1``). Ignored by every other engine.
    confirm_destructive_migrations: bool | list[str] = False,
    confirm_do_data_loss: list[str] | None = None,
    # The Turnstile sitekey a PREBUILT artifact was built with (the async lane puts
    # it in ``deploy_inputs``). An inline build looks its own up.
    turnstile_site_key: str = "",
) -> _SiteDoc:
    """Generate, smoke-gate, deploy, and UPSERT the LIVE canonical Site doc.

    The deploy half of ``publish`` — extracted so the charge-first webhook
    (``activate_site``) can run the SAME deferred deploy at payment-confirm time
    using the inputs captured on the pending Site doc. It runs
    ``generator.build`` (with the SSR smoke fail-gate ON — a broken site is
    rejected before it deploys), deploys via one of THREE targets, and upserts ONE
    canonical Site doc per (workspace, pocket_id) keyed on the stable ``_id`` (==
    ``site_id``), flipping ``deployed=True`` + stamping ``deployed_at``.

    Deploy target (``_deploy_mode()`` reading PAW_CF_DEPLOY_MODE):
      * ``local``   → the LOCAL static server (``local_server.deploy_local``);
      * ``workers`` → a regular Worker on the free workers.dev tier
                      (``workers_deploy.deploy_workers``) — STATIC sites only; a
                      DYNAMIC site raises ``ValidationError`` (Phase 2 / use WfP);
      * ``wfp``     → Cloudflare Workers-for-Platforms (``cf.put_worker``).
    When PAW_CF_DEPLOY_MODE is UNSET the legacy selection stands: ``_local_mode()``
    → local, else WfP. An injected CF client forces the WfP branch over an
    env-requested local mode (the existing CF-test contract).

    Identity (``site_id`` / ``signed_key`` / ``site_name``) is resolved by the
    caller so the same values flow through a publish and a later activation (the
    deploy folder / URL / CF worker / Site doc id stay stable). On an upsert it
    PRESERVES domain/allowed_origins/signed_key and CLEARS any
    ``pending_deploy_inputs`` (the site is now live, not pending). Raises
    ``SmokeGateFailed`` (from generator_client) if the SSR render fails — nothing
    is deployed and no doc is flipped to deployed.

    ``workers_deploy`` is the test-injection seam for the workers-mode deployer
    (mirrors ``local_deploy``/``cloudflare``); ``None`` uses the real
    ``workers_deploy.deploy_workers``.

    DP0-4 — DYNAMIC split: a DYNAMIC site (``pattern == "dynamic"`` / a spec carrying
    live bindings) is NOT built or deployed inline here. Its per-tenant D1 data plane
    must be stood up by the durable ``provision_site`` job (create D1 → build with the
    real id → migrate → deploy), so this returns EARLY into ``_provision_dynamic_site``
    — which ensures the canonical Site doc in ``provision_status="provisioning"`` and
    enqueues the job (single-flight: a re-publish while already provisioning does NOT
    enqueue a second job). Only the STATIC path below runs the inline build → deploy →
    upsert (byte-for-byte the pre-DP0-4 behaviour, the regression guarantee).
    """
    # DP0-4: fork BEFORE any build. A dynamic site defers to the provision job; only
    # a static site takes the inline build/deploy/upsert path unchanged below.
    if normalize_engine(engine) == "project" and prebuilt_project_dir is None:
        return await _deploy_project_site(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            site_id=site_id,
            signed_key=signed_key,
            site_name=site_name,
            source=source,
            builder_origin=builder_origin,
            cloudflare=cloudflare,
            local_deploy=local_deploy,
            confirm_destructive_migrations=confirm_destructive_migrations,
            confirm_do_data_loss=confirm_do_data_loss,
        )

    if _is_dynamic(pattern, ripple_spec):
        return await _provision_dynamic_site(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            site_id=site_id,
            signed_key=signed_key,
            site_name=site_name,
            builder_origin=builder_origin,
        )

    # PP-4: an unmigrated legacy pocket would be refused by the generator deep in the
    # build (an opaque scaffold_failed rung on the async lane). Name the file now.
    if prebuilt_project_dir is None:
        _refuse_generator_owned_source(engine, source)

    # SL-3: fork to the EPHEMERAL BUILD LANE for the engines whose artifact can
    # actually be deployed from it. A prebuilt dir means the worker already ran this
    # build and is calling back in to finish the publish, so it must NOT re-fork.
    if prebuilt_project_dir is None and build_runs_async(engine, source=source, pattern=pattern):
        return await _enqueue_static_build(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            site_id=site_id,
            signed_key=signed_key,
            site_name=site_name,
            ripple_spec=ripple_spec,
            theme=theme,
            engine=engine,
            source=source,
            assets=assets,
            pattern=pattern,
            builder_origin=builder_origin,
            keeps_client_bundle=keeps_client_bundle,
            gate_built_output=gate_built_output,
        )

    gen = generator or GeneratorClient()
    # DEP-3: map a generator/install/smoke failure (missing toolchain, non-zero
    # build, SSR fail-gate) to a clean CloudError (sites.generator_failed → 5xx)
    # instead of letting a bare FileNotFoundError / RuntimeError / SmokeGateFailed
    # escape as an unhandled 500. A misconfigured image (no paw-sites-gen / bun on
    # PATH) is the bug this guards.
    # SI-4: forward the html import's binary sideband ONLY when present, so every
    # non-import publish's build call (and every injected fake's expected kwargs)
    # stays byte-identical to before the assets seam existed.
    _asset_kwargs: dict[str, Any] = {"assets": assets} if assets else {}
    if prebuilt_project_dir is not None:
        # SL-3: the worker already built this site in a sandbox and materialised the
        # artifact on disk. Skip the build and reuse everything below it verbatim —
        # ``BuildResult`` carries only what the tail reads (``project_dir``), and the
        # SSR smoke gate does not apply because this artifact came back from a build
        # that already ran the engine's own gate inside the sandbox.
        build = BuildResult(project_dir=prebuilt_project_dir, ripple_version=None)
    else:
        # Same rule for the site's Turnstile sitekey: present only when linked.
        _asset_kwargs.update(await _turnstile_build_kwargs(workspace_id, pocket_id))
        turnstile_site_key = _asset_kwargs.get("turnstile_site_key", "")
        build = await _build_or_cloud_error(
            gen,
            ripple_spec=ripple_spec,
            theme=theme,
            site_id=site_id,
            title=site_name,
            capture_api_base=_capture_base(),
            capture_signed_key=signed_key,
            engine=engine,
            source=source,
            builder_origin=builder_origin,
            keeps_client_bundle=keeps_client_bundle,
            **_asset_kwargs,
            # PERF-3: build into the STABLE per-pocket working dir so node_modules
            # persists and `bun install` is cached across builds, cutting the dominant
            # per-edit cost.
            pocket_id=pocket_id,
            # A live deploy keeps the SSR fail-gate (smoke=True) so the gate + the
            # rollback in edit_svelte_component are unchanged — a broken edit never
            # reaches the live deploy.
            smoke=True,
        )

    # The publish gate had no stored build of this content: check the one just made,
    # before anything below touches or deploys it.
    if gate_built_output:
        from pocketpaw_ee.sites import publish_gate

        await asyncio.to_thread(
            publish_gate.check_built_output, build.project_dir, engine, pocket_id=pocket_id
        )

    # Grow the concierge onto the built pages BEFORE they deploy, so the artifact
    # that goes live already carries the bar. This is a LIVE-publish-only step: a
    # preview returns from ``publish`` long before it reaches here, so a draft never
    # gets an embedded bar pointed at the live key. Failure-soft inside.
    await _embed_concierge_bar(
        workspace_id=workspace_id,
        pocket_id=pocket_id,
        site_id=site_id,
        signed_key=signed_key,
        project_dir=build.project_dir,
        engine=engine,
    )

    # Stamp the free-tier attribution badge onto the same built tree, also before
    # the deploy. Ordered AFTER the concierge so the bar is present when the badge
    # walks the pages (both are idempotent, so the order only decides which one
    # logs the rewrite — but a fixed order keeps re-publishes byte-stable).
    #
    # NOT failure-soft, unlike the concierge above: this raises and the publish
    # aborts rather than deploying an unbadged free site. See ``_stamp_free_badge``.
    await _stamp_free_badge(
        workspace_id=workspace_id,
        site_id=site_id,
        project_dir=build.project_dir,
        engine=engine,
    )

    # DS-2: a DYNAMIC site (pattern == "dynamic", or a spec carrying live
    # bindings) is backed by a per-tenant Cloudflare D1, so its deployed Worker
    # needs a D1 binding to reach that DB. Resolve the site's D1 id BEFORE deploy:
    # reuse the id already stored on this pocket's canonical Site doc (the binding
    # target must be stable across re-publishes), else derive a stable one. Static
    # sites get no D1 id and no binding — the single-module upload is unchanged.
    is_dynamic = _is_dynamic(pattern, ripple_spec)
    d1_database_id = ""
    if is_dynamic:
        _prior = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
        d1_database_id = (
            getattr(_prior, "d1_database_id", "") if _prior is not None else ""
        ) or _derive_d1_database_id(workspace_id, pocket_id)

    # Deploy-mode selection (workers-deploy-mode). PAW_CF_DEPLOY_MODE explicitly
    # picks one of three targets (local | workers | wfp); when UNSET we preserve the
    # exact prior behaviour — ``_local_mode()`` → the local branch, else the
    # cf/put_worker (WfP) path. An injected CF client (tests) still FORCES the real
    # Cloudflare branch over an env-driven local selection, so the existing CF tests
    # keep exercising put_worker and the local branch never hijacks them.
    mode = _deploy_mode()
    if mode is None:
        # Legacy selection: local only when no CF client was injected AND the env
        # selects it; else WfP.
        use_local = cloudflare is None and _local_mode()
        mode = "local" if use_local else "wfp"
    elif mode == "local" and cloudflare is not None:
        # An injected CF client (a test asserting the real CF branch) wins over an
        # env that requests local — mirrors the legacy ``cloudflare is None`` guard.
        mode = "wfp"
    # A project deploys only through the HTTP API from its paw-build.json, never via
    # wrangler (that would read author config on this host). Its bundle target follows
    # the mode (``workers`` -> an account-level script, ``wfp`` -> the dispatch
    # namespace) unless PAW_SITES_PROJECT_DEPLOY_TARGET overrides it, and the mode is
    # aligned with the target so the site is named, served, routed, stamped and
    # deleted exactly like every other site on that target.
    project_target: str | None = None
    if normalize_engine(engine) == "project" and mode != "local":
        project_target = bundle_deploy.project_deploy_target(mode)
        mode = "workers" if project_target == bundle_deploy.ACCOUNT_TARGET else "wfp"

    url = ""
    # AV-1: the IndexNow key the workers deploy published, persisted below ("" = none).
    indexnow_key = ""
    # SA-4: did THIS deploy actually leave a pageview counter in front of the site?
    # Only the workers branch can, so every other target answers False without asking.
    # ``analytics_since`` is written from this below.
    counter_deployed = False
    if mode == "local":
        from pocketpaw_ee.sites import local_server

        # HE-4: the real local deploy is engine-aware too — an html site's static
        # tree is the project root, not .svelte-kit/cloudflare. The injected test
        # seam stays 2-arg (fakes don't serve a real tree, so they ignore engine).
        if local_deploy is not None:
            url = local_deploy(site_id, build.project_dir)
        else:
            url = local_server.deploy_local(site_id, build.project_dir, engine=engine)
    elif mode == "workers":
        # Free workers.dev tier — STATIC sites only. A dynamic site needs a
        # per-tenant D1 + Queues (Phase 2 / use WfP), so reject it cleanly rather
        # than deploying a broken site that can't reach its data.
        if is_dynamic:
            raise ValidationError(
                "sites.workers_dynamic_unsupported",
                "Dynamic sites aren't supported in workers mode yet (Phase 2) — they "
                "need a per-tenant D1; publish via Workers-for-Platforms instead.",
            )
        from pocketpaw_ee.sites import workers_deploy as workers_deploy_mod

        deploy_w = workers_deploy or workers_deploy_mod.deploy_workers
        # HE-4 / RX-1: pass the engine so an html OR react site deploys as an
        # assets-only Worker (no server script — react builds, but to a prerendered
        # static dist/), while ripple/svelte keep the SvelteKit-worker config.
        #
        # SA-2: and pass whether this site's plan buys the visitor counter. Resolved
        # HERE rather than defaulted in the deployer, because this is the only layer
        # that can see the Site document the plan lives on — a Worker invocation is
        # billed where a static asset is not, so a free site must deploy the config
        # that ships no Worker at all.
        #
        # A project bundle never counts: the counter wraps the Worker entry through
        # wrangler, and a project's multi-module Worker is uploaded as built.
        counts_pageviews = (
            False
            if project_target
            else await _site_counts_pageviews(workspace_id=workspace_id, site_id=site_id)
        )
        # VS-2: a site that has never deployed and has no stored Worker name claims a
        # name-based address now, BEFORE the deploy, so the Worker is created under it.
        # Returns the name the row stored BEFORE this call, which is what the guard
        # below needs: a name claimed just now was already checked against the account.
        prior_name = await _reserve_first_publish_slug(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            site_id=site_id,
            signed_key=signed_key,
            site_name=site_name,
            builder_origin=builder_origin,
        )
        if prior_name is not None:
            await _refuse_foreign_worker(prior_name)
        # VS-4: a live site with a reserved rename deploys under the NEW name this time.
        # The reserve checked the account, but minutes or days may have passed, so a
        # script that appeared under the pending name since is refused, not overwritten.
        rename = await _pending_rename(workspace_id=workspace_id, site_id=site_id)
        if rename is not None:
            await _refuse_taken_pending_name(rename.slug_pending, site_id=rename.id)
            deploy_name = rename.slug_pending
        else:
            # VS-1: the Worker this site already lives under, read from its row, so a
            # re-publish overwrites that Worker rather than deploying a second one.
            deploy_name = await _site_worker_name_for(workspace_id=workspace_id, site_id=site_id)
        # AV-1: what the AI-ready files need from the row (owner's training opt-in,
        # the IndexNow key, the canonical host). A key minted here is persisted by the
        # upsert below, so the key file and the stored key never disagree.
        # A project bundle skips them: its assets are the author's build, uploaded as is.
        ai_inputs = (
            None
            if project_target
            else await _ai_ready_inputs(
                workspace_id=workspace_id,
                site_id=site_id,
                site_name=site_name,
                deploy_name=deploy_name,
            )
        )
        indexnow_key = ai_inputs.indexnow_key if ai_inputs is not None else ""
        try:
            if project_target:
                # Same name, workers.dev address, routes and delete as a wrangler
                # site; only the upload is the HTTP API bundle deploy.
                cf = cloudflare or _cf_client()
                await _deploy_paw_bundle(
                    cf,
                    script_name=deploy_name,
                    target=project_target,
                    workspace_id=workspace_id,
                    site_id=site_id,
                    project_dir=build.project_dir,
                    engine=engine,
                    is_dynamic=is_dynamic,
                    d1_database_id=d1_database_id,
                    source=source,
                    confirm_destructive=confirm_destructive_migrations,
                    confirm_do_data_loss=confirm_do_data_loss,
                )
                url = await _account_worker_url(cf, deploy_name)
            else:
                url = await deploy_w(
                    site_id,
                    build.project_dir,
                    engine=engine,
                    analytics_entitled=counts_pageviews,
                    worker_name=deploy_name,
                    ai_ready=ai_inputs,
                )
        except Exception:
            if rename is not None:
                # Whatever wrangler created under the new name before failing is ours
                # (the name was absent from the account a moment ago). Removing it keeps
                # the next publish's pending-name check from refusing our own residue.
                await _discard_worker(deploy_name, reason="a failed rename deploy")
            raise
        if rename is not None:
            # Moves the custom domains, then records the new name. Raises (after
            # putting every route back) when a route cannot move; the old site serves on.
            await _apply_rename(rename, new_name=deploy_name, url=url)
        # SA-4: and read back what the deploy ACTUALLY did, from the artifact rather
        # than from ``counts_pageviews``. The counting rule has three parts — the plan
        # (above), the operator kill switch, and whether the engine emits its own
        # worker — and only the last two are resolved inside
        # ``workers_deploy._write_deploy_files``. Re-deriving the answer here would put
        # a fourth copy of that rule in the tree, and the field this feeds exists
        # precisely to be trusted when the copies disagree.
        #
        # The generated entry is the artifact of the decision: written when counting is
        # on, deleted when it is off. ``is_file`` rather than ``exists`` so the one case
        # where the delete legitimately fails — a directory sitting on the entry's name,
        # which ``_write_deploy_files`` swallows — reads as no counter, which is what
        # wrangler will actually deploy.
        #
        # BOTH names, and the reason is a bug this shipped with for one afternoon.
        # ``_write_deploy_files`` emits ONE OF TWO artifacts: ``ENTRY_FILENAME`` for an
        # assets-only build, whose counter IS the worker, and ``SHIM_FILENAME`` for a
        # build that already has a worker of its own (ripple, dynamic svelte), whose
        # counter wraps it. This check knew only the first, because when it was written
        # only the first existed — the shim arrived on a SIBLING branch, so neither
        # slice was wrong alone and the merge is what made this wrong. The result was
        # the worst-shaped failure this feature has: a paid ripple site deployed a
        # working counter, counted real visitors, and told its owner counting had never
        # started, with a Publish button that could not fix it because the next publish
        # failed the same check.
        from pocketpaw_ee.sites import analytics_worker

        counter_deployed = project_target is None and any(
            Path(build.project_dir, name).is_file()
            for name in (analytics_worker.ENTRY_FILENAME, analytics_worker.SHIM_FILENAME)
        )
    else:  # "wfp"
        cf = cloudflare or _cf_client()
        if bundle_deploy.has_paw_build(build.project_dir):
            # A build that carries paw-build.json (the project engine / base app
            # templates) deploys as a multi-module bundle with static assets. No
            # existing engine emits that file, so their path below is unchanged.
            await _deploy_paw_bundle(
                cf,
                script_name=site_id,
                target=bundle_deploy.DISPATCH_TARGET,
                workspace_id=workspace_id,
                site_id=site_id,
                project_dir=build.project_dir,
                engine=engine,
                is_dynamic=is_dynamic,
                d1_database_id=d1_database_id,
                source=source,
                confirm_destructive=confirm_destructive_migrations,
                confirm_do_data_loss=confirm_do_data_loss,
            )
        else:
            bundle = bundle_reader(build.project_dir)
            # Only a dynamic site passes bindings; a static publish passes None so the
            # single-module upload path stays byte-for-byte unchanged (no regress).
            bindings = (
                [{"type": "d1", "name": _D1_BINDING_NAME, "id": d1_database_id}]
                if is_dynamic
                else None
            )
            await cf.put_worker(script_name=site_id, bundle=bundle, bindings=bindings)
        # CF-DISPATCH: the worker is now in the `paw-sites` dispatch namespace, but
        # a user worker in a WfP dispatch namespace is NOT directly URL-addressable
        # — it only serves when the dispatch worker
        # (ee/pocketpaw_ee/sites/cloudflare/dispatch-worker) routes
        # `<site_id>.<PAW_CF_SITES_DOMAIN>` to it. So the public URL is the
        # per-site subdomain, NOT a *.workers.dev address. When PAW_CF_SITES_DOMAIN
        # is configured, stamp it; when it is not, leave url="" (the deploy still
        # succeeded — the worker is uploaded — it is just unreachable until the
        # operator deploys the dispatch worker + sets the domain) and warn.
        import os

        domain = os.environ.get("PAW_CF_SITES_DOMAIN", "").strip()
        if domain:
            url = f"https://{site_id}.{domain}"
        else:
            logger.warning(
                "PAW_CF_SITES_DOMAIN unset — published site has no public URL "
                "(set it + deploy the dispatch worker)"
            )

    # PERF-1: UPSERT ONE canonical Site doc per (workspace, pocket_id) keyed on the
    # stable ``_id`` (== site_id), rather than inserting a fresh row every publish.
    # The stable id means the existing doc (if any) is found by ``_id`` directly; we
    # refresh the deploy-facing fields in place (a re-publish ships fresh content at
    # the same URL/worker). Fields a domain connect mutates later (``domains``,
    # ``allowed_origins``) are PRESERVED on update so connecting a domain survives a
    # re-publish; only a first insert seeds the defaults. ``signed_key`` is likewise
    # kept stable across re-publishes (the capture endpoint verifies against it).
    oid = ObjectId(site_id)
    # P2b: this runs ONLY on a successful deploy, so ``deployed`` flips True HERE —
    # stamp the live-deploy time alongside it. A re-publish refreshes it (it is
    # "last shipped", not "first shipped"). It is NOT a plain updatedAt bump, so it
    # stays a true "last deployed" marker.
    now = datetime.now(UTC)
    # What went live, by content, in the same save that marks the site deployed:
    # Discard restores only a version whose content hashes to this.
    live_source_hash = (
        source_content_hash(source) if is_source_engine(engine) and isinstance(source, dict) else ""
    )
    doc = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
    if doc is None:
        doc = _SiteDoc(
            id=oid,
            workspace=workspace_id,
            pocket_id=pocket_id,
            owner=user_id,
            name=site_name,
            script_name=site_id,
            deployed=True,
            live_source_hash=live_source_hash,
            deployed_at=now,
            # SA-4: the stamp says counting is ON and began here. A first publish that
            # deployed no counter records None, which the read reports as "nothing has
            # been recorded yet" rather than as a quiet week.
            analytics_since=now if counter_deployed else None,
            # Record WHICH target this deploy used, not which one was configured. The
            # custom-domain lane needs "does this site have its own route-addressable
            # Worker", and PAW_CF_DEPLOY_MODE cannot answer it at request time.
            deploy_target=mode,
            signed_key=signed_key,
            url=url,
            # DS-2: persist the D1 id this dynamic site is bound to ("" for static)
            # so a re-publish reuses the SAME binding target and DS-3 can read it.
            d1_database_id=d1_database_id,
            # SE-2b: persist the builder origin (or "") so a component-edit republish
            # can re-apply it and the site stays editable across edits.
            builder_origin=builder_origin or "",
            indexnow_key=indexnow_key,
            # Seed capture config so a lead lands with no manual Mongo edit: a default
            # mapping keyed on the form_type the generated endpoint sends, and the
            # local dev origins so the local smoke works. add_domain() appends the
            # production hostname when a custom domain is connected. The site's OWN
            # deployed host goes on too — without it a visitor on the real page is
            # refused by the origin gate the bar and the capture endpoint both run.
            allowed_origins=_with_deployed_host(_default_allowed_origins(), url),
            event_mapping=_DEFAULT_EVENT_MAPPING,
        )
        await doc.insert()
    else:
        doc.pocket_id = pocket_id
        doc.owner = user_id
        doc.name = site_name
        doc.script_name = site_id
        doc.deployed = True
        doc.deployed_at = now
        doc.live_source_hash = live_source_hash
        doc.deploy_target = mode
        doc.url = url
        # SA-4, and unlike ``deployed_at`` this is NOT "last" — it is "since", so a
        # republish that keeps counting keeps the original stamp. First-set-wins holds
        # only WITHIN a counting era: a publish that carried no counter clears the field
        # outright, because nothing is recording and there is no "since" to report.
        #
        # Clearing is what closes the lapse hole. A site that counted in June, dropped
        # to free in July and re-upgraded today is entitled again, but no publish has
        # carried a counter since the lapse. Left stamped, the read would answer
        # "counting since June, and nobody visited" over months in which nothing was
        # recording at all — the invented zero this feature exists to avoid. Cleared,
        # entitled-with-no-stamp is exactly "you have not republished".
        doc.analytics_since = (doc.analytics_since or now) if counter_deployed else None
        # The deploy may have moved (local → workers, or a new sites domain), so
        # re-assert the site's own host on every publish. Idempotent and additive:
        # a host already present is not duplicated, and a custom domain appended by
        # ``add_domain`` is preserved (the list is only ever grown here).
        doc.allowed_origins = _with_deployed_host(doc.allowed_origins, url)
        # charge-first: a live deploy clears any captured pending inputs — the site
        # is no longer pending payment, so the snapshot is no longer needed.
        doc.pending_deploy_inputs = {}
        # DS-2: keep the D1 id in sync. For a dynamic site it is the (reused)
        # stable id; a static re-publish leaves it "" (no binding). We only ever
        # SET it for a dynamic publish — a publish that is no longer dynamic does
        # not clear a previously-bound D1 (the data behind it must not be orphaned
        # silently), so guard on is_dynamic.
        if is_dynamic:
            doc.d1_database_id = d1_database_id
        if indexnow_key and not doc.indexnow_key:
            doc.indexnow_key = indexnow_key
        await doc.save()

    # The site's content just changed, so the knowledge its concierge answers from
    # is now stale. Re-sync in the background: ingest compiles articles and can be
    # slow, and a publish must not wait on it — the site goes live immediately and
    # the concierge catches up a moment later. A preview publish never reaches here
    # (it returns earlier), so a draft never rewrites the live KB.
    _schedule_site_knowledge_sync(doc)
    # The site is live, so every draft of its pocket goes (draft Worker, draft-only
    # data, preview tokens). Same never-fail placement as the sync above.
    _schedule_draft_cleanup(doc, engine=engine, source=source)
    # SC-1: the page the gallery card shows is now a different page, so re-shoot
    # it. Same placement and the same rule as the sync above — the site is
    # already live, so a screenshot may never fail or delay the publish. A
    # preview publish never reaches here, so a draft is never photographed.
    _schedule_site_screenshot(doc)
    # 2026-09-02: and its ICON, on the same trigger and under the same rule. A
    # separate lane from the screenshot rather than a step inside it: this one costs
    # a single GET of a page we already probe, so it must not be gated on Cloudflare
    # Browser Rendering being configured — a deployment that gets no screenshots at
    # all still gets its cards' marks.
    _schedule_site_favicon(doc)
    # The live build now carries ``turnstile_site_key`` (or none): the gateway may
    # enforce that widget from here on, and a first publish whose URL only just
    # became known gets its widget for the next one. Never fails the publish.
    await _turnstile_after_publish(workspace_id, pocket_id, turnstile_site_key)
    return doc


async def _deploy_paw_bundle(
    cf: Any,
    *,
    script_name: str,
    target: str,
    workspace_id: str,
    site_id: str,
    project_dir: str,
    engine: str,
    is_dynamic: bool,
    d1_database_id: str,
    source: dict[str, str] | None,
    confirm_destructive: bool | list[str],
    confirm_do_data_loss: list[str] | None = None,
) -> None:
    """Deploy a ``paw-build.json`` build through ``bundle_deploy`` to ``target``.

    The one bundle path for both targets, so provisioning, binding mapping, secrets
    and migrations cannot drift between them. D1 / KV / R2 are created by the
    provisioner and recorded on the Site doc, which a project publish has ensured
    exists by now. A project's migrations are applied to its D1 after every check,
    before the upload. Durable Objects plan from the doc's applied tag history; the
    history and live classes Cloudflare reports are saved only after the upload
    succeeds (``confirm_do_data_loss`` names classes the owner agreed to lose)."""
    bundle_doc = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
    before_upload = None
    if normalize_engine(engine) == "project" and not is_dynamic:
        before_upload = _project_migrator(
            cf, site_id=site_id, source=source, confirm_destructive=confirm_destructive
        )
    from pocketpaw_ee.sites import do_lock, durable_objects

    stored = durable_objects.DurableObjectState.from_history(
        getattr(bundle_doc, "do_migration_tags", None) or [],
        getattr(bundle_doc, "do_classes", None) or [],
    )

    async def _reconciled() -> durable_objects.DurableObjectState:
        # Cloudflare wins over a stored state that a failed save left behind.
        return await durable_objects.reconcile_state(cf, script_name, target=target, stored=stored)

    do_kw: dict[str, Any] = {}
    if bundle_doc is not None:
        # Awaited by deploy_bundle only for a build that declares Durable Objects.
        do_kw["do_state"] = _reconciled
    if confirm_do_data_loss:
        do_kw["confirm_do_data_loss"] = list(confirm_do_data_loss)

    async def _workspace_do_classes() -> int:
        # DO classes the workspace's OTHER sites hold (the per-workspace quota).
        others = await _SiteDoc.find(
            {"workspace": workspace_id, "do_classes.0": {"$exists": True}}
        ).to_list()
        return sum(len(s.do_classes) for s in others if str(s.id) != str(site_id))

    do_kw["do_quota_used"] = _workspace_do_classes
    if getattr(bundle_doc, "do_throttled", False):
        # The usage sweep's verdict reaches the Worker as PAW_DO_THROTTLED=1.
        do_kw["do_throttled"] = True
    if getattr(bundle_doc, "do_suspended", False):
        do_kw["do_suspended"] = True
    if bundle_doc is not None:

        async def _origins() -> list[str]:
            return await _do_site_origins(cf, bundle_doc, script_name=script_name, target=target)

        # Awaited only for a bundle that declares Durable Objects.
        do_kw["site_origins"] = _origins
    if bundle_doc is not None and (stored.applied_tags or stored.live_classes):
        # A site that has DOs reconciles even when this build dropped them.
        do_kw["do_state"] = await _reconciled()
    # One lock per script: a live settings PATCH must not interleave with the upload.
    async with do_lock.script_lock(script_name):
        result = await _deploy_bundle_call(
            cf,
            script_name=script_name,
            project_dir=project_dir,
            workspace_id=workspace_id,
            d1_database_id=d1_database_id,
            bundle_doc=bundle_doc,
            is_dynamic=is_dynamic,
            before_upload=before_upload,
            target=target,
            do_kw=do_kw,
        )
    tags = tuple(getattr(result, "migration_tags", ()) or ())
    if bundle_doc is not None and (tags or bundle_doc.do_classes):
        # Only now: the upload succeeded, so this is what Cloudflare has applied.
        await _persist_do_state(bundle_doc, tags, tuple(getattr(result, "do_classes", ()) or ()))


async def _persist_do_state(
    doc: Any, tags: tuple[str, ...], classes: tuple[str, ...], *, delay: float = 0.5
) -> None:
    """Save the applied DO tag history and classes, retrying a failed write. Never
    raises: if every try fails, the next publish reconciles from Cloudflare
    (``durable_objects.reconcile_state``), so live classes still need confirming."""
    import asyncio

    for attempt in range(3):
        try:
            await doc.set({"do_migration_tags": list(tags), "do_classes": list(classes)})
            return
        except Exception:  # noqa: BLE001 - retried, then left to reconcile
            if attempt == 2:
                logger.error(
                    "sites: could not save the DO state of site %s; the next publish "
                    "reconciles it from Cloudflare",
                    getattr(doc, "id", "?"),
                    exc_info=True,
                )
                return
            await asyncio.sleep(delay)


async def _deploy_bundle_call(
    cf: Any,
    *,
    script_name: str,
    project_dir: str,
    workspace_id: str,
    d1_database_id: str,
    bundle_doc: Any,
    is_dynamic: bool,
    before_upload: Any,
    target: str,
    do_kw: dict[str, Any],
) -> Any:
    return await bundle_deploy.deploy_bundle(
        cf,
        script_name=script_name,
        build_dir=project_dir,
        salt=workspace_id,
        **do_kw,
        provisioned=bundle_deploy.ProvisionedResources(d1_database_id=d1_database_id),
        provision=(
            _bundle_provisioner(
                bundle_doc,
                cf,
                # A dynamic site's D1 was resolved above; anything else gets its own
                # real database from the provisioner.
                d1_database_id=d1_database_id if is_dynamic else None,
            )
            if bundle_doc is not None
            else None
        ),
        before_upload=before_upload,
        target=target,
        paid=_site_paid(bundle_doc) if bundle_doc is not None else False,
    )


async def _do_site_origins(cf: Any, site: Any, *, script_name: str, target: str) -> list[str]:
    """``PAW_SITE_ORIGINS`` of a published DO site: its public URL (the account
    Worker's workers.dev host, or ``provision_site_url`` on the dispatch target) plus
    every live custom domain, all https. Never the builder origin: the preview proxy
    checks that one itself."""
    if target == bundle_deploy.ACCOUNT_TARGET:
        from pocketpaw_ee.sites.workers_deploy import _workers_dev_host

        host = _workers_dev_host(script_name)
        if not host:
            subdomain = await cf.workers_dev_subdomain()
            host = f"{script_name}.{subdomain}.workers.dev" if subdomain else ""
        base = f"https://{host}" if host else ""
    else:
        base = provision_site_url(str(site.id))
    domains = [
        f"https://{_normalize_hostname(d.hostname)}"
        for d in getattr(site, "domains", None) or []
        if getattr(d, "status", "") == "live"
    ]
    return [o for o in dict.fromkeys([base, *domains]) if o]


async def _refresh_do_origins(site: Any, cf: Any) -> None:
    """Push the site's current ``PAW_SITE_ORIGINS`` to its LIVE script (no redeploy)
    after a custom domain went live or was removed. Best effort: logged, never
    raised, and the next publish sets it anyway."""
    from pocketpaw_ee.sites import durable_objects
    from pocketpaw_ee.sites.delete_cascade import _script_ref

    if not durable_objects.enabled() or not getattr(site, "do_classes", None):
        return
    script, target = _script_ref(site)
    if not script:
        return
    try:
        origins = await _do_site_origins(cf, site, script_name=script, target=target)
        await durable_objects.set_platform_vars_live(
            cf,
            script,
            target=target,
            values={durable_objects.SITE_ORIGINS_VAR: ",".join(origins)},
        )
    except Exception as exc:  # noqa: BLE001 - the domain call must not fail on this
        logger.warning("sites: could not refresh PAW_SITE_ORIGINS on %s: %s", script, exc)


async def _account_worker_url(cf: Any, name: str) -> str:
    """Turn on an API-uploaded account Worker's workers.dev address and return it.

    ``https://<name>.<sub>.workers.dev``, the address ``wrangler deploy`` gives a
    ``workers_dev: true`` site. ``<sub>`` is PAW_CF_WORKERS_SUBDOMAIN when set (the
    same fallback the wrangler path uses), else the account's, read from the API.
    ``""`` when the account has no workers.dev subdomain: the Worker is live but only
    a custom domain can reach it."""
    from pocketpaw_ee.sites.workers_deploy import _workers_dev_host

    await cf.enable_workers_dev(name)
    host = _workers_dev_host(name)
    if not host:
        subdomain = await cf.workers_dev_subdomain()
        host = f"{name}.{subdomain}.workers.dev" if subdomain else ""
    if not host:
        logger.warning("sites: account has no workers.dev subdomain; %s has no public URL", name)
        return ""
    logger.info("sites.workers: deployed project bundle %s -> https://%s", name, host)
    return f"https://{host}"


async def _ai_ready_inputs(
    *, workspace_id: str, site_id: str, site_name: str, deploy_name: str
) -> Any:
    """AV-1 — the ``ai_ready.AiReadyInputs`` a workers deploy writes the AI-ready
    files from. A FIRST publish has no row yet: training stays opted out and a fresh
    IndexNow key is minted (the upsert persists it). The host is the first LIVE custom
    domain, else the row's workers.dev host when it is still this Worker's, else ""
    (``deploy_workers`` derives it from the Worker name and PAW_CF_WORKERS_SUBDOMAIN).
    """
    from urllib.parse import urlparse

    from pocketpaw_ee.sites.ai_ready import AiReadyInputs

    doc = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
    host = next(
        (d.hostname for d in getattr(doc, "domains", None) or [] if d.status == "live"),
        "",
    )
    if not host:
        prior = urlparse(getattr(doc, "url", "") or "").hostname or ""
        if prior.endswith(".workers.dev") and prior.split(".", 1)[0] == deploy_name:
            host = prior
    return AiReadyInputs(
        site_name=site_name,
        description=(getattr(doc, "description", None) or "").strip(),
        ai_training_allowed=bool(getattr(doc, "ai_training_allowed", False)),
        indexnow_key=getattr(doc, "indexnow_key", "") or secrets.token_hex(16),
        host=host,
    )


async def _embed_concierge_bar(
    *,
    workspace_id: str,
    pocket_id: str,
    site_id: str,
    signed_key: str,
    project_dir: str,
    engine: str,
) -> None:
    """Write the concierge embed snippet into the built pages, before they deploy.

    A site we generated, with a concierge we auto-provisioned, used to ship with no
    concierge on it: the bar was embedded ONLY by a snippet the dashboard printed
    for a human to copy-paste, and nothing here ever wrote it. This is that missing
    step. It runs between the build and the deploy, so the artifact that goes live
    already carries the bar — no second deploy, no post-publish patch.

    Whether the site HAS a concierge is read off its EXISTING doc
    (``concierge_created_at``, CR-12). A first publish has no doc, and so no
    concierge and no bar: nothing here creates one. The owner creates it
    explicitly, and the next publish embeds it.

    FAILURE-SOFT, and that is the whole point of the try/except: this sits in the
    middle of a live publish. A site going live matters more than its bar, so an
    unreadable build tree, a store that will not answer, or anything else escaping
    here logs and lets the publish continue to deploy.
    """
    try:
        from pocketpaw_ee.cloud.auth.site_keys import concierge_exists
        from pocketpaw_ee.paw_bar import embed
        from pocketpaw_ee.sites.engines import resolve_static_output_rel

        doc = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
        concierge_enabled = False if doc is None else bool(doc.concierge_enabled)
        has_concierge = doc is not None and concierge_exists(doc)

        # Does this site's PLAN sell a concierge (feat/sites-concierge-entitlement)?
        # Resolved here rather than inside ``concierge_snippet`` because this is the
        # function that owns the Site doc — ``entitlements`` may not import
        # ``models.site`` (EE cloud rule 2), and ``embed`` has no business loading it.
        #
        # A no-op unless ``sites_enforced()`` — ``billing_enforced`` OR the
        # sites-only ``sites_billing_enforced``. With both off (OSS / self-host, and
        # every in-repo deploy today) this stays True and the publish path is byte
        # for byte what it was.
        #
        # Fail-closed on a FIRST publish, the same way the badge stamper does: no doc
        # means no ``plan_tier``, which resolves to the free floor and ships the page
        # bar-less. The opposite default would embed a bar on every brand-new site
        # regardless of plan, and that bar would 403 every visitor — a broken
        # concierge is worse than none.
        #
        # ``pending`` IS ENTITLED HERE, and only here — belt and braces beside the
        # ordering fix in ``activate_site``.
        #
        # That fix (flip the status BEFORE ``_deploy_site_doc``) closes the
        # charge-first window this function used to land in. This mapping covers the
        # OTHER direction the publish path can produce it: ``_apply_site_plan``
        # stamps ``plan_tier`` / ``subscription_status`` AFTER ``publish()`` has
        # already deployed, and a republish onto a paid tier resets a live site to
        # "pending" until the new sub confirms. Both mean a paying customer can
        # reach this line with "pending" on the doc.
        #
        # Getting it wrong here is expensive and silent: the page ships with no
        # loader script, and NOTHING re-runs this embed afterwards, so it stays
        # bar-less until some unrelated publish. Found by review before it shipped.
        #
        # It does not weaken the RUNTIME gate, which is what actually enforces:
        # ``auth.site_keys.concierge_available`` still refuses "pending" on every
        # visitor request, and a test pins that. A site deployed with a bar but not
        # yet activated serves a bar that declines until the webhook lands — seconds,
        # and self-correcting in the right direction. The inverse (refuse at publish,
        # allow at runtime) does not self-correct at all.
        concierge_entitled = True
        from pocketpaw_ee.cloud.billing.enforcement import sites_enforced_for

        if await sites_enforced_for(workspace_id):
            from pocketpaw_ee.cloud.entitlements import service as entitlements_service

            status = getattr(doc, "subscription_status", None)
            concierge_entitled = entitlements_service.resolve_site_entitlements(
                site_id=site_id,
                workspace_id=workspace_id,
                plan_tier=getattr(doc, "plan_tier", None),
                # See above: the charge-first deploy runs while the status is still
                # "pending". Read it as active for the EMBED decision only.
                subscription_status="active" if status == "pending" else status,
                concierge_enabled=True,  # asking the PLAN; the switch is read above
            ).concierge_entitled

        snippet = await embed.concierge_snippet(
            workspace_id=workspace_id,
            pocket_id=pocket_id,
            site_key=signed_key,
            # The SAME base the generated capture endpoint posts leads to. Deriving
            # the loader URL from it (instead of a CDN constant) is what makes a
            # locally served site get a working localhost URL, and means there is
            # only one env var to move when the deploy moves.
            api_base=_capture_base(),
            concierge_enabled=concierge_enabled,
            concierge_entitled=concierge_entitled,
            concierge_exists=has_concierge,
        )
        if not snippet:
            # Say WHY when the reason is billing. This early return is the exact
            # shape of the 2026-07-30 provisioning bug documented above ("with no
            # log line, because the empty snippet returns early") — a page ships
            # bar-less and nothing anywhere records it. The other four gates are
            # ordinary states a reader can infer from the site; "the plan does not
            # sell this" is the one nobody would think to check, and it is the one
            # a support ticket will be about.
            if not concierge_entitled:
                logger.info(
                    "sites: site %s published without its concierge — the plan does "
                    "not include one",
                    site_id,
                )
            return

        # HE-4: where the deployable pages live differs by engine — the SvelteKit
        # adapter output for ripple and dynamic svelte, ``build`` for a STATIC svelte
        # site (SL-1, adapter-static), the project dir itself for html. Resolved off
        # the artifact because the svelte answer is a property of the site, not the
        # engine name — and injecting into the wrong root silently embeds nothing.
        root = Path(project_dir, resolve_static_output_rel(project_dir, engine))
        changed = embed.inject_into_tree(root, snippet)
        logger.info(
            "sites: embedded the concierge bar into %d page(s) of site %s",
            len(changed),
            site_id,
        )
    except Exception:  # noqa: BLE001 — a site going live matters more than its bar
        logger.warning(
            "sites: could not embed the concierge bar for site %s — publishing without it",
            site_id,
            exc_info=True,
        )


# PH-5: longest partner name the co-brand pill shows before it is shortened.
# Measured headless (Chrome, system-ui, 375px viewport): the fixed text around the
# name already takes ~250px. At 13 a mixed-case name keeps 8-23px to the left
# edge and an all-caps one just fits (~0px); 20 ran 24-47px off-screen. 13 rather
# than 12 so a typical shop name ("Sharma Prints") shows whole. ponytail: a
# character cap, not a width cap — a name of only wide glyphs ("MMMM…") can still
# clip; a per-variant max-width + ellipsis in the lock is the upgrade.
_COBRAND_NAME_MAX = 13


async def _stamp_free_badge(
    *,
    workspace_id: str,
    site_id: str,
    project_dir: str,
    engine: str,
) -> None:
    """Stamp the attribution badge onto the built pages, before they deploy.

    The sibling of ``_embed_concierge_bar`` — same seam (between build and deploy,
    so the artifact that lands is already right), same output-root resolution —
    with the OPPOSITE failure posture, which is the entire point.

    ``_embed_concierge_bar`` swallows everything because a site going live matters
    more than its bar. This one swallows NOTHING. The badge is what the paid
    per-site tier sells the removal of, so a badge that fails open is not an
    enforcement mechanism: the exploit is to make injection fail and keep the free
    unbadged site. ``BadgeInjectionError`` therefore propagates and the publish
    aborts before deploy — a site that cannot be badged does not ship.

    The site's billing fields are read off its EXISTING doc and resolved by
    ``entitlements.resolve_site_entitlements``, which is where the "may this site
    drop its badge" rule lives — not off ``plan_tier`` alone. A paid
    tier whose subscription is cancelled, pending, or was never charged at all
    keeps its ``plan_tier``, so reading the tier by itself hands those sites a
    free badge removal.

    A FIRST publish reaches here BEFORE the Site doc is inserted, exactly as the
    concierge embed above documents, so "no doc" must mean "free" rather than
    "skip" — the opposite default would ship every brand-new site unbadged, which
    is the bug this whole module exists to prevent.

    VS-3 adds the OWNER's half: an entitled site ships clean only while
    ``Site.badge_hidden`` is True. The flag can only ever ADD the badge (entitled
    AND hidden is the one way to skip it), so a free site's stored preference is
    irrelevant and the posture stays fail-closed. ``getattr`` defaulting to True is
    the legacy contract: a row written before the field existed skips the badge
    exactly as it did before.

    PH-5 adds the PARTNER case, checked before that skip: a partner-sold site
    (``partner_client_id``) on an ACTIVE partner-only rung, whose workspace profile
    has a ``footer_name``, carries the co-brand mark instead of nothing. Partner
    rungs grant badge removal, so without this ordering they would ship unmarked.
    Same injector, lock and sentinels as the badge — the shop's own CSS cannot hide
    its credit by accident, and a republish swaps badge <-> co-brand when the site
    lapses to free or is sold. A lapsed partner site fails the active check and
    falls through to the free badge.
    """
    from pocketpaw_ee.cloud.billing import site_plans
    from pocketpaw_ee.cloud.entitlements import service as entitlements_service
    from pocketpaw_ee.sites import badge
    from pocketpaw_ee.sites.engines import resolve_static_output_rel

    doc = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
    # ``getattr`` carries the no-doc case on its own: a first publish has no Site
    # row yet, and ``getattr(None, "plan_tier", None)`` is already the fail-closed
    # answer. The defaults here ARE the first-publish contract — an absent tier and
    # an absent subscription resolve to free-and-badged.
    ent = entitlements_service.resolve_site_entitlements(
        site_id=site_id,
        workspace_id=workspace_id,
        plan_tier=getattr(doc, "plan_tier", None),
        subscription_status=getattr(doc, "subscription_status", None),
        concierge_enabled=bool(getattr(doc, "concierge_enabled", True)),
    )
    root = Path(project_dir, resolve_static_output_rel(project_dir, engine))

    if (
        getattr(doc, "partner_client_id", None)
        and ent.subscription_active
        and getattr(site_plans.site_scoped_tier(ent.plan_tier), "partner_only", False)
    ):
        from pocketpaw_ee.cloud.partners import service as partners_service

        profile = await partners_service.partner_profile_for_workspace(workspace_id)
        footer_name = (getattr(profile, "footer_name", "") or "").strip()
        if footer_name:
            # The pill is fixed and nowrap, so a long name would run off a phone
            # screen: show a shortened name, keep the full one in the aria-label.
            shown = (
                footer_name
                if len(footer_name) <= _COBRAND_NAME_MAX
                else footer_name[: _COBRAND_NAME_MAX - 1].rstrip() + "…"
            )
            changed = badge.inject_into_tree(
                root,
                text=f"Made by {shown} · Paw Sites by PocketPaw",
                href=badge.PARTNERS_HREF,
                label=f"Made by {footer_name} · Paw Sites by PocketPaw",
            )
            logger.info(
                "sites: stamped the partner co-brand mark onto %d page(s) of site %s",
                len(changed),
                site_id,
            )
            return

    if not ent.badge_required and bool(getattr(doc, "badge_hidden", True)):
        logger.info(
            "sites: site %s is on paid tier %s with an active subscription and the "
            "owner hid the badge — not stamping",
            site_id,
            ent.plan_tier,
        )
        return

    changed = badge.inject_into_tree(root)
    logger.info(
        "sites: stamped the attribution badge onto %d page(s) of site %s",
        len(changed),
        site_id,
    )


# VS-2: how long a listing of the account's Worker scripts is reused. Only new sites
# read it, and the unique index plus the pre-deploy guard are the real protection, so
# a few minutes of staleness costs little.
_ACCOUNT_SCRIPTS_TTL_S = 300.0
_account_scripts_cache: tuple[float, frozenset[str]] | None = None


def _cf_account_client() -> Any | None:
    """A Cloudflare client for ACCOUNT-level calls only, or None without credentials.

    ``_cf_client`` also demands ``PAW_CF_ZONE_ID``, which listing the account's Worker
    scripts does not use, so a workers deploy with no zone configured would skip the
    account check entirely. This needs only the account id and the token."""
    import os

    from pocketpaw_ee.sites.cloudflare_client import CloudflareClient

    account_id = os.environ.get("PAW_CF_ACCOUNT_ID")
    api_token = os.environ.get("PAW_CF_API_TOKEN")
    if not (account_id and api_token):
        return None
    return CloudflareClient(
        account_id=account_id,
        api_token=api_token,
        zone_id="",
        dispatch_namespace=os.environ.get("PAW_CF_DISPATCH_NAMESPACE", "paw-sites"),
    )


async def account_script_names(*, refresh: bool = False) -> frozenset[str]:
    """Every Worker script name in the Cloudflare account, cached for a few minutes.

    FAILS OPEN: with Cloudflare unconfigured (local dev, tests) or the listing erroring,
    it returns an empty set and logs. Refusing every first publish because a list call
    failed would take publishing off the air, while the unique ``slug`` index and
    ``_refuse_foreign_worker`` still stand between a name and a script we do not own.
    A failed read is not cached, so the next publish asks again."""
    global _account_scripts_cache
    now = time.monotonic()
    if not refresh and _account_scripts_cache is not None and _account_scripts_cache[0] > now:
        return _account_scripts_cache[1]
    try:
        client = _cf_account_client()
        if client is None:
            logger.warning(
                "sites: no Cloudflare account credentials (PAW_CF_ACCOUNT_ID / "
                "PAW_CF_API_TOKEN); choosing a site address without the account check"
            )
            return frozenset()
        names = frozenset(await client.list_account_scripts())
    except Exception:  # noqa: BLE001 - fail open, see the docstring
        logger.warning(
            "sites: could not list the Cloudflare account's Worker scripts; "
            "choosing a site address without that check",
            exc_info=True,
        )
        return frozenset()
    _account_scripts_cache = (now + _ACCOUNT_SCRIPTS_TTL_S, names)
    return names


async def _reserve_first_publish_slug(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    site_id: str,
    signed_key: str,
    site_name: str,
    builder_origin: str | None,
) -> str | None:
    """Give a site its name-based address on its FIRST ``workers`` publish (VS-2).

    Returns the Worker name the row stored BEFORE this call when that name has never
    been deployed under AND was not claimed here (``slug != worker_name``), so the
    caller can guard it; None otherwise. Claims nothing for:

    * a row that already stores a ``worker_name`` (slugged earlier, or operator-set);
    * a row that has deployed before (``url`` or ``deployed``) -- every legacy site.
      Its Worker is ``paw-site-<id>`` and moving it would change a live address.
      ``deployed`` as well as ``url`` because a WfP site with no sites domain has
      ``deployed=True, url=""``.

    A first publish reaches the deploy with NO row, so the claim INSERTS it, shaped
    exactly like ``_enqueue_static_build``'s pre-deploy row (undeployed, capture config
    seeded). The post-deploy upsert then takes its update branch, re-reads the row and
    keeps ``slug`` / ``worker_name``. A row that exists (a draft, a pending charge-first
    site, a queued async build) is claimed with an atomic update that only matches while
    ``worker_name`` is still unset.

    If every candidate is taken, it logs and leaves the name unset, so the site deploys
    under ``paw-site-<id>`` as before. A naming collision must never fail a publish.
    """
    from pocketpaw_ee.sites import slug as slug_mod

    oid = ObjectId(site_id)
    doc = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
    if doc is not None and doc.worker_name:
        if doc.url or doc.deployed:
            return None
        # A name this row claimed itself: the claim refused every name the account
        # listed, so a script under it now is ours, from a first deploy that failed
        # after wrangler created it. Guarding it would 409 the site forever.
        if doc.slug == doc.worker_name:
            return None
        return doc.worker_name
    if doc is not None and (doc.url or doc.deployed):
        return None

    taken_in_account = await account_script_names()
    for candidate in slug_mod.candidates(site_name):
        if slug_mod.validate(candidate) is not None or candidate in taken_in_account:
            continue
        # global-read: workers.dev is one namespace for the whole account, so an
        # address is taken no matter which workspace holds it. A cheap pre-check only:
        # the unique index is the guarantee, and the DuplicateKeyError arm below does
        # the same job when this read misses, so no test can tell them apart.
        if await _SiteDoc.find_one({"slug": candidate}) is not None:
            continue
        # VS-4: nor one another site is renaming to, nor one another workspace gave up
        # within the hold window. Pre-checks again; the verify after the write is what
        # closes the slug / slug_pending race.
        if await _SiteDoc.find_one({"slug_pending": candidate}) is not None:
            continue
        if await _slug_held_from(candidate, workspace_id):
            continue
        try:
            if doc is None:
                await _SiteDoc(
                    id=oid,
                    workspace=workspace_id,
                    pocket_id=pocket_id,
                    owner=user_id,
                    name=site_name,
                    script_name=site_id,
                    deployed=False,
                    url="",
                    signed_key=signed_key,
                    builder_origin=builder_origin or "",
                    allowed_origins=_default_allowed_origins(),
                    event_mapping=_DEFAULT_EVENT_MAPPING,
                    slug=candidate,
                    worker_name=candidate,
                ).insert()
            else:
                result = await _SiteDoc.get_pymongo_collection().update_one(
                    {"_id": oid, "workspace": workspace_id, "worker_name": None},
                    {"$set": {"slug": candidate, "worker_name": candidate}},
                )
                if result.matched_count == 0:
                    # Another publish of this site claimed a name first; keep it.
                    return None
        except DuplicateKeyError:
            # Lost a race for this address (or, with no row, for the row itself).
            # Re-read: if the row now exists with a name, that publish won and its
            # name stands; otherwise try the next candidate.
            doc = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
            if doc is not None and doc.worker_name:
                return None
            continue
        # VS-4: write-then-verify against the OTHER field. A rename reserving this name
        # as ``slug_pending`` is not seen by the ``slug`` index; see
        # ``_address_claimed_by_other_site`` for why both sides re-reading after their
        # own write means at most one of them keeps the name.
        if await _address_claimed_by_other_site("slug_pending", candidate, oid):
            await _SiteDoc.get_pymongo_collection().update_one(
                {"_id": oid, "slug": candidate},
                {"$set": {"slug": None, "worker_name": None}},
            )
            doc = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
            continue
        await _release_hold(candidate)
        logger.info("sites: site %s claimed the address %s", site_id, candidate)
        return None

    logger.warning(
        "sites: no free address for site %s (%r); deploying under its legacy Worker name",
        site_id,
        site_name,
    )
    return None


async def _refuse_foreign_worker(name: str) -> None:
    """Refuse to deploy a never-deployed site under a name that already exists.

    Reached only for a name the row stored BEFORE this publish, has never deployed
    under, and did not claim through the slug path (an operator set it). A claimed
    name whose first deploy failed after wrangler created the script is skipped by
    the caller: that script is this site's own.
    If a script by that name is in the account now, it is not provably ours, and
    ``wrangler deploy`` would silently replace it. A name claimed during this publish
    does not come here: the claim already skipped every name the account listed.

    Reads the account FRESH rather than from the cache, because this is the last check
    before an overwrite. Fails open like the listing itself."""
    if name in await account_script_names(refresh=True):
        raise ConflictError(
            "sites.worker_name_conflict",
            f"A Worker named {name!r} already exists in the Cloudflare account, and "
            "this site has never deployed under it. Refusing to overwrite it.",
        )


# ── VS-4: renaming a site's address ──────────────────────────────────────────

# How many alternatives ``check_slug_availability`` tries before giving up on a
# suggestion. Each costs a Mongo read or two, and this answers a keystroke.
_SLUG_SUGGESTION_TRIES = 8
# At most this many ACCEPTED rename requests per site in any rolling window.
_SLUG_RENAME_LIMIT = 3
_SLUG_RENAME_WINDOW = timedelta(hours=24)


def _as_utc(value: datetime) -> datetime:
    """Mongo hands back naive UTC datetimes; compare them as aware ones."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


async def _live_hold(slug: str) -> Any | None:
    """The unexpired ``ReleasedSlug`` hold on ``slug``, or None. An expired hold is
    the same as no hold: the row may linger until a claim deletes it."""
    from pocketpaw_ee.cloud.models.released_slug import ReleasedSlug

    row = await ReleasedSlug.find_one({"slug": slug})
    if row is None or _as_utc(row.hold_until) <= datetime.now(UTC):
        return None
    return row


async def _slug_held_from(slug: str, workspace_id: str) -> bool:
    """True when another workspace gave ``slug`` up within its hold window. The
    workspace that released it may take it back at any time."""
    hold = await _live_hold(slug)
    return hold is not None and hold.workspace_id != workspace_id


async def _release_hold(slug: str) -> None:
    """Drop any hold on ``slug`` once a site has claimed it (own-workspace or
    expired; a live hold for another workspace never reaches a claim)."""
    from pocketpaw_ee.cloud.models.released_slug import ReleasedSlug

    await ReleasedSlug.get_pymongo_collection().delete_many({"slug": slug})


async def _address_claimed_by_other_site(field: str, slug: str, oid: ObjectId) -> bool:
    """Does a site other than ``oid`` hold ``slug`` in ``field`` (``slug`` or
    ``slug_pending``)? The VERIFY half of write-then-verify.

    An address is unique across TWO fields: a site's live ``slug`` and every site's
    ``slug_pending``. Each field has its own partial unique index, which settles two
    writers of the same field, but no index spans both, so a rename reserving ``X`` as
    pending and a first publish claiming ``X`` as its slug could both succeed. Each of
    those writers therefore writes its own field FIRST, then calls this for the other
    field, and undoes its write and backs off on a hit. Because every writer reads only
    after its own write has landed, in any interleaving the later reader sees the
    earlier writer: at most one keeps the name. Both may back off (each saw the other),
    which is safe -- the rename answers 409 and the claim tries its next candidate.

    Reads the raw collection, fresh, and never from a cache.
    """
    # global-read: workers.dev is one namespace for the whole account, so an address
    # is taken whichever workspace holds it.
    found = await _SiteDoc.get_pymongo_collection().find_one(
        {field: slug, "_id": {"$ne": oid}}, {"_id": 1}
    )
    return found is not None


async def _slug_unavailable_reason(slug: str, *, workspace_id: str, own: Any | None) -> str | None:
    """Why ``slug`` (already normalized) cannot be this site's address, or None.

    ``invalid`` / ``reserved`` from ``slug.validate``; ``taken`` when another site
    serves at it, is renaming to it, or deploys under it, or a Worker by that name is
    in the Cloudflare account; ``held`` when another workspace released it within 30
    days. ``own`` (the site asking, when there is one) may keep its own current or
    pending name."""
    from pocketpaw_ee.sites import slug as slug_mod
    from pocketpaw_ee.sites.workers_deploy import site_worker_name

    error = slug_mod.validate(slug)
    if error is not None:
        return error.reason
    if own is not None and slug in (own.slug, own.slug_pending):
        return None
    query: dict[str, Any] = {
        "$or": [{"slug": slug}, {"slug_pending": slug}, {"worker_name": slug}],
    }
    if own is not None:
        query["_id"] = {"$ne": own.id}
    # global-read: see ``_address_claimed_by_other_site``.
    if await _SiteDoc.get_pymongo_collection().find_one(query, {"_id": 1}) is not None:
        return "taken"
    if own is not None and await _owns_redirect(slug, own.id):
        # One of this site's own old addresses, redirecting to it: it may take it back.
        return None
    if slug in await account_script_names() and (own is None or site_worker_name(own) != slug):
        return "taken"
    if await _slug_held_from(slug, workspace_id):
        return "held"
    return None


async def check_slug_availability(
    *, workspace_id: str, raw: str, site_id: str | None = None
) -> SlugAvailability:
    """``GET /sites/slug-available``: normalize ``raw`` and say whether it is free.

    With ``site_id`` (tenant-scoped, 404 otherwise) the site's own current and pending
    names read as available. When not available, ``suggestion`` is the first free name
    from ``slug.candidates``, looking at no more than ``_SLUG_SUGGESTION_TRIES``."""
    from pocketpaw_ee.sites import slug as slug_mod

    own = await _load(workspace_id, site_id) if site_id else None
    normalized = slug_mod.normalize(raw)
    reason = await _slug_unavailable_reason(normalized, workspace_id=workspace_id, own=own)
    if reason is None:
        return SlugAvailability(available=True, normalized=normalized)
    suggestion = None
    for tries, candidate in enumerate(slug_mod.candidates(normalized)):
        if tries >= _SLUG_SUGGESTION_TRIES:
            break
        if candidate == normalized:
            continue
        if await _slug_unavailable_reason(candidate, workspace_id=workspace_id, own=own) is None:
            suggestion = candidate
            break
    return SlugAvailability(
        available=False, normalized=normalized, reason=reason, suggestion=suggestion
    )


_SLUG_REFUSALS = {
    "taken": ("sites.slug_taken", "That address is already taken."),
    "held": (
        "sites.slug_held",
        "That address was released by another workspace recently and is on hold.",
    ),
}


async def reserve_slug_rename(*, workspace_id: str, site_id: str, raw: str) -> SiteResponse:
    """``PUT /sites/{id}/slug``: reserve a new address, applied on the NEXT publish.

    * ``raw`` normalizes like the availability check; an invalid name is a 422
      (``sites.slug_invalid``), a reserved one a 409 (``sites.slug_reserved``), a taken
      or held one a 409 (``sites.slug_taken`` / ``sites.slug_held``).
    * Workers lane only (``sites.slug_unsupported_lane``, 409): the address IS the
      Worker name there, and nothing else has one. And only for a site that has
      published (``sites.slug_needs_publish``, 409): a draft gets its address from
      its name on the first publish.
    * The current slug clears any pending rename; the current pending slug is a no-op.
      Neither counts against the limit, which is 3 accepted requests per site per
      rolling 24h (``sites.slug_rate_limited``, 429).
    """
    from pocketpaw_ee.sites import slug as slug_mod

    site = await _load(workspace_id, site_id)
    if _deploy_mode() != "workers":
        raise ConflictError(
            "sites.slug_unsupported_lane",
            "Site addresses can only be changed on the workers.dev deploy lane.",
        )
    if not (site.url or site.deployed):
        raise ConflictError(
            "sites.slug_needs_publish",
            "Publish the site first. A new site takes its address from its name on "
            "its first publish.",
        )
    normalized = slug_mod.normalize(raw)
    error = slug_mod.validate(normalized)
    if error is not None:
        if error.reason == "invalid":
            raise ValidationError("sites.slug_invalid", error.message)
        raise ConflictError("sites.slug_reserved", error.message)

    if normalized == site.slug:
        # Back to the name it already has: cancel whatever rename was waiting.
        if site.slug_pending is not None:
            await site.set({"slug_pending": None})
        return _to_response(await _load(workspace_id, site_id))
    if normalized == site.slug_pending:
        return _to_response(site)

    now = datetime.now(UTC)
    recent = [t for t in site.slug_changes if _as_utc(t) > now - _SLUG_RENAME_WINDOW]
    if len(recent) >= _SLUG_RENAME_LIMIT:
        raise RateLimited(
            "sites.slug_rate_limited",
            f"A site's address can be changed {_SLUG_RENAME_LIMIT} times a day. "
            "Try again tomorrow.",
        )
    reason = await _slug_unavailable_reason(normalized, workspace_id=workspace_id, own=site)
    if reason is not None:
        raise ConflictError(*_SLUG_REFUSALS[reason])

    coll = _SiteDoc.get_pymongo_collection()
    previous = {"slug_pending": site.slug_pending, "slug_changes": list(site.slug_changes)}
    try:
        # Conditional on the pending name this request read, so two renames of one
        # site cannot both think they replaced the same value.
        result = await coll.update_one(
            {"_id": site.id, "workspace": workspace_id, "slug_pending": site.slug_pending},
            {"$set": {"slug_pending": normalized, "slug_changes": [*recent, now]}},
        )
    except DuplicateKeyError:
        # Another site reserved the same name between the check and this write; the
        # ``slug_pending`` index let exactly one of us have it.
        raise ConflictError(*_SLUG_REFUSALS["taken"]) from None
    if result.matched_count == 0:
        raise ConflictError(
            "sites.slug_changed", "This site's address changed while saving. Try again."
        )
    if await _address_claimed_by_other_site("slug", normalized, site.id):
        # A first publish claimed it as its live slug in the same instant. Undo only
        # our own write (still ours if slug_pending is still this name) and back off.
        await coll.update_one({"_id": site.id, "slug_pending": normalized}, {"$set": previous})
        raise ConflictError(*_SLUG_REFUSALS["taken"])
    logger.info("sites: site %s reserved the address %s", site_id, normalized)
    # no-event: no Site event type exists; update_site_metadata emits none either.
    return _to_response(await _load(workspace_id, site_id))


async def cancel_slug_rename(*, workspace_id: str, site_id: str) -> SiteResponse:
    """``DELETE /sites/{id}/slug/pending``: drop a waiting rename. Idempotent. The
    request it cancels still counts toward the daily limit."""
    site = await _load(workspace_id, site_id)
    if site.slug_pending is not None:
        await site.set({"slug_pending": None})
        site = await _load(workspace_id, site_id)
    # no-event: no Site event type exists; update_site_metadata emits none either.
    return _to_response(site)


async def _pending_rename(*, workspace_id: str, site_id: str) -> Any | None:
    """The row when this publish should move the site to ``slug_pending``: a rename is
    waiting and the site has deployed before (a draft never gets one, see
    ``reserve_slug_rename``). None otherwise."""
    from pocketpaw_ee.sites.workers_deploy import site_worker_name

    doc = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
    if doc is None or not doc.slug_pending or not (doc.url or doc.deployed):
        return None
    if doc.slug_pending == site_worker_name(doc):
        return None
    return doc


async def _owns_redirect(name: str, site_id: Any) -> bool:
    """Is ``name`` one of this site's old addresses, now redirecting to it?"""
    from pocketpaw_ee.sites import slug_redirect

    return await slug_redirect.owns_redirect(name, str(site_id))


async def _refuse_taken_pending_name(name: str, *, site_id: Any) -> None:
    """Refuse to deploy a rename onto a Worker name that exists in the account now.

    Unlike VS-2's claimed-name exemption, a renaming site already has a live Worker
    under its OLD name, so a script under the pending name is not the residue of its
    own first deploy. It is either a Worker someone created since the reserve, which
    ``wrangler deploy`` would silently replace, or what a failed rename left when
    even its cleanup failed. Overwriting the first is unrecoverable; the second costs
    the owner one cancel. So refuse, keep ``slug_pending``, and say how to get out.
    The one script it may replace is the site's OWN redirect (taking an old address
    back). Reads the account FRESH, and fails open like the listing."""
    if await _owns_redirect(name, site_id):
        # Taking an old address back: drop the row BEFORE the deploy overwrites the
        # redirect Worker, so nothing ever sweeps the site's own Worker.
        from pocketpaw_ee.sites import slug_redirect

        await slug_redirect.forget(name, site_id=str(site_id))
        return
    if name in await account_script_names(refresh=True):
        raise ConflictError(
            "sites.slug_taken",
            f"A Worker named {name!r} now exists in the Cloudflare account, so this "
            "site cannot move to that address. Cancel the pending rename or choose "
            "another address, then publish again.",
        )


async def _discard_worker(name: str, *, reason: str, force: bool = False) -> bool:
    """Delete an account-level Worker, best effort. Logs WARNING and returns False on
    any failure: every caller is cleaning up after something that already happened.
    ``force`` for a script that holds Durable Objects."""
    try:
        client = _cf_account_client()
        if client is None:
            raise RuntimeError("no Cloudflare account credentials")
        await client.delete_account_script(name, **({"force": True} if force else {}))
    except Exception:  # noqa: BLE001 - cleanup only; the caller's outcome stands
        logger.warning(
            "sites: could not delete the Worker %s after %s; it may need removing by hand",
            name,
            reason,
            exc_info=True,
        )
        return False
    return True


async def _apply_rename(doc: Any, *, new_name: str, url: str) -> None:
    """Finish a rename the deploy just shipped under ``new_name`` (VS-4).

    The order is the contract:
      1. Re-point every custom-domain route to the new Worker, IN PLACE (``PUT``,
         same id and pattern). If any fails, put back the ones already moved, delete
         the new Worker, and raise: the doc is untouched, ``slug_pending`` stays, and
         the old Worker still answers every address. A route that cannot be put back
         still points at the new Worker, so then the new Worker is KEPT (deleting it
         would take that domain down) and the failure is logged at ERROR.
      2. Record the new name on the row with a targeted write, BEFORE the post-deploy
         upsert re-reads it, so that full-document save carries it instead of undoing it.
      3. Replace the old Worker with a redirect to the new address for the hold
         period (``slug_redirect``), and point the site's earlier old addresses at the
         new one too, so a chain of renames collapses. If the redirect cannot deploy,
         delete the old Worker instead. Neither failure fails the publish.
      4. Hold a real old slug for 30 days. ``paw-site-<id>`` is never held.
    """
    from pocketpaw_ee.cloud.models.released_slug import HOLD_DAYS, ReleasedSlug
    from pocketpaw_ee.sites import slug as slug_mod
    from pocketpaw_ee.sites.workers_deploy import site_worker_name

    old_name = site_worker_name(doc)
    old_slug = doc.slug
    routed = [d for d in doc.domains if d.cf_route_id]
    moved: list[Any] = []
    cf: Any = None
    try:
        if routed:
            cf = _cf_client()
        for dom in routed:
            await cf.update_worker_route(
                dom.cf_route_id, pattern=_route_pattern(dom.hostname), script=new_name
            )
            moved.append(dom)
    except Exception:
        restored = True
        for dom in moved:
            try:
                await cf.update_worker_route(
                    dom.cf_route_id, pattern=_route_pattern(dom.hostname), script=old_name
                )
            except Exception:  # noqa: BLE001 - keep restoring the rest
                restored = False
                logger.error(
                    "sites: rename of site %s failed and route %s (%s) could not be "
                    "pointed back at %s; it still targets %s",
                    doc.id,
                    dom.cf_route_id,
                    dom.hostname,
                    old_name,
                    new_name,
                    exc_info=True,
                )
        if restored:
            await _discard_worker(new_name, reason="a failed rename re-point")
        else:
            logger.error(
                "sites: keeping Worker %s because a custom domain still routes to it",
                new_name,
            )
        raise

    await _SiteDoc.get_pymongo_collection().update_one(
        {"_id": doc.id},
        {"$set": {"slug": new_name, "worker_name": new_name, "url": url, "slug_pending": None}},
    )
    await _release_hold(new_name)
    logger.info("sites: site %s moved from %s to %s", doc.id, old_name, new_name)

    await _redirect_old_address(doc, old_name=old_name, new_name=new_name, url=url)

    if old_slug and not slug_mod.has_reserved_prefix(old_slug):
        now = datetime.now(UTC)
        await ReleasedSlug.get_pymongo_collection().replace_one(
            {"slug": old_slug},
            {
                "slug": old_slug,
                "site_id": str(doc.id),
                "workspace_id": doc.workspace,
                "released_at": now,
                "hold_until": now + timedelta(days=HOLD_DAYS),
            },
            upsert=True,
        )


async def _redirect_old_address(doc: Any, *, old_name: str, new_name: str, url: str) -> None:
    """Step 3 of ``_apply_rename``: the old address 301s to ``url`` for the hold period.

    The site may have just taken one of its own old names back, in which case its
    deploy replaced that redirect Worker and only the row goes. Every other redirect
    the site owns is re-pointed at ``url``. A redirect that cannot deploy (bad target,
    Cloudflare refusal, no credentials) falls back to deleting the old Worker, the
    behaviour before redirects existed. A Durable Object site cannot redirect (its old
    script's classes would be dropped), so its old Worker is force-deleted, logged at
    ERROR. A name some site claims is never replaced (deploy_redirect says so)."""
    from pocketpaw_ee.cloud.models.released_slug import HOLD_DAYS
    from pocketpaw_ee.sites import slug_redirect

    site_id = str(doc.id)
    if getattr(doc, "do_classes", None):
        # A replacement without the old script's Durable Object classes is refused,
        # so a DO site's old address cannot redirect: it stops, said loudly.
        logger.error(
            "sites: site %s holds Durable Objects, so its old address %s cannot redirect "
            "to %s; deleting the old Worker, the old link stops working",
            site_id,
            old_name,
            url,
        )
        await _discard_worker(old_name, reason="a rename of a Durable Object site", force=True)
        return
    try:
        await slug_redirect.forget(new_name, site_id=site_id)
        client = _cf_account_client()
        if client is None:
            raise RuntimeError("no Cloudflare account credentials")
        await slug_redirect.deploy_redirect(
            client,
            name=old_name,
            site_id=site_id,
            workspace_id=doc.workspace,
            url=url,
            days=HOLD_DAYS,
        )
    except Exception:  # noqa: BLE001 - the site already moved; the old address just stops
        logger.warning(
            "sites: could not redirect %s to %s; deleting it instead", old_name, url, exc_info=True
        )
        await _discard_worker(old_name, reason="a rename")
        return
    try:
        await slug_redirect.retarget_site(client, site_id=site_id, url=url, skip=old_name)
    except Exception:  # noqa: BLE001 - older redirects still answer, one hop longer
        logger.warning(
            "sites: could not re-point the older redirects of %s", site_id, exc_info=True
        )


async def _site_worker_name_for(*, workspace_id: str, site_id: str) -> str:
    """The Worker script name a ``workers`` publish of this site deploys under (VS-1).

    ``workers_deploy.site_worker_name`` over the existing row. A FIRST publish reaches
    the deploy before its ``Site`` row is inserted, so "no doc" takes the same legacy
    derivation the accessor falls back to -- ``paw-site-<id>``. Its own ``find_one``
    for the reason ``_site_counts_pageviews`` gives for its own: one read per question
    on a path that runs a full build."""
    from pocketpaw_ee.sites import workers_deploy as workers_deploy_mod

    doc = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
    if doc is None:
        # Intentionally the raw derivation: there is no row to read a stored name
        # from, and this is the name the accessor itself falls back to.
        return workers_deploy_mod.worker_name(site_id)
    return workers_deploy_mod.site_worker_name(doc)


async def _site_counts_pageviews(*, workspace_id: str, site_id: str) -> bool:
    """May this site's visitors be counted? Resolved from its OWN per-site plan.

    The publish path's read of ``entitlements.site_analytics_entitled`` (SA-2), which
    is where the RULE lives — this function only fetches the two billing fields that
    predicate takes. The read endpoint (SA-4) calls the same predicate over the same
    fields, which is the whole reason it is a named function rather than a condition
    written twice: a site whose publish counted but whose read refuses is a customer
    paying for a blank chart.

    A SEPARATE DOCUMENT READ from ``_stamp_free_badge``'s, deliberately. Sharing one
    would mean threading a resolved object through two seams with opposite failure
    postures — the badge aborts a publish, this one only decides a config key — and
    this file already reads the doc per question (the concierge embed and the D1 id do
    the same). One extra ``find_one`` on a path that runs a full site build is not the
    cost worth trading that clarity for.

    Fails closed on a missing doc, exactly as the badge does and for a related reason.
    A FIRST publish reaches here before the ``Site`` row is inserted, so "no doc" has
    to mean "free": ``getattr(None, "plan_tier", None)`` is already that answer. The
    consequence is a real one and belongs on screen rather than buried here — a site's
    first publish never counts, and nothing backfills what was not recorded.
    """
    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    doc = await _SiteDoc.find_one({"_id": ObjectId(site_id), "workspace": workspace_id})
    entitled = entitlements_service.site_analytics_entitled(
        plan_tier=getattr(doc, "plan_tier", None),
        subscription_status=getattr(doc, "subscription_status", None),
    )
    if not entitled:
        logger.info(
            "sites: site %s is not entitled to visitor analytics — deploying with no counter",
            site_id,
        )
    return entitled


def _with_deployed_host(allowed_origins: list[str], url: str) -> list[str]:
    """Ensure a site's OWN deployed host is on its capture/concierge allowlist.

    ``_default_allowed_origins`` seeds localhost only, so a site that deploys to a
    real host had a bar its own visitors were refused by: ``resolve_site_key``'s
    origin gate and the frame's ``frame-ancestors`` CSP both read this list, and
    both fail closed. The host is derived from the URL WE just deployed to — never
    from user input, never a wildcard — and appended only when missing, so a
    re-publish does not grow the list and a connected custom domain (appended by
    ``add_domain``) survives untouched.
    """
    host = _embed_deployed_host(url)
    if not host:
        return allowed_origins
    hosts = _normalize_origin_hosts(allowed_origins)
    if host not in hosts:
        hosts.append(host)
    return hosts


def _embed_deployed_host(url: str) -> str:
    """The bare host of a deployed URL. Thin indirection over ``embed.deployed_host``
    so the host-shape rule lives with the rest of the embed logic and this module
    keeps its lazy-import convention for reaching into paw_bar."""
    from pocketpaw_ee.paw_bar.embed import deployed_host

    return deployed_host(url)


def _schedule_site_knowledge_sync(site: _SiteDoc) -> None:
    """Fire the background site→pocket-KB sync. Non-async, never blocks, never
    raises. Looked up through the module so tests can patch it, mirroring
    ``_schedule_native_prewarm``.

    The try/except is the point: this is called from the tail of a LIVE deploy, so
    anything that escapes here would fail a publish of a site that is already
    deployed and serving. A concierge with stale knowledge is a much smaller problem
    than a publish that reports failure after succeeding.
    """
    try:
        from pocketpaw_ee.sites.kb_ingest import schedule_site_knowledge_sync

        schedule_site_knowledge_sync(site)
    except Exception:  # noqa: BLE001 — never fail a live publish over a KB sync
        logger.warning(
            "sites.kb: could not schedule knowledge sync for site %s",
            getattr(site, "id", "?"),
            exc_info=True,
        )


def _schedule_draft_cleanup(site: _SiteDoc, *, engine: str, source: Any) -> None:
    """Purge every draft of a freshly-published site's pocket (``draft_worker``,
    behind ``PAW_SITES_DRAFT_WORKERS``). Non-async, never raises: a cleanup that
    cannot start is left to the draft sweeper, never a failed publish. A project
    publish records its content hash so the builder shows the live site for it
    instead of building a new draft."""
    try:
        from pocketpaw_ee.sites import draft_worker

        if not draft_worker.enabled():
            return
        published_hash = ""
        if normalize_engine(engine) == "project" and isinstance(source, dict):
            from pocketpaw_ee.sites import project_build

            published_hash = project_build.project_content_hash(source)
        draft_worker.schedule_purge(
            str(site.pocket_id),
            workspace_id=str(site.workspace),
            reason="published",
            published_hash=published_hash,
            published_url=getattr(site, "url", "") or "",
            # The deploy has returned: an open-draft after this moment survives the purge.
            published_at=datetime.now(UTC),
        )
    except Exception:  # noqa: BLE001 - never fail a live publish over draft cleanup
        logger.warning(
            "sites.draft: could not schedule draft cleanup for site %s",
            getattr(site, "id", "?"),
            exc_info=True,
        )


def _schedule_site_screenshot(site: _SiteDoc) -> None:
    """Fire the background screenshot of a freshly-deployed site (SC-1). Non-async,
    never blocks, never raises. Looked up through the module so tests can patch it,
    mirroring ``_schedule_site_knowledge_sync`` directly above.

    The try/except is the whole point, and it is a stronger requirement here than
    for the KB sync: this is called from the tail of a LIVE deploy, so anything
    escaping would fail a publish of a site that is already deployed and serving —
    and unlike a sync, the work behind it is a paid, quota'd, remote browser render
    that WILL time out or 400 sooner or later. A card with no picture is not a
    problem worth failing a publish over.
    """
    try:
        from pocketpaw_ee.sites.screenshot import schedule_site_screenshot

        schedule_site_screenshot(site)
    except Exception:  # noqa: BLE001 — never fail a live publish over a screenshot
        logger.warning(
            "sites.screenshot: could not schedule capture for site %s",
            getattr(site, "id", "?"),
            exc_info=True,
        )


def _schedule_site_favicon(site: _SiteDoc) -> None:
    """Fire the background lookup of a LIVE site's own icon, for the gallery card's
    mark chip. Non-async, never blocks, never raises. Looked up through the module so
    tests can patch it, mirroring ``_schedule_site_screenshot`` directly above.

    Its own scheduler rather than a step inside the screenshot's, because the two
    have different dependencies and different failure modes. A screenshot needs
    Cloudflare Browser Rendering — paid, quota'd, and unconfigured in plenty of
    deployments; an icon needs one GET of a page the readiness probe has already
    proved is serving. Folding this into the screenshot would mean every deployment
    without Browser Rendering also lost its cards' marks, for no reason.

    The try/except is the same requirement as the screenshot's and no weaker: this
    runs from the tail of a LIVE deploy, so anything escaping fails a publish of a
    site that is already deployed and serving — in exchange for an icon.
    """
    try:
        from pocketpaw_ee.sites.favicon import schedule_site_favicon

        schedule_site_favicon(site)
    except Exception:  # noqa: BLE001 — never fail a live publish over an icon
        logger.warning(
            "sites.favicon: could not schedule icon lookup for site %s",
            getattr(site, "id", "?"),
            exc_info=True,
        )


def _schedule_draft_screenshot(site: _SiteDoc) -> None:
    """Fire the background screenshot of a freshly minted DRAFT site (SC-2). Non-async,
    never blocks, never raises. Looked up through the module so tests can patch it,
    mirroring ``_schedule_site_screenshot`` directly above.

    The try/except matters just as much here as on the live path, for a different
    reason: ``create_draft_site`` is called from the tail of a site CREATE and from
    the tail of a zip/from-url IMPORT, and the import call site does NOT wrap it. An
    escaping error would fail an import whose files are already safely persisted, in
    exchange for a picture on a gallery card.
    """
    try:
        from pocketpaw_ee.sites.screenshot import schedule_draft_screenshot

        schedule_draft_screenshot(site)
    except Exception:  # noqa: BLE001 — never fail a create over a thumbnail
        logger.warning(
            "sites.screenshot: could not schedule draft capture for site %s",
            getattr(site, "id", "?"),
            exc_info=True,
        )


def _schedule_draft_screenshot_for_pocket(*, workspace_id: str, pocket_id: str) -> None:
    """Fire the background draft capture for a pocket's Site doc (SC-2), from the tail
    of a PREVIEW build. Non-async, never blocks, never raises.

    By pocket rather than by doc because a preview's return value is transient and
    never persisted — the doc worth recording a picture on is the draft minted at
    create, which the capture resolves for itself. The try/except keeps a preview
    (the builder's inner loop, run on every edit) from ever failing over a thumbnail.
    """
    try:
        from pocketpaw_ee.sites.screenshot import schedule_draft_screenshot_for_pocket

        schedule_draft_screenshot_for_pocket(workspace_id=workspace_id, pocket_id=pocket_id)
    except Exception:  # noqa: BLE001 — never fail a preview over a thumbnail
        logger.warning(
            "sites.screenshot: could not schedule draft capture for pocket %s",
            pocket_id,
            exc_info=True,
        )


# Why a connected site's card cannot be photographed, keyed on
# ``foreign_grounding.crawlable_origin``'s reason. Each tells the owner what to do.
_NO_FOREIGN_ORIGIN = (
    "sites.preview_unavailable",
    "This connected site has no domain to photograph. Add and verify the site's "
    "domain, then refresh the preview.",
)
_FOREIGN_PREVIEW_ERRORS: dict[str, tuple[str, str]] = {
    "origin_unverified": (
        "sites.origin_unverified",
        "We can only photograph a connected site at a domain you've verified. Verify "
        "the site's domain, then refresh the preview.",
    ),
    "origin_verification_stale": (
        "sites.origin_verification_stale",
        "The proof that you control this site's domain has expired. Verify the "
        "domain again, then refresh the preview.",
    ),
}


async def refresh_site_preview(*, workspace_id: str, site_id: str) -> SitePreviewRefreshResponse:
    """Re-capture a site's card image NOW, and report what happened (SC-3).

    The manual half of the preview policy. Automatic capture fires on every
    successful deploy, which covers the case that matters (the design changed), but
    it cannot cover a capture that FAILED — Cloudflare unconfigured at the time,
    quota exhausted, a render that timed out — or a draft whose markup only became
    buildable after it was minted. Without this the only way to fix a card was to
    republish an unchanged site.

    Deliberately the mirror image of the deploy path on the one axis that matters:
    **this one raises.** ``safe_take_*`` exists so a picture can never cost anybody
    a publish; here a person pressed a button and is waiting, so a Cloudflare
    failure must reach them as an error rather than a 200 carrying the same stale
    url they were trying to replace. The unsafe forms are called on purpose.

    Also deliberately SYNCHRONOUS. A remote browser render takes seconds, which is
    too long to block a publish and exactly right for a request whose entire
    purpose is the answer.

    Routes itself the same way the automatic path does, through
    ``screenshot.capture_target``: a site with a url is photographed live, a
    connected (``foreign_origin``) site is photographed at its verified origin, and
    a draft is photographed from its own markup. A connected site with no verified,
    fresh origin raises ``sites.origin_unverified`` /
    ``sites.origin_verification_stale`` (``sites.preview_unavailable`` when it has
    no origin at all) with advice to verify the domain, and nothing is rendered.
    Tenant-scoped via ``_load``, so another workspace's site is a 404, never a
    render.

    Runs the same readiness gate the deploy path does, on a SHORT budget, and reports
    a page that is not serving as its own ``sites.preview_not_serving`` — see the
    comment at the branch. This is also the recovery path for a capture the deploy
    path DECLINED: when an edge takes longer than the post-deploy budget to come up,
    the card is deliberately left without a picture, and this is what fills it in.
    """
    from pocketpaw_ee.sites.screenshot import (
        _READY_DELAYS_MANUAL,
        capture_target,
        take_draft_screenshot,
        take_site_screenshot,
        wait_until_serving,
    )

    site = await _load(workspace_id, site_id)

    target = await capture_target(site)
    if target.foreign and not target.url:
        # A connected site has no markup of ours to fall back on: its only page is
        # the customer's, and we may only point a browser at a host they proved.
        raise ValidationError(*_FOREIGN_PREVIEW_ERRORS.get(target.reason, _NO_FOREIGN_ORIGIN))
    url = target.url
    if url:
        # The readiness gate, run HERE as well as inside the capture, purely so this
        # path can name what went wrong. ``take_site_screenshot`` reports every
        # decline the same way — with "" — and the two declines need opposite
        # advice: a site with nothing renderable yet should be published, while a
        # site that IS published and merely still coming up should just be retried.
        # On a short budget, because a person is watching a spinner: the deploy
        # path's minute is right for a background task and wrong for a request.
        if not await wait_until_serving(url, delays=_READY_DELAYS_MANUAL, foreign=target.foreign):
            raise ValidationError(
                "sites.preview_not_serving",
                "The site isn't answering yet. A deploy can take a moment to go "
                "live at the edge — try the refresh again shortly.",
            )
        if target.foreign:
            # A connected site's card also carries the customer's page title and
            # icon; one safe fetch of the homepage refreshes both. Best-effort: a
            # failed read keeps the stored values and never changes this
            # endpoint's error contract, which is about the picture.
            from pocketpaw_ee.sites import connected_card

            try:
                await connected_card.refresh_card_meta(site)
            except Exception:  # noqa: BLE001
                logger.warning(
                    "sites.preview_refresh: title/icon refresh failed for site %s",
                    site_id,
                    exc_info=True,
                )
        # A single confirming probe immediately before the paid render, so the gate
        # has no bypass path: every call into ``take_site_screenshot`` is gated.
        image_url = await take_site_screenshot(site, ready_delays=())
    else:
        image_url = await take_draft_screenshot(site)

    if not image_url:
        # The capture declined rather than failed: a draft with nothing renderable
        # yet, or a build this deployment has not opted into (see
        # ``draft_markup.build_allowed``). Returning 200 with the previous url would
        # report success for a refresh that did not happen, and a 500 would blame
        # the server for a site that simply has no page to photograph.
        raise ValidationError(
            "sites.preview_unavailable",
            "There's nothing to photograph yet — publish the site, or open its "
            "preview once so there's a page to capture.",
        )

    return SitePreviewRefreshResponse(site_id=site_id, preview_image_url=image_url)


# How long a Site may sit in ``provision_status="provisioning"`` before a new
# publish stops treating it as in-flight. A real dynamic provision (D1 create,
# migration, build, deploy) has been measured at ~5 minutes, so this is generous;
# it exists purely so a job that was never consumed or died mid-flight cannot
# brick the pocket permanently.
_PROVISION_STALE_AFTER = timedelta(minutes=30)


def _provisioning_is_stale(doc: Any) -> bool:
    """True when a ``provisioning`` Site's last update is older than the window.

    Missing/unreadable timestamps read as STALE: a doc we cannot date is far more
    likely to be a leftover than a live job, and the failure modes are asymmetric
    — a redundant enqueue costs one idempotent job, while a stuck guard costs the
    pocket every future publish.
    """
    stamp = getattr(doc, "provision_started_at", None)
    if stamp is None:
        return True
    try:
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        return datetime.now(UTC) - stamp > _PROVISION_STALE_AFTER
    except (AttributeError, TypeError, ValueError):
        return True


async def _provision_dynamic_site(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    site_id: str,
    signed_key: str,
    site_name: str,
    builder_origin: str | None,
) -> _SiteDoc:
    """DP0-4 — the DYNAMIC half of ``_deploy_site_doc``: stand the site up
    ASYNCHRONOUSLY via the durable ``provision_site`` job instead of deploying inline.

    A dynamic site is backed by a per-tenant Cloudflare D1 that must be created,
    migrated, and bound BEFORE the Worker can serve — work the ``provision_site`` job
    owns (create D1 → build with the real id → migrate → deploy → mark provisioned).
    So rather than build/deploy here, this:

      1. ENSURES the ONE canonical Site doc for ``(workspace, pocket_id)`` exists in
         ``provision_status="provisioning"`` (``deployed=False``, ``url=""`` — the job
         flips those on finalize), mirroring the fields the static upsert seeds on a
         first publish (script_name / owner / signed_key / capture defaults).
      2. SINGLE-FLIGHT: if the doc is ALREADY ``provisioning``, it does NOT enqueue a
         second job — a double-publish is a no-op that returns the in-progress
         provisioning response (without a fresh job id).
      3. DISPATCHES the ``provision_site`` job (``params={}`` — the job re-reads the
         pocket's spec itself; ``validate_job_params({})`` passes with no schema).

    Returns the Site doc in ``provisioning`` state, carrying the enqueued job id on the
    transient ``_provision_job_id`` PrivateAttr so ``_to_response`` surfaces it. Both
    publish entry points (the free ``publish`` and the charge-first ``activate_site``)
    reach this through ``_deploy_site_doc``, so both get the async behaviour; each does
    its own post-processing on the returned doc (plan stamp / sub-active), which is a
    plain ``_SiteDoc`` exactly as before — only ``deployed``/``provision_status`` differ.
    """
    oid = ObjectId(site_id)
    doc = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})

    # SINGLE-FLIGHT: a publish while the site is already provisioning must not enqueue
    # a second job — return the in-progress provisioning response as a no-op. (We do
    # not resolve the in-flight job id here; the caller can poll the site's status.)
    #
    # BOUNDED, because an unbounded guard is a trap. If the job is never consumed
    # (no worker running) or dies without writing a terminal status, the doc stays
    # "provisioning" forever and EVERY later publish of that pocket is silently a
    # no-op — the pocket becomes permanently unpublishable with no error anywhere
    # to see. Two sites on the rig were bricked exactly this way (2026-07-31).
    # After the stale window we treat the previous attempt as lost and fall through
    # to enqueue a fresh one: a genuinely in-flight job is far shorter than this,
    # and the job is idempotent (the D1 id is persisted before the build and reused
    # on retry).
    if doc is not None and doc.provision_status == "provisioning":
        if _provisioning_is_stale(doc):
            logger.warning(
                "sites: site %s has been provisioning since %s — treating that job "
                "as lost and re-enqueueing, rather than no-op'ing every publish "
                "of this pocket forever",
                doc.id,
                getattr(doc, "provision_started_at", None),
            )
        else:
            doc._provision_job_id = None
            return doc

    # Ensure the canonical doc exists in ``provisioning`` state. leave ``deployed`` /
    # ``url`` for the job to finalize; seed the same identity/capture fields the static
    # upsert seeds so the site is coherent while it provisions.
    if doc is None:
        doc = _SiteDoc(
            id=oid,
            workspace=workspace_id,
            pocket_id=pocket_id,
            owner=user_id,
            name=site_name,
            script_name=site_id,
            deployed=False,
            url="",
            signed_key=signed_key,
            provision_status="provisioning",
            provision_started_at=datetime.now(UTC),
            builder_origin=builder_origin or "",
            allowed_origins=_default_allowed_origins(),
            event_mapping=_DEFAULT_EVENT_MAPPING,
        )
        await doc.insert()
    else:
        # Re-publish of a not-currently-provisioning dynamic site (e.g. a failed /
        # provisioned one re-run): reset to ``provisioning`` and refresh the identity
        # fields. Preserve the stored ``signed_key`` (the capture endpoint verifies
        # against it) and any connected domain / allowlist. Clear any captured
        # pending-deploy inputs — the charge-first webhook has already handed off to
        # the job, so the snapshot is no longer needed.
        doc.pocket_id = pocket_id
        doc.owner = user_id
        doc.name = site_name
        doc.script_name = site_id
        doc.deployed = False
        doc.url = ""
        doc.provision_status = "provisioning"
        doc.provision_started_at = datetime.now(UTC)
        doc.pending_deploy_inputs = {}
        await doc.save()

    # DISPATCH the durable provision job. Lazy import keeps the sites service free of
    # an eager jobs/arq import at module load (mirrors the billing/pockets lazy
    # imports). ``params={}`` — the job re-reads the pocket spec; no params needed.
    from pocketpaw_ee.cloud.jobs import service as jobs_service

    result = await jobs_service.dispatch_job(
        workspace_id=workspace_id,
        pocket_id=pocket_id,
        action="provision_site",
        job_name="provision_site",
        params={},
        triggered_by=user_id,
    )
    doc._provision_job_id = result.get("job_id")
    return doc


# ---------------------------------------------------------------------------
# SL-3 — the async static publish.
# ---------------------------------------------------------------------------


def build_runs_async(
    engine: str | None,
    *,
    source: dict[str, Any] | None = None,
    pattern: str | None = None,
) -> bool:
    """Does publishing this site ENQUEUE its build instead of running it inline?

    True for the engines whose ephemeral-lane artifact can actually be DEPLOYED. That is
    react, and — since SL-4 — a STATIC svelte site. The predicate is about the ARTIFACT,
    not about the queue, and every line below follows from that:

    * ``html`` runs no build at all (``needs_node_build`` is False), so there is nothing
      to enqueue. Flipping it would add a queue wait to the one engine that never needed
      one.
    * ``ripple`` builds on adapter-cloudflare unconditionally. Its pages are rendered by a
      ``_worker.js`` whose imports sit OUTSIDE the tarred directory, so the artifact
      cannot serve — which is not a guess: it is why ``truth_lane`` refuses to even
      PREVIEW one (``REASON_WORKER_RENDERED``). Queueing it would replace a working
      publish with one nothing can deploy.
    * ``react`` emits a prerendered, assets-only ``dist`` with no server entry, so the tar
      is the whole deployable site.
    * ``svelte`` DEPENDS ON THE SITE, and reading that dependency is the whole of SL-4.

    ── WHAT CHANGED FOR SVELTE, AND WHY THE OLD REASON NO LONGER HOLDS ──────────────────

    This docstring used to say static svelte was excluded "because which adapter ran is a
    property of the built SITE and is not knowable at enqueue time — only after the
    build". That premise was wrong, and it was wrong in a checkable way. The adapter is
    picked by ``paw-sites/src/index.ts`` from ``parseBindings(...).isDynamic``, computed
    from ``objects``/``sources``/``actions``/``auth`` — which ride the publish as sibling
    keys on the ``source`` envelope (``generator_client._SVELTE_BINDING_KEYS``) and are in
    this function's hand before a queue slot is spent. Nothing has to be built to know.

    So the fork is:

      * static svelte  → adapter-static     → ``build``, self-contained, NO worker → QUEUE
      * dynamic svelte → adapter-cloudflare → worker-rendered, cannot serve       → INLINE

    THE DYNAMIC ANSWER IS THE LOAD-BEARING ONE. ``_deploy_site_doc`` forks a dynamic site
    to ``_provision_dynamic_site`` before it ever reaches here, but that fork calls
    ``_is_dynamic``, which reads the ``ripple_spec`` — and a svelte pocket carries its
    bindings on the ``source`` envelope instead, so for svelte that fork sees only the
    ``pattern == "dynamic"`` stamp. An unstamped dynamic svelte pocket therefore arrives
    here looking static to every check that came before, and a gate keying on the engine
    name alone would queue it and deploy a worker shell that cannot start. Both signals
    are read for that reason, not for symmetry.

    ``source`` DEFAULTING TO None ANSWERS "QUEUED" FOR SVELTE, deliberately. The caller
    that has no source in scope is ``cloud/surface/handlers/sites.py::_publish_runs_async``,
    which documents why it degrades that way: telling the agent a build is queued when the
    publish was inline costs one extra click, while telling it a url is live when the build
    is still queued announces a page that does not exist yet — on a first publish there is
    no url at all, and on a re-publish the url still serves the PREVIOUS page. The publish
    path itself always holds the source and never relies on this default.

    Widen this further ONLY together with the artifact: the moment an adapter-cloudflare
    artifact can serve, ripple and dynamic svelte belong here too, and this predicate is
    the one place that changes.
    """
    normalized = normalize_engine(engine)
    if normalized == "react":
        return True
    if normalized != "svelte":
        return False
    # PP-1: a static svelte pocket that declares author packages or carries an
    # authored build-shell file (``requires_sandbox``) goes to the sandbox lane
    # WHATEVER the staging flag says. Its install must never run on the API host
    # (``generator_client.HostInstallRefused`` refuses it there), so the inline path is
    # not an option for it; the flag only decides for pockets with nothing to install
    # beyond the vetted toolchain. A DYNAMIC one still falls through to the checks
    # below and stays inline — where the host guard refuses it, honestly, until the
    # worker-rendered artifact can deploy from the lane.
    if (
        source is not None
        and requires_sandbox(source)
        and pattern != "dynamic"
        and not svelte_source_is_dynamic(source)
    ):
        return True
    if not svelte_async_build_enabled():
        return False
    if pattern == "dynamic":
        return False
    if source is None:
        return True
    return not svelte_source_is_dynamic(source)


def svelte_async_build_enabled() -> bool:
    """Is the static svelte track routed to the ephemeral build lane? (SL-4)

    ``PAW_SITES_SVELTE_ASYNC_BUILD``, DEFAULT OFF. Read per call rather than cached at
    import so an operator can flip it without a redeploy, and so a test can set it with
    ``monkeypatch.setenv`` and get the behaviour it asked for.

    ── WHY THIS SHIPS BEHIND A FLAG AND react DID NOT ──────────────────────────────────

    Not caution for its own sake. Moving a svelte publish into the lane DROPS TWO
    PUBLISH-TIME CHECKS that an inline publish runs, because ``paw-sites``'s
    ``runWorkerdSmokeRender`` is what performs them and it does not exist inside the
    sandbox:

      1. The known-workerd-marker scan. RECOVERED — the wrapper now greps the full build
         log for the same markers ``generator_client._WORKERD_SSR_MARKERS`` carries and
         fails the build on a hit, so this one is not lost. It is better than the inline
         check on one axis: the wrapper reads the WHOLE log, while the sentinel only ever
         carries a tail.
      2. The RESTING-VISIBILITY guard (``checkRestingVisibility`` /
         ``judgeRestingVisibility``) — the check that a marketing page is not blank at
         rest. NOT recovered. It judges a CLEAN build by reading the prerendered
         ``index.html`` and the emitted CSS, so nothing about a non-zero exit code
         substitutes for it, and porting it to Python would make a third implementation of
         a rule that already exists twice.

    react never had either check, so the lane cost it nothing. svelte has both today, and
    a default-on flip would have removed one of them from every marketing site the product
    publishes without anything failing to say so.

    THE FLAG IS THEREFORE A STAGING DEVICE, NOT A PERMANENT SWITCH. Turning it on is safe
    and useful right now — the offload is real and the lane's own gates (build exit,
    artifact verification, the server-entry refusal) all apply. Making it the DEFAULT is
    blocked on giving the lane a resting-visibility verdict, whose clean shape is a
    ``paw-sites-gen`` subcommand that judges an already-built tree, invoked by the worker
    on the unpacked artifact. That is a paw-sites change plus a vendor refresh, so it is
    its own PR in its own repo rather than a silent gap here.
    """
    import os

    raw = os.environ.get("PAW_SITES_SVELTE_ASYNC_BUILD", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


async def _enqueue_static_build(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    site_id: str,
    signed_key: str,
    site_name: str,
    ripple_spec: dict[str, Any] | None,
    theme: dict[str, Any],
    engine: str,
    source: dict[str, str] | None,
    assets: dict[str, str] | None,
    pattern: str | None,
    builder_origin: str | None,
    keeps_client_bundle: bool,
    gate_built_output: bool = False,
) -> _SiteDoc:
    """Enqueue a static site's build and return immediately (SL-3).

    ``gate_built_output`` rides the job's ``deploy_inputs`` to the worker, whose deploy
    (``deploy_prebuilt_site``) then runs the publish gate on the built tree before
    anything goes live; a refusal settles the row ``deploy_failed:publish_blocked``.

    The async half of ``_deploy_site_doc``. It ensures the ONE canonical Site doc for
    ``(workspace, pocket_id)`` exists, stamps the build lifecycle onto it, and hands the
    build to the ephemeral lane. The worker calls back into
    :func:`deploy_prebuilt_site` when the artifact is ready, so the deploy, the upsert
    and the post-deploy scheduling all still happen exactly once, in one place.

    A RE-PUBLISH DOES NOT TAKE THE LIVE SITE DOWN, and that is the important difference
    from ``_provision_dynamic_site``, which sets ``deployed=False`` / ``url=""`` while
    its job runs. Here the previous deploy is still serving the moment a rebuild is
    queued, so clearing those fields would report a working site as not-live for the
    length of a build. ``build_status`` carries the in-flight state instead — the wire
    contract the frontend already codes to ("a site can be live and simultaneously
    mid-rebuild").

    Returns the doc carrying ``build_status`` / ``build_started_at`` / ``build_job_id``,
    which ``_to_response`` surfaces so the client has something to poll. On a
    single-flight no-op (a build is genuinely already in flight) the doc comes back
    unchanged, still carrying the in-flight build's own job id — the caller is watching
    the right build, just not a new one.
    """
    # Lazy import: keeps the sites service free of an eager arq/Redis dependency at
    # module load, and breaks the cycle (``build_job`` imports this module).
    from pocketpaw_ee.sites import build_job
    from pocketpaw_ee.sites.generator_client import build_generator_input

    oid = ObjectId(site_id)
    doc = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
    if doc is None:
        doc = _SiteDoc(
            id=oid,
            workspace=workspace_id,
            pocket_id=pocket_id,
            owner=user_id,
            name=site_name,
            script_name=site_id,
            # A first publish has nothing serving yet, so this is honest rather than
            # pessimistic: the worker flips both when the deploy succeeds.
            deployed=False,
            url="",
            signed_key=signed_key,
            builder_origin=builder_origin or "",
            allowed_origins=_default_allowed_origins(),
            event_mapping=_DEFAULT_EVENT_MAPPING,
        )
        await doc.insert()
    else:
        # Refresh only the identity fields a re-publish legitimately changes. NOT
        # ``deployed`` / ``url`` (the prior deploy is still live), NOT
        # ``allowed_origins`` / ``domains`` / ``signed_key`` (a connected domain and the
        # capture key must survive a rebuild).
        doc.pocket_id = pocket_id
        doc.owner = user_id
        doc.name = site_name
        doc.script_name = site_id
        await doc.save()

    turnstile_kwargs = await _turnstile_build_kwargs(workspace_id, pocket_id)
    generator_input = build_generator_input(
        engine=engine,
        theme=theme,
        site_id=site_id,
        title=site_name,
        capture_api_base=_capture_base(),
        capture_signed_key=signed_key,
        ripple_spec=ripple_spec,
        source=source,
        assets=assets,
        builder_origin=builder_origin,
        keeps_client_bundle=keeps_client_bundle,
        **turnstile_kwargs,
    )
    # The inputs the worker hands back to ``deploy_prebuilt_site`` so the deploy tail
    # runs with exactly what this publish captured, not with whatever the pocket's
    # draft has become by the time the build finishes.
    deploy_inputs = {
        "workspace_id": workspace_id,
        "user_id": user_id,
        "pocket_id": pocket_id,
        "site_id": site_id,
        "signed_key": signed_key,
        "site_name": site_name,
        "engine": engine,
        "pattern": pattern,
        "builder_origin": builder_origin,
        **turnstile_kwargs,
    }
    if gate_built_output:
        deploy_inputs["gate_built_output"] = True

    # An enqueue failure PROPAGATES. The helper rolls the row to a terminal status
    # first, so the site stays republishable, and the raise becomes the 5xx the user
    # sees. Returning success for a build that was never queued is the one outcome
    # worse than a failed publish: the row would read in-progress forever and the UI
    # would poll a job that does not exist.
    job_id = await build_job.enqueue_site_build(
        doc,
        engine=engine,
        generator_input=generator_input,
        deploy_inputs=deploy_inputs,
    )
    logger.info(
        "sites: queued the build for site %s (pocket %s, engine %s) as job %s",
        site_id,
        pocket_id,
        engine,
        job_id,
    )
    # Re-read so the response carries what the enqueue just wrote (the helper stamps
    # through a targeted ``set``, so the in-memory doc this function holds is stale).
    fresh = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
    return fresh if fresh is not None else doc


async def deploy_prebuilt_site(
    *,
    project_dir: str,
    deploy_inputs: dict[str, Any],
    _local_deploy: Callable[[str, str], str] | None = None,
    _workers_deploy: Callable[..., Any] | None = None,
) -> _SiteDoc:
    """Finish a publish whose build already happened elsewhere (SL-3).

    The seam the build worker calls once it has materialised the artifact. It runs
    ``_deploy_site_doc``'s tail — concierge embed → deploy → canonical upsert →
    knowledge sync + screenshot — against the prebuilt tree, so there is exactly ONE
    implementation of "what happens after a site is built" and the async path cannot
    drift from the inline one.

    ``deploy_inputs`` is the dict ``_enqueue_static_build`` put in the job payload, so
    the deploy uses what the PUBLISH captured. The worker passes no injection seams, so
    ``PAW_CF_DEPLOY_MODE`` selects the target exactly as it does inline (local mode still
    serves from ``local_server.deploy_local``); the two underscore-prefixed parameters
    exist only so a test can drive this seam without a real deploy target, mirroring
    ``publish``'s own ``_local_deploy`` / ``_workers_deploy``.
    """
    return await _deploy_site_doc(
        ripple_spec=None,
        theme={},
        prebuilt_project_dir=project_dir,
        local_deploy=_local_deploy,
        workers_deploy=_workers_deploy,
        **deploy_inputs,
    )


async def _load(workspace_id: str, site_id: str) -> _SiteDoc:
    # Guard the cast: a malformed site_id is not a 500. bson raises InvalidId
    # (TypeError for non-str/bytes inputs); both mean "no such site".
    try:
        oid = ObjectId(site_id)
    except (InvalidId, TypeError):
        raise NotFound("site", site_id)
    doc = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
    if doc is None:
        raise NotFound("site", site_id)
    return doc


async def site_entitlements(*, workspace_id: str, site_id: str) -> SiteEntitlementsResponse:
    """What this site is allowed to do, resolved — the read the UI needs to disable
    a control and explain itself instead of offering it and rendering the 402.

    ``resolve_site_entitlements`` has answered most of this since BC-9 and nothing
    exposed it per site, so the frontend fetched entitlements nowhere and could only
    discover a refusal by attempting the action.

    The domain slot answer comes from ``_hostname_cap_exceeded`` — the SAME function
    ``add_domain`` calls — rather than a second copy of the rule here. Two copies
    would eventually disagree, and the failure mode is the ugly direction: a button
    that looks enabled and 402s. The allowance is per site, so nothing a sibling
    site holds can close this one's slot.

    ``max_domained_sites`` reports what the PLAN grants, while
    ``domain_slots_available`` reports what the gate will actually do. They differ when
    enforcement is off: nothing is capped operationally even though the tier still
    has a number. Reporting both keeps the plan card honest without making the
    button lie.
    """
    # ``_load`` is the tenant-scoped read the rest of this module uses: a missing,
    # cross-tenant, or malformed site id raises NotFound rather than leaking one
    # workspace's entitlements to another.
    doc = await _load(workspace_id, site_id)

    from pocketpaw_ee.cloud.auth.site_keys import concierge_plan_entitled
    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    resolved = entitlements_service.resolve_site_entitlements(
        site_id=site_id,
        workspace_id=workspace_id,
        plan_tier=getattr(doc, "plan_tier", None),
        subscription_status=getattr(doc, "subscription_status", None),
        concierge_enabled=bool(getattr(doc, "concierge_enabled", False)),
    )
    from pocketpaw_ee.cloud.billing.enforcement import load_partner

    # PH-1: one partner read serves both gates below, matching the public seams.
    partner = await load_partner(workspace_id)
    exceeded, _hosts, _limit = await _hostname_cap_exceeded(doc, partner=partner)

    return SiteEntitlementsResponse(
        site_id=site_id,
        plan_tier=resolved.plan_tier,
        subscription_active=resolved.subscription_active,
        badge_required=resolved.badge_required,
        custom_domain=resolved.custom_domain,
        max_domained_sites=resolved.max_domained_sites,
        # Retained on the wire for older clients; nothing is counted any more.
        domained_sites_used=0,
        # A site with no custom-domain capability at all has no slot either, however
        # few hostnames it holds — otherwise the UI would enable the button for a
        # tier that cannot hold a domain and hand back
        # ``billing.custom_domain_not_entitled``.
        domain_slots_available=resolved.custom_domain and not exceeded,
        # Echoed straight off the resolver. There is no second condition to AND in
        # here — unlike the domain slot, whose plan grant and this site's hostname room
        # are two different questions, analytics has no per-workspace count to exhaust.
        analytics=resolved.analytics,
        # NOT echoed off the resolver: the owner page reads this to decide whether a
        # concierge may be created, so it must give the answer the public seams
        # give, which honours ``sites_enforced()`` (off = every plan sells it).
        concierge_entitled=concierge_plan_entitled(doc, partner=partner),
        concierge_enabled=resolved.concierge_enabled,
        # Echoed off the resolver like analytics, and for the same reason there is
        # nothing to AND in: the download spends no per-workspace allowance. Note this
        # is the PER-SITE capability and not the workspace's source visibility — see
        # the DTO docstring for why a UI must not substitute one for the other.
        project_download=resolved.project_download,
    )


async def download_site_project(
    *, workspace_id: str, site_id: str, user_id: str
) -> project_zip.ProjectZip:
    """This site's project as an archive (GET /sites/{site_id}/project).

    Three steps in a fixed order, and the order is the contract.

    TENANCY FIRST, through ``_load``, so a missing, malformed or cross-tenant site id
    is a 404 exactly like every sibling per-site read. Before the entitlement, on
    purpose: a caller must not be able to learn that another workspace's site exists
    by watching a 402 come back instead of a 404.

    THEN THE ENTITLEMENT. ``_assert_entitled_to_project_download`` is the only gate on
    this feature — the assembler reads the pocket through the deliberately ungated
    pipeline reader and adds no rules beyond tenancy of its own. Keyed on the doc
    loaded HERE by ``site_id``, not on whatever the assembler resolves internally, so
    the plan that was checked is the plan of the site that was asked for.

    THEN THE ARCHIVE, from ``site.pocket_id``. The pocket is the source of truth for
    source (the build dir is ephemeral and the sandbox self-deletes), which is why
    this is keyed on a site but assembled from a pocket.

    A RIPPLE SITE IS A 400, NEVER AN EMPTY 200. ``build_project_zip`` answers None for
    an engine that keeps no source map, and ``sites/export.py`` already states the
    rule this follows: something with nothing to give must say so rather than come
    back empty, because a zero-byte download is indistinguishable from a site whose
    files vanished. The archive is the one thing a customer cannot re-derive.

    EVERY ASSEMBLER FAILURE BECOMES A ``CloudError``. The ``ProjectZipError`` family
    is not part of this hierarchy, so an uncaught one would leave the router as an
    unhandled 500 — which on a cross-origin call arrives in the browser stripped of
    its CORS headers and reads to the frontend as a CORS misconfiguration rather than
    as a failed download. The three are mapped as 500s rather than 4xx because none of
    them is the caller's fault: a source map too large for BSON to have stored, a
    stored path that escapes its root, or a source engine holding no source map all
    mean our own data broke an invariant, and blaming the request would send somebody
    looking in the wrong place.
    """
    doc = await _load(workspace_id, site_id)
    await _assert_entitled_to_project_download(doc)

    try:
        assembled = await project_zip.build_project_zip(
            workspace_id=workspace_id, pocket_id=doc.pocket_id, user_id=user_id
        )
    except project_zip.ProjectZipTooLarge as exc:
        logger.error("sites: project zip for site %s exceeded a cap: %s", site_id, exc)
        raise with_cause(
            Internal("sites.project_too_large", "This project is too large to package."), exc
        ) from exc
    except project_zip.UnsafeSourcePath as exc:
        logger.error("sites: project zip for site %s holds an unsafe path: %s", site_id, exc)
        raise with_cause(
            Internal("sites.project_unsafe_path", "This project could not be packaged safely."),
            exc,
        ) from exc
    except project_zip.ProjectZipError as exc:
        logger.error("sites: project zip for site %s could not be assembled: %s", site_id, exc)
        raise with_cause(
            Internal("sites.project_unavailable", "This project could not be packaged."), exc
        ) from exc

    if assembled is None:
        raise BadRequest(
            "sites.project_not_downloadable",
            "This site is built from a Ripple spec rather than source files, so there "
            "is no project to download.",
        )
    return assembled


async def _canonical_site_doc(workspace_id: str, pocket_id: str) -> _SiteDoc | None:
    """The ONE canonical Site doc for (workspace, pocket_id), or None (PERF-1).

    Stable identity (``_live_object_id``) means a pocket published after PERF-1 has
    exactly one doc — the stable-id one. But PERF-1 does NOT migrate the dupes the
    old per-publish minting left behind (PERF-2 does), so a pocket may still have
    several Site docs, one of which the old arbitrary ``find_one`` could return with
    a stale ``url`` (the stale-live-link bug). This resolves the canonical doc
    deterministically:

      1. the STABLE-id doc (``_live_object_id``) when it exists — every post-PERF-1
         publish writes here, so it is the live one;
      2. otherwise the newest doc (by ``createdAt``) that actually carries a url —
         the freshest live build among legacy dupes;
      3. otherwise the newest doc at all (so a pre-url-era doc still resolves).

    Tenant-scoped on ``workspace``. Returns None when the pocket has no Site doc.
    """
    stable = await _SiteDoc.find_one(
        # Resolved, not derived (wave 3) -- a transferred site keeps its minted id.
        # The legacy-dupe fallback below would eventually find it, but by the
        # newest-with-a-url rule rather than by identity.
        {"_id": await _resolve_live_site_oid(workspace_id, pocket_id), "workspace": workspace_id}
    )
    if stable is not None:
        return stable
    docs = (
        await _SiteDoc.find({"workspace": workspace_id, "pocket_id": pocket_id})
        .sort(-_SiteDoc.createdAt)  # type: ignore[operator]
        .to_list()
    )
    if not docs:
        return None
    # Prefer the newest doc that carries a real url (the freshest live build);
    # fall back to the newest doc overall when none has one.
    return next((d for d in docs if d.url), docs[0])


def build_wire_state(doc: _SiteDoc | None) -> dict[str, Any]:
    """The build fields an AGENT-facing tool reports, derived in ONE place (RX-4).

    ``_to_response`` already surfaces ``build_status`` / ``build_reason`` /
    ``build_job_id`` to the frontend, which polls them alongside ``url`` and knows
    that a site can be live and simultaneously mid-rebuild. The chat agent has no
    such knowledge and cannot poll, so it needs the same three fields PLUS the
    conclusion drawn from them. This function is that conclusion, and it lives here
    rather than in the two calling handlers because the publish response and the
    build-status tool disagreeing about whether a site is live is worse than either
    being wrong on its own.

    The three raw fields pass through VERBATIM, matching ``_to_response``: a
    ``build_status`` this deploy predates must never be normalised against a known
    set, because mapping it to "none" would tell a caller nothing is building about
    a build that is running.

    ``build_in_progress`` reads an unknown status as IN PROGRESS. That is the WIRE
    direction and it is deliberately the OPPOSITE of ``build_state.should_enqueue``,
    which treats an unknown status as terminal — both are right on their own axis
    (see ``build_state``'s header: a redundant build costs one sandbox, while a
    spurious "your site is live" costs the user's trust). Derived from
    ``TERMINAL_STATUSES`` rather than from ``IN_FLIGHT_STATUSES`` so a state added
    to the machine defaults to in-progress here without anyone remembering to
    update this function.

    ``is_live`` is the only field an agent should gate "show the user this url" on.
    It requires a real url AND a successful deploy AND no build in flight, because
    each of the three is individually insufficient:

      * a FIRST async publish creates the Site doc with ``url=""`` and
        ``deployed=False`` (``_enqueue_static_build`` — honest, nothing is serving
        yet), so ``url`` alone is an empty string the agent would hand over;
      * a RE-publish deliberately KEEPS the previous deploy's ``url`` and
        ``deployed=True`` so a rebuild never reports a working site as down, so
        those two alone say "live" while serving the pre-change page;
      * ``build_status`` alone cannot tell a never-built pocket ("none") from a
        finished one.

    Pure and I/O-free, so it is directly unit-testable, and it takes ``None`` for a
    pocket with no Site doc at all (never published) rather than making every caller
    write the same empty shape.
    """
    from pocketpaw_ee.sites.build_state import TERMINAL_STATUSES

    if doc is None:
        return {
            "url": "",
            "deployed": False,
            "build_status": "none",
            "build_reason": None,
            "build_job_id": None,
            "build_in_progress": False,
            "is_live": False,
        }
    status = getattr(doc, "build_status", "none")
    in_progress = status != "none" and status not in TERMINAL_STATUSES
    url = doc.url or ""
    return {
        "url": url,
        "deployed": bool(doc.deployed),
        "build_status": status,
        "build_reason": getattr(doc, "build_reason", None),
        "build_job_id": getattr(doc, "build_job_id", None),
        "build_in_progress": in_progress,
        "is_live": bool(url) and bool(doc.deployed) and not in_progress,
    }


async def site_build_status(*, workspace_id: str, pocket_id: str) -> dict[str, Any]:
    """Read a pocket's current build + live state. READ-ONLY (RX-4).

    The answer to "is it up yet?" on a turn AFTER the publish. Without it the queued
    state a react publish returns is a dead end: the agent learns a build was
    enqueued and then has no way to ever discover it finished, because
    ``build_runs_async("react")`` means the publish call returned before the build
    even started.

    Resolves the ONE canonical Site doc for the pocket through
    ``canonical_site_for_pocket``, which is tenant-scoped on ``workspace_id`` and
    dedupe-aware — the same resolution ``pocket_status`` uses, so the two cannot
    report different sites for one pocket.

    A pocket with no Site doc returns ``published=False`` rather than raising. From
    the agent's side "this was never published" is the useful answer and is correct
    whether the pocket has no site or does not exist; the read cannot leak across
    tenants either way, because the query is filtered on ``workspace``.

    No plan gate: nothing is mutated, and a workspace that has lost the Sites
    feature reading its own build state changes nothing it could not already see in
    the /sites UI. The tenancy filter IS the access check here.
    """
    doc = await canonical_site_for_pocket(workspace_id, pocket_id)
    state = build_wire_state(doc)
    return {
        "pocket_id": pocket_id,
        "site_id": str(doc.id) if doc is not None else None,
        "name": doc.name if doc is not None else "",
        "published": doc is not None,
        # The async lane's publish gate refused the build (owner-worded findings, the
        # same ``details`` a sync 409 carries); None otherwise.
        "publish_blocked": _publish_blocked_details(doc, pocket_id),
        # A saved rename waiting for the next publish: the live ``url`` changes to it
        # then, and the old address stops working. The agent quotes ``url`` until then.
        "slug_pending": getattr(doc, "slug_pending", None) if doc is not None else None,
        **state,
    }


def _publish_blocked_details(doc: _SiteDoc | None, pocket_id: str) -> dict[str, Any] | None:
    if doc is None or getattr(doc, "build_reason", None) != "deploy_failed:publish_blocked":
        return None
    from pocketpaw_ee.sites import publish_gate

    return publish_gate.read_blocked(pocket_id)


async def canonical_site_for_pocket(workspace_id: str, pocket_id: str) -> _SiteDoc | None:
    """Public: the ONE canonical Site doc for (workspace, pocket_id), or None.

    Thin, tenant-scoped wrapper over ``_canonical_site_doc`` so callers outside
    this module (the paw-bar concierge auto-provisioner) resolve a pocket to its
    live Site through the SAME dedupe-aware logic the rest of the sites stack uses,
    without reaching into a private helper.
    """
    return await _canonical_site_doc(workspace_id, pocket_id)


async def preview_image_for_pocket(workspace_id: str, pocket_id: str) -> str | None:
    """Public: the stored screenshot URL of the pocket's canonical Site, or None.

    The same value ``pocket_status`` surfaces (an auth-gated
    ``/api/v1/uploads/{id}`` today). Tenant-scoped; None when the pocket has no
    Site doc or no capture has landed. Site templates read it to copy the
    screenshot onto the public rail without importing the Site model.
    """
    doc = await _canonical_site_doc(workspace_id, pocket_id)
    return (getattr(doc, "preview_image_url", "") or None) if doc is not None else None


# ---------------------------------------------------------------------------
# DP0-3 — durable ``provision_site`` job seams.
#
# The provision job (ee/pocketpaw_ee/cloud/jobs/builtin/provision_site.py) takes a
# dynamic site from spec to live: create D1 → build (with the real id baked in) →
# apply migration → deploy the Worker → mark provisioned. The job orchestrates the
# steps (migrate sits BETWEEN build and deploy), so these are granular seams — the
# Site-doc Beanie reads/writes funnel through THIS module (the import-linter
# boundary keeps the builtin job off the Beanie doc), and the build/deploy
# mechanics reuse ``_deploy_site_doc``'s exact helpers rather than duplicating them.
# ---------------------------------------------------------------------------


def provision_cf_client() -> Any:
    """The Cloudflare client the provision job uses (create_database / put_worker).

    Thin public wrapper over ``_cf_client()`` so the builtin job builds the real CF
    client the SAME way ``_deploy_site_doc`` does, and tests can monkeypatch this one
    seam to inject a fake client without importing the client class.

    Refuses under ``PAW_SITES_LOCAL=1``: the job's first act with this client is
    creating a real D1, and ``provision_deploy`` degrades ``local`` to ``workers``, so
    a dynamic publish on a local box would otherwise reach Cloudflare. The job runs
    this inside its try, so the refusal marks the site ``failed`` cleanly, the same
    as an unconfigured Cloudflare on a fresh dev box."""
    import os

    if os.environ.get("PAW_SITES_LOCAL") == "1":
        raise ValidationError(
            "sites.local_mode",
            "PAW_SITES_LOCAL=1 never deploys to Cloudflare, and a dynamic site needs a "
            "Cloudflare D1. Unset PAW_SITES_LOCAL to publish dynamic sites.",
        )
    return _cf_client()


def provision_d1_bindings(d1_database_id: str) -> list[dict]:
    """The Worker D1 binding list a provisioned dynamic site deploys with — a single
    ``{"type": "d1", "name": "DB", "id": <database_id>}`` (``_D1_BINDING_NAME``), the
    exact shape ``_deploy_site_doc`` passes ``put_worker`` on the dynamic path."""
    return [{"type": "d1", "name": _D1_BINDING_NAME, "id": d1_database_id}]


async def provision_deploy(
    *,
    site_id: str,
    project_dir: str,
    bundle: bytes,
    d1_database_id: str,
    cloudflare: Any = None,
    worker_name: str | None = None,
) -> tuple[str, str]:
    """Deploy a PROVISIONED dynamic site to whichever target ``_deploy_mode()`` names,
    and return ``(public_url, resolved_target)``. The one seam the provision job
    deploys through.

    The RESOLVED target is returned, not left for the caller to re-derive, because this
    function is the only place that knows it: ``local`` degrades to ``workers`` below,
    so re-reading ``PAW_CF_DEPLOY_MODE`` afterwards gives an answer that disagrees with
    what was actually deployed. The custom-domain lane keys a site's Worker route off
    that answer, so a disagreement there writes the route against the wrong target — or
    silently writes none.

    Before this existed the job always called ``cf.put_worker``, which only uploads
    into a Workers-for-Platforms dispatch namespace. WfP is a PAID add-on, so an
    account without it got a bare ``Cloudflare API 403`` (CF error 10121) and NO
    dynamic site could ever publish — regardless of PAW_CF_DEPLOY_MODE, which the job
    never consulted. Honouring the mode here gives dynamic sites the same free
    workers.dev target static sites already use:

      * ``workers`` → ``workers_deploy.deploy_workers`` with the D1 bound as ``DB``.
        Free tier, no dispatch namespace. Returns the real workers.dev URL.
      * ``wfp`` / UNSET → the pre-existing ``put_worker`` upload (unchanged), whose
        URL comes from ``provision_site_url``.

    ``local`` is not a dynamic target (nothing serves the D1 binding locally), so it
    degrades to ``workers`` rather than deploying a site that cannot reach its own
    database.

    VS-1 -- ``worker_name`` is the row's ``workers_deploy.site_worker_name``, which the
    provision job holds and this function does not. None keeps the derivation from
    ``site_id``. The ``wfp`` branch ignores it: a dispatch-namespace script is named by
    the site id."""
    mode = _deploy_mode()
    if mode == "local":
        logger.info("sites.provision: local mode has no dynamic target — using workers mode")
        mode = "workers"

    if mode == "workers":
        from pocketpaw_ee.sites import workers_deploy as workers_deploy_mod

        # SA-2 — explicitly NOT counting, rather than riding the deployer's default.
        # This lane provisions DYNAMIC sites, whose ``main`` is already SvelteKit's own
        # worker, so no counter can be bolted in front of it from a config key and the
        # answer is False whatever the plan says. Stating it here means a build that
        # somehow resolved assets-only on this lane still cannot deploy a counter for a
        # site whose plan was never consulted — this function holds a site id and a
        # directory, and cannot resolve one.
        url = await workers_deploy_mod.deploy_workers(
            site_id,
            project_dir,
            d1_database_id=d1_database_id,
            analytics_entitled=False,
            worker_name=worker_name,
        )
        return url, "workers"

    cf = cloudflare or _cf_client()
    await cf.put_worker(
        script_name=site_id,
        bundle=bundle,
        bindings=provision_d1_bindings(d1_database_id),
    )
    return provision_site_url(site_id), "wfp"


async def deploy_bundle(
    site: _SiteDoc,
    build_dir: str | Path,
    *,
    cloudflare: Any = None,
) -> bundle_deploy.BundleDeployResult:
    """Deploy a ``paw-build.json`` build of ``site`` into the WfP dispatch namespace.

    The service entry point for the ``project`` engine until its publish path is
    wired. Script name is the site id (as on every WfP deploy), asset hashes are
    salted with the workspace id. D1 binds the site's own database
    (``d1_database_id``); KV and R2 requests are provisioned per site by
    ``binding_provisioner`` under the site's plan; anything else backend-shaped is
    refused. Live on return; the returned warnings list everything the deploy
    dropped."""
    cf = cloudflare or _cf_client()
    return await bundle_deploy.deploy_bundle(
        cf,
        script_name=str(site.id),
        build_dir=build_dir,
        salt=str(site.workspace),
        provision=_bundle_provisioner(site, cf),
        paid=_site_paid(site),
    )


def _normalize_destructive_confirm(raw: Any) -> bool | list[str]:
    """A destructive-migration confirm as stored or replayed (``project_d1``)."""
    from pocketpaw_ee.sites import project_d1

    return project_d1.normalize_confirm(raw)


def _project_migrator(
    cf: Any,
    *,
    site_id: str,
    source: dict[str, str] | None,
    confirm_destructive: bool | list[str],
) -> Any:
    """The ``before_upload`` hook of a project's bundle deploy: apply the project's
    ``migrations/*.sql`` (from ``source``, the files the bundle was built from) to the
    D1 database the upload binds. Runs after every binding check and before the first
    upload, so a refused or failed migration leaves the live site untouched."""
    from pocketpaw_ee.sites import project_d1

    migrations = project_d1.migrations_from_source(source)

    async def _migrate(bindings: list[dict]) -> None:
        database_id = next((b.get("id") for b in bindings if b.get("type") == "d1"), "")
        if migrations and database_id:
            await project_d1.apply_migrations(
                cf, database_id, migrations, confirm_destructive=confirm_destructive
            )
        elif migrations:
            logger.warning(
                "sites: site %s ships migrations/ but binds no D1; they were not applied",
                site_id,
            )

    return _migrate


def _site_paid(site: Any) -> bool:
    """Whether ``site`` is on a paid site tier with an active subscription: the one
    answer that gates paid backends (R2, larger KV caps) in the provisioner and the
    per-request CPU / subrequest caps in the upload (``bundle_deploy.limits_for``)."""
    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    return entitlements_service.site_paid_backends_entitled(
        plan_tier=getattr(site, "plan_tier", None),
        subscription_status=getattr(site, "subscription_status", None),
    )


def _requested_secret_names(requests: Any) -> list[str]:
    """The names of a build's ``secret`` binding requests."""
    return [
        str(r.get("name"))
        for r in (requests if isinstance(requests, list) else [])
        if isinstance(r, dict) and str(r.get("type", "")).lower() == "secret" and r.get("name")
    ]


def _bundle_provisioner(site: _SiteDoc, cf: Any, *, d1_database_id: str | None = None) -> Any:
    """The ``provision`` callback ``bundle_deploy.deploy_bundle`` runs: the site's
    plan decides what it may bind, and the resource ids are saved with ``$set`` so a
    concurrent write to other fields of the doc is not clobbered.

    ``d1_database_id`` pins the D1 binding (a dynamic site's resolved id); None lets
    the provisioner ensure the site's own real database."""
    from pocketpaw_ee.sites import binding_provisioner

    async def _save(doc: Any) -> None:
        await doc.set(
            {
                "d1_database_id": doc.d1_database_id,
                "kv_namespaces": dict(doc.kv_namespaces),
                "r2_buckets": dict(doc.r2_buckets),
            }
        )

    async def _provision(requests: Any) -> bundle_deploy.ProvisionedResources:
        res = await binding_provisioner.ensure_bindings(
            site,
            requests,
            cloudflare=cf,
            save=_save,
            paid=_site_paid(site),
            derived_d1_id=_derive_d1_database_id(
                str(getattr(site, "workspace", "")), str(getattr(site, "pocket_id", ""))
            ),
            provision_d1=d1_database_id is None,
        )
        from dataclasses import replace

        from pocketpaw_ee.sites import site_secrets

        if d1_database_id is not None:
            res = replace(res, d1_database_id=d1_database_id)
        # A site with a linked integration always deploys with its gateway token.
        from pocketpaw_ee.integrations import bindings as integration_bindings

        workspace_id = str(getattr(site, "workspace", "") or "")
        pocket_id = str(getattr(site, "pocket_id", "") or "")
        requested = _requested_secret_names(requests)
        await integration_bindings.ensure_gateway_token_if_linked(workspace_id, pocket_id)
        # A build that reads the gateway token (Paw integrations, owner sign-in) gets one.
        if integration_bindings.GATEWAY_TOKEN_NAME in requested:
            await integration_bindings.ensure_gateway_token(workspace_id, pocket_id)
        # Session-signing secrets are the platform's to mint, never the owner's to type,
        # so the missing-secrets check below never names one.
        await site_secrets.ensure_signing_secrets(
            workspace_id=workspace_id, pocket_id=pocket_id, names=requested
        )
        # The owner's secrets ride as secret_text bindings (values never logged).
        secrets = await site_secrets.secrets_for_deploy(site)
        res = replace(res, secrets=secrets)
        if integration_bindings.GATEWAY_TOKEN_NAME in secrets:
            # The token is useless without where to call and who is calling.
            res = replace(
                res,
                plain_text={**res.plain_text, **integration_bindings.platform_vars(site)},
            )
        return res

    return _provision


def provision_site_url(site_id: str) -> str:
    """The public URL a provisioned dynamic site resolves to — the per-site subdomain
    ``https://<site_id>.<PAW_CF_SITES_DOMAIN>`` when the sites domain is configured,
    else "" (the Worker is uploaded + reachable via the dispatch worker once the
    operator sets the domain). Mirrors ``_deploy_site_doc``'s WfP URL logic."""
    import os

    domain = os.environ.get("PAW_CF_SITES_DOMAIN", "").strip()
    return f"https://{site_id}.{domain}" if domain else ""


async def load_provision_site(workspace_id: str, pocket_id: str) -> _SiteDoc | None:
    """The canonical Site doc the provision job operates on, or None. Resolves the
    ONE canonical doc for (workspace, pocket_id) (``_canonical_site_doc``), so a
    pre-PERF-1 pocket with legacy dupes still provisions the live one."""
    return await _canonical_site_doc(workspace_id, pocket_id)


async def persist_provision_d1_id(site: _SiteDoc, d1_database_id: str) -> None:
    """Persist a freshly-created D1 id on the Site doc IMMEDIATELY (DP0-3 contract).

    ``provision_status`` stays ``provisioning`` — only ``d1_database_id`` is stamped
    — so a retry of the job REUSES this D1 instead of creating (and orphaning) a
    second one. Called right after ``cf.create_database`` succeeds, before build /
    migrate / deploy."""
    site.d1_database_id = d1_database_id
    site.provision_status = "provisioning"
    await site.save()


async def finalize_provisioned_site(site: _SiteDoc, *, url: str, deploy_target: str = "") -> None:
    """Mark a Site doc fully provisioned after migrate + deploy succeed (DP0-3):
    ``provision_status="provisioned"``, ``deployed=True``, stamp the live URL +
    ``deployed_at``. The last write of the durable job's happy path.

    ``deploy_target`` is the target ``provision_deploy`` RESOLVED — which is not the
    configured mode, because it degrades ``local`` to ``workers`` for a dynamic site.
    Passed in rather than re-derived here: re-reading the env would ask the question a
    second time and could get a different answer, which is the whole class of bug this
    field exists to end. Defaulted to "" so an older caller writes nothing rather than
    something wrong."""
    site.provision_status = "provisioned"
    site.deployed = True
    site.deployed_at = datetime.now(UTC)
    site.url = url
    # SA-4: this lane deploys no pageview counter and says so outright —
    # ``provision_deploy`` passes ``analytics_entitled=False`` because a dynamic site's
    # ``main`` is already SvelteKit's own worker. So the honest value here is None: a
    # site that stood up through this job is not recording, whatever an earlier static
    # publish may have left on the field.
    site.analytics_since = None
    if deploy_target:
        site.deploy_target = deploy_target
    await site.save()
    # A dynamic site stands up through this job rather than through
    # ``_deploy_site_doc``, so it needs its own knowledge sync or its concierge
    # would be the only one left knowing nothing about the business.
    _schedule_site_knowledge_sync(site)
    # SC-1: and its own screenshot, for the same reason — this is the moment a
    # dynamic site becomes reachable, so it is the moment there is a page to
    # photograph. The url was stamped a few lines above.
    _schedule_site_screenshot(site)
    # 2026-09-02: and its icon, for the same reason — a reachable page is a page
    # whose <head> can finally be read.
    _schedule_site_favicon(site)


async def mark_provision_failed(site: _SiteDoc) -> None:
    """Mark a Site doc's provision as failed (DP0-3). The ``d1_database_id`` already
    persisted (``persist_provision_d1_id``) is LEFT in place so a retry reuses that
    D1 — only ``provision_status`` flips to ``failed``."""
    site.provision_status = "failed"
    await site.save()


async def build_provision_bundle(
    *,
    site: _SiteDoc,
    ripple_spec: dict[str, Any] | None,
    d1_database_id: str,
    generator: GeneratorClient | None = None,
) -> tuple[str, bytes]:
    """Build a dynamic site with its REAL D1 id baked in; return ``(project_dir,
    bundle)`` (DP0-3).

    Reuses ``_deploy_site_doc``'s exact build assembly: it derives the theme from
    the rippleSpec, runs the SSR-gated build through ``_build_or_cloud_error`` (so a
    broken build maps to a clean CloudError, never an opaque 500), and reads the
    Worker bundle via ``_default_bundle_reader``. ``d1_database_id`` rides
    ``siteConfig.d1DatabaseId`` so the generator threads it into the emitted
    wrangler.toml ``database_id`` — this is what makes the later ``wrangler d1
    migrations apply`` and the Worker's D1 binding target the right database. The
    caller applies migrations against ``project_dir`` (which carries wrangler.toml +
    migrations/) BEFORE deploying ``bundle``. ``generator`` is the test-injection
    seam; None uses a real ``GeneratorClient``."""
    # This build carries no Turnstile sitekey, so stop enforcing a per-site widget
    # the next live page can't render (the next regular publish restores it).
    if site.pocket_id:
        await _turnstile_after_publish(site.workspace, site.pocket_id, "")
    gen = generator or GeneratorClient()
    theme = (ripple_spec.get("theme") if isinstance(ripple_spec, dict) else {}) or {}
    site_id = str(site.id)
    build = await _build_or_cloud_error(
        gen,
        ripple_spec=ripple_spec,
        theme=theme,
        site_id=site_id,
        title=site.name or "Untitled site",
        capture_api_base=_capture_base(),
        capture_signed_key=site.signed_key,
        # A dynamic Paw Site is authored as a ripple site carrying live bindings
        # (objects / sources / actions / auth) — the create-dynamic-site path.
        engine="ripple",
        source=None,
        builder_origin=site.builder_origin or None,
        # DP0-3: the REAL D1 uuid, baked into the emitted wrangler.toml.
        d1_database_id=d1_database_id,
        pocket_id=site.pocket_id,
        # A live provision keeps the SSR fail-gate on — a broken site is rejected
        # before it deploys (same as _deploy_site_doc).
        smoke=True,
    )
    bundle = _default_bundle_reader(build.project_dir)
    return build.project_dir, bundle


# ---------------------------------------------------------------------------
# SL-2 — the ephemeral-build lane's Site-doc seams.
#
# ``sites/build_job.py`` owns the build (scaffold → sandbox → classify → settle); this
# module owns the Site document, the same split DP0-3's seams above make for the provision
# job. The build lane never imports the Beanie doc.
#
# EVERY WRITE HERE IS A TARGETED ``set``, NOT A ``save()``, and that is the one thing not
# to change. A build runs for minutes alongside a publish that may be writing ``url`` /
# ``deployed`` / ``name`` on the same row; a full ``save()`` from a doc loaded before that
# publish would silently roll those fields back to their pre-publish values. The build
# lane has no business writing anything but its own four fields. (``preview_image_url``
# is written the same way, for the same reason.)
# ---------------------------------------------------------------------------


async def load_build_site(workspace_id: str, site_id: str) -> _SiteDoc | None:
    """The Site row a build job operates on, or ``None``.

    Scoped to ``workspace_id`` like ``_load``: the job is handed an id, and a read that
    ignored the workspace would let a bad payload move another tenant's row. Returns None
    rather than raising for a deleted site or a malformed id — the job then no-ops, which
    is the only sane response to "there is nothing to record on".
    """
    try:
        oid = ObjectId(site_id)
    except (InvalidId, TypeError):
        return None
    return await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})


async def claim_build_queued(
    site: _SiteDoc,
    *,
    job_id: str,
    timeout_seconds: int,
    now: datetime | None = None,
) -> bool:
    """CLAIM the build slot for ``site`` and stamp it ``queued``. False means lost.

    One write, all four fields, CONDITIONAL on the row still being claimable.
    ``build_started_at`` is what bounds the single-flight guard — without it the row reads
    as stale immediately and a second publish opens a second sandbox. ``build_job_id`` is
    persisted (not a transient PrivateAttr like DP0-4's) because a queued build is exactly
    when a user reloads. ``build_reason`` is cleared so a new attempt never shows the
    previous attempt's rung.

    Rewritten 2026-08-11 from ``mark_build_queued``, which wrote unconditionally. Reading
    ``should_enqueue`` and then stamping is two steps with an await between them, and every
    publish arriving inside that window read the same pre-stamp row, passed the gate
    correctly, and opened its own sandbox: 8 concurrent publishes of one site produced 8
    sandboxes. The precondition moves the decision into the write, so the DATABASE picks
    one winner. Unlike the other three build seams this is the one write that must NOT be
    a blind ``set``.

    THE PRECONDITION IS ``build_state.claim_precondition`` AND NOT A LOCAL REPHRASING.
    It has to permit exactly what ``should_enqueue`` permits, staleness included: a
    precondition that refused a stale in-flight row would recreate the one-way door and
    leave the site permanently unpublishable. The same ``now`` is used for the window test
    and the stamp, so the row is never tested against a window it was not written with.

    Returns True when this caller owns the build and False when another publish claimed it
    first. False is not an error — it is the same "a build is already in flight" answer the
    caller returned before, and it is the losing publish's cue to write nothing at all.
    """
    stamp = now or datetime.now(UTC)
    values: dict[str, Any] = {
        "build_status": "queued",
        "build_started_at": stamp,
        "build_job_id": job_id,
        "build_reason": None,
    }
    collection = type(site).get_pymongo_collection()
    won = await collection.find_one_and_update(
        {"_id": site.id, **claim_precondition(timeout_seconds, now=stamp)},
        {"$set": values},
    )
    if won is None:
        return False
    # The write went to the DB, so the in-memory doc is now behind it. Every later step
    # of the enqueue reads this object (the log line, the rollback), and a caller that
    # won the claim but still saw a stale local row would report the pre-claim status.
    for field, value in values.items():
        setattr(site, field, value)
    return True


async def mark_build_running(site: _SiteDoc) -> None:
    """Flip a queued build to ``building`` and RE-STAMP the clock.

    Re-stamping is deliberate: ``build_started_at`` means "when the current attempt
    started", and the attempt's real clock begins when a worker picks the job up. Leaving
    the enqueue's stamp would spend the site's staleness window on queue wait, so a build
    that waited behind the cap could be declared stale while it was still running — and
    re-enqueued on top of itself, which is the expensive direction.
    """
    await site.set({"build_status": "building", "build_started_at": datetime.now(UTC)})


async def mark_build_waiting(site: _SiteDoc, *, job_id: str | None, reason: str) -> bool:
    """Put an in-flight build back to ``queued`` with ``reason`` and RE-STAMP its clock.

    Used while a build waits for Daytona capacity: the re-stamp keeps the wait inside
    the staleness window, so a waiting build is never re-enqueued on top of itself.
    Conditional on ``build_job_id == job_id`` — False means a newer publish claimed the
    row, so the waiting job is superseded and must stop. ``job_id=None`` (a direct
    call outside arq) writes unconditionally."""
    values: dict[str, Any] = {
        "build_status": "queued",
        "build_reason": reason,
        "build_started_at": datetime.now(UTC),
    }
    if job_id is None:
        await site.set(values)
        return True
    collection = type(site).get_pymongo_collection()
    won = await collection.find_one_and_update(
        {"_id": site.id, "build_job_id": job_id}, {"$set": values}
    )
    if won is None:
        return False
    for field, value in values.items():
        setattr(site, field, value)
    return True


async def mark_build_admitted(site: _SiteDoc, *, job_id: str | None) -> bool:
    """Flip a build that waited for a memory lease back to ``building``, clear the wait
    reason and RE-STAMP its clock (the attempt starts now, as in :func:`mark_build_running`).

    Conditional on ``build_job_id == job_id`` like :func:`mark_build_waiting`: False means
    a newer publish owns the row and it is left alone. ``job_id=None`` writes
    unconditionally."""
    values: dict[str, Any] = {
        "build_status": "building",
        "build_reason": None,
        "build_started_at": datetime.now(UTC),
    }
    if job_id is None:
        await site.set(values)
        return True
    collection = type(site).get_pymongo_collection()
    won = await collection.find_one_and_update(
        {"_id": site.id, "build_job_id": job_id}, {"$set": values}
    )
    if won is None:
        return False
    for field, value in values.items():
        setattr(site, field, value)
    return True


async def record_build_outcome(site: _SiteDoc, *, status: str, reason: str) -> None:
    """Record a finished attempt's terminal status and the rung that produced it.

    ``reason`` is a fixed ``"<rung>:<cause>"`` identifier from ``build_job``, NEVER build
    stderr — see ``Site.build_reason`` and ``build_job``'s header. This seam does not
    enforce that (a string is a string); the vocabulary is owned and tested where it is
    produced, and the mutation plan is what keeps stderr out of it.

    ``build_job_id`` is left in place: a client that polled with that handle must still
    find the row it was watching once the build ends.
    """
    await site.set({"build_status": status, "build_reason": reason})


def _normalize_hostname(hostname: str) -> str:
    """One spelling for a hostname, applied on every path that names one.

    DNS is case-insensitive and the trailing FQDN dot is optional, so ``Example.com``,
    ``example.com.`` and ``example.com`` are the same name — but Python string equality
    is not, and this module finds a stored domain with ``==``. Cloudflare echoes back a
    lowercased hostname, which is what gets stored, so without this
    ``DELETE .../domains/Example.com`` 404s a domain that is plainly connected, and
    adding ``Example.com`` after ``example.com`` slips the dedupe guard into a
    Cloudflare 1406 instead of the friendly early return.

    The DTO validator already strips whitespace and the trailing dot on the ADD path;
    this is the shared spelling every path uses, so the two cannot drift."""
    return (hostname or "").strip().rstrip(".").lower()


def _route_pattern(hostname: str) -> str:
    """The Worker-route pattern for a custom hostname: every path on that host.

    Cloudflare route patterns are ``<host>/<path>``; a bare host matches only the
    root, which would serve the home page and 404 everything else — a failure that
    looks like a broken site rather than a broken route."""
    return f"{hostname}/*"


def _route_target(site: Any) -> str:
    """The Worker name a custom domain's route should point at, or ``""`` when nothing
    route-addressable was deployed for this site.

    A route is meaningful only where the site was deployed as its OWN addressable
    Worker (``workers_deploy.site_worker_name`` -- ``paw-site-<id>`` unless the row
    stores a name). ``wfp`` uploads into a dispatch
    namespace, where the script is not route-addressable at all and the namespace's own
    dispatch Worker routes; ``local`` serves from localhost. Those keep the prior
    hostname-only behaviour rather than writing a route naming a script Cloudflare
    cannot find.

    **This asks the SITE what was deployed, never the environment what is configured.**
    Two earlier versions of this function read ``PAW_CF_DEPLOY_MODE`` and both were
    wrong, in opposite directions, because the mode is read at request time while the
    Worker was made at deploy time:

    * ``provision_deploy`` degrades ``local`` to ``workers`` for a dynamic site, so a
      dynamic site on a local-mode box has a real Worker the mode denies.
    * ``provision_status`` (the second attempt) records that *a* deploy finished, not
      which target it used, and a REPUBLISH resets it to ``"provisioning"`` while last
      deploy's Worker is still live and serving. That window is the ordinary lifecycle
      of any site that has been up for a while — and worse than the first-provision
      case, because afterwards the status returns to ``"provisioned"`` and the row looks
      healthy while permanently missing its route.
    * Nothing in this codebase ever deletes a Worker, so a site published under
      ``workers`` keeps its ``paw-site-<id>`` Worker after the env moves to ``wfp`` —
      and a wfp-provisioned site never had one, whatever the env says now.

    ``deploy_target`` is stamped after a deploy RETURNS, so it is the only value that
    describes what actually exists. Same "ask the artifact, not the intent" move
    ``workers_deploy`` made for engines in SL-1, one level up.

    **Rows that predate the field.** ``deploy_target`` is new, so every site deployed
    before it shipped carries ``""`` — which is indistinguishable, by the field alone,
    from "never deployed". Reading it strictly would mean no already-live site could
    connect a domain until it was republished, and the failure would be the silent kind:
    a hostname created, no route written, the fallback origin served. So a row that is
    ``deployed`` but unstamped falls back to the deploy MODE, which is exactly the answer
    this code used before the field existed — not a regression, and self-healing, because
    the next publish stamps the real value and this branch stops being reached.

    The fallback is deliberately NOT extended to unstamped rows that are not
    ``deployed``: there, "" really does mean no Worker.

    The name comes from ``workers_deploy.site_worker_name`` rather than being rebuilt
    here: a route naming a script that does not exist is rejected, so the deploy's
    answer and this one have to be the same function. It reads the ROW, not the id,
    because since VS-1 a site's Worker name is stored."""
    target = site.deploy_target
    if not target and site.deployed:
        # Migration bridge for pre-field rows. Mirrors provision_deploy's local->workers
        # degradation for a provisioned (dynamic) site, the same way the pre-field code
        # had to.
        target = _deploy_mode() or ""
        if target == "local" and site.provision_status == "provisioned":
            target = "workers"
    if target != "workers":
        return ""
    from pocketpaw_ee.sites.workers_deploy import site_worker_name

    return site_worker_name(site)


async def _assert_entitled_to_custom_domain(site: Any) -> None:
    """Refuse the attach unless this site's own plan grants a custom domain.

    Delegates the RULE to ``entitlements.resolve_site_entitlements`` rather than
    reading ``plan_tier`` here, for the reason that resolver exists: cancellation
    never resets the tier, and an unconfigured Dodo product records a paid tier with
    no charge, so tier-alone hands a free custom domain to sites that have never
    paid. That resolver had exactly one caller (the badge stamper); this is the
    second, and both paid per-site capabilities now answer to the same function.

    Gated on ``sites_enforced()`` (``billing_enforced`` OR the sites-only
    ``sites_billing_enforced``), matching every other cap in this codebase: OSS /
    self-host has no billing and must not acquire a paywall. The lazy import mirrors
    the connector cap — it keeps the billing posture off this module's import path.

    Synchronous and passed the loaded doc, because the resolver is pure and
    ``entitlements`` may not import ``models.site`` (EE cloud rule 2): the caller
    that owns the document passes what it owns.
    """
    from pocketpaw_ee.cloud.billing.enforcement import sites_enforced_for

    if not await sites_enforced_for(getattr(site, "workspace", None)):
        return

    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    ent = entitlements_service.resolve_site_entitlements(
        site_id=str(site.id),
        workspace_id=site.workspace,
        plan_tier=site.plan_tier,
        subscription_status=site.subscription_status,
        concierge_enabled=bool(getattr(site, "concierge_enabled", True)),
    )
    if ent.custom_domain:
        return

    logger.info(
        "sites: refused a custom domain for site %s — tier %s, subscription active: %s",
        site.id,
        ent.plan_tier,
        ent.subscription_active,
    )
    raise CustomDomainNotEntitled(
        plan_tier=ent.plan_tier,
        subscription_active=ent.subscription_active,
    )


async def _assert_entitled_to_project_download(site: Any) -> None:
    """Refuse the download unless this site's own plan grants the project archive.

    The third caller of ``resolve_site_entitlements``, and written to look exactly
    like the second (``_assert_entitled_to_custom_domain`` above) because it answers
    the same SHAPE of question: a per-site capability the tier either sells or does
    not, ANDed with an active subscription. Reading ``plan_tier`` here instead would
    hand a free download to every site whose subscription lapsed and to every site
    whose Dodo product was never configured, since neither of those resets the tier.

    Gated on ``sites_enforced()`` first, like every per-site cap in this module: OSS
    and self-hosted deployments have no billing and must not acquire a paywall on
    their own source code. That early return is load-bearing, not defensive — a
    self-hoster who cannot download their own project would be right to call it a
    bug.

    THIS IS THE ONLY GATE ON THE DOWNLOAD, which is the fact worth knowing before
    changing anything here. ``project_zip.build_project_zip`` reads the pocket
    through ``pockets_service.get`` — the deliberately UNGATED pipeline reader that
    hands back the real source map whatever the plan says, because the build lane
    needs it to. The assembler's docstring says it "adds no isolation rules of its
    own", meaning tenancy only. So deleting the call to this function does not
    degrade the download, it gives it away.

    Deliberately does NOT also check the workspace's source override
    (``WorkspaceOverrides.site_source_visible``). The Code tab and this download read
    the same per-site predicate (``site_code_entitled``); the override is a visibility
    lever on the Code tab only. Adding it here as a second guard would also make it
    impossible to write a test that proves this one fires (see the mutation plan: two
    guards on one seam let a mutation escape).

    Synchronous and handed the loaded doc, because the resolver is pure and
    ``entitlements`` may not import ``models.site`` (EE cloud rule 2).
    """
    from pocketpaw_ee.cloud.billing.enforcement import sites_enforced_for

    if not await sites_enforced_for(getattr(site, "workspace", None)):
        return

    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    ent = entitlements_service.resolve_site_entitlements(
        site_id=str(site.id),
        workspace_id=site.workspace,
        plan_tier=site.plan_tier,
        subscription_status=site.subscription_status,
        concierge_enabled=bool(getattr(site, "concierge_enabled", True)),
    )
    if ent.project_download:
        return

    logger.info(
        "sites: refused a project download for site %s — tier %s, subscription active: %s",
        site.id,
        ent.plan_tier,
        ent.subscription_active,
    )
    raise ProjectDownloadNotEntitled(
        plan_tier=ent.plan_tier,
        subscription_active=ent.subscription_active,
    )


async def _hostname_cap_exceeded(site: Any, *, partner: Any = ...) -> tuple[bool, int, int | None]:
    """Would this be one hostname too many ON THIS SITE? -> (exceeded, count, limit).

    This is the free floor's whole domain allowance: each free site may carry one
    custom domain, apex + ``www``, and nothing another site in the workspace holds
    counts against it. Without it a free site could point fifty hostnames at
    itself, each costing a Cloudflare custom hostname and a Worker route at $0
    revenue. ``site_entitlements`` reads the same function, so the Domains button
    and this gate cannot disagree.

    Applies only to a site riding a CAPPED allowance, which today is exactly the
    free floor — every paid tier is uncapped, so a paying site is never subject to
    it. Async since PH-1: the only read is the workspace partner profile, via
    ``sites_enforced_for``; everything else it needs is on the loaded doc.

    This cap is a judgement the build made rather than a rule handed down, so it is
    one constant and one comparison — raising it or removing it changes nothing
    else. Gated on ``sites_enforced()`` like every other cap here.
    """
    from pocketpaw_ee.cloud.billing.enforcement import sites_enforced_for

    if not await sites_enforced_for(getattr(site, "workspace", None), partner=partner):
        return (False, 0, None)

    from pocketpaw_ee.cloud.billing import site_plans as _site_plans
    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    if (
        entitlements_service.site_domain_allowance(
            plan_tier=site.plan_tier, subscription_status=site.subscription_status
        )
        is None
    ):
        return (False, 0, None)

    limit = _site_plans.free_max_hostnames_per_site()
    count = len(site.domains)
    return (count >= limit, count, limit)


async def add_domain(
    *,
    workspace_id: str,
    site_id: str,
    hostname: str,
    _cloudflare: Any | None = None,
) -> DomainStatusResponse:
    """Register a custom hostname with Cloudflare and route it to this site.

    Two calls, and the second is the one that was missing. ``create_custom_hostname``
    only gets Cloudflare to ACCEPT traffic for the domain; a Worker route scoped to
    ``<hostname>/*`` is what decides that THIS site answers it. Without the route the
    domain validates, goes green in the panel, and serves an error page from the
    fallback origin — the worst kind of broken, because every signal says it worked.

    Returns the ONE CNAME the client pastes at their registrar.

    **A site must be published first.** A route can only name a Worker that exists, and
    an unpublished site has none. Refusing here costs the user one ordering hint;
    allowing it produces a domain that is live-looking and dead, with nothing in the UI
    able to explain the difference.

    **A failed route is rolled back.** If the route call fails after the hostname was
    created, the hostname is deleted again before the error propagates. Cloudflare
    rejects a duplicate hostname (1406), so leaving the half-made pair behind would
    make the user's obvious next move — press Add again — fail with an error about a
    conflict they cannot see or clear.

    **Re-adding a connected domain REPAIRS a missing route.** Every domain connected
    before this lane shipped has no route and is silently serving the fallback origin,
    and Cloudflare reports those hostnames ``active``, so the panel shows them green.
    Without this, the one self-service action available — press Add again — became a
    no-op that returned the stored row, so nothing a user could do would fix them. The
    repair is the same call the first add makes, so it costs nothing to reach and it
    also recovers a route lost to a partial failure.
    """
    # BC-10: a higher site-plan tier resells Cloudflare paid features (WAF /
    # edge-cache / strict TLS). Lazy import mirrors publish_pocket's site_plans
    # use — keeps the billing catalog off the module-import path.
    from pocketpaw_ee.cloud.billing import site_plans

    cf = _cloudflare or _cf_client()
    site = await _load(workspace_id, site_id)

    # Already connected → return what we have, without touching Cloudflare. Adding
    # the same hostname twice used to append a SECOND row (only allowed_origins was
    # de-duped), which under routing means two routes for one pattern and a teardown
    # that removes half of it. Cloudflare would reject the duplicate hostname anyway
    # (1406); answering from the stored row turns "you pressed Add twice" into the
    # same CNAME instruction rather than an error about a conflict with itself.
    hostname = _normalize_hostname(hostname)
    existing = next((d for d in site.domains if _normalize_hostname(d.hostname) == hostname), None)
    if existing is not None:
        # ...but repair a MISSING route first. Domains connected before this lane
        # shipped all have ``cf_route_id == ""`` and no route, so they serve the
        # fallback origin while Cloudflare reports the hostname active and the panel
        # shows them green. Pressing Add again is the only self-service action there is;
        # without this it returned the stored row and changed nothing. Also recovers a
        # route lost to a partial failure.
        script = _route_target(site)
        if script and not existing.cf_route_id:
            existing.cf_route_id = await cf.create_worker_route(
                pattern=_route_pattern(existing.hostname), script=script
            )
            await site.set({"domains": [d.model_dump() for d in site.domains]})
        return DomainStatusResponse(
            hostname=existing.hostname,
            cname_target=existing.cname_target,
            status=existing.status,
        )

    script = _route_target(site)
    if script and not site.deployed:
        raise ValidationError(
            "sites.domain_needs_publish",
            "Publish the site before connecting a domain — a custom domain has to "
            "point at a published site, and this one hasn't been published yet.",
        )

    # A custom domain is a PAID per-site capability, so ask whether this site is
    # entitled to one BEFORE anything is created. Until 2026-08-15 nothing asked:
    # the tier was resolved just below, but only to pass ``cloudflare_features`` to
    # provisioning (BC-10 resale), and no branch anywhere read whether the tier
    # granted the domain itself. The endpoint's only gate was RBAC, which is
    # permission rather than billing, so a base-tier site attached a custom domain
    # and kept it — as did a paid site whose subscription was cancelled or, with no
    # Dodo product configured, never charged at all.
    #
    # Placed HERE, and the position is the contract:
    #   * AFTER the already-connected branch above returns, so this is never
    #     retroactive. A site that loses its entitlement keeps a live domain, and
    #     the re-Add route repair — the only self-service fix for a domain that
    #     silently serves the fallback origin — stays reachable. Detaching on
    #     downgrade happens at period end, which is not this seam.
    #   * BEFORE ``create_custom_hostname``. Refusing afterwards would leave a
    #     hostname on the shared zone with no Site row pointing at it: invisible to
    #     the product, and it makes the customer's next legitimate attach fail on a
    #     1406 duplicate they can neither see nor clear.
    await _assert_entitled_to_custom_domain(site)

    # Then the COUNT, per site: has THIS site already used the free floor's apex +
    # ``www``? The capability gate above asks whether this site may have a custom
    # domain at all; this is a different question, a different remedy, and a
    # different 402 code, so the UI can say "renew your subscription" and "this
    # site's free domain is in use" as the distinct things they are. Only a floor
    # site can trip it. Other sites in the workspace never count.
    #
    # Same position and the same reasons: after the already-connected return (never
    # retroactive, and the re-Add route repair stays reachable), before
    # ``create_custom_hostname`` (a refusal after Cloudflare accepts the hostname
    # strands it on the shared zone, invisible to the product and blocking the
    # customer's next legitimate attach with a 1406 they cannot clear).
    host_exceeded, _hosts, host_limit = await _hostname_cap_exceeded(site)
    if host_exceeded:
        logger.info(
            "sites: refused a custom domain for site %s — it already carries %s "
            "hostnames, limit %s on the free floor",
            site.id,
            _hosts,
            host_limit,
        )
        raise CustomDomainLimitError(limit=host_limit)  # type: ignore[arg-type]

    # Resolve the site's tier → its cloudflare_features and provision them on the
    # custom hostname. A base-tier (or unknown) site resolves to an empty set, so
    # create_custom_hostname stays on the basic path.
    # ``site_scoped_tier`` — the named seam for reading a STORED ``plan_tier``.
    # It is equivalent to ``get_site_plan`` since the org flats were retired
    # (2026-09-06), so this is a shape the code holds rather than a live guard;
    # the mutation swapping it for the plain lookup escapes, and that is recorded
    # in ``site_scoped_tier``'s own docstring rather than pretended away here.
    #
    # The GUARD that still fires at this seam is the ``else set()`` below: a tier
    # this catalog does not recognise — a retired key, a typo, a restored document
    # from a future schema — provisions NOTHING. Defaulting it to anything else
    # would hand a site the WAF and edge-cache controls nobody billed it for.
    plan = site_plans.site_scoped_tier(site.plan_tier)
    features = set(plan.cloudflare_features) if plan else set()
    ch = await cf.create_custom_hostname(hostname, features=features)

    route_id = ""
    if script:
        try:
            route_id = await cf.create_worker_route(
                pattern=_route_pattern(ch.hostname), script=script
            )
        except Exception:
            # Compensate, then re-raise the ORIGINAL failure: the rollback is
            # housekeeping, and reporting its outcome instead would replace the real
            # reason the domain could not be added with a second, less useful one.
            try:
                await cf.delete_custom_hostname(ch.id)
            except Exception:  # noqa: BLE001 — best effort; the original error wins
                logger.exception(
                    "sites: could not roll back custom hostname %s after a failed "
                    "route create — it may need removing by hand",
                    ch.hostname,
                )
            raise

    site.domains.append(
        _SiteDomainDoc(
            hostname=ch.hostname,
            cf_hostname_id=ch.id,
            cname_target=ch.cname_target,
            status=ch.status.value,
            cf_route_id=route_id,
        )
    )
    # Authorize the site's own origin for capture: the deployed form posts from
    # this host, and origin_allowed host-matches it against allowed_origins. Done
    # here so connecting a domain needs no separate "allow this origin" step.
    if ch.hostname not in site.allowed_origins:
        site.allowed_origins.append(ch.hostname)
    # Targeted ``set``, not ``save()`` — this module's own header (the build-lane note)
    # warns why: a build runs for MINUTES beside a publish writing ``url`` / ``deployed``
    # / ``build_status`` on the same row, and a full save from a doc loaded before those
    # writes rolls them back. Land after the terminal build write and ``build_status``
    # reverts to in-flight permanently, at which point ``build_state.should_enqueue``
    # refuses to republish that site ever again. Only these two fields changed here.
    await site.set(
        {
            "domains": [d.model_dump() for d in site.domains],
            "allowed_origins": list(site.allowed_origins),
        }
    )
    return DomainStatusResponse(
        hostname=ch.hostname, cname_target=ch.cname_target, status=ch.status.value
    )


async def remove_domain(
    *,
    workspace_id: str,
    site_id: str,
    hostname: str,
    _cloudflare: Any | None = None,
) -> None:
    """Disconnect a custom domain: drop its route, its hostname, and its origin.

    There was no teardown path at all before this, and its absence is not cosmetic.
    A hostname left on the zone counts against the account's quota forever, keeps
    pointing at a Worker that may no longer exist, and — because Cloudflare rejects
    duplicates — permanently blocks anyone from connecting that domain to a different
    site.

    Ordering is deliberate: the ROUTE goes first, so the domain stops being served
    before it stops being recognised. The reverse order leaves a window where
    Cloudflare no longer knows the hostname while a route still claims it.

    Both deletes treat a Cloudflare 404 as success (see ``cloudflare_client``): the
    goal is a state, not an event, and a teardown that cannot finish leaves exactly the
    orphan it was called to remove. The local row is dropped even if Cloudflare has
    already forgotten both — otherwise a partially-torn-down domain would be
    un-removable from the UI forever.
    """
    cf = _cloudflare or _cf_client()
    site = await _load(workspace_id, site_id)
    hostname = _normalize_hostname(hostname)
    dom = next((d for d in site.domains if _normalize_hostname(d.hostname) == hostname), None)
    if dom is None:
        raise NotFound("domain", hostname)

    if dom.cf_route_id:
        await cf.delete_worker_route(dom.cf_route_id)
    if dom.cf_hostname_id:
        await cf.delete_custom_hostname(dom.cf_hostname_id)

    site.domains = [d for d in site.domains if _normalize_hostname(d.hostname) != hostname]
    # The origin was authorized by add_domain purely so this domain's forms could
    # post; with the domain gone it is a standing grant to a host we no longer serve.
    site.allowed_origins = [o for o in site.allowed_origins if _normalize_hostname(o) != hostname]
    # Targeted ``set`` for the same reason ``add_domain`` uses one — see there.
    await site.set(
        {
            "domains": [d.model_dump() for d in site.domains],
            "allowed_origins": list(site.allowed_origins),
        }
    )
    # A DO site's Worker accepts WebSockets from its origins; drop this one live.
    if dom.status == "live":
        await _refresh_do_origins(site, cf)
        await _turnstile_resync(site)
    # no-event: no SiteDomain event type exists — add_domain does not emit one either,
    # and inventing a half of the pair here would leave connects silent and
    # disconnects loud. Both belong in the reconciler work the design defers.


async def domain_status(
    *,
    workspace_id: str,
    site_id: str,
    hostname: str,
    _cloudflare: Any | None = None,
) -> DomainStatusResponse:
    """Poll Cloudflare for the hostname's current status and persist it."""
    cf = _cloudflare or _cf_client()
    site = await _load(workspace_id, site_id)
    hostname = _normalize_hostname(hostname)
    dom = next((d for d in site.domains if _normalize_hostname(d.hostname) == hostname), None)
    if dom is None:
        raise NotFound("domain", hostname)
    status: HostnameStatus = await cf.get_hostname_status(dom.cf_hostname_id)
    prev_status = dom.status
    was_live = dom.status == "live"
    dom.status = status.value
    # Targeted ``set`` for the same reason ``add_domain`` uses one: the Domains page
    # polls this every 15 s, and a full save from a doc loaded before the Cloudflare
    # call rolls back a concurrent publish's url / build_status.
    await site.set({"domains": [d.model_dump() for d in site.domains]})
    if was_live != (dom.status == "live"):
        # Into or out of ``live``: a DO site's allowed WebSocket origins changed,
        # and so did the hosts its Turnstile widget must cover.
        await _refresh_do_origins(site, cf)
        await _turnstile_resync(site)
    if dom.status != prev_status and dom.status in ("live", "error"):
        await _notify_domain_settled(site, dom)
    return DomainStatusResponse(
        hostname=dom.hostname, cname_target=dom.cname_target, status=status.value
    )


async def _notify_domain_settled(site: _SiteDoc, dom: Any) -> None:
    """Bell row when a custom domain goes live or fails. Fires from the status poll."""
    from pocketpaw_ee.sites.notify import notify_site, site_label

    live = dom.status == "live"
    await notify_site(
        site,
        kind="site_domain_verified" if live else "site_domain_failed",
        event_id=f"{dom.cf_hostname_id or dom.hostname}:{dom.status}",
        title="Your domain is connected" if live else "Your domain couldn't connect",
        body=(
            f"{site_label(site)}: {dom.hostname} is live."
            if live
            else f"{site_label(site)}: {dom.hostname} failed verification. "
            "Check its DNS record and try again."
        ),
    )


# ── SA-4: the visitor-analytics read ────────────────────────────────────────
#
# THE ONE RULE GOVERNING EVERYTHING BELOW: never invent a zero. Four situations can
# produce an empty-looking dashboard and they are four different sentences to the
# customer —
#
#   1. this plan does not buy analytics                    → ``not_entitled``
#   2. it does, but nothing has ever been recorded         → ``never_counted``
#   3. counting, and genuinely nobody visited              → ``ok`` with real zeros
#   4. the read itself failed                              → an EXCEPTION, never a status
#
# Only the third is a report about traffic. Rendering the first two as "0 visitors"
# tells a customer their marketing is not working when the truth is that they have not
# upgraded, or have not republished since they did. And the fourth is deliberately not
# a status value at all: a client that maps an unfamiliar status to "no data" would
# turn a Cloudflare outage into a quiet week, so a failed read leaves as a CloudError
# and arrives as an error response.
#
# THE WINDOWS ARE A CLOSED SET, and that is a SQL-injection control rather than a UX
# choice. The Analytics Engine SQL endpoint takes raw text with no parameter binding
# (see ``cloudflare_client.query_analytics_sql``), so nothing user-controlled may be
# interpolated into a statement. A caller's ``window`` selects a row from this table
# and never reaches the SQL; the only other substitution is the site id, which has
# already round-tripped through ``ObjectId`` and is re-checked at the call site.
#
# Retention at Cloudflare is THREE MONTHS, so ``90d`` is the longest window that can
# return anything and there is no point offering more.
_ANALYTICS_WINDOWS: dict[str, int] = {"24h": 1, "7d": 7, "30d": 30, "90d": 90}
_ANALYTICS_DEFAULT_WINDOW = "7d"

# Cloudflare drops a row three months after it is written. On the wire (see
# ``SiteAnalyticsResponse.retention_days``) so a UI can say why the earliest date it
# offers is the one it offers, rather than looking like it lost the data.
_ANALYTICS_RETENTION_DAYS = 90

# How many rows a breakdown returns. A top-N list, not a full inventory: a site with
# four thousand paths would otherwise send four thousand rows to render ten.
_ANALYTICS_BREAKDOWN_LIMIT = 10

# THE CACHE. A dashboard reload must not be a Cloudflare round trip: Analytics Engine
# bills READ queries and the free allowance is 10,000 a day for the whole account,
# which four people leaning on F5 can spend by lunchtime. One entry per (site, window)
# holding the assembled response.
#
# Sixty seconds, chosen against what the data can actually do rather than picked round.
# The counter writes a row per pageview with no aggregation delay, so a shorter TTL
# buys freshness that visitors cannot produce; a longer one starts to feel stale on the
# release-day reload this panel exists for.
#
# IN-PROCESS AND DELIBERATELY NOT SHARED. A second API replica keeps its own, so the
# worst case is one query set per replica per minute rather than one per account —
# still far under the allowance, and it costs no Redis dependency on a read whose whole
# value is being cheap. Bounded so a workspace with thousands of sites cannot grow it
# without limit.
#
# ONLY SUCCESSES ARE CACHED. A failed read raises, and caching a failure would extend a
# Cloudflare blip into a minute of errors for everyone.
_ANALYTICS_CACHE_TTL_SECONDS = 60.0
_ANALYTICS_CACHE_MAX_ENTRIES = 512
_analytics_cache: dict[tuple[str, str, str], tuple[float, SiteAnalyticsResponse]] = {}


def _analytics_cache_get(key: tuple[str, str, str]) -> SiteAnalyticsResponse | None:
    """The cached response for this (workspace, site, window), or None.

    ``monotonic`` rather than wall time so an NTP correction or a DST jump cannot make
    an entry look hours old — or hours in the future, which would pin it forever."""
    hit = _analytics_cache.get(key)
    if hit is None:
        return None
    expires_at, response = hit
    if time.monotonic() >= expires_at:
        _analytics_cache.pop(key, None)
        return None
    return response


def _analytics_cache_put(key: tuple[str, str, str], response: SiteAnalyticsResponse) -> None:
    """Cache one assembled response, evicting expired entries first.

    The eviction sweep is what keeps this bounded without an LRU: entries expire in a
    minute anyway, so dropping the dead ones is almost always enough. The hard cap
    behind it clears the whole map rather than choosing a victim — at this size the
    next request simply re-queries, and a correct dumb policy beats a clever one on a
    cache whose entries are worth a fraction of a cent each."""
    if len(_analytics_cache) >= _ANALYTICS_CACHE_MAX_ENTRIES:
        now = time.monotonic()
        for stale in [k for k, (expires_at, _) in _analytics_cache.items() if now >= expires_at]:
            _analytics_cache.pop(stale, None)
        if len(_analytics_cache) >= _ANALYTICS_CACHE_MAX_ENTRIES:
            _analytics_cache.clear()
    _analytics_cache[key] = (time.monotonic() + _ANALYTICS_CACHE_TTL_SECONDS, response)


def _analytics_int(row: dict, key: str) -> int:
    """One numeric cell out of an Analytics Engine row.

    The SQL API answers JSON, and an aggregate comes back as a number or — for the
    64-bit sums — as a STRING holding one, which is how ClickHouse-shaped APIs avoid
    JavaScript's integer limit. Both are read; anything else is 0 rather than a 500,
    because a malformed cell in one breakdown row must not cost the whole panel.

    A missing key is 0 too, and that is safe HERE and only here: this runs after the
    caller has established that the read SUCCEEDED. The "never invent a zero" rule is
    about the four states above, not about a cell inside a row that really came back.

    A string is parsed as an INTEGER FIRST and only then as a float. Going through
    ``float`` unconditionally would round every count above 2^53 to the nearest even —
    which is precisely the range the string encoding exists to protect, so the shortcut
    would corrupt exactly the values it was written to handle."""
    raw = row.get(key)
    if isinstance(raw, bool):
        return 0
    if isinstance(raw, (int, float)):
        return int(raw)
    if isinstance(raw, str):
        text = raw.strip()
        try:
            return int(text)
        except ValueError:
            pass
        try:
            return int(float(text))
        except ValueError:
            return 0
    return 0


def _analytics_label(row: dict, key: str, *, empty: str) -> str:
    """One label cell, with the name an empty one is reported under.

    A blank is a REAL answer for most of these dimensions and must not be dropped: an
    empty referrer is a direct visit, an empty country is a request Cloudflare could
    not geolocate. Silently discarding those rows would inflate every remaining
    percentage — the classic way a chart lies without a single wrong number in it."""
    raw = row.get(key)
    text = raw.strip() if isinstance(raw, str) else ""
    return text or empty


def _analytics_breakdown(
    rows: list[dict], *, label_key: str, empty: str
) -> list[SiteAnalyticsBreakdown]:
    """Map query rows onto breakdown rows, in the order the query returned them."""
    return [
        SiteAnalyticsBreakdown(
            label=_analytics_label(row, label_key, empty=empty),
            pageviews=_analytics_int(row, "pageviews"),
            visitors=_analytics_int(row, "visitors"),
        )
        for row in rows
    ]


def _analytics_sql(
    *,
    select: str,
    site_id: str,
    days: int,
    group: str = "",
    limit: int = 0,
    where: str = "",
    outer: str = "",
    order: str = "pageviews DESC",
) -> str:
    """Build ONE Analytics Engine statement over this site's pageview rows.

    EVERY value interpolated here is one this module controls: ``site_id`` is
    re-validated as a 24-character hex ObjectId immediately below, ``days`` comes from
    ``_ANALYTICS_WINDOWS``, and ``select`` / ``group`` are literals written in this
    file. Nothing a request carries reaches the statement, which is the contract the
    SQL endpoint demands — it has no parameter binding, so a caller that interpolates a
    request value has written an injection.

    ``SUM(_sample_interval)`` rather than ``COUNT()``: Analytics Engine downsamples a
    hot index and exposes the sampling rate per row, so a plain count under-reports
    exactly the busiest sites — the ones most likely to notice. Distinct visitors are
    counted the way they are stored, on the per-day hash in ``blob4``, so a visitor who
    returns tomorrow counts twice. That is the privacy design rather than a defect: the
    salt rotates at UTC midnight, so no join across days is possible even in principle.

    ``where`` ANDs one more condition onto the window filter, and ``outer`` wraps the
    whole statement in a second SELECT reading its rows — the SUBQUERY FORM the visit
    metrics need, and the only shape in which they are reachable, since the SQL API
    documents a subquery in FROM but neither JOIN, UNION nor a CTE. Both are literals
    written in this file exactly as ``select`` and ``group`` are, for the same reason.
    The dataset, the site filter and the window all stay on the INNER half — the only
    half that touches a table — so a subquery form is scoped by the same two conditions
    every other statement here is.

    ``order`` names the sort a grouped statement gets. It defaults to the breakdowns'
    ``pageviews DESC``, which is what makes their LIMIT a top-N; the time series overrides
    it with the bucket, because a chart's rows are read by WHEN and sorting a quarter of
    days by traffic would be a sort whose result nothing looks at. Another literal written
    in this file, for the reason the paragraph above gives.
    """
    if not re.fullmatch(r"[0-9a-f]{24}", site_id):
        # Belt and braces behind ``_load``'s ObjectId round-trip. This is the last
        # place before raw SQL, and the cost of being wrong is an injected query
        # against the account's whole analytics dataset.
        raise ValidationError("sites.invalid_site_id", "site_id is not a site identifier")
    from pocketpaw_ee.sites import analytics_worker

    parts = [
        f"SELECT {select}",
        f"FROM {analytics_worker.dataset_name()}",
        f"WHERE index1 = '{site_id}' AND timestamp > NOW() - INTERVAL '{int(days)}' DAY",
    ]
    if where:
        parts.append(f"AND {where}")
    if group:
        parts.append(f"GROUP BY {group}")
        if not outer:
            # The sort is what makes a breakdown's LIMIT a top-N. An aggregate reading a
            # subquery does not care what order its rows arrive in, so the outer form does
            # not pay Cloudflare to sort a site's whole visit table and then discard it.
            parts.append(f"ORDER BY {order}")
    if limit:
        parts.append(f"LIMIT {int(limit)}")
    if outer:
        parts = [f"SELECT {outer}", "FROM (", *parts, ")"]
    parts.append("FORMAT JSON")
    return "\n".join(parts)


# The dimensions a stored row can answer, and the blob each sits in. The layout is a
# CONTRACT with ``analytics_worker`` — Analytics Engine columns are positional and have
# no names, so reading the wrong blob silently reports referrers as countries.
#
# ``blob5`` is a DEVICE CLASS that may or may not be there. A row written before SA-3
# has four blobs and a row written after has five; Analytics Engine has no schema and
# answers an empty string for a blob a row never carried, so both shapes arrive here in
# one window and neither may crash. See ``_analytics_devices`` for what an empty one
# means and why it is bucketed rather than dropped.
_ANALYTICS_DIMENSIONS: tuple[tuple[str, str, str], ...] = (
    ("top_pages", "blob1", "(unknown)"),
    ("referrers", "blob2", "(direct)"),
    ("countries", "blob3", "(unknown)"),
    ("devices", "blob5", "unknown"),
)


# ── AD-2: the visit statement ────────────────────────────────────────────────
#
# A VISIT is a run of pageviews sharing ``blob6``, the id the counting Worker stamps on
# every row under a salt that rotates on the HOUR — ``analytics_worker``'s row contract
# holds the construction and the hour-boundary caveat. Grouping by an id STORED at write
# time is the whole reason these numbers are reachable: the SQL API documents a subquery
# in FROM but neither JOIN, UNION nor a CTE, so RECONSTRUCTING a visit at read time —
# ordering one visitor's timestamps and cutting them on an inactivity gap — is not
# expressible here at all, and the fallback is pulling raw rows and clustering them in
# Python on a read path whose entire value is being cheap.
#
# The inner statement answers ONE ROW PER VISIT: how many pages it viewed, how long it
# lasted, and the sampling interval its rows carry. The outer collapses those into three
# integers. Bounce rate and mean duration are deliberately NOT computed in SQL — they are
# ratios whose denominators go to zero in two ordinary situations (a window with no
# visits, and a window of nothing but bounces), and both have to be answered as "not
# measurable" rather than as a zero. That belongs where it can be said.
#
# WHY THE OUTER SUMS AN INTERVAL RATHER THAN COUNTING ROWS. Analytics Engine downsamples
# a hot index: it keeps a fraction of the rows and sets ``_sample_interval`` on each
# survivor to the number of rows it stands for. Counting the subquery's rows would
# under-report visits by exactly that factor on the busiest sites — the failure
# ``SUM(_sample_interval)`` exists to prevent, one level up — and it would leave visits on
# a different scale from the pageviews they are divided into. Each visit is therefore
# weighted by the interval its own rows carry, ``MAX`` of them so a sampling rate that
# changed mid-visit cannot round the estimate down. The weight is exact for a
# single-pageview visit, which is every bounce, and generous for a long visit that
# survived sampling on several rows. Unsampled traffic weighs 1 and the question does not
# arise.
_ANALYTICS_VISIT_SELECT = (
    "blob6 AS visit, "
    "SUM(_sample_interval) AS pageviews, "
    "MAX(_sample_interval) AS sample_interval, "
    "toUnixTimestamp(MAX(timestamp)) - toUnixTimestamp(MIN(timestamp)) AS seconds"
)

# Rows written before AD-1 carry no visit id, and Analytics Engine answers an empty string
# for a blob a row never held. Left in, every one of them would group TOGETHER into a
# single fabricated visit spanning the window: one visit, thousands of pageviews, a
# duration measured in days, and not one number on the panel true. Dropped instead — and
# their absence is what the fourth empty state is read from.
_ANALYTICS_VISIT_RECORDED = "blob6 != ''"

_ANALYTICS_VISIT_TOTALS = (
    "SUM(sample_interval) AS visits, "
    "sumIf(sample_interval, pageviews = 1) AS bounces, "
    "sumIf(seconds * sample_interval, pageviews > 1) AS total_seconds"
)


# ── AD-4: the time series ────────────────────────────────────────────────────
#
# WHICH BUCKET EACH WINDOW GETS, and the reasoning, because the two long windows are the
# ones a reader will question. A bar chart stops being readable somewhere around a hundred
# bars — past that the bars are thinner than the gaps between them and the axis labels
# collide — so the bucket has to divide the window into fewer than that:
#
#   24h → HOUR, 25 buckets. The only window short enough for hours, and the one where
#         hours are what the reader actually wants: "when today did the traffic come".
#   7d  → DAY, 8 buckets. Hourly would be 168, past the limit — and a week read hour by
#         hour is a chart of the same daily shape drawn seven times, which answers a
#         question ("what time of day do people read") that 24h already answers better.
#   30d → DAY, 31 buckets. Hourly would be 720.
#   90d → DAY, 91 buckets. Just inside the limit, and the reason there is no third bucket
#         size: a week bucket would fit a quarter into 13 bars, but it would also make the
#         series' units change twice across four windows for one bar's worth of clutter.
#
# The counts are one MORE than the window's name suggests because the window is a rolling
# one — ``timestamp > NOW() - INTERVAL 'n' DAY``, not a calendar range — so its start lands
# inside a bucket rather than on one. That leading bucket is genuinely partial and is kept
# rather than dropped: dropping it would delete real traffic from the chart and leave the
# series summing to less than the pageview total printed directly above it.
_ANALYTICS_SERIES_HOUR = "hour"
_ANALYTICS_SERIES_DAY = "day"
_ANALYTICS_SERIES_INTERVALS: dict[str, str] = {
    "24h": _ANALYTICS_SERIES_HOUR,
    "7d": _ANALYTICS_SERIES_DAY,
    "30d": _ANALYTICS_SERIES_DAY,
    "90d": _ANALYTICS_SERIES_DAY,
}

# The bucketing expression per interval. ``toStartOfHour`` and ``toStartOfDay`` are both in
# the SQL API's documented date-and-time set, and both work in UTC with no zone argument —
# which is the zone every other stamp on this response is in, so nothing here has to
# reconcile two.
#
# Wrapped in ``toUnixTimestamp`` — also documented, and already used by the visit statement
# — so the bucket arrives as an INTEGER rather than as whatever string form the JSON
# renderer picks for a DateTime. An integer needs no parsing contract with Cloudflare, goes
# through ``_analytics_int`` like every other cell here, and cannot be read in the wrong
# zone on the way in.
_ANALYTICS_SERIES_BUCKET_SQL: dict[str, str] = {
    _ANALYTICS_SERIES_HOUR: "toStartOfHour(timestamp)",
    _ANALYTICS_SERIES_DAY: "toStartOfDay(timestamp)",
}

_ANALYTICS_SERIES_STEP: dict[str, timedelta] = {
    _ANALYTICS_SERIES_HOUR: timedelta(hours=1),
    _ANALYTICS_SERIES_DAY: timedelta(days=1),
}


async def site_analytics(
    *,
    workspace_id: str,
    site_id: str,
    window: str = _ANALYTICS_DEFAULT_WINDOW,
    _cloudflare: Any | None = None,
) -> SiteAnalyticsResponse:
    """Visitor analytics for ONE site over ONE window (GET /sites/{id}/analytics).

    Tenant-scoped through ``_load``, so a missing, malformed or cross-tenant site id is
    a 404 exactly as it is on every sibling per-site read. That check runs FIRST — a
    caller must not be able to learn that another workspace's site exists by watching
    which error comes back.

    Entitlement is resolved through ``entitlements.site_analytics_entitled``, the SAME
    predicate the publish path gates the counter on. Not a second copy: a site whose
    publish counted but whose read refuses is a customer paying for a blank chart, and
    the reverse serves numbers a site was never entitled to gather.

    THE FOUR OUTCOMES, and why three of them return no numbers at all:

    * NOT ENTITLED — nothing was ever recorded and nothing can be until the plan
      changes. The metrics stay None so a UI that renders them without reading the
      status shows blanks rather than a confident zero.
    * NEVER COUNTED — entitled, but ``analytics_since`` is None, which after the SA-4
      write rule means precisely "no publish has deployed a counter, so nothing is
      recording". Republishing starts it; upgrading does not backfill, because the rows
      do not exist to backfill from.
    * OK — a counter is up. The numbers are real, and they may legitimately be zero.
    * THE READ FAILED — this raises. ``query_analytics_sql`` is fail-closed by design
      and its ValidationError travels out of here untouched, because a failed read is
      not a report about the site's traffic and must not arrive shaped like one.

    ``devices`` and ``visits`` may each come back None with their own name in
    ``unrecorded``. That is not a fifth status: the stored row has GROWN twice since
    the oldest rows in a window were written, so one part of an otherwise healthy
    response can be unanswerable while the rest of it is real. See
    ``_analytics_devices`` and ``_analytics_visits``.

    ``series`` is NOT one of those. It groups on the row's own timestamp, which every
    stored row has carried since the first one, so there is no row shape it cannot answer
    and no window in which it goes unrecorded — a quiet week is a full range of zeroes.
    See ``_analytics_series`` for why the range is generated rather than returned.
    """
    doc = await _load(workspace_id, site_id)

    window = window.strip() or _ANALYTICS_DEFAULT_WINDOW
    days = _ANALYTICS_WINDOWS.get(window)
    if days is None:
        raise ValidationError(
            "sites.invalid_analytics_window",
            f"window must be one of: {', '.join(sorted(_ANALYTICS_WINDOWS))}",
        )

    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    entitled = entitlements_service.site_analytics_entitled(
        plan_tier=getattr(doc, "plan_tier", None),
        subscription_status=getattr(doc, "subscription_status", None),
    )
    if not entitled:
        return _analytics_empty(site_id, window, ANALYTICS_STATUS_NOT_ENTITLED, None)

    since = getattr(doc, "analytics_since", None)
    if since is None:
        # Exactly "counting is off", after the write rule that CLEARS this field on a
        # publish carrying no counter. Nothing to query, and querying anyway would
        # spend a billed read to confirm an emptiness whose reason is already known.
        return _analytics_empty(site_id, window, ANALYTICS_STATUS_NEVER_COUNTED, None)

    # The cache is checked AFTER the two states above, which cost nothing to recompute,
    # and after ``_load``, so a cached entry can never answer a cross-tenant request.
    cache_key = (workspace_id, site_id, window)
    cached = _analytics_cache_get(cache_key)
    if cached is not None:
        return cached

    cf = _cloudflare or _cf_client()
    totals_rows = await cf.query_analytics_sql(
        _analytics_sql(
            select="SUM(_sample_interval) AS pageviews, COUNT(DISTINCT blob4) AS visitors",
            site_id=site_id,
            days=days,
        )
    )
    # An aggregate with no GROUP BY answers exactly one row. No rows at all means the
    # window held no data — a real answer, and the ``ok``-with-zeros state rather than a
    # failure. A failure would already have raised out of the client.
    totals = totals_rows[0] if totals_rows else {}
    pageviews = _analytics_int(totals, "pageviews")

    # THE VISIT QUERY, read here rather than beside the breakdowns because its empty
    # state is decided against the totals above: no visits AND no pageviews is a quiet
    # week, while no visits AND real pageviews is a window written before the visit id
    # existed. Those are different sentences — see ``_analytics_visits``.
    visit_rows = await cf.query_analytics_sql(
        _analytics_sql(
            select=_ANALYTICS_VISIT_SELECT,
            site_id=site_id,
            days=days,
            group="visit",
            where=_ANALYTICS_VISIT_RECORDED,
            outer=_ANALYTICS_VISIT_TOTALS,
        )
    )
    visits, visits_unrecorded = _analytics_visits(
        visit_rows[0] if visit_rows else {}, pageviews=pageviews
    )

    # THE SERIES. One more grouped read of the same rows the totals came from, bucketed by
    # the row's own timestamp. It is ordered by the bucket rather than by traffic because a
    # chart reads its rows by WHEN — and the range it fills is built below, not taken from
    # what came back, so a bucket nobody visited is a zero instead of a hole.
    interval = _ANALYTICS_SERIES_INTERVALS[window]
    series_rows = await cf.query_analytics_sql(
        _analytics_sql(
            select=(
                f"toUnixTimestamp({_ANALYTICS_SERIES_BUCKET_SQL[interval]}) AS bucket, "
                "SUM(_sample_interval) AS pageviews, "
                "COUNT(DISTINCT blob4) AS visitors"
            ),
            site_id=site_id,
            days=days,
            group="bucket",
            order="bucket",
        )
    )
    series = _analytics_series(series_rows, interval=interval, days=days, since=since)

    breakdowns: dict[str, list[SiteAnalyticsBreakdown]] = {}
    for field, blob, empty in _ANALYTICS_DIMENSIONS:
        rows = await cf.query_analytics_sql(
            _analytics_sql(
                select=(
                    f"{blob} AS label, SUM(_sample_interval) AS pageviews, "
                    "COUNT(DISTINCT blob4) AS visitors"
                ),
                site_id=site_id,
                days=days,
                group="label",
                limit=_ANALYTICS_BREAKDOWN_LIMIT,
            )
        )
        breakdowns[field] = _analytics_breakdown(rows, label_key="label", empty=empty)

    devices, unrecorded = _analytics_devices(breakdowns["devices"])
    response = SiteAnalyticsResponse(
        site_id=site_id,
        window=window,
        status=ANALYTICS_STATUS_OK,
        counting_since=_analytics_iso(since),
        retention_days=_ANALYTICS_RETENTION_DAYS,
        pageviews=pageviews,
        visitors=_analytics_int(totals, "visitors"),
        visits=visits,
        series=series,
        top_pages=breakdowns["top_pages"],
        referrers=breakdowns["referrers"],
        countries=breakdowns["countries"],
        devices=devices,
        unrecorded=unrecorded + visits_unrecorded,
    )
    _analytics_cache_put(cache_key, response)
    return response


def _analytics_devices(
    rows: list[SiteAnalyticsBreakdown],
) -> tuple[list[SiteAnalyticsBreakdown] | None, list[str]]:
    """Split the device breakdown into what to serve and what to declare unrecorded.

    THE ROW SHAPE CHANGED UNDER THIS READER, which is why this is its own function. A
    pageview row written before SA-3's device class holds four blobs; one written after
    holds five. Analytics Engine has no schema and no column names — a blob a row never
    carried reads as an empty string — so both shapes arrive here together inside a
    single window, and neither may crash.

    An EMPTY device label is therefore ambiguous in one direction only: it is a row that
    recorded nothing about the device, whether because it predates the change or because
    the class could not be determined. Either way it belongs in the ``unknown`` bucket
    rather than being discarded, since discarding it would rescale every real device's
    share against a smaller total.

    When EVERY row is unknown the dimension is not answered-and-empty, it is
    unanswerable: SA-3 has not landed, or nothing has been published since it did. That
    returns None plus ``"devices"`` in ``unrecorded``, which a client renders as "not
    recorded" instead of as a chart of one bar called unknown. An empty list would read
    as "no devices", and omitting the field is indistinguishable from a version skew.
    """
    if not rows or all(row.label == "unknown" for row in rows):
        return None, ["devices"]
    return rows, []


def _analytics_visits(row: dict, *, pageviews: int) -> tuple[SiteAnalyticsVisits | None, list[str]]:
    """The visit block for one window, or None plus ``"visits"`` in ``unrecorded``.

    THE FOURTH EMPTY STATE IS DECIDED HERE, and it is the device class's problem one
    metric over. A site published before AD-1 is counting pageviews perfectly well and
    stamping a visit id on none of them, so the visit query answers nothing while the
    totals answer real traffic. Rendering that as 0 visits and a 0% bounce rate would be
    the invented zero this whole endpoint is built against — and a worse one than the
    others, because 0% bounce does not look like an empty panel, it looks like a
    spectacular result. Real pageviews with no visits therefore returns None and names
    ``"visits"`` unrecorded, which a client shows as "republish to start measuring
    visits", the way it already shows a device class it cannot answer.

    NO pageviews and no visits is a different sentence and keeps its numbers: the site is
    counting, the window is genuinely quiet, and that zero is honest. The two ratios stay
    None even then, because a bounce rate over zero visits is undefined rather than zero.

    A MIXED WINDOW — some rows before the republish, some after — reports the visits it
    can measure and under-states them until the window has rolled past that publish. It
    is the shape ``counting_since`` already has, and it is transient by the length of the
    window; refusing the whole block instead would black the panel out for up to ninety
    days after an upgrade."""
    visits = _analytics_int(row, "visits")
    if visits <= 0:
        if pageviews > 0:
            return None, ["visits"]
        return SiteAnalyticsVisits(count=0), []
    # Clamped because the remainder is a denominator below. More bounces than visits is
    # impossible out of the statement above, and a negative mean duration reaching a
    # customer's screen is not worth the one call it costs to make it unreachable.
    bounces = min(_analytics_int(row, "bounces"), visits)
    measured = visits - bounces
    total_seconds = _analytics_int(row, "total_seconds")
    return (
        SiteAnalyticsVisits(
            count=visits,
            # Rounded because a ratio of two sampled estimates means nothing in its
            # fifteenth decimal place, and the wire should not carry float noise that a
            # UI then has to hide.
            bounce_rate=round(bounces / visits, 4),
            duration_seconds=round(total_seconds / measured, 1) if measured else None,
        ),
        [],
    )


def _analytics_series_floor(moment: datetime, interval: str) -> datetime:
    """The start of the bucket a moment falls in, in UTC.

    A NAIVE value is read as UTC, for the reason ``_analytics_iso`` gives one function
    down: Mongo hands back a stamp written as tz-aware with no zone on it, and ``since``
    arrives here straight off the document. Without this the comparison against an aware
    window bound raises, and floor'ing whatever the host's local zone happens to be would
    start the chart at the machine's midnight rather than at the day's.
    """
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    moment = moment.astimezone(UTC)
    if interval == _ANALYTICS_SERIES_HOUR:
        return moment.replace(minute=0, second=0, microsecond=0)
    return moment.replace(hour=0, minute=0, second=0, microsecond=0)


def _analytics_series(
    rows: list[dict], *, interval: str, days: int, since: datetime
) -> SiteAnalyticsSeries:
    """The chart's points for one window — every bucket in the range, oldest first.

    THE RANGE IS GENERATED HERE AND THE QUERY ONLY FILLS IT, which is the whole reason
    this is a function rather than a comprehension over ``rows``. Analytics Engine answers
    one row per bucket that HAD traffic, and a chart drawn from that list joins the two
    ends of every gap with a straight line: an hour nobody visited does not appear as an
    empty hour, it stops existing, and a quiet Sunday is drawn as no Sunday at all. A zero
    is a measurement. A missing entry is a different claim and it is not a true one.

    IT COVERS THE WHOLE WINDOW, always: a seven-day request is seven days of buckets
    whether or not the site was counting for all of them. Trimming the start to when
    counting began is what the two earlier versions did, and rendered it is the worse
    failure — a two-day-old site answering a seven-day request with two bars fills the
    plot edge to edge and reads as a broken component. The leading empty run it was
    avoiding is explained on the panel, in words, directly under the chart.

    ROWS OUTSIDE THE RANGE ARE FOLDED INTO THE NEAREST END rather than dropped, because
    our clock and Cloudflare's ``NOW()`` are not the same clock and the newest bucket can
    land a moment past the end. Dropping it would leave the chart summing to less than the
    pageview total printed directly above it, with nothing on screen to explain the gap.
    The fold moves that traffic by at most one bucket.
    """
    step = _ANALYTICS_SERIES_STEP[interval]
    now = datetime.now(UTC)
    end = _analytics_series_floor(now, interval)
    # THE SERIES COVERS THE WHOLE WINDOW THE CALLER ASKED FOR. Two earlier versions
    # trimmed the start — first to ``counting_since``, then to the earliest bucket
    # carrying traffic — to stop a new site's ninety-day chart opening with eighty-eight
    # empty days. Seen rendered, that trim is the worse bug of the two it was choosing
    # between: a site counting for two days answered a SEVEN-day request with two bars,
    # which fill the plot edge to edge and read as a broken component rather than as a
    # short history. Asking for seven days and being shown two is also simply not the
    # question that was asked.
    #
    # The empty run it was avoiding is already explained, and not by this function: the
    # response carries ``counting_since``, and the panel prints "counting started on
    # <date>, part way through this period — the days before that were never recorded"
    # directly under the chart. A leading flat run with that sentence beneath it is not
    # ambiguous, and it is what every comparable product draws.
    #
    # Dropping the trim also removes the case the earlier fix existed for: a lapsed site's
    # rows sit inside the window on their own days, because nothing is moving the start
    # past them any more.
    start = _analytics_series_floor(now - timedelta(days=days), interval)

    buckets: dict[datetime, list[int]] = {}
    moment = start
    while moment <= end:
        buckets[moment] = [0, 0]
        moment += step

    for row in rows:
        stamp = _analytics_series_floor(
            datetime.fromtimestamp(_analytics_int(row, "bucket"), UTC), interval
        )
        cell = buckets[min(max(stamp, start), end)]
        cell[0] += _analytics_int(row, "pageviews")
        cell[1] += _analytics_int(row, "visitors")

    return SiteAnalyticsSeries(
        interval=interval,
        points=[
            SiteAnalyticsSeriesPoint(
                bucket=_analytics_iso(moment), pageviews=pageviews, visitors=visitors
            )
            for moment, (pageviews, visitors) in buckets.items()
        ],
    )


def _analytics_iso(moment: datetime) -> str:
    """A stored stamp as an ISO-8601 string in UTC.

    Mongo stores a datetime with no zone, so a value written as tz-aware reads back
    NAIVE. Putting that on the wire bare would let a client read a UTC instant as its
    own local time — a silent several-hour lie about when counting started, which is
    the very value a chart's x-axis begins at.
    """
    return utc_iso(moment) or ""


def _analytics_empty(
    site_id: str, window: str, status: str, since: datetime | None
) -> SiteAnalyticsResponse:
    """A response carrying a STATUS and no numbers.

    Every metric is left at its None default rather than zeroed, and that is the point
    of the shape: a client that renders the numbers without reading the status shows
    blanks, which is honest, instead of zeros, which are a claim about traffic nobody
    measured.
    """
    return SiteAnalyticsResponse(
        site_id=site_id,
        window=window,
        status=status,
        counting_since=_analytics_iso(since) if since is not None else None,
        retention_days=_ANALYTICS_RETENTION_DAYS,
    )


async def list_domains(*, workspace_id: str, site_id: str) -> list[DomainStatusResponse]:
    """Return the site's custom domains with their current statuses, read from
    the Site doc's ``domains`` list. Tenant-scoped via ``_load`` (a missing /
    cross-tenant site raises NotFound → 404). Backs the Domains tab's reload
    rehydration: no Cloudflare call, just the persisted state."""
    site = await _load(workspace_id, site_id)
    return [
        DomainStatusResponse(hostname=d.hostname, cname_target=d.cname_target, status=d.status)
        for d in site.domains
    ]


# How many manual receipts one site's client record retains, newest first. A site
# billed monthly for a decade is 120 rows, so this is generous enough that no real
# owner meets it — it exists to bound the document, not to ration the feature.
_INVOICE_KEEP = 500
_INVOICE_MAX_MINOR = 1_000_000_000_000  # = SiteInvoiceCreate's bound, after conversion


def _client_response(site: _SiteDoc) -> SiteClientResponse:
    """Project a Site doc onto the client-record wire shape. ``issued_at`` is
    serialized here rather than by the DTO so the wire always carries a plain ISO
    string, matching every other timestamp the sites surface returns."""
    return SiteClientResponse(
        site_id=str(site.id),
        name=site.client_name,
        contact=site.client_contact,
        notes=site.client_notes,
        invoices=[
            SiteInvoiceOut(
                id=inv.id,
                issued_at=utc_iso(inv.issued_at) or "",
                amount_cents=inv.amount_cents,
                currency=inv.currency,
                paid=inv.paid,
                note=inv.note,
                amount_unit=inv.amount_unit,
            )
            for inv in site.client_invoices
        ],
    )


async def get_site_client(*, workspace_id: str, site_id: str) -> SiteClientResponse:
    """Return the owner's client record for a site (name / contact / notes and the
    manual receipts recorded against it). Tenant-scoped via ``_load``, so a missing
    or cross-tenant site is a 404.

    A site that has never had a client recorded returns a BLANK record, not a 404:
    "no client yet" is the ordinary starting state of every site, and the Settings
    form renders the same fields either way. Reserving 404 for "no such site" keeps
    the two genuinely different failures distinguishable at the edge.
    """
    site = await _load(workspace_id, site_id)
    return _client_response(site)


async def update_site_metadata(
    *, workspace_id: str, site_id: str, body: SiteMetadataUpdate
) -> SiteResponse:
    """Patch a site's own title and blurb. THREE-WAY, like the client record.

    Writes through a targeted ``set()`` rather than ``save()``, for the reason
    ``update_site_client`` documents and which applies harder here: this is a
    human-paced edit against a document a BUILD also writes to. An owner renaming a
    site while a publish settles would, under ``save()``, push their whole stale
    snapshot back and silently roll ``build_status`` — and now ``delete_status`` —
    backwards. A field-scoped update cannot.

    An empty PATCH is a no-op read rather than an error, so a form that autosaves on
    blur does not surface a spurious failure.
    """
    body = SiteMetadataUpdate.model_validate(body)
    site = await _load(workspace_id, site_id)

    updates: dict[str, Any] = {}
    if "name" in body.model_fields_set:
        # The validator has already refused a blank name, so this strip cannot
        # produce one.
        updates["name"] = (body.name or "").strip()
    if "description" in body.model_fields_set:
        updates["description"] = (body.description or "").strip()

    if updates:
        await site.set(updates)
        site = await _load(workspace_id, site_id)
    return _to_response(site)


def _badge_entitlements(site: Any) -> Any:
    """``site`` resolved through the per-site plan rules (``badge_required`` et al.)."""
    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    return entitlements_service.resolve_site_entitlements(
        site_id=str(site.id),
        workspace_id=site.workspace,
        plan_tier=getattr(site, "plan_tier", None),
        subscription_status=getattr(site, "subscription_status", None),
        concierge_enabled=bool(getattr(site, "concierge_enabled", True)),
    )


async def badge_removal_entitled(site: Any, *, partner: Any = ...) -> bool:
    """May this site hide its branding? The one rule behind ``badge_hidden`` and the
    concierge's "Powered by" line (``paw_bar.router``).

    True when per-site billing is off for its workspace (OSS / self-host), else when
    the site's own plan resolves to ``badge_required=False``. ``partner`` is the
    workspace's Paw Partners profile when the caller already holds it (the frame's
    memo), so this costs no extra read there; omitted, it is loaded.
    """
    from pocketpaw_ee.cloud.billing.enforcement import sites_enforced_for

    if not await sites_enforced_for(getattr(site, "workspace", None), partner=partner):
        return True
    return not _badge_entitlements(site).badge_required


async def _assert_entitled_to_badge_removal(site: Any) -> None:
    """Refuse ``badge_hidden=True`` unless this site's own plan removes the badge.

    Written to look like ``_assert_entitled_to_custom_domain``: same resolver, same
    ``sites_enforced()`` gate, same per-site 402 shape. Reading ``plan_tier`` alone
    would let a lapsed or never-charged paid tier flip the switch. The rule itself is
    ``badge_removal_entitled``.

    This is a courtesy check, not the enforcement. ``_stamp_free_badge`` badges a
    free site whatever the stored flag says; refusing here only keeps the switch
    from claiming "hidden" on a page that will keep its badge. On OSS / self-host
    (``sites_enforced()`` off) the write is accepted and the stamper still decides.
    """
    if await badge_removal_entitled(site):
        return

    ent = _badge_entitlements(site)
    logger.info(
        "sites: refused hiding the badge on site %s — tier %s, subscription active: %s",
        site.id,
        ent.plan_tier,
        ent.subscription_active,
    )
    raise BadgeRemovalNotEntitled(
        plan_tier=ent.plan_tier,
        subscription_active=ent.subscription_active,
    )


async def update_site_branding(
    *, workspace_id: str, site_id: str, body: SiteBrandingUpdate
) -> SiteResponse:
    """Set the owner's "hide the PocketPaw badge" preference (VS-3).

    ``badge_hidden=True`` is gated on the site's plan and raises
    ``BadgeRemovalNotEntitled`` (402) BEFORE any write, so a refused request
    leaves the stored flag alone. ``False`` is always allowed.

    A PATCH that repeats the stored value writes nothing. A real change is written
    with a targeted ``set()``, for the reason ``update_site_metadata`` gives.

    The preference is stored and takes effect on the site's next publish. There is
    no redeploy of the current build yet, because nothing stores the live build's
    inputs.
    """
    body = SiteBrandingUpdate.model_validate(body)
    site = await _load(workspace_id, site_id)

    if body.badge_hidden:
        await _assert_entitled_to_badge_removal(site)

    if bool(getattr(site, "badge_hidden", True)) == body.badge_hidden:
        return _to_response(site)

    # No redeploy here, and not by omission. Restamping a live site means redeploying
    # the CURRENT build, and nothing can reach it without rebuilding:
    #   * ``publish_pocket`` rebuilds from the pocket's DRAFT and promotes it, so it
    #     would ship the owner's unreviewed edits;
    #   * ``activate_site`` replays ``pending_deploy_inputs``, which a successful
    #     deploy clears;
    #   * ``build_home()/<pocket_id>`` is shared with draft previews, is per-replica,
    #     and is empty for sites built on the SL-3 sandbox lane.
    # Making this immediate needs a stored snapshot of the live build's inputs.
    await site.set({"badge_hidden": body.badge_hidden})
    site = await _load(workspace_id, site_id)
    # no-event: the preference only changes what the NEXT stamp does. No search
    # index, soul memory or ripple view reads it, and the site response carries it.
    return _to_response(site)


async def update_site_ai_visibility(
    *, workspace_id: str, site_id: str, body: SiteAiVisibilityUpdate
) -> SiteResponse:
    """Set whether AI-training crawlers may use this site (AV-1).

    Stored now, applied on the next publish (the robots.txt is part of the built
    artifact, for the same no-redeploy reason ``update_site_branding`` gives). A
    repeat of the stored value writes nothing; a change is a targeted ``set()``.
    """
    body = SiteAiVisibilityUpdate.model_validate(body)
    site = await _load(workspace_id, site_id)
    if bool(getattr(site, "ai_training_allowed", False)) != body.ai_training_allowed:
        await site.set({"ai_training_allowed": body.ai_training_allowed})
        site = await _load(workspace_id, site_id)
    # no-event: only the NEXT publish's robots.txt reads it; no search index, soul
    # memory or ripple view does, and the site response carries it.
    return _to_response(site)


async def update_site_client(
    *, workspace_id: str, site_id: str, body: SiteClientUpdate
) -> SiteClientResponse:
    """Patch the owner's client record. THREE-WAY: a field absent from the body is
    left alone, while an explicitly-sent empty string clears it — which is how the
    form deletes a value without a separate endpoint. ``model_fields_set`` is what
    tells the two apart, so this must read the un-dumped model.

    Writes through a targeted ``set()`` rather than ``save()`` on purpose. This is a
    human-paced edit against a document a BUILD also writes to: an owner typing
    notes while a publish settles would, under ``save()``, push their whole stale
    snapshot back and silently roll ``build_status`` backwards. A field-scoped
    update cannot.
    """
    body = SiteClientUpdate.model_validate(body)
    site = await _load(workspace_id, site_id)

    updates: dict[str, Any] = {}
    if "name" in body.model_fields_set:
        updates["client_name"] = (body.name or "").strip()
    if "contact" in body.model_fields_set:
        updates["client_contact"] = (body.contact or "").strip()
    if "notes" in body.model_fields_set:
        updates["client_notes"] = body.notes or ""

    # An empty PATCH is a no-op read, not an error — a form that autosaves on blur
    # will send one, and failing it would surface as a spurious error toast.
    if updates:
        await site.set(updates)

    # no-event: the client record is the owner's own bookkeeping. Nothing
    # downstream (search index, soul memory, ripple invalidation, the deploy lane)
    # reads it, and it never reaches a generated page.
    return _client_response(site)


async def record_site_invoice(
    *,
    workspace_id: str,
    site_id: str,
    body: SiteInvoiceCreate,
    minor_units: bool = False,
    invoice_id: str | None = None,
) -> SiteClientResponse:
    """Append one manual receipt to the site's client record and return the whole
    updated record (so the caller re-renders from one authoritative response rather
    than splicing the new row in locally).

    Nothing here charges anyone — it is the owner writing down that their client
    paid. The list is capped at ``_INVOICE_KEEP`` newest-first entries so a site
    that is billed monthly for years cannot grow a document without bound; the cap
    drops the OLDEST, which is the only end that can be dropped without losing the
    balance the owner is actually looking at.

    ``minor_units`` is True when the client sent ``X-Paw-Money-Units: iso4217``.
    Otherwise the amount is a legacy client's major × 100 and is converted here
    (``convert_legacy_minor``: ÷100 for yen, ×10 for dinar, unchanged for
    two-decimal currencies). Either way the row is stamped ``amount_unit=
    "iso4217"``, so the invoice migration never converts it again.

    ``invoice_id`` (PH-11) is for a caller that derives the id from something
    already idempotent (a partner sale uses its debit key). The append is then a
    conditional ``$push`` that matches only while no receipt carries that id, so a
    retried or double-submitted write lands once.
    """
    body = SiteInvoiceCreate.model_validate(body)
    site = await _load(workspace_id, site_id)

    amount = (
        body.amount_cents if minor_units else convert_legacy_minor(body.amount_cents, body.currency)
    )
    if amount > _INVOICE_MAX_MINOR:
        raise ValidationError("sites.invoice_amount_too_large", "amount_cents is implausibly large")
    entry = _SiteInvoiceDoc(
        id=invoice_id or f"inv_{secrets.token_hex(8)}",
        issued_at=datetime.now(UTC),
        amount_cents=amount,
        currency=body.currency,
        paid=body.paid,
        note=body.note.strip(),
        amount_unit=MONEY_UNITS_ISO4217,
    )
    if invoice_id is not None:
        await _SiteDoc.find_one(
            {"_id": site.id, "workspace": workspace_id, "client_invoices.id": {"$ne": invoice_id}}
        ).update(
            {
                "$push": {
                    "client_invoices": {
                        "$each": [entry.model_dump()],
                        "$position": 0,
                        "$slice": _INVOICE_KEEP,
                    }
                }
            }
        )
        # no-event: as below.
        return _client_response(await _load(workspace_id, site_id))
    kept = [entry, *site.client_invoices][:_INVOICE_KEEP]
    # Beanie's ``set()`` merges the updated document back onto ``site``, so the
    # response below is built from the list INCLUDING this receipt. That is
    # load-bearing and not obvious at the call site: an explicit local mirror was
    # written here first, then mutation-tested away as dead.
    await site.set({"client_invoices": [inv.model_dump() for inv in kept]})

    # no-event: see update_site_client. Recording a receipt moves no money and
    # nothing downstream subscribes to it.
    return _client_response(site)


async def _close_site_plan_at_period_end(
    site: _SiteDoc,
    *,
    log_prefix: str = "sites.publish",
) -> bool:
    """End ``site``'s paid plan, honouring the period it has already paid for.

    Returns ``True`` when the close was SCHEDULED for the period end, ``False``
    when there was no period to honour and it had to happen on the spot.

    The end is SCHEDULED, NOT IMMEDIATE, while the site is still inside a month it
    has paid for. Closing on the spot is the mirror image of the whole change
    removed: the model is "the PERIOD is bought, and a tier change re-prices it
    rather than restarting it" — which is why a downgrade costs nothing and going
    back up inside the period is free — and ending the plan the moment someone
    clicks away contradicts that for the one move where it costs the customer
    money. Paying $19 on the 1st and cancelling on the 2nd would forfeit 28 days
    AND make re-buying cost a second full month, because ``period_paid_usd`` would
    already be back to zero.

    So everything the customer bought is left standing — tier, active status,
    renewal date, paid mark — and the renewal sweep closes it when the period it
    paid for actually runs out. Entitlements read ``subscription_status``, so the
    custom domain, analytics and badge removal survive to the same date rather
    than disappearing under a live site mid-month.

    It takes the DOCUMENT and nothing else that matters. Ending a plan is not the
    publish path's decision — publish is only the first verb that needed it — so
    nothing here may reach for a publish request, its tier lookup or its locals.
    ``log_prefix`` exists for that reason alone: a second verb logs under its own
    name without the line otherwise changing.
    """
    _period_end = getattr(site, "renewal_date", None)
    if _period_end is not None:
        site.plan_cancels_at_period_end = True
        await site.save()
        logger.info(
            "%s: site %s set to close at the end of the period it "
            "has paid for (%s) — tier %s and its capabilities stay until then",
            log_prefix,
            str(site.id),
            _period_end,
            site.plan_tier,
        )
        return True

    # No period end to run to. An active paid site with no renewal date is not a
    # shape this path writes; it is a legacy or half-healed row, and there is
    # nothing to honour, so close it now rather than leave a paid tier standing
    # with nothing scheduled to ever end it.
    site.subscription_status = "none"
    site.renewal_date = None
    site.period_paid_usd = 0
    site.plan_cancels_at_period_end = False
    await site.save()
    logger.info(
        "%s: site %s moved to the free floor — subscription "
        "closed immediately (no renewal date to run to)",
        log_prefix,
        str(site.id),
    )
    return False


async def publish_pocket(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    name: str = "",
    site_plan_key: str | None = None,
    builder_origin: str | None = None,
    prewarm_origin: str | None = None,
    # May THIS caller commit the workspace to a recurring charge? Defaults to
    # False so every path fails closed: the in-process MCP publish tool passes no
    # tier today, and a future caller that starts passing one cannot buy by
    # accident. Only the REST router sets it, and only after checking
    # ``sites.buy_plan`` against the caller's role.
    purchase_authorized: bool = False,
    preview: bool = False,
    # Owner confirmed a project migration that deletes data (``project_d1``).
    confirm_destructive_migrations: bool | list[str] = False,
    confirm_do_data_loss: list[str] | None = None,
    # Owner chose to go live despite placeholders / made-up contacts / broken forms
    # (``publish_gate``); audited.
    confirm_placeholders: bool = False,
    # A republish the platform makes (plan sale, payment restamp, AI-visibility fix, an
    # approved plan request): exempt from the gate only for content that last passed it.
    machine_republish: bool = False,
    # Runs on the pocket read below, before anything is built or deployed, and
    # refuses by raising (the public MCP abuse screen, ``public_mcp.publish_safety``).
    screen: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    _generator: GeneratorClient | None = None,
    _cloudflare: Any | None = None,
    _bundle_reader: Callable[[str], bytes] = _default_bundle_reader,
    _local_deploy: Callable[[str, str], str] | None = None,
) -> _SiteDoc:
    """Publish a pocket as a site by id — the shared path for the REST router
    and the in-process MCP tool.

    PUBLISH GATE: a LIVE publish first runs ``publish_gate.gate_publish`` over what goes
    live (the stored build of the current content, or the build made here when there
    is none) and raises ``PublishBlocked`` (409 ``sites.publish_blocked``, owner-worded
    findings in ``details``) while it still shows placeholder copy, a made-up phone
    number, or a form that saves nothing or failed its test submit.
    ``confirm_placeholders=True`` (the owner) publishes anyway and is audited;
    ``machine_republish=True`` is exempt only for content that last passed. Previews
    skip it.

    BC-9 (per-site annual plan — the Webflow model): a published site carries its
    OWN recurring annual plan on a tier. ``site_plan_key`` selects the tier from
    the site-plan catalog (``billing.site_plans``); it defaults to the base tier.
    After a LIVE publish (not a preview) inserts the Site doc, this:
      * GATES on the workspace's Sites entitlement (already enforced first via
        ``publish`` → ``require_sites_plan`` — a workspace lacking it never reaches
        the Site insert);
      * stamps ``Site.plan_tier`` + ``Site.subscription_id`` for the tier;
      * (REMOVED 2026-09-05) initiated a PER-SITE annual Dodo subscription
        with ``metadata={workspace_id, site_id, plan_key}`` — the ``site_id`` is how
        the renewal webhook tells a per-site sub from a workspace-plan sub. When
        Dodo is not configured (no recurring product for the site tier), this
        DEGRADES gracefully: it records the intended tier without a live charge
        (``subscription_id`` stays None), never crashing the publish;
      * emits ``SitePublished`` ({workspace_id, site_id, pocket_id, owner,
        plan_tier}).
    A preview publish skips all of this (it never persists a Site doc).

    ``preview`` (Branch primitive — EDIT/arm path) is forwarded straight to
    ``publish``: ``True`` builds + smoke-gates + locally serves a DRAFT preview
    WITHOUT promoting the draft to published or claiming the live deploy (it
    returns a transient preview Site doc); ``False`` (the default) is a real live
    publish + promote.

    Reads the pocket's rippleSpec + theme via the pockets service (the source of
    truth, which returns the resolved wire dict and raises NotFound / Forbidden
    itself — it never returns None), then delegates to ``publish``. Both the
    ``POST /sites/publish`` endpoint and the ``sites_manager__publish`` MCP tool
    call this so the two surfaces share one code path: a single place reads the
    pocket, derives the theme, and names the site. ``name`` falls back to the
    pocket's own name when the caller does not override it — resolved HERE from the
    wire dict this function already holds, so ``publish`` does not re-fetch the
    pocket on this path. (``publish`` carries the same fallback as a safety net for
    direct callers who pass a blank name.)

    ``builder_origin`` (SE-2b) is forwarded straight through so a publish via this
    shared path can request an editable site (the edit-bridge gates on it). It
    defaults to ``None`` (a normal, non-editable publish).

    ``prewarm_origin`` is the origin the background native-artifact pre-warm should
    build with — SEPARATE from ``builder_origin`` so it steers ONLY the pre-warmed
    armed artifact, never the PUBLIC deploy (a live ``/sites/publish`` stays plain).
    The REST ``/sites/publish`` router passes the request ``Origin`` header here so
    the pre-warm produces the SAME content hash a browser's ``GET /native-artifact``
    view (which resolves origin from its own request Origin header) will ask for;
    otherwise the pre-warm would fall back to ``PAW_SITES_BUILDER_ORIGIN`` while the
    view uses the dashboard origin, so their hashes never match and every view is a
    cold miss. It defaults to ``None`` (chat-agent / MCP callers have no request
    origin, so the pre-warm keeps the env fallback — set PAW_SITES_BUILDER_ORIGIN to
    the dashboard origin in deployments so that fallback matches too).

    The generator / Cloudflare / bundle-reader / local-deploy seams are forwarded
    straight through to ``publish`` so the shared path is unit-testable without
    Bun / workerd / Cloudflare (the same injection contract ``publish`` exposes).
    """
    # Plan gate FIRST — before reading the pocket — so a team-plan caller gets
    # plan.feature_denied regardless of whether the pocket exists, rather than a
    # misleading pocket.not_found. ``publish`` re-checks for direct callers; the
    # repeat read is a single cheap workspace lookup.
    await require_sites_plan(workspace_id)

    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket = await pockets_service.get(pocket_id, user_id)
    if screen is not None:
        await screen(pocket)
    gate_built_output = False
    if not preview:
        from pocketpaw_ee.sites import publish_gate

        gate_built_output = await publish_gate.gate_publish(
            pocket,
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            confirmed=confirm_placeholders,
            machine_republish=machine_republish,
        )
    ripple_spec = pocket.get("rippleSpec") or {}
    theme = (ripple_spec.get("theme") if isinstance(ripple_spec, dict) else {}) or {}
    # Paw Sites "Svelte track" — the pocket carries which generation engine it
    # was authored on and, for svelte sites, the hand-written source map. The
    # wire dict from the pockets service exposes both (``engine`` defaults to
    # "ripple", ``source`` to None). Forwarded so ``publish`` → ``build`` forks
    # STAGE 2 on the engine (design spec §4.2): svelte materializes ``source``
    # instead of compiling ``rippleSpec``.
    engine = pocket.get("engine") or "ripple"
    source = pocket.get("source") if isinstance(pocket.get("source"), dict) else None
    # DS-2: the pocket's create-pocket layout pattern. ``pattern == "dynamic"``
    # (stamped by the create-dynamic-site tool) tells ``publish`` the site is
    # backed by a per-tenant D1, so its deployed Worker gets a D1 binding.
    pattern = pocket.get("pattern")
    # MT-1: the pocket's authored declaration that its own client JS is
    # load-bearing. Rides ``siteConfig.keepsClientBundle`` to the generator, which
    # then emits ``csr = true`` instead of the static default. camelCase because
    # that is the pocket WIRE dict (``keeps_client_bundle`` is the Beanie/domain
    # name).
    #
    # THIS IS THE ONE PLACE the tri-state collapses to a bool
    # (feat/sites-js-by-default). ``None`` — the author declared nothing, which
    # includes every legacy pocket — resolves to the
    # ``sites_keep_client_bundle_default`` setting, ``True`` by default: sites
    # ship their own JavaScript unless told otherwise. An EXPLICIT ``True`` or
    # ``False`` is an authorial decision and beats the setting in both
    # directions, so a site that declares ``False`` still gets no bundle no
    # matter how the default is set. Everything downstream — ``publish``,
    # ``generator_client.build``, the deferred-activation snapshot — keeps
    # receiving a plain resolved ``bool``, so no other signature changes.
    # Local import, matching this module's existing ``get_settings`` use in
    # the top of the file deliberately imports no
    # ``pocketpaw.config``.
    from pocketpaw.config import get_settings

    _declared = pocket.get("keepsClientBundle")
    keeps_client_bundle = (
        get_settings().sites_keep_client_bundle_default if _declared is None else bool(_declared)
    )

    # charge-first: a PREVIEW publish never persists a Site doc and never bills, so
    # it stays the unchanged Branch-primitive preview path — build + smoke-gate +
    # locally serve a transient draft, no tier/sub/event.
    if preview:
        return await publish(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            ripple_spec=ripple_spec,
            theme=theme,
            engine=engine,
            source=source,
            pattern=pattern,
            name=name or pocket.get("name", ""),
            builder_origin=builder_origin,
            keeps_client_bundle=keeps_client_bundle,
            preview=True,
            _generator=_generator,
            _cloudflare=_cloudflare,
            _bundle_reader=_bundle_reader,
            _local_deploy=_local_deploy,
        )

    # charge-first: resolve the per-site tier BEFORE deploy, then branch.
    #   * a PAID tier (positive annual price AND a configured Dodo product) DEFERS
    #     the live deploy — create the Site as PENDING, open the annual checkout,
    #     return the checkout_url, and let the ``subscription.active`` webhook deploy
    #     it live once payment is confirmed (``_publish_pending_site``).
    #   * a FREE/base tier — OR a "paid" tier whose Dodo product is NOT configured
    #     (a paid tier can't open a checkout, so don't strand the user) — publishes
    #     LIVE immediately, exactly as before, then stamps the (free/degraded) tier.
    from pocketpaw_ee.cloud.billing import site_plans

    # ``site_scoped_tier`` so an ORG flat (studio/agency) resolves here exactly as
    # an unknown key does — to the free floor. Left as a plain catalog lookup it
    # would come back priced, take the charge-first branch, and log a misleading
    # "paid tier has no configured Dodo product" on the way to being refused
    # downstream by ``_apply_site_plan`` anyway. Refusing it once, here, keeps the
    # dispatcher's two branches meaning what they say.
    # TWO VARIABLES, because "asked for the free floor" and "asked for nothing"
    # are different requests and the branches below act differently on them.
    # ``requested_tier`` is None for BOTH a missing key and an org-scoped one
    # (``studio`` / ``agency`` are not legal per-site tiers), so neither can be
    # mistaken for a deliberate downgrade to free.
    requested_tier = site_plans.site_scoped_tier(site_plan_key)
    tier = requested_tier or site_plans.get_site_plan(site_plans.BASE_SITE_PLAN_KEY)
    # ONE QUESTION, where there used to be three. A tier is either priced or it is
    # not; there is no longer a second question about whether some gateway happens
    # to be configured to charge for it, because the workspace credit balance is
    # the only instrument and every deployment has one.
    is_paid = tier is not None and tier.monthly_price_usd > 0

    # Is this site ALREADY paying? A republish of a live paid site is a content
    # edit, not a purchase, and the charge-first branch below used to treat the two
    # identically: it re-ran ``create_subscription`` on every republish, opening a
    # SECOND subscription that billed alongside the first (which was never
    # cancelled, and whose id had just been overwritten with the new checkout
    # session id, so nothing could ever cancel it). It also reset the status to
    # "pending" — read as unpaid by every entitlement — and withheld the new content
    # until a second payment that no honest customer would make.
    #
    # Gate on "active" specifically, not on "has a subscription_id": a site that is
    # still PENDING has never been paid for, so a republish there SHOULD open a
    # fresh checkout (the abandoned session simply expires unused).
    existing_doc = await _SiteDoc.find_one(
        # Resolved, not derived (wave 3). On a TRANSFERRED site the derivation no
        # longer names the row, so this read would come back None and every later
        # republish of a site already on a paid tier would read as "never paid" and
        # open another purchase against the workspace balance.
        {"_id": await _resolve_live_site_oid(workspace_id, pocket_id), "workspace": workspace_id}
    )
    # WHO IS ALLOWED TO SPEND. Publishing is a MEMBER action and stays one; buying
    # a paid tier is not. Since site plans became add-on lines on the workspace's
    # own subscription, a paid publish charges the company card inside this
    # request — so without this a MEMBER could commit the workspace to a recurring
    # charge they are too junior to even SEE on the billing page
    # (``billing.view`` is ADMIN).
    #
    # Only an actual PURCHASE is refused: an explicit paid tier that differs from
    # what the site already holds. A republish of a site already on a paid tier is
    # a content edit and must keep working for the member who builds it —
    # refusing that would make every employee's ordinary edit need an admin.
    #
    # PLACED BEFORE ANYTHING THAT CHARGES OR MUTATES, and that position is the
    # whole gate. Sitting one branch lower it ran AFTER the tier-change path had
    # already re-synced the cart and rewritten ``plan_tier`` — so the upgrade was
    # billed, and the check then compared the new tier against itself, saw a
    # no-op republish, and allowed what it had just paid for. Caught by
    # test_an_unauthorized_upgrade_is_refused.
    # TWO RAILS PAY, AND ONLY ONE OF THEM LEAVES A ``subscription_id``.
    #
    # "has an active per-site subscription id" was the whole test until add-ons
    # existed, and it silently stopped covering half the paying sites: an add-on
    # site deliberately holds NO per-site id (that absence is the cart builder's
    # discriminator). Left as it was, every republish of an add-on site read as
    # "not yet paying", took the purchase branch, and re-ran the charge. The
    # declarative cart means that re-charge happened to be idempotent — the cart
    # recomputes to the same quantity — but relying on that is relying on an
    # accident, and it still churns proration at the gateway on every content
    # edit. A paid tier with an active status IS the add-on rail's proof of
    # payment.
    _existing_tier = (
        site_plans.site_scoped_tier(getattr(existing_doc, "plan_tier", None))
        if existing_doc is not None
        else None
    )
    # ONE RAIL PAYS, so this is one predicate. It used to be three, because a site
    # could be paying through a per-site Dodo subscription, through an add-on line
    # on the workspace subscription, or through the wallet — and telling those
    # apart decided which instrument a tier change moved.
    #
    # "Active, on a priced tier" IS the proof of payment now. It deliberately does
    # NOT consult ``billing_rail``: a site left on a legacy rail by the Dodo
    # removal is still a site the customer is paying for, and reading it as unpaid
    # would charge them for a republish of something they already own.
    already_paying = (
        existing_doc is not None
        and existing_doc.subscription_status == "active"
        and _existing_tier is not None
        and _existing_tier.monthly_price_usd > 0
    )

    _held_tier_key = (
        site_plans.canonical_site_tier_key(getattr(existing_doc, "plan_tier", None))
        if existing_doc is not None
        else None
    )

    # DOES THE WORKSPACE PLAN CARRY THIS SITE? Go carries 1, Pro 3, Pro Max 10, at
    # ``staff`` quality and for no money. Resolved BEFORE the authorization gate
    # because a carried site is not a purchase, and a gate that fired first would
    # send a member to find an admin to approve spending nothing.
    #
    # Asked only when the answer can change something — a paid tier is being
    # requested, or the site is already riding the plan — so an ordinary free
    # publish still costs no extra reads.
    _on_plan_rail = (
        existing_doc is not None and getattr(existing_doc, "billing_rail", "") == _PLAN_RAIL
    )
    # PARTNER-ONLY RUNGS (PH-2) are sold by an ACTIVE partner workspace and by
    # nobody else. Refused before anything charges or mutates; a same-tier
    # republish of a site already holding one is a content edit and stays open.
    if (
        requested_tier is not None
        and requested_tier.partner_only
        # A LAPSED or pending site re-buying the tier it still names is a purchase
        # too, not a content edit.
        and (requested_tier.key != _held_tier_key or not already_paying)
    ):
        from pocketpaw_ee.cloud.partners import service as _partners_service

        _profile = await _partners_service.partner_profile_for_workspace(workspace_id)
        if getattr(_profile, "status", None) != "active":
            raise Forbidden(
                "sites.partner_plan_only",
                "This plan is sold only by Paw Partners. Pick another plan for this site.",
            )

    _plan_carries = False
    # A partner-only rung is never plan-carried: it is a sale to the partner's
    # client, paid from the wallet, not one of the partner's own plan slots.
    if (is_paid or _on_plan_rail) and not getattr(tier, "partner_only", False):
        _plan_carries = await _plan_can_carry(
            workspace_id, site_id=str(existing_doc.id) if existing_doc is not None else None
        )
    # ``is_paid or already_paying``, and the second half is not redundant. The gate
    # used to ask only "is the tier being requested a priced one?", which was the
    # whole question while dropping to the free floor left the subscription open
    # and changed nothing anyone was billed for. It closes the subscription now —
    # so without ``already_paying`` here, a member too junior to see the billing
    # page could END a plan the workspace pays for, taking the custom domain, the
    # concierge and badge removal off a live site, and nothing would restore any
    # of it. Spending the company's money and cancelling what the company already
    # bought are the same decision seen from two sides.
    #
    # Still narrow: it needs an EXPLICIT key naming a different tier. A republish
    # that omits the key, or names the tier the site already holds, is a content
    # edit and stays a member action, which is what the people who build these
    # sites do all day.
    #
    # Keyed on ``requested_tier`` and not on the raw key, so an ORG flat cannot
    # trip it. ``studio`` and ``agency`` are not per-site tiers at all: the
    # request is rejected downstream and the site keeps the tier it holds, so
    # answering it with "ask an admin" would name a permission that would not
    # help and imply the upgrade is one an admin could make.
    # ...and it exempts a move the PLAN carries, in both directions. The line this
    # gate draws is money, not capability: ``sites.buy_plan`` is named for buying,
    # its refusal code is ``plan_purchase_forbidden``, and the hole it was written
    # to close was a member committing the company to a recurring charge. Taking a
    # slot the workspace subscription already paid for commits it to nothing, and
    # giving one back is free AND reversible — a member can re-apply the tier and
    # the slot comes back, which is exactly what a credits cancellation cannot do
    # without spending a fresh month. Irreversible-or-costly needs an admin; free
    # and reversible does not.
    if (
        requested_tier is not None
        and (is_paid or already_paying)
        # ``or not already_paying``: re-buying the tier a LAPSED site still names
        # charges the wallet exactly like a new purchase, so it needs an admin too.
        and (requested_tier.key != _held_tier_key or not already_paying)
        and not purchase_authorized
        and not (_plan_carries or _on_plan_rail)
    ):
        raise Forbidden(
            "sites.plan_purchase_forbidden",
            "Changing a site's paid plan needs a workspace admin. Publish on the "
            "plan it already has, or ask an admin to change it.",
        )

    # Is the caller asking to MOVE this paying site to a different tier? Compared
    # on canonical keys so a stored legacy alias does not read as a change to the
    # tier it is an alias of, and gated on ``requested_tier`` so a republish that
    # simply omits the key is never mistaken for one.
    tier_change_requested = (
        already_paying and requested_tier is not None and _held_tier_key != requested_tier.key
    )

    # A PAYING SITE STILL ON A LEGACY DODO RAIL CANNOT CHANGE TIER HERE.
    #
    # This is the one case the credits cutover cannot serve, and it is refused
    # rather than approximated. A site sold before the cutover is a line on the
    # workspace's Dodo subscription (or, older still, a per-site subscription).
    # Dodo goes on billing that line every month, and the code that could adjust
    # or cancel it — ``sync_site_addons`` — was deleted with the rest of the
    # gateway. So every way of serving a tier change here takes money twice:
    # charging the wallet bills the customer on both rails at once, and NOT
    # charging hands them a paid upgrade Dodo is still invoicing at the old price.
    #
    # ``already_paying`` deliberately ignores ``billing_rail`` one block up, which
    # is right for its own question — a legacy site IS paid for, and reading it as
    # unpaid would charge for a republish of something the customer already owns.
    # This narrower guard is the other half of that: paid, yes; re-priceable here,
    # no. A same-tier republish is untouched and stays free, which is what the
    # people affected actually do every day.
    #
    # The remedy is an operator moving the row to the wallet once the Dodo line is
    # cancelled — one field, and the runbook has it. Refusing a downgrade to free
    # on the same rail is deliberate too: it looks hostile, but silently clearing
    # the subscription would strip the entitlements while Dodo kept charging, and
    # nothing left in the product would ever surface that again.
    # PH-13: a year the partner's CLIENT paid through a pay link has no wallet
    # period to re-price and no gateway subscription to adjust, so it cannot
    # change plan here either — but it is not a legacy rail, and saying "old
    # payment provider" sends the partner to support for nothing.
    if tier_change_requested and existing_doc.billing_rail == _CLIENT_RAIL:
        raise ConflictError(
            "sites.client_paid_plan",
            "Your client paid for this site's year through a pay link, so its plan "
            "can't be changed here. Send your client a new pay link when the year "
            "is up. Nothing has been charged.",
        )
    if tier_change_requested and existing_doc.billing_rail not in (_CREDITS_RAIL, _PLAN_RAIL):
        raise ConflictError(
            "sites.legacy_billing_rail",
            "This site is still billed through the old payment provider, so its "
            "plan can't be changed here yet. Contact support and we'll move it "
            "over to workspace credits. Nothing has been charged.",
        )

    # A PLAN-CARRIED SITE HAS NO PRICE, so none of the credits arithmetic below
    # applies to it and running that arithmetic would invent one. ``period_paid_usd``
    # is 0 on this rail, so a move to ``site`` would compute a $7 difference and
    # DEBIT THE WALLET to make a free site cheaper — a charge for a downgrade, on a
    # site nobody is paying for.
    #
    # Two moves are possible and both are free:
    #
    #   * to a paid rung — a no-op. The plan already carries this site at ``staff``,
    #     which is the top of the per-site ladder, so there is nothing above to move
    #     to and nothing to charge for moving below. The request is honoured by
    #     leaving the site exactly as it is rather than by refusing it, because the
    #     buyer asked for a capability they already have.
    #   * to the free floor — the slot is RELEASED, immediately. Unlike a credits
    #     cancellation there is no paid period to run to the end of: nothing was
    #     bought, so there is nothing to honour and nothing to forfeit. The slot
    #     goes back to the workspace the moment it is given up, which is what makes
    #     this reversible enough to be a member action.
    if _on_plan_rail and tier_change_requested:
        if is_paid:
            logger.info(
                "sites.publish: site %s is carried by the workspace plan — the "
                "request for %s changes nothing and costs nothing (it already holds "
                "%s)",
                str(existing_doc.id),
                tier.key,
                existing_doc.plan_tier,
            )
        else:
            existing_doc.billing_rail = ""
            existing_doc.subscription_status = "none"
            existing_doc.renewal_date = None
            existing_doc.period_paid_usd = 0
            existing_doc.plan_cancels_at_period_end = False
            await existing_doc.save()
            logger.info(
                "sites.publish: site %s released its workspace-plan slot and "
                "dropped to the free floor",
                str(existing_doc.id),
            )
    elif tier_change_requested and is_paid:
        # A TIER CHANGE on a credits site, priced as the DIFFERENCE against what
        # this period has already been paid for — never as a fresh month.
        #
        # Charging the new tier's full month, which is what this did, was wrong
        # three separate ways at once. A DOWNGRADE took more money than the plan
        # being left. Flipping between two tiers in an afternoon charged a month
        # per flip, so a wallet could be drained by a customer doing nothing but
        # changing their mind. And an upgrade charged a second full month for a
        # period the customer had already bought, then reset ``renewal_date`` and
        # handed back a free month to hide it.
        #
        # ``period_paid_usd`` is a HIGH-WATER MARK, so one subtraction answers all
        # three: an upgrade pays only the gap, a downgrade pays nothing, and
        # returning to a tier already bought this period pays nothing. It is not
        # time-prorated — an upgrade on day 29 costs the same gap as one on day 2
        # — because the wallet has no proration machinery and inventing one here
        # would be a second pricing model maintained in the wrong module. That
        # rounds in the customer's favour on a downgrade and against them on a
        # late upgrade, by at most the gap, and it is written down rather than
        # left to be discovered.
        #
        # ``renewal_date`` IS NOT TOUCHED. The period was bought; a tier change
        # re-prices it, it does not restart it.
        #
        # CHARGE BEFORE STAMP. A wallet debit takes the amount as an argument and
        # reads no documents, so stamping first would only widen the window in
        # which a refused charge leaves the site claiming a tier it never paid for.
        from pocketpaw_ee.cloud.billing import service as _billing_service

        already_paid_usd = int(getattr(existing_doc, "period_paid_usd", 0) or 0)
        # One period of the new tier for THIS workspace — ``monthly_price_usd`` for
        # a monthly rung, the partner's country price for a partner-only one.
        price_usd = await _billing_service.site_plan_price_usd(tier, workspace_id)
        _now = datetime.now(UTC)
        # THE RULE lives in ``billing.service.site_plan_change_terms`` (pure, unit
        # tested): same period pays the gap and keeps the date; a different period
        # is a fresh purchase with a new period; a running longer period cannot
        # move to a shorter one. A tier-change debit has its own key namespace, so
        # a change on a renewal's due date never replays that renewal's debit.
        delta_usd, _new_renewal = _billing_service.site_plan_change_terms(
            held_tier=_existing_tier,
            new_tier=tier,
            new_price_usd=price_usd,
            already_paid_usd=already_paid_usd,
            paid_through=existing_doc.renewal_date,
            now=_now,
            already_bought_today=await _billing_service.site_plan_charged(
                workspace_id=workspace_id,
                site_id=str(existing_doc.id),
                tier_key=tier.key,
                period_start=_now,
                change=True,
            ),
        )
        if delta_usd > 0:
            await _billing_service.charge_site_plan_credits(
                workspace_id=workspace_id,
                site_id=str(existing_doc.id),
                tier_key=tier.key,
                amount_usd=delta_usd,
                period_start=_now,
                member_id=user_id,
                change=True,
            )
            existing_doc.period_paid_usd = price_usd
            # The period restarts ONLY together with a charge.
            if _new_renewal is not None:
                existing_doc.renewal_date = _new_renewal
        _previous_tier = existing_doc.plan_tier
        existing_doc.plan_tier = tier.key
        # Moving to a different paid tier is a decision to keep paying, so it
        # cancels a pending close. Left set, the sweep would drop the site to the
        # floor at the renewal the admin just paid to change.
        existing_doc.plan_cancels_at_period_end = False
        await existing_doc.save()
        logger.info(
            "sites.publish: site %s moved %s -> %s, $%s charged to the credit "
            "wallet (period already covered $%s)",
            str(existing_doc.id),
            _previous_tier,
            tier.key,
            max(delta_usd, 0),
            already_paid_usd,
        )

    if tier_change_requested and not is_paid and not _on_plan_rail:
        # AN EXPLICIT DOWNGRADE TO THE FREE FLOOR ends the plan, and the document
        # has to say so — the original bug here was that it did not. The site kept
        # ``subscription_status="active"`` and a live ``renewal_date`` while
        # sitting on a $0 tier: a free site the product described as an active paid
        # subscription, which the renewal sweep then woke on and healed every tick.
        #
        # Reached only through ``tier_change_requested``, which needs an explicit
        # site-scoped key. A republish that merely OMITS ``site_plan_key`` must
        # never land here — that request means "leave the plan alone", and
        # treating it as a downgrade is how a paying customer silently loses every
        # capability they are still being billed for.
        #
        # The end is SCHEDULED rather than immediate while the site is inside a
        # month it has paid for. ``_close_site_plan_at_period_end`` owns that
        # decision and the reasoning behind it.
        await _close_site_plan_at_period_end(existing_doc)

    # RESUMING a plan that is scheduled to close. The gesture is "apply the plan
    # this site already has" — which is what the Billing tab's plan selector shows
    # while a close is pending — so it arrives as a same-tier republish, the one
    # shape ``tier_change_requested`` is written to ignore.
    #
    # It needs the EXPLICIT key and it needs authorization. A republish carrying no
    # key means "leave the plan alone" and must not resurrect a cancellation the
    # workspace decided on; and resuming re-arms a recurring charge, which is a
    # spend commitment and therefore an admin's to make. An unauthorized member
    # republishing the same tier is NOT refused — that is their daily content edit
    # and it stays free — the close simply remains scheduled.
    #
    # Nothing is charged: the period was already bought, ``period_paid_usd`` still
    # records it, and the renewal that was about to close the plan now renews it.
    if (
        already_paying
        and requested_tier is not None
        and _held_tier_key == requested_tier.key
        and purchase_authorized
        and getattr(existing_doc, "plan_cancels_at_period_end", False)
    ):
        existing_doc.plan_cancels_at_period_end = False
        await existing_doc.save()
        logger.info(
            "sites.publish: site %s resumed on %s — the scheduled close is off and "
            "it renews on %s as normal",
            str(existing_doc.id),
            existing_doc.plan_tier,
            getattr(existing_doc, "renewal_date", None),
        )

    if is_paid and not already_paying:
        # PAID + not yet paying → the plan carries it, or the wallet buys it.
        #
        # THIS REPLACED TWO DODO RAILS, and the reason is worth keeping. The add-on
        # rail could only charge a workspace that already held a Dodo subscription;
        # every workspace without one — self-hosted, or simply not on a paid
        # workspace plan — got ``NoActiveSubscription``, a site left PENDING and
        # undeployed, and a Billing tab telling it to complete a checkout that was
        # never opened. The per-site rail did open one, and then waited forever for
        # a payment nobody could make. Neither had a route forward from inside the
        # product. The wallet has no such dependency and answers "did they pay"
        # inside the request, which is what lets the deploy happen in it.
        # THE PLAN CARRIES ITS SITES AT ``staff``, whichever rung was asked for.
        # A buyer on Paw Pro who picks the $7 rung is not asking to be given less
        # than their subscription includes — they are picking from a price list
        # that does not apply to them. Granting the lower rung would leave the
        # concierge off on a site the plan pays for, and the difference would be
        # invisible: both cost nothing.
        _carried_tier = tier
        if _plan_carries:
            _carried_tier = site_plans.site_scoped_tier(_PLAN_CARRIED_TIER_KEY) or tier
            if _carried_tier.key != tier.key:
                logger.info(
                    "sites.publish: workspace %s asked for %s and its plan carries "
                    "%s — granting the higher rung the subscription includes",
                    workspace_id,
                    tier.key,
                    _carried_tier.key,
                )
        return await _publish_credits_site(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            ripple_spec=ripple_spec,
            theme=theme,
            engine=engine,
            source=source,
            pattern=pattern,
            name=name or pocket.get("name", ""),
            builder_origin=builder_origin,
            keeps_client_bundle=keeps_client_bundle,
            tier=_carried_tier,
            covered_by_plan=_plan_carries,
            confirm_destructive_migrations=confirm_destructive_migrations,
            confirm_do_data_loss=confirm_do_data_loss,
            _generator=_generator,
            _cloudflare=_cloudflare,
            _bundle_reader=_bundle_reader,
            _local_deploy=_local_deploy,
        )

    # FREE/base → publish LIVE now. Every PAID tier was handled above by the
    # credits rail, so nothing priced reaches this point.
    doc = await publish(
        workspace_id=workspace_id,
        user_id=user_id,
        pocket_id=pocket_id,
        ripple_spec=ripple_spec,
        theme=theme,
        engine=engine,
        source=source,
        pattern=pattern,
        name=name or pocket.get("name", ""),
        builder_origin=builder_origin,
        keeps_client_bundle=keeps_client_bundle,
        preview=False,
        confirm_destructive_migrations=confirm_destructive_migrations,
        confirm_do_data_loss=confirm_do_data_loss,
        gate_built_output=gate_built_output,
        _generator=_generator,
        _cloudflare=_cloudflare,
        _bundle_reader=_bundle_reader,
        _local_deploy=_local_deploy,
    )

    # feat/sites-native-artifact-no-build: a LIVE svelte publish pre-warms the native
    # artifact cache in the BACKGROUND so the FIRST preview after publish is a
    # read-through HIT instead of an on-view build. The live publish itself deploys the
    # PLAIN (non-armed) public site (the /sites/publish endpoint threads no
    # builder_origin — see the armed-vs-plain finding in the PR); the pre-warm produces
    # the ARMED artifact the native editor needs, so the public deploy is unchanged.
    #
    # ORIGIN-STABILITY (fix/sites-prewarm-origin): the pre-warm must build with the SAME
    # origin the browser's native-artifact VIEW resolves — the request Origin header —
    # or the content hashes never match and the pre-warmed artifact is dead weight. So
    # steer the pre-warm by ``prewarm_origin`` (the request Origin the /sites/publish
    # router threads), falling back to ``builder_origin`` (an armed publish) and then —
    # inside the pre-warm — the PAW_SITES_BUILDER_ORIGIN env. This does NOT touch the
    # public deploy above (still plain on the REST path); it only picks the arm origin.
    #
    # Only svelte sites have a native build; a dynamic site deferred to the provision
    # job returns deployed=False, so guard on doc.deployed too. Best-effort, off the
    # publish's path. Since SP-2 the pre-warm QUEUES the build rather than running it
    # here, so there is no generator to forward.
    if engine == "svelte" and getattr(doc, "deployed", False):
        _schedule_native_prewarm(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            builder_origin=prewarm_origin or builder_origin,
        )

    # Stamp the per-site annual plan, open the per-site Dodo sub (degrading
    # gracefully when Dodo is unconfigured), and emit SitePublished. No checkout_url
    # on this path — the site is already live.
    return await _apply_site_plan(
        doc=doc,
        workspace_id=workspace_id,
        user_id=user_id,
        pocket_id=pocket_id,
        site_plan_key=site_plan_key,
    )


async def sell_site_plan(
    *,
    workspace_id: str,
    user_id: str,
    site_id: str,
    tier_key: str,
    partner_client_id: str,
) -> tuple[_SiteDoc, str | None]:
    """A Paw Partner sells one of its sites a partner-only plan (PH-2).

    NOT a second purchase path: it runs ``publish_pocket`` for the site's pocket
    with the tier and ``purchase_authorized=True`` (the router has already checked
    ``sites.buy_plan``), so the wallet debit, the deploy, the badge/concierge
    stamping and the renewal date are exactly what a paid publish does. All this
    adds is the tenant check, two refusals, and the ``partner_client_id`` stamp.

    Re-selling the tier a site already holds and pays for is a no-op apart from
    the stamp — no second debit, no redeploy.

    Returns ``(doc, debit_key)``. ``debit_key`` is the idempotency key of the
    ``site_plan`` debit this call newly recorded, or None when no money moved: the
    no-op above, a return to a tier already paid for this period (zero delta), a
    resume of a site scheduled to close, a same-day replay. PH-11 books the
    partner's client receipt only against a non-None key.
    """
    doc = await _load(workspace_id, site_id)
    if getattr(doc, "foreign_origin", False):
        raise ConflictError(
            "partners.foreign_site", "A concierge-only site can't be sold a site plan."
        )
    if getattr(doc, "billing_rail", "") == _PLAN_RAIL:
        raise ConflictError(
            "partners.site_on_plan",
            "This site is carried by your workspace plan. Move it off the plan "
            "before selling it to a client.",
        )
    # A site scheduled to close goes through publish_pocket, whose same-tier
    # authorized republish is what resumes it.
    already_sold = (
        doc.subscription_status == "active"
        and doc.plan_tier == tier_key
        and not getattr(doc, "plan_cancels_at_period_end", False)
    )
    from pocketpaw_ee.cloud.billing import service as billing_service

    now = datetime.now(UTC)
    site_key = str(doc.id)

    async def _recorded() -> set[str]:
        """Today's purchase / change debit keys for this site + tier already in the ledger."""
        return {
            billing_service.site_plan_debit_key(site_key, tier_key, now, change=change)
            for change in (False, True)
            if await billing_service.site_plan_charged(
                workspace_id=workspace_id,
                site_id=site_key,
                tier_key=tier_key,
                period_start=now,
                change=change,
            )
        }

    # Stamped BEFORE the redeploy: the badge stamper reads ``partner_client_id``
    # mid-deploy, and partner rungs remove the badge (``badge_hidden`` defaults
    # True), so stamping after would ship the sale with NO mark at all until the
    # next publish. Written once: ``publish_pocket`` loads the doc after this, so
    # its saves and the doc it returns already carry it. A sale that does not
    # complete (refused, raised, or cancelled) restores the prior value.
    prior_client_id = getattr(doc, "partner_client_id", None)
    await doc.set({"partner_client_id": partner_client_id})
    if already_sold:
        return doc, None
    before = await _recorded()
    completed = False
    try:
        doc = await publish_pocket(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=doc.pocket_id,
            site_plan_key=tier_key,
            purchase_authorized=True,
            # A plan sale republishes the site's content; exempt only if it was vetted.
            machine_republish=True,
        )
        completed = True
    finally:
        if not completed:
            await doc.set({"partner_client_id": prior_client_id})
    # ponytail: the keys are dated by ``now`` taken before the publish; a sale that
    # straddles UTC midnight debits under the next day's key and books no receipt
    # (the partner adds it through POST /sites/{id}/invoices).
    return doc, min(await _recorded() - before, default=None)


async def list_partner_sites(
    workspace_id: str, *, due_within_days: int | None = None
) -> list[_SiteDoc]:
    """The workspace's partner-sold sites (``partner_client_id`` set).

    ``due_within_days`` keeps only sites whose ``renewal_date`` falls on or before
    now + that many days (a null date is never due); omitted, every sold site.
    """
    query: dict[str, Any] = {"workspace": workspace_id, "partner_client_id": {"$ne": None}}
    if due_within_days is not None:
        query["renewal_date"] = {
            "$ne": None,
            "$lte": datetime.now(UTC) + timedelta(days=due_within_days),
        }
    # ponytail: unpaginated; a partner with thousands of sold sites needs a cursor.
    return await _SiteDoc.find(query).sort("+renewal_date").to_list()


# ------------------------------------------- client-paid partner sites (PH-13)

# A client-paid site may take a NEW pay link this close to its renewal date: the
# renewal. Earlier than this, a second link would be a second payment for a year
# already bought.
_CLIENT_RENEWAL_WINDOW = timedelta(days=30)
# An open link for the same plan and price this recent is handed back instead of
# minting another, so a double click is one link the shop can pay once.
_CLIENT_LINK_REUSE = timedelta(days=7)
# A reservation (``reserve_client_pay_link``) not filled within this long is a
# crashed request, not an open link.
_RESERVATION_TTL = timedelta(minutes=5)
_RESERVING = "reserving:"


def _aware_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _paying_tier(doc: _SiteDoc) -> Any:
    """The priced tier an ACTIVE site is paying for, else None."""
    from pocketpaw_ee.cloud.billing import site_plans

    if doc.subscription_status != "active":
        return None
    tier = site_plans.site_scoped_tier(getattr(doc, "plan_tier", None))
    return tier if tier is not None and tier.monthly_price_usd > 0 else None


async def reserve_client_pay_link(
    *,
    workspace_id: str,
    site_id: str,
    sku: str,
    currency: str,
    amount_minor: int,
    client_id: str,
    now: datetime | None = None,
) -> tuple[_SiteDoc, Any, str | None]:
    """Check a site may take a client pay link for ``sku`` and reserve the slot.

    Returns ``(doc, reusable, token)``. ``reusable`` is an open link for the same
    plan and price (hand it back, mint nothing); otherwise ``token`` names a
    placeholder record pushed ATOMICALLY — the push is conditional on no open link
    existing — so a double submit mints one Dodo payment. Fill it with
    ``fill_client_pay_link`` once the checkout exists, or drop it with
    ``release_client_pay_link`` if the checkout failed.

    Raises NotFound for another workspace's site and ConflictError (409) when the
    site is not something a client can pay for right now — above all when it is
    ALREADY PAID, by the wallet or by a client. The one paid site that may take a
    link is a client-paid one inside its renewal window, for the same plan. An
    open link for a DIFFERENT plan is a 409 too (``partners.link_open``).
    """
    from pocketpaw_ee.cloud.models.site import PartnerClientPayment

    at = now or datetime.now(UTC)
    doc = await _load(workspace_id, site_id)
    if getattr(doc, "foreign_origin", False):
        raise ConflictError(
            "partners.foreign_site", "A concierge-only site can't be sold a site plan."
        )
    if getattr(doc, "billing_rail", "") == _PLAN_RAIL:
        raise ConflictError(
            "partners.site_on_plan",
            "This site is carried by your workspace plan. Move it off the plan "
            "before selling it to a client.",
        )
    if not getattr(doc, "deployed", False):
        raise ConflictError(
            "partners.site_not_live", "Publish this site before sending your client a pay link."
        )
    if _paying_tier(doc) is not None:
        renewal = _aware_utc(doc.renewal_date)
        renewing = (
            doc.billing_rail == _CLIENT_RAIL
            and doc.plan_tier == sku
            and renewal is not None
            and renewal - at <= _CLIENT_RENEWAL_WINDOW
        )
        if not renewing:
            raise ConflictError(
                "partners.site_already_paid",
                "This site's plan is already paid for. A client pay link opens 30 days "
                "before the year runs out, for the same plan.",
            )

    token = f"{_RESERVING}{secrets.token_hex(8)}"
    open_link = {
        "$elemMatch": {
            "status": "pending",
            "created_at": {"$gte": at - _CLIENT_LINK_REUSE},
            # A reservation whose checkout never got filled in (a crash between
            # Dodo and the fill) stops blocking after a few minutes.
            "$or": [
                {"checkout_url": {"$ne": ""}},
                {"created_at": {"$gte": at - _RESERVATION_TTL}},
            ],
        }
    }
    placeholder = PartnerClientPayment(
        payment_id=token,
        sku=sku,
        amount_minor=amount_minor,
        currency=currency,
        client_id=client_id,
        created_at=at,
    )
    res = await _SiteDoc.get_pymongo_collection().update_one(
        {"_id": doc.id, "workspace": workspace_id, "$nor": [{"partner_payments": open_link}]},
        {"$push": {"partner_payments": placeholder.model_dump()}},
    )
    if res.modified_count == 1:
        return doc, None, token

    doc = await _load(workspace_id, site_id)
    for p in reversed(doc.partner_payments):
        created = _aware_utc(p.created_at)
        if p.status != "pending" or at - created > _CLIENT_LINK_REUSE:
            continue
        if not p.checkout_url:
            if at - created > _RESERVATION_TTL:
                continue
            raise ConflictError(
                "partners.link_in_progress", "A pay link for this site is being created; retry."
            )
        if (p.sku, p.currency, p.amount_minor) == (sku, currency, amount_minor):
            return doc, p, None
        raise ConflictError(
            "partners.link_open",
            "This site already has an open pay link for another plan. Wait for it to "
            "be paid or to expire before sending a different one.",
        )
    raise ConflictError(
        "partners.link_in_progress", "A pay link for this site is being created; retry."
    )


async def fill_client_pay_link(
    *, site_id: str, token: str, payment_id: str, checkout_url: str
) -> bool:
    """Turn a reservation into the real pending record (Dodo's payment id + link).

    False when the reservation is older than ``_RESERVATION_TTL``: by then another
    request may have read it as crashed and minted its own link, so filling it
    would leave two payable links. The caller releases it and refuses.
    """
    res = await _SiteDoc.get_pymongo_collection().update_one(
        {
            "_id": ObjectId(site_id),
            "partner_payments": {
                "$elemMatch": {
                    "payment_id": token,
                    "created_at": {"$gte": datetime.now(UTC) - _RESERVATION_TTL},
                }
            },
        },
        {
            "$set": {
                "partner_payments.$.payment_id": payment_id,
                "partner_payments.$.checkout_url": checkout_url,
            }
        },
    )
    return res.modified_count == 1


async def release_client_pay_link(*, site_id: str, token: str) -> None:
    """Drop a reservation whose checkout could not be created."""
    await _SiteDoc.get_pymongo_collection().update_one(
        {"_id": ObjectId(site_id)}, {"$pull": {"partner_payments": {"payment_id": token}}}
    )


async def void_pending_partner_payment(*, site_id: str, payment_id: str) -> bool:
    """A refund landed before the payment was processed: mark the PENDING record
    reversed, so a late ``payment.succeeded`` activates nothing and pays nothing."""
    res = await _SiteDoc.get_pymongo_collection().update_one(
        {"_id": ObjectId(site_id), "partner_payments": _pending(payment_id)},
        {
            "$set": {
                "partner_payments.$.status": "reversed",
                "partner_payments.$.flag_reason": "refunded_before_processed",
            }
        },
    )
    return res.modified_count == 1


async def find_partner_payment(payment_id: str) -> tuple[_SiteDoc, Any] | None:
    """The site holding a client pay link for Dodo ``payment_id``, and that record.

    global-read: the payment webhook carries no trustworthy workspace; the key is a
    payment id Dodo minted for a link WE created, so it cannot be forged into a
    match. A buyer-written ``metadata`` never reaches this lookup.
    """
    if not payment_id:
        return None
    doc = await _SiteDoc.find_one({"partner_payments.payment_id": payment_id})
    if doc is None:
        return None
    rec = next((p for p in doc.partner_payments if p.payment_id == payment_id), None)
    return (doc, rec) if rec is not None else None


def _as_read(value: Any, default: Any) -> Any:
    """A compare-and-set term for a field read back at ``value``. At its model
    default the stored row may simply lack the key, so match either."""
    return {"$in": [default, None]} if value == default else value


def _pending(payment_id: str) -> dict:
    return {"$elemMatch": {"payment_id": payment_id, "status": "pending"}}


async def flag_partner_payment(*, site_id: str, payment_id: str, reason: str) -> bool:
    """Move a PENDING record to ``flagged`` (nothing activated, no commission)."""
    res = await _SiteDoc.get_pymongo_collection().update_one(
        {"_id": ObjectId(site_id), "partner_payments": _pending(payment_id)},
        {
            "$set": {
                "partner_payments.$.status": "flagged",
                "partner_payments.$.flag_reason": reason,
            }
        },
    )
    return res.modified_count == 1


async def activate_client_paid_site(
    *,
    site_id: str,
    payment_id: str,
    paid_at: datetime,
    commission_credits: int,
    rate_bps: int,
    flag_reason: str = "",
) -> str:
    """Claim a pending client payment and give the site its paid year — ONE write.

    Returns the outcome: ``"activated"``; ``"flagged"`` when the site is meanwhile
    paid on ANOTHER rail (the wallet bought it after the link went out — the
    shop's money is for a period already paid, so a human refunds it) or is
    already on a client-paid year of a DIFFERENT plan (``sku_mismatch``: a second
    link for another plan must not upgrade a year paid at the cheaper price); or the
    record's current status (``"paid"`` / ``"flagged"`` / ``"reversed"``) when it
    was not pending, and ``"missing"``.

    The record flip and the site fields land in the same ``update_one``, filtered
    on the record still being pending AND on the billing fields as read. Two
    payments for one site therefore cannot both start their year from the same
    renewal date: the loser re-reads and extends from the winner's date. A
    client-paid site still inside its year is EXTENDED from its renewal date.
    ``commission_credits`` / ``rate_bps`` are frozen onto the record here, so a
    redelivery grants the stored figure and never recomputes it. ``flag_reason``
    (e.g. ``partner_inactive``) is stamped on a record that still activates.

    The compare-and-set treats a field still at its model default as "default OR
    absent": rows written before ``billing_rail`` existed carry no such key, and
    an equality filter on ``""`` never matches a missing field.
    """
    from pocketpaw_ee.cloud.billing import site_plans

    oid = ObjectId(site_id)
    for _ in range(3):
        doc = await _SiteDoc.find_one({"_id": oid})
        rec = (
            next((p for p in doc.partner_payments if p.payment_id == payment_id), None)
            if doc is not None
            else None
        )
        if rec is None:
            return "missing"
        if rec.status != "pending":
            return rec.status
        tier = site_plans.site_scoped_tier(rec.sku)
        paying = _paying_tier(doc) is not None
        reason = ""
        if tier is None:
            reason = "unknown_sku"
        elif paying and doc.billing_rail != _CLIENT_RAIL:
            reason = "site_already_paid"
        elif paying and doc.plan_tier != tier.key:
            reason = "sku_mismatch"
        if reason:
            await flag_partner_payment(site_id=site_id, payment_id=payment_id, reason=reason)
            return "flagged"
        start = paid_at
        renewal = _aware_utc(doc.renewal_date)
        if paying and renewal is not None and renewal > paid_at:
            start = renewal
        res = await _SiteDoc.get_pymongo_collection().update_one(
            {
                "_id": oid,
                "partner_payments": _pending(payment_id),
                "subscription_status": _as_read(doc.subscription_status, "none"),
                "billing_rail": _as_read(doc.billing_rail, ""),
                "renewal_date": doc.renewal_date,
            },
            {
                "$set": {
                    "plan_tier": tier.key,
                    "billing_rail": _CLIENT_RAIL,
                    "subscription_status": "active",
                    "renewal_date": start + relativedelta(months=tier.period_months),
                    "period_paid_usd": 0,
                    "plan_cancels_at_period_end": False,
                    "partner_client_id": rec.client_id,
                    "partner_payments.$.status": "paid",
                    "partner_payments.$.paid_at": paid_at,
                    "partner_payments.$.commission_credits": int(commission_credits),
                    "partner_payments.$.rate_bps": int(rate_bps),
                    "partner_payments.$.flag_reason": flag_reason,
                }
            },
        )
        if res.modified_count == 1:
            return "activated"
    raise ConflictError(
        "partners.payment_contended",
        "The site changed while this payment was being applied; retry the delivery.",
    )


def _lapse_fields() -> dict:
    """The free-floor shape the renewal sweep's close leaves (site stays up)."""
    from pocketpaw_ee.cloud.billing import site_plans

    return {
        "plan_tier": site_plans.BASE_SITE_PLAN_KEY,
        "subscription_status": "none",
        "renewal_date": None,
        "period_paid_usd": 0,
        "plan_cancels_at_period_end": False,
    }


async def reverse_client_paid_site(*, site_id: str, payment_id: str, paid_since: datetime) -> str:
    """Claim a PAID client payment as reversed and lapse its site; return the status.

    Only a payment made at or after ``paid_since`` (the clawback window) is
    claimed. Returns ``"reversed"`` when the record is reversed (by this call or
    an earlier delivery — the caller re-drives its idempotent debit either way),
    ``"expired"`` for a paid record outside the window, else the record's status.
    The site lapses to the free floor only on the claim, and only while it is
    still on the client rail (a site the wallet has since bought keeps its plan).
    ponytail: lapses even when a LATER client payment extended the year; a refund
    of an earlier payment inside 60 days of a second one needs a human.
    """
    oid = ObjectId(site_id)
    col = _SiteDoc.get_pymongo_collection()
    res = await col.update_one(
        {
            "_id": oid,
            "partner_payments": {
                "$elemMatch": {
                    "payment_id": payment_id,
                    "status": "paid",
                    "paid_at": {"$gte": paid_since},
                }
            },
        },
        {"$set": {"partner_payments.$.status": "reversed"}},
    )
    if res.modified_count == 1:
        await col.update_one(
            {"_id": oid, "billing_rail": _CLIENT_RAIL, "subscription_status": "active"},
            {"$set": _lapse_fields()},
        )
        return "reversed"
    found = await find_partner_payment(payment_id)
    if found is None:
        return "missing"
    rec = found[1]
    return "expired" if rec.status == "paid" else rec.status


async def lapse_due_client_paid_sites(at: datetime) -> int:
    """Drop every client-paid site past its renewal date to the free floor.

    Called by the renewal sweep. Nothing is charged: the partner's wallet never
    paid for these, and the client renews by paying a new link.
    """
    from pocketpaw_ee.sites.notify import notify_site, site_label

    match = {
        "billing_rail": _CLIENT_RAIL,
        "subscription_status": "active",
        "renewal_date": {"$ne": None, "$lte": at},
    }
    # global-read: the renewal sweep runs across every workspace.
    due = await _SiteDoc.find(match).to_list()
    if not due:
        return 0
    res = await _SiteDoc.get_pymongo_collection().update_many(
        {**match, "_id": {"$in": [d.id for d in due]}}, {"$set": _lapse_fields()}
    )
    for doc in due:
        await notify_site(
            doc,
            kind="site_plan_lapsed",
            event_id=str(doc.renewal_date),
            title="Your site plan ended",
            body=f"{site_label(doc)}: the plan your client paid for ended, so it moved to "
            "the free plan. The site stays live.",
        )
    return int(res.modified_count)


async def redeploy_site(site_id: str) -> None:
    """Republish a live site as its owner, as a content edit (no tier, no charge),
    so the badge / co-brand stamps follow the tier a payment just set."""
    doc = await _SiteDoc.find_one({"_id": ObjectId(site_id)})
    if doc is None or not doc.pocket_id:
        return
    await publish_pocket(
        workspace_id=doc.workspace,
        user_id=doc.owner,
        pocket_id=doc.pocket_id,
        # A restamp after a payment; exempt only for content that was vetted.
        machine_republish=True,
    )


async def _apply_site_plan(
    *,
    doc: _SiteDoc,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    site_plan_key: str | None,
) -> _SiteDoc:
    """Stamp the per-site annual plan on a freshly published Site doc, open its
    per-site Dodo subscription, and emit ``SitePublished`` (BC-9).

    The site tier resolves from the site-plan catalog (``billing.site_plans``);
    an unknown / missing key falls back to the base tier so a publish never fails
    on a typo'd tier (the gate that matters — Sites entitlement — already ran in
    ``publish``). The subscription is opened through BC-7's provider
    (``create_subscription``) with ``metadata={workspace_id, site_id, plan_key}``;
    the ``site_id`` is what the renewal webhook routes on to tell a per-site sub
    from a workspace-plan sub. When the tier has no configured Dodo recurring
    product (v1 default), this DEGRADES gracefully — it records the tier without a
    live charge (``subscription_id`` stays None) and never crashes the publish.

    Lazy imports (billing catalog / provider / emit) keep the sites service free
    of an eager billing import at module load."""
    from pocketpaw_ee.cloud._core.realtime.emit import emit
    from pocketpaw_ee.cloud._core.realtime.events import SitePublished
    from pocketpaw_ee.cloud.billing import site_plans

    # Resolve the tier; fall back to the base tier for a None / unknown key so a
    # publish is never blocked by a bad tier string (the entitlement gate is the
    # one that matters and already ran).
    #
    # ...but NEVER let that fallback DOWNGRADE a site that already holds a tier.
    # ``site_plan_key`` is an optional client-supplied field, so an ordinary
    # republish that simply omits it used to rewrite a paying site's ``plan_tier``
    # to the base key and its ``subscription_status`` to "none". Nothing restores
    # either — only the ``subscription.active`` webhook writes "active", and no path
    # rewrites the tier — so the site silently lost every paid capability for good.
    # That was survivable while nothing read the fields; the custom-domain gate on
    # ``add_domain`` reads them, which turns it into a permanent 402 telling a
    # paying customer to upgrade a plan they already bought.
    #
    # An EXPLICIT key still wins in both directions: a real downgrade is a request
    # carrying the target tier, not the absence of one. Only the None/unknown case
    # is treated as "leave it as it is".
    tier = site_plans.get_site_plan(site_plan_key)
    # An ORG-SCOPED flat is not a tier a site can be put on. ``studio`` and
    # ``agency`` are one subscription covering many sites; writing either into
    # this site's ``plan_tier`` would hand this one site the allowance the org
    # buys once for twenty-five. There is no org checkout yet, so the only way a
    # request carries one is a client reading the full catalog and offering every
    # row — which the storefront must not do, and which this refuses regardless.
    # Dropped to None so it takes the same "keep what the site already has, else
    # the floor" path as an unknown key.
    if tier is not None and tier.is_org_scoped:
        logger.warning(
            "sites: publish for site %s asked for tier %s, which is an org-wide "
            "flat and cannot be a single site's plan — falling back to the site's "
            "own tier",
            str(doc.id),
            tier.key,
        )
        tier = None
    if tier is None:
        existing_tier = site_plans.site_scoped_tier(getattr(doc, "plan_tier", None))
        tier = existing_tier or site_plans.get_site_plan(site_plans.BASE_SITE_PLAN_KEY)
        if existing_tier is not None:
            logger.info(
                "sites: publish for site %s carried no site_plan_key — keeping its "
                "existing tier %s rather than resetting to the base",
                str(doc.id),
                existing_tier.key,
            )
    # A tier the ladder does not sell ONE SITE AT A TIME is not recorded. Only an
    # ORG flat can be that now — every per-site rung is buyable, because the
    # workspace credit balance can pay for any of them — and an org key is already
    # refused upstream by ``site_scoped_tier``. The check is kept as a belt: the
    # field is derived from the catalog, and a rung retired later must not be
    # stamped onto a site that cannot hold it.
    #
    # It used to mean "no Dodo product is configured for this tier", which was the
    # state that made the buyer pick a paid plan, pay nothing, receive nothing, and
    # see the plan card say the tier anyway. That state no longer exists.
    #
    # Falls back exactly like the unknown-key path above — to the site's existing
    # tier, and only then to the floor — so this never downgrades a site that is
    # already paying for something.
    if tier is not None and not tier.purchasable:
        unbuyable = tier.key
        existing_tier = site_plans.site_scoped_tier(getattr(doc, "plan_tier", None))
        tier = existing_tier or site_plans.get_site_plan(site_plans.BASE_SITE_PLAN_KEY)
        logger.warning(
            "sites: publish for site %s asked for tier %s, which the ladder does "
            "not sell per site — recording %s instead of a tier the site would not "
            "actually hold",
            str(doc.id),
            unbuyable,
            tier.key if tier is not None else site_plans.BASE_SITE_PLAN_KEY,
        )

    plan_key = tier.key if tier is not None else site_plans.BASE_SITE_PLAN_KEY

    # A PENDING CLOSE KEEPS ITS TIER UNTIL THE PERIOD ENDS. The request that
    # scheduled the close carries ``site_plan_key="free"``, so without this the
    # stamp below would write the floor onto the row immediately — and entitlements
    # resolve from ``plan_tier`` as much as from ``subscription_status``, so the
    # custom domain and the badge removal would vanish the instant somebody
    # cancelled, in the middle of a month they had paid for. That is the exact
    # forfeit ``plan_cancels_at_period_end`` exists to prevent, and it would have
    # been invisible: the scheduling branch upstream writes the flag correctly and
    # this function, running afterwards, quietly undid the half that the customer
    # can see.
    #
    # The renewal sweep writes the floor when the paid period actually runs out.
    if getattr(doc, "plan_cancels_at_period_end", False) and (
        tier is None or tier.monthly_price_usd <= 0
    ):
        _held = site_plans.site_scoped_tier(getattr(doc, "plan_tier", None))
        if _held is not None and _held.monthly_price_usd > 0:
            plan_key = _held.key

    # A PLAN-CARRIED SITE KEEPS THE RUNG ITS PLAN CARRIES, whatever was requested.
    # The publish path already decided that a site riding the workspace plan holds
    # ``staff`` and charged nothing for it — and then this function, running
    # afterwards, wrote the requested key straight over the top. So asking a
    # carried site for the $7 rung silently DOWNGRADED it: same rail, same zero
    # cost, concierge gone, and the only trace a tier string nobody was watching.
    #
    # The release path is unaffected: dropping a carried site to the floor clears
    # the rail BEFORE this runs, so there is nothing here to preserve.
    if getattr(doc, "billing_rail", "") == _PLAN_RAIL:
        plan_key = _PLAN_CARRIED_TIER_KEY

    site_id = str(doc.id)

    # NO CHARGE HAPPENS HERE, and that is worth stating where a gateway call used
    # to be. This function is the FREE path's stamp: a priced tier is bought and
    # marked active by ``_publish_credits_site`` before its deploy, so anything
    # reaching this line is either the floor or a republish of a site that is
    # already paying for what it holds.
    #
    # What was removed: an ``await prov.create_subscription(...)`` that opened a
    # per-site Dodo subscription whenever the tier had a product configured, and
    # then wrote the returned CHECKOUT SESSION id into ``subscription_id`` and
    # knocked the status back to "pending" — a site that had just been deployed
    # live, told it was awaiting a payment.
    doc.plan_tier = plan_key
    # Leave a PAYING site's status alone. Writing "none" over "active" during an
    # unrelated republish silently strips every paid capability from a customer who
    # is still being billed, and nothing restores it.
    if doc.subscription_status != "active":
        doc.subscription_status = "none"
    await doc.save()

    await emit(
        SitePublished(
            data={
                "workspace_id": workspace_id,
                "site_id": site_id,
                "pocket_id": pocket_id,
                "owner": user_id,
                "plan_tier": plan_key,
            }
        )
    )
    return doc


async def plan_site_slots(
    workspace_id: str, *, excluding_site_id: str | None = None
) -> tuple[int, int | None]:
    """How many of this workspace's plan-carried site slots are taken, and how many it has.

    Returns ``(used, allowance)``; ``allowance`` is ``None`` for an uncapped plan
    (Enterprise) and ``0`` for a workspace whose plan carries no sites (Free, and
    any plan key the catalog does not recognise — the fail-closed default, because
    a generous guess here is free hosting nothing later reclaims).

    ``excluding_site_id`` leaves one site out of the count. Every caller that asks
    "may THIS site take a slot" has to, because a republish of a site already on
    the rail would otherwise count itself and report the workspace one over.

    The count is over ``billing_rail``, not over ``plan_tier``: a site the WALLET
    bought also holds ``staff``, and counting it would let a Pro workspace's three
    purchased sites eat the three slots it is entitled to on top of them.

    Public (no underscore) because the reconciler and the read endpoints ask it
    too, and a workspace's slot arithmetic expressed twice is a workspace billed
    twice or not at all.
    """
    from pocketpaw_ee.cloud.entitlements import service as entitlements_service

    ent = await entitlements_service.resolve_entitlements(workspace_id)
    allowance = ent.included_sites
    query: dict[str, Any] = {"workspace": workspace_id, "billing_rail": _PLAN_RAIL}
    if excluding_site_id:
        # A malformed id excludes nothing rather than raising. This function is
        # called on the publish path with an id the caller derived, not one a
        # visitor supplied, so an ``InvalidId`` here would be an internal bug —
        # and turning it into a 500 mid-publish is a worse answer than counting
        # one site too many, which the reconciler corrects.
        try:
            query["_id"] = {"$ne": ObjectId(excluding_site_id)}
        except InvalidId:
            logger.warning(
                "sites.plan_slots: ignoring malformed excluding_site_id %r", excluding_site_id
            )
    used = await _SiteDoc.find(query).count()
    return used, allowance


async def reconcile_plan_carried_sites(workspace_id: str) -> dict[str, int]:
    """Bring a workspace's plan-carried sites back within what its plan carries.

    The other half of the plan rail, and the half without which it leaks. Taking a
    slot is decided at publish time against the allowance THEN; a workspace that
    drops from Pro Max to Go keeps ten carried sites and nothing ever asks again.
    They would stay free permanently — not overspend somebody can see on a bill,
    but hosting the customer stopped paying for, invisible in both directions.

    Sites over the allowance are RELEASED TO THE FREE FLOOR, not taken down. The
    page stays live and keeps serving; it loses the badge removal, the custom
    domain and the concierge, which is the same thing a lapsed credits renewal
    does. Taking a customer's public page off the internet over a plan change is
    data loss with a billing excuse.

    OLDEST FIRST KEEPS ITS SLOT. Some order has to be chosen and this one is
    defensible without asking: the sites a workspace has had longest are the ones
    most likely to be linked, indexed and printed on something.

    ORDERED ON ``createdAt``, NOT ON ``_id``, and the difference is not academic
    here. A Site's ``_id`` is normally a timestamp-led ObjectId — but not in this
    collection: ``_live_object_id`` mints it as a DETERMINISTIC HASH of
    ``(workspace, pocket)`` so a republish lands on the same document. Sorting on
    it would order sites by the digest of their pocket id, which is to say
    arbitrarily, and "oldest first" would be a sentence in a docstring rather
    than a property of the code. Found by the test below, which publishes three
    sites in order and asserts the first keeps its slot.

    Returns ``{"carried": n, "released": n}``. Idempotent: a second pass over a
    workspace already inside its allowance releases nothing.
    """
    from pocketpaw_ee.cloud.billing import site_plans

    used, allowance = await plan_site_slots(workspace_id)
    if allowance is None:
        return {"carried": used, "released": 0}
    if used <= allowance:
        return {"carried": used, "released": 0}

    carried = (
        await _SiteDoc.find({"workspace": workspace_id, "billing_rail": _PLAN_RAIL})
        .sort("createdAt")
        .to_list()
    )
    released = 0
    for doc in carried[allowance:]:
        doc.billing_rail = ""
        doc.plan_tier = site_plans.BASE_SITE_PLAN_KEY
        doc.subscription_status = "none"
        doc.renewal_date = None
        doc.period_paid_usd = 0
        doc.plan_cancels_at_period_end = False
        await doc.save()
        released += 1
        logger.info(
            "sites.reconcile: site %s (workspace=%s) released to the free floor — "
            "the plan carries %d and this one is past it. The site STAYS LIVE.",
            str(doc.id),
            workspace_id,
            allowance,
        )

    if released:
        logger.warning(
            "sites.reconcile: workspace %s had %d plan-carried sites on a plan that "
            "carries %d — released %d to the free floor",
            workspace_id,
            used,
            allowance,
            released,
        )
    return {"carried": allowance, "released": released}


async def reconcile_all_plan_carried_sites() -> dict[str, int]:
    """Run ``reconcile_plan_carried_sites`` for every workspace carrying a site.

    The periodic half of the plan rail. ``set_workspace_plan`` and the override
    write reconcile at write time, but an allowance can also shrink with no write
    at all — an ``included_sites`` override that reaches its ``expires_at`` — or
    through a writer that bypasses both (a direct DB edit, a migration). Only a
    pass on the clock converges those, so the renewal sweep calls this each tick.

    Scoped to workspaces with at least one site on the plan rail; nobody else has
    anything to release. Each workspace runs in its own try so one failure cannot
    stop the rest. Returns ``{"workspaces": n, "released": n, "failed": n}``.
    """
    query = {"billing_rail": _PLAN_RAIL}
    try:
        workspace_ids = await _SiteDoc.get_pymongo_collection().distinct("workspace", query)
    except Exception:
        # mongomock-motor returns a cursor rather than an awaitable for
        # ``distinct``; fall back to a scan (same shape as cycles.service).
        workspace_ids = list({doc.workspace async for doc in _SiteDoc.find(query)})

    counts = {"workspaces": 0, "released": 0, "failed": 0}
    for workspace_id in workspace_ids:
        if not workspace_id:
            continue
        counts["workspaces"] += 1
        try:
            result = await reconcile_plan_carried_sites(str(workspace_id))
            counts["released"] += result.get("released", 0)
        except Exception:
            counts["failed"] += 1
            logger.exception(
                "sites.reconcile: could not reconcile plan-carried sites for workspace=%s; "
                "the next sweep retries it",
                workspace_id,
            )
    return counts


async def _plan_can_carry(workspace_id: str, *, site_id: str | None) -> bool:
    """Is there a free slot on the workspace plan for this site?

    True when the plan is uncapped, or when the slots taken by OTHER sites are
    fewer than the allowance. The site itself is excluded so a republish of a
    site already on the rail always says yes — it is holding the slot it is
    asking about.

    RACY BY CONSTRUCTION, and acceptably so. Two concurrent publishes on a
    one-slot plan can both read 0 used and both take a slot, leaving a Go
    workspace with two carried sites. There is no transaction here and adding one
    would be the only ``session.start_transaction`` in the sites service; the
    reconciler that already has to exist for plan DOWNGRADES converges the same
    over-count on its next pass, and the worst case in the window is one extra
    site carried free for a few minutes.
    """
    used, allowance = await plan_site_slots(workspace_id, excluding_site_id=site_id)
    if allowance is None:
        return True
    return used < allowance


async def _publish_credits_site(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    ripple_spec: dict[str, Any] | None,
    theme: dict[str, Any],
    engine: str,
    source: dict[str, str] | None,
    pattern: str | None,
    name: str,
    builder_origin: str | None,
    keeps_client_bundle: bool,
    tier: Any,
    covered_by_plan: bool = False,
    confirm_destructive_migrations: bool | list[str] = False,
    confirm_do_data_loss: list[str] | None = None,
    _generator: GeneratorClient | None = None,
    _cloudflare: Any | None = None,
    _bundle_reader: Callable[[str], bytes] = _default_bundle_reader,
    _local_deploy: Callable[[str, str], str] | None = None,
) -> _SiteDoc:
    """Buy a paid site from the workspace CREDIT WALLET, then deploy it.

    The rail every new paid publish takes. The site is not a subscription and not
    a cart line: a month of the tier is debited from the wallet the workspace
    already funds, so buying a site needs no payment gateway, no workspace plan
    and no hosted checkout — which is what makes it work on a self-hosted
    deployment and on a workspace that has never bought anything.

    ORDER IS THE WHOLE DESIGN HERE, and it is the reverse of the add-on rail's:

      1. Create the site PENDING and not deployed, capturing the deploy inputs,
         exactly as the other deferred rails do. The deterministic ``site_id``
         this mints is what the debit's idempotency key is built from, so the doc
         has to exist before the charge.
      2. CHARGE THE WALLET. A wallet debit reads no documents — it takes the
         price as an argument — so unlike the add-on cart there is no reason to
         mark the site paid before charging it, and every reason not to: an
         underfunded wallet must never leave a site holding paid capabilities.
         ``InsufficientCredits`` (402) propagates with the site still pending and
         still undeployed, and NOTHING has been debited.
      3. Only then mark it active, stamp the rail and the renewal date, and
         deploy through the SAME ``activate_site`` the other rails use — one
         deferred-deploy implementation, not three.

    ``billing_rail="credits"`` is not decoration. A credits site is identical to
    an add-on site on every other field, and the Dodo add-on cart selects on
    exactly that shape — so without the stamp, a workspace that later starts a
    subscription would be invoiced a second time for a site the wallet has
    already paid for.

    The site stays PENDING and undeployed on a refusal rather than being deleted:
    the buyer tops up and republishes onto the same deterministic ``site_id``,
    the same recovery the other rails offer.

    ``covered_by_plan`` SKIPS STEP 2 AND ONLY STEP 2. The workspace plan carries a
    number of sites (Go 1, Pro 3, Pro Max 10) and this site is filling one of
    those slots, so there is nothing to debit — but every other thing this
    function does is still exactly right, which is why it is a flag here rather
    than a second publish function. The doc is created pending, activated, and
    deployed through the same ``activate_site`` as every other rail; what changes
    is the rail stamped on it, the absence of a ``renewal_date`` (the plan renews,
    the site does not) and a ``period_paid_usd`` of 0 (nothing was paid, so a
    later change has nothing to price against).
    """
    from pocketpaw_ee.cloud.billing import service as billing_service

    # A LIVE SITE KEEPS ITS STATE ON A REFUSED CHARGE (PH-2). ``_publish_pending_site``
    # rewrites an existing row BEFORE the debit and hands back what it overwrote
    # when that row was already deployed; a refusal puts it back, so an upgrade of
    # a live free site is never left "pending" on a tier nobody paid for. A
    # brand-new site gets None and keeps the old behaviour: pending and
    # undeployed, ready for a retry.
    doc, _prior_state = await _publish_pending_site(
        workspace_id=workspace_id,
        user_id=user_id,
        pocket_id=pocket_id,
        ripple_spec=ripple_spec,
        theme=theme,
        engine=engine,
        source=source,
        pattern=pattern,
        name=name,
        builder_origin=builder_origin,
        keeps_client_bundle=keeps_client_bundle,
        tier=tier,
        rail=_PLAN_RAIL if covered_by_plan else _CREDITS_RAIL,
        confirm_destructive_migrations=confirm_destructive_migrations,
        confirm_do_data_loss=confirm_do_data_loss,
    )

    site_id = str(doc.id)
    price_usd = 0
    if not covered_by_plan:
        try:
            # One PERIOD of the tier for this workspace (a partner-only rung is a
            # year at the partner's country price; a monthly rung is unchanged).
            price_usd = await billing_service.site_plan_price_usd(tier, workspace_id)
            await billing_service.charge_site_plan_credits(
                workspace_id=workspace_id,
                site_id=site_id,
                tier_key=tier.key,
                amount_usd=price_usd,
                period_start=datetime.now(UTC),
                member_id=user_id,
            )
        except Exception:
            if _prior_state is not None:
                for _field, _value in _prior_state.items():
                    setattr(doc, _field, _value)
                await doc.save()
            raise

    # NEITHER ``billing_rail`` NOR ``subscription_status`` IS SET HERE, and both
    # omissions were found the same way — by a mutation that deleted the write and
    # escaped, because a second write downstream covered for it.
    #
    # ``_publish_pending_site`` stamps the rail; ``activate_site`` flips the status
    # to "active" and saves it BEFORE running the deploy, which is the ordering the
    # paid capabilities depend on (the badge stamper and the concierge embed each
    # re-read the doc mid-deploy). Re-asserting either here would only make those
    # single points of truth untestable.
    # A PLAN-CARRIED SITE HAS NO RENEWAL DATE AND NOTHING PRE-PAID, and both
    # absences are load-bearing rather than tidy. ``renewal_date`` is what the
    # renewal sweep selects on, so a date here would put the sweep on a site the
    # wallet never bought — the exact double charge ``billing_rail`` exists to
    # prevent, arriving by the other door. And ``period_paid_usd`` is the number a
    # tier change subtracts from: leaving the tier's price there would let someone
    # move a plan-carried site to a cheaper rung, drop off the plan, and come back
    # holding a month of credit for money nobody spent.
    if covered_by_plan:
        doc.renewal_date = None
        doc.period_paid_usd = 0
    else:
        doc.renewal_date = datetime.now(UTC) + relativedelta(months=tier.period_months)
        # WHAT THIS PERIOD HAS BEEN PAID FOR, which is what a later tier change
        # prices against. Without it every upgrade would subtract from 0 and charge
        # the new tier's full month on top of the one just bought here.
        doc.period_paid_usd = int(price_usd)
    # A FRESH PURCHASE STARTS UNSCHEDULED. Reaching here means the site was not
    # already paying, so a pending close should be impossible — but a stale flag
    # surviving into a month somebody just paid for would have the sweep close it
    # at the first renewal, and the row is being rewritten anyway.
    doc.plan_cancels_at_period_end = False
    await doc.save()

    if covered_by_plan:
        logger.info(
            "sites.publish: site %s is carried by the workspace plan (tier=%s) — "
            "no credits debited and no renewal scheduled",
            site_id,
            tier.key,
        )
    else:
        logger.info(
            "sites.publish: site %s bought from the credit wallet (tier=%s, $%s for %s month(s))",
            site_id,
            tier.key,
            price_usd,
            tier.period_months,
        )

    # ``force`` is a BELT, and honestly labelled as one: nothing on this path
    # currently marks the site active before the deploy, so ``activate_site``'s
    # "deployed and active is terminal" guard cannot fire and a mutation flipping
    # this to False escapes every test. It stays because the guard is one edit
    # away from mattering — the add-on rail that preceded this one HAD to mark the
    # site active first (its cart was computed from the documents), and doing so
    # silently made every upgrade charge the customer and redeploy nothing.
    return await activate_site(
        workspace_id=workspace_id,
        site_id=site_id,
        force=True,
        _generator=_generator,
        _cloudflare=_cloudflare,
        _bundle_reader=_bundle_reader,
        _local_deploy=_local_deploy,
    )


async def _publish_pending_site(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    ripple_spec: dict[str, Any] | None,
    theme: dict[str, Any],
    engine: str,
    source: dict[str, str] | None,
    pattern: str | None,
    name: str,
    builder_origin: str | None,
    keeps_client_bundle: bool,
    tier: Any,
    rail: str = _CREDITS_RAIL,
    confirm_destructive_migrations: bool | list[str] = False,
    confirm_do_data_loss: list[str] | None = None,
) -> tuple[_SiteDoc, dict[str, Any] | None]:
    """Charge-first: create a PAID-tier site as PENDING and open its checkout,
    WITHOUT deploying it live.

    The paid-tier half of ``publish_pocket``. Rather than generate + deploy and
    then bill, it:
      1. resolves the STABLE per-(workspace, pocket) identity (the same ``site_id``
         a live publish would use, and the existing signed_key when the pocket was
         published before) so a later ``activate_site`` deploys at the same id/URL.
         The ``site_id`` is deterministic (``_live_object_id``), so it can be passed
         in the subscription metadata WITHOUT the Site doc existing yet;
      2. caps the serialized size of the captured DEPLOY INPUTS (review fix A) —
         a pathological rippleSpec / source map that would bloat the Site doc past
         ``_MAX_PENDING_DEPLOY_INPUT_BYTES`` raises ``ValidationError`` BEFORE
         anything is persisted or billed;
      3. opens the per-site annual Dodo subscription FIRST (review fix B —
         checkout-before-persist) with ``metadata={workspace_id, site_id, plan_key}``,
         so a checkout failure NEVER leaves an orphan pending Site doc with no
         ``subscription_id``: the error propagates and the user can retry, and no
         Site doc was written at all (or, on a re-publish, the prior doc is left
         untouched);
      4. only THEN upserts the PENDING canonical Site doc — ``deployed=False``,
         ``subscription_status="pending"``, ``plan_tier=<tier>``, ``subscription_id``
         already set — persisting the DEPLOY INPUTS (rippleSpec / theme / engine /
         source / pattern / builder_origin / name) on ``pending_deploy_inputs`` so
         the webhook-time activation can deploy WITHOUT re-reading the pocket (the
         webhook carries only workspace_id + site_id, and the pocket's draft may
         have moved on);
      5. stashes the checkout_url on the returned doc's transient ``_checkout_url``
         for the router to surface.

    Returns ``(doc, prior)``. ``prior`` is the fields this call overwrote on an
    ALREADY-DEPLOYED row, snapshotted right before the overwrite so the list
    cannot drift from the writes; None for a new or undeployed row. The caller
    restores it if the charge that follows is refused (PH-2).

    It does NOT run the generator, does NOT deploy, does NOT promote the pocket's
    draft to published (the site is not live yet), and does NOT emit
    ``SitePublished`` — all of that happens in ``activate_site`` when the
    ``subscription.active`` webhook confirms payment.
    """
    site_name = (name or "").strip()
    if not site_name:
        from pocketpaw_ee.cloud.pockets import service as pockets_service

        _pocket = await pockets_service.get(pocket_id, user_id)
        site_name = (_pocket.get("name") or "").strip()
    if not site_name:
        site_name = "Untitled site"

    # Resolved, not derived — see ``_resolve_live_site_oid``. A transferred site
    # upgraded from its new workspace must land on the row that is actually live.
    oid = await _resolve_live_site_oid(workspace_id, pocket_id)
    site_id = str(oid)
    plan_key = tier.key

    # The deploy inputs the webhook-time activation needs (the webhook carries only
    # workspace_id + site_id). Stored on the pending doc so activation never re-reads
    # the pocket (whose draft may have advanced).
    pending_inputs: dict[str, Any] = {
        "ripple_spec": ripple_spec,
        "theme": theme,
        "engine": engine,
        "source": source,
        "pattern": pattern,
        "builder_origin": builder_origin,
        # MT-1 — MUST be captured here. This dict is the complete record of what a
        # deferred deploy replays; anything the publish path reads that is missing
        # here is silently lost when the ``subscription.active`` webhook deploys,
        # and a paid interactive site would go live with its JavaScript stripped.
        "keeps_client_bundle": keeps_client_bundle,
        "name": site_name,
        # Replayed so a confirmed destructive project migration stays confirmed.
        "confirm_destructive_migrations": _normalize_destructive_confirm(
            confirm_destructive_migrations
        ),
        "confirm_do_data_loss": list(confirm_do_data_loss or []),
    }

    # Review fix A — cap the serialized deploy-input size BEFORE any persist or
    # billing. A pathological rippleSpec / svelte source map must not bloat the
    # Site doc toward Mongo's 16MB ceiling. Fail closed with a clear 422.
    serialized_len = len(json.dumps(pending_inputs, default=str))
    if serialized_len > _MAX_PENDING_DEPLOY_INPUT_BYTES:
        raise ValidationError(
            "sites.deploy_inputs_too_large",
            (
                "This site's content is too large to publish on a paid plan "
                f"({serialized_len} bytes captured, max "
                f"{_MAX_PENDING_DEPLOY_INPUT_BYTES}). Trim large inlined data or "
                "images from the page and try again."
            ),
        )

    # Reuse the stored signed_key when the pocket was published before, so the
    # eventual deploy bakes a key that matches the doc the capture endpoint
    # verifies against; mint one for a first publish. Read the existing doc ONLY
    # for the signed_key here — we do NOT mutate or persist it yet (review fix B:
    # the checkout must open before any persist), so a checkout failure leaves a
    # previously-published doc untouched.
    signed_key = f"site_key_{secrets.token_urlsafe(24)}"
    existing = await _SiteDoc.find_one({"_id": oid, "workspace": workspace_id})
    if existing is not None and existing.signed_key:
        signed_key = existing.signed_key

    # Review fix B — open the per-site annual Dodo subscription FIRST, before
    # persisting the pending doc. The site_id is deterministic, so the checkout
    # metadata carries it without the doc existing yet. If opening the checkout
    # raises, it PROPAGATES (no swallow) and NO pending doc is created — never an
    # orphan pending row with no subscription_id. The buyer can simply retry.
    # NO CHECKOUT IS OPENED. This is where a hosted Dodo checkout used to be
    # created before the doc was written, so a checkout failure could not leave an
    # orphan pending row. Nothing to orphan any more: the caller charges the
    # workspace credit balance right after this returns, and a refused debit leaves
    # the row exactly as written here — pending, undeployed, nothing billed.

    # Upsert the PENDING canonical Site doc. The size cap already ran.
    if existing is None:
        doc = _SiteDoc(
            id=oid,
            workspace=workspace_id,
            pocket_id=pocket_id,
            owner=user_id,
            name=site_name,
            script_name=site_id,
            deployed=False,  # PENDING — not deployed until payment confirms
            signed_key=signed_key,
            url="",
            builder_origin=builder_origin or "",
            plan_tier=plan_key,
            subscription_status="pending",
            # Stamped HERE, before the charge, and only in this one place. The
            # rail is a property of what is being ATTEMPTED, not of whether the
            # attempt succeeded, and re-asserting it after the debit made a
            # mutation that deletes the stamp escape — the second write covered
            # for the first, so no test could tell whether either worked.
            #
            # ``rail`` is a parameter because there are two attempts to describe
            # now: the wallet buying a month, and the workspace plan carrying the
            # site for nothing. It still has exactly one write site.
            billing_rail=rail,
            pending_deploy_inputs=pending_inputs,
            allowed_origins=_default_allowed_origins(),
            event_mapping=_DEFAULT_EVENT_MAPPING,
        )
        await doc.insert()
        prior = None
    else:
        # Re-publish of a pocket onto a paid tier: refresh the pending intent in
        # place. A previously-live site is taken back to pending until the new
        # annual sub confirms — but the deploy fields are LEFT as-is until the
        # activation re-deploys (we don't tear down a live site before payment).
        doc = existing
        _overwritten = (
            "owner",
            "name",
            "plan_tier",
            "subscription_status",
            "billing_rail",
            "pending_deploy_inputs",
        )
        prior = {f: getattr(doc, f) for f in _overwritten} if doc.deployed else None
        doc.owner = user_id
        doc.name = site_name
        doc.plan_tier = plan_key
        doc.subscription_status = "pending"
        doc.billing_rail = rail
        doc.pending_deploy_inputs = pending_inputs
        await doc.save()

    return doc, prior


async def _mark_subscription_active(doc: _SiteDoc) -> None:
    """Flip a paid site's subscription to ACTIVE and persist it immediately.

    THE SAVE IS THE POINT, not the assignment. Every paid capability is resolved
    from ``subscription_status`` by code that RE-READS the document:
    ``_embed_concierge_bar`` and ``_stamp_free_badge`` each ``find_one`` it fresh
    in the middle of a deploy, and ``auth.site_keys.concierge_available`` reads
    whatever the collection holds when a visitor arrives. An in-memory flip that
    has not landed yet is invisible to all of them, so a customer who has just paid
    gets the free-tier answer — the attribution badge stamped on, the concierge
    absent, and nothing that re-runs either stamper afterwards.

    Shared by the two paths that turn a charge into capabilities — ``activate_site``
    (hosted, immediately before its deploy) and ``mint_foreign_site`` (foreign,
    where there is no deploy at all) — so the ordering the capabilities depend on
    cannot drift between them. Anything a caller wants written in the SAME round
    trip must be set on ``doc`` before calling this.
    """
    doc.subscription_status = "active"
    await doc.save()


def _stamp_next_renewal(doc: _SiteDoc, *, at: datetime | None = None) -> None:
    """Set the date the renewal sweep will next charge this site — IN MEMORY.

    A month on from ``at`` (default: now) for every rail that actually moved
    money, and None on the plan rail. That branch is load-bearing: the sweep
    selects on ``renewal_date <= now``, so a date on a plan-carried site would
    hand it a row to debit for a site nobody bought.

    ``relativedelta`` rather than ``timedelta(days=30)`` — fixed 30-day steps walk
    a customer's billing day backwards through the calendar, five days a year.

    Deliberately does not save: both callers have other fields to write in the
    same round trip, and a second write here would be a second chance to lose one.
    """
    if getattr(doc, "billing_rail", "") == _PLAN_RAIL:
        doc.renewal_date = None
    else:
        # One PERIOD of the site's tier: 1 month for every monthly rung, 12 for a
        # partner-only yearly rung (PH-2). An unresolvable tier keeps the month.
        from pocketpaw_ee.cloud.billing import site_plans

        _tier = site_plans.site_scoped_tier(getattr(doc, "plan_tier", None))
        months = _tier.period_months if _tier is not None else 1
        doc.renewal_date = (at or datetime.now(UTC)) + relativedelta(months=months)


async def activate_site(
    *,
    workspace_id: str,
    site_id: str,
    force: bool = False,
    _generator: GeneratorClient | None = None,
    _cloudflare: Any | None = None,
    _bundle_reader: Callable[[str], bytes] = _default_bundle_reader,
    _local_deploy: Callable[[str, str], str] | None = None,
) -> _SiteDoc:
    """Deploy + activate a PENDING charge-first site (charge-first activation).

    Called from the per-site ``subscription.active`` webhook once payment is
    confirmed. Loads the PENDING Site doc (tenant-scoped via ``_load`` — a missing /
    cross-tenant id raises NotFound, which the webhook acks without a write), reads
    the DEPLOY INPUTS captured on it at publish time (``pending_deploy_inputs``),
    and runs the SAME deferred deploy a live publish would have (``_deploy_site_doc``
    — generate + smoke-gate + deploy + upsert ``deployed=True`` + stamp
    ``deployed_at``). It then marks ``subscription_status="active"``, promotes the
    pocket's draft to published (the durable "this was published" record, mirroring
    the live publish), and emits ``SitePublished``.

    Idempotent for the webhook's at-least-once delivery: an already-active /
    already-deployed site is returned unchanged (no re-deploy, no re-emit) — a
    replayed or out-of-order ``subscription.active`` is a no-op.

    If the pending doc carries NO ``pending_deploy_inputs`` (an unexpected state —
    e.g. a site that was never a charge-first pending publish), it cannot be
    deployed from the webhook; the status is still advanced to active and the doc
    returned, and the gap is logged. ``_generator`` / ``_cloudflare`` / etc. are
    injectable so the path is unit-testable without Bun / workerd / Cloudflare.
    """
    doc = await _load(workspace_id, site_id)

    # Idempotent: an already-deployed+active site is a no-op (replayed / out-of-order
    # delivery). We treat "deployed and active" as the terminal live state.
    #
    # ``force`` EXISTS BECAUSE THAT GUARD IS ONLY RIGHT FOR THE WEBHOOK. It reads
    # "deployed and active" as "nothing left to do", which is true of a replayed
    # ``subscription.active`` and false of the add-on rail: there the caller marks
    # the site active BEFORE charging (the cart is built from the documents), so by
    # the time the deploy runs the doc already looks terminal. An upgrade of a
    # LIVE free site to a paid tier would hit this line, return early, and ship
    # the customer a charge with none of the new content — the site would keep
    # serving what it was serving before. The webhook still passes force=False and
    # keeps its at-least-once protection unchanged.
    if doc.deployed and doc.subscription_status == "active" and not force:
        return doc

    inputs = doc.pending_deploy_inputs or {}
    if not inputs:
        # No captured deploy inputs — we cannot run the deferred deploy from the
        # webhook (it carries no pocket scope). This is an unexpected/corrupt state:
        # every charge-first pending site captures its inputs at publish, and they
        # are only cleared on a SUCCESSFUL deploy. Do NOT advance to "active" — that
        # would be a lie (active + deployed=False = a paid site that 404s). Leave it
        # PENDING and log loudly so an operator investigates; the site never claims
        # to be live without an actual deploy.
        logger.error(
            "sites.activate: pending site %s has no captured deploy inputs — "
            "leaving it PENDING (cannot deploy from the webhook); operator "
            "intervention required",
            site_id,
        )
        return doc

    pocket_id = doc.pocket_id
    # Deploy live using the inputs captured at publish time (NOT a fresh pocket read
    # — the webhook has no pocket scope, and the pocket's draft may have advanced).
    # Mark the subscription ACTIVE BEFORE the deploy, not after — and SAVE it
    # first, which is why this goes through ``_mark_subscription_active`` rather
    # than two lines here. That helper carries the reasoning and is shared with the
    # foreign mint, so the one ordering the paid capabilities depend on is written
    # down once. This call only happens once payment is confirmed, so "active" is
    # already true by the time we reach it.
    #
    # Safe on the failure path: if the deploy raises, this row is "active" with
    # ``deployed=False`` for the duration of the retry. The webhook is at-least-once
    # and the idempotency guard above keys on ``deployed AND active``, so a retry
    # still re-enters and re-deploys rather than short-circuiting. That is the same
    # exposure the pre-existing ``no captured inputs`` branch reasons about, in the
    # opposite direction, and it is the lesser of the two: a paid site that retries
    # its deploy beats a paid site permanently branded as free.
    await _mark_subscription_active(doc)

    deployed = await _deploy_site_doc(
        workspace_id=workspace_id,
        user_id=doc.owner,
        pocket_id=pocket_id,
        site_id=site_id,
        signed_key=doc.signed_key,
        site_name=inputs.get("name") or doc.name,
        ripple_spec=inputs.get("ripple_spec"),
        theme=inputs.get("theme") or {},
        engine=inputs.get("engine") or "ripple",
        source=inputs.get("source"),
        pattern=inputs.get("pattern"),
        builder_origin=inputs.get("builder_origin"),
        # MT-1 — replay the authored declaration. A pending doc captured before
        # this field existed has no key and reads False (the prior behaviour).
        keeps_client_bundle=bool(inputs.get("keeps_client_bundle")),
        # True (the publish dialog) or the reviewed migration keys (an approval);
        # ``bool()`` here would widen a key list into "confirm everything".
        confirm_destructive_migrations=_normalize_destructive_confirm(
            inputs.get("confirm_destructive_migrations")
        ),
        confirm_do_data_loss=[str(c) for c in inputs.get("confirm_do_data_loss") or []],
        generator=_generator,
        cloudflare=_cloudflare,
        bundle_reader=_bundle_reader,
        local_deploy=_local_deploy,
    )

    # The deploy flipped ``deployed=True`` and cleared pending_deploy_inputs; advance
    # the renewal date to the next charge cycle, mirroring the renewed path.
    # ``subscription_status`` was already set above, BEFORE the deploy, so the paid
    # capabilities were stamped correctly; re-asserted here because ``deployed`` is a
    # separately-loaded doc and this save must not write back a stale value it read
    # before that flip landed.
    #
    # ONE MONTH, not one year. This stamped +365 days until 2026-08-22 — a leftover
    # from the annual ladder. ``billing.service`` was corrected when the prices moved
    # monthly and this writer was missed, because it lives in the sites service
    # rather than the billing package. A $7/month site was being told its next
    # renewal was a year away.
    #
    # ``relativedelta`` rather than ``timedelta(days=30)``, same as
    # ``billing.service``: fixed 30-day steps walk the date backwards through the
    # calendar, losing five days over a year of renewals.
    # ...and NOT on the plan rail, which is the second writer of this field and the
    # one that had to learn about it. A site the workspace plan CARRIES is not on a
    # charge cycle at all: the plan renews, the site does not. Stamping a date here
    # would hand the renewal sweep a site the wallet never bought — it selects on
    # ``renewal_date <= now`` and would find this one a month later — so the rail
    # check is what keeps a free site free.
    deployed.subscription_status = "active"
    _stamp_next_renewal(deployed)
    await deployed.save()

    # Promote the pocket's draft to published — the durable "this was published"
    # record, mirroring the live publish path (best-effort; versioning never gates
    # the deploy/activation).
    version_content: dict[str, Any] = (
        inputs.get("source")
        if is_source_engine(inputs.get("engine"))
        else inputs.get("ripple_spec")
    ) or {}
    await _promote_pocket_draft_to_published(
        pocket_id=pocket_id,
        workspace_id=workspace_id,
        author=doc.owner,
        content=version_content,
    )

    # Emit SitePublished now that the site is actually live (deferred from the
    # pending publish — a charge-first site is "published" only once it deploys).
    from pocketpaw_ee.cloud._core.realtime.emit import emit
    from pocketpaw_ee.cloud._core.realtime.events import SitePublished

    await emit(
        SitePublished(
            data={
                "workspace_id": workspace_id,
                "site_id": site_id,
                "pocket_id": pocket_id,
                "owner": doc.owner,
                # Canonical, matching what ``_to_response`` puts on the wire for
                # the same site — a subscriber that stores the event's tier and a
                # client that reads the response must not end up with two
                # different strings for one plan.
                "plan_tier": _canonical_plan_tier(deployed.plan_tier),
            }
        )
    )
    return deployed


def apply_edits(source: str, edits: list[dict[str, str]]) -> str:
    """Apply a list of search/replace blocks to ``source`` and return the result
    (P3 — the TARGETED / DIFF edit primitive). PURE + I/O-free, so it is directly
    unit-testable; ``edit_svelte_component`` calls it to turn the agent's minimal
    diff into the new file contents before reusing the unchanged persist path.

    Each block is ``{"old_string": <str>, "new_string": <str>}``. The contract
    mirrors the built-in Edit tool so the agent's existing instinct transfers:

      * ``old_string`` must match the CURRENT working text EXACTLY ONCE. 0 matches
        or >1 matches raise ``ValidationError`` with a clear, retry-able message
        (the agent makes ``old_string`` more specific and retries) — never a silent
        no-op or a partial/ambiguous replace.
      * blocks apply SEQUENTIALLY against the running result, so a later block can
        target text an earlier block produced.
      * ``new_string`` may be empty (a deletion); ``old_string == new_string`` is a
        no-op the agent did not intend and is rejected.

    Raises ``ValidationError`` on an empty list, a malformed block (missing/non-str
    keys), or any match-count violation — so a bad diff fails closed BEFORE
    anything is persisted or rebuilt.
    """
    if not isinstance(edits, list) or not edits:
        raise ValidationError(
            "site_edit.empty_edits",
            "edits must be a non-empty list of {old_string, new_string} blocks.",
        )
    result = source
    for i, block in enumerate(edits):
        if not isinstance(block, dict):
            raise ValidationError(
                "site_edit.malformed_block",
                f"edit block {i} is not an object with old_string/new_string.",
            )
        old = block.get("old_string")
        new = block.get("new_string")
        if not isinstance(old, str) or not isinstance(new, str):
            raise ValidationError(
                "site_edit.malformed_block",
                f"edit block {i} must have string `old_string` and `new_string`.",
            )
        if old == "":
            raise ValidationError(
                "site_edit.empty_old_string",
                f"edit block {i} has an empty `old_string` — provide the exact text to replace.",
            )
        if old == new:
            raise ValidationError(
                "site_edit.noop_block",
                f"edit block {i} has identical old_string and new_string (no-op) — "
                "the change would do nothing.",
            )
        count = result.count(old)
        if count == 0:
            raise ValidationError(
                "site_edit.no_match",
                f"edit block {i}: old_string was not found (0 times) in the current "
                "source — it must match the file exactly. Re-read the component and "
                "copy the text verbatim.",
            )
        if count > 1:
            raise ValidationError(
                "site_edit.ambiguous_match",
                f"edit block {i}: old_string matches {count} times — it must be "
                "unique. Include more surrounding context so it matches exactly once.",
            )
        result = result.replace(old, new, 1)
    return result


# The svelte ``source`` envelope keeps a dynamic site's live-data bindings as
# SIBLING keys beside the file map. Reused here (rather than importing the
# generator client) so a read never drags the generator's import graph in.
_SOURCE_BINDING_KEYS = ("objects", "sources", "actions", "auth")


async def read_site_source(
    *,
    user_id: str,
    pocket_id: str,
    file_path: str | None = None,
    file_paths: list[str] | None = None,
) -> dict[str, Any]:
    """Read an existing Paw Site's source map — the READ half of the edit lane.

    This is the counterpart the three ``edit_*`` tools were written against and
    that did not exist. Each of them PREFERS its ``edits`` (search/replace) form,
    whose ``old_string`` must be copied VERBATIM from the current file and match
    exactly once; their descriptions duly say "read it first". On /sites there was
    nothing to read with: ``sites_allow`` is a hard whitelist that excludes the
    ``pockets`` server (so ``get_pocket``, which does carry ``source``, is filtered
    out), and the profile drops the file/shell built-ins on the stated assumption
    that "the source map is a tool ARGUMENT" — true when the agent authored the
    site in the same context, false for every later turn and every imported site.
    The only reachable edit form was therefore a blind full-file ``new_source``
    rewrite, which is precisely the shape that silently drops a ``<form>``'s
    ``action`` and its hidden ``paw_*`` inputs and sends future leads nowhere.

    TWO MODES:

      * no ``file_path`` / ``file_paths`` → the MANIFEST: ``{files: [{path,
        bytes}, ...], file_count, bindings, keeps_client_bundle}``. Paths and
        sizes only, NO contents.
      * ``file_path`` and/or ``file_paths`` → every requested file, complete and
        byte-for-byte: ``{files: [{path, bytes, contents}, ...]}``, in request
        order (``file_path`` first), deduplicated by resolved path. All of them
        come from ONE pocket fetch, so an edit touching several files costs one
        read, not one per file.

    Engine-agnostic on purpose: unlike the edit tools (each pinned to its own
    engine) a read is safe everywhere, and the agent frequently does not know the
    engine until it looks. Only a pocket with no source map at all — a ripple site
    — is rejected, and by code so the agent stops rather than retries.

    The generated ``_paw/`` namespace is filtered out of the manifest: the edit
    tools reject it on the path alone, so listing it only invites a call that
    cannot succeed. Reading one by explicit path is still allowed — seeing the
    generated manifest is occasionally useful and never destructive.

    Raises ``ValidationError("pocket.no_source_map")`` for a ripple pocket and
    ``NotFound`` when ANY requested path is unknown (the whole read fails; the
    message names the missing paths and the files that do exist). Tenancy is the
    pockets service's public ``get``, which raises NotFound / Forbidden for a missing or
    cross-tenant pocket, so this adds no isolation rules of its own.
    """
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    # ``pockets_service.get`` is the pipeline reader and is NOT subject to SF-2's
    # source gate, which is what this tool needs: it is the agent's only way to read
    # a file before editing it, so gating it would not withhold code from a free
    # workspace so much as end agent-driven editing there — "change the headline"
    # begins with a read.
    # KNOWN GAP, deliberately taken: a user who asks the agent to print the whole
    # source map gets it on any tier. Closing that means a policy on what the agent
    # may echo, not a narrower read here, and it is tracked separately.
    pocket = await pockets_service.get(pocket_id, user_id)
    source = pocket.get("source")
    engine = pocket.get("engine") or "ripple"
    if not isinstance(source, dict) or not source:
        raise ValidationError(
            "pocket.no_source_map",
            f"This pocket has no raw source map to read (engine={engine!r}). Only "
            "html, react and svelte Paw Sites keep one; a ripple site is authored "
            "as a rippleSpec, so read it with the pocket tools instead.",
        )

    # Files are the str-valued entries. A dynamic svelte envelope's bindings
    # (objects/sources/actions/auth) are list/bool siblings on the SAME dict — the
    # agent must not be handed `objects` as though it were a component to edit.
    files = {k: v for k, v in source.items() if k not in _SOURCE_BINDING_KEYS}
    bindings = [k for k in _SOURCE_BINDING_KEYS if k in source]

    requested = ([file_path] if file_path is not None else []) + list(file_paths or [])
    if not requested:
        listed = sorted(k for k in files if not is_reserved_html_path(k))
        return {
            "pocket_id": pocket_id,
            "engine": engine,
            # The react edit skill's orientation step reads engine + source +
            # keeps_client_bundle off ONE call. It used to name get_pocket, which
            # /sites filters out, so the manifest carries the third field too and
            # the step stops depending on an unreachable tool.
            "keeps_client_bundle": pocket.get("keeps_client_bundle"),
            "files": [{"path": k, "bytes": len(str(files[k]).encode("utf-8"))} for k in listed],
            "file_count": len(listed),
            "bindings": bindings,
        }

    # File read. Try each path as spelled first, then normalized, so
    # './index.html' and 'img\\logo.svg' resolve to the file the agent meant —
    # the same courtesy the html edit path extends on write.
    keys: list[str] = []
    missing: list[str] = []
    for path in requested:
        key = path if path in files else normalize_html_path(path)
        if key not in files:
            missing.append(path)
        elif key not in keys:
            keys.append(key)
    if missing:
        # Name what DOES exist: a typo must not read as "the file is empty", and a
        # blind retry is just another guess.
        available = ", ".join(sorted(k for k in files if not is_reserved_html_path(k))[:40])
        raise NotFound(
            "site_file",
            f"{', '.join(missing)} (this site's files are: {available})",
        )

    read: list[dict[str, Any]] = []
    for key in keys:
        contents = str(files[key])
        read.append({"path": key, "bytes": len(contents.encode("utf-8")), "contents": contents})
    return {"pocket_id": pocket_id, "engine": engine, "files": read}


async def get_html_armed_source(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    _arm: Any = None,
) -> dict[str, Any]:
    """Return an html pocket's source ARMED for direct editing (HE-9).

    ``{"source": {<relpath>: <stamped contents>}, "manifest": [leaf, ...]}``.

    WHY THIS ENDPOINT EXISTS. The builder previews an html pocket by assembling its
    RAW ``source`` into a sandboxed srcdoc — no build, no server render, which is the
    whole point of the html track. But that document carries no ``data-uid``, so the
    in-frame select agent resolves a click by walking the DOM
    (``<section>:<tag>:<ordinal>``) while ``apply_leaf_edits`` resolves by manifest uid
    (``<page>:<role>:<ordinal>``). Two schemes over two documents: a pick could name a
    thing the write path cannot find. This hands the builder the document it should
    actually render, so select and write agree on an identity by construction.

    It is NOT the svelte/react ``/native-artifact`` path. That serves a BUILT, armed
    tree for shadow-rendering and is gated on ``has_native_edit_lane``, which html is
    deliberately outside of. This is a parse and a splice over the source map — no
    build, no Daytona, no artifact cache — so it is cheap enough to call when the
    operator opens Design mode.

    uids are DERIVED, so the caller must RE-ARM after a write rather than cache one
    manifest across edits: spans shift under a splice. That is the same
    re-stamp-per-cycle contract the write side has, and it is what makes a stale
    manifest fail loudly instead of mis-targeting.

    A non-html pocket is a 422; a missing / cross-tenant pocket surfaces as the pockets
    service's own 404 / 403. ``_arm`` is an injectable bridge seam for tests.
    """
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.sites import generator_client

    pocket = await pockets_service.get(pocket_id, user_id)
    engine = pocket.get("engine") or "ripple"
    if normalize_engine(engine) != "html" or not isinstance(pocket.get("source"), dict):
        raise ValidationError(
            "pocket.not_html_site",
            "This pocket is not an html Paw Site — it has no raw source map to arm.",
        )

    try:
        out = await (_arm or generator_client.arm_html)(source=dict(pocket["source"]))
    except CloudError:
        raise
    except (RuntimeError, KeyError, IndexError, TypeError) as exc:
        logger.error("sites.get_html_armed_source: arm bridge failed", exc_info=True)
        raise with_cause(
            Internal(
                "sites.arm_html_failed",
                "Preparing the page for editing failed — the editing toolchain is "
                "unavailable or returned an unexpected result. See server logs.",
            ),
            exc,
        ) from exc

    return {"source": out.get("source") or {}, "manifest": out.get("manifest") or []}


async def apply_leaf_edits(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    edits: list[dict[str, Any]],
    prewarm_origin: str | None = None,
    _apply: Any = None,
) -> list[dict[str, Any]]:
    """Persist native-editor leaf edits as a reviewable Branch draft (NE-4b).

    The backend of the native site-editing persist path. The native editor forwards
    a batch of ``{uid, op}`` leaf edits it has ALREADY rendered optimistically; this
    splices them into the pocket's svelte ``source`` map via the paw-sites
    ``apply-leaf-edit`` CLI (a PURE transform — no build, no workerd) and persists
    each CHANGED file through the pockets service, which auto-writes a Branch draft
    ArtifactVersion snapshotting the full edited source map. There is NO
    republish/rebuild: persisting the draft is the whole job — the deliberate UX win
    over ``edit_svelte_component``'s per-edit iframe rebuild (the editor already
    shows the change; an approved review is what later takes it live).

    Steps:
      1. reject an empty edit batch (``ValidationError`` → 422);
      2. read the pocket (the pockets service's public ``get`` raises NotFound /
         Forbidden itself — a missing / cross-tenant pocket is 404 / 403) and assert
         it is a svelte site (else ``ValidationError`` → 422);
      3. splice via the generator bridge — edits apply IN ORDER, and a rejected edit
         leaves ITS file byte-identical in the returned source;
      4. persist ONLY the files whose contents actually changed (so a rejected edit
         naturally persists nothing and never churns an empty draft), each write
         auto-writing the Branch draft snapshot;
      5. return the per-uid verdicts unchanged.

    ``prewarm_origin`` is the origin the background native-artifact pre-warm should
    build with — the leaf-edits router passes the request ``Origin`` header so the
    pre-warm produces the SAME content hash the browser's native-artifact VIEW
    (which resolves origin from its own request Origin header) will ask for. Without
    it the pre-warm falls back to ``PAW_SITES_BUILDER_ORIGIN`` while the view uses the
    dashboard origin — different hash, so the warmed artifact is never hit. Defaults
    to ``None`` (the pre-warm keeps the env fallback for callers with no request
    origin).

    ``_apply`` is an injectable seam for the generator bridge (defaults to
    ``generator_client.apply_leaf_edits``) so the orchestration is unit-testable
    without Bun / workerd.
    """
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.sites import generator_client

    if not isinstance(edits, list) or not edits:
        raise ValidationError(
            "site_leaf_edit.empty_edits",
            "apply_leaf_edits requires a non-empty list of {uid, op} leaf edits.",
        )

    # The pockets service's PUBLIC get raises NotFound / Forbidden itself (entity
    # isolation) — a missing / cross-tenant pocket surfaces as 404 / 403.
    pocket = await pockets_service.get(pocket_id, user_id)
    # HE-9 widened this guard from ``!= "svelte"`` to the write-back predicate, in the
    # same change that taught the CLI the html lane — guard and body widen together,
    # as the note that stood here promised. It is deliberately NOT ``is_source_engine``:
    # react is a source engine whose TSX splice does not exist, so it must keep
    # answering 422 rather than accept a save that can only fail.
    engine = pocket.get("engine") or "ripple"
    if not has_write_back_lane(engine) or not isinstance(pocket.get("source"), dict):
        raise ValidationError(
            "pocket.not_editable_site",
            "This pocket is not a directly editable Paw Site — only svelte and html "
            "sites have a source map a leaf edit can be spliced into.",
        )
    source_map = pocket["source"]
    lane = write_back_lane(engine)

    # DSV-5 binding-key safety: a DYNAMIC svelte pocket's source envelope carries its
    # live-data bindings (objects/sources/actions/auth) as SIBLING keys of the
    # {path: contents} SvelteKit files. Split them out exactly like the build path
    # (_split_svelte_source): the leaf-edit CLI must receive ONLY the file map (it
    # treats every source key as a file, so a binding key mixed in would break the
    # splice), and the persist loop below is CONFINED to this input file keyspace so a
    # binding key is never written back as a component file and a brand-new key the
    # CLI might invent is never persisted.
    #
    # HE-9: the split is SVELTE-ONLY, not merely svelte-shaped. An html pocket's source
    # map is files and nothing else — there is no dynamic html track and therefore no
    # binding keys to separate — and running the svelte splitter over it would be a
    # guess about which keys are files. The confinement the split buys (persist only
    # keys we sent) still applies to html: ``files`` is the whole map there, so the
    # loop below is bounded either way.
    if lane == "svelte":
        files, _bindings = generator_client._split_svelte_source(source_map)
    else:
        files = dict(source_map)

    # Splice the {uid, op} edits into the file map via the apply-leaf-edit CLI. The
    # bridge raises a bare RuntimeError on a non-zero exit / timed-out splice, and the
    # result parse can KeyError / IndexError / TypeError on malformed CLI output — map
    # them all to a clean CloudError (sites.leaf_edit_failed → 5xx) so the client gets
    # a structured envelope with a reason instead of an opaque unhandled 500 (the
    # cloud error handler maps ONLY CloudError). A CloudError raised inside is
    # re-raised unchanged; the cause is chained for logs, never leaked to the client.
    try:
        out = await (_apply or generator_client.apply_leaf_edits)(
            source=files, edits=edits, lane=lane
        )
        new_map, results = out["source"], out["results"]
    except CloudError:
        raise
    except (RuntimeError, KeyError, IndexError, TypeError) as exc:
        logger.error("sites.apply_leaf_edits: leaf-edit bridge failed", exc_info=True)
        raise with_cause(
            Internal(
                "sites.leaf_edit_failed",
                "Applying the edits failed — the editing toolchain is unavailable or "
                "returned an unexpected result. See server logs for details.",
            ),
            exc,
        ) from exc

    # Persist ONLY the files that actually changed, CONFINED to the input file
    # keyspace. A rejected edit leaves its file byte-identical (the CLI contract), so
    # this comparison naturally skips it — no empty draft churn. A binding key or a
    # brand-new path the CLI echoed / invented is NOT in ``files``, so it is skipped
    # too (never persisted as a component file — set_svelte_source_file would
    # otherwise overwrite a live-data binding or 404 on an unknown path). Each write
    # auto-writes a Branch draft snapshotting the FULL edited map, so after the loop
    # the draft == the fully edited source. Multi-file safe.
    #
    # HE-9: which writer depends on the lane. They are NOT interchangeable — each
    # validates the pocket's engine and rejects the other's ("pocket.not_svelte_site" /
    # "pocket.not_html_site") — and their keyword differs (``component_path`` vs
    # ``file_path``) because an html site genuinely has no component model. Both record
    # a draft ArtifactVersion, so the Branch behaviour above holds for either lane.
    changed = False
    for path, contents in new_map.items():
        if path not in files:
            continue
        if files.get(path) != contents:
            if lane == "html":
                await pockets_service.set_html_source_file(
                    pocket_id, user_id, file_path=path, new_source=contents
                )
            else:
                await pockets_service.set_svelte_source_file(
                    pocket_id, user_id, component_path=path, new_source=contents
                )
            changed = True

    # feat/sites-native-artifact-no-build: source changed → pre-warm the native
    # artifact cache in the BACKGROUND so the next preview/arm is a read-through HIT
    # instead of an on-view build. Only when something actually changed (a fully
    # rejected batch persists nothing, so it warms nothing). Best-effort + off the
    # edit's path; a pre-warm failure never affects this call.
    #
    # ORIGIN-STABILITY (fix/sites-prewarm-origin): warm with the request Origin the
    # native editor called from (``prewarm_origin``) so the hash matches the browser's
    # native-artifact view; ``None`` keeps the pre-warm's PAW_SITES_BUILDER_ORIGIN env
    # fallback for callers with no request origin.
    if changed:
        _schedule_native_prewarm(
            workspace_id=workspace_id,
            user_id=user_id,
            pocket_id=pocket_id,
            builder_origin=prewarm_origin,
        )

    return results


async def get_native_artifact(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    builder_origin: str | None = None,
    _store: Any | None = None,
    _pool: Any | None = None,
    _arm: Any | None = None,
) -> dict[str, Any]:
    """Serve a Paw Site draft's ARMED render as ``{pocket_id, body_html, css,
    preview_url}``.

    ``preview_url`` (draft preview origin, ``preview_origin.py``) is the absolute URL of
    the draft's site root on the cookieless preview host — the FULL draft, head and
    JS intact. ``None`` while a build is pending or failed. html drafts never build:
    their source files are served directly (import map injected), so an html pocket
    answers ``build_status="none"`` with a ``preview_url`` and empty body/css.
    ``body_html`` / ``css`` stay for svelte/react until the builder stops reading them.

    READ-THROUGH cache (feat/sites-native-artifact-no-build). Viewing a site must NOT
    trigger a build — the prior behaviour ran a full SvelteKit build on EVERY call
    (1-2 min on the prod box). Now:
      1. read the pocket (the pockets service's PUBLIC ``get`` raises NotFound /
         Forbidden itself — a missing / cross-tenant pocket surfaces as 404 / 403) and
         assert it is a svelte site (else ``ValidationError`` → 422), mirroring
         ``apply_leaf_edits`` / ``edit_svelte_component``;
      2. resolve the ARM inputs (source map, theme, builder origin — defaulting to the
         configured ``PAW_SITES_BUILDER_ORIGIN`` when the caller passes none, exactly
         like ``make_site_editable``) and hash them with the generator version into a
         content hash;
      3. CACHE HIT — the store already holds that render → return it from disk with
         ZERO builds and ZERO sandboxes (the whole point). Publish and the post-edit
         pre-warm populate the store ahead of the view, so a live/clean site is a hit;
      4. CACHE MISS — QUEUE the armed build in the ephemeral Daytona lane (SP-2) and
         return the BUILD-PENDING shape: ``body_html`` / ``css`` empty, plus
         ``build_status`` / ``build_job_id`` / ``build_reason`` for the client to poll.
         When the job lands it writes ``{body_html, css}`` under this same content hash,
         so the next call is step 3.

    ── WHY THE MISS NO LONGER BUILDS HERE (SP-2) ───────────────────────────────────────

    It used to call ``generator.build``, which shells out to ``bun``. There is no
    toolchain in the deployed API container, so every cold preview raised and surfaced as
    ``sites.generator_failed`` — the endpoint's headline failure. The publish path had
    already solved exactly this at SL-3 by handing the build to an ephemeral sandbox; the
    preview path simply never adopted it.

    THE CACHE CHECK IN STEP 3 IS LOAD-BEARING IN A WAY IT WAS NOT BEFORE. A miss used to
    cost a local subprocess; it now costs a Daytona sandbox (measured in-sandbox build
    times: react 8.70s, svelte 14.67s, before create / upload / teardown). Bypassing it
    would bill a sandbox per keystroke in the editor. The lane's job id is the content
    hash, so a client polling this endpoint during a build re-reads the SAME job instead
    of queueing another — but that is the second guard, not a reason to weaken the first.

    ``build_status`` uses the publish lane's vocabulary verbatim — ``queued`` /
    ``building`` / ``failed``, the same values ``_to_response`` and ``pocket_status``
    already put on the wire — because a client is told to treat an UNRECOGNISED status as
    in-progress, and a second vocabulary for the same idea would make a failure read as
    progress somewhere.

    ``_store`` (defaults to the filesystem artifact store) and ``_pool`` (defaults to the
    process arq pool) are injectable seams so the path is unit-testable without disk or
    Redis.

    Every answer carries the site's ``capabilities`` (``engines.site_capabilities``),
    whichever engine lane produced it."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    # The pockets service's PUBLIC get raises NotFound / Forbidden itself (entity
    # isolation) — a missing / cross-tenant pocket surfaces as 404 / 403.
    pocket = await pockets_service.get(pocket_id, user_id)
    result = await _native_artifact_for_pocket(
        workspace_id=workspace_id,
        pocket_id=pocket_id,
        pocket=pocket,
        builder_origin=builder_origin,
        _store=_store,
        _pool=_pool,
        _arm=_arm,
    )
    result["capabilities"] = await _pocket_capabilities(workspace_id, pocket_id, pocket)
    return result


async def _pocket_capabilities(
    workspace_id: str, pocket_id: str, pocket: dict[str, Any]
) -> dict[str, bool]:
    """``engines.site_capabilities`` for a pocket already in hand (a wire dict).

    ``has_database`` also reads the canonical Site's ``d1_database_id``. That read is
    best-effort: a failure leaves the pocket's own signals (dynamic spec, D1 recipe)
    to answer rather than failing the preview the flags ride on."""
    d1_database_id = ""
    try:
        doc = await _canonical_site_doc(workspace_id, pocket_id)
        d1_database_id = (getattr(doc, "d1_database_id", "") or "") if doc is not None else ""
    except Exception:  # noqa: BLE001 — a flag must not fail the preview read
        logger.debug("sites.capabilities: no Site read for %s", pocket_id, exc_info=True)
    ripple_spec = pocket.get("rippleSpec")
    return site_capabilities(
        pocket.get("engine"),
        has_database=site_has_database(
            d1_database_id=d1_database_id,
            site_meta=pocket.get("siteMeta") or pocket.get("site_meta"),
            pattern=pocket.get("pattern"),
            ripple_spec=ripple_spec if isinstance(ripple_spec, dict) else None,
        ),
    )


async def _native_artifact_for_pocket(
    *,
    workspace_id: str,
    pocket_id: str,
    pocket: dict[str, Any],
    builder_origin: str | None,
    _store: Any | None,
    _pool: Any | None,
    _arm: Any | None,
) -> dict[str, Any]:
    """The engine lanes behind ``get_native_artifact`` (see its docstring), for a
    pocket the caller has already read and authorized."""
    from pocketpaw_ee.sites import generator_client
    from pocketpaw_ee.sites.engines import has_native_edit_lane

    # NATIVE-EDIT engines only (not is_source_engine): this shadow-renders an ARMED
    # BUILD, so the engine has to be one the generator builds and arms — svelte, and
    # react since RX-2. Deliberately NOT widened to every source engine: an html
    # site's served artifact IS its source, so it is selected through its own srcdoc
    # and has no build to render here.
    engine = normalize_engine(pocket.get("engine"))
    if engine == "project":
        return await _project_draft_artifact(
            pocket_id=pocket_id,
            source=pocket.get("source"),
            store=_store or _default_artifact_store(),
            site_config=await _project_site_config(
                workspace_id, pocket_id, mint_key=_no_build_source(pocket.get("source"))
            ),
            _pool=_pool,
        )
    # ONE origin resolver for every armed hash (the view, the pre-warm, verify,
    # preview_site), so the agent's verify and the editor read the same render.
    resolved_origin = await resolve_armed_builder_origin(workspace_id, pocket_id, builder_origin)
    if engine == "html" and isinstance(pocket.get("source"), dict):
        return await _html_draft_artifact(
            pocket_id=pocket_id,
            source=pocket["source"],
            builder_origin=resolved_origin,
            store=_store or _default_artifact_store(),
            arm=_arm or generator_client.arm_html,
        )
    if not has_native_edit_lane(engine) or not isinstance(pocket.get("source"), dict):
        raise ValidationError(
            "pocket.no_native_edit_lane",
            "This Paw Site has no component build to render — native editing is "
            "available on svelte and react sites.",
        )
    source = pocket["source"]
    # theme rides the build on both engine tracks (mirrors publish_pocket); a svelte
    # pocket has no rippleSpec, so it resolves to {}.
    ripple_spec = pocket.get("rippleSpec") or {}
    theme = (ripple_spec.get("theme") if isinstance(ripple_spec, dict) else {}) or {}
    site_name = (pocket.get("name") or "").strip() or "Untitled site"

    # Arm the build: a NON-EMPTY builder_origin is what makes the generator stamp
    # data-uid + embed the manifest (``resolve_armed_builder_origin`` never answers "").
    origin = resolved_origin
    # MT-1: the site's own declaration that its client JS is load-bearing, resolved the
    # SAME way publish resolves it. It rides BOTH the hash and the build below — the hash
    # because the two variants are different HTML, the build because that is the bug: this
    # lane passed nothing and silently built the no-JS variant of a site that ships JS.
    keeps_client_bundle = _resolve_keeps_client_bundle(pocket)
    store = _store or _default_artifact_store()
    content_hash = _artifact_content_hash(
        source=source,
        theme=theme,
        builder_origin=origin,
        gen_version=generator_client.generator_version(),
        engine=engine,
        keeps_client_bundle=keeps_client_bundle,
    )
    # READ-THROUGH: a hit serves the prior render straight off disk — no queue, no
    # sandbox, no build. This is what makes a VIEW instant, and since SP-2 it is also
    # what keeps an editing session from billing a sandbox per keystroke.
    cached = store.read(pocket_id, content_hash)
    preview_url = preview_origin.existing_preview_url(store, pocket_id, content_hash)
    rebuild_stale = False
    if (
        cached is not None
        and preview_url is None
        and preview_origin.store_supports_preview(store)
        and preview_origin.preview_base_problem() is None
        and _claim_preview_retry(pocket_id, content_hash)
    ):
        # A cached render with no preview URL: either its files landed but the token
        # write failed (mint it now, no build), or it has no files (cached before the
        # preview origin existed, or the store refused them). Rebuild that at most
        # once per retry window; past it, serve the render with a null preview_url
        # instead of billing a sandbox on every view for files the store won't keep.
        preview_url = preview_origin.repair_preview_url(store, pocket_id, content_hash)
        if preview_url is None:
            # The rebuild must not replay that render's finished arq result.
            cached, rebuild_stale = None, True
    if cached is not None:
        body_html, css = cached
        return {
            "pocket_id": pocket_id,
            "body_html": body_html,
            "css": css,
            # A served render is not a build in any state. "none" is the same value
            # ``pocket_status`` gives a pocket that has never built, and it is what stops
            # a client badging a finished preview as mid-build.
            "build_status": "none",
            "build_reason": None,
            "build_job_id": None,
            "preview_url": preview_url,
        }

    # MISS: queue the armed build and hand back a handle. The job writes {body_html, css}
    # under this exact content hash when it lands, so the next call takes the branch above.
    # PP-4: an unmigrated legacy pocket cannot build; say which file, not "unavailable".
    _refuse_generator_owned_source(engine, source)
    try:
        enqueued = await _build_native_artifact(
            theme=theme,
            source=source,
            site_name=site_name,
            builder_origin=origin,
            pocket_id=pocket_id,
            content_hash=content_hash,
            engine=engine,
            keeps_client_bundle=keeps_client_bundle,
            rebuild_stale=rebuild_stale,
            _pool=_pool,
        )
    except Exception as exc:
        # A FAILED ENQUEUE MUST NOT READ AS A PENDING BUILD. Returning the pending shape
        # here would hand the client a job id nobody will ever run: it would poll a build
        # that does not exist, and the endpoint would report progress forever. An error
        # is recoverable — the user retries and gets a real queue slot.
        logger.exception("sites.preview: could not queue the preview build for %s", pocket_id)
        raise CloudError(
            503,
            "sites.preview_build_unavailable",
            "The preview build could not be queued. Try again in a moment.",
        ) from exc

    return {
        "pocket_id": pocket_id,
        # Empty rather than absent: the field is the same shape on both branches, so a
        # client reads one response type and decides on ``build_status``.
        "body_html": "",
        "css": "",
        "build_status": enqueued.status,
        "build_reason": enqueued.reason,
        "build_job_id": enqueued.job_id,
        "preview_url": None,
    }


async def _project_draft_artifact(
    *,
    pocket_id: str,
    source: Any,
    store: Any,
    site_config: dict[str, Any] | None = None,
    _pool: Any | None = None,
    _records: Any | None = None,
    trigger: str = "draft",
    force: bool = False,
) -> dict[str, Any]:
    """A ``project`` draft: served from its build when one finished for the current
    source, else built. ``trigger`` (``draft`` / ``agent``) is recorded on a build
    this call starts, for the builds list. ``force`` (an explicit build request) retries
    a stored infrastructure failure past the poll budget
    (``build_job.enqueue_preview_build``); ``build_previous_attempt`` on a ``failed``
    answer says that failure is an earlier attempt's, not retried. A no-build tree
    (``project_build.is_no_build``) builds right
    here, in-process, and answers ``built`` at once; anything else is queued in the
    sandbox preview lane (``project_build``). ``site_config`` is the site's paw.js
    config (:func:`_project_site_config`), applied to a build that starts now.

    The same response shape as every other engine plus ``preview_mode`` (``"full"``
    when the preview is the whole site, a draft Worker included; ``"static"`` when
    server routes do not run; ``"server_only"`` with a null ``preview_url`` when
    nothing can open; ``"published"`` with the live URL (or null) for the published
    content once its drafts were purged, without a rebuild; ``None`` until a build
    finished) and the engine's ``capabilities``. No arming: a project has no
    generator-owned anchors, so there is no builder origin in the hash.

    A sandbox draft is source-tagged only during an edit session
    (:func:`_project_draft_view`), so the job, record and preview may be the tagged
    view's; publish and the published view always key on the base hash."""
    from pocketpaw_ee.sites import build_job, project_build, verify_store
    from pocketpaw_ee.sites.engines import engine_capabilities

    capabilities = engine_capabilities("project")
    files_source = source if isinstance(source, dict) else None
    project_build.project_files(files_source)  # 422 on a tree that cannot build
    base_hash = project_build.project_content_hash(files_source or {})
    published, reopen_epoch = await _project_published_view(pocket_id, base_hash)
    records = _records if _records is not None else verify_store.default_verify_store()
    content_hash, tag_input = _project_draft_view(pocket_id, files_source, base_hash, records)
    job_id = build_job._preview_job_id(pocket_id, content_hash)
    if published is not None:
        # The live site IS this content and its drafts were purged on publish: show
        # the site, never rebuild a draft of it. An edit (a new hash) builds again.
        return {
            "pocket_id": pocket_id,
            "body_html": "",
            "css": "",
            "build_status": "none",
            "build_reason": None,
            "build_job_id": job_id,
            "preview_url": published or None,
            "preview_mode": project_build.PREVIEW_PUBLISHED,
            "capabilities": capabilities,
        }

    def _served(preview_url: str | None, mode: Any) -> dict[str, Any]:
        return {
            "pocket_id": pocket_id,
            "body_html": "",
            "css": "",
            "build_status": "none",
            "build_reason": None,
            "build_job_id": job_id,
            "preview_url": preview_url,
            "preview_mode": mode,
            "capabilities": capabilities,
        }

    record = project_build.read_build_record(records, pocket_id, job_id)
    rebuild_stale = False
    if record is not None and record.get("status") == project_build.STATUS_BUILT:
        server_only = record.get("preview_mode") == project_build.PREVIEW_SERVER_ONLY
        preview_url = (
            None
            if server_only
            else preview_origin.existing_preview_url(store, pocket_id, content_hash)
        )
        evicted = (
            not server_only
            and preview_url is None
            and preview_origin.store_supports_preview(store)
            and preview_origin.preview_base_problem() is None
        )
        # A record whose files the store evicted (or a publish purged) is rebuilt, at
        # most once per window.
        if not evicted or not _claim_preview_retry(pocket_id, content_hash, reopen_epoch):
            return _served(preview_url, record.get("preview_mode"))
        # arq still holds that build's success result under the same job id: free it,
        # or the enqueue is refused and the old result answers "built" with no files.
        rebuild_stale = True

    if project_build.is_no_build(files_source):
        built = await project_build.build_no_build_draft(
            pocket_id,
            content_hash,
            files_source,
            store=store,
            records=records,
            site_config=site_config,
            trigger=trigger,
        )
        ok = built["status"] == project_build.STATUS_BUILT
        return {
            "pocket_id": pocket_id,
            "body_html": "",
            "css": "",
            "build_status": "none" if ok else "failed",
            "build_reason": built["reason"],
            "build_job_id": built["job_id"],
            "preview_url": (
                preview_origin.existing_preview_url(store, pocket_id, content_hash) if ok else None
            ),
            "preview_mode": built["preview_mode"],
            "capabilities": capabilities,
        }

    generator_input: dict[str, Any] = {"source": files_source, **tag_input}
    if site_config:
        generator_input["siteConfig"] = site_config
    try:
        enqueued = await build_job.enqueue_preview_build(
            pocket_id=pocket_id,
            content_hash=content_hash,
            engine="project",
            generator_input=generator_input,
            force=force,
            rebuild_stale=rebuild_stale,
            _pool_override=_pool,
        )
    except Exception as exc:
        logger.exception("sites.project: could not queue the draft build for %s", pocket_id)
        raise CloudError(
            503,
            "sites.preview_build_unavailable",
            "The preview build could not be queued. Try again in a moment.",
        ) from exc
    if enqueued.status == project_build.STATUS_BUILT:
        # The id's job already finished. Answer from what it left: "built" with a null
        # preview_url reads as a build in flight with nothing queued. Only a
        # server_only build legitimately has no URL.
        done = project_build.read_build_record(records, pocket_id, enqueued.job_id) or {}
        mode = done.get("preview_mode")
        if mode == project_build.PREVIEW_SERVER_ONLY:
            return _served(None, mode)
        preview_url = preview_origin.existing_preview_url(store, pocket_id, content_hash)
        if preview_url is not None:
            return _served(preview_url, mode)
        return {
            **_served(None, None),
            "build_status": "failed",
            "build_reason": build_job.RUNG_ARTIFACT_MISSING,
        }
    if enqueued.status == "queued":
        project_build.write_build_record(
            records,
            pocket_id,
            project_build.new_record(
                enqueued.job_id, content_hash, "queued", reason=enqueued.reason, trigger=trigger
            ),
        )
    return {
        "pocket_id": pocket_id,
        "body_html": "",
        "css": "",
        "build_status": enqueued.status,
        "build_reason": enqueued.reason,
        "build_previous_attempt": enqueued.previous_attempt,
        "build_job_id": enqueued.job_id,
        "preview_url": None,
        "preview_mode": None,
        "capabilities": capabilities,
    }


def _project_draft_view(
    pocket_id: str, source: dict[str, Any] | None, base_hash: str, records: Any
) -> tuple[str, dict[str, Any]]:
    """``(view hash, extra build input)`` for a project draft. A tagged copy costs a
    second sandbox build, so a sandbox draft (``draft_tag_mode`` ``"source-tags"``) is
    tagged only while someone edits it (``project_build.edit_session_active``): the
    view is then ``tagged_view_hash(base)``, built tagged-only when the base already
    built (its bundle is stored) and both otherwise, the bundle filed under the base.
    Outside a session the base is the view, unless only a tagged build of the same
    source exists: that one is served rather than rebuilt (tags are preview-only).
    The no-build lane stamps in-process for free, so it is never gated. With the gate
    off (``project_build.lazy_source_tags``) every sandbox draft builds both copies
    under its base hash."""
    from pocketpaw_ee.sites import build_job, project_build

    if project_build.draft_tag_mode(source) != "source-tags":
        return base_hash, {}
    if not project_build.lazy_source_tags():
        return base_hash, {"sourceTags": "both"}

    def _built(content_hash: str) -> bool:
        job_id = build_job._preview_job_id(pocket_id, content_hash)
        record = project_build.read_build_record(records, pocket_id, job_id)
        return isinstance(record, dict) and record.get("status") == project_build.STATUS_BUILT

    tagged = project_build.tagged_view_hash(base_hash)
    base_built = _built(base_hash)
    if project_build.edit_session_active(records, pocket_id):
        mode = "only" if base_built else "both"
        return tagged, {"sourceTags": mode, "bundleHash": base_hash}
    if not base_built and _built(tagged):
        return tagged, {"sourceTags": "both", "bundleHash": base_hash}
    return base_hash, {}


def _no_build_source(source: Any) -> bool:
    """True for a no-build project tree, the lane that stages in-process."""
    from pocketpaw_ee.sites import project_build

    return project_build.is_no_build(source if isinstance(source, dict) else None)


async def _project_published_view(pocket_id: str, content_hash: str) -> tuple[str | None, str]:
    """``(published, reopen epoch)``. ``published`` is the published URL ("" when
    unknown) when ``content_hash`` is the pocket's published content and its drafts
    were purged, ``None`` otherwise (and always with ``PAW_SITES_DRAFT_WORKERS`` off).
    The epoch names the pocket's last open-draft ("" when none), so a new reopen gets
    its own preview retry. Never raises."""
    from pocketpaw_ee.sites import draft_worker

    if not draft_worker.enabled():
        return None, ""
    try:
        is_published, url, epoch = await draft_worker.draft_view(pocket_id, content_hash)
    except Exception:  # noqa: BLE001 - an unreadable registry builds a draft as before
        logger.warning("sites.draft: published view of %s unavailable", pocket_id, exc_info=True)
        return None, ""
    return ((url or "") if is_published else None), epoch


async def _project_site_config(
    workspace_id: str, pocket_id: str, *, mint_key: bool = False
) -> dict[str, Any] | None:
    """The generator ``siteConfig`` a project build tags its pages with paw.js from
    (the html engine's: capture base, site id, signed key, Turnstile sitekey), or
    ``None`` when the pocket has no Site doc or the doc has no signed key. Publish
    re-applies paw.js with the live identity, so a draft built without it still
    ships it. Never raises.

    ``create_draft_site`` seeds the key on every new draft, so a keyless doc is a
    draft minted before that seeding. ``mint_key`` (the no-build lane, which stages
    in-process and never hands the key to a sandbox) gives such a doc its key now,
    the same ``site_key_<token>`` publish would mint and later reuse. Queued sandbox
    builds pass ``False``: their key is scrubbed anyway (``build_job``)."""
    try:
        doc = await _canonical_site_doc(workspace_id, pocket_id)
        signed_key = getattr(doc, "signed_key", "") if doc is not None else ""
        if doc is not None and not signed_key and mint_key:
            signed_key = await _mint_missing_signed_key(doc)
    except Exception:  # noqa: BLE001 - a draft builds without paw.js rather than fail
        logger.warning("sites.project: site lookup for %s failed", pocket_id, exc_info=True)
        return None
    if not signed_key:
        return None
    turnstile = await _turnstile_build_kwargs(workspace_id, pocket_id)
    return _project_paw_config(str(doc.id), signed_key, turnstile.get("turnstile_site_key", ""))


async def _mint_missing_signed_key(doc: _SiteDoc) -> str:
    """Give a keyless Site doc its public embed key and return the stored key.
    Compare-and-set on ``signed_key == ""``, so two concurrent previews agree on one
    key and an existing key is never replaced (rotation stays ``rotate_signed_key``'s
    job)."""
    coll = _SiteDoc.get_pymongo_collection()
    await coll.update_one(
        {"_id": doc.id, "workspace": doc.workspace, "signed_key": {"$in": ["", None]}},
        {"$set": {"signed_key": f"site_key_{secrets.token_urlsafe(24)}"}},
    )
    stored = await coll.find_one({"_id": doc.id, "workspace": doc.workspace}, {"signed_key": 1})
    return str((stored or {}).get("signed_key") or "")


def _project_paw_config(site_id: str, signed_key: str, turnstile_site_key: str) -> dict[str, Any]:
    config: dict[str, Any] = {
        "siteId": site_id,
        "captureApiBase": _capture_base(),
        "captureSignedKey": signed_key,
    }
    if turnstile_site_key:
        config["turnstileSiteKey"] = turnstile_site_key
    return config


async def project_latest_build(
    *, workspace_id: str, user_id: str, pocket_id: str, _records: Any | None = None
) -> dict[str, Any]:
    """The pocket's newest project build (no log): job id, status, rung,
    ``preview_mode``, and whether it built the pocket's CURRENT source. Raises the
    pockets service's 404 / 403 for a pocket the caller cannot reach, 422 for a
    non-project pocket, and 404 when the pocket has never built."""
    from pocketpaw_ee.sites import project_build, verify_store

    pocket = await _project_pocket(workspace_id, user_id, pocket_id)
    records = _records if _records is not None else verify_store.default_verify_store()
    latest = project_build.read_latest_build(records, pocket_id)
    if not latest or not latest.get("job_id"):
        raise NotFound("site_build", pocket_id)
    source = pocket.get("source") if isinstance(pocket.get("source"), dict) else {}
    base_hash = project_build.project_content_hash(source)
    current = {base_hash, project_build.tagged_view_hash(base_hash)}
    return {
        "pocket_id": pocket_id,
        "job_id": latest.get("job_id"),
        "status": latest.get("status") or "queued",
        "reason": latest.get("reason"),
        "preview_mode": latest.get("preview_mode"),
        "framework": latest.get("framework"),
        "updated_at": latest.get("updated_at"),
        "current": latest.get("content_hash") in current,
    }


async def project_builds(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    limit: int = 20,
    offset: int = 0,
    _records: Any | None = None,
) -> dict[str, Any]:
    """The pocket's recent project builds, newest first, ``limit`` from ``offset``:
    ``{pocket_id, builds, total, limit, offset}``. Each build carries ``job_id``,
    ``status``, ``reason``, ``trigger``, ``content_hash``, ``started_at``,
    ``finished_at`` and ``updated_at``; never its log (the log route has that). Same
    access and scoping as :func:`project_latest_build`; a pocket that never built is
    an empty page, not a 404."""
    from pocketpaw_ee.sites import project_build, verify_store

    await _project_pocket(workspace_id, user_id, pocket_id)
    records = _records if _records is not None else verify_store.default_verify_store()
    builds = [
        b
        for b in project_build.read_build_history(records, pocket_id)
        if project_build.job_belongs_to(str(b.get("job_id")), pocket_id)
    ]
    return {
        "pocket_id": pocket_id,
        "builds": builds[offset : offset + limit],
        "total": len(builds),
        "limit": limit,
        "offset": offset,
    }


async def project_build_log(
    *, workspace_id: str, user_id: str, pocket_id: str, job_id: str, _records: Any | None = None
) -> dict[str, Any]:
    """One project build's persisted log (already redacted and capped by the worker).
    A job id that is not this pocket's is a 404, the same answer as a missing one."""
    from pocketpaw_ee.sites import project_build, verify_store

    await _project_pocket(workspace_id, user_id, pocket_id)
    if not project_build.job_belongs_to(job_id, pocket_id):
        raise NotFound("site_build", job_id)
    records = _records if _records is not None else verify_store.default_verify_store()
    record = project_build.read_build_record(records, pocket_id, job_id)
    if record is None:
        raise NotFound("site_build", job_id)
    return {
        "pocket_id": pocket_id,
        "job_id": job_id,
        "status": record.get("status") or "queued",
        "reason": record.get("reason"),
        "log": record.get("log") or "",
        "log_truncated": bool(record.get("log_truncated")),
        "preview_mode": record.get("preview_mode"),
        "updated_at": record.get("updated_at"),
    }


async def _project_pocket(workspace_id: str, user_id: str, pocket_id: str) -> dict[str, Any]:
    """The pocket, if it is a project the caller may read in THIS workspace: the
    pockets service's read rule (owner / team / shared / workspace-visible) plus the
    tenant check that rule leaves to its caller. Another workspace's pocket is a 404."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.sites.engines import build_requires_sandbox

    pocket = await pockets_service.get(pocket_id, user_id)
    if pocket.get("workspace") != workspace_id:
        raise NotFound("pocket", pocket_id)
    if not build_requires_sandbox(pocket.get("engine")):
        raise ValidationError(
            "sites.not_a_project", "Only a project site has project files and build logs."
        )
    return pocket


async def project_pocket(*, workspace_id: str, user_id: str, pocket_id: str) -> dict[str, Any]:
    """The project pocket the caller may read in this workspace (the agent's project
    tools read it here). 404 for another workspace's pocket, 422 for any other engine."""
    return await _project_pocket(workspace_id, user_id, pocket_id)


async def queue_project_build(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    _pool: Any | None = None,
    trigger: str = "draft",
    force: bool = False,
) -> dict[str, Any]:
    """Queue the draft build of a project pocket's CURRENT source, the same lane the
    preview opens (a finished build for this source is returned, not rebuilt). Returns
    the native-artifact shape: ``build_status``, ``build_job_id``, ``preview_url``,
    ``preview_mode``. ``trigger`` names who asked (``draft`` / ``agent``). ``force`` only
    for an explicit build request (``run_site_build``), never a write's verification."""
    pocket = await _project_pocket(workspace_id, user_id, pocket_id)
    return await _project_draft_artifact(
        pocket_id=pocket_id,
        source=pocket.get("source"),
        store=_default_artifact_store(),
        site_config=await _project_site_config(
            workspace_id, pocket_id, mint_key=_no_build_source(pocket.get("source"))
        ),
        _pool=_pool,
        trigger=trigger,
        force=force,
    )


async def project_site_plan(*, workspace_id: str, pocket_id: str) -> tuple[str | None, str | None]:
    """``(plan_tier, subscription_status)`` of the pocket's Site doc, ``(None, None)``
    before one exists. The recipe plan gate reads it through the same
    ``entitlements`` predicates the binding provisioner uses."""
    doc = await _latest_site_for_pocket(workspace_id, pocket_id)
    if doc is None:
        return None, None
    return getattr(doc, "plan_tier", None), getattr(doc, "subscription_status", None)


#: (pocket, content hash, reopen epoch) -> monotonic time of the last attempt to give
#: a draft a preview URL it lacked (a rebuild, or an html re-materialize). Per process,
#: bounded. The epoch (``draft_worker.draft_view``) changes on every open-draft, so a
#: publish that purged the files and a new reopen are retried even inside the window.
_preview_retry_at: OrderedDict[tuple[str, str, str], float] = OrderedDict()
_PREVIEW_RETRY_WINDOW = 600.0
_PREVIEW_RETRY_ENTRIES = 4096


def _claim_preview_retry(pocket_id: str, content_hash: str, epoch: str = "") -> bool:
    """True (and the window starts) when this draft may try again to get a preview
    URL; False while a previous attempt is inside ``_PREVIEW_RETRY_WINDOW``."""
    key, now = (pocket_id, content_hash, epoch), time.monotonic()
    last = _preview_retry_at.get(key)
    if last is not None and now - last < _PREVIEW_RETRY_WINDOW:
        return False
    _preview_retry_at[key] = now
    _preview_retry_at.move_to_end(key)
    while len(_preview_retry_at) > _PREVIEW_RETRY_ENTRIES:
        _preview_retry_at.popitem(last=False)
    return True


#: Bump when the html draft materialization changes (import map, bridge, layout), so
#: drafts re-materialize under a new content hash and a new preview URL.
_HTML_PREVIEW_VERSION = "html-preview-2"


async def _html_draft_artifact(
    *,
    pocket_id: str,
    source: dict[str, Any],
    builder_origin: str,
    store: Any,
    arm: Any,
) -> dict[str, Any]:
    """An html draft on the preview origin: no build, no sandbox. The source files are
    materialized once per (source, builder origin) hash and served from there."""
    content_hash = _artifact_content_hash(
        source=source,
        theme={},
        builder_origin=builder_origin,
        gen_version=_HTML_PREVIEW_VERSION,
        engine="html",
    )
    preview_url = preview_origin.existing_preview_url(store, pocket_id, content_hash)
    if (
        preview_url is None
        and preview_origin.store_supports_preview(store)
        and preview_origin.preview_base_problem() is None
        and _claim_preview_retry(pocket_id, content_hash)
    ):
        # Bounded like the built lane: a store that refuses or fails the write is not
        # re-materialized (an arm-html run) on every view.
        files = await preview_origin.materialize_html_draft(source, builder_origin, arm=arm)
        preview_url = preview_origin.publish_draft(
            store, pocket_id, content_hash, preview_origin.pack_files(files)
        )
    return {
        "pocket_id": pocket_id,
        "body_html": "",
        "css": "",
        "build_status": "none",
        "build_reason": None,
        "build_job_id": None,
        "preview_url": preview_url,
    }


@dataclass(frozen=True)
class SvelteEditResult:
    """What :func:`edit_svelte_component` returns (PP-2)."""

    site: Any
    unreferenced: bool
    verification: dict[str, Any]


class EditVerificationFailed(SmokeGateFailed):
    """A svelte edit failed its STATIC verification and was rolled back (PP-2).

    A ``SmokeGateFailed`` so every caller that treated "the edit did not pass its gate"
    as a rollback keeps doing so; ``verdict`` is the full §5 verification for the agent.
    """

    def __init__(self, verdict: dict[str, Any]) -> None:
        super().__init__("the edit failed verification")
        self.verdict = verdict


def edit_verdict_requires_rollback(verdict: dict[str, Any]) -> bool:
    """True when the STATIC layer failed — the only failure an edit learns of before it
    returns. The sandbox build runs after the edit has answered, so a build failure is
    reported on the agent's next tool result (``previous_verification``) and fixed
    with a follow-up edit, never rolled back behind the agent's back."""
    for layer in verdict.get("layers") or []:
        if layer.get("name") == "static" and layer.get("status") == "failed":
            return True
    return False


async def _default_edit_verifier(
    *, workspace_id: str, user_id: str, pocket_id: str
) -> dict[str, Any]:
    from pocketpaw_ee.sites import verify

    return await verify.verify_edit(workspace_id=workspace_id, user_id=user_id, pocket_id=pocket_id)


async def edit_svelte_component(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    component_path: str,
    new_source: str | None = None,
    edits: list[dict[str, str]] | None = None,
    create: bool = False,
    name: str = "",
    _verify: Callable[..., Any] | None = None,
) -> SvelteEditResult:
    """Rewrite ONE component of a svelte Paw Site pocket and VERIFY the draft.

    READ THIS before the older paragraphs below. The edit no longer runs a local
    preview build. It persists the file, then runs ``verify.verify_edit``: the STATIC
    check synchronously (about a second) and the build + browser layers enqueued in the
    Daytona preview lane, not waited on. Then:
      * static ``failed`` → the file is rolled back and :class:`EditVerificationFailed`
        (a ``SmokeGateFailed``) carries the verdict;
      * anything else → the edit STAYS staged and the verdict says so (``pending`` with
        the sandbox ``job_id``, or a cached / already-built verdict). A build or browser
        failure found later reaches the agent on its next tool result;
      * a ``create`` nothing references yet is a half step: verification is skipped
        (``verify.half_step_verdict``) and the wiring edit verifies the whole site.
    Returns :class:`SvelteEditResult` ``(site, unreferenced, verification)``; ``site``
    is the pocket's existing Site row (or None) — no preview deploy is minted any more,
    so there is no preview URL. ``_verify`` substitutes the verifier (tests). ``name``
    is accepted for compatibility and unused. Where the paragraphs below speak of a
    "republish", "smoke gate" or "builder origin", read "verification".

    The chat-agent entry point for a targeted component edit. The edit can be
    expressed two ways (exactly one is required):

      * ``edits`` (PREFERRED for small changes, P3) — a list of search/replace
        blocks ``[{old_string, new_string}, ...]`` the agent emits INSTEAD of the
        whole file. This reads the pocket's CURRENT ``component_path`` source,
        applies the blocks via ``apply_edits`` (each ``old_string`` must match
        exactly once), and uses the COMPUTED new source. The agent sends only the
        diff — the dominant token / latency saving over a full rewrite.
      * ``new_source`` (full rewrite, the SE-2 fallback) — the whole new file
        contents; used as-is. Reserve this for large rewrites, and it is the ONLY
        form accepted with ``create=True`` (there is nothing to diff against a file
        that does not exist yet).

    Either way the resolved new source replaces the file at ``component_path`` in
    the pocket's svelte ``source`` map and the site is republished. The Pocket
    write is owned by the pockets service (``set_svelte_source_file`` — entity
    isolation); this function only orchestrates resolve → persist → republish.

    ``create=True`` (SC-1) mints a NEW path instead of editing an existing one. It
    exists because "add an about page" needs new FILES — on this track two, since a
    SvelteKit route is ``+page.svelte`` plus the ``+page.ts`` carrying its own
    ``prerender`` flag (the root page's flag is page-level and does not cascade) —
    plus an edit to a nav component to link it. Without it the agent could not add a
    page at all, and the react (RX-3) and html (HE-10) lanes both grew the same flag
    for the same reason; svelte shipped first and was the last to get it. It INVERTS
    the existence check rather than relaxing it: ``create=False`` requires the path
    to exist (a typo is never a silent create), ``create=True`` requires it not to
    (an accidental overwrite of a real component is worse than a rejected call).

    The path guard is load-bearing, not hygiene, and it is NEW with ``create``:
    while this lane could only overwrite keys that already existed, every writable
    path had been vetted when ``create_svelte_site`` landed the map. A minted path
    has not been, and a reserved one does not merely fail — it fails in the worst
    place. ``svelte-scaffold.ts`` THROWS on a generator-owned path at materialize
    time, which is not a ``SmokeGateFailed``, so it would slip past the rollback
    below and leave the pocket permanently carrying source that every future publish
    chokes on. :func:`pocketpaw_ee.sites.svelte_paths.svelte_path_rejection` is
    therefore checked BEFORE the pocket is even read.

    Safety contract — a broken edit must leave NEITHER a broken deploy NOR stale
    source on the pocket:
      1. persist the new component source (the pockets service validates the
         pocket is a svelte site and that ``component_path`` exists, raising
         ValidationError / NotFound otherwise — propagated to the caller);
      2. republish via ``publish_pocket`` (regenerate + smoke-gate + redeploy);
      3. if the republish raises ``SmokeGateFailed`` (the workerd smoke render
         rejects the edited site), ROLL BACK the persisted source to its prior
         contents and re-raise. ``publish`` smoke-gates BEFORE it deploys, so the
         prior live deploy is already untouched; the rollback keeps the stored
         source matching that last-good deploy so a later publish is not broken.

    SE-2b: the republish recovers the ``builder_origin`` stored on the pocket's
    current Site doc and re-applies it, so an EDITABLE site stays editable after
    an edit (and a non-editable one stays non-editable — there is no origin to
    re-apply). Without this, a republish would publish a fresh non-editable site
    and strip the edit-bridge SE-1 gates on ``builderOrigin``.

    The generator / Cloudflare / bundle-reader / local-deploy seams forward
    straight to ``publish_pocket`` so the path is unit-testable without
    Bun / workerd / Cloudflare.

    PP-1 had a seam here for pockets with author packages (persist, no build); PP-2
    replaced it with the verify pipeline for every pocket, as described at the top.
    """
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    # P3 — resolve the edit shape to a single ``new_source`` string. Exactly one of
    # ``edits`` (targeted diff) / ``new_source`` (full rewrite) must be supplied.
    if (edits is None) == (new_source is None):
        raise ValidationError(
            "site_edit.invalid_args",
            "edit_svelte_component requires exactly one of `edits` (a targeted "
            "search/replace diff) or `new_source` (a full file rewrite).",
        )
    if create and new_source is None:
        raise ValidationError(
            "site_edit.create_needs_source",
            "Creating a new svelte file needs `new_source` — the full contents of "
            "the new component or route. There is nothing for `edits` to search "
            "against in a file that does not exist yet.",
        )

    # The path guard. FIRST, before the pocket is even read: a call that names a
    # generator-owned path is rejected on the path alone, so no amount of pocket
    # state can make it land. See the docstring for why a reserved path is worse
    # here than a rejected one — the scaffold's throw is not a SmokeGateFailed and
    # would escape the rollback below.
    if (reason := svelte_path_rejection(component_path)) is not None:
        code = (
            "site_edit.reserved_path"
            if is_reserved_svelte_path(component_path)
            else "site_edit.path_outside_source"
        )
        raise ValidationError(code, reason)

    # Read the pocket's CURRENT source map. The read goes through the pockets
    # service's PUBLIC ``get`` (wire dict — entity isolation; it raises
    # NotFound/Forbidden itself) so everything below runs against the source of
    # truth. Unconditional since SC-1: the ``edits`` branch needs the file to diff
    # against, and the ``create`` branch needs the map to answer the reachability
    # question at the end.
    pocket = await pockets_service.get(pocket_id, user_id)
    # KEPT svelte-specific (not is_source_engine): edits a single named SvelteKit
    # component by ``component_path`` and persists via ``set_svelte_source_file``.
    # html has no per-component model — it edits by uid splice (HE-9), not here.
    if (pocket.get("engine") or "ripple") != "svelte" or not isinstance(pocket.get("source"), dict):
        raise ValidationError(
            "pocket.not_svelte_site",
            "This pocket is not a svelte Paw Site — it has no component source map to edit.",
        )
    source_map = pocket["source"]
    # The MISSING-path half of the inversion is enforced here as well as at the
    # write, because the ``edits`` branch below indexes the map: without it a typo'd
    # path is a KeyError instead of the NotFound the caller has to relay. The
    # EXISTING-path half (``create`` onto a live component) is NOT duplicated —
    # nothing here reads the file on the create path, so the write chokepoint in the
    # pockets service owns that rule for every caller.
    if not create and component_path not in source_map:
        raise NotFound("site_component", component_path)
    if edits is not None:
        # apply_edits raises ValidationError (clear, retry-able) on any match-count
        # violation, BEFORE anything is persisted or rebuilt.
        new_source = apply_edits(source_map[component_path], edits)

    # 1. Persist the edit (pockets service owns the Pocket write + validation).
    #    ``previous_source`` is the file's prior contents, held for rollback — None
    #    on a create, where the rollback removes the key instead.
    assert new_source is not None  # narrowing: the arg checks above guarantee it
    _wire, previous_source = await pockets_service.set_svelte_source_file(
        pocket_id,
        user_id,
        component_path=component_path,
        new_source=new_source,
        create=create,
    )

    # 2. VERIFY the edited draft (PP-2). This replaced the local preview build
    #    (``publish(preview=True)`` → ``GeneratorClient`` → ``bun install`` on the API
    #    host) for EVERY svelte pocket, not only the ones with packages: the API image
    #    has no business installing anything, and the old path built twice per edit
    #    (locally, then again in the Daytona pre-warm). The verify pipeline's build IS
    #    the pre-warm — it rides the preview lane under the same content hash — so the
    #    editor's next view is a cache hit off the same sandbox.
    # Does anything reach the file we just wrote? (See the comment at the return.)
    # Computed BEFORE verifying: an unreferenced create is a half step, and verifying
    # it would spend a sandbox on a render that changes again with the wiring edit.
    unreferenced = create and not svelte_path_is_referenced(
        {**source_map, component_path: new_source}, component_path
    )
    if unreferenced:
        from pocketpaw_ee.sites.verify import half_step_verdict

        site = await _latest_site_for_pocket(workspace_id, pocket_id)
        return SvelteEditResult(site=site, unreferenced=True, verification=half_step_verdict())

    verifier = _verify or _default_edit_verifier
    try:
        verdict = await verifier(workspace_id=workspace_id, user_id=user_id, pocket_id=pocket_id)
    except Exception:  # noqa: BLE001 — a verify that could not run is not a bad edit
        logger.warning("sites.edit: verification raised for pocket %s", pocket_id, exc_info=True)
        from pocketpaw_ee.sites.verify import unverifiable

        verdict = unverifiable("verify_unavailable")

    # 3. ROLL BACK when the STATIC layer failed: the author's code does not compile, so
    #    the draft keeps its last-good contents and the caller gets the errors to fix.
    #    Build and browser failures arrive after this call returned (the sandbox runs in
    #    the background), so they are REPORTED on the agent's next tool result and fixed
    #    with a follow-up edit; silently undoing an edit the agent already moved past
    #    would leave it reasoning about source that is no longer there.
    if edit_verdict_requires_rollback(verdict):
        if create:
            # A create has no prior contents to restore. Writing ``""`` back would
            # leave the pocket carrying an empty file at a real route — a blank page
            # the next publish still has to serve, which is the state this rollback
            # exists to prevent rather than a recovery from it. Remove the key so the
            # map returns to precisely what it was before the create.
            await pockets_service.remove_svelte_source_file(
                pocket_id,
                user_id,
                component_path=component_path,
            )
        else:
            await pockets_service.set_svelte_source_file(
                pocket_id,
                user_id,
                component_path=component_path,
                new_source=previous_source or "",
            )
        raise EditVerificationFailed(verdict)

    # Does anything reach the file we just wrote? A create is HALF of adding a page
    # — the other half is the nav/footer edit that links it — and a create that
    # landed call 1 and never got call 2 would otherwise return a flat success for a
    # page no visitor can navigate to. The react and html lanes each learned this
    # from a real orphan-create incident; svelte gets the answer from the start.
    #
    # Scoped to ``create`` deliberately. An ordinary edit touches a file that is
    # already part of the site, and re-litigating its wiring on every headline change
    # is noise on the common path — which is how the signal on the rare path gets
    # skimmed. The map scanned is the POST-write one (computed above, before verify).
    site = await _latest_site_for_pocket(workspace_id, pocket_id)
    return SvelteEditResult(site=site, unreferenced=unreferenced, verification=verdict)


async def edit_react_component(
    *,
    user_id: str,
    pocket_id: str,
    component_path: str,
    new_source: str | None = None,
    edits: list[dict[str, str]] | None = None,
    create: bool = False,
    _pockets: Any = None,
) -> dict[str, Any]:
    """Write ONE file of a react Paw Site pocket and leave it as a reviewable DRAFT.

    The chat-agent entry point for a targeted react edit (RX-3). Before this
    existed the react track had no edit path: ``edit_svelte_component`` rejects a
    react pocket, so the agent's only move on "shorten the hero headline" was a
    second ``create_react_site`` — a SECOND site pocket instead of a change to the
    one the user is looking at.

    The edit is expressed one of two ways (exactly one is required), the same
    contract ``edit_svelte_component`` uses so the agent's instinct transfers:

      * ``edits`` — a list of ``[{old_string, new_string}, ...]`` search/replace
        blocks applied to the file's CURRENT contents via the shared
        :func:`apply_edits`, which requires each ``old_string`` to match exactly
        once and raises a clear, retry-able ``ValidationError`` otherwise. PREFERRED
        for small changes: the agent emits only the diff.
      * ``new_source`` — the FULL new file contents, used as-is. For large rewrites,
        and the ONLY form accepted with ``create=True`` (there is nothing to diff
        against a file that does not exist yet).

    ``create=True`` mints a NEW path instead of editing an existing one. It exists
    because "add a testimonials section" needs a new component file PLUS an edit to
    ``src/App.tsx``, and without it the agent cannot add a section at all. It
    INVERTS the existence check rather than relaxing it — ``create=False`` requires
    the path to exist (a typo is never a silent create), ``create=True`` requires it
    NOT to (an accidental overwrite of a real component is worse than a rejected
    call).

    **DRAFT-ONLY. This does NOT republish and does NOT enqueue a build**, and that
    is a deliberate departure from ``edit_svelte_component``, which republishes and
    rolls the source back when the workerd smoke gate rejects the edit. That
    contract cannot transfer: ``build_runs_async("react")`` is True, so a react
    publish ENQUEUES a Daytona build and returns before any build outcome exists —
    there is nothing synchronous to roll back from, and a rollback fired on an
    enqueue-success would revert a good edit. So persisting the edited draft IS the
    whole job, the same shape ``apply_leaf_edits`` already documents. Publishing
    stays the user's call (what ``pocketpaw-create-react-site`` STEP 4 promises).
    A future reader looking at this and reaching for the missing republish should
    read this paragraph first.

    The path guard is load-bearing, not hygiene. ``create_react_site`` refuses
    generator-owned paths, and an edit that did not would be a way around that
    allowlist: ``edit_react_component(component_path="package.json", create=True)``
    writes the dependency manifest, defeating the generator's dependency allowlist
    and with it the supply-chain release-age floor the manifest is what enforces.
    Both guards call the SAME
    :func:`pocketpaw_ee.sites.react_paths.react_path_rejection` — normalized, so
    ``./package.json`` and ``src/paw/../paw/entry.tsx`` cannot spell their way past
    it — and it also requires the resolved path to land under ``src/`` or
    ``public/``.

    Raises, all BEFORE anything is written:
      * ``ValidationError("site_edit.invalid_args")`` — not exactly one of
        ``edits`` / ``new_source``;
      * ``ValidationError("site_edit.create_needs_source")`` — ``create=True``
        without ``new_source``;
      * ``ValidationError("site_edit.reserved_path")`` — a generator-owned path;
      * ``ValidationError("site_edit.path_outside_source")`` — outside
        ``src/`` / ``public/``;
      * ``ValidationError("pocket.not_react_site")`` — not a react site pocket;
      * ``NotFound("site_component")`` — ``create=False`` and the path is absent;
      * ``ValidationError("pocket.react_component_exists")`` — ``create=True`` and
        the path is present;
      * whatever :func:`apply_edits` raises on a 0-match / ambiguous ``old_string``.

    ``_pockets`` is an injectable seam for the pockets service so the orchestration
    is unit-testable with no Bun / workerd / Cloudflare in sight — there is nothing
    else to inject, because there is no build.

    Takes NO ``workspace_id``, unlike its siblings: tenancy is resolved by the
    pockets service off ``user_id`` (its public ``get`` raises Forbidden itself), and
    ``edit_svelte_component`` only needs the workspace to look up the Site doc whose
    builder origin its republish must re-apply — a republish this lane does not do.

    Returns ``{pocket_id, component_path, created, unreferenced}``. ``unreferenced``
    is the advisory half of the two-call contract: True when this call CREATED a
    file that no other file in the map imports (or, under ``public/``, that no file
    references by URL), which means the page renders nothing new until the caller's
    next edit wires it in. It is never True for a plain edit, and it never blocks —
    call 1 of two is unreferenced by definition, so refusing it would close the only
    lane that can add a section at all.
    """
    if _pockets is not None:
        pockets_service = _pockets
    else:
        from pocketpaw_ee.cloud.pockets import service as pockets_service  # type: ignore[no-redef]

    # Exactly one of the two edit shapes (mirrors edit_svelte_component).
    if (edits is None) == (new_source is None):
        raise ValidationError(
            "site_edit.invalid_args",
            "edit_react_component requires exactly one of `edits` (a targeted "
            "search/replace diff) or `new_source` (a full file rewrite).",
        )
    if create and new_source is None:
        raise ValidationError(
            "site_edit.create_needs_source",
            "Creating a new component needs `new_source` — the full contents of the "
            "new file. There is nothing for `edits` to search against.",
        )

    # The reserved-path guard. FIRST, before the pocket is even read: a call that
    # names a generator-owned path is rejected on the path alone, so no amount of
    # pocket state can make it land.
    if (reason := react_path_rejection(component_path)) is not None:
        code = (
            "site_edit.reserved_path"
            if is_reserved_react_path(component_path)
            else "site_edit.path_outside_source"
        )
        raise ValidationError(code, reason)

    # The pockets service's PUBLIC get raises NotFound / Forbidden itself (entity
    # isolation) — a missing / cross-tenant pocket surfaces as 404 / 403.
    pocket = await pockets_service.get(pocket_id, user_id)
    if (pocket.get("engine") or "ripple") != "react" or not isinstance(pocket.get("source"), dict):
        raise ValidationError(
            "pocket.not_react_site",
            "This pocket is not a react Paw Site — it has no component source map to edit.",
        )
    source_map = pocket["source"]
    # The MISSING-path half of the inversion is enforced here as well as at the write,
    # because the ``edits`` branch below indexes the map: without it a typo'd path is a
    # KeyError instead of the NotFound the caller has to relay. The EXISTING-path half
    # (``create`` onto a live component) is deliberately NOT duplicated — nothing here
    # reads the file on the create path, so the check would only be a second copy of a
    # rule the write chokepoint already owns for every caller. Proven rather than
    # assumed: with the duplicate present, the mutation that deleted it ESCAPED, because
    # the chokepoint caught the write anyway.
    if not create and component_path not in source_map:
        raise NotFound("site_component", component_path)

    if edits is not None:
        # apply_edits raises ValidationError (clear, retry-able) on any match-count
        # violation, BEFORE anything is persisted.
        new_source = apply_edits(source_map[component_path], edits)

    assert new_source is not None  # narrowing: the arg checks above guarantee it
    await pockets_service.set_react_source_file(
        pocket_id,
        user_id,
        component_path=component_path,
        new_source=new_source,
        create=create,
    )

    # Does anything reach the file we just wrote? A create is HALF of adding a
    # section — the other half is the ``src/App.tsx`` edit that imports and renders
    # it — and until 2026-09-01 nothing connected the two. A create that landed call
    # 1 and never got call 2 returned a flat success for a file the bundle does not
    # contain, so the caller had no way to tell "added" from "added and reachable"
    # and reported the work as done over a page that never changed.
    #
    # Scoped to ``create`` deliberately. An ordinary edit touches a file that is
    # already part of the site, and re-litigating its wiring on every headline change
    # is noise on the common path — which is how the signal on the rare path gets
    # skimmed. The map scanned is the POST-write one: the write sets exactly this one
    # key, so re-reading the pocket to learn what we just sent it would be a round
    # trip for an answer we already hold.
    unreferenced = create and not react_path_is_referenced(
        {**source_map, component_path: new_source}, component_path
    )

    # NO publish, NO enqueue, NO native pre-warm. The pre-warm serves the svelte
    # native editor's shadow-render, which reads a SvelteKit build; react has no
    # such artifact, so warming one here would build a site nothing reads.
    return {
        "pocket_id": pocket_id,
        "component_path": component_path,
        "created": create,
        "unreferenced": unreferenced,
    }


async def edit_html_file(
    *,
    user_id: str,
    pocket_id: str,
    file_path: str,
    new_source: str | None = None,
    edits: list[dict[str, str]] | None = None,
    create: bool = False,
    _pockets: Any = None,
) -> dict[str, Any]:
    """Write ONE file of an html Paw Site pocket and leave it as a reviewable DRAFT.

    The chat-agent entry point for a targeted html edit (HE-10), and the third and
    last engine to get one. Before this the html track had NO chat edit path at
    all: ``edit_svelte_component`` raises ``pocket.not_svelte_site`` on an html
    pocket and ``edit_react_component`` raises ``pocket.not_react_site``, so the
    agent's only move on "change the phone number in the footer" was a second
    ``create_html_site`` — a SECOND site pocket, at a second URL, instead of a
    change to the one the user is looking at. That is the exact hole RX-3 closed
    for react, reopened one engine over.

    **This is a FILE edit, not a component edit, and the name says so.** svelte and
    react both have a component model, so their tools take a ``component_path``. An
    html site has none: ``html-scaffold.ts`` writes the author's map verbatim into
    the directory the edge serves, so what exists is files — ``index.html``,
    ``css/site.css``, ``about/index.html``. Calling the parameter
    ``component_path`` here would have been consistency bought by lying about the
    content model.

    The edit is expressed one of two ways (exactly one is required), the same
    contract both siblings use so the agent's instinct transfers:

      * ``edits`` — a list of ``[{old_string, new_string}, ...]`` search/replace
        blocks applied to the file's CURRENT contents via the shared
        :func:`apply_edits`, which requires each ``old_string`` to match exactly
        once and raises a clear, retry-able ``ValidationError`` otherwise. PREFERRED
        for small changes: the agent emits only the diff. On this track that saving
        is at its largest — an html page is one flat document with no component
        decomposition, so a "full rewrite" means re-emitting the entire site page.
      * ``new_source`` — the FULL new file contents, used as-is. For large rewrites,
        and the ONLY form accepted with ``create=True`` (there is nothing to diff
        against a file that does not exist yet).

    ``create=True`` mints a NEW path instead of editing an existing one — "add an
    about page" needs ``about.html`` PLUS a link from ``index.html``. It INVERTS the
    existence check rather than relaxing it (``create=False`` requires the path to
    exist, ``create=True`` requires it not to), so exactly one of the two mistakes
    is impossible in each mode.

    **DRAFT-ONLY. This does NOT republish**, matching ``edit_react_component`` and
    ``apply_leaf_edits`` rather than ``edit_svelte_component``. The svelte tool
    republishes because it has a workerd smoke gate to catch a broken edit and a
    rollback to run when the gate fires. html has NEITHER: ``needs_node_build``
    is False for html, so there is no build, no smoke render, and nothing that can
    reject an edit before it deploys. A republish here would therefore push
    unvalidated markup straight to a live customer site with no gate in between —
    strictly worse than leaving it as a draft the user publishes deliberately. So
    persisting the edited draft IS the whole job, and publishing stays the user's
    call. A future reader looking at this and reaching for the missing republish
    should read this paragraph first.

    The path guard is load-bearing, not hygiene, and it is html's own — see
    :mod:`pocketpaw_ee.sites.html_paths` for why react's rules could not be reused
    (an html site's files legitimately live at the project ROOT, which react's
    ``src/``-or-``public/`` rule would reject outright). Two rejections: a path that
    escapes the site directory, and the generator-owned ``_paw/`` namespace, where
    ``_paw/edit-manifest.json`` maps each editable element to a byte range. An
    author who could shadow that manifest would not break anything loudly — the
    next NATIVE editor edit would splice at wrong offsets, landing mid-tag.

    Raises, all BEFORE anything is written:
      * ``ValidationError("site_edit.invalid_args")`` — not exactly one of
        ``edits`` / ``new_source``;
      * ``ValidationError("site_edit.create_needs_source")`` — ``create=True``
        without ``new_source``;
      * ``ValidationError("site_edit.reserved_path")`` — the ``_paw/`` namespace;
      * ``ValidationError("site_edit.path_outside_source")`` — escapes the site dir;
      * ``ValidationError("pocket.not_html_site")`` — not an html site pocket;
      * ``NotFound("site_component")`` — ``create=False`` and the path is absent;
      * ``ValidationError("pocket.html_file_exists")`` — ``create=True`` and the
        path is present;
      * whatever :func:`apply_edits` raises on a 0-match / ambiguous ``old_string``.

    ``_pockets`` is an injectable seam for the pockets service so the orchestration
    is unit-testable with no Bun / Cloudflare in sight — there is nothing else to
    inject, because there is no build.

    Takes NO ``workspace_id``, for the same reason ``edit_react_component`` does
    not: tenancy is resolved by the pockets service off ``user_id`` (its public
    ``get`` raises Forbidden itself), and the workspace is only needed to look up
    the Site doc whose builder origin a REPUBLISH must re-apply — which this lane
    does not do.

    Returns ``{pocket_id, file_path, created}``.
    """
    if _pockets is not None:
        pockets_service = _pockets
    else:
        from pocketpaw_ee.cloud.pockets import service as pockets_service  # type: ignore[no-redef]

    # Exactly one of the two edit shapes (mirrors both siblings).
    if (edits is None) == (new_source is None):
        raise ValidationError(
            "site_edit.invalid_args",
            "edit_html_file requires exactly one of `edits` (a targeted "
            "search/replace diff) or `new_source` (a full file rewrite).",
        )
    if create and new_source is None:
        raise ValidationError(
            "site_edit.create_needs_source",
            "Creating a new file needs `new_source` — the full contents of the new "
            "file. There is nothing for `edits` to search against.",
        )

    # The path guard. FIRST, before the pocket is even read: a call that names an
    # unwritable path is rejected on the path alone, so no amount of pocket state
    # can make it land.
    if (reason := html_path_rejection(file_path)) is not None:
        code = (
            "site_edit.reserved_path"
            if is_reserved_html_path(file_path)
            else "site_edit.path_outside_source"
        )
        raise ValidationError(code, reason)

    # Store under the NORMALIZED key, not the one the agent spelled. The generator
    # normalizes before it writes (``assertSafeRelPath`` → ``join(outDir, rel)``), so
    # two keys that normalize to the same path are ONE file on disk. Persisting the
    # raw spelling would let ``create=True`` on ``./index.html`` pass the
    # not-already-present check, land a SECOND map entry, and then have both entries
    # materialize onto ``index.html`` — leaving the live home page decided by dict
    # iteration order. Normalizing here also makes ``./index.html`` and
    # ``img\\logo.svg`` resolve to the existing file the author meant, instead of
    # 404ing on a path that is present under its canonical spelling.
    file_path = normalize_html_path(file_path)

    # The pockets service's PUBLIC get raises NotFound / Forbidden itself (entity
    # isolation) — a missing / cross-tenant pocket surfaces as 404 / 403.
    pocket = await pockets_service.get(pocket_id, user_id)
    if (pocket.get("engine") or "ripple") != "html" or not isinstance(pocket.get("source"), dict):
        raise ValidationError(
            "pocket.not_html_site",
            "This pocket is not an html Paw Site — it has no raw source map to edit.",
        )
    source_map = pocket["source"]
    # The MISSING-path half of the inversion is enforced here as well as at the
    # write, because the ``edits`` branch below indexes the map: without it a typo'd
    # path is a KeyError instead of the NotFound the caller has to relay. The
    # EXISTING-path half is deliberately NOT duplicated — nothing here reads the
    # file on the create path, so the check would only be a second copy of a rule
    # the write chokepoint already owns for every caller. (Same reasoning, and the
    # same proven-by-mutation result, as ``edit_react_component``.)
    if not create and file_path not in source_map:
        raise NotFound("site_component", file_path)

    if edits is not None:
        # apply_edits raises ValidationError (clear, retry-able) on any match-count
        # violation, BEFORE anything is persisted.
        new_source = apply_edits(source_map[file_path], edits)

    assert new_source is not None  # narrowing: the arg checks above guarantee it
    await pockets_service.set_html_source_file(
        pocket_id,
        user_id,
        file_path=file_path,
        new_source=new_source,
        create=create,
    )

    # Does anything point at the file we just wrote? The react lane's question
    # (see ``edit_react_component``), asked with html's answer: a page nothing links
    # to is written into the output directory and no visitor can navigate to it, and
    # a create used to report that identically to a change that is actually visible.
    # Scoped to ``create`` for the same reason it is there — a warning on every edit
    # is noise, and noise is how the one that matters gets skimmed. The map scanned
    # is the POST-write one, keyed by the NORMALIZED path, because that is what the
    # write above stored.
    unreferenced = create and not html_path_is_referenced(
        {**source_map, file_path: new_source}, file_path
    )

    # NO publish, NO enqueue, NO native pre-warm — see the DRAFT-ONLY paragraph
    # above. The pre-warm serves the svelte native editor's shadow-render, which
    # reads a SvelteKit build; html has no such artifact.
    return {
        "pocket_id": pocket_id,
        "file_path": file_path,
        "created": create,
        "unreferenced": unreferenced,
    }


#: PP-2 — why a dynamic svelte site refuses author packages. Written for the agent.
DYNAMIC_PACKAGES_REASON = (
    "npm packages are not supported on a dynamic (live-data) svelte site yet: it is "
    "rendered by a Cloudflare Worker, and packages install only in the isolated build "
    "sandbox, whose output cannot deploy a Worker. Use a static svelte, react or html "
    "site for package-based effects, or build the effect without a package."
)


def site_refuses_author_packages(pocket: dict[str, Any]) -> bool:
    """True when this pocket may not declare npm packages (PP-2): a DYNAMIC svelte site.

    Dynamic is read both ways the pipeline reads it — ``pattern == "dynamic"`` (what the
    create tool stamps) and the live-data bindings in the source envelope
    (``svelte_source_is_dynamic``, the generator's own adapter rule) — so a pocket that
    became dynamic by either route is caught. Dynamic ripple is refused by the resolver's
    engine rule already.
    """
    from pocketpaw_ee.sites.generator_client import svelte_source_is_dynamic

    if normalize_engine(pocket.get("engine")) != "svelte":
        return False
    source = pocket.get("source")
    return pocket.get("pattern") == "dynamic" or svelte_source_is_dynamic(
        source if isinstance(source, dict) else None
    )


async def set_site_dependencies(
    *,
    user_id: str,
    pocket_id: str,
    add: list[Any] | None = None,
    remove: list[Any] | None = None,
    _pockets: Any = None,
    _resolve: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Add or remove npm packages on a svelte / react / html Paw Site (PP-1).

    The ONLY writer of ``paw.dependencies.json`` besides the create tools'
    ``dependencies`` param, which runs the same resolver. ``add`` is a list of
    ``{name, range?}`` requests; ``remove`` is a list of names. Removes apply first,
    then every add goes through :func:`dependency_resolver.resolve_dependencies`
    (registry metadata only — nothing installs). Any public npm package resolves; a
    rejected add (bad spec, unknown name, unresolvable range) is reported in
    ``rejected`` with an actionable reason and changes nothing; the rest still land.

    The manifest is rewritten whole, in canonical form, through the pockets
    service's ``set_site_dependency_manifest`` (draft-versioned like every source
    edit). An emptied set removes the file, so a site that drops its last package
    goes back to building exactly as it did before it had any. Nothing changed →
    nothing written.

    A manifest that is present but unreadable is treated as empty and rewritten
    from the adds: it can only have come from outside this function (the path is
    reserved on every edit lane), and its entries were never vetted.

    ``_pockets`` / ``_resolve`` are injectable seams for tests.

    Returns ``{pocket_id, packages: {name: {version}}, rejected: [{name, code,
    reason}], warnings: [{name, code, message}], changed}``. ``warnings`` (advisories,
    deprecation) are about packages that WERE declared.
    """
    from pocketpaw_ee.sites import dependency_resolver

    if _pockets is not None:
        pockets_service = _pockets
    else:
        from pocketpaw_ee.cloud.pockets import service as pockets_service  # type: ignore[no-redef]
    resolve = _resolve or dependency_resolver.resolve_dependencies

    pocket = await pockets_service.get(pocket_id, user_id)
    engine = normalize_engine(pocket.get("engine"))
    source_map = pocket.get("source")
    if engine not in ("svelte", "react", "html") or not isinstance(source_map, dict):
        raise ValidationError(
            "site_deps.engine_unsupported",
            "npm packages can be declared on svelte, react and html sites only. This "
            "site has no authored code to import one into.",
        )

    try:
        current = parse_manifest(source_map.get(DEPENDENCY_MANIFEST_PATH))
    except ValueError:
        logger.warning("sites.deps: unreadable manifest on pocket=%s, rewriting", pocket_id)
        current = {}

    rejected: list[dict[str, str]] = []
    packages = dict(current)
    for raw in remove or []:
        name = raw.get("name") if isinstance(raw, dict) else raw
        if isinstance(name, str) and name in packages:
            del packages[name]
        else:
            rejected.append(
                {
                    "name": str(name),
                    "code": "not_declared",
                    "reason": (
                        f"`{name}` is not declared on this site, so there is nothing to remove."
                    ),
                }
            )

    requests, coerce_rejected = dependency_resolver.coerce_requests(add or [])
    rejected += [r.as_dict() for r in coerce_rejected]
    if requests and site_refuses_author_packages(pocket):
        # PP-2: a dynamic (worker-rendered) svelte site cannot carry author packages —
        # see ``site_refuses_author_packages``. Refused HERE, at declaration, so no site
        # can reach the publish-time 422. Removes above still apply, so a site that
        # somehow holds packages can always be cleaned up.
        rejected += [
            {"name": req.name, "code": "engine_unsupported", "reason": DYNAMIC_PACKAGES_REASON}
            for req in requests
        ]
        requests = []
    warnings: list[dict[str, str]] = []
    if requests:
        result = await resolve(requests, engine, already_declared=packages.keys())
        rejected += [r.as_dict() for r in result.rejected]
        warnings += list(getattr(result, "warnings", None) or [])
        for name, resolved in result.packages.items():
            packages[name] = resolved.manifest_entry()

    changed = packages != current
    if changed:
        await pockets_service.set_site_dependency_manifest(
            pocket_id,
            user_id,
            manifest_path=DEPENDENCY_MANIFEST_PATH,
            contents=render_manifest(packages) if packages else None,
        )
    # no-event: the pockets-service write above emits PocketUpdated; this function
    # writes no Site doc.
    return {
        "pocket_id": pocket_id,
        "packages": {
            name: {"version": entry["version"]} for name, entry in sorted(packages.items())
        },
        "rejected": rejected,
        "warnings": warnings,
        "changed": changed,
    }


async def _latest_site_for_pocket(workspace_id: str, pocket_id: str) -> _SiteDoc | None:
    """Return the most recently published Site doc for ``pocket_id`` in this
    workspace, or ``None`` if the pocket was never published.

    ``publish`` inserts a fresh Site doc per publish, so a pocket can have more
    than one Site row; the newest (by ``createdAt``) is the live one. SE-2b uses
    this to recover the ``builder_origin`` a republish must re-apply. Tenant-
    scoped on ``workspace``."""
    return await (
        _SiteDoc.find({"workspace": workspace_id, "pocket_id": pocket_id})
        .sort(-_SiteDoc.createdAt)  # type: ignore[operator]
        .first_or_none()
    )


async def make_site_editable(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    builder_origin: str | None = None,
    _generator: GeneratorClient | None = None,
    _cloudflare: Any | None = None,
    _bundle_reader: Callable[[str], bytes] = _default_bundle_reader,
    _local_deploy: Callable[[str, str], str] | None = None,
) -> _SiteDoc:
    """Arm a pocket's site for editing — build an editable PREVIEW (SE-2b + the
    Branch primitive).

    Backs ``POST /sites/by-pocket/{pocket_id}/editable``: it builds the pocket with
    ``builder_origin`` set so the generated page carries the gated edit-bridge, and
    returns the PREVIEW url the iframe frames. ``builder_origin`` defaults to the
    configured dashboard origin (``PAW_SITES_BUILDER_ORIGIN``) when the caller does
    not pass one, so the endpoint works with no body.

    Branch primitive: arming for editing is a PREVIEW, NOT a live publish. It
    delegates to ``publish_pocket`` with ``preview=True``, so it builds +
    smoke-gates + locally serves the working copy but does NOT promote the draft to
    published and does NOT overwrite the canonical live deploy/url. The pocket's
    draft survives (so a subsequent edit + ``request_publish_pocket`` works); only
    an approved review takes the edit live. It first ensures a draft snapshot
    exists (a pocket armed for editing that has never been edited would otherwise
    have no draft for the builder to frame / submit) via the same best-effort
    versions hook publish uses.

    It inherits ``publish``'s NotFound / Forbidden propagation and the smoke gate —
    a build that fails the gate raises ``SmokeGateFailed`` and the prior live
    deploy is untouched.
    """
    origin = (builder_origin or "").strip() or _builder_origin()

    # Ensure a draft snapshot exists so the armed-for-editing pocket has a working
    # copy to frame and submit, even before the first component edit. Snapshots the
    # pocket's current engine content (rippleSpec / svelte source map). Best-effort
    # — versioning is an additive layer, never a gate on arming.
    await _ensure_pocket_draft(workspace_id=workspace_id, user_id=user_id, pocket_id=pocket_id)

    return await publish_pocket(
        workspace_id=workspace_id,
        user_id=user_id,
        pocket_id=pocket_id,
        builder_origin=origin,
        preview=True,
        _generator=_generator,
        _cloudflare=_cloudflare,
        _bundle_reader=_bundle_reader,
        _local_deploy=_local_deploy,
    )


async def _ensure_pocket_draft(*, workspace_id: str, user_id: str, pocket_id: str) -> None:
    """Ensure the pocket has a current DRAFT version (Branch primitive).

    Arming a site for editing must leave a draft for the builder to frame and for
    ``request_publish_pocket`` to submit. A pocket that was published but never
    edited has only a ``published`` version (no draft), so this writes a draft
    snapshot of the pocket's current engine content when none exists. It is a
    no-op when a draft is already present (the common path — an edit already wrote
    one). Reads the pocket through the pockets service (wire dict — entity
    isolation) to resolve the engine + content.

    Best-effort: versioning is an additive history/Branch layer, never a gate on
    arming, so a missing module / read failure is logged and swallowed.
    """
    try:
        from pocketpaw_ee.cloud.pockets import service as pockets_service
        from pocketpaw_ee.versions import service as versions_service

        existing = await versions_service.get_draft(
            scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id
        )
        if existing is not None:
            return
        pocket = await pockets_service.get(pocket_id, user_id)
        engine = pocket.get("engine") or "ripple"
        if is_source_engine(engine):
            content = pocket.get("source") if isinstance(pocket.get("source"), dict) else {}
        else:
            content = pocket.get("rippleSpec") if isinstance(pocket.get("rippleSpec"), dict) else {}
        await versions_service.write_draft(
            scope_type=_VERSION_SCOPE_TYPE,
            scope_id=pocket_id,
            workspace_id=workspace_id,
            content=content or {},
            author=user_id,
            # Arming for edit, not an edit: this snapshots what the site looked
            # like BEFORE the owner started, which is the version they will want
            # to roll back to if the session goes wrong.
            label="Opened for editing",
        )
    except Exception:  # noqa: BLE001 — versioning must not break arming for edit
        logger.warning(
            "versions: failed to ensure a draft for pocket %s on arm-for-edit — "
            "preview proceeds, draft snapshot skipped",
            pocket_id,
            exc_info=True,
        )


async def open_pocket_draft(*, workspace_id: str, user_id: str, pocket_id: str) -> dict[str, Any]:
    """Open a draft of a published project site, so the builder's editing tools work
    without an AI edit first.

    After a publish the builder shows the LIVE site for the published content
    (``_project_published_view``) and never builds a draft of it. This marks the
    registry row (``draft_worker.reopen_for_editing``) so the next native-artifact read
    of the same content goes down the normal draft path; the next publish undoes it.
    A real reopen also ensures a draft version row ("Opened for editing"), so Submit
    for review and History behave as after an edit; a no-op writes none (a row there
    would show "unpublished changes" for a draft identical to live).

    ``{"pocket_id", "opened", "reason"}``. ``opened`` is False (a no-op success) with a
    ``reason``: ``already_draft`` (never published, edited since, or already open),
    ``not_project`` or ``draft_workers_off``; ``reason`` is None when opened. 404 for
    an unknown or another workspace's pocket, 403 without edit access. Idempotent."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.sites import draft_worker, project_build

    pocket = await pockets_service.get(pocket_id, user_id)
    if workspace_id != pocket.get("workspace"):
        raise NotFound("pocket", pocket_id)
    if not await pockets_service.has_edit_access(pocket_id, user_id):
        raise Forbidden("pocket.access_denied", "You do not have access to edit this site.")

    source = pocket.get("source")
    if normalize_engine(pocket.get("engine")) != "project" or not isinstance(source, dict):
        return {"pocket_id": pocket_id, "opened": False, "reason": "not_project"}
    if not draft_worker.enabled():
        return {"pocket_id": pocket_id, "opened": False, "reason": "draft_workers_off"}
    content_hash = project_build.project_content_hash(source)
    try:
        opened = await draft_worker.reopen_for_editing(pocket_id, content_hash)
    except Exception as exc:
        logger.exception("sites.draft: could not open a draft of %s", pocket_id)
        raise CloudError(
            503,
            "sites.open_draft_unavailable",
            "The draft could not be opened. Try again in a moment.",
        ) from exc
    if not opened:
        return {"pocket_id": pocket_id, "opened": False, "reason": "already_draft"}
    await _ensure_pocket_draft(workspace_id=workspace_id, user_id=user_id, pocket_id=pocket_id)
    return {"pocket_id": pocket_id, "opened": True, "reason": None}


_DISCARD_REASON = "Discarded by owner"
_DISCARD_SNAPSHOT_LABEL = "Discarded changes"
#: How many version rows (newest first) Discard scans for the content that is live.
_DISCARD_SCAN_LIMIT = 100


def source_content_hash(source: Mapping[str, Any]) -> str:
    """A content hash of a source map alone (no engine or generator terms), so the
    same files hash the same across a generator upgrade. ``Site.live_source_hash``
    stores it for what a live deploy shipped."""
    payload = json.dumps(dict(source), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _live_unknown() -> ConflictError:
    return ConflictError(
        "sites.discard_live_unknown",
        "The live version of this site can't be confirmed, so nothing was discarded. "
        "Publish the site once more and Discard will work again.",
    )


async def _discard_target(
    *, workspace_id: str, pocket_id: str, engine: str | None, rows: list[Any]
) -> Any:
    """The version row whose content is PROVABLY what is live, or raise.

    Proof is the hash the last live deploy recorded on the Site
    (``live_source_hash``): the newest row whose content hashes to it, published rows
    first. A site deployed before that field existed falls back, for a project, to the
    draft registry's ``published_hash`` against the published row (that hash carries
    the generator version, so it only matches when nothing was upgraded since).
    Anything else is 409 ``sites.discard_live_unknown``: a published pointer moves
    before the deploy and its version write is best effort, so it alone proves
    nothing."""
    site = await _canonical_site_doc(workspace_id, pocket_id)
    live_hash = (getattr(site, "live_source_hash", "") or "") if site and site.deployed else ""
    ordered = [r for r in rows if r.status == "published"] + [
        r for r in rows if r.status != "published"
    ]
    if live_hash:
        for row in ordered[:_DISCARD_SCAN_LIMIT]:
            content = row.content if isinstance(row.content, dict) else {}
            if content and source_content_hash(content) == live_hash:
                return row
        raise _live_unknown()

    from pocketpaw_ee.sites import draft_worker, project_build

    published = next((r for r in rows if r.status == "published"), None)
    if published is not None and normalize_engine(engine) == "project" and published.content:
        try:
            rec = await draft_worker.default_registry().get(pocket_id)
        except Exception:  # noqa: BLE001 - no registry, no proof
            rec = None
        if rec is not None and rec.published_hash == project_build.project_content_hash(
            published.content
        ):
            return published
    raise _live_unknown()


async def discard_pocket_draft(
    *, workspace_id: str, user_id: str, pocket_id: str
) -> dict[str, Any]:
    """Throw away a pocket's unpublished changes: the builder's Discard.

    Backs ``POST /sites/by-pocket/{pocket_id}/discard-draft``. The draft lives in
    ``pocket.source`` (what native-artifact builds and publish deploys), so this puts
    ``source`` back to the content that is LIVE, proven by :func:`_discard_target`.

    Order, each step failing closed before the source is touched:
      1. auth (404 / 403), engine (422 ``sites.discard_unsupported`` for ripple), a
         published version in this workspace (409 ``sites.discard_nothing_live``), and
         the provably-live target (409 ``sites.discard_live_unknown``);
      2. reject every pending publish review of the pocket (503
         ``sites.discard_unavailable`` if one can't be rejected), so no stale approval
         can publish a draft this discards;
      3. snapshot the current source as its own version ("Discarded changes", marked
         discarded below), so the work can be restored from version history;
      4. write the target with a single conditional update (409
         ``sites.discard_conflict`` if anything wrote the source since step 1);
      5. mark the drafts above the published pointer discarded, purge a project's
         drafts the way a publish does (ends an open-draft), and audit.

    There is no per-pocket publish lock to take; the conditional write and
    ``versions.publish`` refusing discarded rows are what make a racing publish safe.

    ``{pocket_id, restored, discarded_versions, rejected_reviews,
    published_version_no}``; ``restored`` is False when the source already matched
    (idempotent)."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.sites import draft_worker, project_build
    from pocketpaw_ee.versions import service as versions_service

    pocket = await pockets_service.get(pocket_id, user_id)
    if workspace_id != pocket.get("workspace"):
        raise NotFound("pocket", pocket_id)
    if not await pockets_service.has_edit_access(pocket_id, user_id):
        raise Forbidden("pocket.access_denied", "You do not have access to edit this site.")
    engine = pocket.get("engine")
    if not is_source_engine(engine):
        raise ValidationError(
            "sites.discard_unsupported",
            "Discard isn't available for this kind of site. Ask the agent to undo the change.",
        )

    rows = [
        r
        for r in await versions_service.list_versions(
            scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id, branch="main"
        )
        if r.workspace_id == workspace_id
    ]
    published = next((r for r in rows if r.status == "published"), None)
    if published is None:
        raise ConflictError(
            "sites.discard_nothing_live",
            "This site hasn't been published yet, so there is no live version to go back to.",
        )
    target = await _discard_target(
        workspace_id=workspace_id, pocket_id=pocket_id, engine=engine, rows=rows
    )
    live = dict(target.content)

    rejected = await _reject_pending_publish_reviews(
        workspace_id=workspace_id, user_id=user_id, pocket_id=pocket_id
    )

    current = pocket.get("source") if isinstance(pocket.get("source"), dict) else {}
    restored = current != live
    if restored:
        # Not best effort: a discard that can't keep a copy of what it replaces
        # doesn't happen.
        await versions_service.write_draft(
            scope_type=_VERSION_SCOPE_TYPE,
            scope_id=pocket_id,
            workspace_id=workspace_id,
            content=dict(current),
            author=user_id,
            label=_DISCARD_SNAPSHOT_LABEL,
        )
        await pockets_service.restore_published_source(
            pocket_id, user_id, expected_source=dict(current), source=live
        )

    discarded = await versions_service.discard_all_drafts(
        scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id, workspace_id=workspace_id
    )

    if draft_worker.enabled() and normalize_engine(engine) == "project":
        # The same purge a publish runs, with the published hash and url the row
        # already remembers: it clears ``reopened_hash`` and drops the draft Worker of
        # the discarded edit, so the restored content reads as the published view.
        # Awaited (not scheduled) so the builder's reload right after sees it.
        try:
            rec = await draft_worker.default_registry().get(pocket_id)
            if rec is not None and (rec.published_hash or rec.published_url):
                await draft_worker.purge_pocket_drafts(
                    pocket_id,
                    workspace_id=workspace_id,
                    reason="discarded",
                    published_hash=rec.published_hash or project_build.project_content_hash(live),
                    published_url=rec.published_url,
                )
        except Exception:  # noqa: BLE001 - the source is already back; the sweeper retries
            logger.warning(
                "sites.draft: drafts of %s not purged after a discard", pocket_id, exc_info=True
            )

    await _audit_discard(
        workspace_id=workspace_id,
        user_id=user_id,
        pocket_id=pocket_id,
        metadata={
            "restored": restored,
            "discarded_versions": discarded,
            "rejected_reviews": rejected,
            "restored_version_no": target.version_no,
        },
    )
    return {
        "pocket_id": pocket_id,
        "restored": restored,
        "discarded_versions": discarded,
        "rejected_reviews": rejected,
        "published_version_no": target.version_no,
    }


async def _audit_discard(
    *, workspace_id: str, user_id: str, pocket_id: str, metadata: dict[str, Any]
) -> None:
    """``sites.draft_discarded`` in the workspace audit log. Best effort: the discard
    already happened, and a missing audit row must not report it as failed."""
    try:
        from pocketpaw_ee.cloud.audit import service as audit_service

        await audit_service.record(
            workspace_id,
            user_id,
            "sites.draft_discarded",
            target_type="pocket",
            target_id=pocket_id,
            metadata=metadata,
        )
    except Exception:  # noqa: BLE001
        logger.warning("sites: discard of %s not audited", pocket_id, exc_info=True)


async def _reject_pending_publish_reviews(
    *, workspace_id: str, user_id: str, pocket_id: str
) -> int:
    """Reject every pending publish review (``_artifact_change`` card) of the pocket,
    so a card filed before a discard cannot later approve a discarded draft. Fails
    CLOSED: any list or reject failure raises 503 ``sites.discard_unavailable``
    before the discard touches the source. Returns how many were rejected."""
    from pocketpaw.stores import get_instinct_store
    from pocketpaw_ee.versions.instinct_executor import artifact_change_blob

    unavailable = CloudError(
        503,
        "sites.discard_unavailable",
        "A pending publish review of this site couldn't be closed, so nothing was "
        "discarded. Try again in a moment.",
    )
    try:
        store = get_instinct_store(workspace_id=workspace_id or None)
        pending = await store.pending(
            pocket_id=pocket_id, workspace_id=workspace_id, scope_type=_VERSION_SCOPE_TYPE
        )
    except Exception as exc:
        logger.warning("sites: could not list publish reviews of %s", pocket_id, exc_info=True)
        raise unavailable from exc
    rejected = 0
    for action in pending:
        blob = artifact_change_blob(action)
        if blob is None or str(blob.get("scope_id") or "") != pocket_id:
            continue
        if str(blob.get("workspace") or blob.get("workspace_id") or "") != workspace_id:
            continue
        try:
            done = await store.reject(action.id, reason=_DISCARD_REASON, rejector=user_id)
        except Exception as exc:
            logger.warning("sites: could not reject review %s", action.id, exc_info=True)
            raise unavailable from exc
        if done is None:
            raise unavailable
        rejected += 1
    return rejected


async def _project_pocket_for_editing(
    workspace_id: str, user_id: str, pocket_id: str
) -> dict[str, Any]:
    """:func:`_project_pocket` plus edit access (403 without it)."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket = await _project_pocket(workspace_id, user_id, pocket_id)
    if not await pockets_service.has_edit_access(pocket_id, user_id):
        raise Forbidden("pocket.access_denied", "You cannot edit this site.")
    return pocket


async def start_project_edit_session(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    _store: Any | None = None,
    _pool: Any | None = None,
    _records: Any | None = None,
) -> dict[str, Any]:
    """Start (or renew) a visual-edit session on a project site's draft and answer the
    draft for it. While the session lasts (``project_build.EDIT_SESSION_TTL_SECONDS``)
    every draft build of the pocket is source-tagged, so the first call queues the
    tagged copy of the current source when only the untagged one was built. The
    builder calls this when a select / design tool turns on, and again before the
    session lapses while it stays on.

    The native-artifact shape plus ``editing`` and ``expires_at`` (ISO 8601). 404 for
    an unknown or another workspace's pocket, 403 without edit access, 422 for a site
    that is not a project."""
    from pocketpaw_ee.sites import project_build, verify_store

    pocket = await _project_pocket_for_editing(workspace_id, user_id, pocket_id)
    records = _records if _records is not None else verify_store.default_verify_store()
    until = project_build.mark_edit_session(records, pocket_id)
    source = pocket.get("source")
    artifact = await _project_draft_artifact(
        pocket_id=pocket_id,
        source=source,
        store=_store or _default_artifact_store(),
        site_config=await _project_site_config(
            workspace_id, pocket_id, mint_key=_no_build_source(source)
        ),
        _pool=_pool,
        _records=records,
    )
    expires_at = datetime.fromtimestamp(until, UTC).isoformat()
    return {**artifact, "editing": True, "expires_at": expires_at}


async def end_project_edit_session(
    *, workspace_id: str, user_id: str, pocket_id: str, _records: Any | None = None
) -> dict[str, Any]:
    """End the pocket's edit session: later draft builds go back to untagged only.
    Idempotent. Same 404 / 403 / 422 as :func:`start_project_edit_session`."""
    from pocketpaw_ee.sites import project_build, verify_store

    await _project_pocket_for_editing(workspace_id, user_id, pocket_id)
    records = _records if _records is not None else verify_store.default_verify_store()
    project_build.end_edit_session(records, pocket_id)
    return {"pocket_id": pocket_id, "editing": False}


async def preview_pocket(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
) -> SitePreviewResponse:
    """Read a pocket's DRAFT-version content for the in-app builder Preview tab.

    Loads the source pocket through the pockets service's PUBLIC ``get`` (the wire
    dict — no Beanie import, respecting entity isolation; it raises NotFound /
    Forbidden itself when the pocket is missing or access-denied, which the router
    maps to 404 / 403) to resolve the engine + a current-content fallback.

    BP-2 / #1345: the preview serves the DRAFT VERSION's content (the unpublished
    working copy from the BP-1 versions spine) so the Preview tab shows what
    publish WOULD build — not the live/published URL. It reads
    ``versions.get_draft(scope_type="pocket", scope_id=pocket_id)`` and returns
    that snapshot. It falls back to the pocket's CURRENT content when there is no
    draft row yet (a pre-BP-1 pocket, or a svelte pocket whose source map BP-1
    does not version) so the preview is never empty when content exists:
      * ``engine="ripple"`` (the default) → ``content`` is the rippleSpec.
      * ``engine="svelte"`` → ``content`` is the {path: contents} source map.
    ``content`` is None when the pocket carries nothing to render on that track.

    ``workspace_id`` is unused for the pocket read itself (the pockets service
    scopes on ``user_id``), but it is required on every Sites service function so
    the surface stays uniform and tenant-aware as the read paths converge.
    """
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    # ``pockets_service.get`` is not subject to SF-2's source gate, and the Preview
    # tab depends on that: it IS the editor, and the gate is about what a pocket read
    # hands a browser, not about stopping an author seeing their own draft. Redacting
    # here would blank the preview for every free-tier site while it was being built,
    # which is worse than not gating at all. The DRAFT snapshot read below is a
    # SECOND copy of the same source living in the versions spine and reached by a
    # different path, so it is unaffected either way.
    pocket = await pockets_service.get(pocket_id, user_id)
    engine = pocket.get("engine") or "ripple"

    # The pocket's CURRENT content for the engine — the fallback when the Branch
    # primitive has no draft row for this pocket yet.
    if is_source_engine(engine):
        source = pocket.get("source")
        current = source if isinstance(source, dict) else None
    else:
        ripple_spec = pocket.get("rippleSpec")
        current = ripple_spec if isinstance(ripple_spec, dict) else None

    # Prefer the DRAFT version's snapshot (the working copy publish would build).
    # Versioning is an additive layer — a missing module / read failure must not
    # break the preview, so degrade to the current content on any error.
    draft_content: dict[str, Any] | None = None
    try:
        from pocketpaw_ee.versions import service as versions_service

        draft = await versions_service.get_draft(scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id)
        if draft is not None:
            draft_content = draft.content
    except Exception:  # noqa: BLE001 — versions read is best-effort
        logger.warning(
            "versions: failed to read draft for pocket %s preview — "
            "falling back to current content",
            pocket_id,
            exc_info=True,
        )

    content = draft_content if draft_content is not None else current
    return SitePreviewResponse(pocket_id=pocket_id, engine=engine, content=content)


async def dev_preview_pocket(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    builder_origin: str | None = None,
) -> DevPreviewResponse:
    """Ensure a live Vite dev-server is running for the pocket and return its URL
    (Phase 2 / P2a — the EDITING preview).

    Delegates to the DevServerManager singleton: a running server for the pocket is
    touched + reused (its URL returned); otherwise the manager materializes the
    pocket's current source into the persistent per-pocket build dir (PERF-3 —
    cached node_modules) and starts ``vite dev`` on an ephemeral port, so subsequent
    edits hot-reload over Vite HMR in ~ms instead of rebuilding the whole site. The
    workerd smoke render is NOT run for the dev server (it is a publish-only gate,
    PERF-4); publish() is unchanged and still does the full prod build + smoke.

    ``builder_origin`` (S1) makes the dev-materialized SOURCE carry SE-1's gated
    section anchors + postMessage edit-bridge so the hover-edit overlay works against
    the dev server. It is resolved the SAME way ``make_site_editable`` resolves it —
    the passed origin (the request ``Origin`` header at the router) when present, else
    the configured ``PAW_SITES_BUILDER_ORIGIN`` (``_builder_origin()``) — so the dev
    source is anchored + bridged exactly like the static editable build. It is threaded
    to the manager → ``_default_materialize`` → ``GeneratorClient.build`` and rides
    ``siteConfig.builderOrigin``; the generator gates the injection on it, so an
    empty origin still produces a non-bridged source (the gate holds). The dev path
    keeps ``static_build=False`` — only the generate/scaffold step needs the origin.

    ``user_id`` is threaded through so the manager reads the pocket via the pockets
    service under the caller's scope (it raises NotFound / Forbidden itself, mapped
    by the router to 404 / 403). ``workspace_id`` keeps the surface uniform and
    tenant-aware with the other by-pocket reads.
    """
    from pocketpaw_ee.sites.dev_server import get_manager

    # Mirror make_site_editable's origin resolution: the passed origin (request
    # Origin header) when present, else the PAW_SITES_BUILDER_ORIGIN env fallback.
    origin = (builder_origin or "").strip() or _builder_origin()

    url = await get_manager().ensure_dev_server(
        workspace_id=workspace_id,
        user_id=user_id,
        pocket_id=pocket_id,
        builder_origin=origin,
    )
    return DevPreviewResponse(pocket_id=pocket_id, url=url)


async def audit_pocket(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
) -> AuditResponse:
    """Run the deterministic site audit over a pocket's content (BP-7, producer 2).

    Reads the pocket's content the SAME way ``preview_pocket`` does — the BP-1
    DRAFT-version snapshot (what publish WOULD build), falling back to the pocket's
    current rippleSpec / source map when there is no draft row — then runs the pure
    deterministic audit engine (``sites.audit.audit_pocket_site``) over it. The
    audit itself is side-effect free; this function only resolves the content.

    Each finding carries a ``fix_prompt`` the UI feeds to the EXISTING edit path
    (``edit_svelte_component`` / refine), which lands the fix as a reviewable draft
    in the Tray — BP-7 adds NO apply endpoint. A clean site returns an empty
    ``findings`` list.

    The pockets service's PUBLIC ``get`` raises NotFound / Forbidden itself when
    the pocket is missing or access-denied (mapped to 404 / 403 by the router), so
    no extra existence check is needed. ``workspace_id`` keeps the surface uniform
    and tenant-aware (the pockets read scopes on ``user_id``)."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.sites.audit import audit_pocket_site

    pocket = await pockets_service.get(pocket_id, user_id)
    engine = pocket.get("engine") or "ripple"

    # The pocket's CURRENT content for the engine — the fallback when the Branch
    # primitive has no draft row for this pocket yet (mirrors preview_pocket).
    if is_source_engine(engine):
        source = pocket.get("source")
        current: dict[str, Any] | None = source if isinstance(source, dict) else None
    else:
        ripple_spec = pocket.get("rippleSpec")
        current = ripple_spec if isinstance(ripple_spec, dict) else None

    # Prefer the DRAFT version's snapshot (the working copy publish would build).
    # Versioning is an additive layer — a missing module / read failure must not
    # break the audit, so degrade to the current content on any error.
    draft_content: dict[str, Any] | None = None
    try:
        from pocketpaw_ee.versions import service as versions_service

        draft = await versions_service.get_draft(scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id)
        if draft is not None:
            draft_content = draft.content
    except Exception:  # noqa: BLE001 — versions read is best-effort
        logger.warning(
            "versions: failed to read draft for pocket %s audit — falling back to current content",
            pocket_id,
            exc_info=True,
        )

    content = draft_content if draft_content is not None else current
    findings = audit_pocket_site(engine=engine, content=content)
    return AuditResponse(
        pocket_id=pocket_id,
        engine=engine,
        findings=[AuditFinding(**f) for f in findings],
    )


# DS-3 — the reason string the local/dev-mode degradation surfaces. The data
# behind a dynamic site lives in a per-tenant Cloudflare D1 reachable only on a
# live CF deploy; local mode has no D1, so the read returns this instead of an
# error (the schema is still listed from the spec).
_DATA_UNAVAILABLE_LOCAL = "live_on_cloudflare_only"


def _dynamic_content_envelope(pocket: dict[str, Any]) -> dict[str, Any]:
    """The ENGINE-APPROPRIATE content envelope a dynamic site's bindings live on
    (DSV-2b).

    A dynamic pocket carries its live-data bindings — ``objects`` (the D1 tables),
    ``sources`` (reads), ``actions`` (writes), optional ``auth`` — as SIBLING KEYS
    on its content. WHICH content holds them depends on the generation engine, and
    must match the publish/promote switch (``version_content = source if engine ==
    "svelte" else ripple_spec``):

      * ``engine == "svelte"`` → the bindings are siblings on the svelte ``source``
        envelope (the same dict that also carries the ``{path: contents}``
        hand-written SvelteKit files). This is the CONTRACT the create-svelte brain
        + the generator must store to: ``objects``/``sources``/``actions``/``auth``
        sit alongside the file entries on ``source``.
      * any other engine (``"ripple"``, the default) → the bindings are siblings on
        ``rippleSpec`` (the ripple-track precedent the create-dynamic-site tool
        already stamps).

    Returns the selected dict (``{}`` when absent / malformed), so the
    engine-agnostic ``_is_dynamic`` / ``_dynamic_objects`` helpers can read the
    bindings off it without caring which engine produced it."""
    engine = pocket.get("engine") or "ripple"
    key = content_key(engine)
    content = pocket.get(key)
    return content if isinstance(content, dict) else {}


async def _dynamic_pocket_objects(
    *, workspace_id: str, user_id: str, pocket_id: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read a pocket and return ``(content_envelope, objects)`` for a DYNAMIC site,
    or raise (DS-3 shared resolver; DSV-2b made it engine-aware).

    Loads the pocket via the pockets service's PUBLIC ``get`` (wire dict — entity
    isolation; it raises NotFound / Forbidden itself for a missing / access-denied
    pocket, mapped to 404 / 403). The dynamic bindings (``objects`` and friends)
    are read off the ENGINE-APPROPRIATE content envelope (DSV-2b): a svelte site's
    bindings live on its ``source`` map, a ripple site's on its ``rippleSpec`` —
    see ``_dynamic_content_envelope``. A NON-dynamic pocket (a static landing /
    brochure, or a custom pocket with no data bindings) raises
    ValidationError("sites.not_dynamic") → the router maps it to 400: there is no
    data store to read. The returned ``objects`` are the envelope's declared tables
    (the authoritative table set a read may touch). ``workspace_id`` keeps the
    surface tenant-uniform with the other by-pocket reads (the pockets read scopes
    on ``user_id``; the D1 id derivation is workspace-scoped)."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket = await pockets_service.get(pocket_id, user_id)
    return _dynamic_objects_of(pocket)


def _dynamic_objects_of(pocket: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """``(content_envelope, objects)`` of a pocket already read, or raise
    ValidationError("sites.not_dynamic") when it is not a dynamic site."""
    pattern = pocket.get("pattern")
    content = _dynamic_content_envelope(pocket)
    if not _is_dynamic(pattern, content):
        raise ValidationError(
            "sites.not_dynamic",
            "This site is not a dynamic site — it has no live data store to read.",
        )
    return content, _dynamic_objects(content)


# The reason a project site's data reads unavailable before its first publish: the
# d1-drizzle recipe is applied, but the database is created on publish.
_DATA_NOT_PUBLISHED = "not_published"


def _is_project_pocket(pocket: dict[str, Any]) -> bool:
    return normalize_engine(pocket.get("engine")) == "project"


async def _project_database_id(workspace_id: str, pocket_id: str, pocket: dict[str, Any]) -> str:
    """The real D1 id a ``project`` site's data lives in, or "" before publish creates it.

    Raises ValidationError("sites.not_dynamic") when the site has no database at all
    (``engines.site_has_database`` over the Site's D1 id and the pocket's recipes), the
    same answer a static site gets. A stored id equal to the legacy derived placeholder
    was never created on Cloudflare (``binding_provisioner`` replaces it), so it reads
    as "" too. The Site read is workspace-filtered."""
    doc = await _canonical_site_doc(workspace_id, pocket_id)
    stored = ((getattr(doc, "d1_database_id", "") or "") if doc is not None else "").strip()
    site_meta = pocket.get("siteMeta") or pocket.get("site_meta")
    if not site_has_database(d1_database_id=stored, site_meta=site_meta):
        raise ValidationError("sites.not_dynamic", "This site has no database to read.")
    if not stored or stored == _derive_d1_database_id(workspace_id, pocket_id):
        return ""
    return stored


def _clamp_rows(limit: int | None) -> int:
    """The row count one table read returns: the caller's ``limit`` up to the cap."""
    cap = _data_row_limit()
    return min(limit, cap) if limit and limit > 0 else cap


def _table_columns(obj: dict[str, Any]) -> list[str]:
    """The declared column names of a spec ``objects`` table (DS-3). ``fields`` is
    a {column: type} map; an absent / malformed ``fields`` yields no columns."""
    fields = obj.get("fields")
    return list(fields.keys()) if isinstance(fields, dict) else []


async def list_site_data_tables(
    *, workspace_id: str, user_id: str, pocket_id: str, _cloudflare: Any | None = None
) -> SiteDataTablesResponse:
    """List a dynamic or project site's tables for the operator data-view (DS-3).

    A ``project`` site (engine ``project`` with a D1, the d1-drizzle recipe) has no
    declared ``objects``: its tables are introspected from the live database
    (``project_data.describe_tables``). Before its first publish the database does
    not exist yet, so it answers ``available=False`` / ``reason="not_published"``
    with no tables; local mode answers ``live_on_cloudflare_only`` with no tables. A
    project without a database is ``sites.not_dynamic``, like a static site. The
    rest of this docstring is the dynamic lane.

    Backs ``GET /sites/by-pocket/{pocket_id}/data``. The table LIST is always read
    from the pocket spec's ``objects`` (the declared D1 tables), so it is populated
    even when the live D1 data is not reachable. ``available`` reflects whether the
    ROWS behind those tables can actually be read:
      * in local/dev mode (``_local_mode()`` — PAW_SITES_LOCAL=1 or no
        PAW_CF_ACCOUNT_ID) there is no live D1, so ``available`` is False with
        ``reason="live_on_cloudflare_only"``; the UI still shows the schema and an
        explanatory empty state instead of erroring;
      * with a live Cloudflare deploy, ``available`` is True (the per-table read
        then returns rows).

    A NON-dynamic pocket raises ValidationError("sites.not_dynamic") → 400 (no data
    store). A missing / access-denied pocket surfaces as 404 / 403 via the pockets
    service. Tenant-scoped: the pockets read scopes on ``user_id``; the D1 id (when
    a live read happens) is derived per (workspace, pocket)."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket = await pockets_service.get(pocket_id, user_id)
    if _is_project_pocket(pocket):
        return await _list_project_data_tables(
            workspace_id=workspace_id, pocket_id=pocket_id, pocket=pocket, cf=_cloudflare
        )
    _spec, objects = _dynamic_objects_of(pocket)
    tables = [
        SiteDataTableInfo(
            name=obj["name"],
            fields=obj.get("fields") if isinstance(obj.get("fields"), dict) else {},
            primary_key=obj.get("primaryKey") if isinstance(obj.get("primaryKey"), str) else "",
        )
        for obj in objects
    ]
    available = not _local_mode()
    return SiteDataTablesResponse(
        pocket_id=pocket_id,
        available=available,
        reason="" if available else _DATA_UNAVAILABLE_LOCAL,
        tables=tables,
    )


async def _list_project_data_tables(
    *, workspace_id: str, pocket_id: str, pocket: dict[str, Any], cf: Any | None
) -> SiteDataTablesResponse:
    """The project lane of ``list_site_data_tables``: tables introspected from D1."""
    from pocketpaw_ee.sites import project_data

    db_id = await _project_database_id(workspace_id, pocket_id, pocket)
    if _local_mode() and cf is None:
        return SiteDataTablesResponse(
            pocket_id=pocket_id, available=False, reason=_DATA_UNAVAILABLE_LOCAL
        )
    if not db_id:
        return SiteDataTablesResponse(
            pocket_id=pocket_id, available=False, reason=_DATA_NOT_PUBLISHED
        )
    described = await project_data.describe_tables(cf or _cf_client(), db_id)
    return SiteDataTablesResponse(
        pocket_id=pocket_id,
        available=True,
        reason="",
        tables=[SiteDataTableInfo(**t) for t in described],
    )


async def read_site_data_table(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    table: str,
    limit: int | None = None,
    offset: int = 0,
    _cloudflare: Any | None = None,
) -> SiteDataRowsResponse:
    """Read the rows of ONE table of a dynamic or project site's D1 (DS-3).

    Rows are capped at ``limit`` (itself capped by ``_data_row_limit()``) starting at
    ``offset``. On every lane, an auth table's credential columns read ``•••``
    (``project_data.mask_rows``). A ``project`` site validates ``table`` against the
    tables its database actually has (``project_data.read_table``) and takes its
    columns from ``PRAGMA table_info``; before publish it answers ``available=False``
    / ``reason="not_published"``, in local mode ``live_on_cloudflare_only``, both
    with no columns. The rest of this docstring is the dynamic lane.

    Backs ``GET /sites/by-pocket/{pocket_id}/data/{table}``. The flow:
      1. resolve the pocket's declared ``objects`` (a non-dynamic pocket → 400);
      2. VALIDATE ``table`` against those declared names — an unknown table raises
         NotFound("site_table") → 404. This is the SQL-safety gate: the table
         identifier reaching the query is ALWAYS one of the spec's known object
         names, never attacker-supplied free text, so it is safe to embed as the
         FROM identifier (D1 / SQLite cannot bind an identifier as a placeholder).
         Every VALUE still binds through ``params``; the only interpolated token is
         this whitelisted identifier;
      3. in local/dev mode (``_local_mode()``) there is NO live D1 — return a clean
         ``available=False`` / ``reason="live_on_cloudflare_only"`` shape with the
         table's declared ``columns`` and empty ``rows`` (the UI degrades cleanly);
      4. otherwise derive the D1 database id (the Site doc's ``d1_database_id`` if
         present — DS-2 forward-compat — else the deterministic
         ``_derive_d1_database_id``) and run a bounded ``SELECT * FROM <table>
         LIMIT ?`` via the Cloudflare D1 query API, returning the rows.

    The row count is capped (``_data_row_limit()``) so the data-view stays a
    recent-records list, not an unbounded export. Tenant-scoped: the pockets read
    scopes on ``user_id``; the D1 id is per (workspace, pocket), and the Site doc
    read filters on ``workspace`` — a foreign workspace cannot read another
    tenant's data. ``_cloudflare`` is injectable so the path is unit-testable
    without a live D1."""
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.sites import project_data

    pocket = await pockets_service.get(pocket_id, user_id)
    if _is_project_pocket(pocket):
        db_id = await _project_database_id(workspace_id, pocket_id, pocket)
        local = _local_mode() and _cloudflare is None
        if local or not db_id:
            return SiteDataRowsResponse(
                pocket_id=pocket_id,
                table=table,
                available=False,
                reason=_DATA_UNAVAILABLE_LOCAL if local else _DATA_NOT_PUBLISHED,
            )
        columns, rows = await project_data.read_table(
            _cloudflare or _cf_client(), db_id, table, limit=_clamp_rows(limit), offset=offset
        )
        return SiteDataRowsResponse(
            pocket_id=pocket_id, table=table, available=True, reason="", columns=columns, rows=rows
        )
    _spec, objects = _dynamic_objects_of(pocket)

    # SQL-safety gate: the requested table MUST be one of the spec's declared
    # object names. An unknown table is a 404 — never reaches a query, never
    # interpolated. ``next`` finds the matching object (for its declared columns).
    target = next((obj for obj in objects if obj.get("name") == table), None)
    if target is None:
        raise NotFound("site_table", table)
    columns = _table_columns(target)

    # Local/dev mode: no live D1 to read. Degrade cleanly — list the declared
    # columns from the spec, return no rows, and say why.
    if _local_mode() and _cloudflare is None:
        return SiteDataRowsResponse(
            pocket_id=pocket_id,
            table=table,
            available=False,
            reason=_DATA_UNAVAILABLE_LOCAL,
            columns=columns,
            rows=[],
        )

    # Resolve the D1 database id: prefer a stored id (DS-2's Site.d1_database_id,
    # via getattr so this branch builds without DS-2), else derive it
    # deterministically so the READ targets the SAME db a deploy bound.
    doc = await _canonical_site_doc(workspace_id, pocket_id)
    stored_db_id = getattr(doc, "d1_database_id", "") if doc is not None else ""
    db_id = stored_db_id or _derive_d1_database_id(workspace_id, pocket_id)

    cf = _cloudflare or _cf_client()
    # ``table`` is whitelisted above (it equals a declared object name) AND quoted, so
    # a name like ``order`` or one carrying a quote reads as an identifier — SQLite/D1
    # cannot bind an identifier as a placeholder. The LIMIT VALUE binds via ``params``.
    ident = project_data.quote_ident(table)
    sql = f"SELECT * FROM {ident} LIMIT ?"  # noqa: S608 — table is whitelisted + quoted
    params: list[Any] = [_clamp_rows(limit)]
    if offset > 0:
        sql += " OFFSET ?"
        params.append(offset)
    rows = await cf.query_d1(database_id=db_id, sql=sql, params=params)
    return SiteDataRowsResponse(
        pocket_id=pocket_id,
        table=table,
        available=True,
        reason="",
        columns=columns,
        rows=project_data.mask_rows(table, rows),
    )


async def pocket_status(*, workspace_id: str, pocket_id: str) -> SiteStatusResponse:
    """Derive a pocket's draft/published + is_live state from the BRANCH version
    pointers AND the real Site deploy state — NOT from "a Site doc exists".

    BP-2 / #1345 fixes the "Live badge lies" bug: before, a Site doc was enough to
    read published+live, but a Site was stamped ``deployed`` the instant it was
    created, so a never-deployed / draft pocket reported live and the preview
    pointed at a dead URL. Now:

      * ``status`` is "published" when a published version pointer exists
        (``versions.get_published(scope_type="pocket", scope_id=pocket_id)``).
        Backward compat: a Site doc that was deployed BEFORE BP-1 (so it has no
        version rows) still reads "published" — the deployed Site is itself the
        evidence a publish happened. With neither, the pocket reads "draft".
      * ``has_unpublished_changes`` is True when a draft version is NEWER than the
        published one (or a draft exists with nothing published yet) — the edits a
        publish would ship.
      * ``is_live`` is the ONLY signal that earns a "Live" badge: it requires the
        pocket to be published AND a real successful deploy, read from the Site
        doc's ``deployed`` flag (publish only persists the Site doc, with
        ``deployed=True``, AFTER the deploy succeeds — never optimistically). No
        published version + a deployed Site (the legacy case) is still live.
      * ``site_id`` carries the deployed Site's id when one exists.

    Tenant-scoped on ``workspace`` for the Site read (the compound index serves
    it). No Cloudflare call — just persisted state. Versioning is an additive
    layer, so a versions read failure degrades to the Site-doc signal rather than
    breaking the status read.

    PERF-1: the read is now the CANONICAL Site doc for (workspace, pocket_id), not
    an arbitrary ``find_one`` across dupes. With stable identity a pocket has ONE
    doc; but PERF-1 does NOT migrate the dupes the old minting left behind (that's
    PERF-2), so to fix the stale-live-link bug today we pick the canonical doc
    deterministically — the stable-id doc when present, else the newest doc that
    actually carries a url — and surface its (non-null, latest) ``url`` so the live
    link no longer points at a stale ``url=None`` row.
    """
    doc = await _canonical_site_doc(workspace_id, pocket_id)

    published_no: int | None = None
    draft_no: int | None = None
    try:
        from pocketpaw_ee.versions import service as versions_service

        # The BP-1 pointer reads key only on (scope_type, scope_id) — they are
        # artifact-generic and do NOT take workspace_id. A pocket_id is globally
        # unique and belongs to one workspace, so a row's stored ``workspace_id``
        # is the owner's; we ignore any pointer whose workspace does not match
        # this caller's so a foreign workspace cannot read another tenant's
        # published/draft state through a known pocket id (tenant isolation, the
        # same guarantee the workspace-scoped Site read gives).
        published = await versions_service.get_published(
            scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id
        )
        draft = await versions_service.get_draft(scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id)
        if published is not None and published.workspace_id == workspace_id:
            published_no = published.version_no
        if draft is not None and draft.workspace_id == workspace_id:
            draft_no = draft.version_no
    except Exception:  # noqa: BLE001 — versions read is best-effort
        logger.warning(
            "versions: failed to read pointers for pocket %s status — "
            "falling back to the Site-doc signal",
            pocket_id,
            exc_info=True,
        )

    # Published when a published version pointer exists, OR (backward compat) a
    # Site doc was already deployed before BP-1 ever recorded a version.
    has_published = published_no is not None or (doc is not None and doc.deployed)
    status = "published" if has_published else "draft"

    # Unpublished edits: a draft strictly newer than the published version, or a
    # draft with nothing published yet.
    has_unpublished_changes = draft_no is not None and (
        published_no is None or draft_no > published_no
    )

    # Live requires published AND a real successful deploy (the Site doc's
    # ``deployed``). A draft-only pocket, or a published pocket whose deploy
    # failed (no Site doc), is not live.
    deployed = bool(doc is not None and doc.deployed)
    is_live = has_published and deployed

    # P2b: surface the canonical doc's last-deploy time so the builder/gallery can
    # render "Last deployed <time>" without a second fetch. None when the pocket has
    # no deployed site or the doc predates the field (a pre-P2b row).
    deployed_at = getattr(doc, "deployed_at", None) if doc is not None else None

    # DS-1a/SR-9: resolve the source pocket's authoring pattern + engine so a
    # by-pocket status read can badge a dynamic site AND its engine too. Each is
    # ONE read, tenant-scoped; "" when the pocket has no value or could not be
    # resolved (empty-safe).
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    # The workspace's site-slot arithmetic, so the Billing tab can say whether the
    # NEXT publish is carried by the plan or costs credits. Counted here rather
    # than derived on the client, which would mean re-implementing "which rail
    # counts as a slot" in TypeScript — the rule that decides whether a customer
    # is charged.
    _plan_slots_used, _plan_slots_allowance = await plan_site_slots(workspace_id)

    # Bound to a local so the None-narrowing is visible to the type checker.
    # Inlined as a conditional on ``getattr(doc, "renewal_date", None)`` it read
    # fine and mypy could not follow it, because narrowing does not survive a
    # getattr — the same reason the paid-grant branch further up is written out
    # rather than short-circuited.
    _status_renewal = doc.renewal_date if doc is not None else None
    _status_renewal_iso = utc_iso(_status_renewal)

    # The plan's DISPLAY name for the same copy. Best-effort: a name that will not
    # resolve is a phrasing problem on one line, not a reason to fail a status read
    # the whole builder polls.
    _workspace_plan_name = ""
    try:
        from pocketpaw_ee.cloud.billing import plans as _plan_catalog
        from pocketpaw_ee.cloud.entitlements import service as _ent_service

        _ent = await _ent_service.resolve_entitlements(workspace_id)
        _tier = _plan_catalog.get_plan(_ent.plan)
        _workspace_plan_name = getattr(_tier, "display_name", "") or ""
    except Exception:  # noqa: BLE001 — a nicer sentence is not worth a failed read
        logger.debug("sites.status: could not resolve the workspace plan name", exc_info=True)

    patterns = await pockets_service.patterns_for_pockets(workspace_id, [pocket_id])
    pattern = patterns.get(pocket_id) or ""
    engines = await pockets_service.engines_for_pockets(workspace_id, [pocket_id])
    engine = engines.get(pocket_id) or ""
    capabilities = (
        await _capabilities_for_pockets(
            workspace_id,
            engines,
            {pocket_id: (getattr(doc, "d1_database_id", "") or "") if doc is not None else ""},
        )
    ).get(pocket_id)

    # PP-2: verification of the CURRENT source, counts only (contract §6). The summary
    # never raises and never carries a message — see verify.status_summary.
    from pocketpaw_ee.sites import verify as _verify
    from pocketpaw_ee.sites.dto import SiteVerificationSummary

    _verification = SiteVerificationSummary(
        **(await _verify.status_summary(workspace_id=workspace_id, pocket_id=pocket_id))
    )

    # Is the agent run that created this site still building it? Self-healed here
    # (lookups only when the row is generating/waiting); None for a live site.
    from pocketpaw_ee.sites import generation as _generation

    if doc is not None:
        await _generation.resolve(workspace_id, [doc])
    _gen, _gen_session = _generation.wire_fields(doc) if not is_live else (None, None)

    return SiteStatusResponse(
        pocket_id=pocket_id,
        status=status,
        is_live=is_live,
        has_unpublished_changes=has_unpublished_changes,
        site_id=str(doc.id) if doc is not None else None,
        # PERF-1: surface the canonical doc's live url so the builder/gallery link to
        # the address the latest build actually serves at, not a stale ``url=None``
        # dupe. None when the pocket has no deployed site.
        url=(doc.url or None) if doc is not None else None,
        deployed_at=utc_iso(deployed_at),
        pattern=pattern,
        engine=engine,
        capabilities=capabilities,
        # SC-1: the same screenshot the list row carries, so a by-pocket status
        # read can show the page too. None when there is no deployed site, no
        # capture has landed yet, or the doc predates the field.
        preview_image_url=(getattr(doc, "preview_image_url", "") or None)
        if doc is not None
        else None,
        # 2026-09-02: the same icon the list row carries, so a by-pocket status read
        # can show the site's own mark too. None when there is no Site doc, no
        # lookup has landed, or the site declares no icon we can use.
        favicon_url=(getattr(doc, "favicon_url", "") or None) if doc is not None else None,
        # SL-3: the build lane's state on the read a builder polls BY POCKET. This is
        # the only GET keyed on a pocket id, so a client watching a build it just
        # triggered has nowhere else to look — without these it would have to fetch the
        # whole gallery list to find one site's build state.
        #
        # A pocket with NO Site doc reads the "no build" defaults rather than null: a
        # draft that has never been published has not got a failed build, it has got no
        # build, and those must not look the same to a badge.
        build_status=getattr(doc, "build_status", "none") if doc is not None else "none",
        build_reason=getattr(doc, "build_reason", None) if doc is not None else None,
        build_job_id=getattr(doc, "build_job_id", None) if doc is not None else None,
        generation=_gen,
        generation_session_id=_gen_session,
        # The billing state the Billing tab has always asked this read for and
        # never received. Read off the same ``doc``, so it costs no extra query.
        #
        # ``period_paid_usd`` is the one that has to be here rather than only on
        # the gallery row: the panel subtracts it to quote what a plan CHANGE
        # costs, and the summary it was falling back to is a fetch behind the
        # publish that just moved it.
        plan_tier=(getattr(doc, "plan_tier", "") or "") if doc is not None else "",
        subscription_status=(
            (getattr(doc, "subscription_status", "none") or "none") if doc is not None else "none"
        ),
        renewal_date=_status_renewal_iso,
        period_paid_usd=int(getattr(doc, "period_paid_usd", 0) or 0) if doc is not None else 0,
        plan_cancels_at_period_end=(
            bool(getattr(doc, "plan_cancels_at_period_end", False)) if doc is not None else False
        ),
        billing_rail=(getattr(doc, "billing_rail", "") or "") if doc is not None else "",
        plan_sites_used=_plan_slots_used,
        plan_sites_included=_plan_slots_allowance,
        workspace_plan_name=_workspace_plan_name,
        verification=_verification,
    )


async def _destructive_review(
    *, workspace_id: str, pocket_id: str, content: Any, cloudflare: Any | None
) -> tuple[list[dict[str, str]], str]:
    """``(findings, check)`` for a review card: the draft's pending project migrations
    that would delete rows the site's D1 holds (``project_d1.find_destructive``).

    ``check`` is "none" (no migrations, or no database created yet), "ok" (checked;
    ``findings`` may be empty) or "failed" (could not check). A failed check records
    nothing, so an approve confirms nothing and a destructive migration is refused at
    deploy time instead of slipping through unseen. The Site read is workspace-scoped."""
    from pocketpaw_ee.sites import project_d1

    try:
        migrations = project_d1.migrations_from_source(content if isinstance(content, dict) else {})
    except ValidationError:
        return [], "failed"
    if not migrations:
        return [], "none"
    doc = await _canonical_site_doc(workspace_id, pocket_id)
    db_id = ((getattr(doc, "d1_database_id", "") or "") if doc is not None else "").strip()
    if not db_id or db_id == _derive_d1_database_id(workspace_id, pocket_id):
        return [], "none"
    try:
        cf = cloudflare or (None if _local_mode() else _cf_client())
        if cf is None:
            return [], "failed"
        return await project_d1.find_destructive(cf, db_id, migrations), "ok"
    except Exception:  # noqa: BLE001 - a review card still files; the deploy re-checks
        logger.warning(
            "sites.request_publish: could not check pocket %s for destructive migrations",
            pocket_id,
            exc_info=True,
        )
        return [], "failed"


def _reviewed_content_hash(pocket: dict[str, Any] | None) -> str:
    """``verify.publish_content_hash`` of a pocket, "" when it cannot be read."""
    if pocket is None:
        return ""
    from pocketpaw_ee.sites import verify

    try:
        return verify.publish_content_hash(pocket)
    except Exception:  # noqa: BLE001 - the approve then checks the draft head instead
        logger.warning("sites.publish: no content hash for %s", pocket.get("id"), exc_info=True)
        return ""


async def request_publish_pocket(
    *,
    workspace_id: str,
    user_id: str,
    pocket_id: str,
    _cloudflare: Any | None = None,
) -> Any:
    """Submit a pocket's current draft for human review (BP-4 Part C).

    The clean entry to the Branch-primitive MERGE GATE: instead of a client
    hand-building the Instinct ``_artifact_change`` proposal (and getting the
    blob shape / tenancy wrong), it POSTs here and the SERVER constructs the
    review Action via the Instinct store. The created Action is the gate item an
    operator approves in The Tray; approving it dispatches BP-3's merge executor
    (publish the candidate version + deploy), so this is the request-publish →
    review → approve → published round-trip's first step.

    The versionable artifact behind a Paw Site is the source pocket
    (scope_type="pocket", scope_id=pocket_id — the same scope BP-2 keys site
    versions on). The proposal's ``_artifact_change`` blob carries:
      * ``from_version_id`` — the currently published version id (or None when
        nothing is live yet — a first publish);
      * ``to_version_id``   — the current DRAFT version id (the working copy the
        operator is being asked to take live).

    Tenancy: the blob's ``workspace`` is stamped with ``workspace_id`` (NEVER
    empty — BP-3's ``_assert_artifact_change_workspace`` hard-403s an empty
    workspace claim, so a real workspace MUST be set here for the gate to ever
    approve). The caller passes its ``ctx.workspace_id``.

    P0b — SELF-HEAL legacy sites: a site published before BP-1 has ZERO
    ``artifact_versions`` rows, so ``get_draft`` returns None even though the
    pocket has live content. Rather than 400, this BACKFILLS a draft snapshot of
    the pocket's current content (via ``_ensure_pocket_draft``) and proceeds. The
    400 is kept ONLY for a genuinely empty / nonexistent pocket (nothing to
    snapshot) or a foreign-workspace draft (tenant isolation).

    Raises ``ValueError`` when there is NO current draft to publish AND none can
    be backfilled (the router maps it to a 4xx — there is nothing to submit for
    review). A missing / access-denied pocket surfaces via the pockets service
    (NotFound, swallowed by the best-effort backfill) → still no draft → 400.
    """
    from pocketpaw.instinct.models import (
        ActionCategory,
        ActionPriority,
        ActionTrigger,
    )
    from pocketpaw.stores import get_instinct_store
    from pocketpaw_ee.versions import service as versions_service

    draft = await versions_service.get_draft(scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id)
    if draft is None or draft.workspace_id != workspace_id:
        # P0b — a site PUBLISHED before BP-1 has ZERO artifact_versions rows, so it
        # has no draft lineage at all. That is NOT "nothing to review": the pocket
        # still has live content the operator wants to submit. BACKFILL a draft
        # snapshot of the pocket's CURRENT content (reusing ``_ensure_pocket_draft``,
        # which reads the engine + content via the pockets service and writes a draft
        # only when none exists), then re-read. This self-heals the legacy site so
        # Submit-for-review works on the first click instead of 400'ing — and the
        # edits no longer leak to live, because they land on a draft the merge gate
        # must approve. A genuinely empty / nonexistent pocket still has nothing to
        # snapshot (``_ensure_pocket_draft`` swallows the pockets-service NotFound),
        # so ``get_draft`` stays None below and we keep the 400.
        await _ensure_pocket_draft(workspace_id=workspace_id, user_id=user_id, pocket_id=pocket_id)
        draft = await versions_service.get_draft(scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id)

    if draft is None or draft.workspace_id != workspace_id:
        # Still nothing after the backfill attempt — a genuinely empty / nonexistent
        # pocket, or a foreign-workspace draft (tenant isolation, the same guard
        # ``pocket_status`` applies). Nothing to review.
        raise ValueError(f"no draft version to publish for pocket {pocket_id} — nothing to review")

    published = await versions_service.get_published(
        scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id
    )
    from_version_id = (
        str(published.id)
        if published is not None and published.workspace_id == workspace_id
        else None
    )
    to_version_id = str(draft.id)

    # The merge-gate blob. Shape MUST match BP-3's ``_artifact_change_blob``
    # (instinct/router.py) + the executor's reader exactly: the executor pulls
    # scope_type/scope_id/workspace/to_version_id off it on approve. ``branch``
    # is "main" (the published lineage — this is a publish, not a candidate
    # branch). ``workspace`` is the canonical key; the executor also accepts
    # ``workspace_id`` as an alias.
    blob = {
        "schema": 1,
        "scope_type": _VERSION_SCOPE_TYPE,
        "scope_id": pocket_id,
        "branch": "main",
        "from_version_id": from_version_id,
        "to_version_id": to_version_id,
        "workspace": workspace_id,
        "user_id": user_id,
        "correlation_id": None,
        "proposed_event_id": None,
    }
    # A project draft whose migrations would delete stored rows: recorded here so the
    # Tray can show them, and pinned on approve (``instinct.router``) so an edit
    # cannot widen them. Only an individual approve turns these keys into the
    # migrator's confirm (``versions.instinct_executor``).
    destructive, destructive_check = await _destructive_review(
        workspace_id=workspace_id,
        pocket_id=pocket_id,
        content=draft.content,
        cloudflare=_cloudflare,
    )
    blob["destructive_migrations"] = destructive
    blob["destructive_check"] = destructive_check
    # What the publish gate would refuse, worded for the owner, so the card says it
    # before anyone approves. The approve checks again (the draft may change); only an
    # individual approve with ``confirm_placeholders`` publishes past it.
    from pocketpaw_ee.sites import publish_gate

    gated_pocket, findings, _skipped = await publish_gate.pocket_check(
        pocket_id=pocket_id, user_id=user_id
    )
    blob["publish_findings"] = findings
    # The content this card reviews. The approve refuses the card once the pocket holds
    # anything else (``versions.instinct_executor``), so an edit after the review is
    # never shipped under it. "" (unreadable, or an engine with no content hash) falls
    # back to the draft-head check there.
    blob["reviewed_content_hash"] = _reviewed_content_hash(gated_pocket)
    description = (
        "Take the current draft of this site live. Approving merges the "
        "reviewed version and deploys it."
    )
    if findings:
        description += " NOT READY YET: " + " ".join(f["message"] for f in findings[:10])
        if len(findings) > 10:
            description += f" (and {len(findings) - 10} more)"
    if destructive:
        lost = ", ".join(sorted({d["table"] for d in destructive}))
        description += (
            f" WARNING: approving also runs migrations that permanently delete data "
            f"this site holds (tables: {lost}). "
            + " ".join(f"{d['migration']}: {d['statement']}" for d in destructive)
        )

    # ISO: scope the store to the caller's workspace (this can run on an HTTP
    # path with no ``current_workspace`` ContextVar) so the publish proposal
    # lands in the tenant's file.
    store = get_instinct_store(workspace_id=workspace_id or None)
    action = await store.propose(
        pocket_id=pocket_id,
        title="Publish site changes"
        + (" (deletes data)" if destructive else "")
        + (" (needs fixes)" if findings else ""),
        description=description,
        recommendation=(
            "Check the data the migrations delete, then approve this card on its own."
            if destructive
            else "Fix what the card lists and ask again. To take it live as it is, approve "
            "this card on its own: it then shows what is blocking and a Publish anyway button."
            if findings
            else "Review the draft, then approve to publish."
        ),
        trigger=ActionTrigger(
            type="user",
            source="request-publish",
            reason="Operator requested the pocket's draft be published for review",
        ),
        category=ActionCategory.WORKFLOW,
        priority=ActionPriority.MEDIUM,
        parameters={"_artifact_change": blob},
        workspace_id=workspace_id,
        scope_type=_VERSION_SCOPE_TYPE,
    )
    return action


async def list_for_workspace(workspace_id: str) -> list[SiteResponse]:
    """The gallery / listSites read: the workspace's Site cards, newest first.

    PERF-2: filters out ARCHIVED docs so each pocket shows exactly one card. The
    pre-PERF-1 minting left a pile of duplicate Site docs per pocket (one pocket
    had 14), all of which this read listed → the gallery duplicated. The dedupe
    migration (``sites.dedupe``) keeps ONE canonical doc per pocket active and
    tombstones the rest with ``archived=True``; excluding them here collapses the
    gallery to one card per pocket. ``archived: {"$ne": True}`` (not ``False``)
    so docs predating the field — which have no ``archived`` key in Mongo — still
    count as active.

    DS-1a: each card also carries its source pocket's authoring ``pattern``
    ("dynamic" | "landing" | ...) so the frontend can badge dynamic sites. The
    pattern lives on the source Pocket, not the Site, so it is resolved in ONE
    batch read (``pockets_service.patterns_for_pockets`` — no N+1) keyed on the
    listed pockets, then attached per card. A pocket with no pattern (or one that
    could not be resolved) reads "" so the gallery is empty-safe.
    """
    cursor = _SiteDoc.find({"workspace": workspace_id, "archived": {"$ne": True}}).sort(
        -_SiteDoc.createdAt
    )  # type: ignore[operator]
    docs = [doc async for doc in cursor]
    # ONE cross-entity read per field for every card's pattern + engine (no
    # per-site fetch). The Pocket reads stay in the pockets service (entity
    # isolation) — this service never imports the Pocket model. SR-9 adds the
    # engine resolution alongside DS-1a's pattern; each is a single projected
    # $in query keyed on the listed pockets.
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    pocket_ids = [doc.pocket_id for doc in docs]
    patterns = await pockets_service.patterns_for_pockets(workspace_id, pocket_ids)
    engines = await pockets_service.engines_for_pockets(workspace_id, pocket_ids)
    capabilities = await _capabilities_for_pockets(
        workspace_id,
        engines,
        {doc.pocket_id: getattr(doc, "d1_database_id", "") or "" for doc in docs},
    )
    # Self-heal the ``generation`` flag of rows still generating/waiting: one batched
    # lookup for all of them, nothing at all when no row is.
    from pocketpaw_ee.sites import generation as _generation

    await _generation.resolve(workspace_id, docs)
    responses: list[SiteResponse] = []
    for doc in docs:
        resp = _to_response(
            doc,
            patterns.get(doc.pocket_id) or "",
            engines.get(doc.pocket_id) or "",
            capabilities.get(doc.pocket_id),
        )
        resp.generation, resp.generation_session_id = _generation.wire_fields(doc)
        responses.append(resp)
    return responses


async def _capabilities_for_pockets(
    workspace_id: str,
    engines: dict[str, str | None],
    d1_database_ids: dict[str, str],
) -> dict[str, dict[str, bool]]:
    """``engines.site_capabilities`` for every pocket ``engines_for_pockets`` resolved,
    with ``has_database`` from the Site's own D1 id and the pocket's database inputs
    (ONE extra projected read for the whole batch). A pocket that did not resolve is
    absent, so its response reads ``capabilities: None`` like its ``engine: ""``."""
    if not engines:
        return {}
    from pocketpaw_ee.cloud.pockets import service as pockets_service

    inputs = await pockets_service.site_database_inputs_for_pockets(workspace_id, list(engines))
    return {
        pocket_id: site_capabilities(
            engine,
            has_database=site_has_database(
                d1_database_id=d1_database_ids.get(pocket_id),
                **inputs.get(pocket_id, {}),
            ),
        )
        for pocket_id, engine in engines.items()
    }


async def site_pocket_ids(workspace_id: str) -> set[str]:
    """Return the set of ``pocket_id``s that have a published Site in this
    workspace.

    Lets the /pockets gallery hide pockets that have been published as a Site
    (they show under /sites instead) WITHOUT the pockets service importing the
    Site Beanie model — the Site read stays in this service, which is the sole
    owner of Site reads (entity isolation). Tenant-scoped on ``workspace``.

    PERF-2: excludes ARCHIVED dupes (``archived: {"$ne": True}``) so the set is
    keyed on pockets that still have an ACTIVE Site — a fully-archived pocket
    would be wrong to hide from the /pockets gallery. Pre-field docs (no
    ``archived`` key) still count as active.

    Projected to ``pocket_id``: a Site doc carries its deploy history, pages and
    kb sources, and this runs on every ``GET /pockets`` to read one string.
    """
    cursor = _SiteDoc.get_pymongo_collection().find(
        {"workspace": workspace_id, "archived": {"$ne": True}},
        {"_id": 0, "pocket_id": 1},
    )
    return {row["pocket_id"] async for row in cursor if row.get("pocket_id")}


async def site_billing_for_pockets(
    workspace_id: str, pocket_ids: list[str]
) -> dict[str, tuple[str | None, str]]:
    """``{pocket_id: (plan_tier, subscription_status)}`` of each pocket's canonical Site.

    The per-site billing fields the pockets service needs to answer "may this
    pocket's source go out" (``entitlements.service.site_code_entitled``), read here
    because this service is the sole owner of Site reads. ONE query for a whole
    gallery page, so the pockets list pays no per-row lookup. A pocket with no Site
    row is absent from the result.

    Picks the row ``_canonical_site_doc`` would when legacy dupes exist: the
    stable-id row (a transferred row keeps its minted id), else the newest row with
    a url, else the newest. Projected to the fields that choice and the answer need.
    Tenant-scoped on ``workspace``.
    """
    if not workspace_id or not pocket_ids:
        return {}
    cursor = _SiteDoc.get_pymongo_collection().find(
        {"workspace": workspace_id, "pocket_id": {"$in": list(pocket_ids)}},
        {
            "pocket_id": 1,
            "plan_tier": 1,
            "subscription_status": 1,
            "archived": 1,
            "identity_workspace": 1,
            "url": 1,
            "createdAt": 1,
        },
    )
    by_pocket: dict[str, list[dict[str, Any]]] = {}
    async for row in cursor:
        if row.get("pocket_id"):
            by_pocket.setdefault(row["pocket_id"], []).append(row)

    def _created(row: dict[str, Any]) -> datetime:
        stamp = row.get("createdAt")
        return stamp.replace(tzinfo=None) if isinstance(stamp, datetime) else datetime.min

    out: dict[str, tuple[str | None, str]] = {}
    for pocket_id, rows in by_pocket.items():
        moved = next(
            (
                r
                for r in rows
                if r.get("archived") is False
                and r.get("identity_workspace") not in ("", None, workspace_id)
            ),
            None,
        )
        stable_id = moved["_id"] if moved is not None else _live_object_id(workspace_id, pocket_id)
        chosen = next((r for r in rows if r["_id"] == stable_id), None)
        if chosen is None:
            newest = sorted(rows, key=_created, reverse=True)
            chosen = next((r for r in newest if r.get("url")), newest[0])
        out[pocket_id] = (chosen.get("plan_tier"), chosen.get("subscription_status") or "none")
    return out


async def live_site_for_pocket(*, workspace_id: str, pocket_id: str) -> tuple[str, str] | None:
    """The ACTIVE Site published from this pocket as ``(site_id, name)``, else None.

    The sibling of :func:`site_pocket_ids`, narrowed to one pocket, and it exists for
    the same entity-isolation reason: the pockets service must be able to ask whether
    a pocket still has a site WITHOUT importing the Site model, so the Site read stays
    on this side.

    ``archived: {"$ne": True}`` matches every other gallery read — an archived dedupe
    tombstone is not a live site, and pre-field docs (no ``archived`` key) still count
    as active.

    Deliberately does NOT filter on ``deployed``. A Site row that never reached a live
    deploy can still own a provisioned D1 and a reserved script name, and once the
    pocket is gone nothing can reach that row to clean it up. "Has a Site at all" is
    the honest question here; whether it is currently serving is a different one.
    """
    doc = await _SiteDoc.find_one(
        {"workspace": workspace_id, "pocket_id": pocket_id, "archived": {"$ne": True}}
    )
    if doc is None:
        return None
    return str(doc.id), (doc.name or doc.script_name or "")


async def reserve_local_sites(workspace_id: str | None = None) -> int:
    """Re-serve locally-deployed Paw Sites after a backend restart.

    In LOCAL deploy mode (Phase 3) a published site is served from a per-process
    static server on an EPHEMERAL OS-assigned port that is only started inside
    ``publish``. The built files survive a restart under
    ``local_server.sites_home()/<site_id>/``, but the server does not — so every
    stored ``Site.url`` (``http://127.0.0.1:<old-port>/<site_id>/``) is dead and
    re-publishing one site starts a server on a NEW port, leaving the rest stale.

    This (re)starts the shared static server via ``local_server.ensure_server()``
    and, for each deployed site whose files exist on disk, rewrites the stored
    ``url`` to ``f"{base}/{site_id}/"`` against the now-live base, then saves.
    Returns the count of sites reconciled.

    Scope: ``workspace_id is None`` reconciles ALL workspaces' sites (the boot
    hook path — a restart re-serves everything); a non-None id is tenant-scoped
    to that workspace (the manual POST /sites/reserve path).

    No-op outside local mode: the real Cloudflare path owns its own URLs, so when
    ``_local_mode()`` is False this returns 0 without starting a server. Sites
    with no persisted dir are skipped (nothing to serve)."""
    if not _local_mode():
        return 0

    from pocketpaw_ee.sites import local_server

    base = local_server.ensure_server()
    home = local_server.sites_home()

    # workspace=None → reconcile every tenant's sites (boot hook). A non-None id
    # tenant-filters the read. Both paths only touch deployed sites.
    query: dict[str, Any] = {"deployed": True}
    if workspace_id is not None:
        query["workspace"] = workspace_id

    reconciled = 0
    cursor = _SiteDoc.find(query)
    async for doc in cursor:
        site_id = str(doc.id)
        # Skip sites whose built files are gone — there is nothing to serve, so
        # rewriting the url to a 404-ing path would be worse than leaving it.
        if not (home / site_id).is_dir():
            continue
        fresh_url = f"{base}/{site_id}/"
        if doc.url != fresh_url:
            doc.url = fresh_url
            await doc.save()  # no-event: local-mode URL reconciliation, not a domain mutation
        reconciled += 1
    return reconciled


async def version_history(*, workspace_id: str, pocket_id: str) -> list[Any]:
    """The ordered version timeline for a pocket (BP-4 Part B).

    Backs ``GET /sites/by-pocket/{pocket_id}/versions``: the version log for the
    source pocket (scope_type="pocket"), oldest → newest, tenant-scoped on
    ``workspace_id``. Reads the ArtifactVersion rows directly via
    ``versions.list_versions`` — the rows ARE the ordered log (monotonic
    ``version_no``), so the timeline is exact and current with no projection
    replay. (The VersionProjection is the BP-4 deliverable for the EVENT history
    view — what happened, in order; this endpoint shows the VERSION timeline,
    which the rows serve directly and correctly.)

    Tenant isolation: the BP-1 pointer/log reads key only on
    (scope_type, scope_id) — artifact-generic, no workspace param — so we filter
    the returned rows on the caller's ``workspace_id`` here, exactly as
    ``pocket_status`` does, so a foreign workspace cannot read another tenant's
    history through a known pocket id. Returned oldest → newest (the natural
    reading order for a history view; list_versions returns newest-first).
    """
    from pocketpaw_ee.versions import service as versions_service

    rows = await versions_service.list_versions(
        scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id, branch="main"
    )
    scoped = [r for r in rows if r.workspace_id == workspace_id]
    # list_versions returns newest-first; a timeline reads oldest → newest.
    return list(reversed(scoped))


async def revert_pocket_version(
    *, workspace_id: str, user_id: str, pocket_id: str, version_no: int
) -> Any:
    """Revert a pocket's site to a prior version by ordinal: the History page's Revert.

    Backs ``POST /sites/by-pocket/{pocket_id}/versions/{version_no}/revert``. The
    site IS ``pocket.source`` (``rippleSpec`` on ripple): native-artifact, the
    publish gate, publish and the agent read it. So a revert writes the target
    version's content there first (``pockets_service.restore_version_content``, a
    compare-and-set on the content read below: 409 ``sites.revert_conflict`` when an
    edit landed meanwhile, and that edit stays), then records the revert as a NEW
    draft row on main (``versions.revert``: forward-moving, history stays
    append-only). A project site whose reverted source is the published content
    is reopened like ``open_pocket_draft``, so the builder builds the reverted draft
    instead of showing the live site.

    404 (``NotFound``) for an unknown or another workspace's pocket, 403 without edit
    access (checked by the content write, before any row is recorded). A
    ``version_no`` the pocket does not have in this workspace raises ``ValueError``
    (the router maps it to a 404). Returns the new draft ``ArtifactVersion``.
    """
    from pocketpaw_ee.cloud.pockets import service as pockets_service
    from pocketpaw_ee.versions import service as versions_service

    wire = await pockets_service.get(pocket_id, user_id)
    if wire.get("workspace") != workspace_id:
        raise NotFound("pocket", pocket_id)
    engine = wire.get("engine")
    current = wire.get("source") if is_source_engine(engine) else wire.get("rippleSpec")

    rows = await versions_service.list_versions(
        scope_type=_VERSION_SCOPE_TYPE, scope_id=pocket_id, branch="main"
    )
    target = next(
        (r for r in rows if r.version_no == version_no and r.workspace_id == workspace_id),
        None,
    )
    if target is None:
        raise ValueError(f"no version v{version_no} for pocket {pocket_id} — cannot revert")
    content = dict(target.content) if isinstance(target.content, dict) else {}

    await pockets_service.restore_version_content(
        pocket_id,
        user_id,
        expected=dict(current) if isinstance(current, dict) else None,
        content=content,
    )
    row = await versions_service.revert(
        scope_type=_VERSION_SCOPE_TYPE,
        scope_id=pocket_id,
        workspace_id=workspace_id,
        version_id=str(target.id),
        author=user_id,
    )
    if normalize_engine(engine) == "project":
        await _reopen_reverted_draft(pocket_id, content)
    return row


async def _reopen_reverted_draft(pocket_id: str, source: dict[str, Any]) -> None:
    """Take a reverted project site out of the published view (the registry mark
    ``open_pocket_draft`` sets), so native-artifact builds the draft the revert
    recorded. A no-op when the reverted source is not the published content. Best
    effort: the source is already reverted, and a failed mark leaves the builder on
    the live site until the next edit."""
    from pocketpaw_ee.sites import draft_worker, project_build

    if not draft_worker.enabled():
        return
    try:
        await draft_worker.reopen_for_editing(pocket_id, project_build.project_content_hash(source))
    except Exception:  # noqa: BLE001
        logger.warning("sites.draft: reverted draft of %s not reopened", pocket_id, exc_info=True)


# ---------------------------------------------------------------------------
# Site data export (sites lifecycle wave 1 chunk 2)
# ---------------------------------------------------------------------------
#
# The delete cascade is gated on a READY export. Everything here exists to make
# that gate mean something, which mostly means refusing to produce a bundle we
# cannot vouch for: a dynamic site whose D1 is unreachable must FAIL here rather
# than export zero tables, because an empty bundle satisfies the gate exactly as
# well as a real one and the destroy proceeds either way.


def _export_response(doc: _SiteExportDoc) -> SiteExportResponse:
    return SiteExportResponse(
        id=str(doc.id),
        site_id=doc.site_id,
        pocket_id=doc.pocket_id,
        site_name=doc.site_name,
        status=doc.status,
        error=doc.error,
        size_bytes=doc.size_bytes,
        table_counts=dict(doc.table_counts or {}),
        lead_count=doc.lead_count,
        database_dump=getattr(doc, "database_dump", "") or "",
        # ``createdAt``, not ``created_at``. ``TimestampedDocument`` declares the
        # camelCase field and nothing aliases it, so the snake_case spelling this
        # line carried since the export shipped raised ``AttributeError`` on EVERY
        # call — which meant ``POST /sites/{id}/export`` answered 500 after doing all
        # its work, and the delete lane's forced export could never satisfy its own
        # gate. Nothing caught it because no test had ever built an export response.
        created_at=utc_iso(doc.createdAt),
        expires_at=utc_iso(doc.expires_at),
    )


def _export_adapter() -> Any:
    """The PRIVATE blob adapter the export bytes are written to."""
    from pocketpaw.uploads.factory import build_adapter
    from pocketpaw_ee.sites.artifact_store_s3 import LOCAL_ADAPTER_ROOT

    return build_adapter(LOCAL_ADAPTER_ROOT)


async def create_site_export(
    *, workspace_id: str, user_id: str, site_id: str, _cloudflare: Any | None = None
) -> SiteExportResponse:
    """Capture a site's data to private storage. Raises rather than half-succeeding.

    The row is minted BEFORE the build so a crash leaves a visible ``pending`` /
    ``failed`` export rather than nothing at all — the cascade reads this row, and
    an absent row and a failed one must not look the same to it.
    """
    # ``_load`` carries the tenant scope AND the malformed-id guard (a bad site_id
    # is a 404, not an unhandled InvalidId 500).
    doc = await _load(workspace_id, site_id)

    export = _SiteExportDoc(
        workspace=workspace_id,
        owner=user_id,
        site_id=site_id,
        pocket_id=doc.pocket_id,
        site_name=doc.name or doc.script_name,
        site_url=doc.url,
        status="pending",
    )
    await export.insert()

    tables: dict[str, list[dict[str, Any]]] = {}
    leads: list[dict[str, Any]] = []
    database: dict[str, Any] | None = None
    try:
        _spec, objects = await _dynamic_pocket_objects(
            workspace_id=workspace_id, user_id=user_id, pocket_id=doc.pocket_id
        )
        cf = _cloudflare or (None if _local_mode() else _cf_client())
        if cf is None:
            # The honest refusal. There is no live D1 to read here, so the only
            # truthful outcomes are "fail" or "lie about an empty site".
            raise ExportUnavailable(
                "This site's live data cannot be read from this deployment, so its "
                "data cannot be exported."
            )
        db_id = getattr(doc, "d1_database_id", "") or _derive_d1_database_id(
            workspace_id, doc.pocket_id
        )
        tables = await dump_tables(
            cloudflare=cf,
            database_id=db_id,
            tables=[str(o.get("name") or "") for o in objects if o.get("name")],
        )
    except ValidationError as exc:
        # A STATIC site has no declared objects, which ``_dynamic_pocket_objects``
        # reports as ``sites.not_dynamic``. That is the legitimate empty — no D1
        # exists, so exporting no tables is the truth rather than a failure. Any
        # other ValidationError is a real problem and falls through below.
        if getattr(exc, "code", "") != "sites.not_dynamic":
            await _fail_export(export, exc, site_id)
            raise
        # ...unless the site has its OWN database (a project site): no spec declares
        # its tables, so the whole D1 is dumped as SQL. Without this the export read
        # "ready" with no data and the delete then dropped every row.
        try:
            database = await _project_database_dump(doc, _cloudflare)
        except Exception as dump_exc:
            await _fail_export(export, dump_exc, site_id)
            raise _export_error(dump_exc) from dump_exc
    except Exception as exc:
        await _fail_export(export, exc, site_id)
        raise _export_error(exc) from exc

    try:
        leads = await collect_leads(
            workspace_id=workspace_id, site_id=lead_site_id(doc), lead_model=_LeadDoc
        )
        payload = render_bundle(
            site={
                "id": site_id,
                "name": doc.name,
                "pocket_id": doc.pocket_id,
                "workspace": workspace_id,
                "url": doc.url,
                "script_name": doc.script_name,
            },
            tables=tables,
            leads=leads,
            database=database,
        )
        key = export_key(workspace_id, str(export.id))
        size = await store_export(adapter=_export_adapter(), key=key, payload=payload)
    except Exception as exc:
        await _fail_export(export, exc, site_id)
        raise _export_error(exc) from exc

    export.status = "ready"
    export.storage_key = key
    export.size_bytes = size
    export.table_counts = {name: len(rows) for name, rows in tables.items()}
    export.lead_count = len(leads)
    export.database_dump = "sql" if database is not None else ""
    export.expires_at = datetime.now(UTC) + timedelta(days=retention_days())
    await export.save()
    return _export_response(export)


async def _project_database_dump(doc: _SiteDoc, cloudflare: Any | None) -> dict[str, Any] | None:
    """``{format: "sql", database_id, sql}`` for a site holding a D1 that Cloudflare
    actually created, or None when it has none (no id, or the legacy derived
    placeholder that was never created). Raises ``ExportUnavailable`` when the dump
    cannot be taken; the id comes from the tenant-scoped Site doc, never a caller."""
    db_id = (getattr(doc, "d1_database_id", "") or "").strip()
    if not db_id or db_id == _derive_d1_database_id(doc.workspace, doc.pocket_id):
        return None
    cf = cloudflare or (None if _local_mode() else _cf_client())
    if cf is None:
        raise ExportUnavailable(
            "This site's database cannot be read from this deployment, so its data "
            "cannot be exported."
        )
    try:
        sql = await cf.export_d1_sql(db_id)
    except Exception as exc:  # noqa: BLE001 - re-raised as the honest failure
        raise ExportUnavailable("Could not export this site's database from Cloudflare.") from exc
    return {"format": "sql", "database_id": db_id, "sql": sql}


def _export_error(exc: Exception) -> Exception:
    """Turn a failed export into something the HTTP layer can actually render.

    ``ExportUnavailable`` is a plain ``Exception``, and the cloud error handler maps
    ``CloudError`` only — so re-raising it unchanged answered the request with a bare
    500 and the safe sentence we had just written to the export row never reached the
    caller at all. That is the same shape as the ``InvalidId`` cast this module
    already guards: an ordinary exception escaping a CloudError-only handler.

    A ``CloudError`` (including the ``sites.not_dynamic`` path above) is already
    renderable and passes through untouched, so this only ever promotes the plain
    ones. The message is the same safe text ``_fail_export`` records, never a driver
    or Cloudflare string — every site reader in the workspace can see it.
    """
    if isinstance(exc, CloudError):
        return exc
    message = (
        str(exc)
        if isinstance(exc, ExportUnavailable)
        else "This site's data could not be exported."
    )
    return ValidationError("sites.export_unavailable", message)


async def _fail_export(export: _SiteExportDoc, exc: Exception, site_id: str) -> None:
    """Mark an export failed with a SAFE message and keep the row.

    The row survives on purpose: the cascade reads it, and "no export was ever
    attempted" must not look the same as "the export failed".
    """
    export.status = "failed"
    # ExportUnavailable messages are ours to show. Anything else is reduced to a
    # generic line so a driver or Cloudflare string never reaches a site reader.
    export.error = (
        str(exc)
        if isinstance(exc, ExportUnavailable)
        else "This site's data could not be exported."
    )
    await export.save()
    logger.warning("sites.export failed for site=%s: %s", site_id, exc, exc_info=True)


async def site_export_is_ready(*, workspace_id: str, export_id: str) -> bool:
    """Whether ONE export holds bytes, tenant-scoped. The delete lane's resume check.

    A direct read rather than a scan of ``list_site_exports``: the question is about one
    row, and answering it by listing a workspace's whole export history — then mapping
    every row through a response DTO — does strictly more work and fails on strictly
    more things than the question needs.
    """
    try:
        oid = ObjectId(export_id)
    except (InvalidId, TypeError):
        return False
    doc = await _SiteExportDoc.find_one({"_id": oid, "workspace": workspace_id})
    # ``ready`` and nothing else. A ``pending`` or ``failed`` row records an ATTEMPT,
    # not a copy of anyone's data, and treating either as satisfying the gate is how a
    # delete proceeds over data nobody kept.
    return doc is not None and doc.status == "ready" and bool(doc.storage_key)


async def list_site_exports(*, workspace_id: str, site_id: str = "") -> list[SiteExportResponse]:
    """This workspace's exports, newest first. Optionally narrowed to one site."""
    query: dict[str, Any] = {"workspace": workspace_id}
    if site_id:
        query["site_id"] = site_id
    docs = await _SiteExportDoc.find(query).sort("-createdAt").to_list()
    return [_export_response(d) for d in docs]


async def open_site_export(*, workspace_id: str, export_id: str) -> tuple[str, Any]:
    """Return ``(filename, byte-iterator)`` for a READY export.

    Tenant-scoped on every request: the storage key is never handed to a client, so
    reaching an export always goes through this workspace check rather than through
    possession of a URL.
    """
    try:
        oid = ObjectId(export_id)
    except (InvalidId, TypeError):
        # Same guard _load applies to a site id: a malformed, caller-supplied id
        # means "no such export", not a 500.
        raise NotFound("site_export", export_id) from None
    doc = await _SiteExportDoc.find_one({"_id": oid, "workspace": workspace_id})
    if doc is None:
        raise NotFound("site_export", export_id)
    if doc.status != "ready" or not doc.storage_key:
        # A pending or failed export has no bytes. Serving an empty download here
        # would look like a site that had no data.
        raise ValidationError("sites.export_not_ready", "This export is not ready to download.")
    return export_filename(doc.site_name, doc.site_id), _export_adapter().open(doc.storage_key)


async def sweep_expired_site_exports() -> int:
    """Purge exports past their retention stamp. Returns how many were removed.

    We hold a customer's data after they asked us to destroy their site, which is
    only defensible for a bounded window — this is the half that makes the window
    real rather than aspirational.
    """
    now = datetime.now(UTC)
    # global-read: the sweeper is deployment-wide by design, not tenant-scoped.
    docs = await _SiteExportDoc.find({"expires_at": {"$lte": now}}).to_list()
    adapter = _export_adapter()
    removed = 0
    for doc in docs:
        if doc.storage_key:
            try:
                await adapter.delete(doc.storage_key)
            except Exception:  # noqa: BLE001
                # Leave the row so the next sweep retries. Deleting it here would
                # strand the bytes with nothing left pointing at them.
                logger.warning("sites.export sweep could not delete %s", doc.storage_key)
                continue
        await doc.delete()
        removed += 1
    return removed


# ---------------------------------------------------------------------------
# Wave 3 — transfer a site to another workspace
# ---------------------------------------------------------------------------
#
# Appended at end-of-file deliberately: this module is ten thousand lines and
# several agents edit it at once, so the only mid-file changes wave 3 makes are the
# four one-line call sites that route through ``_resolve_live_site_oid``. The ORDER
# and the REASONING live in ``sites/transfer.py``; what is here is the Mongo half —
# the loads, the field-scoped writes, and the mapping from a refusal to a status.


async def _resolve_live_site_oid(workspace_id: str, pocket_id: str) -> ObjectId:
    """The ``_id`` a live publish of this pocket must upsert.

    Normally exactly ``_live_object_id(workspace_id, pocket_id)`` — the PERF-1
    derivation, unchanged, for every site that has never moved.

    A TRANSFERRED site is the one exception, and it has to be. That derived id is
    ALSO the WfP script name, and -- for every row whose ``worker_name`` is unset,
    which today is every row -- the source of the workers.dev Worker's name and the
    subdomain the site is served at (``workers_deploy.site_worker_name``). So a
    transfer cannot re-derive it without renaming a live Worker and moving a public
    URL. The row therefore keeps the id it was minted with — and without
    this lookup the next publish in the new workspace would derive a DIFFERENT id,
    insert a SECOND Site doc, upload a SECOND Worker and serve it at a SECOND
    address, while every custom domain kept resolving to the first one. The site
    would fork in two, silently, and the half the owner was editing would not be the
    half their domain pointed at.

    The query keys on ``identity_workspace``, which ONLY a transfer ever sets. Every
    other row has "" there, matches nothing, and takes the derivation — so the
    dedupe invariant PERF-1 and PERF-2 established is untouched for every site but a
    transferred one.
    """
    derived = _live_object_id(workspace_id, pocket_id)
    moved = await _SiteDoc.find_one(
        {
            "workspace": workspace_id,
            "pocket_id": pocket_id,
            "archived": False,
            # Not ``{"$ne": ""}``: a site transferred BACK to the workspace that
            # minted it sits at its derived id again, and diverting it would be
            # wrong. Excluding this workspace by name covers that round trip.
            "identity_workspace": {"$nin": ["", None, workspace_id]},
        }
    )
    return moved.id if moved is not None else derived


def _transfer_refusal_to_cloud_error(exc: Any) -> CloudError:
    """Map a precondition refusal onto the status that actually describes it.

    ``not_offered`` is a 404 rather than a 403 on purpose: answering "that site was
    offered somewhere else" confirms the site exists to a tenant with no business
    knowing that it does.
    """
    if exc.code in (
        "transfer.not_owner",
        "transfer.not_a_member",
        "transfer.blocked_by_workspace",
    ):
        return Forbidden(exc.code, exc.message)
    if exc.code == "transfer.not_offered":
        return NotFound("site", "transfer")
    if exc.code in ("transfer.no_destination", "transfer.same_workspace"):
        return ValidationError(exc.code, exc.message)
    return ConflictError(exc.code, exc.message)


def _transfer_wire(doc: _SiteDoc) -> dict[str, Any]:
    """The offer, as the wire sees it.

    DELIBERATELY NARROW. The incoming-offers read is the one sites query that
    crosses a tenancy boundary — the destination reads a row that still belongs to
    the source — so it carries the few facts needed to decide whether to accept and
    nothing else. No ``signed_key``, no capture config, no lead counts, no client
    record: those belong to the workspace that still owns the site until somebody
    says yes.
    """
    return {
        "siteId": str(doc.id),
        "name": doc.name or doc.script_name or "",
        "url": doc.url or "",
        "fromWorkspaceId": doc.workspace,
        "offeredBy": doc.transfer_offered_by or "",
        "offeredAt": doc.transfer_offered_at,
        "status": doc.transfer_status or "none",
        "toWorkspaceId": doc.transfer_to_workspace or "",
    }


async def _workspace_settings_for(workspace_id: str) -> Any:
    """The workspace's settings, or a permissive default when the row is unreadable.

    A missing workspace reads as permissive rather than blocked: the transfer lock
    is an admin OPT-OUT, and turning an unreadable row into a hard refusal would
    break transfers for a reason that has nothing to do with the policy.
    """
    from pocketpaw_ee.cloud.models.workspace import Workspace as _WorkspaceDoc
    from pocketpaw_ee.cloud.models.workspace import WorkspaceSettings as _WorkspaceSettings

    try:
        ws = await _WorkspaceDoc.get(workspace_id)
    except (InvalidId, TypeError):
        ws = None
    if ws is None:
        return _WorkspaceSettings()
    return ws.settings


async def offer_site_transfer(
    *,
    workspace_id: str,
    user_id: str,
    site_id: str,
    destination_workspace_id: str,
) -> dict[str, Any]:
    """Offer this site to another workspace. Moves nothing yet.

    TWO PHASES, because a one-shot transfer authorises only the sender — and that
    would let anyone who owns a site push it, with its leads and its custom domains,
    into any workspace whose id they can name. The destination has to say yes.
    """
    from pocketpaw_ee.sites import transfer as transfer_mod

    doc = await _load(workspace_id, site_id)
    settings = await _workspace_settings_for(workspace_id)

    dest = (destination_workspace_id or "").strip()
    try:
        transfer_mod.check_can_offer(
            site=doc,
            actor_user_id=user_id,
            source_settings=settings,
            destination_workspace_id=dest,
        )
    except transfer_mod.TransferRefused as exc:
        raise _transfer_refusal_to_cloud_error(exc) from exc

    # The destination must EXIST. An offer into a typo would leave the site parked
    # in ``offered`` forever, with nobody able to accept it and nobody told why.
    from pocketpaw_ee.cloud.models.workspace import Workspace as _WorkspaceDoc

    try:
        dest_ws = await _WorkspaceDoc.get(dest)
    except (InvalidId, TypeError):
        dest_ws = None
    if dest_ws is None or dest_ws.deleted_at is not None:
        raise NotFound("workspace", dest)

    # Field-scoped, per the persistence rule: a whole-document save here would roll
    # back a concurrent build-status write on the same row.
    await doc.set(
        {
            "transfer_status": transfer_mod.STATUS_OFFERED,
            "transfer_to_workspace": dest,
            "transfer_offered_by": user_id,
            "transfer_offered_at": datetime.now(UTC),
            "transfer_ledger": {},
            "transfer_reason": None,
        }
    )
    # no-event: an offer changes nothing either gallery renders — the site is still
    # live and still owned by the source, and the destination's incoming list is a
    # pull. The emit that matters is on accept, where the card actually moves.
    return _transfer_wire(doc)


async def cancel_site_transfer(*, workspace_id: str, user_id: str, site_id: str) -> dict[str, Any]:
    """Withdraw an offer. Source side only — the owner who made it takes it back."""
    from pocketpaw_ee.sites import transfer as transfer_mod

    doc = await _load(workspace_id, site_id)
    if (doc.transfer_status or "none") != transfer_mod.STATUS_OFFERED:
        raise ConflictError("transfer.not_offered", "There is no open offer on this site.")
    if (doc.owner or "") != user_id:
        raise Forbidden(
            "transfer.not_owner",
            "Only the person who owns this site can withdraw its transfer offer.",
        )
    await doc.set(
        {
            "transfer_status": transfer_mod.STATUS_NONE,
            "transfer_to_workspace": "",
            "transfer_offered_by": "",
            "transfer_offered_at": None,
            "transfer_ledger": {},
            "transfer_reason": None,
        }
    )
    # no-event: same reasoning as the offer — nothing rendered changed.
    return _transfer_wire(doc)


async def list_incoming_site_transfers(*, workspace_id: str) -> list[dict[str, Any]]:
    """Sites another workspace has offered to this one.

    # global-read: the one sites query that CANNOT be anchored on ``workspace``.
    # The row still belongs to the SOURCE until the offer is accepted, so the
    # destination's only claim on it is ``transfer_to_workspace`` — and that field
    # IS the tenant filter here. It is written only by an owner of the sending side,
    # so a workspace sees exactly what was addressed to it and nothing else.
    """
    from pocketpaw_ee.sites import transfer as transfer_mod

    docs = await _SiteDoc.find(
        {
            "transfer_to_workspace": workspace_id,
            "transfer_status": transfer_mod.STATUS_OFFERED,
        }
    ).to_list()
    return [_transfer_wire(d) for d in docs]


async def _member_workspace_ids(user_id: str) -> tuple[str, ...]:
    """Every workspace this user actually belongs to, read from their own User row.

    Read from the USER rather than trusted from the request's workspace header. The
    header says which tenant the caller is ASKING to act as; this says which ones
    they may. Without the distinction, accepting a site into a workspace needs only
    its id, which is the whole authorisation on the receiving end.
    """
    from pocketpaw_ee.cloud.models.user import User as _UserDoc

    try:
        user = await _UserDoc.get(user_id)
    except (InvalidId, TypeError):
        user = None
    if user is None:
        return ()
    return tuple(m.workspace for m in (user.workspaces or []))


async def accept_site_transfer(*, workspace_id: str, user_id: str, site_id: str) -> dict[str, Any]:
    """Take ownership of a site offered to this workspace, and run the re-key.

    SYNCHRONOUS, unlike delete, and that is a consequence of the design rather than
    a shortcut. Every step is a local Mongo write — nothing here calls Cloudflare,
    because nothing on Cloudflare moves — so there is no external call that can
    outlive a request and a job would add a poll to an operation that finishes in
    milliseconds. The ledger still exists, because "milliseconds" is not "atomic":
    a crash part-way leaves ownership split across two tenants, and the ledger is
    what lets a second attempt finish it instead of guessing.
    """
    from pocketpaw_ee.sites import transfer as transfer_mod

    try:
        oid = ObjectId(site_id)
    except (InvalidId, TypeError):
        raise NotFound("site", site_id) from None
    # Loaded through the OFFER, not through ``_load``: the row still lives in the
    # source workspace, so a tenant-scoped read would not find it at all.
    doc = await _SiteDoc.find_one({"_id": oid, "transfer_to_workspace": workspace_id})
    if doc is None:
        raise NotFound("site", site_id)

    members = await _member_workspace_ids(user_id)
    try:
        transfer_mod.check_can_accept(
            site=doc,
            accepting_user_id=user_id,
            accepting_workspace_id=workspace_id,
            member_workspace_ids=members,
        )
    except transfer_mod.TransferRefused as exc:
        raise _transfer_refusal_to_cloud_error(exc) from exc

    source_workspace = doc.workspace
    await doc.set({"transfer_status": transfer_mod.STATUS_IN_FLIGHT})

    deps = _TransferDeps()

    async def _save(site: _SiteDoc) -> None:
        # Field-scoped, listing exactly what the re-key touches. A ``save()`` here
        # would write back every field this document was loaded with, rolling over
        # any concurrent build-status write on the same row.
        await site.set(
            {
                "workspace": site.workspace,
                "owner": site.owner,
                "identity_workspace": site.identity_workspace,
                "asset_source_prefixes": list(site.asset_source_prefixes or []),
                "transfer_ledger": dict(site.transfer_ledger or {}),
                "transfer_status": site.transfer_status,
                "transfer_to_workspace": site.transfer_to_workspace,
                "transfer_offered_by": site.transfer_offered_by,
                "transfer_offered_at": site.transfer_offered_at,
                "transfer_reason": site.transfer_reason,
                "transferred_at": site.transferred_at,
            }
        )

    try:
        await transfer_mod.run_transfer(
            site=doc,
            destination_workspace_id=workspace_id,
            accepting_user_id=user_id,
            deps=deps,
            save=_save,
        )
    except transfer_mod.TransferStepFailed as exc:
        await doc.set(
            {"transfer_status": transfer_mod.STATUS_FAILED, "transfer_reason": exc.reason}
        )
        raise Internal(
            "transfer.failed",
            "Moving this site did not finish. Nothing was destroyed — accept it "
            "again and it resumes from the step that stopped.",
        ) from exc

    try:
        await _emit_site_created(doc)
    except Exception:  # noqa: BLE001 - realtime must never cost the transfer
        logger.warning("sites.transfer: realtime emit failed for %s", site_id, exc_info=True)
    logger.info(
        "sites.transfer: site %s moved from workspace %s to %s",
        site_id,
        source_workspace,
        workspace_id,
    )
    return _transfer_wire(doc)


class _TransferDeps:
    """The side effects ``run_transfer`` needs, bound to Mongo.

    A class rather than free functions so a test can substitute a double of the same
    shape — the seam ``delete_cascade``'s ``deps`` already establishes, and for the
    same reason: the order and the ledger are what is worth testing, and they should
    be testable without a database.
    """

    @staticmethod
    def now() -> datetime:
        return datetime.now(UTC)

    @staticmethod
    def asset_prefix_for(workspace_id: str, pocket_id: str) -> str:
        from pocketpaw_ee.sites import public_assets

        return public_assets.prefix_for(workspace_id, pocket_id)

    @staticmethod
    async def move_pocket(
        *, pocket_id: str, destination_workspace_id: str, new_owner_id: str
    ) -> None:
        """Re-key the pocket, and cut the old tenant's people loose from it.

        ``owner`` and ``shared_with`` name users of the workspace the pocket just
        left, and a pocket read is an ``$or`` over exactly those two plus visibility.
        Carrying them across would be a cross-tenant grant dressed up as a field
        nobody thought about. ``shared_with`` is EMPTIED rather than translated:
        there is no mapping from a source member to a destination one, and inventing
        one would hand access to whoever happened to share a user id.
        """
        from pocketpaw_ee.cloud.models.pocket import Pocket as _PocketDoc

        try:
            pocket = await _PocketDoc.get(pocket_id)
        except (InvalidId, TypeError):
            pocket = None
        if pocket is None:
            # The site is published from a pocket that no longer exists. There is
            # nothing to re-key, and refusing here would make such a site
            # untransferable forever over a row that is already gone.
            return
        await pocket.set(
            {
                "workspace": destination_workspace_id,
                "owner": new_owner_id,
                "shared_with": [],
            }
        )

    @staticmethod
    async def move_records(
        *, site_id: str, source_workspace_id: str, destination_workspace_id: str
    ) -> bool:
        """Re-key the site's LEADS, and only its leads.

        WHAT MOVES: ``Lead`` rows. Keyed on (workspace, site_id), both indexed, and
        they are the site's own captured submissions — the records that would be
        invisible to the new owner and undeletable by the old one if they stayed.

        WHAT DOES NOT, each deliberate rather than missed:

          * ``SiteDesignBrief`` is keyed on (workspace, owner, source_url) and not on
            a site at all. It is a captured page on its way to BECOMING a site, an
            artifact of the source workspace's import panel, with no relationship to
            this row to carry over;
          * ``SiteRateCounter`` has no workspace field and a two-minute TTL. Nothing
            to re-key, and nothing that outlives the request;
          * CONCIERGE TRANSCRIPTS stay with the source, and this is the one worth
            arguing about. They live on ``ChatRun`` rows in the chat subsystem, keyed
            on workspace and session rather than on a site, and they hold free text a
            visitor typed. Moving personal data into a tenant that has never held it
            is the direction that needs consent, not the direction that gets a
            default — so the new owner starts with a clean transcript history and the
            old owner keeps what their own visitors said to them. The site's
            concierge keeps working; only the back-history stays put.

        Returns whether anything actually moved, so the ledger can record "there was
        nothing here" separately from "I moved it".
        """
        if not source_workspace_id or not site_id:
            return False
        result = await _LeadDoc.find({"workspace": source_workspace_id, "site_id": site_id}).update(
            {"$set": {"workspace": destination_workspace_id}}
        )
        return bool(getattr(result, "modified_count", 0) or 0)

    @staticmethod
    async def move_secrets(*, pocket_id: str, destination_workspace_id: str) -> int:
        """Re-key the site's per-site secrets (``site_secrets.move_for_pocket``).
        Values are never read or decrypted here; the tokens move as stored."""
        from pocketpaw_ee.site_ai import service as site_ai_service
        from pocketpaw_ee.sites import site_secrets

        moved = await site_secrets.move_for_pocket(
            pocket_id=pocket_id, destination_workspace_id=destination_workspace_id
        )
        # The site's AI settings, presets and budget move with it (its AI usage
        # history and transcripts do not; see ``site_ai.service.move_for_pocket``).
        return moved + await site_ai_service.move_for_pocket(
            pocket_id=pocket_id, destination_workspace_id=destination_workspace_id
        )


# The delete lifecycle (sites lifecycle wave 1)
# ---------------------------------------------------------------------------
#
# These are the seams ``sites/delete_job.py`` writes a delete through. They live here
# rather than in the job for the reason every other Site write does: the job is not
# the only caller this will ever have, and a guard a second caller can walk past is
# not a guard.
#
# EVERY WRITE BELOW IS FIELD-SCOPED. Not a style preference — a delete runs for
# minutes against a document a BUILD also writes to, and a ``save()`` here would push
# a stale whole-document snapshot back and silently roll ``build_status`` backwards.
# ``update_site_metadata`` documents the same rule for a human-paced edit; it binds
# harder for a job that holds its in-memory doc across a multi-minute cascade.

#: The delete statuses that CLAIM an attempt is running. ``failed`` is deliberately
#: not among them: the cascade is resumable from its ledger, so a stopped delete must
#: be re-claimable or a site that failed once could never be deleted again. ``none``
#: is the never-asked row.
DELETE_IN_FLIGHT_STATUSES = frozenset({"queued", "exporting", "tearing_down"})


def delete_claim_precondition(
    timeout_seconds: int, *, now: datetime | None = None
) -> dict[str, Any]:
    """The Mongo filter that lets a caller CLAIM the delete slot, as a query fragment.

    The same shape — and the same asymmetry — as ``build_state.claim_precondition``,
    and for the same reason: the decision has to live INSIDE the write, or two
    concurrent deletes of one site both read a claimable row and both enqueue.

    A MISSING OR UNREADABLE STAMP READS AS CLAIMABLE. That is the safe direction here
    exactly as it is for builds, and the cost of getting it wrong is not symmetric: a
    redundant claim costs one idempotent pass over a ledger that skips every finished
    step, while a stuck guard leaves a site that can never be deleted — still serving,
    still ingesting leads, and (on a paid tier) still charging.
    """
    reference = now or datetime.now(UTC)
    if reference.tzinfo is None:  # pragma: no cover - defensive
        reference = reference.replace(tzinfo=UTC)
    return {
        "$or": [
            {"delete_status": {"$nin": sorted(DELETE_IN_FLIGHT_STATUSES)}},
            {"delete_started_at": {"$not": {"$type": "date"}}},
            {"delete_started_at": {"$lt": reference - stale_after(timeout_seconds)}},
        ]
    }


async def claim_delete_queued(
    site: _SiteDoc,
    *,
    job_id: str,
    timeout_seconds: int,
    now: datetime | None = None,
) -> bool:
    """CLAIM the delete slot for ``site`` and stamp it ``queued``. False means lost.

    One conditional write, mirroring ``claim_build_queued`` — see that function and
    :func:`delete_claim_precondition` for why the gate cannot be a read followed by a
    write.

    ``delete_reason`` is cleared so a retry never shows the previous attempt's step,
    and ``delete_ledger`` is deliberately LEFT ALONE: it is what makes the retry a
    resume rather than a repeat, and clearing it here would re-run every destructive
    step the last attempt already completed.
    """
    stamp = now or datetime.now(UTC)
    values: dict[str, Any] = {
        "delete_status": "queued",
        "delete_started_at": stamp,
        "delete_job_id": job_id,
        "delete_reason": None,
    }
    collection = type(site).get_pymongo_collection()
    won = await collection.find_one_and_update(
        {"_id": site.id, **delete_claim_precondition(timeout_seconds, now=stamp)},
        {"$set": values},
    )
    if won is None:
        return False
    # The DB is now ahead of the in-memory doc, and every later step of the enqueue
    # reads this object. A caller that won the claim but still saw the pre-claim row
    # would log — and roll back to — the wrong status.
    for field, value in values.items():
        setattr(site, field, value)
    return True


async def mark_delete_stage(site: _SiteDoc, *, status: str) -> None:
    """Advance a claimed delete to its next phase and RE-STAMP the clock.

    Re-stamping matches ``mark_build_running``: ``delete_started_at`` means "when the
    current phase began", so a job that waited behind the lane's concurrency ceiling
    does not spend its staleness window on queue wait and get declared stale while it
    is actively tearing a site down.
    """
    stamp = datetime.now(UTC)
    await site.set({"delete_status": status, "delete_started_at": stamp})
    site.delete_status = status
    site.delete_started_at = stamp


async def record_delete_failure(site: _SiteDoc, *, reason: str) -> None:
    """Stop the delete at ``failed`` and say WHERE, as ``"<step>:<cause>"``.

    ``delete_job_id`` is left in place, like ``record_build_outcome`` leaves
    ``build_job_id``: a client polling with that handle must still find the row it was
    watching. ``delete_ledger`` is left in place too — it is the resume.
    """
    await site.set({"delete_status": "failed", "delete_reason": reason})
    site.delete_status = "failed"
    site.delete_reason = reason


#: The fields the cascade mutates ON THE DOC, written back alongside the ledger.
#:
#: THIS TUPLE IS NOT COSMETIC, and a ledger-only save would be a live bug rather than
#: an incomplete one. ``delete_cascade._stop_billing`` stops the money by clearing
#: ``subscription_status`` IN MEMORY — that local write IS the mechanism on the
#: credits rail, because ``renewal_sweeper`` selects the rows it charges on exactly
#: that field. ``_revoke_key`` closes the public lead-ingest surface the same way. If
#: this callback persisted only ``delete_ledger``, a cascade that failed at a later
#: step would leave a row whose ledger says billing is done and whose
#: ``subscription_status`` still says ``active``; the resume would SKIP the billing
#: step on the strength of that ledger, and the customer would keep being charged for
#: a half-destroyed site. That is precisely the failure putting billing first exists
#: to prevent, re-introduced by the persistence layer.
_CASCADE_MUTATED_FIELDS = (
    "delete_ledger",
    "subscription_status",
    "renewal_date",
    "signed_key",
    "revoked",
)


async def record_delete_progress(site: _SiteDoc) -> None:
    """Persist one cascade step's effects: the ledger PLUS what that step changed.

    This is the ``save`` callback ``delete_cascade.run_cascade`` invokes after EVERY
    step, and it is field-scoped for the reason at the top of this section. See
    :data:`_CASCADE_MUTATED_FIELDS` for why it is not ledger-only.
    """
    await site.set({field: getattr(site, field) for field in _CASCADE_MUTATED_FIELDS})


async def purge_site_records(*, workspace_id: str, site_id: str) -> int:
    """Delete the dependent rows a destroyed site leaves behind. Returns the count.

    Scoped on ``(workspace, site_id)`` — the compound index ``Lead`` already declares —
    so this can never reach another site's submissions. The tenancy is IN the query
    rather than checked after it, because a purge that filtered in Python would still
    have read the other tenant's rows.

    WHAT THIS DOES NOT PURGE, said here rather than discovered later:

      * VISITOR ANALYTICS. They live in Cloudflare Analytics Engine on a three-month
        retention this product does not control. The confirm dialog says so out loud
        and the export bundle repeats it — implying a full wipe would be a
        completeness we cannot deliver.
      * CONCIERGE TRANSCRIPTS. They are ``ChatRun`` rows keyed on the POCKET and owned
        by the Paw Bar surface; reaching into another subsystem's collection from here
        would put a second writer on rows only that surface knows the shape of.
        Tracked as follow-up. The site's signed key is revoked in cascade step 2, so
        no NEW transcript can be written once a delete starts.
      * SITE DESIGN BRIEFS. They carry no ``site_id`` at all — a brief belongs to an
        import, not to the site an import eventually became — so there is no query
        that could select this site's.
    """
    # "" names no one site (a draft, or a lead filed before connected sites had an
    # id), so a purge on it would take every such row in the workspace.
    if not site_id:
        return 0
    removed = 0
    leads = await _LeadDoc.find({"workspace": workspace_id, "site_id": site_id}).delete()
    removed += getattr(leads, "deleted_count", 0) or 0
    # The per-minute capture counters. They carry a 120s TTL and would expire on their
    # own, but a site being destroyed should not leave rows behind that name it.
    # ``scope_id`` is ``"{workspace}:{site_id}"`` for the overall scope and
    # ``"{workspace}:{site_id}:{rate_key}"`` for the per-IP one (``leads.service``), so
    # one anchored prefix selects both and nothing else — an unanchored match would
    # also select a different site whose id merely contains this one.
    prefix = f"{re.escape(workspace_id)}:{re.escape(site_id)}"
    counters = await _SiteRateCounterDoc.find({"scope_id": {"$regex": f"^{prefix}(:|$)"}}).delete()
    removed += getattr(counters, "deleted_count", 0) or 0
    return removed


async def delete_site_document(site: _SiteDoc) -> None:
    """Remove the Site row — the LAST thing a delete does, and the success signal.

    There is no terminal ``delete_status`` because this row is where that field lives.
    A reader that finds no Site has found a completed delete, which is why
    ``GET /sites/{id}/delete-status`` answering 404 is what the client treats as
    success rather than as an error.
    """
    # no-event: there is no ``SiteDeleted`` event type, and this is not the place to
    # mint one. ``SitePublished`` exists because a publish has downstream consumers
    # (knowledge sync, the screenshot capture); a delete has none today, and an event
    # emitted for nobody is a contract to keep for no reason. If a consumer appears —
    # a workspace activity feed is the likely one — add the type WITH it, so the
    # payload is shaped by a real reader rather than guessed at here.
    await site.delete()


async def start_site_delete(
    *, workspace_id: str, user_id: str, site_id: str, force: bool = False
) -> SiteDeleteQueuedResponse:
    """Queue the destruction of one site. OWNER ONLY. Answers before it is done.

    The owner check is HERE and not in the router, following the reasoning
    ``pockets.service.delete`` records: the router is not the only caller (jobs, bus
    handlers and MCP tools reach services directly), so a guard in the router is one
    those callers walk past.

    A non-owner in the SAME workspace gets 403 — they can see the site, they simply
    may not destroy it — while a site in another workspace is a 404 from ``_load``,
    because confirming a stranger's site exists is itself a leak. Two different
    answers, on purpose.
    """
    from pocketpaw_ee.sites.delete_job import enqueue_site_delete

    site = await _load(workspace_id, site_id)
    if site.owner != user_id:
        from pocketpaw_ee.guards.audit import log_denial

        log_denial(
            actor=user_id,
            action="site.delete",
            code="site.not_owner",
            resource_id=str(site.id),
        )
        raise Forbidden("site.not_owner", "Only the site's owner can delete it.")

    job_id = await enqueue_site_delete(site) if not force else None
    if force:
        # The owner asked to delete even if the data export fails. Without it a failed
        # export stays a hard stop.
        job_id = await enqueue_site_delete(site, force=True)
    if job_id is None:
        # Another attempt holds the slot. NOT an error: the site is already being
        # deleted, which is what this caller asked for, so report the in-flight
        # attempt rather than a conflict they cannot act on.
        return SiteDeleteQueuedResponse(
            site_id=site_id,
            status=site.delete_status or "queued",
            job_id=site.delete_job_id,
        )
    # no-event: queuing a delete mutates only this row's own lifecycle fields, and the
    # client learns the outcome by polling rather than through the realtime bus. The
    # destroy itself is covered by ``delete_site_document``'s note above.
    return SiteDeleteQueuedResponse(site_id=site_id, status="queued", job_id=job_id)


async def site_delete_status(
    *, workspace_id: str, user_id: str, site_id: str
) -> SiteDeleteStatusResponse:
    """Where a delete has got to. OWNER ONLY, and a 404 once it FINISHED.

    The 404 is not an edge case, it is the contract: the cascade's last step deletes
    the document this read lives on, so ``_load`` raising ``NotFound`` is how a client
    learns the delete succeeded. There is deliberately no terminal status to return
    instead — inventing one would mean keeping the row the delete exists to remove.

    Owner-only for the same reason the delete is: ``delete_reason`` names which step of
    a teardown failed, which is operational detail about a site the reader may not
    administer.
    """
    site = await _load(workspace_id, site_id)
    if site.owner != user_id:
        raise Forbidden("site.not_owner", "Only the site's owner can delete it.")
    return SiteDeleteStatusResponse(
        site_id=site_id,
        delete_status=site.delete_status or "none",
        delete_reason=site.delete_reason,
        delete_ledger=dict(site.delete_ledger or {}),
        delete_export_id=site.delete_export_id or "",
        delete_job_id=site.delete_job_id,
    )


__all__ = [
    "apply_edits",
    "create_draft_site",
    "publish",
    "publish_pocket",
    "activate_site",
    "preview_pocket",
    "pocket_status",
    "list_site_data_tables",
    "read_site_data_table",
    "request_publish_pocket",
    "version_history",
    "revert_pocket_version",
    "edit_svelte_component",
    "make_site_editable",
    "require_sites_plan",
    "add_domain",
    "remove_domain",
    "domain_status",
    "list_domains",
    "list_for_workspace",
    "site_pocket_ids",
    "live_site_for_pocket",
    "reserve_local_sites",
    "update_site_metadata",
    "create_site_export",
    "list_site_exports",
    "site_export_is_ready",
    "open_site_export",
    "sweep_expired_site_exports",
    "offer_site_transfer",
    "accept_site_transfer",
    "cancel_site_transfer",
    "list_incoming_site_transfers",
    "start_site_delete",
    "site_delete_status",
    "claim_delete_queued",
    "mark_delete_stage",
    "record_delete_failure",
    "record_delete_progress",
    "purge_site_records",
    "delete_site_document",
]
