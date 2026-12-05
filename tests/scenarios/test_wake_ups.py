"""Wake-ups: Kumo sets a time to look at something, and when it comes due it looks, then acts."""

from datetime import timedelta

from pydantic import JsonValue
from support.changes import is_kind, turn_ended
from support.engine import Call, reply
from support.server import Scenario

follow_up: dict[str, JsonValue] = {
    "title": "Ask how the technical went",
    "what": "Ask how the Halcyon technical went and note what to work on",
    "why": "They were nervous about the system design part.",
    "asked": False,
    "source": {"kind": "chat", "title": "Halcyon technical on Friday"},
    "at": "2026-12-04T17:00:00Z",
}


async def test_kumo_wakes_up_and_messages_you(scenario: Scenario) -> None:
    """Kumo wakes up and messages you.

    You mention your technical interview ends at five. Kumo sets a wake-up for then, quietly. When
    it comes due, Kumo looks in the background, messages you in the main chat, and Done says so;
    the one-off wake-up is gone.
    """
    engine = scenario.server.engine
    engine.next_turn(Call(tool="set_wake_up", arguments=follow_up), *reply("Good luck at four!"))
    engine.next_work(
        Call(tool="post", arguments={"text": "How did the technical go?"}),
        *reply("Asked how the Halcyon technical went."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post(
            "/v1/messages", json={"id": "msg-1", "text": "Halcyon technical at four, ends at five"}
        )
        await changes.until(turn_ended)
        await phone.get("/v1/wake-ups")
        scenario.server.clock.advance(timedelta(hours=8))
        await changes.until(is_kind("wake_up", "delete"))
        await phone.get("/v1/done")
    post = [m for m in scenario.server.engine.called if m[0] == "post"]
    assert post, "Kumo messaged you"


async def test_you_move_skip_and_cancel_a_wake_up(scenario: Scenario) -> None:
    """You move, skip and cancel a wake-up.

    Kumo has an evening look at tomorrow, every weekday. You move it later, skip tomorrow's, then
    cancel it altogether.
    """
    evening: dict[str, JsonValue] = {
        "title": "Look at tomorrow",
        "what": "Look at tomorrow's calendar and say what to prepare",
        "why": "They asked for an evening heads-up on weekdays.",
        "asked": True,
        "source": {"kind": "chat", "title": "Evening heads-up"},
        "repeat": {"days": ["mon", "tue", "wed", "thu", "fri"], "time": "20:00"},
    }
    scenario.server.engine.next_turn(Call(tool="set_wake_up", arguments=evening), *reply("Done."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Heads-up each weekday eve"})
        await changes.until(turn_ended)
        listed = (await phone.get("/v1/wake-ups")).json()["wake_ups"]
        wake_up = listed[0]["id"]
        later = {"repeat": {"days": ["mon", "tue", "wed", "thu", "fri"], "time": "21:00"}}
        moved = await phone.patch(f"/v1/wake-ups/{wake_up}", json=later)
        assert moved.json()["at"] == "2026-12-04T21:00:00.000Z"
        skipped = await phone.post(f"/v1/wake-ups/{wake_up}/skip")
        assert skipped.json()["wake_up"]["at"] == "2026-12-07T21:00:00.000Z"
        assert (await phone.delete(f"/v1/wake-ups/{wake_up}")).status_code == 204
        await changes.until(is_kind("wake_up", "delete"))


async def test_a_wake_up_kumo_moves_when_now_is_wrong(scenario: Scenario) -> None:
    """Kumo moves a wake-up when now is the wrong time.

    The event a wake-up was for has moved to tomorrow. When it comes due, Kumo moves it instead of
    messaging, and Done says where to.
    """
    scenario.server.engine.next_turn(Call(tool="set_wake_up", arguments=follow_up), *reply("Ok."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Technical ends at five"})
        await changes.until(turn_ended)
        wake_up = (await phone.get("/v1/wake-ups")).json()["wake_ups"][0]["id"]
        scenario.server.engine.next_work(
            Call(
                tool="move_wake_up",
                arguments={"wake_up": wake_up, "at": "2026-12-05T17:00:00Z"},
            ),
            *reply("The technical moved to Saturday, so I'll ask then."),
        )
        scenario.server.clock.advance(timedelta(hours=8))
        moved = await changes.until(is_kind("done"))
    assert moved[-1]["value"]["text"] == "Moved “Ask how the technical went” to Sat 5 Dec, 17:00"


async def test_a_second_wake_up_for_the_same_thing_is_refused(scenario: Scenario) -> None:
    """A second wake-up for the same thing is refused.

    Kumo already has one titled for the technical; setting another with the same title points it
    at the first instead.
    """
    engine = scenario.server.engine
    engine.next_turn(
        Call(tool="set_wake_up", arguments=follow_up),
        Call(tool="set_wake_up", arguments={**follow_up, "at": "2026-12-04T18:00:00Z"}),
        *reply("Set."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Remind me after"})
        await changes.until(turn_ended)
        assert len((await phone.get("/v1/wake-ups")).json()["wake_ups"]) == 1
    refused = engine.called[1][1]
    assert "You already have “Ask how the technical went”" in refused
