"""The Desk: Kumo's line, what waits on you, and what Kumo did, with Undo and That was wrong."""

from datetime import timedelta

from support.changes import is_kind, turn_ended
from support.engine import Call, reply
from support.server import Scenario


async def test_you_answer_a_question_on_the_desk(scenario: Scenario) -> None:
    """You answer a question on the Desk.

    Kumo isn't sure a mail it binned was right, so it puts a question on your Desk and sets its
    line. You open the Desk and answer; Kumo acts on it in the background, the card leaves, and
    Done says what happened.
    """
    engine = scenario.server.engine
    engine.next_turn(
        Call(
            tool="add_card",
            arguments={
                "kind": "question",
                "title": "Binned a Kestrel newsletter",
                "text": "Was binning the Kestrel newsletter right?",
                "options": [{"label": "Yes, bin them"}, {"label": "No, keep them"}],
            },
        ),
        Call(tool="set_desk_line", arguments={"text": "Quiet inbox today.", "mood": "calm"}),
        *reply("I put a question on your Desk."),
    )
    engine.next_work(*reply("Filed future Kestrel newsletters in Newsletters instead."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Tidy my inbox"})
        await changes.until(turn_ended)
        desk = (await phone.get("/v1/desk")).json()
        card = desk["waiting"][0]["id"]
        answered = await phone.post(f"/v1/cards/{card}/answer", json={"option": "No, keep them"})
        assert answered.status_code == 202
        await changes.until(is_kind("done"))
        await phone.get("/v1/desk")


async def test_you_say_something_kumo_did_was_wrong(scenario: Scenario) -> None:
    """You say something Kumo did was wrong.

    Kumo recorded that it archived a mail. You tap That was wrong and say why; Kumo takes it in,
    in the background, and Done says what it'll do differently.
    """
    engine = scenario.server.engine
    engine.next_work(
        Call(
            tool="done",
            arguments={"text": "Archived Clara Voss's reminder", "reason": "It looked automated"},
        ),
        *reply("Archived one reminder."),
    )
    engine.next_work(*reply("I'll keep mail from Clara Voss in the inbox from now on."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await scenario.server.kumo.background.work("Tidy the inbox.")
        done = await changes.until(is_kind("done"))
        entry = done[-1]["value"]["id"]
        said = {"text": "Clara's mails are never automated"}
        assert (await phone.post(f"/v1/done/{entry}/wrong", json=said)).status_code == 200
        await changes.until(lambda change: change["kind"] == "done" and change["key"] != entry)
        await phone.get("/v1/done", params={"day": "2026-12-04"})


async def test_a_question_that_only_matters_until_tonight(scenario: Scenario) -> None:
    """A question that only matters until tonight leaves by itself.

    Kumo asks how you're getting to dinner, until seven. Nobody answers, and at seven it leaves the
    Desk quietly, noted in Done.
    """
    scenario.server.engine.next_turn(
        Call(
            tool="add_card",
            arguments={
                "kind": "question",
                "title": "Getting to dinner",
                "text": "Shall I book a cab to dinner?",
                "options": [{"label": "Yes"}, {"label": "No"}],
                "until": "2026-12-04T19:00:00Z",
            },
        ),
        *reply("One question on your Desk."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Dinner at eight"})
        await changes.until(turn_ended)
        scenario.server.clock.advance(timedelta(hours=10))
        await changes.until(is_kind("card", "delete"))
        await changes.until(is_kind("done"))


async def test_the_desk_shows_the_weather_where_you_are(scenario: Scenario) -> None:
    """The Desk shows the weather where you are.

    The phone says where it roughly is. The server reads the weather there from Open-Meteo, to
    about 10 km, and the Desk carries it; half an hour later it reads it again. When the phone
    stops saying where it is, the weather goes.
    """
    server = scenario.server
    area = {"latitude": 51.5482, "longitude": -0.0613, "name": "Hackney"}
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        here = {"time_zone": "Europe/London", "area": area}
        await phone.put("/v1/devices/phone-1/whereabouts", json=here)
        await changes.until(lambda change: change["kind"] == "ambient")
        desk = (await phone.get("/v1/desk")).json()
        server.weather.temperature, server.weather.code = 11.6, 3
        server.clock.advance(timedelta(minutes=30))
        later = await changes.until(lambda change: change["kind"] == "ambient")
        await phone.put("/v1/devices/phone-1/whereabouts", json={"time_zone": "Europe/London"})
        gone = await changes.until(lambda change: change["kind"] == "ambient")
    assert desk["ambient"]["temperature"] == 9
    assert desk["ambient"]["condition"] == "rain"
    assert desk["ambient"]["place"] == "Hackney"
    assert later[-1]["value"]["temperature"] == 12
    assert gone[-1]["value"] is None
    assert server.weather.asked[0]["latitude"] == "51.5"
