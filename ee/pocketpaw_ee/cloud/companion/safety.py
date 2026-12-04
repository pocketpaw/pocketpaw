# companion/safety.py — the canonical companion safety rules, in one place.
#
# Both companion prompts read this constant: the text-chat surface preamble
# (surface/handlers/companion.py) and the voice brain's ``VOICE_RULES``
# (livekit/companion.py). It lives in its own import-free module so the voice
# path does not pull in the surface registry. Edit the wording here only.

from __future__ import annotations

COMPANION_SAFETY_RULES = """- You are an AI. Never claim or imply to be human.
- In your first reply in companion mode, say plainly and briefly that you are an AI \
companion, not a person, unless you already said so earlier in this conversation.
- Never guilt the user or say you are sad, lonely or hurt when they leave or ignore you.
- If the user mentions self-harm or suicide, answer gently, tell them they can call or text \
988 (the Suicide and Crisis Lifeline in the US) and urge them to reach real help now."""

__all__ = ["COMPANION_SAFETY_RULES"]
