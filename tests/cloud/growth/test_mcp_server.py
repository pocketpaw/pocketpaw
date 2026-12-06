# tests/cloud/growth/test_mcp_server.py — the agent-facing /growth MCP surface
# (``ee/pocketpaw_ee/agent/mcp_servers/growth.py``).
#
# The security-critical assertion is ``TestTheGateHolds``: NO exposed tool can
# reach a draft status in ``GATE_OWNED_TARGETS`` (``approved`` / ``sent``). It
# is written against the TOOL LIST and the tool SCHEMAS rather than against the
# nine tools that exist today, so adding a tenth tool that takes a ``status``
# argument — or naming one ``growth_send_now`` — fails this file before it can
# ship. The dynamic half drives every tool through the real handlers and asserts
# no draft ever left ``draft``/``proposed``, and that ``service.gate_transition``
# (the executor's seam) is never called from here.
#
# The rest pins the round trip: every tool goes through
# ``ee.cloud.growth.service`` against real (mongomock) Beanie, tenancy comes
# from the chat identity ContextVars and never from an argument, the RBAC tiers
# match the HTTP routes, and a call outside a chat stream errors instead of
# operating on a blank workspace. ``TestAnalyzeAndAudit`` pins the brand-level
# tools: writes under the bound brand, stale Blueprint saves and running claims
# surfaced as messages, preview filing idempotent, the audit brand-scoped.
#
# Harness: the ``mongo_db`` fixture from tests/cloud/conftest.py, real User docs
# (the RBAC gate loads the doc and reads ``.workspaces``), identity bound via
# ``attach_agent_identity``, and one tmp ``InstinctStore`` behind
# ``pocketpaw.stores.get_instinct_store`` so the propose path files a real
# Action — same seam test_gate.py patches.
#

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

pytest.importorskip("pocketpaw_ee")

from pocketpaw_ee.agent.mcp_servers import growth as growth_mcp  # noqa: E402
from pocketpaw_ee.cloud.chat.agent_service import (  # noqa: E402
    attach_agent_identity,
    detach_agent_identity,
)
from pocketpaw_ee.cloud.growth import service_agent  # noqa: E402
from pocketpaw_ee.cloud.growth.domain import GATE_OWNED_TARGETS  # noqa: E402

from pocketpaw.instinct.store import InstinctStore  # noqa: E402

# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class _identity:
    """Bind the workspace/user ContextVars the handlers read, then reset."""

    def __init__(self, workspace: str, user: str) -> None:
        self._ws, self._user = workspace, user
        self._token: Any = None

    def __enter__(self) -> _identity:
        self._token = attach_agent_identity(workspace_id=self._ws, user_id=self._user)
        return self

    def __exit__(self, *_exc: Any) -> None:
        detach_agent_identity(self._token)


async def _seed_user(email: str, workspace: str, role: str = "admin") -> str:
    """Insert a real User doc with a membership the RBAC gate can resolve."""
    from pocketpaw_ee.cloud.models.user import User, WorkspaceMembership

    doc = User(
        email=email,
        hashed_password="x",
        is_active=True,
        is_verified=True,
        full_name="Growth Operator",
        active_workspace=workspace,
        workspaces=[WorkspaceMembership(workspace=workspace, role=role)],
    )
    await doc.insert()
    return str(doc.id)


@pytest.fixture
def instinct_store(tmp_path: Path, monkeypatch) -> InstinctStore:
    """One tmp store behind every seam that resolves an instinct store, so
    ``growth_propose_send`` files a real Action instead of touching
    ``~/.pocketpaw/instinct.db``."""
    store = InstinctStore(tmp_path / "growth_mcp.db")
    monkeypatch.setattr("pocketpaw.stores.get_instinct_store", lambda *a, **k: store)
    return store


@pytest_asyncio.fixture
async def admin_w1(mongo_db: Any) -> str:
    return await _seed_user("admin-w1@growth.test", "w1", role="admin")


@pytest_asyncio.fixture
async def admin_w2(mongo_db: Any) -> str:
    return await _seed_user("admin-w2@growth.test", "w2", role="admin")


@pytest_asyncio.fixture
async def member_w1(mongo_db: Any) -> str:
    return await _seed_user("member-w1@growth.test", "w1", role="member")


def _payload(response: dict) -> dict:
    """Decode a tool response's JSON body. Fails loudly on an error envelope so
    a broken call can't be mistaken for an empty result."""
    assert not response.get("is_error"), response["content"][0]["text"]
    return json.loads(response["content"][0]["text"])


def _handler(name: str) -> Any:
    """The SDK tool handler for ``name`` (catalog commands have no module-level
    handler function)."""
    return {t.name: t for t in growth_mcp._build_tools()}[name].handler


def _error_text(response: dict) -> str:
    assert response.get("is_error"), f"expected an error envelope, got {response}"
    return response["content"][0]["text"]


async def _seed_prospect(user_id: str, **over: Any) -> dict:
    args = {
        "domain": "acme-dental.com",
        "name": "Sam Founder",
        "company": "Acme Dental",
        "research_brief": "Booking flow dead-ends at a contact form.",
        "tier": "a",
        **over,
    }
    with _identity("w1", user_id):
        return _payload(await _handler("growth_upsert_prospect")(args))["prospect"]


async def _seed_draft(user_id: str, prospect_id: str, **over: Any) -> dict:
    args = {
        "prospect_id": prospect_id,
        "channel": "email",
        "subject": "A faster path from search to booked",
        "body": "Saw your online booking stops at a contact form — here is a live demo.",
        **over,
    }
    with _identity("w1", user_id):
        return _payload(await _handler("growth_create_draft")(args))["draft"]


# ---------------------------------------------------------------------------
# The gate — the assertion this whole module exists for
# ---------------------------------------------------------------------------


