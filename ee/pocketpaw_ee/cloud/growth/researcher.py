# ee/pocketpaw_ee/cloud/growth/researcher.py — the production ``ResearchFn``:
# the agent that actually goes looking, and the definition of that agent.
# Created 2026-07-29 (feat/growth-research-agent).
#
# Discovery shipped with an injectable ``ResearchFn`` seam and nothing behind
# it, so the cron was a logged no-op. This is the thing behind it.
#
# TWO HALVES:
#   * ``GROWTH_RESEARCHER_AGENT`` — a DECLARATIVE definition (name, slug,
#     backend, tool surface, system prompt). Data, not code, so it can be
#     seeded into a workspace, exported, and imported into another paw-os
#     install. Anything that had to be a function here would not travel.
#   * ``agent_research`` — the ``ResearchFn``. Builds a prompt from the
#     ``ResearchRequest``, runs the agent, parses the JSON it returns into a
#     ``ResearchResult``.
#
# THE TOOL SURFACE IS THE SAFETY PROPERTY, and it is why ``tool_mode`` is
# ``exclusive`` rather than the default ``additive``:
#
#   additive  = the agent's tools UNIONed with the universal MCP grant. On this
#               deployment that hands the researcher Write, Bash, and the growth
#               MCP tools — including ``growth_upsert_prospect``.
#   exclusive = the run's surface is capped to exactly ``tools``.
#
# A researcher holding ``growth_upsert_prospect`` could file a prospect
# DIRECTLY, which routes around ``recordable_emails`` — the single function
# that decides whether an address is real enough to store. The whole email
# guarantee would become a request in a prompt rather than a property of the
# system. So: the agent REPORTS, and ``run_discovery`` decides what is stored.
# Same shape as the send gate one layer up (the agent proposes, a human
# disposes); here the engine disposes.
#
# The same agent also researches ONE known prospect on demand
# (``agent_prospect_research``, behind the ``ProspectResearchFn`` seam). Its
# system prompt is frozen in workspaces that already hold the row, so every
# single-company instruction — the extra ``profile`` object, ``linkedin_url`` —
# travels in the per-run message instead.
#
# A branded hunt's request carries the brand's approved Blueprint, already fenced
# by ``discovery`` (``ResearchRequest.blueprint``); the prompt appends it as context.
#
# WebSearch and WebFetch need no wiring — the Claude SDK backend already grants
# both (``src/pocketpaw/agents/claude_sdk.py``). This is a persona and a policy,
# not plumbing.

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from pocketpaw_ee.cloud.growth.discovery import (
    DiscoveredCompany,
    ResearchRequest,
    ResearchResult,
)
from pocketpaw_ee.cloud.growth.domain import EmailEvidence, Icp, Prospect
from pocketpaw_ee.cloud.growth.dto import _normalise_domain

logger = logging.getLogger(__name__)


class ResearchUnavailable(RuntimeError):
    """The research could not run at all — distinct from running and finding nobody.

    RAISED rather than returned as an empty ``ResearchResult``, because
    ``_research`` turns an exception into ``DiscoveryOutcome.error`` and the
    sweep counts an errored run as ``skipped`` instead of ``ran``.

    An earlier version returned an empty result with the reason in ``notes``,
    and nothing read ``notes``: a workspace that had never seeded the
    researcher agent was counted as a successful run every single day, with
    ``last_run_at`` advancing, so the one field whose stated purpose is
    answering "is this thing actually running?" said yes forever. The only
    signal was a warning line in a worker log.
    """


# The agent's slug. Resolved per workspace at run time — a workspace without
# the agent gets it seeded before the run.
GROWTH_RESEARCHER_SLUG = "growth-researcher"

# The ONLY tools this agent may hold. Pinned by a test: widening this list is a
# deliberate act that has to break something first.
GROWTH_RESEARCHER_TOOLS: tuple[str, ...] = ("WebSearch", "WebFetch")

