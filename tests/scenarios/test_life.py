"""Life: your days, places and what Kumo knows about you, with Kumo's lines on them."""

from typing import Any

from support.server import Scenario

from ito.memory.memory import PageEdit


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
