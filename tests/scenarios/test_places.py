"""Places: where you've been, from your phone, gathered into places you name and correct."""

from typing import Any

from support.changes import is_kind, turn_ended
from support.engine import Call, reply
from support.server import Scenario

from ito.memory.memory import PageEdit


def visit(at: str, until: str, lat: float, lon: float, accuracy: float = 20) -> dict[str, Any]:
    return {
        "arrived_at": at,
        "departed_at": until,
        "latitude": lat,
        "longitude": lon,
        "accuracy": accuracy,
        "placemark": {"name": "Kestrel Lane", "locality": "Hackney", "country": "United Kingdom"},
    }


async def test_your_phone_sends_a_day_and_you_set_home(scenario: Scenario) -> None:
    """Your phone sends a day, and you set home.

    The phone sends its points, one of them GPS noise, and two visits: home in the morning, a
    café nearby later. You mark the first place your one home and name the café; the day reads
    as a thread of places, and a jumpy point was left out.
    """
    samples = [
        {"at": "2026-12-04T08:00:00Z", "latitude": 51.5450, "longitude": -0.0550, "accuracy": 10},
        {"at": "2026-12-04T08:00:30Z", "latitude": 51.9000, "longitude": -0.0550, "accuracy": 10},
        {"at": "2026-12-04T08:10:00Z", "latitude": 51.5460, "longitude": -0.0560, "accuracy": 900},
    ]
    batch = {
        "batch": "b1",
        "time_zone": "Europe/London",
        "samples": samples,
        "visits": [
            visit("2026-12-04T07:00:00Z", "2026-12-04T09:00:00Z", 51.5450, -0.0550),
            visit("2026-12-04T09:20:00Z", "2026-12-04T10:30:00Z", 51.5480, -0.0610),
        ],
    }
    async with scenario.client() as phone:
        sent = (await phone.post("/v1/location/batches", json=batch)).json()
        assert sent["dropped"] == 2
        again = (await phone.post("/v1/location/batches", json=batch)).json()
        assert again["repeated"] is True
        places = (await phone.get("/v1/places")).json()["places"]
        home, cafe = places[0]["id"], places[1]["id"]
        await phone.patch(f"/v1/places/{home}", json={"home": True, "name": "Home"})
        await phone.patch(f"/v1/places/{cafe}", json={"name": "Orrin's", "kind": "cafe"})
        await phone.get("/v1/days/2026-12-04")
        await phone.get("/v1/location")


async def test_kumo_settles_a_visit_that_could_be_two_places(scenario: Scenario) -> None:
    """Kumo settles a visit that could be one of two places.

    Two places sit next door to each other. A visit's circle covers both, so it's one of them;
    Kumo settles it from what it knows. You say another visit was the wrong place, and it moves.
    """
    first = {
        "batch": "b1",
        "visits": [
            visit("2026-12-04T07:00:00Z", "2026-12-04T08:00:00Z", 51.5450, -0.0550),
            visit("2026-12-04T08:30:00Z", "2026-12-04T09:00:00Z", 51.5460, -0.0565),
        ],
    }
    blurry = {
        "batch": "b2",
        "visits": [visit("2026-12-04T12:00:00Z", "2026-12-04T13:00:00Z", 51.5455, -0.0557, 150)],
    }
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/location/batches", json=first)
        await phone.post("/v1/location/batches", json=blurry)
        unsure = (await changes.until(lambda c: c["kind"] == "visit" and c["value"]["candidates"]))[
            -1
        ]
        chosen = unsure["value"]["candidates"][1]
        scenario.server.engine.next_turn(
            Call(tool="settle_visit", arguments={"visit": unsure["key"], "place": chosen}),
            *reply("Lunch was at the second place."),
        )
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Lunch was great"})
        await changes.until(turn_ended)
        await phone.patch("/v1/visits/v_1", json={"name": "The gym"})
        await changes.until(is_kind("visit"))
    assert "settle_visit" in scenario.server.engine.contexts[-1].in_mind


