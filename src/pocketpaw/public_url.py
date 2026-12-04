# Public base URL: the one accessor for ``POCKETPAW_PUBLIC_BASE_URL``.
#
# Lives in OSS core so both the OSS OAuth issuer and ee (which re-exports it from
# ``pocketpaw_ee.cloud._core.public_url``) read the same value the same way. The
# dup-ratchet "direct env read of base URL" rule counts copies of this read; add
# callers here, never a new ``os.environ.get``.
#
# Read per call (tests monkeypatch the env). Unset gives the local dev default;
# set-but-blank gives "" (callers that treat blank as "not configured" rely on it).

from __future__ import annotations

import os

DEFAULT_PUBLIC_BASE_URL = "http://localhost:8888"


def public_base_url() -> str:
    """The deployment's public origin, no trailing slash."""
    return os.environ.get("POCKETPAW_PUBLIC_BASE_URL", DEFAULT_PUBLIC_BASE_URL).strip().rstrip("/")


__all__ = ["DEFAULT_PUBLIC_BASE_URL", "public_base_url"]
