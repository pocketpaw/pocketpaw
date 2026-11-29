# tests/cloud/growth/test_prospect_research.py — researching one prospect, or a batch.
#
# ``POST /growth/prospects/{id}/research`` runs the researcher on a single known
# company and folds what comes back into the row. The write rules are the point:
# fill gaps and never overwrite what a person typed, take emails only through
# ``recordable_emails``, accept a LinkedIn URL only on linkedin.com, suggest a
# tier only to an unqualified row, move to ``qualified`` only once there is a
# tier, and never move status backwards. The target is the prospect's hunt,
# else the brand's approved Blueprint audience, recorded as
# ``research.target_source``. One run per prospect at a time: a second is a 409
# while the claim is fresh, a stale claim is reclaimed, a failure releases it.
# ``POST /growth/prospects/research-batch`` (and bulk ingest's ``research_after``)
# queues many through that same path in the background: brand scoping, the cap,
# skip reasons, at most 3 at once, failures counted, progress events.
#
# The agent is a fake installed on the ``ProspectResearchFn`` seam; one test
# drives ``agent_prospect_research`` through a fake agent pool. No real run.

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
import pytest_asyncio
from beanie import PydanticObjectId
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud.growth.discovery import DiscoveredCompany
from pocketpaw_ee.cloud.growth.domain import EmailEvidence
from pocketpaw_ee.cloud.growth.dto import ProspectResearch
from pocketpaw_ee.cloud.growth.researcher import (
    GROWTH_RESEARCHER_SLUG,
    ProspectResearchOutcome,
    ResearchUnavailable,
    agent_prospect_research,
    build_prospect_research_prompt,
    parse_prospect_research_response,
    set_production_prospect_research_fn,
)
from pocketpaw_ee.cloud.models.agent import Agent
from pocketpaw_ee.cloud.models.prospect import Prospect as ProspectDoc
from pocketpaw_ee.cloud.models.workspace import Workspace

from tests.cloud.growth.test_discovery import _create_icp
from tests.cloud.growth.test_router import _build_app

PROSPECTS = "/api/v1/growth/prospects"


@pytest_asyncio.fixture
async def w1(mongo_db: Any) -> AsyncClient:
    transport = ASGITransport(app=_build_app(workspace_id="w1"))
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


@pytest_asyncio.fixture
async def w2(mongo_db: Any) -> AsyncClient:
    transport = ASGITransport(app=_build_app(workspace_id="w2"))
    async with AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


class FakeProspectResearch:
    def __init__(self, company: DiscoveredCompany | None = None, *, exc: Exception | None = None):
        self.company = company
        self.exc = exc
        self.calls: list[tuple[Any, Any]] = []

    async def __call__(self, prospect, icp):
        self.calls.append((prospect, icp))
        if self.exc is not None:
            raise self.exc
        return ProspectResearchOutcome(company=self.company, notes="")


@pytest.fixture
def seam():
    def _install(fn: Any) -> Any:
        set_production_prospect_research_fn(fn)
        return fn

    try:
        yield _install
    finally:
        set_production_prospect_research_fn(None)


def _found(domain: str = "acme.com", **overrides: Any) -> DiscoveredCompany:
    base: dict[str, Any] = {
        "name": "Dana Reyes",
        "company": "Acme Dental",
        "research_brief": "",
        "source_urls": (f"https://{domain}/about",),
        "profile": {
            "summary": "Three-chair practice in Austin.",
            "suggested_tier": "a",
            "tier_reason": "Books by phone only.",
            "fit": "Exactly the chair count we want.",
            "hook": "Their booking page is a phone number.",
            "sources": [f"https://{domain}/team"],
        },
    }
    base.update(overrides)
    return DiscoveredCompany(domain=domain, **base)


async def _create(client: AsyncClient, **fields: Any) -> dict[str, Any]:
    payload = {"domain": "acme.com", "source": "manual", **fields}
    resp = await client.post(PROSPECTS, json=payload)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


async def _research(client: AsyncClient, prospect_id: str):
    return await client.post(f"{PROSPECTS}/{prospect_id}/research")


async def _set(prospect_id: str, **fields: Any) -> None:
    doc = await ProspectDoc.get(PydanticObjectId(prospect_id))
    for key, value in fields.items():
        setattr(doc, key, value)
    await doc.save()


# ---------------------------------------------------------------------------
# Parser and prompt
# ---------------------------------------------------------------------------


