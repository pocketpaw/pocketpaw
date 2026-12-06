# The command catalog core (``cloud/_core/commands.py``) and the agent-door
# adapter (``agent/mcp_servers/_commands.py``).
#
#   * ``Command.__post_init__`` refuses each forbidden declaration;
#   * ``hints`` sets all three MCP hints from the effect;
#   * ``run_command`` checks the scope only when given scopes, validates before
#     the limit (a malformed call spends nothing), claims the limit exactly once
#     and maps CloudErrors to typed outcomes;
#   * each Growth command's ``run`` reaches the service's
#     ``_require_action(ctx, cmd.rbac)``, so ``rbac`` is not just a label;
#   * the agent adapter records exactly one audit row per call, whatever the
#     outcome.
# The public door's single meter spend is in
# tests/cloud/public_mcp/test_catalog_commands.py. Mutations:
# tests/mutations/mcp_catalog.json.

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from pocketpaw_ee.cloud import catalog
from pocketpaw_ee.cloud._core.commands import Command, Limit, hints, run_command
from pocketpaw_ee.cloud._core.context import RequestContext, ScopeKind
from pocketpaw_ee.cloud._core.errors import ConflictError, Forbidden, NotFound
from pocketpaw_ee.cloud.metering.domain import DailyMeter
from pydantic import BaseModel

from tests.cloud.growth import test_mcp_server as agent_tests
from tests.cloud.growth.test_mcp_server import _handler, _identity, _new_brand

member_w1, admin_w2 = agent_tests.member_w1, agent_tests.admin_w2

LIMIT = Limit(
    meter=DailyMeter.PUBLIC_MCP_EDITS_HOUR, cap=1, window="hour", subject="caller", message="x"
)
CTX = RequestContext(
    user_id="u1",
    workspace_id="w1",
    request_id="t",
    scope=ScopeKind.WORKSPACE,
    started_at=datetime.now(UTC),
)


class Body(BaseModel):
    brand_id: str


class WithWorkspace(BaseModel):
    workspace_id: str


async def _ok(ctx, body):
    return {"brand": body.brand_id}


def _cmd(**over) -> Command:
    base = dict(
        name="demo_tool",
        title="Demo",
        description="Demo.",
        input=Body,
        run=_ok,
        rbac="demo.write",
        effect="write",
        scope="demo:write",
        limit=LIMIT,
        doors=frozenset({"agent", "public"}),
        surface="demo",
        summary=lambda d: "done",
        errors={"NotFound": "Brand not found.", "Forbidden": "No."},
    )
    return Command(**{**base, **over})


# --- declarations ---------------------------------------------------------------


@pytest.mark.parametrize(
    "over",
    [
        {"effect": "external"},
        {"input": WithWorkspace},
        {"scope": None},
        {"limit": None},
        {"description": "x" * 601},
        {"name": "DemoTool"},
    ],
)
def test_forbidden_declarations_are_refused(over):
    with pytest.raises(ValueError):
        _cmd(**over)


def test_allowed_declarations():
    _cmd(effect="external", approval="instinct")
    _cmd(effect="read", limit=None)
    _cmd(scope=None, limit=None, doors=frozenset({"agent"}))


def test_hints_are_explicit():
    def three(effect):
        a = hints(effect)
        return (a.readOnlyHint, a.destructiveHint, a.openWorldHint)

    assert three("read") == (True, False, False)
    assert three("write") == (False, False, False)
    assert three("destructive") == (False, True, False)
    assert three("external") == (False, False, True)


# --- run_command ----------------------------------------------------------------


class _Claims:
    def __init__(self, refusal=None):
        self.calls, self.refusal = [], refusal

    async def __call__(self, limit):
        self.calls.append(limit)
        return self.refusal


async def test_scope_refusal_names_the_scope_and_claims_nothing():
    claims = _Claims()
    out = await run_command(
        _cmd(), CTX, {"brand_id": "b"}, scopes=frozenset({"x"}), limit_check=claims
    )
    assert (out.kind, out.needed_scope) == ("scope", "demo:write")
    assert "demo:write" in out.message and claims.calls == []


