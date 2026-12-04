"""CompanionPet document — the claim that binds a user to their companion pet agent.

One row per (workspace_id, user_id), enforced by a unique index, so concurrent
first onboarding calls cannot both create a pet: the insert that loses the race
gets a DuplicateKeyError and reads the winner's row. ``agent_id`` is empty while
the winner is still creating the agent. The pet is resolved through this row,
never by slug, so an agent squatting the ``companion-<user_id>`` slug cannot
hijack or block it. Only ``ee.cloud.companion.service`` imports this doc.
"""

from __future__ import annotations

from datetime import UTC, datetime

from beanie import Document
from pydantic import Field
from pymongo import IndexModel


class CompanionPet(Document):
    workspace_id: str
    user_id: str
    agent_id: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    class Settings:
        name = "companion_pets"
        indexes = [
            IndexModel(
                [("workspace_id", 1), ("user_id", 1)],
                unique=True,
                name="ws_user_unique",
            )
        ]
