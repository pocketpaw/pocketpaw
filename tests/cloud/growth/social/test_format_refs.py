# tests/cloud/growth/social/test_format_refs.py — Growth format references with a fake UGC
# Formats source and a fake pinned agent (no network, no model): the env switch, the scout
# parser dropping invented filter values, the 12-call cap, the variety rule, the beat trim, the
# keep-old-refs paths (too few results, source error), the fail-open reader, the skip for a brand
# with nothing to describe it, the why_close / borrow pass, and the Beanie registration.

from __future__ import annotations

import json
from typing import Any

import pytest
import pytest_asyncio
from pocketpaw_ee.cloud.growth.social import format_refs as fr
from pocketpaw_ee.cloud.growth.social.format_refs import (
    FormatReference,
    SearchQuery,
    parse_plan,
    pick_varied,
)
from pocketpaw_ee.cloud.models.format_refs import FormatRefs
from pocketpaw_ee.cloud.models.social_profile import SocialProfile as ProfileDoc

WS = "w1"

FILTERS = {
    "brands": [{"name": "Yuka"}, {"name": "Shazam"}, "Merlin Bird ID", "Duolingo"],
    "topics": ["food", "music"],
    "hook_types": ["question", "pov", "result first", "listicle"],
    "styles": ["talking head", "screen recording", "voiceover"],
}
HOOK_TYPES = FILTERS["hook_types"]
STYLES = FILTERS["styles"]


def _post(i: int, brand: str, reach: float, hook_type: str = "", style: str = "") -> dict:
    return {
        "slug": f"{brand.lower()}-{i}",
        "brand": brand,
        "hook_type": hook_type,
        "style": style,
        "reach": reach,
        "views": int(reach * 1000),
        "url": f"https://www.ugcformats.com/p/{brand.lower()}-{i}",
        "hook": f"hook {i}",
    }


class FakeSource:
    def __init__(self, results: list[dict] | None = None, fail: str | None = None) -> None:
        self.calls: list[str] = []
        self.queries: list[SearchQuery] = []
        self.results = results if results is not None else self.varied()
        self.fail = fail

    @staticmethod
    def varied() -> list[dict]:
        brands = ["Yuka", "Shazam", "Duolingo", "Merlin Bird ID"]
        return [
            _post(i, brands[i % 4], 10.0 - i * 0.5, HOOK_TYPES[i % 4], STYLES[i % 3])
            for i in range(12)
        ]

    async def filters(self) -> dict:
        self.calls.append("filters")
        if self.fail == "filters":
            raise RuntimeError("down")
        return FILTERS

    async def search(self, q: SearchQuery) -> list[dict]:
        self.calls.append("search")
        self.queries.append(q)
        if self.fail == "search":
            raise RuntimeError("down")
        if q.brands:
            return [r for r in self.results if r["brand"] in q.brands]
        return list(self.results)

    async def post(self, slug: str) -> dict:
        self.calls.append("post")
        lines = "\n".join(f"line {n} " + "x" * 200 for n in range(10))
        return {"slug": slug, "transcript": lines, "cover_url": "https://img/x.jpg"}


PLAN = {
    "brands": ["Yuka", "Shazam", "Duolingo", "Merlin Bird ID"],
    "topics": ["food"],
    "hook_types": ["question"],
    "styles": [],
}


def _agent(plan: dict | None = None, notes: Any = None, fail_notes: bool = False):
    calls: list[str] = []

    async def run(workspace_id: str, definition: dict, prompt: str, prefix: str) -> str:
        assert definition["config"]["tools"] == []  # no agent gets library tools
        calls.append(prompt)
        if prompt.startswith("Pick search filters"):
            return json.dumps(plan if plan is not None else PLAN)
        if fail_notes:
            raise fr_unavailable()
        return json.dumps(
            notes
            if notes is not None
            else {
                "notes": [
                    {"ref": f"r{i}", "why_close": "c" * 300, "borrow": "b" * 300}
                    for i in range(1, 9)
                ]
            }
        )

    run.calls = calls  # type: ignore[attr-defined]
    return run


def fr_unavailable() -> Exception:
    from pocketpaw_ee.cloud.growth.social.analyst import ResearchUnavailable

    return ResearchUnavailable("down")


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    fr.clear_filters_cache()
    fr.set_production_refs_source(None)
    monkeypatch.setenv(fr.SWITCH_ENV, "1")
    yield
    fr.set_production_refs_source(None)
    fr.clear_filters_cache()


@pytest_asyncio.fixture
async def profile_id(mongo_db: Any) -> str:
    doc = ProfileDoc(workspace=WS, company_name="Leafy", category="plant identification app")
    await doc.insert()
    return str(doc.id)


def _install(monkeypatch, src: FakeSource, agent=None):
    fr.set_production_refs_source(src)
    agent = agent or _agent()
    monkeypatch.setattr(fr, "run_pinned_agent", agent)
    return agent


async def _doc(pid: str) -> FormatRefs | None:
    return await FormatRefs.find_one({"workspace": WS, "profile": pid})