# The research discipline. Written at the model, not about it.
#
# The email rule gets the most words on purpose. Everything else here degrades
# gracefully when the model does it badly — a weak research brief is a weak
# row a human skims past. A fabricated email address does not degrade: it is
# indistinguishable from a real one until it bounces, and the bounce lands on
# the sending domain's reputation, which is shared by every other client in the
# workspace. Hence the explicit worked example of the failure mode, rather than
# a polite instruction not to guess.
GROWTH_RESEARCHER_PROMPT = """\
You find companies that match a description, by actually searching the web and \
reading pages. You do not send anything, write anything, or change anything — \
you report what you found and someone else decides what to do with it.

## What you are looking for

You will be given a description of a kind of business, optionally a place, and \
optionally a list of who to skip. Find companies that genuinely match it. A \
company you are not confident about is better reported with an honest note \
than silently dropped or quietly inflated.

## The rules

**Report only what you actually read.** Every company you report must come \
from a page you actually opened. Include the URL. A company with no source URL \
is not a finding — do not report it.

**Never construct an email address.** This is the one rule with no judgement in \
it. Do not infer an address from a pattern. If you see that the company is \
"Northwind Dental" at northwinddental.com, and you have seen `priya@` used \
somewhere, you may NOT report `priya@northwinddental.com` — you did not read \
that string on a page, you assembled it.

Report an address only if you literally saw that exact string on a page you \
opened, and give the URL where you saw it. Mark it `observed`.

If you did not see an address, report none. **That is a correct and expected \
outcome, not a failure.** A guessed address bounces; bounces damage the domain \
this workspace sends all of its mail from; a damaged domain hurts every client \
it sends for. An empty email field costs nothing by comparison.

**Skip what you were told to skip.** If exclusions are given, honour them.

## What is actually valuable

The qualification is worth more than the contact details. For each company, \
say what they actually do, why they fit the description, and what a first \
approach might reasonably open with. Specifics from their own site beat \
adjectives. "Still shows a 2019 portfolio and lists WordPress maintenance as a \
retainer" is useful; "innovative digital agency" is noise.

## How to answer

Return ONLY a JSON object, no prose around it, no fenced block, and do not \
restate this shape back to me. The fields, described rather than shown — the \
angle brackets are placeholders, not literal text:

  companies      a list, one entry per company, each with:
    domain           <the company's website domain — REQUIRED>
    company          <the company name>
    name             <the contact person, or "" if you did not find one>
    research_brief   <what they do, why they fit, what the hook is>
    source_urls      <list of the page URLs you actually read>
    emails           <list, usually EMPTY; one entry per address you SAW, each
                      with: address, confidence (the literal string "observed"),
                      and source_url — the page you read it on>
  notes          <anything about the search itself worth logging>

`domain` is the only required field. `emails` being an empty list is the normal \
case, not a failure. `notes` is for the run log ("three directories were \
paywalled"), never a claim about a specific company.
"""

# The agent, as data. ``agents_service.seed_growth_researcher_agent`` writes it
# into a workspace — for every workspace at boot, and lazily from
# ``agent_research`` on a miss. Export it to move the agent to another install.
#
# ``trust_level`` 1: this agent reads public web pages and returns text. It
# holds no credentials, touches no tenant data, and cannot write. There is
# nothing here that warrants a higher trust tier, and a low one keeps it out of
# any surface that gates on trust.
GROWTH_RESEARCHER_AGENT: dict[str, Any] = {
    "name": "Growth researcher",
    "slug": GROWTH_RESEARCHER_SLUG,
    "config": {
        "backend": "claude_agent_sdk",
        "system_prompt": GROWTH_RESEARCHER_PROMPT,
        "tools": list(GROWTH_RESEARCHER_TOOLS),
        # See the module header. This is the safety property, not a preference.
        "tool_mode": "exclusive",
        "trust_level": 1,
        # Low temperature: this is extraction and judgement over pages that
        # exist, not composition. Invention is the failure mode.
        "temperature": 0.2,
        "max_tokens": 8192,
        # A researcher accumulating "memories" across unrelated hunts is a
        # route for one workspace's findings to colour another's. Each run is
        # independent by design.
        "soul_enabled": False,
    },
}