class TestParser:
    def test_picks_the_entry_for_the_requested_domain(self):
        text = json.dumps(
            {
                "companies": [
                    {"domain": "other.com", "company": "Other"},
                    {
                        "domain": "www.Acme.com",
                        "company": "Acme",
                        "linkedin_url": " https://www.linkedin.com/company/acme ",
                        "profile": {"summary": "S"},
                    },
                ],
                "notes": "n",
            }
        )
        out = parse_prospect_research_response("Here you go:\n" + text, "acme.com")
        assert out.company is not None
        assert out.company.company == "Acme"
        assert out.company.linkedin_url == "https://www.linkedin.com/company/acme"
        assert out.company.profile == {"summary": "S"}
        assert out.notes == "n"

        other_only = json.dumps({"companies": [{"domain": "other.com"}], "notes": ""})
        assert parse_prospect_research_response(other_only, "acme.com").company is None

    @pytest.mark.parametrize("text", ["", "not json", "{broken", '{"companies": "x"}', "[]"])
    def test_never_raises_on_junk(self, text):
        assert parse_prospect_research_response(text, "acme.com").company is None


class TestResearchDto:
    def test_coerces_and_caps(self):
        r = ProspectResearch.model_validate(
            {
                "summary": "x" * 900,
                "suggested_tier": "z",
                "caveats": [f"c{i}" for i in range(40)],
                "channels": [{"kind": "fax", "value": "123"}, {"kind": "phone", "value": ""}],
                "locations": [{"name": "", "address": ""}, {"name": "HQ"}],
                "sources": ["javascript:alert(1)", "https://acme.com"],
            }
        )
        assert len(r.summary) == 600
        assert r.suggested_tier == ""
        assert len(r.caveats) == 15
        assert [(c.kind, c.value) for c in r.channels] == [("other", "123")]
        assert [loc.name for loc in r.locations] == ["HQ"]
        assert r.sources == ["https://acme.com"]


class TestPrompt:
    def test_carries_the_prospect_and_the_rules_without_a_json_template(self):
        from pocketpaw_ee.cloud.growth.domain import Icp, Prospect

        prospect = Prospect(
            id="p1",
            workspace_id="w1",
            name="Dana",
            company="Acme Dental",
            domain="acme.com",
            source="manual",
        )
        icp = Icp(id="i1", workspace_id="w1", name="n", criteria="Small dental", geography="Texas")
        text = build_prospect_research_prompt(prospect, icp)
        for needle in ("acme.com", "Acme Dental", "Dana", "Small dental", "Texas", "profile"):
            assert needle in text
        assert "never construct an address" in text
        assert "{" not in text and "}" not in text

    def test_locations_are_asked_for_only_for_a_place_people_visit(self):
        from pocketpaw_ee.cloud.growth.domain import Prospect

        prospect = Prospect(
            id="p1", workspace_id="w1", name="", company="", domain="acme.com", source="manual"
        )
        text = build_prospect_research_prompt(prospect)
        line = next(x for x in text.splitlines() if x.strip().startswith("locations"))
        assert "only" in line and "visit" in line
        assert "leave it out" in text.split("locations", 1)[1].split("people", 1)[0]


# ---------------------------------------------------------------------------
# The route: errors
# ---------------------------------------------------------------------------


class TestErrors:
    @pytest.mark.asyncio
    async def test_503_when_no_backend_is_wired(self, w1):
        p = await _create(w1)
        resp = await _research(w1, p["id"])
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "prospect.research_unavailable"

    @pytest.mark.asyncio
    async def test_404_for_missing_and_foreign_prospects(self, w1, w2, seam):
        fake = seam(FakeProspectResearch(_found()))
        p = await _create(w1)
        assert (await _research(w1, "not-an-id")).status_code == 404
        assert (await _research(w2, p["id"])).status_code == 404
        assert fake.calls == []

    @pytest.mark.parametrize(
        "fake",
        [
            FakeProspectResearch(exc=ResearchUnavailable("the research run failed")),
            FakeProspectResearch(exc=RuntimeError("boom")),
            FakeProspectResearch(None),
        ],
        ids=["run_failed", "unexpected_error", "nothing_usable"],
    )
    @pytest.mark.asyncio
    async def test_502_and_no_write(self, w1, seam, fake):
        seam(fake)
        p = await _create(w1)
        resp = await _research(w1, p["id"])
        assert resp.status_code == 502
        assert resp.json()["error"]["code"] == "prospect.research_failed"
        after = (await w1.get(f"{PROSPECTS}/{p['id']}")).json()
        assert after["research"] is None and after["researched_at"] is None
        assert after["status"] == "new"


# ---------------------------------------------------------------------------
# The route: write rules
# ---------------------------------------------------------------------------


