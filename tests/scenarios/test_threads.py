"""Threads: replying to a message, threads of your own, news, finding and moving messages."""

import struct
from datetime import timedelta
from typing import Any

from pydantic import JsonValue
from support.engine import Call, reply
from support.server import Scenario

from ito.desk import store as desk_store
from ito.desk.models import NewDone


def turn_ended(change: dict[str, Any]) -> bool:
    return change["kind"] == "turn" and change["value"]["state"] == "ended"


async def test_replying_to_a_message(scenario: Scenario) -> None:
    """Replying to a message.

    Kumo suggests a restaurant in the main chat and you reply to that message: a thread starts
    under it with your message, carrying your first words until Kumo, once it has answered there,
    names it. Kumo's answer is news in the thread. Replying to that answer inside the thread quotes
    it and clears the news; replying to the main chat's message again goes to the same thread.
    """
    engine = scenario.server.engine
    engine.next_turn(*reply("Kiln on Saturday? They do a set menu."))
    engine.next_turn(*reply("Noodles, laab and skewers, about £47 for two."))
    engine.next_line({"title": "Kiln menu"})
    engine.next_turn(*reply("Yes, they take bookings."))
    engine.next_turn(*reply("Saturday at seven it is."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        sent = {"id": "msg-1", "text": "Somewhere for dinner on Saturday?"}
        await phone.post("/v1/messages", json=sent)
        await changes.until(turn_ended)
        suggestion = (await phone.get("/v1/threads/main/messages")).json()["messages"][-1]["id"]
        sent = {"id": "msg-2", "text": "What's on the menu there?", "reply_to": suggestion}
        thread = (await phone.post("/v1/messages", json=sent)).json()["thread"]
        await changes.until(turn_ended)
        await changes.until(
            lambda change: change["kind"] == "thread" and change["value"]["title"] == "Kiln menu"
        )
        answer = (await phone.get(f"/v1/threads/{thread}/messages")).json()["messages"][-1]["id"]
        sent = {"id": "msg-3", "text": "Can we book?", "reply_to": answer}
        quoted = (await phone.post("/v1/messages", json=sent)).json()
        await changes.until(turn_ended)
        sent = {"id": "msg-4", "text": "Saturday at seven, then", "reply_to": suggestion}
        again = (await phone.post("/v1/messages", json=sent)).json()
        await changes.until(turn_ended)
        listed = (await phone.get("/v1/threads")).json()["threads"]
    assert quoted["quotes"]["message"] == answer
    assert again["thread"] == thread
    assert listed[1]["anchor"] == suggestion
    assert listed[1]["news"]["text"] == "Saturday at seven it is."


async def test_a_thread_of_your_own_about_something_kumo_did(scenario: Scenario) -> None:
    """A thread of your own, about something Kumo did.

    You start a new thread with a message about an entry in your Done list. The thread carries
    your first words, as Kumo couldn't name it this time; your message names the entry, and Kumo
    is told what the entry says. A reply to it, even asking for a new thread, goes to that thread.
    """
    engine = scenario.server.engine
    engine.next_turn(*reply("I'll leave Halcyon's newsletters in your inbox from now on."))
    new = NewDone(text="Archived the Halcyon newsletter")
    await scenario.server.store.write(desk_store.add_done, "d_1", new)
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        sent = {
            "id": "msg-1",
            "text": "Please keep those newsletters",
            "new_thread": True,
            "done": "d_1",
        }
        message = (await phone.post("/v1/messages", json=sent)).json()
        await changes.until(turn_ended)
        both = {**sent, "id": "msg-2", "reply_to": "msg-1"}
        replied = (await phone.post("/v1/messages", json=both)).json()
        await changes.until(turn_ended)
    assert message["thread"] != "main"
    assert message["done"] == "d_1"
    assert "Archived the Halcyon newsletter" in engine.started[-1][1][0]
    assert replied["thread"] == message["thread"]


async def test_a_threads_news_its_line_and_its_name(scenario: Scenario) -> None:
    """A thread's news, its line and its name.

    In a thread you started, Kumo answers and says where it stands as the thread's line. Its
    answer is news until you've seen it. You rename the thread and mark it done; a message there
    opens it again.
    """
    engine = scenario.server.engine
    engine.next_turn(
        Call(tool="update_thread", arguments={"result": "Leaning towards Northwind"}),
        *reply("Northwind pays more; Kestrel is closer."),
    )
    engine.next_turn(*reply("Noted."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        thread = (await phone.post("/v1/threads", json={"title": "Job offers"})).json()["id"]
        sent = {"id": "msg-1", "thread": thread, "text": "Compare the two offers"}
        await phone.post("/v1/messages", json=sent)
        await changes.until(turn_ended)
        seen = (await phone.post(f"/v1/threads/{thread}/seen")).json()
        await phone.patch(f"/v1/threads/{thread}", json={"title": "Northwind or Kestrel"})
        done = (await phone.patch(f"/v1/threads/{thread}", json={"state": "done"})).json()
        sent = {"id": "msg-2", "thread": thread, "text": "Northwind it is"}
        await phone.post("/v1/messages", json=sent)
        await changes.until(turn_ended)
        listed = (await phone.get("/v1/threads")).json()["threads"]
    assert seen["result"] == "Leaning towards Northwind"
    assert seen["news"] is None
    assert done["state"] == "done"
    assert listed[1]["state"] == "open"
    assert listed[1]["title"] == "Northwind or Kestrel"


async def test_finding_a_thread(scenario: Scenario) -> None:
    """Finding a thread.

    Open threads come first, then done ones a page at a time, newest first. Words find a thread by
    its name, its line or what was said in it.
    """
    clock = scenario.server.clock
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        ids: list[str] = []
        for title in ("Kiln menu", "Flat insurance", "V&A guide"):
            clock.advance(timedelta(minutes=1))
            ids.append((await phone.post("/v1/threads", json={"title": title})).json()["id"])
        sent = {"id": "msg-1", "thread": ids[0], "text": "Ask about the dumplings"}
        await phone.post("/v1/messages", json=sent)
        await changes.until(turn_ended)
        for done in ids[:2]:
            await phone.patch(f"/v1/threads/{done}", json={"state": "done"})
        first = (await phone.get("/v1/threads", params={"limit": 1})).json()
        last = first["threads"][-1]["id"]
        rest = (await phone.get("/v1/threads", params={"limit": 1, "before": last})).json()
        named = (await phone.get("/v1/threads", params={"query": "insurance"})).json()
        said = (await phone.get("/v1/threads", params={"query": "dumplings"})).json()
        both = (await phone.get("/v1/threads", params={"query": "dumplings insurance"})).json()
    assert [t["title"] for t in first["threads"]] == ["Kumo", "V&A guide", "Flat insurance"]
    assert first["more"]
    assert [t["title"] for t in rest["threads"]] == ["Kiln menu"]
    assert not rest["more"]
    assert [t["title"] for t in named["threads"]] == ["Flat insurance"]
    assert [t["title"] for t in said["threads"]] == ["Kiln menu"]
    assert both["threads"] == []


async def test_moving_a_message(scenario: Scenario) -> None:
    """Moving a message.

    A message you sent in the main chat belongs in a thread: you move it there, and back again.
    Kumo hears of the move with its next turn in the thread. A message a thread hangs from stays
    in the main chat.
    """
    engine = scenario.server.engine
    engine.next_turn(*reply("Light layers; it rains in March."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        thread = (await phone.post("/v1/threads", json={"title": "Lisbon in March"})).json()["id"]
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "What to pack for Lisbon?"})
        await changes.until(turn_ended)
        moved = (await phone.post("/v1/messages/msg-1/move", json={"thread": thread})).json()
        await changes.until(lambda change: change["kind"] == "message")
        sent = {"id": "msg-2", "thread": thread, "text": "And shoes?"}
        await phone.post("/v1/messages", json=sent)
        await changes.until(turn_ended)
        back = (await phone.post("/v1/messages/msg-1/move", json={})).json()
        await changes.until(lambda change: change["kind"] == "message")
        sent = {"id": "msg-3", "text": "Thanks", "reply_to": "msg-1"}
        await phone.post("/v1/messages", json=sent)
        await changes.until(turn_ended)
        anchored = await phone.post("/v1/messages/msg-1/move", json={"thread": thread})
        missing = await phone.post("/v1/messages/msg-9/move", json={"thread": thread})
    assert moved["thread"] == thread
    assert "What to pack for Lisbon?" in engine.contexts[1].now
    assert back["thread"] == "main"
    assert anchored.status_code == 409
    assert missing.status_code == 404


async def test_a_threads_line_in_the_chat_its_count_picture_and_page(scenario: Scenario) -> None:
    """A thread's line in the chat, its count, its picture and its page.

    Kumo moves a subject to a thread of its own, which sits after the latest message in the main
    chat. You send a photo there, which becomes its picture, and Kumo makes a page in it. Each
    message, yours and Kumo's, counts. You mark it done, saying who and when; replying opens it.
    """
    engine = scenario.server.engine
    content: dict[str, JsonValue] = {
        "intro": "Two hours at the Northwind Gallery.",
        "sections": [
            {"id": "s1", "title": "Ground floor", "items": [{"id": "i1", "title": "Hall"}]}
        ],
    }
    engine.next_turn(*reply("Sure."))
    engine.next_turn(Call(tool="start_thread", arguments={"title": "Gallery visit"}))
    engine.next_turn(*reply("Here's a plan."))
    engine.next_turn(
        Call(
            tool="make_made_page",
            arguments={"title": "Gallery guide", "summary": "Two hours", "content": content},
        ),
        *reply("Here's your guide."),
    )
    photo = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 4, 3) + b"0" * 48
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Morning!"})
        await changes.until(turn_ended)
        await phone.post("/v1/messages", json={"id": "msg-2", "text": "Plan the gallery visit"})
        await changes.until(turn_ended)
        side = await changes.until(turn_ended)
        thread = side[-1]["value"]["thread"]
        headers = {"Content-Type": "image/png"}
        params = {"name": "hall.png"}
        await phone.put("/v1/attachments/photo-1", params=params, content=photo, headers=headers)
        sent = {"id": "msg-3", "thread": thread, "text": "This one", "attachments": ["photo-1"]}
        await phone.post("/v1/messages", json=sent)
        await changes.until(turn_ended)
        done = (await phone.patch(f"/v1/threads/{thread}", json={"state": "done"})).json()
        sent = {"id": "msg-4", "thread": thread, "text": "One more thing"}
        await phone.post("/v1/messages", json=sent)
        await changes.until(turn_ended)
        listed = (await phone.get("/v1/threads")).json()["threads"]
    assert done["done"]["by"] == "you"
    assert listed[1]["by"] == "kumo"
    assert listed[1]["position"] == 4
    assert listed[1]["picture"] == "photo-1"
    assert listed[1]["page"] is True
    assert listed[1]["done"] is None
    assert listed[1]["replies"] == 6
