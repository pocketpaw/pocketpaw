# Growth's catalog commands (prospects, drafts, propose, hunts, brands, the
# Blueprint, the audit): every Growth agent tool except the reply-card three
# (``growth/social/commands.py``), each declared once here and served by the
# door adapters. ``catalog.py`` lists this module.
#
# Each ``run`` is a ``growth.service_agent`` function, which checks the
# command's ``rbac`` action first and resolves the brand (an optional
# ``brand_id``, else the chat turn's bound brand, else the only brand). Requests
# live in ``growth/dto.py`` (``Mcp*Request``).
#
# The public wave (``PUBLIC``): five reads (scope ``growth:read``), three writes
# (``growth:write``, each hour-limited per caller) and ``growth_propose_send``
# (``growth:propose``, 20 a day per person). Public summaries carry counts and
# ids only; prospect notes, research and draft copy ride in the structured
# result, and fetched web text stays wrapped as ``untrusted_web_content``.
#
# The hard line: the agent's reach ends at ``proposed``. Nothing here sends,
# posts, emails or messages; the two propose commands (effect ``external``,
# approval ``instinct``) only FILE an Instinct proposal a human approves.

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pocketpaw_ee.cloud._core.commands import Command, Effect, Limit
from pocketpaw_ee.cloud.growth import dto
from pocketpaw_ee.cloud.metering.domain import DailyMeter

AGENT = frozenset({"agent"})
PUBLIC = frozenset({"agent", "public"})

UPSERTS_PER_HOUR = 30
DRAFT_WRITES_PER_HOUR = 20
PROPOSALS_PER_DAY = 20

ERRORS = {
    "social_profile.not_found": "Brand not found.",
    "prospect.not_found": "Prospect not found.",
    "draft.not_found": "Draft not found.",
    "icp.not_found": "Hunt not found.",
    "growth.no_brand": (
        "This workspace has several Growth brands. Call again with a brand_id "
        "(growth_get_today lists them)."
    ),
    "growth.no_brands": "This workspace has no Growth brand yet. Create one in Paw OS first.",
    "growth.unbranded_prospect": (
        "That prospect has no Growth brand and this workspace has several. "
        "Give the prospect a brand in Paw OS, then try again."
    ),
    "growth.other_brand": "That belongs to another Growth brand, so it was left alone.",
    "growth.invalid": "Those arguments were not accepted. Check the fields and try again.",
    "draft.not_editable": (
        "Only a draft that has not been proposed can be edited. Write a new draft instead."
    ),
    "draft.illegal_transition": "That draft cannot be proposed now: it was already proposed.",
    "Forbidden": "You do not have permission to do that in Growth in this workspace.",
}


def _run(name: str) -> Callable[[Any, Any], Any]:
    """The ``service_agent`` function ``name``, imported at call time so the
    catalog stays light to import and a patch on the module takes effect."""

    async def run(ctx: Any, body: Any) -> dict:
        from pocketpaw_ee.cloud.growth import service_agent

        return await getattr(service_agent, name)(ctx, body)

    return run


def _done(data: dict) -> str:
    return "Done."


def _list_prospects_summary(data: dict) -> str:
    more = " More with next_cursor." if data.get("next_cursor") else ""
    return f"Showing {data['showing']} of {data['total']} prospect(s).{more}"


def _get_prospect_summary(data: dict) -> str:
    return f"Prospect {data['prospect']['id']} with {len(data['drafts'])} draft(s)."


def _list_drafts_summary(data: dict) -> str:
    return f"Showing {data['showing']} draft(s)."


def _list_icps_summary(data: dict) -> str:
    return f"Showing {data['showing']} hunt(s)."


def _get_icp_summary(data: dict) -> str:
    return f"Hunt {data['icp']['id']}."


def _upsert_summary(data: dict) -> str:
    verb = "Added" if data["created"] else "Updated"
    return f"{verb} prospect {data['prospect']['id']}."


def _draft_summary(data: dict) -> str:
    draft = data["draft"]
    return f"Draft {draft['id']} saved as {draft['status']}. Nothing was sent."


def _propose_summary(data: dict) -> str:
    return (
        f"Draft {data['draft']['id']} is waiting for approval in Paw OS "
        f"(proposal {data['proposal_id']}). Nothing was sent."
    )