class TestWriteRules:
    @pytest.mark.asyncio
    async def test_fills_a_fresh_row(self, w1, seam):
        fake = seam(FakeProspectResearch(_found()))
        p = await _create(w1)
        resp = await _research(w1, p["id"])
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["name"] == "Dana Reyes"
        assert body["company"] == "Acme Dental"
        assert body["tier"] == "a"
        assert body["status"] == "qualified"
        assert body["research"]["summary"] == "Three-chair practice in Austin."
        assert body["research"]["suggested_tier"] == "a"
        assert body["researched_at"]
        assert body["research_brief"] == (
            "Three-chair practice in Austin.\n\n"
            "Fit: Exactly the chair count we want.\n\n"
            "Hook: Their booking page is a phone number."
        )
        assert body["source_urls"] == ["https://acme.com/about", "https://acme.com/team"]
        assert fake.calls[0][0].domain == "acme.com"
        assert fake.calls[0][1] is None

        stored = (await w1.get(f"{PROSPECTS}/{p['id']}")).json()
        assert stored["research"] == body["research"]

    @pytest.mark.asyncio
    async def test_never_overwrites_name_company_or_linkedin(self, w1, seam):
        seam(FakeProspectResearch(_found(linkedin_url="https://www.linkedin.com/company/other")))
        p = await _create(
            w1,
            name="Typed Name",
            company="Typed Co",
            linkedin_url="https://www.linkedin.com/company/typed",
        )
        body = (await _research(w1, p["id"])).json()
        assert body["name"] == "Typed Name"
        assert body["company"] == "Typed Co"
        assert body["linkedin_url"] == "https://www.linkedin.com/company/typed"

    @pytest.mark.parametrize(
        ("url", "accepted"),
        [
            ("https://in.linkedin.com/company/acme", True),
            ("http://www.linkedin.com/company/acme", False),
            ("https://linkedin.com.evil.io/company/acme", False),
            ("https://linkedin.com@evil.io/", False),
            ("https://notlinkedin.com/company/acme", False),
            ("javascript:alert(1)", False),
            ("linkedin.com/company/acme", False),
        ],
    )
    @pytest.mark.asyncio
    async def test_blank_linkedin_is_filled_only_from_https_linkedin_com(
        self, w1, seam, url, accepted
    ):
        seam(FakeProspectResearch(_found(linkedin_url=url)))
        p = await _create(w1)
        body = (await _research(w1, p["id"])).json()
        if accepted:
            assert body["linkedin_url"] == url
        else:
            assert body["linkedin_url"] in (None, "")

    @pytest.mark.asyncio
    async def test_emails_only_through_recordable_evidence_and_merged(self, w1, seam):
        seam(
            FakeProspectResearch(
                _found(
                    emails=(
                        EmailEvidence("Hello@Acme.com", "observed", "https://acme.com/contact"),
                        EmailEvidence("new@acme.com", "observed", "https://acme.com/team"),
                        EmailEvidence("guess@acme.com", "guessed", "https://acme.com"),
                        EmailEvidence("nosource@acme.com", "observed", ""),
                    ),
                    profile={
                        "channels": [{"kind": "email", "value": "agent@acme.com"}],
                        "summary": "S",
                    },
                )
            )
        )
        p = await _create(w1, emails=["hello@acme.com"])
        body = (await _research(w1, p["id"])).json()
        assert body["emails"] == ["hello@acme.com", "new@acme.com"]
        assert body["research"]["channels"] == [
            {"kind": "email", "value": "agent@acme.com", "notes": ""}
        ]

    @pytest.mark.asyncio
    async def test_brief_falls_back_then_keeps_the_old_one(self, w1, seam):
        fake = seam(FakeProspectResearch(_found(profile={}, research_brief="From the entry.")))
        p = await _create(w1, research_brief="Old brief.")
        assert (await _research(w1, p["id"])).json()["research_brief"] == "From the entry."

        fake.company = _found(profile=None, research_brief="")
        assert (await _research(w1, p["id"])).json()["research_brief"] == "From the entry."

    @pytest.mark.asyncio
    async def test_sources_are_a_deduped_ordered_union(self, w1, seam):
        seam(
            FakeProspectResearch(
                _found(
                    source_urls=("https://acme.com/about", "https://acme.com/new", "ftp://x"),
                    profile={"sources": ["https://acme.com/new", "https://acme.com/team"]},
                )
            )
        )
        p = await _create(w1, source_urls=["https://acme.com/about", "https://x.com/list"])
        body = (await _research(w1, p["id"])).json()
        assert body["source_urls"] == [
            "https://acme.com/about",
            "https://x.com/list",
            "https://acme.com/new",
            "https://acme.com/team",
        ]

    @pytest.mark.parametrize(
        ("fields", "suggested", "tier"),
        [({"tier": "c"}, "a", "c"), ({}, "q", "unqualified")],
        ids=["human_set_tier_kept", "invalid_suggestion_ignored"],
    )
    @pytest.mark.asyncio
    async def test_tier_is_only_suggested_to_an_unqualified_row(
        self, w1, seam, fields, suggested, tier
    ):
        seam(FakeProspectResearch(_found(profile={"suggested_tier": suggested, "summary": "S"})))
        p = await _create(w1, **fields)
        assert (await _research(w1, p["id"])).json()["tier"] == tier

    @pytest.mark.parametrize("status", ["drafted", "replied", "dead"])
    @pytest.mark.asyncio
    async def test_status_never_regresses(self, w1, seam, status):
        seam(FakeProspectResearch(_found()))
        p = await _create(w1)
        await _set(p["id"], status=status)
        assert (await _research(w1, p["id"])).json()["status"] == status

    @pytest.mark.asyncio
    async def test_icp_is_passed_as_context_and_a_deleted_one_is_none(self, w1, seam):
        fake = seam(FakeProspectResearch(_found()))
        icp = await _create_icp(w1)
        p = await _create(w1)
        await _set(p["id"], icp_id=icp["id"])
        assert (await _research(w1, p["id"])).status_code == 200
        assert fake.calls[-1][1].criteria == icp["criteria"]

        assert (await w1.delete(f"/api/v1/growth/icps/{icp['id']}")).status_code in (200, 204)
        assert (await _research(w1, p["id"])).status_code == 200
        assert fake.calls[-1][1] is None

    @pytest.mark.asyncio
    async def test_an_edit_made_during_the_run_survives(self, w1, seam):
        p = await _create(w1)

        class EditsMidRun(FakeProspectResearch):
            async def __call__(self, prospect, icp):
                await _set(p["id"], whatsapp_number="+15550001111")
                return await super().__call__(prospect, icp)

        seam(EditsMidRun(_found()))
        body = (await _research(w1, p["id"])).json()
        assert body["whatsapp_number"] == "+15550001111"
        assert body["research"] is not None


