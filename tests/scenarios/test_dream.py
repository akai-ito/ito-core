"""The dream: each night Kumo looks back, puts things in order and leaves a short record."""

from datetime import timedelta

from support.changes import is_kind
from support.engine import Call, reply
from support.server import Scenario

device = {"token": "a1b2c3d4e5f60718293a4b5c6d7e8f90", "environment": "sandbox"}


async def test_kumo_dreams_at_night(scenario: Scenario) -> None:
    """Kumo dreams at night.

    During the day Kumo notes a moment for the journal. At four in the morning it dreams: it reads
    back, writes the journal (the app weaves its steps), and leaves a headline with a few lines.
    A line points at the Done entry its change made. Your phone gets the headline when it's done;
    a second dream that night doesn't happen.
    """
    engine = scenario.server.engine
    engine.next_turn(
        Call(tool="note_day", arguments={"text": "Leo ran his first sub-two half"}),
        *reply("What a day for Leo!"),
    )
    engine.next_work(
        Call(
            tool="journal",
            arguments={
                "day": "2026-12-04",
                "text": "Leo ran his first sub-two half and we celebrated with noodles.",
                "gist": "Leo's first sub-two",
                "note": "The day's journal",
            },
        ),
        Call(tool="done", arguments={"text": "Moved Saturday's run to the morning"}),
        Call(
            tool="record_dream",
            arguments={
                "headline": "A proud day for Leo",
                "lines": [
                    {
                        "group": "saved",
                        "text": "Wrote Friday's journal",
                        "page": "memory:journal/2026-12-04",
                    },
                    {"group": "planned", "text": "Saturday's run is first thing", "done": "d_1"},
                ],
            },
        ),
        *reply("Dreamt."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.put("/v1/devices/phone-1", json=device)
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Leo did it! Sub two!"})
        await changes.until(is_kind("turn"))
        await changes.until(
            lambda change: change["kind"] == "turn" and change["value"]["state"] == "ended"
        )
        scenario.server.clock.advance(timedelta(hours=19))
        ended = await changes.until(
            lambda change: change["kind"] == "dream" and change["value"]["ended_at"] is not None
        )
        await phone.get("/v1/dream")
        scenario.server.clock.advance(timedelta(minutes=30))
    dream = ended[-1]["value"]
    assert dream["headline"] == "A proud day for Leo"
    assert dream["lines"][1]["done"] == "d_1"
    assert [step["text"] for step in dream["steps"]] == [
        "Reading back over the day",
        "Writing the journal for 2026-12-04",
    ]
    assert len(engine.worked) == 1