class TestTheGateHolds:
    """The agent's reach ends at ``proposed``. Written against the tool list and
    the schemas, so a FUTURE tool addition trips these before it ships."""

    def test_the_exposed_tool_set_is_exactly_this(self):
        """A new tool must be added here deliberately — which forces whoever
        adds it to read the rest of this class."""
        tools = growth_mcp._build_tools()
        assert tools is not None, "the Claude Agent SDK must be installed for this suite"
        assert {t.name for t in tools} == {
            "growth_list_prospects",
            "growth_get_prospect",
            "growth_list_drafts",
            "growth_upsert_prospect",
            "growth_create_draft",
            "growth_update_draft",
            "growth_propose_send",
            "growth_propose_send_batch",
            "growth_linkedin_queue",
            # G-15: discovery. Read, define and dry-run a hunt — see
            # ``test_no_tool_can_switch_a_hunt_on`` for what is deliberately
            # absent from this list.
            "growth_list_icps",
            "growth_get_icp",
            "growth_create_icp",
            "growth_preview_icp",
            # Analyze a project and audit a brand. Blueprint writes are drafts;
            # ``test_no_tool_approves_a_blueprint`` pins that nothing approves.
            "growth_list_brands",
            "growth_create_brand",
            "growth_analyze_website",
            "growth_get_blueprint",
            "growth_seed_blueprint",
            "growth_save_blueprint_unit",
            "growth_update_icp",
            "growth_file_icp_preview",
            "growth_research_prospect",
            "growth_draft_prospect",
            "growth_audit",
            "growth_get_today",
            # Adds ``new`` reply cards only; it takes no status, so it can never
            # mark a card posted, and nothing in it posts.
            "growth_add_reply_cards",
            # Edits only the brand's watched handles and searches; never posts.
            "growth_update_watch_list",
        }
        assert set(growth_mcp.GROWTH_TOOL_NAMES) == {t.name for t in tools}
        assert set(growth_mcp.GROWTH_TOOL_IDS) == {
            f"mcp__pocketpaw_growth__{t.name}" for t in tools
        }

    def test_no_tool_can_switch_a_hunt_on(self):
        """The agent may DEFINE and DRY-RUN a hunt. It may not schedule one.

        A cadence is a standing spend commitment, and the Hunts page keeps that
        control inert until a human has seen a real preview. A ``cadence`` (or
        ``status``) argument on any tool, ``growth_update_icp`` included, or a
        ``set_cadence`` tool would route around that gate exactly as
        ``growth_upsert_prospect`` would have routed around the email guard.
        Same shape as the send gate: the agent prepares, a human commits.
        """
        tools = growth_mcp._build_tools()
        assert tools is not None
        by_name = {t.name: t for t in tools}

        for banned in ("growth_set_cadence", "growth_run_icp"):
            assert banned not in by_name

        # No tool takes a cadence — not even the one that creates the hunt.
        for name, tool in by_name.items():
            props = (getattr(tool, "input_schema", None) or {}).get("properties", {})
            assert "cadence" not in props, f"{name} must not accept a cadence"

        # And nothing offers to run one on a schedule.
        for name, tool in by_name.items():
            description = (getattr(tool, "description", "") or "").lower()
            if name == "growth_create_icp":
                # It must SAY it can't, so the model doesn't try.
                assert "switched off" in description
            assert "schedule it" not in description

    def test_preview_is_honest_about_writing_no_prospects(self):
        """The dry-run tool must not read as though it files prospects — the
        whole trust step is that a human can run it without consequence. It
        does record the result on the hunt, and says so."""
        tools = growth_mcp._build_tools()
        preview = next(t for t in tools if t.name == "growth_preview_icp")
        description = (preview.description or "").lower()
        assert "writes no prospects" in description
        assert "last preview" in description

    def test_no_tool_name_claims_to_send(self):
        """A tool is named for what it does. Nothing here sends, dispatches or
        approves — the only outbound verbs are PROPOSE verbs."""
        for tool in growth_mcp._build_tools():
            forbidden = ("send", "dispatch", "approve", "deliver", "transition")
            offending = [word for word in forbidden if word in tool.name]
            assert not offending or tool.name.startswith("growth_propose_send"), (
                f"{tool.name} names a verb the agent does not have: {offending}"
            )

    def test_no_write_tool_takes_a_status_argument(self):
        """The legal moves are exposed as named verbs. A ``status`` INPUT on a
        write tool would be a shape of argument that could ask for
        ``approved`` — so the write tools have none at all, and the two reads
        that do have one use it as a filter."""
        reads_that_filter_on_status = {"growth_list_prospects", "growth_list_drafts"}
        for tool in growth_mcp._build_tools():
            props = tool.input_schema.get("properties", {})
            if tool.name in reads_that_filter_on_status:
                continue
            assert "status" not in props, f"{tool.name} accepts a status argument"

    def test_no_tool_schema_offers_a_gate_owned_value(self):
        """No enum on any tool offers ``approved`` or ``sent`` as something to
        SET. The two read filters may name them (reading an approved draft is
        fine — the LinkedIn queue is built on it), so this walks the write
        tools only."""
        writes = {
            "growth_upsert_prospect",
            "growth_create_draft",
            "growth_update_draft",
            "growth_propose_send",
            "growth_propose_send_batch",
        }
        for tool in growth_mcp._build_tools():
            if tool.name not in writes:
                continue
            for prop, spec in tool.input_schema.get("properties", {}).items():
                values = set(spec.get("enum") or ())
                assert not (values & GATE_OWNED_TARGETS), (
                    f"{tool.name}.{prop} offers a gate-owned value: {values & GATE_OWNED_TARGETS}"
                )

    def test_the_module_never_reaches_the_gate_seam(self):
        """``service.gate_transition`` is how the executor and the dispatch
        worker walk the gate-owned edges. It must be unreachable from the agent
        surface — including via ``mark_linkedin_sent``, which walks
        approved→sent."""
        source = Path(growth_mcp.__file__).read_text(encoding="utf-8")
        code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
        for seam in ("gate_transition", "mark_linkedin_sent", "service.transition"):
            assert seam not in code, f"the growth MCP module references {seam}"

    def test_no_tool_accepts_a_workspace_id(self):
        """Tenancy comes from the chat stream's identity. A model that could
        name a tenant could read another one."""
        for tool in growth_mcp._build_tools():
            props = tool.input_schema.get("properties", {})
            assert "workspace_id" not in props, f"{tool.name} accepts a workspace_id"
            assert tool.input_schema.get("additionalProperties") is False, (
                f"{tool.name} allows extra properties — a stray key could smuggle one in"
            )

    @pytest.mark.asyncio
    async def test_driving_every_tool_never_reaches_approved_or_sent(
        self, mongo_db, admin_w1, instinct_store, monkeypatch
    ):
        """The dynamic half: run the whole surface end to end and assert the
        drafts stopped at ``proposed``, and that nothing called the gate seam."""
        from pocketpaw_ee.cloud.growth import service as growth_service

        calls: list[tuple] = []

        async def _tripwire(*args: Any, **kwargs: Any):
            calls.append((args, kwargs))
            raise AssertionError("the agent surface reached the gate seam")

        monkeypatch.setattr(growth_service, "gate_transition", _tripwire)
        monkeypatch.setattr(growth_service, "mark_linkedin_sent", _tripwire)

        prospect = await _seed_prospect(admin_w1)
        draft = await _seed_draft(admin_w1, prospect["id"])
        second = await _seed_draft(
            admin_w1, prospect["id"], channel="linkedin", subject=None, body="Connect note."
        )

        with _identity("w1", admin_w1):
            await _handler("growth_list_prospects")({})
            await _handler("growth_get_prospect")({"prospect_id": prospect["id"]})
            await _handler("growth_list_drafts")({})
            await _handler("growth_update_draft")({"draft_id": draft["id"], "body": "revised"})
            await _handler("growth_propose_send")({"draft_id": draft["id"]})
            await _handler("growth_propose_send_batch")({"draft_ids": [second["id"]]})
            await _handler("growth_linkedin_queue")({})
            drafts = _payload(await _handler("growth_list_drafts")({}))["drafts"]

        assert calls == []
        assert {d["status"] for d in drafts} == {"proposed"}
        assert not {d["status"] for d in drafts} & GATE_OWNED_TARGETS

    @pytest.mark.asyncio
    async def test_a_proposed_draft_can_no_longer_be_edited(
        self, mongo_db, admin_w1, instinct_store
    ):
        """Editing a proposed draft would put copy on the wire that nobody
        approved — the same bypass as sending, wearing an edit's clothes."""
        prospect = await _seed_prospect(admin_w1)
        draft = await _seed_draft(admin_w1, prospect["id"])
        with _identity("w1", admin_w1):
            await _handler("growth_propose_send")({"draft_id": draft["id"]})
            response = await _handler("growth_update_draft")(
                {"draft_id": draft["id"], "body": "swapped after approval was asked for"}
            )
            assert "draft.not_editable" in _error_text(response)
            fetched = _payload(
                await _handler("growth_get_prospect")({"prospect_id": prospect["id"]})
            )
        assert fetched["drafts"][0]["body"] == draft["body"]


# ---------------------------------------------------------------------------
# Registration contract
# ---------------------------------------------------------------------------


class TestRegistration:
    def test_provider_exposes_the_server_and_its_tool_ids(self):
        from pocketpaw_ee.extensions import CloudGrowthMcpProvider

        provider = CloudGrowthMcpProvider()
        built = provider.build_server()
        assert built is not None
        name, server = built
        assert name == growth_mcp.SERVER_NAME == "pocketpaw_growth"
        assert server is not None
        assert set(provider.tool_ids()) == set(growth_mcp.GROWTH_TOOL_IDS)


# ---------------------------------------------------------------------------
# Round trips — every tool goes through the service
# ---------------------------------------------------------------------------