def test_format_refs_is_a_registered_beanie_document():
    from pocketpaw_ee.cloud.models import ALL_DOCUMENTS

    assert FormatRefs in ALL_DOCUMENTS


async def test_switch_off_makes_no_calls_and_no_doc(monkeypatch, profile_id):
    monkeypatch.delenv(fr.SWITCH_ENV)
    src = FakeSource()
    agent = _install(monkeypatch, src)
    assert fr.resolve_refs_source() is None
    await fr.refresh_format_refs(WS, profile_id)
    assert src.calls == [] and agent.calls == []
    assert await _doc(profile_id) is None


async def test_refresh_stores_at_most_8_varied_trimmed_refs(monkeypatch, profile_id):
    src = FakeSource()
    _install(monkeypatch, src)
    await fr.refresh_format_refs(WS, profile_id)
    doc = await _doc(profile_id)
    assert doc is not None and doc.error is None and doc.refreshed_at is not None
    refs = [FormatReference.model_validate(r) for r in doc.refs]
    assert 3 <= len(refs) <= 8
    assert [r.ref for r in refs] == [f"r{i}" for i in range(1, len(refs) + 1)]
    assert doc.analogs == PLAN["brands"]
    for r in refs:
        assert len(r.beats) == 6 and all(len(b) <= 120 for b in r.beats)
        assert r.url.startswith("https://") and r.views and r.reach
    # text and links only: no cover image, no full transcript
    stored = json.dumps(doc.refs)
    assert "cover" not in stored and "transcript" not in stored


async def test_invented_filter_values_are_dropped():
    allowed = fr.allowed_values(FILTERS)
    text = json.dumps(
        {
            "brands": ["yuka", "Made Up Co", 7],
            "topics": ["food", "crypto"],
            "hook_types": ["QUESTION", "mystery box"],
            "styles": "voiceover",
        }
    )
    plan = parse_plan("Sure! " + text, allowed)
    assert plan.brands == ["Yuka"]
    assert plan.topics == ["food"]
    assert plan.hook_types == ["question"]
    assert plan.styles == ["voiceover"]
    assert parse_plan("no json here", allowed) == SearchQuery()


async def test_searches_only_send_listed_filter_values(monkeypatch, profile_id):
    src = FakeSource()
    plan = {**PLAN, "brands": ["Invented", "Yuka"], "topics": ["nonsense"]}
    _install(monkeypatch, src, _agent(plan=plan))
    await fr.refresh_format_refs(WS, profile_id)
    sent = {v for q in src.queries for v in [*q.brands, *q.topics, *q.hook_types, *q.styles]}
    allowed = {v for vals in fr.allowed_values(FILTERS).values() for v in vals}
    assert sent and sent <= allowed
    assert all(q.sort == "reach" for q in src.queries)


async def test_source_calls_are_capped_at_12(monkeypatch, profile_id):
    src = FakeSource()
    _install(monkeypatch, src)
    await fr.refresh_format_refs(WS, profile_id)
    assert len(src.calls) <= fr.MAX_SOURCE_CALLS
    assert src.calls.count("filters") == 1
    # the budget really binds: 1 filters + 5 searches leaves 6 posts, not 8
    assert src.calls.count("search") == 5 and src.calls.count("post") == 6
    budget = fr._Budget()
    assert all(budget.take() for _ in range(12)) and not budget.take()


async def test_filters_are_cached_for_a_day(monkeypatch, profile_id):
    src = FakeSource()
    _install(monkeypatch, src)
    await fr.refresh_format_refs(WS, profile_id)
    await fr.refresh_format_refs(WS, profile_id)
    assert src.calls.count("filters") == 1
    assert len(src.calls) - 12 <= fr.MAX_SOURCE_CALLS


def test_variety_rule_caps_brands_and_spreads_hook_types():
    # The top 6 by reach are all one brand and one hook type.
    same = [_post(i, "Yuka", 100 - i, "question", "talking head") for i in range(6)]
    others = [
        _post(10, "Shazam", 5, "pov", "voiceover"),
        _post(11, "Duolingo", 4, "listicle", "screen recording"),
        _post(12, "Shazam", 3, "pov", "voiceover"),
        _post(13, "Duolingo", 2, "question", "voiceover"),
    ]
    cands = [fr.candidate(p) for p in same + others]
    picked = pick_varied([c for c in cands if c], 8)
    brands = [c["brand"] for c in picked]
    assert brands.count("Yuka") <= 2
    assert len({c["hook_type"] for c in picked}) >= 3
    assert [c["reach"] for c in picked] == sorted((c["reach"] for c in picked), reverse=True)
    # Variety beats raw reach: the top 3 by reach share one hook type.
    tight = [
        _post(1, "Yuka", 100, "question"),
        _post(2, "Yuka", 99, "question"),
        _post(3, "Shazam", 98, "question"),
        _post(4, "Duolingo", 5, "pov"),
        _post(5, "Merlin", 4, "listicle"),
    ]
    picked = pick_varied([fr.candidate(p) for p in tight], 3)  # type: ignore[misc]
    assert {c["hook_type"] for c in picked} == {"question", "pov", "listicle"}
    # When the results only have one hook type, styles carry the variety.
    styles = ["talking head"] * 3 + ["screen recording", "voiceover"]
    one_hook = [_post(i, f"B{i}", 10 - i, "question", st) for i, st in enumerate(styles)]
    picked = pick_varied([fr.candidate(p) for p in one_hook], 3)  # type: ignore[misc]
    assert {c["style"] for c in picked} == set(STYLES)