# ---------------------------------------------------------------------------
# Status follows the tier; the target the run judged against
# ---------------------------------------------------------------------------


class TestStatusAndTarget:
    @pytest.mark.asyncio
    async def test_no_tier_leaves_the_row_new_but_researched(self, w1, seam):
        seam(FakeProspectResearch(_found(profile={"summary": "S", "suggested_tier": ""})))
        p = await _create(w1)
        body = (await _research(w1, p["id"])).json()
        assert (body["tier"], body["status"]) == ("unqualified", "new")
        assert body["researched_at"] and body["research"]["summary"] == "S"

    @pytest.mark.asyncio
    async def test_a_human_set_tier_still_qualifies(self, w1, seam):
        seam(FakeProspectResearch(_found(profile={"summary": "S"})))
        p = await _create(w1, tier="b")
        body = (await _research(w1, p["id"])).json()
        assert (body["tier"], body["status"]) == ("b", "qualified")

    @pytest.mark.asyncio
    async def test_target_source_is_the_icp(self, w1, seam):
        seam(FakeProspectResearch(_found()))
        icp = await _create_icp(w1)
        p = await _create(w1)
        await _set(p["id"], icp_id=icp["id"])
        assert (await _research(w1, p["id"])).json()["research"]["target_source"] == "icp"

    @pytest.mark.asyncio
    async def test_no_hunt_falls_back_to_the_brands_approved_blueprint(self, w1, seam):
        fake = seam(FakeProspectResearch(_found()))
        brand = await _brand_with_blueprint("approved")
        p = await _create(w1, profile_id=brand)
        body = (await _research(w1, p["id"])).json()
        assert body["research"]["target_source"] == "blueprint"
        target = fake.calls[-1][1]
        assert "design studios" in target.criteria
        assert "agencies over 50 people" in target.exclusions
        text = build_prospect_research_prompt(fake.calls[-1][0], target)
        assert "design studios" in text and "agencies over 50 people" in text

    @pytest.mark.asyncio
    async def test_no_hunt_and_no_approved_blueprint_has_no_target(self, w1, seam):
        fake = seam(FakeProspectResearch(_found()))
        brand = await _brand_with_blueprint("draft")
        p = await _create(w1, profile_id=brand)
        body = (await _research(w1, p["id"])).json()
        assert body["research"]["target_source"] is None
        assert fake.calls[-1][1] is None


@pytest.mark.asyncio
async def test_a_brandless_legacy_prospect_has_no_target(w1, seam):
    fake = seam(FakeProspectResearch(_found()))
    await _brand_with_blueprint("approved")
    raw = {"workspace": "w1", "domain": "acme.com", "source": "manual"}
    raw |= {"tier": "unqualified", "status": "new"}
    pid = str((await ProspectDoc.get_pymongo_collection().insert_one(raw)).inserted_id)
    body = (await _research(w1, pid)).json()
    assert body["research"]["target_source"] is None
    assert fake.calls[-1][1] is None


async def _brand_with_blueprint(status: str) -> str:
    from pocketpaw_ee.cloud.models.growth_blueprint import GrowthBlueprint as BlueprintDoc
    from pocketpaw_ee.cloud.models.social_profile import SocialProfile

    brand = SocialProfile(workspace="w1", company_name="Brand A")
    await brand.insert()
    await BlueprintDoc(
        workspace="w1",
        profile_id=str(brand.id),
        version=1,
        status=status,
        audience={"target": "design studios", "not_for": ["agencies over 50 people"]},
    ).insert()
    return str(brand.id)