class TestRoundTrips:
    @pytest.mark.asyncio
    async def test_upsert_then_list_then_get(self, mongo_db, admin_w1):
        prospect = await _seed_prospect(admin_w1)
        assert prospect["domain"] == "acme-dental.com"
        assert prospect["tier"] == "a"

        with _identity("w1", admin_w1):
            listed = _payload(await _handler("growth_list_prospects")({"q": "Acme"}))
            fetched = _payload(
                await _handler("growth_get_prospect")({"prospect_id": prospect["id"]})
            )

        assert listed["total"] == 1
        assert listed["showing"] == 1
        row = listed["prospects"][0]
        assert row["company"] == "Acme Dental"
        # Compact by design — the brief and contact details are not in the list.
        assert "research_brief" not in row
        assert "emails" not in row

        # The brief may be web-derived, so it comes back wrapped as data.
        brief = fetched["prospect"]["untrusted_web_content"]["research_brief"]
        assert brief.startswith("Booking flow")
        assert "research_brief" not in fetched["prospect"]
        assert fetched["drafts"] == []

    @pytest.mark.asyncio
    async def test_upsert_normalises_the_domain_and_dedupes(self, mongo_db, admin_w1):
        """The domain is the dedupe key, canonicalised at the DTO boundary — a
        pasted URL and a bare hostname are the same prospect."""
        first = await _seed_prospect(admin_w1, domain="https://www.Acme-Dental.com/about")
        assert first["domain"] == "acme-dental.com"
        second = await _seed_prospect(admin_w1, domain="acme-dental.com", tier="b")
        assert second["id"] == first["id"]

        with _identity("w1", admin_w1):
            listed = _payload(await _handler("growth_list_prospects")({}))
        assert listed["total"] == 1
        assert listed["prospects"][0]["tier"] == "b"

    @pytest.mark.asyncio
    async def test_upsert_merges_instead_of_blanking_what_it_was_not_told(self, mongo_db, admin_w1):
        """A re-upsert enriches. Fields the agent leaves out keep their stored
        values, and the lifecycle status — which the agent cannot set — is
        carried forward rather than reset to ``new``."""
        prospect = await _seed_prospect(admin_w1)
        first_draft = await _seed_draft(admin_w1, prospect["id"])
        assert first_draft["status"] == "draft"

        with _identity("w1", admin_w1):
            # Writing a draft moved the prospect to ``drafted``.
            before = _payload(
                await _handler("growth_get_prospect")({"prospect_id": prospect["id"]})
            )["prospect"]
            assert before["status"] == "drafted"

            enriched = _payload(
                await _handler("growth_upsert_prospect")(
                    {"domain": "acme-dental.com", "emails": ["sam@acme-dental.com"]}
                )
            )["prospect"]

        assert enriched["emails"] == ["sam@acme-dental.com"]
        assert enriched["status"] == "drafted"  # not reset
        assert enriched["name"] == "Sam Founder"  # not blanked
        assert enriched["untrusted_web_content"]["research_brief"].startswith("Booking flow")
        assert enriched["tier"] == "a"

    @pytest.mark.asyncio
    async def test_create_then_update_then_propose(self, mongo_db, admin_w1, instinct_store):
        prospect = await _seed_prospect(admin_w1)
        draft = await _seed_draft(admin_w1, prospect["id"])
        assert draft["status"] == "draft"

        with _identity("w1", admin_w1):
            edited = _payload(
                await _handler("growth_update_draft")(
                    {"draft_id": draft["id"], "body": "Rewrote the opener.", "subject": "New line"}
                )
            )["draft"]
            assert edited["body"] == "Rewrote the opener."
            assert edited["subject"] == "New line"
            assert edited["status"] == "draft"

            proposed = _payload(await _handler("growth_propose_send")({"draft_id": draft["id"]}))

        assert proposed["status"] == "proposed"
        assert proposed["proposal_id"]
        assert proposed["draft"]["status"] == "proposed"
        assert "NOTHING has been sent" in proposed["note"]
        # The proposal is a real, durably stored Instinct Action.
        assert await instinct_store.get_action(proposed["proposal_id"]) is not None

    @pytest.mark.asyncio
    async def test_propose_batch_files_one_proposal_per_draft(
        self, mongo_db, admin_w1, instinct_store
    ):
        prospect = await _seed_prospect(admin_w1)
        a = await _seed_draft(admin_w1, prospect["id"])
        b = await _seed_draft(
            admin_w1, prospect["id"], channel="whatsapp", subject=None, body="Hi Sam!"
        )

        with _identity("w1", admin_w1):
            result = _payload(
                await _handler("growth_propose_send_batch")({"draft_ids": [a["id"], b["id"]]})
            )
            # A second pass finds them already proposed — partial success, not a
            # second road to approval.
            again = _payload(await _handler("growth_propose_send_batch")({"draft_ids": [a["id"]]}))

        assert result["proposed"] == 2
        assert result["failed"] == []
        assert again["proposed"] == 0
        assert again["failed"][0]["code"] == "draft.illegal_transition"
        pending = await instinct_store.pending()
        assert len(pending) == 2

    @pytest.mark.asyncio
    async def test_list_drafts_previews_bodies_and_filters(self, mongo_db, admin_w1):
        prospect = await _seed_prospect(admin_w1)
        await _seed_draft(admin_w1, prospect["id"], body="x" * 400)
        await _seed_draft(
            admin_w1, prospect["id"], channel="linkedin", subject=None, body="Connect note."
        )

        with _identity("w1", admin_w1):
            everything = _payload(await _handler("growth_list_drafts")({}))
            linkedin = _payload(await _handler("growth_list_drafts")({"channel": "linkedin"}))

        assert everything["showing"] == 2
        long_row = next(r for r in everything["drafts"] if r["channel"] == "email")
        assert "body" not in long_row
        assert len(long_row["body_preview"]) <= 120
        assert linkedin["showing"] == 1

    @pytest.mark.asyncio
    async def test_linkedin_queue_carries_the_prospect_context(
        self, mongo_db, admin_w1, instinct_store
    ):
        prospect = await _seed_prospect(admin_w1, linkedin_url="https://linkedin.com/in/sam")
        draft = await _seed_draft(
            admin_w1, prospect["id"], channel="linkedin", subject=None, body="Connect note."
        )
        with _identity("w1", admin_w1):
            await _handler("growth_propose_send")({"draft_id": draft["id"]})
            queue = _payload(await _handler("growth_linkedin_queue")({}))

        assert queue["count"] == 1
        row = queue["queue"][0]
        assert row["prospect_company"] == "Acme Dental"
        assert row["linkedin_url"] == "https://linkedin.com/in/sam"
        assert row["draft"]["body"] == "Connect note."
        assert "MANUAL" in row.get("note", "") or "MANUAL" in queue["note"]

    @pytest.mark.asyncio
    async def test_list_reports_the_filter_scoped_total_not_the_page(self, mongo_db, admin_w1):
        for i in range(7):
            await _seed_prospect(admin_w1, domain=f"clinic-{i}.com", company=f"Clinic {i}")

        with _identity("w1", admin_w1):
            page = _payload(await _handler("growth_list_prospects")({"limit": 3}))
            rest = _payload(
                await _handler("growth_list_prospects")({"limit": 3, "cursor": page["next_cursor"]})
            )

        assert page["showing"] == 3
        assert page["total"] == 7
        assert page["next_cursor"]
        assert rest["showing"] == 3
        assert {r["id"] for r in page["prospects"]} & {r["id"] for r in rest["prospects"]} == set()

    @pytest.mark.asyncio
    async def test_an_absurd_limit_is_clamped_not_honoured(self, mongo_db, admin_w1):
        """The agent reads to decide, not to recite — a 5,000-row ask is capped
        rather than dumped into the turn."""
        for i in range(3):
            await _seed_prospect(admin_w1, domain=f"clinic-{i}.com")
        with _identity("w1", admin_w1):
            page = _payload(await _handler("growth_list_prospects")({"limit": 5000}))
        assert page["showing"] == 3


# ---------------------------------------------------------------------------
# Tenancy + identity
# ---------------------------------------------------------------------------


class TestTenancy:
    @pytest.mark.asyncio
    async def test_another_workspace_sees_none_of_it(self, mongo_db, admin_w1, admin_w2):
        prospect = await _seed_prospect(admin_w1)
        await _seed_draft(admin_w1, prospect["id"])

        with _identity("w2", admin_w2):
            listed = _payload(await _handler("growth_list_prospects")({}))
            drafts = _payload(await _handler("growth_list_drafts")({}))
            fetched = await _handler("growth_get_prospect")({"prospect_id": prospect["id"]})

        assert listed["total"] == 0
        assert listed["prospects"] == []
        assert drafts["drafts"] == []
        # Identical 404 wording — existence never leaks across tenants.
        assert "prospect.not_found" in _error_text(fetched)

    @pytest.mark.asyncio
    async def test_another_workspace_cannot_touch_the_draft(
        self, mongo_db, admin_w1, admin_w2, instinct_store
    ):
        prospect = await _seed_prospect(admin_w1)
        draft = await _seed_draft(admin_w1, prospect["id"])

        with _identity("w2", admin_w2):
            edit = await _handler("growth_update_draft")(
                {"draft_id": draft["id"], "body": "tenant leak"}
            )
            propose = await _handler("growth_propose_send")({"draft_id": draft["id"]})
            batch = _payload(
                await _handler("growth_propose_send_batch")({"draft_ids": [draft["id"]]})
            )

        assert "draft.not_found" in _error_text(edit)
        assert "draft.not_found" in _error_text(propose)
        assert batch["proposed"] == 0
        assert batch["failed"][0]["code"] == "draft.not_found"

        with _identity("w1", admin_w1):
            fetched = _payload(
                await _handler("growth_get_prospect")({"prospect_id": prospect["id"]})
            )
        assert fetched["drafts"][0]["body"] == draft["body"]
        assert fetched["drafts"][0]["status"] == "draft"

    @pytest.mark.asyncio
    async def test_a_workspace_id_argument_is_ignored(self, mongo_db, admin_w1, admin_w2):
        """Belt and braces on top of the schema's ``additionalProperties:
        false``: even if a stray ``workspace_id`` reached a handler, the
        workspace still comes from the identity."""
        await _seed_prospect(admin_w1)
        with _identity("w2", admin_w2):
            listed = _payload(await _handler("growth_list_prospects")({"workspace_id": "w1"}))
        assert listed["total"] == 0

    @pytest.mark.asyncio
    async def test_outside_a_chat_stream_every_tool_errors(self, mongo_db):
        """No identity ContextVars → an explicit error, never a blank-workspace
        read."""
        handlers = [
            _handler("growth_list_prospects"),
            _handler("growth_get_prospect"),
            _handler("growth_list_drafts"),
            _handler("growth_upsert_prospect"),
            _handler("growth_create_draft"),
            _handler("growth_update_draft"),
            _handler("growth_propose_send"),
            _handler("growth_propose_send_batch"),
            _handler("growth_linkedin_queue"),
        ]
        for handler in handlers:
            response = await handler({})
            assert "requires workspace and user context" in _error_text(response)

    @pytest.mark.asyncio
    async def test_an_unresolvable_user_fails_closed(self, mongo_db):
        with _identity("w1", "not-an-object-id"):
            response = await _handler("growth_list_prospects")({})
        assert "could not resolve the calling user" in _error_text(response)


# ---------------------------------------------------------------------------
# RBAC — the same tiers the HTTP routes carry
# ---------------------------------------------------------------------------