async def test_people_and_life_read_what_kumo_keeps(scenario: Scenario) -> None:
    """People and Life read what Kumo keeps.

    With a People page for Leo, People shows him in his circle, and Life shows what Kumo
    understands about you.
    """
    memory = scenario.server.kumo.memory
    await memory.write_page(
        "memory:people/leo",
        PageEdit(
            title="Leo",
            gist="Your running partner",
            circle="running club",
            markdown="Leo runs.",
            note="Leo",
        ),
    )
    await memory.write_page(
        "memory:portrait",
        PageEdit(title="Portrait", markdown="You run and build things.", note="Start"),
    )
    async with scenario.client() as phone:
        people = (await phone.get("/v1/people")).json()
        assert people["circles"][0]["name"] == "running club"
        await phone.get("/v1/people/leo")
        await phone.get("/v1/life/about-you")
        await phone.get("/v1/life/going-on")


async def test_you_split_a_place_that_was_two(scenario: Scenario) -> None:
    """You split a place that was really two.

    Your mornings at home and your evenings at the restaurant next door gathered into one place.
    You split the evenings off as Fig & Ash: those visits move to it, nothing is lost, and the
    next evening there goes to Fig & Ash by itself.
    """
    day = {
        "batch": "b1",
        "visits": [
            visit("2026-12-04T07:00:00Z", "2026-12-04T08:00:00Z", 51.5450, -0.0550),
            visit("2026-12-04T18:00:00Z", "2026-12-04T19:00:00Z", 51.5454, -0.0557),
            visit("2026-12-04T20:00:00Z", "2026-12-04T21:00:00Z", 51.5454, -0.0557),
        ],
    }
    later = {
        "batch": "b2",
        "visits": [visit("2026-12-05T18:00:00Z", "2026-12-05T19:00:00Z", 51.5454, -0.0557)],
    }
    async with scenario.client() as phone:
        await phone.post("/v1/location/batches", json=day)
        places = (await phone.get("/v1/places")).json()["places"]
        assert len(places) == 1
        both = places[0]["id"]
        page = (await phone.get(f"/v1/places/{both}")).json()
        evenings = [v["id"] for v in page["visits"] if v["arrived_at"] >= "2026-12-04T18"]
        split = {"visits": evenings, "name": "Fig & Ash", "kind": "restaurant"}
        done = (await phone.post(f"/v1/places/{both}/split", json=split)).json()
        assert done["place"]["visits"] == 1
        assert done["split"]["visits"] == len(evenings)
        everything = {"visits": [v["id"] for v in page["visits"]]}
        refused = await phone.post(f"/v1/places/{both}/split", json=everything)
        assert refused.status_code == 422
        await phone.post("/v1/location/batches", json=later)
        fig = (await phone.get(f"/v1/places/{done['split']['id']}")).json()
        assert fig["place"]["visits"] == len(evenings) + 1


async def test_a_visit_was_next_door(scenario: Scenario) -> None:
    """A visit was next door.

    An evening landed on home, but you were at the restaurant next door. In Wrong place? you say
    it was next door: it moves to a new place at its own spot. The phone's map guesses Fig & Ash;
    you name it so, and the guess goes.
    """
    day = {
        "batch": "b1",
        "visits": [
            visit("2026-12-04T07:00:00Z", "2026-12-04T08:00:00Z", 51.5450, -0.0550),
            visit("2026-12-04T19:00:00Z", "2026-12-04T21:00:00Z", 51.5452, -0.0554),
        ],
    }
    async with scenario.client() as phone:
        await phone.post("/v1/location/batches", json=day)
        home = (await phone.get("/v1/places")).json()["places"][0]["id"]
        page = (await phone.get(f"/v1/places/{home}")).json()
        evening = next(v["id"] for v in page["visits"] if v["arrived_at"] >= "2026-12-04T19")
        moved = (await phone.patch(f"/v1/visits/{evening}", json={})).json()
        assert moved["place"] != home
        guess = {"name": "Fig & Ash", "category": "Restaurant", "metres": 6}
        guessed = (await phone.put(f"/v1/places/{moved['place']}/guess", json=guess)).json()
        assert guessed["guess"]["name"] == "Fig & Ash"
        named = await phone.patch(f"/v1/places/{moved['place']}", json={"name": "Fig & Ash"})
        assert named.json()["guess"] is None
        again = (await phone.put(f"/v1/places/{moved['place']}/guess", json=guess)).json()
        assert again["guess"] is None