# ---------------------------------------------------------------------------
# The production fn, through a fake agent pool
# ---------------------------------------------------------------------------


class _FakePool:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.calls: list[dict] = []

    async def run(self, **kwargs):
        self.calls.append(kwargs)
        yield SimpleNamespace(type="tool_result", content='{"companies": [{"domain": "x.io"}]}')
        yield SimpleNamespace(type="message", content=self.answer)


@pytest.mark.asyncio
async def test_agent_prospect_research_seeds_and_runs(mongo_db):
    from pocketpaw_ee.cloud.growth.domain import Prospect

    ws = Workspace(name="acme", slug="acme", owner="owner-1")
    await ws.insert()
    workspace_id = str(ws.id)
    answer = json.dumps(
        {"companies": [{"domain": "acme.com", "profile": {"summary": "S"}}], "notes": ""}
    )
    pool = _FakePool(answer)
    prospect = Prospect(
        id="p1", workspace_id=workspace_id, name="", company="", domain="acme.com", source="x"
    )
    with patch("pocketpaw.agents.pool.get_agent_pool", return_value=pool):
        out = await agent_prospect_research(prospect, None)

    seeded = await Agent.find_one(
        Agent.workspace == workspace_id, Agent.slug == GROWTH_RESEARCHER_SLUG
    )
    assert seeded is not None
    assert out.company is not None and out.company.profile == {"summary": "S"}
    call = pool.calls[0]
    assert call["agent_id"] == str(seeded.id)
    assert call["session_key"].startswith(f"growth-prospect-research:{workspace_id}:p1:")
    assert "acme.com" in call["message"]


# ---------------------------------------------------------------------------
# The research claim: one run per prospect at a time, chat and UI alike
# ---------------------------------------------------------------------------


async def _claim_at(prospect_id: str, when: datetime | None) -> None:
    await ProspectDoc.get_pymongo_collection().update_one(
        {"_id": PydanticObjectId(prospect_id)}, {"$set": {"research_started_at": when}}
    )


async def _claim_of(prospect_id: str) -> Any:
    raw = await ProspectDoc.get_pymongo_collection().find_one(
        {"_id": PydanticObjectId(prospect_id)}
    )
    return raw.get("research_started_at")


class TestResearchClaim:
    @pytest.mark.asyncio
    async def test_a_second_run_while_one_is_running_is_a_409(self, w1, seam):
        p = await _create(w1)
        seen: dict[str, Any] = {}

        class SecondRunMidway(FakeProspectResearch):
            async def __call__(self, prospect, icp):
                second = await _research(w1, p["id"])
                seen["status"] = second.status_code
                seen["code"] = second.text
                seen["running"] = (await w1.get(f"{PROSPECTS}/{p['id']}")).json()[
                    "research_running"
                ]
                return await super().__call__(prospect, icp)

        fake = seam(SecondRunMidway(_found()))
        resp = await _research(w1, p["id"])
        assert resp.status_code == 200, resp.text
        assert seen["status"] == 409
        assert "prospect.research_in_progress" in str(seen["code"])
        assert seen["running"] is True
        assert len(fake.calls) == 1
        assert resp.json()["research_running"] is False
        assert await _claim_of(p["id"]) is None

    @pytest.mark.asyncio
    async def test_a_fresh_claim_shows_as_running_in_the_list(self, w1, seam):
        p = await _create(w1)
        await _claim_at(p["id"], datetime.now(UTC).replace(tzinfo=None))
        items = (await w1.get(PROSPECTS)).json()["items"]
        assert [i["research_running"] for i in items] == [True]
        seam(FakeProspectResearch(_found()))
        assert (await _research(w1, p["id"])).status_code == 409

    @pytest.mark.asyncio
    async def test_a_stale_claim_is_reclaimed(self, w1, seam):
        p = await _create(w1)
        await _claim_at(p["id"], datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=30))
        assert (await w1.get(f"{PROSPECTS}/{p['id']}")).json()["research_running"] is False
        seam(FakeProspectResearch(_found()))
        assert (await _research(w1, p["id"])).status_code == 200
        assert await _claim_of(p["id"]) is None

    @pytest.mark.asyncio
    async def test_the_claim_is_cleared_after_a_failed_run(self, w1, seam):
        p = await _create(w1)
        seam(FakeProspectResearch(exc=ResearchUnavailable("boom")))
        assert (await _research(w1, p["id"])).status_code == 502
        assert await _claim_of(p["id"]) is None
        seam(FakeProspectResearch(_found()))
        assert (await _research(w1, p["id"])).status_code == 200

    @pytest.mark.asyncio
    async def test_a_save_during_the_run_does_not_drop_the_claim(self, w1, seam):
        p = await _create(w1)
        seen: dict[str, Any] = {}

        class EditsMidRun(FakeProspectResearch):
            async def __call__(self, prospect, icp):
                await _set(p["id"], whatsapp_number="+15550001111")
                seen["claim"] = await _claim_of(p["id"])
                return await super().__call__(prospect, icp)

        seam(EditsMidRun(_found()))
        assert (await _research(w1, p["id"])).status_code == 200
        assert seen["claim"] is not None

    @pytest.mark.asyncio
    async def test_start_and_finish_are_announced_to_the_workspace(self, w1, seam, recording_bus):
        p = await _create(w1)
        seam(FakeProspectResearch(_found()))
        assert (await _research(w1, p["id"])).status_code == 200
        events = [e for e in recording_bus.events if e.type == "growth.prospect.updated"]
        assert [(e.data["reason"], e.data["research_running"]) for e in events] == [
            ("research_started", True),
            ("researched", False),
        ]
        assert all(e.data["workspace_id"] == "w1" for e in events)
        assert all(e.data["prospect_id"] == p["id"] for e in events)


