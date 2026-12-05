"""Notifications: plain text through Apple, at the level you chose for each kind."""

import asyncio
from typing import Any

from support.changes import turn_ended
from support.engine import Call, Hold, reply
from support.server import Scenario

device = {"token": "a1b2c3d4e5f60718293a4b5c6d7e8f90", "environment": "sandbox"}


async def received(scenario: Scenario, count: int) -> list[dict[str, Any]]:
    apple = scenario.server.apple
    async with asyncio.timeout(2):
        while len(apple.received) < count:
            apple.arrived.clear()
            await apple.arrived.wait()
    return apple.received


async def test_kumo_s_reply_reaches_your_phone(scenario: Scenario) -> None:
    """Kumo's reply reaches your phone.

    Your phone registers for notifications. Kumo replies while Ito is closed, and the reply's
    first line arrives as a plain notification.
    """
    scenario.server.engine.next_turn(*reply("**Booked.** Table for two at eight."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.put("/v1/devices/phone-1", json=device)
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Book dinner"})
        await changes.until(turn_ended)
    sent = (await received(scenario, 1))[0]
    assert sent["body"]["aps"]["alert"] == {
        "title": "Kumo",
        "body": "Booked. Table for two at eight.",
    }
    assert sent["body"]["aps"]["interruption-level"] == "active"
    assert sent["body"]["ito"]["kind"] == "reply"


async def test_an_urgent_message_breaks_through_focus(scenario: Scenario) -> None:
    """An urgent message breaks through Focus.

    In the background, Kumo finds your train is cancelled and marks its message urgent: it arrives
    time-sensitive. Mail Kumo sends is set to off, so nothing else comes.
    """
    scenario.server.engine.next_work(
        Call(tool="post", arguments={"text": "Your 18:10 is cancelled.", "urgent": True}),
        *reply("Told them the train is cancelled."),
    )
    async with scenario.client() as phone:
        await phone.put("/v1/devices/phone-1", json=device)
        settings = (await phone.get("/v1/settings")).json()["settings"]
        settings["notifications"]["mail_sent"] = "off"
        await phone.put("/v1/settings", json=settings)
        await scenario.server.kumo.background.work("Check the trains.")
    sent = (await received(scenario, 1))[0]
    assert sent["body"]["aps"]["interruption-level"] == "time-sensitive"
    assert sent["body"]["ito"]["kind"] == "post"


async def test_asks_can_be_turned_off(scenario: Scenario) -> None:
    """Asks can be turned off.

    You turn notifications for Kumo's questions off. Kumo asks you something: nothing arrives.
    """
    scenario.server.engine.next_turn(Hold(), *reply("Ok."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.put("/v1/devices/phone-1", json=device)
        settings = (await phone.get("/v1/settings")).json()["settings"]
        settings["notifications"]["asks"] = "off"
        await phone.put("/v1/settings", json=settings)
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Plan Saturday"})
        await changes.until(lambda change: change["kind"] == "turn")
        asking = asyncio.create_task(
            scenario.server.conversation.ask("main", "Morning or afternoon?", ["Morning"])
        )
        await changes.until(lambda change: change["kind"] == "ask")
        await phone.post("/v1/messages", json={"id": "msg-2", "text": "Morning"})
        await asking
        scenario.server.engine.release()
        await changes.until(turn_ended)
    await asyncio.sleep(0.1)
    kinds = [push["body"]["ito"]["kind"] for push in scenario.server.apple.received]
    assert "ask" not in kinds