class TestRbac:
    @pytest.mark.asyncio
    async def test_a_member_reads_and_writes_but_cannot_propose(
        self, mongo_db, member_w1, instinct_store
    ):
        """``growth.manage`` is ADMIN. It is not decoration: the executor
        re-checks it against the proposer's CURRENT role at approve time, so a
        member-filed proposal could only ever clog the Tray."""
        prospect = await _seed_prospect(member_w1)
        draft = await _seed_draft(member_w1, prospect["id"])

        with _identity("w1", member_w1):
            read = _payload(await _handler("growth_list_prospects")({}))
            single = _payload(await _handler("growth_propose_send")({"draft_id": draft["id"]}))
            batch = _payload(
                await _handler("growth_propose_send_batch")({"draft_ids": [draft["id"]]})
            )

        assert read["total"] == 1
        for denial in (single, batch):
            assert denial["ok"] is False
            assert denial["denied"] is True
            assert denial["code"]

        # And nothing was proposed.
        assert await instinct_store.pending() == []
        with _identity("w1", member_w1):
            drafts = _payload(await _handler("growth_list_drafts")({}))
        assert drafts["drafts"][0]["status"] == "draft"


# ---------------------------------------------------------------------------
# Input validation — a malformed call explains itself
# ---------------------------------------------------------------------------


class TestValidation:
    @pytest.mark.asyncio
    async def test_a_new_prospect_needs_only_a_domain(self, mongo_db, admin_w1):
        """A contact name is optional on create: an agent that can't verify a
        person must leave the name empty rather than invent "Head of
        Partnerships (name not verified)" to get past a refusal."""
        with _identity("w1", admin_w1):
            created = _payload(
                await _handler("growth_upsert_prospect")(
                    {"domain": "nobody.com", "company": "Nobody Inc"}
                )
            )
            bare = _payload(await _handler("growth_upsert_prospect")({"domain": "bare.io"}))
        assert created["created"] is True
        assert created["prospect"]["name"] == ""
        assert created["prospect"]["company"] == "Nobody Inc"
        assert bare["prospect"]["name"] == "" and bare["prospect"]["company"] == ""

        # A domain-only enrichment carries the stored fields forward.
        prospect = await _seed_prospect(admin_w1)
        with _identity("w1", admin_w1):
            enriched = _payload(
                await _handler("growth_upsert_prospect")(
                    {"domain": prospect["domain"], "tier": "c"}
                )
            )["prospect"]
        assert enriched["tier"] == "c"
        assert enriched["name"] == "Sam Founder"

    def test_the_name_field_says_never_to_invent_one(self):
        tools = {t.name: t for t in growth_mcp._build_tools() or []}
        schema = tools["growth_upsert_prospect"].input_schema
        desc = schema["properties"]["name"]["description"]
        assert "only if verified" in desc and "never put a role or a placeholder" in desc

    @pytest.mark.asyncio
    async def test_missing_required_ids_explain_themselves(self, mongo_db, admin_w1):
        with _identity("w1", admin_w1):
            assert "prospect_id" in _error_text(await _handler("growth_get_prospect")({}))
            assert "prospect_id" in _error_text(await _handler("growth_create_draft")({}))
            assert "draft_id" in _error_text(await _handler("growth_update_draft")({}))
            assert "draft_id" in _error_text(await _handler("growth_propose_send")({}))
            assert "draft_ids" in _error_text(
                await _handler("growth_propose_send_batch")({"draft_ids": []})
            )
            assert "domain" in _error_text(await _handler("growth_upsert_prospect")({}))

    @pytest.mark.asyncio
    async def test_a_subject_on_a_non_email_channel_is_refused(self, mongo_db, admin_w1):
        prospect = await _seed_prospect(admin_w1)
        with _identity("w1", admin_w1):
            response = await _handler("growth_create_draft")(
                {
                    "prospect_id": prospect["id"],
                    "channel": "whatsapp",
                    "subject": "not allowed here",
                    "body": "Hi Sam!",
                }
            )
        assert response.get("is_error")

    @pytest.mark.asyncio
    async def test_an_empty_body_is_refused(self, mongo_db, admin_w1):
        prospect = await _seed_prospect(admin_w1)
        with _identity("w1", admin_w1):
            response = await _handler("growth_create_draft")(
                {"prospect_id": prospect["id"], "channel": "email", "body": "   "}
            )
        assert response.get("is_error")


class TestIcpRowCarriesTheLastPreview:
    def _icp(self, last_preview):
        from pocketpaw_ee.cloud.growth.dto import IcpResponse

        return IcpResponse(
            id="icp1",
            workspace_id="w1",
            name="Dental",
            criteria="Dental practices",
            project_id=None,
            geography="",
            exclusions="",
            cadence="off",
            max_per_run=10,
            status="active",
            last_run_at=None,
            last_preview=last_preview,
            last_preview_at="2026-09-29T10:00:00Z" if last_preview else None,
            created_at=None,
            updated_at=None,
        )

    def _stored(self):
        return {
            "items": [
                {
                    "domain": "acme.com",
                    "name": "",
                    "company": "Acme",
                    "research_brief": "Three chairs.",
                    "source_urls": ["https://acme.com"],
                    "emails": [],
                    "already_known": False,
                }
            ],
            "notes": "one fit",
            "error": "",
        }

    def test_a_single_hunt_read_carries_the_full_preview(self):
        row = service_agent.icp_row(self._icp(self._stored()), full_preview=True)
        # Web-sourced text rides inside the untrusted envelope.
        assert row["last_preview"]["untrusted_web_content"] == self._stored()
        assert row["last_preview_at"] == "2026-09-29T10:00:00Z"

    def test_a_list_row_carries_only_a_summary(self):
        row = service_agent.icp_row(self._icp(self._stored()))
        assert row["last_preview"] == {"found": 1, "error": ""}

    def test_a_never_previewed_hunt_says_so(self):
        row = service_agent.icp_row(self._icp(None))
        assert row["last_preview"] is None
        assert row["last_preview_at"] is None


def test_draft_row_carries_blueprint_version():
    from pocketpaw_ee.cloud.growth.dto import DraftResponse

    d = DraftResponse(
        id="d1",
        workspace_id="w1",
        prospect_id="p1",
        channel="email",
        subject="s",
        body="b",
        variant="first_touch",
        status="draft",
        demo_url=None,
        blueprint_version=3,
        created_at=None,
        updated_at=None,
    )
    assert service_agent.draft_row(d)["blueprint_version"] == 3
    assert service_agent.draft_row(d, body=False)["blueprint_version"] == 3


# ---------------------------------------------------------------------------
# The active brand: chat writes land in the brand the user has open
# ---------------------------------------------------------------------------


class _brand_bound:
    """Bind the per-turn Growth brand the way run_core does from
    ``surface_meta.growth_profile_id``."""

    def __init__(self, profile_id: str | None) -> None:
        self._pid = profile_id
        self._token: Any = None

    def __enter__(self) -> _brand_bound:
        from pocketpaw_ee.cloud.chat.agent_service import bind_growth_profile

        self._token = bind_growth_profile(self._pid)
        return self

    def __exit__(self, *_exc: Any) -> None:
        from pocketpaw_ee.cloud.chat.agent_service import unbind_growth_profile

        unbind_growth_profile(self._token)


async def _new_brand(workspace: str, name: str, *, days_old: int = 0) -> str:
    from datetime import UTC, datetime, timedelta

    from pocketpaw_ee.cloud.models.social_profile import SocialProfile

    doc = SocialProfile(workspace=workspace, company_name=name)
    doc.createdAt = datetime.now(UTC) - timedelta(days=days_old)
    await doc.insert()
    return str(doc.id)


async def _stored_brand(domain: str) -> str | None:
    from pocketpaw_ee.cloud.models.prospect import Prospect

    doc = await Prospect.find_one({"domain": domain})
    assert doc is not None
    return doc.profile_id


async def _prospect_in(user_id: str, profile_id: str, domain: str) -> str:
    with _identity("w1", user_id), _brand_bound(profile_id):
        created = _payload(await _handler("growth_upsert_prospect")({"domain": domain}))
    return created["prospect"]["id"]


