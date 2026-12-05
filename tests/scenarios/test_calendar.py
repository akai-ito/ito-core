"""The calendar: Kumo reads your calendars, plans blocks on its own, and changes events by uid."""

from support.changes import turn_ended
from support.engine import Call, reply
from support.server import Scenario

icloud = {"apple_id": "mira@icloud.example", "app_password": "abcd-efgh-ijkl-mnop"}
standup = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Example//EN
BEGIN:VEVENT
UID:standup-1@example.com
SUMMARY:Halcyon call
DTSTART:20261204T150000Z
DTEND:20261204T153000Z
DTSTAMP:20261201T090000Z
END:VEVENT
END:VCALENDAR
"""


async def test_kumo_plans_around_your_day(scenario: Scenario) -> None:
    """Kumo plans around your day.

    You connect iCloud. Kumo sees a call at three, plans a run before it on its own calendar, and
    is refused a guess that overlaps the call. You move the call to four from the app, by its uid,
    and the Desk shows what's coming up.
    """
    server = scenario.server
    server.calendars.add("home", "standup-1.ics", standup)
    server.engine.next_turn(
        Call(
            tool="plan_block",
            arguments={
                "kind": "plan",
                "title": "Easy run",
                "start": "2026-12-04T12:00:00Z",
                "end": "2026-12-04T12:45:00Z",
                "activity": "training",
                "why": "The training block has a run today",
            },
        ),
        Call(
            tool="plan_block",
            arguments={
                "kind": "guess",
                "title": "Working",
                "start": "2026-12-04T14:00:00Z",
                "end": "2026-12-04T16:00:00Z",
                "activity": "working",
            },
        ),
        *reply("I've put a run in before your call."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.put("/v1/capabilities/icloud", json={"values": icloud})
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Plan today"})
        await changes.until(turn_ended)
        moved = {"start": "2026-12-04T16:00:00Z", "end": "2026-12-04T16:30:00Z"}
        await phone.patch("/v1/calendar/events/standup-1@example.com", json=moved)
        desk = (await phone.get("/v1/desk")).json()
    titles = [event["title"] for event in desk["coming_up"]]
    assert titles == ["Easy run", "Halcyon call"]
    assert "It overlaps Halcyon call" in server.engine.called[1][1]