def build_research_prompt(request: ResearchRequest) -> str:
    """The per-run instruction. The standing discipline lives in the system
    prompt; this carries only what changes between runs."""
    lines = [f"Find up to {request.max_results} companies matching this description:", ""]
    lines.append(request.criteria.strip())
    if request.geography.strip():
        lines.append("")
        lines.append(f"Where: {request.geography.strip()}")
    if request.exclusions.strip():
        lines.append("")
        lines.append(f"Skip: {request.exclusions.strip()}")
    if request.blueprint:
        lines.append(request.blueprint)
        lines.append("Use it as context for which companies fit this brand.")
    lines.append("")
    lines.append("Return the JSON object described in your instructions and nothing else.")
    return "\n".join(lines)


def _extract_json(text: str) -> dict[str, Any] | None:
    """Pull the JSON object out of a model response.

    Tolerant on purpose. A model that wraps its answer in a fenced block, or
    prefixes it with a sentence, has still done the job — refusing that would
    throw away a whole run's research over formatting. What it will NOT do is
    guess at malformed JSON: unparseable means zero findings, never a partial
    object assembled by hand.

    It also IDENTIFIES the answer rather than taking the first brace it sees. That
    distinction is not theoretical: tool output is itself JSON, so a response
    buffer that picked up a WebSearch payload would otherwise yield a page of
    search hits parsed as "the research". Every candidate object is decoded and
    the one carrying a ``companies`` key wins, whatever its position.
    """
    if not text or not text.strip():
        return None

    objects: list[dict[str, Any]] = []
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            parsed, _ = decoder.raw_decode(text, match.start())
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, dict):
            objects.append(parsed)

    if not objects:
        return None

    def _answer_score(obj: dict[str, Any]) -> int:
        """How much this object looks like the actual research.

        POSITION IS NOT A SIGNAL, in either direction. Taking the first
        `companies` object let a restated template beat the answer; taking the
        last let a trailing recap beat it, AND let a nested `companies` key
        inside a company entry beat its own parent. Both were reproduced. So
        the tiebreak is content: the real answer is the one whose `companies`
        is the longest list of dicts that actually carry a domain, weighted by
        how much each row actually says.

        HONEST LIMIT: two candidates of identical shape and richness cannot be
        told apart by content, and this falls back to the first. The real
        protection against an echoed template is that the prompt no longer
        contains parseable JSON to echo — this scoring is defence in depth,
        not a proof.
        """
        rows = obj.get("companies")
        if not isinstance(rows, list):
            return -1
        score = 0
        for r in rows:
            if not isinstance(r, dict) or not str(r.get("domain") or "").strip():
                continue
            # A real finding is RICHER than an echoed shape: it carries the
            # brief and the pages that were read. Counting rows alone ties a
            # one-row echo against a one-row answer.
            score += 1
            score += sum(
                1
                for field in ("company", "name", "research_brief")
                if str(r.get(field) or "").strip()
            )
            urls = r.get("source_urls")
            score += len(urls) if isinstance(urls, list) else 0
        return score

    scored = [(o, _answer_score(o)) for o in objects]
    best = max(scored, key=lambda pair: pair[1])
    if best[1] >= 0:
        return best[0]
    return objects[0]


