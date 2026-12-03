# tests/cloud/test_sites_bell_read_sync.py — a Sites item's read state is the
# truth and the OS bell follows it. Reading a lead (one, or "read all") or a
# concierge conversation (PATCH unread_for_owner=0, or an owner reply) marks the
# matching bell rows read for every recipient and emits NotificationRead per row.
# The reverse is single-row only: marking one bell row read marks its item read;
# ``clear_all`` stays bell-only. Conversation changes also emit
# ``paw_bar.conversation.updated`` for the inbox. Real services, mongomock +
# a tmp SQLite PawBarStore.
from __future__ import annotations

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud._core.realtime.events import NotificationRead
from pocketpaw_ee.cloud.leads import service as leads_service
from pocketpaw_ee.cloud.models.lead import Lead as LeadDoc
from pocketpaw_ee.cloud.notifications import service as notifications_service
from pocketpaw_ee.cloud.notifications.domain import NotificationSource
from pocketpaw_ee.paw_bar.notify import NOTIFY_SOURCE_TYPE, NOTIFY_SPEND_CAP_SOURCE_TYPE

from pocketpaw.paw_bar.store import PawBarStore
from tests.cloud.test_paw_bar_takeover import _REF, _build_app, _site, _widget

pytestmark = pytest.mark.usefixtures("mongo_db")

WS = "ws-1"
SITE_ID = "6d4a1f2b3c8e9a0f1b2c3d4e"


async def _lead() -> str:
    res = await LeadDoc.get_pymongo_collection().insert_one(
        {
            "workspace": WS,
            "site_id": SITE_ID,
            "form_type": "lead",
            "properties": {},
            "source": {"form_type": "lead", "site_id": SITE_ID},
            "read_at": None,
        }
    )
    return str(res.inserted_id)


async def _bell(source_type: str, source_id: str, recipients=("u1", "u2")):
    return await notifications_service.create_many(
        workspace_id=WS,
        recipients=list(recipients),
        kind="k",
        title="t",
        source=NotificationSource(type=source_type, id=source_id, room_id=SITE_ID),
        deliver_external=False,
    )


async def _unread(user: str) -> set[str]:
    return {n.id for n in await notifications_service.list_for_user(user, unread=True)}


def _read_ids(bus) -> set[str]:
    return {e.data["id"] for e in bus.events if isinstance(e, NotificationRead)}


def _conv_events(bus) -> list[dict]:
    return [e.data for e in bus.events if e.type == "paw_bar.conversation.updated"]


# --- leads -> bell ---------------------------------------------------------


async def test_reading_a_lead_clears_its_bell_rows_for_everyone(recording_bus):
    lead, other = await _lead(), await _lead()
    rows = await _bell("lead", lead)
    keep = await _bell("lead", other)
    recording_bus.events.clear()

    await leads_service.update_lead(WS, SITE_ID, lead, read=True)

    assert {r.id for r in rows}.isdisjoint(await _unread("u1") | await _unread("u2"))
    assert {r.id for r in keep} <= await _unread("u1") | await _unread("u2")
    reads = [e.data for e in recording_bus.events if isinstance(e, NotificationRead)]
    assert sorted((d["id"], d["user_id"]) for d in reads) == sorted(
        (r.id, r.recipient_id) for r in rows
    )


async def test_mark_all_read_clears_bell_rows_of_updated_leads(recording_bus):
    a, b = await _lead(), await _lead()
    rows = await _bell("lead", a) + await _bell("lead", b)
    foreign = await _bell("lead", "not-a-lead-here")
    recording_bus.events.clear()

    assert await leads_service.mark_all_read(WS, SITE_ID) == 2

    assert _read_ids(recording_bus) == {r.id for r in rows}
    assert {r.id for r in foreign} <= await _unread("u1") | await _unread("u2")


# --- bell -> items (single row only) ---------------------------------------


async def test_marking_a_lead_bell_row_read_marks_the_lead_read():
    lead = await _lead()
    rows = await _bell("lead", lead)
    assert await notifications_service.mark_read(rows[0].id, rows[0].recipient_id)
    doc = await LeadDoc.get(lead)
    assert doc.read_at is not None
    # The lead is read for everyone now, so the other recipient's row follows.
    assert rows[1].id not in await _unread(rows[1].recipient_id)


