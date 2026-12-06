"""Life: your days, places and what Kumo knows about you, with Kumo's lines on them."""

from typing import Any

from pydantic import JsonValue
from support.changes import turn_ended
from support.server import Scenario

from ito.desk.models import NewDone
from ito.memory.memory import PageEdit
from ito.motion.models import Salience


def visit(at: str, until: str, lat: float, lon: float) -> dict[str, Any]:
    return {
        "arrived_at": at,
        "departed_at": until,
        "latitude": lat,
        "longitude": lon,
        "accuracy": 20,
        "placemark": {"name": "Kestrel Lane", "locality": "Hackney", "country": "United Kingdom"},
    }


async def test_kumo_writes_its_lines_in_life(scenario: Scenario) -> None:
    """Kumo writes its lines in Life.

    Your journal and your visits to Orrin's give Kumo something to say: a line for the fortnight
    and each of its weeks, a line on Orrin's page, an answer to a search, and the short version
    of what it knows about you. Each is written once on the quick model and kept: asking again
    finds it, until what it's written from changes.
    """
    server = scenario.server
    memory, engine = server.kumo.memory, server.engine
    for day, gist, text in (
        ("2026-11-27", "Dinner at Orrin's with Leo", "Dinner at Orrin's with Leo. The fig thing."),
        ("2026-12-02", "A long day at Northwind", "A long day at Northwind."),
    ):
        await memory.write_page(
            f"memory:journal/{day}",
            PageEdit(title=day, gist=gist, markdown=text, note="Journal"),
        )
    await memory.write_page(
        "memory:portrait",
        PageEdit(title="Portrait", markdown="You plan in bursts. You run to think.", note="Start"),
    )
    await memory.write_page(
        "memory:topics/food",
        PageEdit(title="Food", markdown="You love figs. No musicals.", note="Start"),
    )
    engine.next_line(
        {
            "line": "Orrin's with Leo, then a long week at Northwind.",
            "weeks": [
                {"from": "2026-11-30", "line": "Mostly Northwind."},
                {"from": "2026-11-23", "line": "Orrin's with Leo."},
            ],
        }
    )
    engine.next_line({"line": "You come back for the fig thing."})
    engine.next_line({"line": "Orrin's, last Friday, with Leo."})
    engine.next_line(
        {
            "portrait": "You plan in bursts and run to think.",
            "helping": [],
            "tastes": [{"taste": "Figs", "page": "memory:topics/food"}],
        }
    )
    batch = {
        "batch": "b1",
        "time_zone": "Europe/London",
        "visits": [visit("2026-11-27T19:00:00Z", "2026-11-27T22:00:00Z", 51.5480, -0.0610)],
    }
    async with scenario.client() as phone:
        await phone.post("/v1/location/batches", json=batch)
        place = (await phone.get("/v1/places")).json()["places"][0]["id"]
        await phone.patch(f"/v1/places/{place}", json={"name": "Orrin's", "kind": "restaurant"})
        fortnight = {"start": "2026-11-23", "end": "2026-12-04"}
        days = (await phone.get("/v1/life/days", params=fortnight)).json()
        assert days["line"] == "Orrin's with Leo, then a long week at Northwind."
        assert [w["line"] for w in days["weeks"]] == ["Mostly Northwind.", "Orrin's with Leo."]
        again = (await phone.get("/v1/life/days", params=fortnight)).json()
        assert again["line"] == days["line"]
        page = (await phone.get(f"/v1/places/{place}")).json()
        assert page["line"] == "You come back for the fig thing."
        found = (await phone.get("/v1/life/search", params={"query": "Orrin's"})).json()
        assert found["answer"] == "Orrin's, last Friday, with Leo."
        about = (await phone.get("/v1/life/about-you")).json()
        assert about["portrait"]["text"] == "You plan in bursts and run to think."
        assert about["tastes"] == [{"text": "Figs", "address": "memory:topics/food"}]
    assert len(engine.lined) == 4
    assert "Dinner at Orrin's with Leo" in engine.lined[0]