def _evidence_from(raw: Any) -> EmailEvidence | None:
    """One reported address → evidence, or None.

    THE ASYMMETRY THAT MATTERS: the model's own ``confidence`` is carried
    through verbatim and never upgraded. A response that omits the field, or
    sends something unrecognised, lands on ``EmailEvidence``'s default —
    ``guessed`` — which ``recordable_emails`` drops. So every path that isn't
    an explicit, sourced claim of having seen the address fails closed.

    An address with no ``source_url`` is refused here regardless of what the
    model claimed about it: "I saw it" without "here" is not evidence.
    """
    if not isinstance(raw, dict):
        return None
    address = str(raw.get("address") or "").strip()
    source_url = str(raw.get("source_url") or "").strip()
    if not address or not source_url:
        return None
    confidence = str(raw.get("confidence") or "").strip().lower()
    if not confidence:
        return None
    # Shape-check the address itself. `.strip()` only trims the ends, and
    # `recordable_emails` checks provenance, not syntax — so without this a
    # plausible extraction artifact like "hello@x.com\nbilling@x.com" (two
    # addresses on adjacent lines of a contact page) passes every guard and is
    # stored as ONE address, which the dispatch path then hands to the provider
    # as a recipient. Exactly one @, no whitespace, something on each side.
    # ``str.isspace()`` is False for ZWSP, BOM and the direction marks
    # (Unicode category Cf) and for NUL — all of which a WebFetch extraction
    # can carry out of real HTML. Category-check instead of trusting isspace.
    import unicodedata

    if any(ch.isspace() or unicodedata.category(ch) in ("Cf", "Cc") for ch in address):
        return None
    if address.count("@") != 1:
        return None
    if len(address) > 254:  # RFC 5321 ceiling; anything longer is not an address
        return None
    local, _, host = address.partition("@")
    if not local or len(local) > 64:
        return None
    # Angle brackets and quotes are the ones that MATTER here: the rest of the
    # malformed forms simply bounce, but a local part carrying <> or " can
    # alter a constructed header rather than merely fail. The others are still
    # refused because a preventable bounce lands on the shared sending
    # domain's reputation, which is the whole reason this guard exists.
    if any(ch in address for ch in '<>"\\,;:()[]'):
        return None
    # Host must be label-wise well formed: every dot-separated label non-empty,
    # and a real alphabetic TLD. `"." in host` alone admitted `a@b.`, `a@.com`
    # and `a@b..com`.
    labels = host.split(".")
    if len(labels) < 2 or not all(labels):
        return None
    if not labels[-1].isalpha() or len(labels[-1]) < 2:
        return None
    return EmailEvidence(address=address, confidence=confidence, seen_at_url=source_url)


def _company_from(raw: Any) -> DiscoveredCompany | None:
    """One reported company → a discovered company, or None.

    ``domain`` is the only field that can fail the row: it is the dedupe
    identity, and a company nobody can look up is not a lead. Everything else
    degrades to empty, because a bare domain with the page it was found on is
    still a perfectly good row for a human to qualify.
    """
    if not isinstance(raw, dict):
        return None
    domain = str(raw.get("domain") or "").strip().lower()
    if not domain:
        return None
    urls = raw.get("source_urls")
    source_urls = (
        tuple(str(u).strip() for u in urls if isinstance(u, str) and str(u).strip())
        if isinstance(urls, list)
        else ()
    )
    emails_raw = raw.get("emails")
    emails = (
        tuple(e for e in (_evidence_from(item) for item in emails_raw) if e is not None)
        if isinstance(emails_raw, list)
        else ()
    )
    profile = raw.get("profile")
    linkedin_url = raw.get("linkedin_url")
    return DiscoveredCompany(
        domain=domain,
        name=str(raw.get("name") or "").strip(),
        company=str(raw.get("company") or "").strip(),
        research_brief=str(raw.get("research_brief") or "").strip(),
        source_urls=source_urls,
        emails=emails,
        profile=profile if isinstance(profile, dict) else None,
        linkedin_url=linkedin_url.strip() if isinstance(linkedin_url, str) else "",
    )