async def test_agent_door_skips_the_scope_check():
    out = await run_command(_cmd(), CTX, {"brand_id": "b"})
    assert (out.kind, out.data) == ("ok", {"brand": "b"})


async def test_limit_claimed_exactly_once_after_validation():
    claims = _Claims()
    out = await run_command(
        _cmd(), CTX, {"brand_id": "b"}, scopes=frozenset({"demo:write"}), limit_check=claims
    )
    assert out.kind == "ok" and claims.calls == [LIMIT]

    bad = await run_command(_cmd(), CTX, {}, scopes=frozenset({"demo:write"}), limit_check=claims)
    assert bad.kind == "invalid" and "brand_id" in bad.message
    assert claims.calls == [LIMIT], "a malformed call must not spend quota"


async def test_limit_refusal_stops_the_run():
    ran = []

    async def run(ctx, body):
        ran.append(body)
        return {}

    out = await run_command(_cmd(run=run), CTX, {"brand_id": "b"}, limit_check=_Claims("later"))
    assert (out.kind, out.message, ran) == ("limited", "later", [])


@pytest.mark.parametrize(
    ("exc", "kind", "message"),
    [
        (NotFound("social_profile"), "not_found", "Brand not found."),
        (Forbidden("rbac.denied", "nope"), "denied", "No."),
        (ConflictError("x.busy", "busy"), "error", "Something went wrong. Try again."),
        (RuntimeError("secret detail"), "error", "Something went wrong. Try again."),
    ],
)
async def test_errors_map_to_outcomes(exc, kind, message):
    async def run(ctx, body):
        raise exc

    out = await run_command(_cmd(run=run), CTX, {"brand_id": "b"})
    assert (out.kind, out.message) == (kind, message)
    if kind == "denied":
        assert out.code == "rbac.denied"


# --- Growth commands reach their RBAC action ---------------------------------------

_P, _D, _I = {"prospect_id": "p"}, {"draft_id": "d"}, {"icp_id": "i"}
_MINIMAL_ARGS = {
    "growth_get_today": {},
    "growth_add_reply_cards": {"brand_id": "b", "cards": []},
    "growth_update_watch_list": {"brand_id": "b"},
    "growth_list_prospects": {},
    "growth_get_prospect": _P,
    "growth_list_drafts": {},
    "growth_upsert_prospect": {"domain": "acme.com"},
    "growth_create_draft": {**_P, "channel": "email", "body": "hi"},
    "growth_update_draft": {**_D, "body": "hi"},
    "growth_propose_send": _D,
    "growth_propose_send_batch": {"draft_ids": ["d"]},
    "growth_linkedin_queue": {},
    "growth_list_icps": {},
    "growth_get_icp": _I,
    "growth_create_icp": {"name": "n", "criteria": "c"},
    "growth_preview_icp": _I,
    "growth_update_icp": {**_I, "name": "n"},
    "growth_file_icp_preview": _I,
    "growth_research_prospect": _P,
    "growth_draft_prospect": _P,
    "growth_list_brands": {},
    "growth_create_brand": {"company_name": "c"},
    "growth_analyze_website": {},
    "growth_get_blueprint": {},
    "growth_seed_blueprint": {},
    "growth_save_blueprint_unit": {
        "unit": "brand",
        "fields": {"a": 1},
        "base_version": 0,
        "base_rev": 0,
    },
    "growth_audit": {},
}


def test_every_growth_command_has_minimal_args():
    assert set(_MINIMAL_ARGS) == {c.name for c in catalog.all_commands()}


@pytest.mark.parametrize("cmd", catalog.all_commands(), ids=lambda c: c.name)
async def test_growth_command_runs_its_rbac_action(cmd, monkeypatch):
    from pocketpaw_ee.cloud.growth.social import service

    seen = []

    async def deny(ctx, action):
        seen.append(action)
        raise Forbidden("rbac.denied", "no")

    monkeypatch.setattr(service, "_require_action", deny)
    out = await run_command(cmd, CTX, _MINIMAL_ARGS[cmd.name])
    assert out.kind == "denied" and seen == [cmd.rbac]