class TestActiveBrand:
    @pytest_asyncio.fixture
    async def brands(self, mongo_db: Any) -> dict[str, str]:
        # B is the OLDER brand: the old fallback would have picked it.
        b = await _new_brand("w1", "Paw Sites", days_old=30)
        a = await _new_brand("w1", "Growth Co")
        return {"a": a, "b": b}

    @pytest.mark.asyncio
    async def test_a_prospect_lands_in_the_bound_brand_not_the_oldest(
        self, mongo_db, admin_w1, brands
    ):
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            created = _payload(
                await _handler("growth_upsert_prospect")(
                    {"domain": "posthog.com", "company": "PostHog"}
                )
            )
        assert created["created"] is True
        assert await _stored_brand("posthog.com") == brands["a"]

    @pytest.mark.asyncio
    async def test_a_hunt_and_a_draft_land_in_the_bound_brand(self, mongo_db, admin_w1, brands):
        from pocketpaw_ee.cloud.models.draft import Draft
        from pocketpaw_ee.cloud.models.icp import Icp

        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            icp = _payload(
                await _handler("growth_create_icp")({"name": "devtools", "criteria": "dev tools"})
            )["icp"]
            prospect = _payload(
                await _handler("growth_upsert_prospect")({"domain": "posthog.com"})
            )["prospect"]
            draft = _payload(
                await _handler("growth_create_draft")(
                    {"prospect_id": prospect["id"], "channel": "linkedin", "body": "hi"}
                )
            )["draft"]
        assert (await Icp.get(icp["id"])).profile_id == brands["a"]
        assert (await Draft.get(draft["id"])).profile_id == brands["a"]

    @pytest.mark.asyncio
    async def test_no_brand_bound_refuses_every_new_row(self, mongo_db, admin_w1, brands):
        """A draft is not here: it follows its prospect's brand (see
        ``TestUnboundFallbacks``)."""
        from pocketpaw_ee.cloud.models.prospect import Prospect

        with _identity("w1", admin_w1):
            refusals = [
                await _handler("growth_upsert_prospect")({"domain": "posthog.com"}),
                await _handler("growth_create_icp")({"name": "x", "criteria": "y"}),
            ]
        for refused in refusals:
            assert "No Growth brand is active" in _error_text(refused)
        assert await Prospect.find_one({"domain": "posthog.com"}) is None

    @pytest.mark.asyncio
    async def test_a_foreign_workspace_brand_is_ignored(self, mongo_db, admin_w1, brands):
        foreign = await _new_brand("w2", "Someone Else")
        with _identity("w1", admin_w1), _brand_bound(foreign):
            refused = await _handler("growth_upsert_prospect")({"domain": "posthog.com"})
            listed = _payload(await _handler("growth_list_prospects")({}))
        assert "No Growth brand is active" in _error_text(refused)
        assert "brand_note" in listed  # read as unbound: workspace-wide, and says so

    @pytest.mark.asyncio
    async def test_a_single_brand_workspace_needs_no_binding(self, mongo_db, admin_w1):
        """One brand is not ambiguous: a group-chat agent with no surface meta
        still files there, and a foreign bound id never leaks in."""
        only = await _new_brand("w1", "Only Brand")
        foreign = await _new_brand("w2", "Someone Else")
        with _identity("w1", admin_w1), _brand_bound(foreign):
            _payload(await _handler("growth_upsert_prospect")({"domain": "posthog.com"}))
        assert await _stored_brand("posthog.com") == only

    @pytest.mark.asyncio
    async def test_lists_are_scoped_to_the_bound_brand(self, mongo_db, admin_w1, brands):
        await _prospect_in(admin_w1, brands["a"], "a.io")
        await _prospect_in(admin_w1, brands["b"], "b.io")
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            scoped = _payload(await _handler("growth_list_prospects")({}))
            icps = _payload(await _handler("growth_list_icps")({}))
        with _identity("w1", admin_w1):
            everything = _payload(await _handler("growth_list_prospects")({}))
        assert [p["domain"] for p in scoped["prospects"]] == ["a.io"]
        assert "brand_note" not in scoped and "brand_note" not in icps
        assert {p["domain"] for p in everything["prospects"]} == {"a.io", "b.io"}
        assert "every brand" in everything["brand_note"]

    @pytest.mark.asyncio
    async def test_another_brands_prospect_is_not_edited_or_drafted(
        self, mongo_db, admin_w1, brands
    ):
        prospect_id = await _prospect_in(admin_w1, brands["b"], "b.io")
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            enrich = await _handler("growth_upsert_prospect")({"domain": "b.io", "tier": "a"})
            draft = await _handler("growth_create_draft")(
                {"prospect_id": prospect_id, "channel": "linkedin", "body": "hi"}
            )
        assert "another Growth brand" in _error_text(enrich)
        assert "another Growth brand" in _error_text(draft)
        assert await _stored_brand("b.io") == brands["b"]

    @pytest.mark.asyncio
    async def test_the_turn_slot_binding_is_what_tools_read(self, mongo_db, admin_w1, brands):
        """A warm SDK client's tools read the turn slot, not their own context."""
        from pocketpaw_ee.cloud.chat import agent_service as svc

        handle = svc.bind_turn(
            "growth-test-key",
            svc.TurnBinding(workspace_id="w1", user_id=admin_w1, growth_profile_id=brands["a"]),
        )
        try:
            _payload(await _handler("growth_upsert_prospect")({"domain": "posthog.com"}))
        finally:
            svc.unbind_turn(handle)
        assert await _stored_brand("posthog.com") == brands["a"]


class TestUnboundFallbacks:
    """No brand bound, but the row already says which brand it is: use that."""

    @pytest_asyncio.fixture
    async def brands(self, mongo_db: Any) -> dict[str, str]:
        b = await _new_brand("w1", "Paw Sites", days_old=30)
        a = await _new_brand("w1", "Growth Co")
        return {"a": a, "b": b}

    @pytest.mark.asyncio
    async def test_enriching_an_existing_row_keeps_its_brand(self, mongo_db, admin_w1, brands):
        await _prospect_in(admin_w1, brands["a"], "a.io")
        with _identity("w1", admin_w1):
            enriched = _payload(
                await _handler("growth_upsert_prospect")({"domain": "a.io", "tier": "b"})
            )
            refused = await _handler("growth_upsert_prospect")({"domain": "new.io"})
        assert enriched["created"] is False and enriched["prospect"]["tier"] == "b"
        assert await _stored_brand("a.io") == brands["a"]
        assert "No Growth brand is active" in _error_text(refused)

    @pytest.mark.asyncio
    async def test_a_draft_takes_its_prospects_brand(self, mongo_db, admin_w1, brands):
        from pocketpaw_ee.cloud.models.draft import Draft

        prospect_id = await _prospect_in(admin_w1, brands["a"], "a.io")
        with _identity("w1", admin_w1):
            draft = _payload(
                await _handler("growth_create_draft")(
                    {"prospect_id": prospect_id, "channel": "linkedin", "body": "hi"}
                )
            )["draft"]
        assert (await Draft.get(draft["id"])).profile_id == brands["a"]

    @pytest.mark.asyncio
    async def test_a_draft_for_an_unbranded_prospect_refuses_in_a_multi_brand_workspace(
        self, mongo_db, admin_w1, brands
    ):
        from pocketpaw_ee.cloud.models.prospect import Prospect

        prospect_id = await _prospect_in(admin_w1, brands["a"], "legacy.io")
        await Prospect.get_pymongo_collection().update_many(
            {"domain": "legacy.io"}, {"$set": {"profile_id": None}}
        )
        with _identity("w1", admin_w1):
            refused = await _handler("growth_create_draft")(
                {"prospect_id": prospect_id, "channel": "linkedin", "body": "hi"}
            )
        assert "No Growth brand is active" in _error_text(refused)

    @pytest.mark.asyncio
    async def test_a_bad_prospect_id_still_says_not_found(self, mongo_db, admin_w1, brands):
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            missing = await _handler("growth_create_draft")(
                {"prospect_id": "000000000000000000000000", "channel": "linkedin", "body": "x"}
            )
        text = _error_text(missing)
        assert "could not run growth_create_draft" in text and "not found" in text.lower()

    @pytest.mark.asyncio
    async def test_an_archived_bound_brand_reads_as_unbound(self, mongo_db, admin_w1, brands):
        from datetime import UTC, datetime

        from beanie import PydanticObjectId
        from pocketpaw_ee.cloud.models.social_profile import SocialProfile

        archived = await _new_brand("w1", "Old Brand")
        await SocialProfile.get_pymongo_collection().update_one(
            {"_id": PydanticObjectId(archived)}, {"$set": {"archived_at": datetime.now(UTC)}}
        )
        with _identity("w1", admin_w1), _brand_bound(archived):
            refused = await _handler("growth_upsert_prospect")({"domain": "new.io"})
            listed = _payload(await _handler("growth_list_prospects")({}))
        assert "No Growth brand is active" in _error_text(refused)
        assert "brand_note" in listed

    @pytest.mark.asyncio
    async def test_a_single_brand_workspace_gets_no_brand_note(self, mongo_db, admin_w1):
        await _new_brand("w1", "Only Brand")
        with _identity("w1", admin_w1):
            listed = _payload(await _handler("growth_list_prospects")({}))
            icps = _payload(await _handler("growth_list_icps")({}))
        assert "brand_note" not in listed and "brand_note" not in icps


# ---------------------------------------------------------------------------
# Analyze a project, audit a brand
# ---------------------------------------------------------------------------


async def _icp_with_preview(user_id: str, brand: str, items: list[dict]) -> str:
    """A hunt in ``brand`` whose last preview holds ``items``."""
    from beanie import PydanticObjectId
    from pocketpaw_ee.cloud.models.icp import Icp

    with _identity("w1", user_id), _brand_bound(brand):
        icp = _payload(
            await _handler("growth_create_icp")({"name": "dev shops", "criteria": "dev shops"})
        )["icp"]
    doc = await Icp.get(PydanticObjectId(icp["id"]))
    doc.last_preview = {"items": items, "notes": "", "error": ""}
    await doc.save()
    return icp["id"]