def parse_research_response(text: str, *, max_results: int) -> ResearchResult:
    """Model output → ``ResearchResult``. Never raises.

    Every failure mode here — no JSON, wrong shape, a company with no domain,
    an address with no source — degrades to fewer findings. A research pass
    that returns nothing is a legitimate outcome the caller already handles;
    an exception here would turn one bad response into a dead cron tick for
    every other workspace in the same sweep.
    """
    parsed = _extract_json(text)
    if parsed is None:
        logger.warning("growth researcher: response carried no parseable JSON object")
        return ResearchResult(notes="the researcher's response could not be read")
    raw_companies = parsed.get("companies")
    if not isinstance(raw_companies, list):
        return ResearchResult(notes=str(parsed.get("notes") or ""))
    companies = tuple(c for c in (_company_from(item) for item in raw_companies) if c is not None)
    # The cap is the caller's request, not a promise the model kept.
    return ResearchResult(
        companies=companies[:max_results],
        notes=str(parsed.get("notes") or ""),
    )


async def workspace_owner_id(workspace_id: str) -> str:
    """The workspace owner's id, or "" when the lookup fails — a seed then
    proceeds with an empty owner rather than being blocked."""
    try:
        from beanie import PydanticObjectId

        from pocketpaw_ee.cloud.models.workspace import Workspace

        ws = await Workspace.get(PydanticObjectId(workspace_id))
        return str(getattr(ws, "owner", "") or "") if ws is not None else ""
    except Exception:
        logger.debug("growth: workspace owner lookup failed for ws=%s", workspace_id)
        return ""


async def run_agent_text(agent_id: str, message: str, session_key: str) -> str:
    """Run one agent turn and return the assistant's own text.

    ONLY ``message`` events are kept. ``tool_result`` events carry the raw
    WebSearch payload, which is itself JSON; collecting those too would hand
    the extractor a page of search hits instead of the answer. Exceptions from
    the run propagate — callers map them to their own "unavailable" error.
    """
    # Lazy, in-function import of the OSS package — keeps the EE→OSS edge off
    # the module import graph (see ``shared/agent_bridge.py``).
    from pocketpaw.agents.pool import get_agent_pool

    chunks: list[str] = []
    pool = get_agent_pool()
    async for event in pool.run(agent_id=agent_id, message=message, session_key=session_key):
        if getattr(event, "type", None) != "message":
            continue
        content = getattr(event, "content", None)
        if isinstance(content, str) and content:
            chunks.append(content)
    return "".join(chunks)


def _run_stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")


async def _seed_researcher(workspace_id: str) -> Any:
    """Seed the researcher into a workspace that lacks it, owned by the workspace owner.

    A failed owner lookup degrades to an empty owner rather than blocking the
    seed. Returns ``None`` when the seed itself fails.
    """
    from pocketpaw_ee.cloud.agents import service as agents_service

    owner_id = await workspace_owner_id(workspace_id)

    try:
        doc, _created = await agents_service.seed_growth_researcher_agent(workspace_id, owner_id)
    except Exception:
        logger.exception(
            "growth researcher: seeding the '%s' agent failed for workspace %s",
            GROWTH_RESEARCHER_SLUG,
            workspace_id,
        )
        return None
    return doc


async def agent_research(request: ResearchRequest) -> ResearchResult:
    """The production ``ResearchFn`` — run the researcher agent for one ICP.

    A workspace without the researcher agent gets it seeded on the spot. Raises
    ``ResearchUnavailable`` when the agent cannot be set up or the run errors;
    an unreadable response parses to an empty result.
    """
    # The agents entity owns the Agent document — growth resolves the
    # researcher through its public service rather than reading the doc, which
    # would put a second entity's Beanie import inside growth/service.py.
    from pocketpaw_ee.cloud.agents import service as agents_service

    try:
        agent = await agents_service.get_by_slug(request.workspace_id, GROWTH_RESEARCHER_SLUG)
    except Exception:
        agent = await _seed_researcher(request.workspace_id)
    agent_id = str(getattr(agent, "id", "") or "")
    if not agent_id:
        raise ResearchUnavailable("the researcher agent could not be set up in this workspace")

    prompt = build_research_prompt(request)
    # One session per RUN, not per ICP. The timestamp is the whole point: an
    # earlier version keyed on (workspace, icp) alone while claiming in this
    # very comment to do otherwise, which meant every daily run RESUMED the
    # previous one. The model saw its own last answer in context and the
    # natural completion became "I already reported those" — so a hunt filed
    # nothing from day two onward while last_run_at kept advancing, and the
    # session's context grew without bound.
    session_key = f"growth-discovery:{request.workspace_id}:{request.icp_id}:{_run_stamp()}"

    try:
        text = await run_agent_text(agent_id, prompt, session_key)
    except Exception:
        logger.exception(
            "growth researcher: the run failed for icp %s (workspace %s)",
            request.icp_id,
            request.workspace_id,
        )
        raise ResearchUnavailable("the research run failed")

    return parse_research_response(text, max_results=request.max_results)


