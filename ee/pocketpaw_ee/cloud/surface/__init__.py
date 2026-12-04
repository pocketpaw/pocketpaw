# __init__.py — Public surface for the surface-context entity.
#
# Created: 2026-05-24 — Re-exports the resolver and the two domain
# value objects every consumer needs. Handlers stay private to the
# sub-package; callers don't import them directly.
#
# Changes: 2026-06-05 (feat/surface-profile-bias-kill) — also re-export the
# new ``SurfaceProfile`` descriptor and its ``resolve_profile`` resolver so
# the chat agent_service can gate the ripple block on the per-surface policy
# (the "ripple-default bias" fix) via the package's public surface.
# Changes: 2026-06-06 (feat/entity-pocket-profile-field, entity-rooms chunk ①)
# — also re-export ``compose_entity_profile``, the pure helper that folds an
# entity pocket's ``surface_profile`` override over a base profile so the chat
# run can resolve an ENTITY-AWARE profile once per run.
# Changes: 2026-08-02 (PA-2, feat/prompt-assembler-seam) — also re-export
# ``SurfacePreamble``, the {text, cache_key} pair every handler now returns.
# It is public because the key is a contract a handler author has to satisfy,
# not an internal of the dispatcher.

from __future__ import annotations

from pocketpaw_ee.cloud.surface.domain import (
    SurfaceContext,
    SurfaceKind,
    SurfaceMeta,
    SurfacePreamble,
    SurfaceProfile,
)
from pocketpaw_ee.cloud.surface.service import (
    compose_entity_profile,
    headless_profile,
    resolve_profile,
    resolve_surface_context,
)

__all__ = [
    "SurfaceContext",
    "SurfaceKind",
    "SurfaceMeta",
    "SurfacePreamble",
    "SurfaceProfile",
    "resolve_surface_context",
    "headless_profile",
    "resolve_profile",
    "compose_entity_profile",
]