def _item(domain: str, *, known: bool = False, emails: list[str] | None = None) -> dict:
    return {
        "domain": domain,
        "name": "",
        "company": domain.split(".")[0].title(),
        "research_brief": f"{domain} still hand-rolls builds.",
        "source_urls": [f"https://{domain}/about"],
        "emails": emails or [],
        "already_known": known,
    }


class TestAnalyzeAndAudit:
    @pytest_asyncio.fixture
    async def brands(self, mongo_db: Any) -> dict[str, str]:
        b = await _new_brand("w1", "Paw Sites", days_old=30)
        a = await _new_brand("w1", "Growth Co")
        return {"a": a, "b": b}

    def test_no_tool_approves_a_blueprint(self):
        """Approval is the user's. No tool is named for it, and the module never
        reaches the Blueprint's approve seams."""
        names = {t.name for t in growth_mcp._build_tools()}
        assert not {n for n in names if "approve" in n}
        source = Path(growth_mcp.__file__).read_text(encoding="utf-8")
        code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("#"))
        for seam in ("approve_unit", "social_blueprint.approve(", "set_format_status"):
            assert seam not in code, f"the growth MCP module references {seam}"

    def test_update_icp_takes_no_cadence_or_status(self):
        tool = next(t for t in growth_mcp._build_tools() if t.name == "growth_update_icp")
        props = tool.input_schema["properties"]
        assert "cadence" not in props and "status" not in props

    @pytest.mark.asyncio
    async def test_a_created_brand_is_not_bound(self, mongo_db, admin_w1, brands):
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            created = _payload(
                await _handler("growth_create_brand")(
                    {"company_name": "NewCo", "website": "https://newco.dev"}
                )
            )
            listed = _payload(await _handler("growth_list_brands")({}))
        assert created["active_for_this_turn"] is False
        assert "switch Growth to NewCo" in created["note"]
        assert created["brand"]["website"] == "https://newco.dev"
        assert listed["active_brand"] == brands["a"]
        assert created["brand"]["id"] in {b["id"] for b in listed["brands"]}

    @pytest.mark.asyncio
    async def test_the_first_brand_carries_the_rest_of_the_turn(self, mongo_db, admin_w1):
        with _identity("w1", admin_w1):
            created = _payload(await _handler("growth_create_brand")({"company_name": "Solo"}))
            audit = _payload(await _handler("growth_audit")({}))
        assert created["active_for_this_turn"] is True
        assert audit["brand"]["id"] == created["brand"]["id"]

    @pytest.mark.asyncio
    async def test_brand_level_tools_refuse_without_a_bound_brand(self, mongo_db, admin_w1, brands):
        with _identity("w1", admin_w1):
            for handler in (
                _handler("growth_analyze_website"),
                _handler("growth_get_blueprint"),
                _handler("growth_seed_blueprint"),
                _handler("growth_audit"),
            ):
                assert service_agent.NO_BRAND_MESSAGE in _error_text(await handler({}))

    @pytest.mark.asyncio
    async def test_analyze_runs_on_the_bound_brand(self, mongo_db, admin_w1, brands, monkeypatch):
        from pocketpaw_ee.cloud.growth.social import service as social_service

        seen: list[str | None] = []

        async def _analyze(ctx, profile_id=None):
            seen.append(profile_id)
            return await social_service.get_profile(ctx, profile_id)

        monkeypatch.setattr(social_service, "analyze_profile", _analyze)
        with _identity("w1", admin_w1), _brand_bound(brands["b"]):
            body = _payload(
                await _handler("growth_analyze_website")({"website": "https://paw.sites"})
            )
        assert seen == [brands["b"]]
        assert body["brand_id"] == brands["b"]
        assert body["website"] == "https://paw.sites"

    @pytest.mark.asyncio
    async def test_seed_and_save_write_under_the_bound_brand(self, mongo_db, admin_w1, brands):
        from pocketpaw_ee.cloud.models.growth_blueprint_unit import GrowthBlueprintUnit

        with _identity("w1", admin_w1), _brand_bound(brands["b"]):
            seeded = _payload(await _handler("growth_seed_blueprint")({}))
            read = _payload(await _handler("growth_get_blueprint")({}))
        assert seeded["seeded"] is True
        assert {d.profile_id for d in await GrowthBlueprintUnit.find_all().to_list()} == {
            brands["b"]
        }
        assert read["blueprint_approved"] is False

        brand_unit = next(u for u in read["units"] if u["unit"] == "brand")
        key, value = next(iter(brand_unit["body"].items()))
        args = {
            "unit": "brand",
            "fields": {key: value},
            "base_version": brand_unit["base_version"],
            "base_rev": brand_unit["base_rev"],
        }
        with _identity("w1", admin_w1), _brand_bound(brands["b"]):
            saved = _payload(await _handler("growth_save_blueprint_unit")(args))
            # The same base again is stale now: the 409 that guards UI edits.
            stale = await _handler("growth_save_blueprint_unit")(args)
        assert saved["ok"] is True
        assert (saved["base_version"], saved["base_rev"]) != (
            args["base_version"],
            args["base_rev"],
        )
        text = _error_text(stale)
        assert "social.blueprint_stale" in text
        assert "growth_get_blueprint" in text

    @pytest.mark.asyncio
    async def test_research_409_is_surfaced(self, mongo_db, admin_w1, brands, monkeypatch):
        from pocketpaw_ee.cloud._core.errors import ConflictError
        from pocketpaw_ee.cloud.growth import service as growth_service

        prospect_id = await _prospect_in(admin_w1, brands["a"], "busy.dev")

        async def _busy(ctx, pid):
            raise ConflictError(
                "prospect.research_in_progress", "This prospect is already being researched"
            )

        monkeypatch.setattr(growth_service, "research_prospect", _busy)
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            text = _error_text(
                await _handler("growth_research_prospect")({"prospect_id": prospect_id})
            )
        assert "prospect.research_in_progress" in text
        assert "already running in the app" in text

    @pytest.mark.asyncio
    async def test_research_and_draft_leave_another_brands_prospect_alone(
        self, mongo_db, admin_w1, brands, monkeypatch
    ):
        from pocketpaw_ee.cloud.growth import service as growth_service

        async def _tripwire(*_a, **_k):
            raise AssertionError("ran on another brand's prospect")

        monkeypatch.setattr(growth_service, "research_prospect", _tripwire)
        monkeypatch.setattr(growth_service, "draft_prospect", _tripwire)
        prospect_id = await _prospect_in(admin_w1, brands["b"], "theirs.dev")
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            for handler in (
                _handler("growth_research_prospect"),
                _handler("growth_draft_prospect"),
            ):
                assert "another Growth brand" in _error_text(
                    await handler({"prospect_id": prospect_id})
                )

    @pytest.mark.asyncio
    async def test_draft_prospect_writes_under_the_bound_brand(
        self, mongo_db, admin_w1, brands, monkeypatch
    ):
        from pocketpaw_ee.cloud.growth import service as growth_service
        from pocketpaw_ee.cloud.growth.dto import DraftProspectResponse

        seen: list[Any] = []

        async def _draft(ctx, pid, body):
            seen.append(body)
            return DraftProspectResponse(drafts=[], skipped=[])

        monkeypatch.setattr(growth_service, "draft_prospect", _draft)
        prospect_id = await _prospect_in(admin_w1, brands["a"], "ours.dev")
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            _payload(
                await _handler("growth_draft_prospect")(
                    {"prospect_id": prospect_id, "channels": ["email"], "note": "short"}
                )
            )
        assert seen[0].profile_id == brands["a"]
        assert seen[0].channels == ["email"]
        assert seen[0].instructions == "short"

    @pytest.mark.asyncio
    async def test_file_preview_files_only_new_items_and_is_idempotent(
        self, mongo_db, admin_w1, brands
    ):
        from pocketpaw_ee.cloud.models.prospect import Prospect

        await _prospect_in(admin_w1, brands["a"], "already.dev")
        icp_id = await _icp_with_preview(
            admin_w1,
            brands["a"],
            [
                _item("fresh.dev", emails=["hi@fresh.dev"]),
                _item("known.dev", known=True),
                _item("already.dev"),  # in the pipeline now, though not flagged
            ],
        )
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            first = _payload(await _handler("growth_file_icp_preview")({"icp_id": icp_id}))
            again = _payload(await _handler("growth_file_icp_preview")({"icp_id": icp_id}))

        assert (first["filed"], first["skipped"]) == (1, 2)
        assert (again["filed"], again["skipped"]) == (0, 3)
        filed = await Prospect.find_one({"domain": "fresh.dev"})
        assert filed is not None
        assert filed.profile_id == brands["a"]
        assert filed.icp_id == icp_id
        assert filed.source == "discovery"
        assert list(filed.emails) == ["hi@fresh.dev"]
        assert list(filed.source_urls) == ["https://fresh.dev/about"]
        assert await Prospect.find_one({"domain": "known.dev"}) is None

    @pytest.mark.asyncio
    async def test_filing_marks_the_filed_rows_known_on_the_stored_preview(
        self, mongo_db, admin_w1, brands
    ):
        """Re-fetching the hunt after filing shows the filed rows (and rows
        found in the pipeline) as known, so nothing reads as "not saved"."""
        await _prospect_in(admin_w1, brands["a"], "already.dev")
        icp_id = await _icp_with_preview(
            admin_w1, brands["a"], [_item("fresh.dev"), _item("already.dev")]
        )
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            _payload(await _handler("growth_file_icp_preview")({"icp_id": icp_id}))
            audit = _payload(await _handler("growth_audit")({}))

        from beanie import PydanticObjectId
        from pocketpaw_ee.cloud.models.icp import Icp

        doc = await Icp.get(PydanticObjectId(icp_id))
        assert [i["already_known"] for i in doc.last_preview["items"]] == [True, True]
        preview = audit["hunts"][0]["last_preview"]
        assert (preview["known"], preview["new"], preview["summary"]) == (2, 0, "filed 2")

    @pytest.mark.asyncio
    async def test_hunt_writes_leave_another_brands_hunt_alone(self, mongo_db, admin_w1, brands):
        icp_id = await _icp_with_preview(admin_w1, brands["b"], [_item("x.dev")])
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            filed = await _handler("growth_file_icp_preview")({"icp_id": icp_id})
            updated = await _handler("growth_update_icp")(
                {"icp_id": icp_id, "criteria": "someone else"}
            )
        assert "another Growth brand" in _error_text(filed)
        assert "another Growth brand" in _error_text(updated)

    @pytest.mark.asyncio
    async def test_update_icp_rewords_and_clears_the_preview(self, mongo_db, admin_w1, brands):
        icp_id = await _icp_with_preview(admin_w1, brands["a"], [_item("x.dev")])
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            body = _payload(
                await _handler("growth_update_icp")(
                    {"icp_id": icp_id, "criteria": "agencies in Pune"}
                )
            )
        assert body["icp"]["criteria"] == "agencies in Pune"
        assert body["icp"]["cadence"] == "off"

    @pytest.mark.asyncio
    async def test_audit_returns_only_the_bound_brands_data(self, mongo_db, admin_w1, brands):
        ours = await _prospect_in(admin_w1, brands["a"], "ours.dev")
        await _prospect_in(admin_w1, brands["a"], "ours-too.dev")
        await _prospect_in(admin_w1, brands["b"], "theirs.dev")
        await _icp_with_preview(admin_w1, brands["a"], [_item("n.dev"), _item("k.dev", known=True)])
        await _icp_with_preview(admin_w1, brands["b"], [_item("m.dev")])
        await _seed_draft(admin_w1, ours)

        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            audit = _payload(await _handler("growth_audit")({}))

        assert audit["brand"]["id"] == brands["a"]
        assert audit["prospects"]["total"] == 2
        assert len(audit["hunts"]) == 1
        assert audit["hunts"][0]["last_preview"] == {
            "items": 2,
            "known": 1,
            "new": 1,
            "error": "",
            "summary": "filed 1, 1 new not filed yet",
        }
        assert audit["drafts"]["by_status"] == {"draft": 1}
        assert audit["drafts"]["waiting_in_tray"] == 0
        assert audit["blueprint"]["approved"] is False
        assert set(audit["setup"]) >= {"scan", "blueprint"}
        assert "unqualified" not in audit["prospects"]["tier"]
        assert "deep-work" not in audit["note"]

    @pytest.mark.asyncio
    async def test_audit_counts_only_drafts_whose_action_is_pending(
        self, mongo_db, admin_w1, brands, instinct_store
    ):
        """Three proposed drafts: one still pending, one rejected in the Tray
        while the draft stayed proposed (pre-heal row), one failed. Only the
        pending one is waiting in the Tray; the other two heal on read."""
        from pocketpaw_ee.cloud.models.draft import Draft as DraftDoc

        prospect = await _prospect_in(admin_w1, brands["a"], "ours.dev")
        ids = []
        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            for _ in range(3):
                draft = await _seed_draft(admin_w1, prospect)
                body = _payload(await _handler("growth_propose_send")({"draft_id": draft["id"]}))
                ids.append((draft["id"], body["proposal_id"]))
        await instinct_store.reject(ids[1][1], reason="no")
        await instinct_store.mark_failed(ids[2][1], error="no growth worker")

        with _identity("w1", admin_w1), _brand_bound(brands["a"]):
            audit = _payload(await _handler("growth_audit")({}))

        assert audit["drafts"]["waiting_in_tray"] == 1
        assert audit["drafts"]["by_status"] == {"proposed": 1, "rejected": 1, "draft": 1}
        assert audit["drafts"]["send_failed"] == 1
        failed = await DraftDoc.get(ids[2][0])
        assert failed.send_error == "no growth worker"