# --- agent adapter: one audit row per call ---------------------------------------


async def test_agent_adapter_records_each_call_once(
    mongo_db,
    member_w1,
    admin_w2,
    monkeypatch,
):
    rows = []
    monkeypatch.setattr(
        "pocketpaw_ee.agent.mcp_servers._commands.record_tool_call", lambda **kw: rows.append(kw)
    )
    brand = await _new_brand("w1", "Bakery")
    with _identity("w1", member_w1):
        ok = await _handler("growth_get_today")({"brand_id": brand})
        missing = await _handler("growth_get_today")({"brand_id": "000000000000000000000000"})
    with _identity("w1", admin_w2):
        denied = await _handler("growth_update_watch_list")({"brand_id": brand})

    assert "is_error" not in ok and missing["is_error"] is True
    assert json.loads(denied["content"][0]["text"])["denied"] is True
    assert [(r["tool_name"], r["status"], r["ok"]) for r in rows] == [
        ("growth_get_today", "ok", True),
        ("growth_get_today", "not_found", False),
        ("growth_update_watch_list", "denied", False),
    ]
    assert {r["tool_server"] for r in rows} == {"pocketpaw_growth"}


# --- agent door: a malformed card is rejected alone -------------------------------


def _card(n: str) -> dict:
    return {
        "post_url": f"https://x.com/alice/status/{n}",
        "author": "@alice",
        "gist": "Any tips for onboarding emails?",
        "angle": "We wrote a short guide.",
    }


@pytest.mark.parametrize("bad", ["not a card", {**_card("3"), "author": 5}])
async def test_one_malformed_card_is_rejected_alone(mongo_db, member_w1, bad):
    brand = await _new_brand("w1", "Bakery")
    with _identity("w1", member_w1):
        res = await _handler("growth_add_reply_cards")(
            {"brand_id": brand, "cards": [_card("1"), bad, _card("2")]}
        )
    body = json.loads(res["content"][0]["text"])
    assert body["added"] == 2 and len(body["rejected"]) == 1


# --- CloudError detail: the agent sees it, the public door does not -----------------


async def _busy(ctx, body):
    raise ConflictError("draft.not_editable", "Only a draft can be edited")


async def test_error_outcome_carries_the_cloud_error_detail():
    out = await run_command(_cmd(run=_busy), CTX, {"brand_id": "b"})
    assert out.kind == "error" and out.message == "Something went wrong. Try again."
    assert out.detail == "draft.not_editable: Only a draft can be edited"


async def test_agent_door_quotes_the_cloud_error(monkeypatch):
    from pocketpaw_ee.agent.mcp_servers import _commands

    monkeypatch.setattr(_commands, "record_tool_call", lambda **kw: None)
    with _identity("w1", "u1"):
        res = await _commands.call_command(_cmd(run=_busy), "srv", {"brand_id": "b"})
    assert res["is_error"] is True
    assert res["content"][0]["text"] == (
        "Error: could not run demo_tool: draft.not_editable: Only a draft can be edited"
    )


async def test_public_door_keeps_the_generic_text(monkeypatch):
    from pocketpaw_ee.cloud.public_mcp import server
    from pocketpaw_ee.cloud.public_mcp.auth import PublicMcpContext

    pctx = PublicMcpContext("u1", "w1", "client", frozenset({"demo:write"}))
    monkeypatch.setattr(server, "_context_of", lambda ctx: pctx)

    async def no_limit(ctx, limit):
        return None

    monkeypatch.setattr(server.limits, "claim", no_limit)
    res = await server._command_runner(_cmd(run=_busy))(ctx=None, brand_id="b")
    assert res.isError is True
    assert res.content[0].text == "Something went wrong. Try again."
    assert "not_editable" not in str(res)