class TestRunTimeout:
    @pytest.mark.asyncio
    async def test_a_run_past_the_timeout_fails_and_releases(self, w1, seam, monkeypatch):
        import asyncio

        from pocketpaw_ee.cloud.growth import service as growth_service

        monkeypatch.setattr(growth_service, "RUN_TIMEOUT", timedelta(milliseconds=50))
        p = await _create(w1)

        class Slow(FakeProspectResearch):
            async def __call__(self, prospect, icp):
                await asyncio.sleep(5)
                return await super().__call__(prospect, icp)

        seam(Slow(_found()))
        resp = await _research(w1, p["id"])
        assert resp.status_code == 502, resp.text
        assert "prospect.research_failed" in resp.text
        assert await _claim_of(p["id"]) is None

    def test_the_timeout_is_below_the_claim_ttl(self):
        from pocketpaw_ee.cloud.growth import service as growth_service

        assert growth_service.RUN_TIMEOUT < growth_service.RUN_CLAIM_TTL


# ---------------------------------------------------------------------------
# Batch research: POST /growth/prospects/research-batch, and bulk ingest with
# ``research_after``. The route answers at once; the batch runs in-process, so
# each test awaits ``_drain`` before reading the rows.
# ---------------------------------------------------------------------------

BATCH = f"{PROSPECTS}/research-batch"


async def _drain() -> None:
    import asyncio

    from pocketpaw_ee.cloud.growth import service as growth_service

    while growth_service._research_batch_tasks:
        await asyncio.gather(*list(growth_service._research_batch_tasks))


class CountingResearch(FakeProspectResearch):
    """Tracks how many runs are in flight at once; fails the domains in ``fail``."""

    def __init__(self, fail: tuple[str, ...] = (), delay: float = 0.02) -> None:
        super().__init__(None)
        self.fail = fail
        self.delay = delay
        self.running = 0
        self.peak = 0

    async def __call__(self, prospect, icp):
        import asyncio

        self.calls.append((prospect, icp))
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await asyncio.sleep(self.delay)
            if prospect.domain in self.fail:
                raise RuntimeError("boom")
            return ProspectResearchOutcome(company=_found(prospect.domain), notes="")
        finally:
            self.running -= 1


async def _brand(name: str) -> str:
    from pocketpaw_ee.cloud.models.social_profile import SocialProfile

    brand = SocialProfile(workspace="w1", company_name=name)
    await brand.insert()
    return str(brand.id)