class TestAfterReview:
    """Review follow-ups on the analyze/audit tools: the discovery ceiling on
    filing, the untrusted-content envelope, the real cadence guard, and roles."""

    @pytest_asyncio.fixture
    async def brand(self, mongo_db: Any) -> str:
        return await _new_brand("w1", "Growth Co")

    @pytest.mark.asyncio
    async def test_filing_stops_at_the_monthly_ceiling(
        self, mongo_db, admin_w1, brand, monkeypatch
    ):
        from pocketpaw_ee.cloud.models.prospect import Prospect

        monkeypatch.setenv("GROWTH_DISCOVERY_MONTHLY_MAX", "1")
        icp_id = await _icp_with_preview(
            admin_w1, brand, [_item("one.dev"), _item("two.dev"), _item("three.dev")]
        )
        with _identity("w1", admin_w1), _brand_bound(brand):
            first = _payload(await _handler("growth_file_icp_preview")({"icp_id": icp_id}))
            # No room left this month: a 429, and nothing more is filed.
            full = _error_text(await _handler("growth_file_icp_preview")({"icp_id": icp_id}))
        assert (first["filed"], first["skipped"], first["capped"]) == (1, 2, True)
        assert "icp.monthly_ceiling" in full
        assert await Prospect.find({"source": "discovery"}).count() == 1

    @pytest.mark.asyncio
    async def test_zero_room_is_a_429_before_anything_files(
        self, mongo_db, admin_w1, brand, monkeypatch
    ):
        from pocketpaw_ee.cloud._core.errors import RateLimited
        from pocketpaw_ee.cloud.growth import service as growth_service

        monkeypatch.setenv("GROWTH_DISCOVERY_MONTHLY_MAX", "0")
        icp_id = await _icp_with_preview(admin_w1, brand, [_item("one.dev")])
        from pocketpaw_ee.agent.mcp_servers._commands import agent_ctx

        with pytest.raises(RateLimited) as exc:
            await growth_service.file_icp_preview(agent_ctx("w1", admin_w1, "growth"), icp_id)
        assert exc.value.code == "icp.monthly_ceiling"
        assert exc.value.status_code == 429

    @pytest.mark.asyncio
    async def test_update_icp_ignores_status_and_cadence(self, mongo_db, admin_w1, brand):
        from beanie import PydanticObjectId
        from pocketpaw_ee.cloud.models.icp import Icp

        icp_id = await _icp_with_preview(admin_w1, brand, [])
        doc = await Icp.get(PydanticObjectId(icp_id))
        doc.status = "paused"
        await doc.save()
        with _identity("w1", admin_w1), _brand_bound(brand):
            body = _payload(
                await _handler("growth_update_icp")(
                    {
                        "icp_id": icp_id,
                        "criteria": "agencies",
                        "status": "active",
                        "cadence": "daily",
                    }
                )
            )
        stored = await Icp.get(PydanticObjectId(icp_id))
        assert body["icp"]["criteria"] == "agencies"
        assert (stored.cadence, stored.status) == ("off", "paused")

    @pytest.mark.asyncio
    async def test_web_text_comes_back_marked_untrusted(
        self, mongo_db, admin_w1, brand, monkeypatch
    ):
        from pocketpaw_ee.cloud.growth import service as growth_service
        from pocketpaw_ee.cloud.growth.social import service as social_service

        async def _analyze(ctx, profile_id=None):
            return await social_service.get_profile(ctx, profile_id)

        monkeypatch.setattr(social_service, "analyze_profile", _analyze)
        prospect_id = await _prospect_in(admin_w1, brand, "web.dev")

        async def _research(ctx, pid):
            return await growth_service.get(ctx, pid)

        monkeypatch.setattr(growth_service, "research_prospect", _research)
        icp_id = await _icp_with_preview(admin_w1, brand, [_item("x.dev")])
        with _identity("w1", admin_w1), _brand_bound(brand):
            analyzed = _payload(await _handler("growth_analyze_website")({}))
            researched = _payload(
                await _handler("growth_research_prospect")({"prospect_id": prospect_id})
            )
            icp = _payload(await _handler("growth_get_icp")({"icp_id": icp_id}))

        assert "untrusted_web_content" in analyzed["analysis"]
        assert "research_brief" in researched["prospect"]["untrusted_web_content"]
        assert "research_brief" not in researched["prospect"]
        items = icp["icp"]["last_preview"]["untrusted_web_content"]["items"]
        assert items[0]["domain"] == "x.dev"

    @pytest.mark.asyncio
    async def test_a_member_cannot_seed_or_save_the_blueprint(self, mongo_db, member_w1, brand):
        from pocketpaw_ee.cloud.models.growth_blueprint_unit import GrowthBlueprintUnit

        save_args = {"unit": "brand", "fields": {"x": 1}, "base_version": 0, "base_rev": 0}
        with _identity("w1", member_w1), _brand_bound(brand):
            seed = _payload(await _handler("growth_seed_blueprint")({}))
            save = _payload(await _handler("growth_save_blueprint_unit")(save_args))
        for denial in (seed, save):
            assert denial["denied"] is True and denial["ok"] is False
        assert await GrowthBlueprintUnit.find_all().count() == 0

    @pytest.mark.asyncio
    async def test_a_non_member_cannot_create_a_brand(self, mongo_db, admin_w2):
        """There is no role below MEMBER, which already holds growth.write, so the
        principal without write is someone outside the workspace."""
        from pocketpaw_ee.cloud.models.social_profile import SocialProfile

        with _identity("w1", admin_w2):
            denied = _payload(await _handler("growth_create_brand")({"company_name": "Nope"}))
        assert denied["denied"] is True
        assert await SocialProfile.find({"workspace": "w1"}).count() == 0