async def test_life_reads_who_what_and_when(scenario: Scenario) -> None:
    """Life's screens read who, what and when.

    With a journal day at Orrin's with Leo, a note about him, a project in motion, a page Kumo
    made, a word in the chat and Kumo's work today: Orrin's page has Leo as company and the
    journal's line, Leo's page has his moments and time together, Going on shows the project as
    a thread with its steps and marks, a search finds the day, the page and the message, and
    Kumo's work splits what it handled from what it cleared.
    """
    server = scenario.server
    kumo = server.kumo
    await kumo.memory.write_page(
        "memory:people/leo",
        PageEdit(
            title="Leo",
            gist="Your running partner",
            circle="running club",
            markdown="Leo runs.",
            note="Leo",
        ),
    )
    await kumo.memory.write_page(
        "memory:journal/2026-11-27",
        PageEdit(
            title="2026-11-27",
            gist="Orrin's with Leo",
            markdown="Dinner at Orrin's with Leo. The fig thing.",
            note="Journal",
        ),
    )
    await kumo.dreams.note("Leo booked the Kestrel half marathon", None, yours=False)
    content: dict[str, JsonValue] = {
        "aim": "A kitchen that works",
        "parts": [
            {"id": "p1", "title": "Shelves", "status": "done"},
            {"id": "p2", "title": "Desk", "status": "planned"},
        ],
        "next": {"text": "The desk comes", "at": "2026-12-10T09:00"},
    }
    normal = Salience.NORMAL
    await kumo.motions.start(
        "project", "Kitchen", "1 of 2 done", normal, content, "Started", thread=None
    )
    guide: dict[str, JsonValue] = {
        "intro": "Figs at Orrin's.",
        "sections": [{"id": "s1", "title": "Orrin's", "items": [{"id": "i1", "title": "Fig"}]}],
    }
    await kumo.made.make("Fig guide", "Where the figs are", guide, None, None, None)
    await kumo.desk.add_done(NewDone(text="Archived the Halcyon newsletter", quiet=True))
    await kumo.desk.add_done(NewDone(text="Moved the dentist to Friday"))
    batch = {
        "batch": "b1",
        "time_zone": "Europe/London",
        "visits": [visit("2026-11-27T19:00:00Z", "2026-11-27T22:00:00Z", 51.5480, -0.0610)],
    }
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Remember the figs"})
        await changes.until(turn_ended)
        await phone.post("/v1/location/batches", json=batch)
        place = (await phone.get("/v1/places")).json()["places"][0]["id"]
        await phone.patch(f"/v1/places/{place}", json={"name": "Orrin's", "kind": "restaurant"})
        page = (await phone.get(f"/v1/places/{place}")).json()
        leo = (await phone.get("/v1/people/leo")).json()
        going = (await phone.get("/v1/life/going-on")).json()
        found = (await phone.get("/v1/life/search", params={"query": "fig"})).json()
        work = (await phone.get("/v1/work")).json()
        heat = await phone.get("/v1/heat", params={"start": "2026-11-27", "end": "2026-11-27"})
    assert [c["name"] for c in page["companions"]] == ["Leo"]
    assert page["moment"]["text"] == "Dinner at Orrin's with Leo. The fig thing."
    assert [m["source"] for m in leo["moments"]] == ["day_note", "journal"]
    assert leo["together"]["days"] == 2
    thread = going["threads"][0]
    assert thread["title"] == "Kitchen"
    assert [s["status"] for s in thread["steps"]] == ["done", "planned"]
    assert thread["marks"][0]["note"] == "Started"
    assert [d["day"] for d in found["days"]] == ["2026-11-27"]
    assert [m["title"] for m in found["made"]] == ["Fig guide"]
    assert [m["message"] for m in found["messages"]] == ["msg-1"]
    assert [d["text"] for d in work["handled"]] == ["Moved the dentist to Friday"]
    assert [d["text"] for d in work["cleared"]] == ["Archived the Halcyon newsletter"]
    assert heat.json()["full"] == 3.0