class TestResearchBatch:
    @pytest.mark.asyncio
    async def test_unresearched_picks_only_unresearched_rows_of_the_bound_brand(self, w1, seam):
        a, b = await _brand("A"), await _brand("B")
        fresh = await _create(w1, domain="fresh.com", profile_id=a)
        done = await _create(w1, domain="done.com", profile_id=a)
        await _set(done["id"], researched_at=datetime.now(UTC))
        other = await _create(w1, domain="other.com", profile_id=b)
        fake = seam(CountingResearch())

        resp = await w1.post(BATCH, params={"profile_id": a}, json={"unresearched": True})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["batch_id"]
        assert body["queued"] == [fresh["id"]]
        await _drain()
        assert [p.domain for p, _ in fake.calls] == ["fresh.com"]
        assert (await ProspectDoc.get(PydanticObjectId(other["id"]))).researched_at is None

    @pytest.mark.asyncio
    async def test_ids_report_every_skip_reason(self, w1, w2, seam):
        a, b = await _brand("A"), await _brand("B")
        ok = await _create(w1, domain="ok.com", profile_id=a)
        done = await _create(w1, domain="done.com", profile_id=a)
        await _set(done["id"], researched_at=datetime.now(UTC))
        running = await _create(w1, domain="running.com", profile_id=a)
        await _claim_at(running["id"], datetime.now(UTC).replace(tzinfo=None))
        other_brand = await _create(w1, domain="b.com", profile_id=b)
        foreign = await _create(w2, domain="w2.com")
        seam(CountingResearch())

        ids = [ok["id"], done["id"], running["id"], other_brand["id"], foreign["id"], "nope"]
        resp = await w1.post(BATCH, params={"profile_id": a}, json={"prospect_ids": ids})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["queued"] == [ok["id"]]
        assert {s["id"]: s["reason"] for s in body["skipped"]} == {
            done["id"]: "already_researched",
            running["id"]: "already_running",
            other_brand["id"]: "other_brand",
            foreign["id"]: "not_found",
            "nope": "not_found",
        }
        await _drain()

    @pytest.mark.asyncio
    async def test_the_cap_holds(self, w1, seam):
        from pocketpaw_ee.cloud.growth.dto import RESEARCH_BATCH_MAX

        for i in range(RESEARCH_BATCH_MAX + 2):
            await _create(w1, domain=f"c{i}.com")
        seam(CountingResearch())
        assert (await w1.post(BATCH, json={"unresearched": True, "limit": 500})).status_code == 422
        resp = await w1.post(BATCH, json={"unresearched": True})
        assert len(resp.json()["queued"]) == RESEARCH_BATCH_MAX
        await _drain()

    @pytest.mark.asyncio
    async def test_ids_past_the_limit_are_skipped_over_limit(self, w1, seam):
        rows = [await _create(w1, domain=f"l{i}.com") for i in range(3)]
        seam(CountingResearch())
        resp = await w1.post(BATCH, json={"prospect_ids": [r["id"] for r in rows], "limit": 2})
        body = resp.json()
        assert body["queued"] == [rows[0]["id"], rows[1]["id"]]
        assert body["skipped"] == [{"id": rows[2]["id"], "reason": "over_limit"}]
        await _drain()

    @pytest.mark.asyncio
    async def test_concurrency_stays_at_three_and_a_failure_does_not_stop_the_rest(
        self, w1, seam, recording_bus
    ):
        for i in range(8):
            await _create(w1, domain=f"r{i}.com")
        fake = seam(CountingResearch(fail=("r2.com",)))
        resp = await w1.post(BATCH, json={"unresearched": True})
        batch_id = resp.json()["batch_id"]
        await _drain()

        assert len(fake.calls) == 8
        assert fake.peak == 3
        rows = await ProspectDoc.find({"workspace": "w1"}).to_list()
        assert sum(1 for d in rows if d.researched_at is not None) == 7

        progress = [
            e.data for e in recording_bus.events if e.type == "growth.research_batch.updated"
        ]
        assert progress[0] == {
            "workspace_id": "w1",
            "profile_id": None,
            "batch_id": batch_id,
            "done": 0,
            "total": 8,
            "failed": 0,
            "skipped": 0,
            "stopped": None,
        }
        assert [p["done"] for p in progress] == list(range(9))
        assert progress[-1]["failed"] == 1
        per_item = [e for e in recording_bus.events if e.type == "growth.prospect.updated"]
        assert sum(1 for e in per_item if e.data["reason"] == "research_failed") == 1
        assert sum(1 for e in per_item if e.data["reason"] == "researched") == 7

    @pytest.mark.asyncio
    async def test_needs_ids_or_unresearched(self, w1, seam):
        seam(CountingResearch())
        assert (await w1.post(BATCH, json={})).status_code == 422

    @pytest.mark.asyncio
    async def test_503_without_a_research_backend(self, w1):
        await _create(w1)
        assert (await w1.post(BATCH, json={"unresearched": True})).status_code == 503

    @pytest.mark.asyncio
    async def test_a_foreign_brand_is_a_404(self, w1, seam):
        seam(CountingResearch())
        resp = await w1.post(
            BATCH, params={"profile_id": str(PydanticObjectId())}, json={"unresearched": True}
        )
        assert resp.status_code == 404