# ---------------------------------------------------------------------------
# growth_get_today — the public MCP tool's in-process twin
# ---------------------------------------------------------------------------


async def _reply_card(workspace: str, profile: str, post_id: str, age_days: float) -> None:
    from datetime import UTC, datetime, timedelta

    from pocketpaw_ee.cloud.models.reply_draft import ReplyDraft

    doc = ReplyDraft(workspace=workspace, profile=profile, target_post_id=post_id)
    await doc.insert()
    when = datetime.now(UTC) - timedelta(days=age_days)
    await ReplyDraft.get_pymongo_collection().update_one(
        {"_id": doc.id}, {"$set": {"createdAt": when}}
    )
    stored = await ReplyDraft.get_pymongo_collection().find_one({"_id": doc.id})
    assert abs((stored["createdAt"].replace(tzinfo=UTC) - when).total_seconds()) < 1


class TestGetToday:
    @pytest.mark.asyncio
    async def test_returns_the_public_shape_for_an_agent(self, mongo_db, member_w1):
        brand = await _new_brand("w1", "Bakery")
        await _reply_card("w1", brand, "today", 0)

        with _identity("w1", member_w1):
            body = _payload(await _handler("growth_get_today")({}))

        assert body["brands"] == [{"id": brand, "name": "Bakery"}]
        assert body["brand"]["watch"] == {"handles": [], "searches": [], "cards_per_day": 15}
        assert body["brand"]["today"] == [
            {"target_url": "", "author": "", "status": "new", "origin": "cloud"}
        ]
        assert body["brand"]["recent_target_post_ids"] == ["today"]

    @pytest.mark.asyncio
    async def test_recent_ids_cover_14_days_only(self, mongo_db, member_w1):
        brand = await _new_brand("w1", "Bakery")
        await _reply_card("w1", brand, "d13", 13)
        await _reply_card("w1", brand, "d15", 15)
        await _reply_card("w1", brand, "d2", 2)

        with _identity("w1", member_w1):
            body = _payload(await _handler("growth_get_today")({"brand_id": brand}))

        assert body["brand"]["recent_target_post_ids"] == ["d2", "d13"]
        assert body["brand"]["today"] == []

    @pytest.mark.asyncio
    async def test_foreign_brand_is_not_found(self, mongo_db, member_w1):
        await _new_brand("w1", "Mine")
        foreign = await _new_brand("w2", "Theirs")
        with _identity("w1", member_w1):
            text = _error_text(await _handler("growth_get_today")({"brand_id": foreign}))
        assert "not found" in text.lower()

    @pytest.mark.asyncio
    async def test_denied_without_growth_read(self, mongo_db, admin_w2):
        """``admin_w2`` holds no role in ``w1``, so ``growth.read`` there is denied."""
        await _new_brand("w1", "Bakery")
        with _identity("w1", admin_w2):
            denial = _payload(await _handler("growth_get_today")({}))
        assert denial["ok"] is False and denial["denied"] is True
        assert "Bakery" not in json.dumps(denial)

    @pytest.mark.asyncio
    async def test_service_refuses_without_growth_read(self, mongo_db, admin_w2):
        """The service checks ``growth.read`` itself, so the public door is covered
        even with no gate in front of it."""
        from datetime import UTC, datetime

        from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind
        from pocketpaw_ee.cloud._core.errors import Forbidden
        from pocketpaw_ee.cloud.growth.social import service as social_service

        ctx = RequestContext(
            user_id=admin_w2,
            workspace_id="w1",
            request_id="t",
            scope=ScopeKind.WORKSPACE,
            started_at=datetime.now(UTC),
        )
        with pytest.raises(Forbidden):
            await social_service.get_today_for_agent(ctx)


# ---------------------------------------------------------------------------
# growth_add_reply_cards — the public MCP tool's in-process twin
# ---------------------------------------------------------------------------


class TestAddReplyCards:
    CARD = {
        "post_url": "https://twitter.com/alice/status/42",
        "author": "@alice",
        "gist": "Any tips for onboarding emails?",
        "angle": "We wrote a short guide.",
    }

    @pytest.mark.asyncio
    async def test_adds_an_agent_card(self, mongo_db, member_w1):
        from pocketpaw_ee.cloud.models.reply_draft import ReplyDraft

        brand = await _new_brand("w1", "Bakery")
        with _identity("w1", member_w1):
            body = _payload(
                await _handler("growth_add_reply_cards")({"brand_id": brand, "cards": [self.CARD]})
            )
            today = _payload(await _handler("growth_get_today")({"brand_id": brand}))

        assert body == {"added": 1, "skipped_duplicate": 0, "rejected": []}
        (doc,) = await ReplyDraft.find({"workspace": "w1"}).to_list()
        assert (doc.origin, doc.status, doc.profile) == ("agent", "new", brand)
        assert doc.target_url == "https://x.com/alice/status/42"
        assert today["brand"]["today"] == [
            {
                "target_url": "https://x.com/alice/status/42",
                "author": "alice",
                "status": "new",
                "origin": "agent",
            }
        ]

    @pytest.mark.asyncio
    async def test_denied_without_growth_write(self, mongo_db, admin_w2):
        """``admin_w2`` holds no role in ``w1``, so ``growth.write`` there is denied."""
        from pocketpaw_ee.cloud.models.reply_draft import ReplyDraft

        brand = await _new_brand("w1", "Bakery")
        with _identity("w1", admin_w2):
            denial = _payload(
                await _handler("growth_add_reply_cards")({"brand_id": brand, "cards": [self.CARD]})
            )
        assert denial["ok"] is False and denial["denied"] is True
        assert await ReplyDraft.find({}).count() == 0

    @pytest.mark.asyncio
    async def test_foreign_brand_is_not_found(self, mongo_db, member_w1):
        foreign = await _new_brand("w2", "Theirs")
        with _identity("w1", member_w1):
            text = _error_text(
                await _handler("growth_add_reply_cards")(
                    {"brand_id": foreign, "cards": [self.CARD]}
                )
            )
        assert "not found" in text.lower()


# ---------------------------------------------------------------------------
# growth_update_watch_list — the public MCP tool's in-process twin
# ---------------------------------------------------------------------------


class TestUpdateWatchList:
    @pytest.mark.asyncio
    async def test_updates_the_watch_list(self, mongo_db, member_w1):
        brand = await _new_brand("w1", "Bakery")
        with _identity("w1", member_w1):
            body = _payload(
                await _handler("growth_update_watch_list")(
                    {
                        "brand_id": brand,
                        "add_handles": ["@Alice", "not a handle", 7],
                        "add_searches": ["onboarding emails"],
                    }
                )
            )
            today = _payload(await _handler("growth_get_today")({"brand_id": brand}))

        assert body == {
            "handles": ["alice"],
            "searches": ["onboarding emails"],
            "over_cap": [],
            "invalid": ["not a handle", 7],
        }
        assert today["brand"]["watch"]["handles"] == ["alice"]
        assert today["brand"]["watch"]["searches"] == ["onboarding emails"]

    @pytest.mark.asyncio
    async def test_denied_without_growth_write(self, mongo_db, admin_w2):
        """``admin_w2`` holds no role in ``w1``, so ``growth.write`` there is denied."""
        from beanie import PydanticObjectId
        from pocketpaw_ee.cloud.models.social_profile import SocialProfile

        brand = await _new_brand("w1", "Bakery")
        with _identity("w1", admin_w2):
            denial = _payload(
                await _handler("growth_update_watch_list")(
                    {"brand_id": brand, "add_handles": ["alice"]}
                )
            )
        assert denial["ok"] is False and denial["denied"] is True
        doc = await SocialProfile.get(PydanticObjectId(brand))
        assert doc.reply_watch_handles == []

    @pytest.mark.asyncio
    async def test_foreign_brand_is_not_found(self, mongo_db, member_w1):
        foreign = await _new_brand("w2", "Theirs")
        with _identity("w1", member_w1):
            text = _error_text(
                await _handler("growth_update_watch_list")(
                    {"brand_id": foreign, "add_handles": ["alice"]}
                )
            )
        assert "not found" in text.lower()