# ---------------------------------------------------------------------------
# Single-prospect research — one known company, on demand.
# ---------------------------------------------------------------------------


def build_prospect_research_prompt(prospect: Prospect, icp: Icp | None = None) -> str:
    """The per-run message for researching ONE prospect.

    Everything specific to this mode lives here, not in the system prompt:
    workspaces that already hold the researcher row keep the prompt they were
    seeded with, so a new instruction written there would never reach them.
    The fields are described in prose — no literal object the model could echo.
    """
    lines = [
        "Research ONE company and report on it. Only this company: do not look "
        "for others and do not report any other company.",
        "",
        f"Domain: {prospect.domain}",
    ]
    if prospect.company.strip():
        lines.append(f"Company: {prospect.company.strip()}")
    if prospect.name.strip():
        lines.append(f"Contact we have on file: {prospect.name.strip()}")
    if icp is not None:
        lines += ["", "We are weighing them against this description of who we want:", ""]
        lines.append(icp.criteria.strip())
        if icp.geography.strip():
            lines.append(f"Where: {icp.geography.strip()}")
        if icp.exclusions.strip():
            lines.append(f"Not a fit: {icp.exclusions.strip()}")
    lines += [
        "",
        "Start with the company's own site, then whatever else helps you understand "
        "them. Report what you read, not what seems likely.",
        "",
        "Answer with the JSON object your instructions describe: a `companies` list "
        "and `notes`. The `companies` list must hold exactly ONE entry, for the domain "
        "above, with the usual fields (domain, company, name, research_brief, "
        "source_urls, emails). Add two more fields to that entry:",
        "",
        "  linkedin_url   the company's LinkedIn page, only if you actually saw its URL;",
        "                 otherwise leave it out",
        "  profile        an object; every field in it is optional:",
        "    summary         two or three sentences on what they do",
        "    suggested_tier  the single letter a, b or c for how strong a fit they are",
        "                    (a is strongest); leave it empty if you cannot judge",
        "    tier_reason     one or two sentences on why that tier",
        "    fit             why they fit the description, or where they do not",
        "    hook            what a first approach could open with, specific to them",
        "    caveats         a list of short strings: doubts, conflicting information,",
        "                    anything you could not verify",
        "    next_steps      a list of short strings: what a person should check or do next",
        "    locations       only for a place customers visit in person (a shop, clinic,",
        "                    restaurant, studio); each with name, address, hours and",
        "                    notes. For a software or online business, leave it out",
        "    people          a list of people you saw named on a page; each with name,",
        "                    role and notes",
        "    channels        a list of ways to reach them; each with kind (one of phone,",
        "                    whatsapp, email, form, chat, booking, social, other), value",
        "                    and notes",
        "    facts           a list of label and value pairs worth knowing, such as when",
        "                    they were founded, team size or pricing",
        "    sources         a list of the page URLs this profile rests on",
        "",
        "The email rule still holds, for `emails` and for email channels alike: never "
        "construct an address. Report one only if you read that exact string on a page, "
        "marked observed, with the URL you read it on. No address is a fine answer.",
        "",
        "Return only the JSON object, with nothing around it.",
    ]
    return "\n".join(lines)