class TestBulkIngestResearchAfter:
    @pytest.mark.asyncio
    async def test_research_after_queues_only_the_new_rows(self, w1, seam):
        existing = await _create(w1, domain="old.com")
        fake = seam(CountingResearch())
        resp = await w1.post(
            f"{PROSPECTS}/bulk",
            json={
                "research_after": True,
                "rows": [
                    {"domain": "old.com", "source": "manual"},
                    {"domain": "new1.com", "source": "manual"},
                    {"domain": "new2.com", "source": "manual"},
                ],
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["created"] == 2
        assert body["batch_id"]
        await _drain()
        assert sorted(p.domain for p, _ in fake.calls) == ["new1.com", "new2.com"]
        assert (await ProspectDoc.get(PydanticObjectId(existing["id"]))).researched_at is None

    @pytest.mark.asyncio
    async def test_without_research_after_nothing_is_queued(self, w1, seam):
        fake = seam(CountingResearch())
        resp = await w1.post(
            f"{PROSPECTS}/bulk", json={"rows": [{"domain": "x.com", "source": "manual"}]}
        )
        assert resp.json()["batch_id"] is None
        await _drain()
        assert fake.calls == []


class TestResearchBatchReview:
    @pytest.mark.asyncio
    async def test_overlapping_batches_research_each_row_once(self, w1, seam):
        import asyncio

        from pocketpaw_ee.cloud.growth import service as growth_service

        rows = [await _create(w1, domain=f"o{i}.com") for i in range(4)]
        ids = [r["id"] for r in rows]
        fake = seam(CountingResearch())
        from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind

        ctx = RequestContext(
            user_id="u1",
            workspace_id="w1",
            request_id="t",
            scope=ScopeKind.WORKSPACE,
            started_at=datetime.now(UTC),
        )
        await asyncio.gather(
            growth_service._run_research_batch(ctx, "w1", None, "b1", ids),
            growth_service._run_research_batch(ctx, "w1", None, "b2", ids),
        )
        assert sorted(p.domain for p, _ in fake.calls) == [f"o{i}.com" for i in range(4)]

    @pytest.mark.asyncio
    async def test_a_row_researched_before_its_turn_is_skipped(self, w1, seam, recording_bus):
        rows = [await _create(w1, domain=f"s{i}.com") for i in range(4)]
        fake = seam(CountingResearch(delay=0.3))
        resp = await w1.post(BATCH, json={"prospect_ids": [r["id"] for r in rows]})
        assert len(resp.json()["queued"]) == 4
        # The 4th waits for a slot; mark it researched meanwhile.
        await _set(rows[3]["id"], researched_at=datetime.now(UTC))
        await _drain()
        assert sorted(p.domain for p, _ in fake.calls) == ["s0.com", "s1.com", "s2.com"]
        last = [e.data for e in recording_bus.events if e.type == "growth.research_batch.updated"][
            -1
        ]
        assert (last["done"], last["skipped"], last["failed"]) == (4, 1, 0)

    @pytest.mark.asyncio
    async def test_a_second_batch_while_one_runs_is_a_409(self, w1, seam):
        for i in range(2):
            await _create(w1, domain=f"q{i}.com")
        seam(CountingResearch())
        first = await w1.post(BATCH, json={"unresearched": True})
        second = await w1.post(BATCH, json={"unresearched": True})
        assert second.status_code == 409
        err = second.json()["error"]
        assert err["code"] == "prospect.research_batch_running"
        assert err["details"]["batch_id"] == first.json()["batch_id"]
        await _drain()
        # Cleared when done: a new batch may start.
        await _create(w1, domain="q9.com")
        assert (await w1.post(BATCH, json={"unresearched": True})).status_code == 200
        await _drain()

    @pytest.mark.asyncio
    async def test_the_billing_limit_mid_batch_stops_the_rest(
        self, w1, seam, recording_bus, monkeypatch
    ):
        from pocketpaw_ee.cloud._core.errors import InsufficientCredits
        from pocketpaw_ee.cloud.credits import guards

        for i in range(6):
            await _create(w1, domain=f"m{i}.com")
        fake = seam(CountingResearch())
        checks = {"n": 0}

        async def limit(workspace_id, *a, **k):
            checks["n"] += 1
            return InsufficientCredits(1, 0) if checks["n"] > 3 else None

        monkeypatch.setattr(guards, "over_billing_limit", limit)
        resp = await w1.post(BATCH, json={"unresearched": True})
        assert len(resp.json()["queued"]) == 6
        await _drain()
        assert len(fake.calls) == 2  # the route's check plus two items
        last = [e.data for e in recording_bus.events if e.type == "growth.research_batch.updated"][
            -1
        ]
        assert (last["done"], last["total"], last["failed"]) == (6, 6, 4)
        assert last["stopped"] == "over_limit"

    @pytest.mark.asyncio
    async def test_research_after_reports_batch_capped(self, w1, seam):
        from pocketpaw_ee.cloud.growth.dto import RESEARCH_BATCH_MAX

        fake = seam(CountingResearch())
        rows = [{"domain": f"n{i}.com", "source": "manual"} for i in range(RESEARCH_BATCH_MAX + 3)]
        resp = await w1.post(f"{PROSPECTS}/bulk", json={"research_after": True, "rows": rows})
        body = resp.json()
        assert body["batch_id"] and body["batch_capped"] is True
        await _drain()
        assert len(fake.calls) == RESEARCH_BATCH_MAX
        small = await w1.post(
            f"{PROSPECTS}/bulk",
            json={"research_after": True, "rows": [{"domain": "z.com", "source": "manual"}]},
        )
        assert small.json()["batch_capped"] is False
        await _drain()