def _cmd(
    name: str,
    title: str,
    description: str,
    input: type,
    rbac: str,
    effect: Effect,
    *,
    run: str | None = None,
    doors: frozenset[str] = AGENT,
    scope: str | None = None,
    limit: Limit | None = None,
    summary: Callable[[dict], str] = _done,
) -> Command:
    return Command(
        name=name,
        title=title,
        description=description,
        input=input,
        run=_run(run or name.removeprefix("growth_")),
        rbac=rbac,
        effect=effect,
        approval="instinct" if effect == "external" else "none",
        scope=scope,
        limit=limit,
        doors=doors,
        surface="growth",
        summary=summary,
        errors=ERRORS,
    )


R, W, M = "growth.read", "growth.write", "growth.manage"

COMMANDS: tuple[Command, ...] = (
    # --- prospects and drafts -----------------------------------------------
    _cmd(
        "growth_list_prospects",
        "List Growth prospects",
        "List the workspace's outbound prospects as COMPACT rows (id, name, company, "
        "domain, tier, status, source) plus `total`, the count of every row matching the "
        "filters. Filter by `tier`, `status`, `source`, and `q` (a search across name / "
        "company / domain / research brief). `sort` is newest (default) / oldest / "
        "company / tier. Pass the returned `next_cursor` back to read the next page. Use "
        "growth_get_prospect for the full record.",
        dto.McpListProspectsRequest,
        R,
        "read",
        doors=PUBLIC,
        scope="growth:read",
        summary=_list_prospects_summary,
    ),
    _cmd(
        "growth_get_prospect",
        "Get a Growth prospect",
        "Read ONE prospect in full (research brief, emails, LinkedIn URL, WhatsApp "
        "number, opt-in and lifecycle status) together with every draft written for it "
        "(full copy). Call this before writing or revising copy so the message reflects "
        "what is already known and already said.",
        dto.McpProspectIdRequest,
        R,
        "read",
        doors=PUBLIC,
        scope="growth:read",
        summary=_get_prospect_summary,
    ),
    _cmd(
        "growth_list_drafts",
        "List Growth drafts",
        "List the workspace's drafts (newest first) with TRUNCATED body previews, "
        "optionally filtered by prospect, channel or status. Use it to collect draft ids, "
        "e.g. every draft still in `draft`, before proposing them. `status` is a read "
        "filter only; a draft moves status by being proposed and then approved by a "
        "human.",
        dto.McpListDraftsRequest,
        R,
        "read",
        doors=PUBLIC,
        scope="growth:read",
        summary=_list_drafts_summary,
    ),
    _cmd(
        "growth_upsert_prospect",
        "Add or enrich a Growth prospect",
        "Add a prospect you just researched, or enrich one that already exists. Keyed on "
        "the company `domain`: a domain already in the workspace is UPDATED, never "
        "duplicated. Fields you leave out keep their stored values. `emails` REPLACES the "
        "stored list when you pass it, so include the ones you want to keep. A new "
        "prospect needs only the domain and goes under `brand_id` or the active brand. "
        "The lifecycle status is managed by the system and cannot be set here.",
        dto.McpUpsertProspectRequest,
        W,
        "destructive",
        doors=PUBLIC,
        scope="growth:write",
        limit=Limit(
            meter=DailyMeter.PUBLIC_MCP_PROSPECT_UPSERTS_HOUR,
            cap=UPSERTS_PER_HOUR,
            window="hour",
            subject="caller",
            message="You have saved {cap} Growth prospects from this app in the last hour.",
        ),
        summary=_upsert_summary,
    ),
    _cmd(
        "growth_create_draft",
        "Write a Growth draft",
        "Write one channel's outreach copy for a prospect. The draft is saved as `draft`: "
        "nothing is queued and nothing sends. `subject` is email-only. `variant` is "
        "first_touch (default) or follow_up. When the copy is ready, call "
        "growth_propose_send to put it in front of a human.",
        dto.McpCreateDraftRequest,
        W,
        "write",
        doors=PUBLIC,
        scope="growth:write",
        limit=Limit(
            meter=DailyMeter.PUBLIC_MCP_DRAFT_WRITES_HOUR,
            cap=DRAFT_WRITES_PER_HOUR,
            window="hour",
            subject="caller",
            message="You have written Growth drafts {cap} times from this app in the last hour.",
        ),
        summary=_draft_summary,
    ),
    _cmd(
        "growth_update_draft",
        "Revise a Growth draft",
        "Revise a draft's copy: subject, body, demo_url, any subset. Only works while the "
        "draft is still `draft`: once it has been proposed, the stored copy is what a "
        "human is reviewing and what would be sent, so editing it is refused "
        "(draft.not_editable). To change proposed copy, have the human reject it and "
        "write a new draft.",
        dto.McpUpdateDraftRequest,
        W,
        "destructive",
        doors=PUBLIC,
        scope="growth:write",
        limit=Limit(
            meter=DailyMeter.PUBLIC_MCP_DRAFT_WRITES_HOUR,
            cap=DRAFT_WRITES_PER_HOUR,
            window="hour",
            subject="caller",
            message="You have written Growth drafts {cap} times from this app in the last hour.",
        ),
        summary=_draft_summary,
    ),
    _cmd(
        "growth_propose_send",
        "Propose sending a Growth draft",
        "PROPOSE sending a draft, for HUMAN APPROVAL. This does NOT send anything: it files "
        "the draft in the Instinct Tray and moves it to `proposed`. A human approves or "
        "rejects it there, and only an approved draft is picked up by the dispatch "
        "worker. Returns {status:'proposed', proposal_id}. NEVER tell the user a message "
        "was sent, delivered or is on its way: it is only PROPOSED.",
        dto.McpDraftIdRequest,
        M,
        "external",
        doors=PUBLIC,
        scope="growth:propose",
        limit=Limit(
            meter=DailyMeter.PUBLIC_MCP_PROPOSALS_DAY,
            cap=PROPOSALS_PER_DAY,
            window="day",
            subject="person",
            message="You have proposed {cap} Growth sends from connected apps today.",
        ),
        summary=_propose_summary,
    ),
    _cmd(
        "growth_propose_send_batch",
        "Propose sending several Growth drafts",
        "PROPOSE sending several drafts at once, for HUMAN APPROVAL, up to 100 ids. Files "
        "ONE proposal per draft; a human still approves each in the Tray, and nothing is "
        "sent by this tool. A draft that cannot be proposed (already proposed, rejected, "
        "missing) comes back in `failed` and the rest still go. NEVER report these as "
        "sent.",
        dto.McpProposeBatchRequest,
        M,
        "external",
    ),
    _cmd(
        "growth_linkedin_queue",
        "Read the LinkedIn queue",
        "Read the manual LinkedIn send queue: linkedin drafts in proposed/approved with "
        "the prospect context a human needs to send them by hand (name, company, profile "
        "URL, research brief, tier). LinkedIn sending is manual by design: there is no "
        "integration and no tool that sends.",
        dto.McpLinkedInQueueRequest,
        R,
        "read",
    ),
    # --- hunts --------------------------------------------------------------
    _cmd(
        "growth_list_icps",
        "List Growth hunts",
        "List the workspace's hunts: the standing descriptions of who it wants to reach, "
        "each with its cadence and how many prospects it may file per run.",
        dto.McpListIcpsRequest,
        R,
        "read",
        doors=PUBLIC,
        scope="growth:read",
        summary=_list_icps_summary,
    ),
    _cmd(
        "growth_get_icp",
        "Get a Growth hunt",
        "Read one hunt in full: its criteria, geography, exclusions, cadence, and the "
        "result of its last preview (cleared whenever the criteria change).",
        dto.McpIcpIdRequest,
        R,
        "read",
        doors=PUBLIC,
        scope="growth:read",
        summary=_get_icp_summary,
    ),
    _cmd(
        "growth_create_icp",
        "Create a Growth hunt",
        "Write down who the workspace wants to reach, as a hunt. `criteria` is a SENTENCE "
        "the researcher reads ('web design shops in Pune, 5-30 people, still hand-rolling "
        "WordPress builds'), not a set of filters.\n\nThe hunt is saved SWITCHED OFF and "
        "you cannot switch it on: there is no cadence argument and no tool that sets one. "
        "Running on a schedule is a recurring spend commitment, so a human makes it in "
        "the Hunts page after seeing a preview. Create it, preview it, and tell them what "
        "it found.",
        dto.McpCreateIcpRequest,
        W,
        "write",
    ),
    _cmd(
        "growth_preview_icp",
        "Preview a Growth hunt",
        "Dry-run a hunt: research once and report what it WOULD file. Writes no prospects: "
        "none is created. The result is recorded on the hunt as its last preview, so the "
        "Hunts page still shows it after a refresh. Run it after creating a hunt and show "
        "the human the result before any schedule.\n\n`emails` in the result are only "
        "addresses actually seen on a page. An empty list is normal; never present a "
        "constructed address as a finding.",
        dto.McpIcpIdRequest,
        W,
        "write",
    ),
    _cmd(
        "growth_update_icp",
        "Reword a Growth hunt",
        "Reword or resize a hunt: name, criteria, geography, exclusions, max_per_run. A "
        "criteria change clears its last preview. There is no cadence here: the hunt "
        "stays switched off until a human turns it on.",
        dto.McpUpdateIcpRequest,
        W,
        "destructive",
    ),
    _cmd(
        "growth_file_icp_preview",
        "File a Growth hunt preview",
        "File a hunt's last preview as prospects: every row not already in the pipeline, "
        "with its source links and only the emails seen on a page. Runs no new research. "
        "Returns {filed, skipped}; running it again files nothing new. Run "
        "growth_preview_icp first.",
        dto.McpBrandIcpRequest,
        W,
        "write",
    ),
    _cmd(
        "growth_research_prospect",
        "Research a Growth prospect",
        "Research one prospect with the researcher agent (the app's Research button) and "
        "return the updated record. If it is already running in the app, you get a "
        "message saying so: wait and tell the user.",
        dto.McpBrandProspectRequest,
        W,
        "write",
    ),
    _cmd(
        "growth_draft_prospect",
        "Draft for a Growth prospect",
        "Have the writer agent draft first-touch copy for a prospect on the channels it "
        "can be reached on (all eligible ones when `channels` is omitted). `note` is "
        "guidance for the writer. Drafts are saved as `draft`; nothing is queued or "
        "proposed.",
        dto.McpDraftProspectRequest,
        W,
        "write",
    ),
    # --- brands, the Blueprint, the audit -------------------------------------
    _cmd(
        "growth_list_brands",
        "List Growth brands",
        "List the workspace's Growth brands (id, company name, website, analysis status) "
        "and which one is active in Growth this turn. Every other growth tool works on "
        "the active brand or the brand_id you pass.",
        dto.McpEmptyRequest,
        R,
        "read",
    ),
    _cmd(
        "growth_create_brand",
        "Create a Growth brand",
        "Create a new Growth brand for a project (company name, optional website). It is "
        "NOT made active: the result says whether this turn can keep working on it (only "
        "when it is the workspace's first brand) or the user must switch Growth to it to "
        "continue. Check growth_list_brands first so you don't create a duplicate.",
        dto.McpCreateBrandRequest,
        W,
        "write",
    ),
    _cmd(
        "growth_analyze_website",
        "Analyze a brand's website",
        "Scan the active brand's website and run the analyst (20-60 s), the same scan as "
        "Growth setup. Pass `website` to set or change the URL first. Returns the "
        "analysis. For the full analyze-a-project flow, load the growth-analyze skill.",
        dto.McpAnalyzeWebsiteRequest,
        W,
        "write",
    ),
    _cmd(
        "growth_get_blueprint",
        "Read the Growth Blueprint",
        "Read the active brand's Blueprint: each unit (brand, strategy, plan, play:<id>) "
        "with its open draft or approved body, and the `base_version` / `base_rev` to "
        "pass when you save it, plus whether the Blueprint is approved and the play "
        "catalog.",
        dto.McpBrandRequest,
        R,
        "read",
    ),
    _cmd(
        "growth_seed_blueprint",
        "Seed the Growth Blueprint",
        "Write the active brand's first Blueprint drafts (brand, strategy, plan, plays) "
        "from its analysis. Does nothing when the brand already has a Blueprint. Drafts "
        "only: the user approves on the Blueprint page.",
        dto.McpBrandRequest,
        M,
        "write",
    ),
    _cmd(
        "growth_save_blueprint_unit",
        "Save a Blueprint unit draft",
        "Save changes to one Blueprint unit as a draft. `fields` overlays the unit's "
        "current body (top-level keys you pass replace those keys). Pass the "
        "`base_version` and `base_rev` growth_get_blueprint gave you: if the user edited "
        "the unit in the app since, the save is refused, so re-read and re-apply. Nothing "
        "here approves; the user does.",
        dto.McpSaveBlueprintUnitRequest,
        M,
        "destructive",
    ),
    _cmd(
        "growth_audit",
        "Audit a Growth brand",
        "Read-only snapshot of the active brand: setup checklist, Blueprint units and "
        "approval, hunts with their last preview counts, prospect counts by tier and "
        "status, and drafts by status with how many really wait in the Tray. Use it to "
        "answer 'audit my growth'; load the growth-analyze skill for the procedure.",
        dto.McpBrandRequest,
        R,
        "read",
    ),
)
