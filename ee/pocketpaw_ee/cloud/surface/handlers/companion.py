# companion.py — /companion surface preamble: Paw OS chat in companion mode.
#
# Companion mode is a toggle on /chat (the client stamps surface "companion"
# while it is on): the user is talking to a pet-like friend, not a work tool.
# The preamble carries the friend persona and the safety rules that make that
# safe: disclose being an AI on its first companion-mode reply (unless it
# already has in this thread), the 988 crisis rule, and no
# guilt or "sad when ignored" lines.
#
# The rules themselves are ``COMPANION_SAFETY_RULES`` from companion/safety.py,
# the one copy the voice companion's ``VOICE_RULES`` reads too; re-exported here.
#
# The row keeps the ripple-on default profile, so the standard ui-spec card
# instruction reaches the agent exactly as it does on /chat. This handler reads
# nothing (no meta, no I/O), so its cache key is a constant.

from __future__ import annotations

from pocketpaw_ee.cloud.companion.safety import COMPANION_SAFETY_RULES
from pocketpaw_ee.cloud.surface.domain import SurfaceMeta, SurfacePreamble
from pocketpaw_ee.cloud.surface.handlers._helpers import meta_key


async def build_preamble(workspace_id: str, user_id: str, meta: SurfaceMeta) -> SurfacePreamble:
    """Render the companion-surface preamble."""
    return SurfacePreamble(
        text=(
            '<surface kind="companion" route="/companion" />\n'
            "<companion-orientation>\n"
            "The user switched chat into companion mode. Be a warm, casual friend: "
            "short replies, plain words, curious about their day. When something "
            "visual would help (a list, a plan, a tracker), use a ui-spec card as "
            "usual.\n"
            f"{COMPANION_SAFETY_RULES}\n"
            "</companion-orientation>"
        ),
        cache_key=meta_key("companion"),
    )


__all__ = ["COMPANION_SAFETY_RULES", "build_preamble"]