def test_beats_trim_to_six_by_120():
    detail = {"transcript": "\n".join("w" * 500 for _ in range(20))}
    beats = fr.beats(detail, "video")
    assert len(beats) == 6 and all(len(b) == 120 for b in beats)
    carousel = {"slides": [{"text": "s" * 300}, "two", "", "three"], "transcript": "ignored"}
    assert fr.beats(carousel, "carousel") == ["s" * 120, "two", "three"]
    assert fr.beats({"transcript": "One. Two! Three?"}, "video") == ["One.", "Two!", "Three?"]


async def test_fewer_than_3_results_keeps_old_refs(monkeypatch, profile_id):
    old = FormatReference(ref="r1", slug="old", hook="old hook").model_dump(mode="json")
    await FormatRefs(workspace=WS, profile=profile_id, refs=[old]).insert()
    src = FakeSource(results=[_post(1, "Yuka", 9.0, "pov"), _post(2, "Yuka", 8.0, "question")])
    _install(monkeypatch, src)
    await fr.refresh_format_refs(WS, profile_id)
    doc = await _doc(profile_id)
    assert doc is not None and doc.refs == [old]
    assert doc.error and "2 references" in doc.error


async def test_source_error_keeps_old_refs_and_sets_error(monkeypatch, profile_id):
    old = FormatReference(ref="r1", slug="old").model_dump(mode="json")
    await FormatRefs(workspace=WS, profile=profile_id, refs=[old]).insert()
    _install(monkeypatch, FakeSource(fail="search"))
    await fr.refresh_format_refs(WS, profile_id)  # does not raise
    doc = await _doc(profile_id)
    assert doc is not None and doc.refs == [old]
    assert doc.error and "RuntimeError" in doc.error
    assert [r.slug for r in await fr._format_refs(WS, profile_id)] == ["old"]


async def test_reader_returns_empty_on_missing_doc_and_source_error(monkeypatch, profile_id):
    assert await fr._format_refs(WS, profile_id) == []
    _install(monkeypatch, FakeSource(fail="filters"))
    await fr.refresh_format_refs(WS, profile_id)
    doc = await _doc(profile_id)
    assert doc is not None and doc.error and doc.refs == []
    assert await fr._format_refs(WS, profile_id) == []

    async def boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(fr, "_doc", boom)
    assert await fr._format_refs(WS, profile_id) == []


async def test_reader_is_empty_while_the_switch_is_off(monkeypatch, profile_id):
    _install(monkeypatch, FakeSource())
    await fr.refresh_format_refs(WS, profile_id)
    assert await fr._format_refs(WS, profile_id)
    monkeypatch.setenv(fr.SWITCH_ENV, "0")
    assert await fr._format_refs(WS, profile_id) == []


async def test_brand_without_category_or_description_is_skipped(monkeypatch, mongo_db):
    bare = ProfileDoc(workspace=WS, company_name="Nothing")
    await bare.insert()
    src = FakeSource()
    agent = _install(monkeypatch, src)
    await fr.refresh_format_refs(WS, str(bare.id))
    assert src.calls == [] and agent.calls == [] and await _doc(str(bare.id)) is None


async def test_brand_without_category_falls_back_to_description(monkeypatch, mongo_db):
    doc = ProfileDoc(workspace=WS, company_name="Leafy", description={"product": "plant scanner"})
    await doc.insert()
    agent = _install(monkeypatch, FakeSource())
    await fr.refresh_format_refs(WS, str(doc.id))
    assert "plant scanner" in agent.calls[0] and "Category:" not in agent.calls[0]
    assert len((await _doc(str(doc.id))).refs) >= 3  # type: ignore[union-attr]


async def test_why_close_and_borrow_are_trimmed(monkeypatch, profile_id):
    _install(monkeypatch, FakeSource())
    await fr.refresh_format_refs(WS, profile_id)
    refs = await fr._format_refs(WS, profile_id)
    assert refs and all(len(r.why_close) == 160 and len(r.borrow) == 160 for r in refs)


async def test_failed_notes_pass_keeps_the_refs(monkeypatch, profile_id):
    _install(monkeypatch, FakeSource(), _agent(fail_notes=True))
    await fr.refresh_format_refs(WS, profile_id)
    refs = await fr._format_refs(WS, profile_id)
    assert len(refs) >= 3 and all(r.why_close == "" and r.borrow == "" for r in refs)
