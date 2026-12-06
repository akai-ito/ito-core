"""Things in motion and Made pages: what unfolds over weeks, and rich answers kept current."""

from typing import Any

from pydantic import JsonValue
from support.changes import is_kind, turn_ended
from support.engine import Call, reply
from support.server import Scenario

errand: dict[str, JsonValue] = {
    "about": "Find a scuba centre for this weekend",
    "status": "Asked four centres",
    "timeline": [{"id": "e1", "at": "2026-12-04", "text": "Asked four centres"}],
    "todo": [
        {"id": "t1", "text": "Hear back from Halcyon Divers", "done": False},
        {"id": "t2", "text": "Pick one and book", "done": False},
    ],
}


async def test_kumo_keeps_an_errand_in_motion(scenario: Scenario) -> None:
    """Kumo keeps an errand in motion.

    You ask Kumo to find a scuba centre for the weekend. It starts a thing in motion with what's
    to do; you tick one item off on your phone, and Kumo later marks the booking done. The thing
    points back at the message that started it, and What changed lists both changes, newest
    first, each with the message Kumo was answering.
    """
    engine = scenario.server.engine
    engine.next_turn(
        Call(
            tool="start_motion",
            arguments={
                "kind": "other",
                "title": "Scuba this weekend",
                "summary": "Asked four centres; waiting to hear back",
                "salience": "normal",
                "content": errand,
                "note": "They asked me to find a centre",
            },
        ),
        *reply("I've asked four centres."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Find me scuba this weekend"})
        started = await changes.until(is_kind("motion"))
        await changes.until(turn_ended)
        thing = started[-1]["key"]
        tap = {"list": "todo", "item": "t1", "done": True}
        await phone.put(f"/v1/motion/{thing}/state", json=tap)
        engine.next_turn(
            Call(
                tool="change_motion",
                arguments={
                    "thing": thing,
                    "version": 1,
                    "changes": [{"set": "t2", "fields": {"done": True}}],
                    "note": "Booked Halcyon Divers",
                },
            ),
            *reply("Booked Halcyon Divers for Saturday."),
        )
        await phone.post("/v1/messages", json={"id": "msg-2", "text": "Halcyon replied, book it"})
        await changes.until(turn_ended)
        detail: dict[str, Any] = (await phone.get(f"/v1/motion/{thing}")).json()
        chat = (await phone.get("/v1/threads/main/messages")).json()["messages"]
    assert detail["content"]["todo"][1]["done"] is True
    assert detail["state"] == {"todo": {"t1": {"done": True}}}
    said = {m["id"]: m["position"] for m in chat}
    assert detail["motion"]["position"] == said["msg-1"]
    assert [(c["version"], c["note"], c["position"]) for c in detail["changes"]] == [
        (2, "Booked Halcyon Divers", said["msg-2"]),
        (1, "They asked me to find a centre", said["msg-1"]),
    ]


async def test_kumo_makes_a_page_you_tick(scenario: Scenario) -> None:
    """Kumo makes a page you come back to.

    Kumo makes a gallery guide as a Made page, from the message that asked for it. A cover
    without where it came from is refused. You tick off a room as you go, and the page keeps when
    you ticked it.
    """
    content: dict[str, JsonValue] = {
        "intro": "Two hours at the Northwind Gallery.",
        "sections": [
            {
                "id": "s1",
                "title": "Ground floor",
                "items": [{"id": "i1", "title": "The Kestrel room"}],
            }
        ],
    }
    engine = scenario.server.engine
    guide: dict[str, JsonValue] = {"title": "Gallery guide", "summary": "Two hours"}
    guide["content"] = content
    nameless: dict[str, JsonValue] = {**guide, "cover": {"attachment": "a_1", "alt": "A room"}}
    engine.next_turn(
        Call(tool="make_made_page", arguments=nameless),
        Call(tool="make_made_page", arguments=guide),
        *reply("Here's your guide."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Guide me round Northwind"})
        made = await changes.until(is_kind("made"))
        await changes.until(turn_ended)
        page = made[-1]["key"]
        await phone.put(f"/v1/made/{page}/state", json={"item": "i1", "done": True})
        detail = (await phone.get(f"/v1/made/{page}")).json()
        chat = (await phone.get("/v1/threads/main/messages")).json()["messages"]
    assert "source_url" in engine.called[0][1]
    assert detail["ticks"] == {"i1": True}
    assert detail["ticked_at"] == {"i1": "2026-12-04T09:00:00.000Z"}
    assert detail["made"]["position"] == next(m["position"] for m in chat if m["id"] == "msg-1")
