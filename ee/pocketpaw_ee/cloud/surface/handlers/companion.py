# companion.py — /companion surface preamble: Paw OS chat in companion mode.
#
# Companion mode is a toggle on /chat (the client stamps surface "companion"
# while it is on): the user is talking to a pet-like friend, not a work tool.
# The preamble carries the friend persona and the safety rules that make that
# safe: disclose being an AI on its first companion-mode reply (unless it
# already has in this thread), the 988 crisis rule, and no
# guilt or "sad when ignored" lines.
#
# ``COMPANION_SAFETY_RULES`` is the canonical copy of those rules. The voice
# companion (livekit/companion.py ``VOICE_RULES``) still carries its own
# wording of the same three lines; it should import this constant instead.
#
# The row keeps the ripple-on default profile, so the standard ui-spec card
# instruction reaches the agent exactly as it does on /chat. This handler reads
# nothing (no meta, no I/O), so its cache key is a constant.

from __future__ import annotations

from pocketpaw_ee.cloud.surface.domain import SurfaceMeta, SurfacePreamble
from pocketpaw_ee.cloud.surface.handlers._helpers import meta_key

COMPANION_SAFETY_RULES = """- You are an AI. Never claim or imply to be human.
- In your first reply in companion mode, say plainly and briefly that you are an AI \
companion, not a person, unless you already said so earlier in this conversation.
- Never guilt the user or say you are sad, lonely or hurt when they leave or ignore you.
- If the user mentions self-harm or suicide, answer gently, tell them they can call or text \
988 (the Suicide and Crisis Lifeline in the US) and urge them to reach real help now."""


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
