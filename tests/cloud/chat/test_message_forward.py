"""Forwarding a message and the reply_to membership check.

``POST /chat/messages/{id}/forward`` copies a room message into 1..10 target
rooms through the normal send path: the caller is the sender, content and
attachments are copied, mentions / reply_to / thread are dropped, and the copy
carries ``forwardedFrom`` (source id + the original author's name, which a
forward of a forward keeps). Every membership check runs before anything is
written. A reply whose parent sits in a room the caller is not in is refused.
Thread history carries the reply quote of a reply inside the thread.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from beanie import PydanticObjectId
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pocketpaw_ee.cloud._core.http import add_error_handler
from pocketpaw_ee.cloud._core.realtime.events import MessageNew
from pocketpaw_ee.cloud.chat import message_service
from pocketpaw_ee.cloud.chat.router import router as chat_router
from pocketpaw_ee.cloud.chat.schemas import SendMessageRequest
from pocketpaw_ee.cloud.license import require_license
from pocketpaw_ee.cloud.models.group import Group as _GroupDoc
from pocketpaw_ee.cloud.models.message import Message as _MessageDoc
from pocketpaw_ee.cloud.models.user import User as _UserDoc
from pocketpaw_ee.cloud.models.user import WorkspaceMembership
from pocketpaw_ee.cloud.shared.deps import current_user_id
from pocketpaw_ee.cloud.shared.errors import Forbidden

pytestmark = pytest.mark.usefixtures("mongo_db")

ATTACHMENTS = [
    {"type": "image", "url": "/api/v1/media/a.png", "name": "a.png", "meta": {"mime": "image/png"}}
]


async def _user(email: str, full_name: str) -> str:
    u = _UserDoc(
        email=email,
        hashed_password="x",
        full_name=full_name,
        workspaces=[WorkspaceMembership(workspace="w1", role="member")],
    )
    await u.insert()
    return str(u.id)


async def _room(members: list[str], type_: str = "private") -> str:
    g = _GroupDoc(workspace="w1", name="R", type=type_, owner=members[0], members=members)
    await g.insert()
    return str(g.id)


async def _msg(room: str, sender: str, **kw) -> str:
    m = _MessageDoc(context_type="group", group=room, sender=sender, sender_type="user", **kw)
    await m.insert()
    return str(m.id)


class _Caller:
    id = ""


@pytest_asyncio.fixture
async def caller():
    return _Caller()


@pytest_asyncio.fixture
async def client(mongo_db, caller):  # noqa: ARG001
    app = FastAPI()
    add_error_handler(app)
    app.include_router(chat_router, prefix="/api/v1")
    app.dependency_overrides[require_license] = lambda: None
    app.dependency_overrides[current_user_id] = lambda: caller.id
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        yield c


@pytest_asyncio.fixture
async def people():
    return {
        "alice": await _user("alice@x.test", "Alice"),
        "bob": await _user("bob@x.test", "Bob"),
        "carol": await _user("carol@x.test", "Carol"),
    }


def _forward(client: AsyncClient, message_id: str, group_ids: list[str]):
    return client.post(f"/api/v1/chat/messages/{message_id}/forward", json={"group_ids": group_ids})


async def test_forward_to_two_rooms_copies_as_caller(client, caller, people, recording_bus):
    alice, bob = people["alice"], people["bob"]
    source_room = await _room([bob, alice])
    parent = await _msg(source_room, bob, content="parent")
    source = await _msg(
        source_room,
        bob,
        content="look at this",
        attachments=ATTACHMENTS,
        mentions=[{"type": "user", "id": alice, "display_name": "@alice"}],
        reply_to=parent,
        thread_id=parent,
    )
    t1 = await _room([alice, bob])
    t2 = await _room([alice, people["carol"]])
    caller.id = alice

    r = await _forward(client, source, [t1, t2])

    assert r.status_code == 200, r.text
    msgs = r.json()["messages"]
    assert [m["group"] for m in msgs] == [t1, t2]
    for m in msgs:
        assert m["sender"] == alice
        assert m["senderType"] == "user"
        assert m["content"] == "look at this"
        assert m["attachments"] == ATTACHMENTS
        assert m["forwardedFrom"] == {"id": source, "senderName": "Bob"}
        assert m["mentions"] == []
        assert m["replyTo"] is None
        assert m["threadId"] is None

    rows = await _MessageDoc.find({"forwarded_from": source}).to_list()
    assert sorted(r.group for r in rows) == sorted([t1, t2])
    assert all(r.forwarded_from_name == "Bob" for r in rows)
    new_groups = [e.data["group_id"] for e in recording_bus.events if isinstance(e, MessageNew)]
    assert new_groups == [t1, t2]


async def test_forward_of_forward_keeps_original_author(client, caller, people):
    alice, bob, carol = people["alice"], people["bob"], people["carol"]
    source_room = await _room([bob, alice])
    source = await _msg(source_room, bob, content="orig")
    t1 = await _room([alice, carol])
    t2 = await _room([carol])
    caller.id = alice
    first = (await _forward(client, source, [t1])).json()["messages"][0]

    caller.id = carol
    r = await _forward(client, first["_id"], [t2])

    assert r.status_code == 200, r.text
    assert r.json()["messages"][0]["forwardedFrom"] == {"id": first["_id"], "senderName": "Bob"}


async def test_forward_403_when_not_member_of_source(client, caller, people, recording_bus):
    alice, bob = people["alice"], people["bob"]
    source = await _msg(await _room([bob]), bob, content="secret")
    target = await _room([alice])
    caller.id = alice

    r = await _forward(client, source, [target])

    assert r.status_code == 403
    assert await _MessageDoc.find({"forwarded_from": source}).count() == 0
    assert not [e for e in recording_bus.events if isinstance(e, MessageNew)]


async def test_forward_403_when_any_target_not_member_writes_nothing(
    client, caller, people, recording_bus
):
    alice, bob = people["alice"], people["bob"]
    source = await _msg(await _room([alice, bob]), bob, content="hi")
    ok = await _room([alice])
    not_mine = await _room([bob])
    caller.id = alice

    r = await _forward(client, source, [ok, not_mine])

    assert r.status_code == 403
    assert await _MessageDoc.find({"forwarded_from": source}).count() == 0
    assert not [e for e in recording_bus.events if isinstance(e, MessageNew)]


async def test_forward_404_for_missing_or_deleted_source(client, caller, people):
    alice = people["alice"]
    room = await _room([alice])
    deleted = await _msg(room, alice, content="gone", deleted=True)
    caller.id = alice

    assert (await _forward(client, str(PydanticObjectId()), [room])).status_code == 404
    assert (await _forward(client, deleted, [room])).status_code == 404


@pytest.mark.parametrize("count", [0, 11])
async def test_forward_422_for_bad_target_count(client, caller, people, count):
    alice = people["alice"]
    source = await _msg(await _room([alice]), alice, content="hi")
    caller.id = alice

    r = await _forward(client, source, [str(PydanticObjectId()) for _ in range(count)])

    assert r.status_code == 422


async def test_history_carries_forwarded_from(client, caller, people):
    alice, bob = people["alice"], people["bob"]
    source = await _msg(await _room([alice, bob]), bob, content="fwd me")
    target = await _room([alice])
    await _msg(target, alice, content="plain")
    caller.id = alice
    await _forward(client, source, [target])

    r = await client.get(f"/api/v1/chat/groups/{target}/messages")

    by_content = {m["content"]: m["forwardedFrom"] for m in r.json()["items"]}
    assert by_content == {"plain": None, "fwd me": {"id": source, "senderName": "Bob"}}


async def test_reply_to_message_in_foreign_room_is_403(people):
    alice, bob = people["alice"], people["bob"]
    foreign = await _msg(await _room([bob]), bob, content="private")
    dm = await _room([alice, bob], "dm")

    with pytest.raises(Forbidden):
        await message_service.send_message(
            dm, alice, SendMessageRequest(content="peek", reply_to=foreign)
        )

    assert await _MessageDoc.find({"reply_to": foreign}).count() == 0


async def test_cross_room_reply_allowed_when_member_of_parent_room(people):
    alice, bob = people["alice"], people["bob"]
    parent = await _msg(await _room([alice, bob]), bob, content="in the group")
    dm = await _room([alice, bob], "dm")

    wire = await message_service.send_message(
        dm, alice, SendMessageRequest(content="privately", reply_to=parent)
    )

    assert wire["replyTo"] == parent
    assert wire["replyPreview"]["id"] == parent
    assert wire["forwardedFrom"] is None


async def test_thread_history_carries_reply_preview(client, caller, people):
    alice, bob = people["alice"], people["bob"]
    room = await _room([alice, bob])
    root = await _msg(room, alice, content="root")
    first = await _msg(room, bob, content="first", thread_id=root)
    await _msg(room, alice, content="answer", thread_id=root, reply_to=first)
    caller.id = alice

    r = await client.get(f"/api/v1/chat/groups/{room}/threads/{root}/messages")

    previews = {m["content"]: m.get("replyPreview") for m in r.json()["items"]}
    assert previews["answer"]["id"] == first
    assert previews["answer"]["group"] == room
    assert previews["first"] is None