async def test_clear_all_does_not_touch_leads():
    lead = await _lead()
    await _bell("lead", lead)
    await notifications_service.clear_all("u1")
    assert (await LeadDoc.get(lead)).read_at is None


# --- conversations ---------------------------------------------------------


@pytest_asyncio.fixture
async def rig(mongo_db, tmp_path, monkeypatch):
    store = PawBarStore(tmp_path / "sync.db")
    app = _build_app(store, monkeypatch, role="admin")
    monkeypatch.setattr("pocketpaw_ee.api.get_paw_bar_store", lambda: store)
    site = await _site()
    widget = await store.create_widget(_widget())
    await store.upsert_conversation_on_visitor_turn(widget.id, _REF, WS)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c, store, site, widget


async def test_patch_unread_zero_clears_conversation_bell(rig, recording_bus):
    c, store, site, widget = rig
    rows = await _bell(NOTIFY_SOURCE_TYPE, f"{widget.id}:{_REF}")
    cap = await _bell(NOTIFY_SPEND_CAP_SOURCE_TYPE, "pocket-1:2026-12-03")
    recording_bus.events.clear()

    res = await c.patch(
        f"/paw-bar/admin/site/{site.id}/conversations/{_REF}", json={"unread_for_owner": 0}
    )
    assert res.status_code == 200
    assert _read_ids(recording_bus) == {r.id for r in rows}
    assert {r.id for r in cap} <= await _unread("u1") | await _unread("u2")
    [evt] = _conv_events(recording_bus)
    assert evt["workspace_id"] == WS and evt["widget_id"] == widget.id
    assert evt["customer_ref"] == _REF and evt["unread_for_owner"] == 0
    assert "last_message_at" in evt and evt["conversation_id"]


async def test_owner_reply_clears_conversation_bell(rig, recording_bus):
    c, store, site, widget = rig
    rows = await _bell(NOTIFY_SOURCE_TYPE, f"{widget.id}:{_REF}")
    recording_bus.events.clear()
    res = await c.post(
        f"/paw-bar/admin/site/{site.id}/conversations/{_REF}/reply", json={"text": "hi"}
    )
    assert res.status_code == 200
    assert _read_ids(recording_bus) == {r.id for r in rows}
    [evt] = _conv_events(recording_bus)
    assert evt["unread_for_owner"] == 0 and evt["last_message_at"]


async def test_marking_a_conversation_bell_row_read_clears_unread(rig):
    _c, store, _site_doc, widget = rig
    rows = await _bell(NOTIFY_SOURCE_TYPE, f"{widget.id}:{_REF}")
    assert (await store.get_conversation(widget.id, _REF, WS)).unread_for_owner == 1
    assert await notifications_service.mark_read(rows[0].id, rows[0].recipient_id)
    assert (await store.get_conversation(widget.id, _REF, WS)).unread_for_owner == 0


async def test_visitor_turn_emits_conversation_updated(recording_bus):
    from pocketpaw_ee.paw_bar import notify

    class _Conv:
        id = "c1"
        widget_id = "w1"
        customer_ref = _REF
        unread_for_owner = 3
        last_visitor_at = "2026-12-03T10:00:00"
        last_owner_at = ""

    await notify.emit_conversation_updated(WS, _Conv())
    [evt] = _conv_events(recording_bus)
    assert evt == {
        "workspace_id": WS,
        "widget_id": "w1",
        "customer_ref": _REF,
        "conversation_id": "c1",
        "unread_for_owner": 3,
        "last_message_at": "2026-12-03T10:00:00",
    }


async def test_conversation_updated_reaches_workspace_members_only():
    from pocketpaw_ee.cloud._core.realtime.audience import AudienceResolver
    from pocketpaw_ee.cloud._core.realtime.events import PawBarConversationUpdated

    async def ws_members(wid: str) -> list[str]:
        return {"ws-1": ["a", "b"]}.get(wid, [])

    r = AudienceResolver(workspace_members=ws_members)
    ev = PawBarConversationUpdated(data={"workspace_id": "ws-1", "widget_id": "w1"})
    assert set(await r.audience(ev)) == {"a", "b"}
    assert await r.audience(PawBarConversationUpdated(data={"widget_id": "w1"})) == []