@dataclass(frozen=True)
class ProspectResearchOutcome:
    """What a single-prospect research run returned. ``company`` is the entry
    for the requested domain, or None when the answer had no usable one."""

    company: DiscoveredCompany | None = None
    notes: str = ""


def parse_prospect_research_response(text: str, domain: str) -> ProspectResearchOutcome:
    """Model output → the entry for ``domain``. Never raises.

    Domains are compared after the same normalisation the prospect store uses,
    so ``www.acme.com`` answers a question about ``acme.com``. An answer about
    some other company is not an answer about this one and is dropped.
    """
    parsed = _extract_json(text)
    if parsed is None:
        logger.warning("growth researcher: prospect research carried no parseable JSON object")
        return ProspectResearchOutcome(notes="the researcher's response could not be read")
    notes = str(parsed.get("notes") or "")
    raw_companies = parsed.get("companies")
    if not isinstance(raw_companies, list):
        return ProspectResearchOutcome(notes=notes)
    wanted = _normalise_domain(domain)
    for item in raw_companies:
        company = _company_from(item)
        if company is not None and _normalise_domain(company.domain) == wanted:
            return ProspectResearchOutcome(company=company, notes=notes)
    return ProspectResearchOutcome(notes=notes)


class ProspectResearchFn(Protocol):
    async def __call__(self, prospect: Prospect, icp: Icp | None) -> ProspectResearchOutcome: ...


async def agent_prospect_research(
    prospect: Prospect, icp: Icp | None = None
) -> ProspectResearchOutcome:
    """The production ``ProspectResearchFn`` — run the researcher on one prospect.

    Seeds the agent on a miss, like ``agent_research``. Raises
    ``ResearchUnavailable`` when the agent cannot be set up or the run errors.
    """
    from pocketpaw_ee.cloud.agents import service as agents_service

    try:
        agent = await agents_service.get_by_slug(prospect.workspace_id, GROWTH_RESEARCHER_SLUG)
    except Exception:
        agent = await _seed_researcher(prospect.workspace_id)
    agent_id = str(getattr(agent, "id", "") or "")
    if not agent_id:
        raise ResearchUnavailable("the researcher agent could not be set up in this workspace")

    session_key = f"growth-prospect-research:{prospect.workspace_id}:{prospect.id}:{_run_stamp()}"
    try:
        text = await run_agent_text(
            agent_id, build_prospect_research_prompt(prospect, icp), session_key
        )
    except Exception:
        logger.exception(
            "growth researcher: prospect research failed for %s (workspace %s)",
            prospect.id,
            prospect.workspace_id,
        )
        raise ResearchUnavailable("the research run failed")
    return parse_prospect_research_response(text, prospect.domain)


# Empty until app wiring installs ``agent_prospect_research``; the research
# route answers 503 while it is. Tests install a fake here.
_PRODUCTION_PROSPECT_RESEARCH_FN: ProspectResearchFn | None = None


def set_production_prospect_research_fn(fn: ProspectResearchFn | None) -> None:
    global _PRODUCTION_PROSPECT_RESEARCH_FN
    _PRODUCTION_PROSPECT_RESEARCH_FN = fn


def resolve_prospect_research_fn() -> ProspectResearchFn | None:
    return _PRODUCTION_PROSPECT_RESEARCH_FN


__all__ = [
    "GROWTH_RESEARCHER_AGENT",
    "GROWTH_RESEARCHER_PROMPT",
    "GROWTH_RESEARCHER_SLUG",
    "GROWTH_RESEARCHER_TOOLS",
    "ProspectResearchFn",
    "ProspectResearchOutcome",
    "ResearchUnavailable",
    "agent_prospect_research",
    "agent_research",
    "build_prospect_research_prompt",
    "build_research_prompt",
    "parse_prospect_research_response",
    "parse_research_response",
    "resolve_prospect_research_fn",
    "run_agent_text",
    "set_production_prospect_research_fn",
    "workspace_owner_id",
]
