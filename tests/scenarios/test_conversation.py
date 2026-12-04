"""Talking with Kumo: replies, notes and steps, steering, stopping, retrying and side threads."""

from typing import Any

from support.engine import Delay, Hold, reply
from support.server import Scenario

from ito.engine.events import (
    Failed,
    MessageKind,
    Progress,
    StepEnded,
    StepKind,
    StepStarted,
    Text,
    TextEnded,
    TextStarted,
)


def turn_ended(change: dict[str, Any]) -> bool:
    return change["kind"] == "turn" and change["value"]["state"] == "ended"


async def test_kumo_replies(scenario: Scenario) -> None:
    """Kumo replies.

    You ask about your week. Kumo says it's checking, reads the calendar as a step, and streams
    its reply in pieces; the turn ends completed.
    """
    scenario.server.engine.next_turn(
        Progress(label="Checking your calendar"),
        TextStarted(kind=MessageKind.NOTE),
        Text(text="Let me look at your week."),
        TextEnded(),
        StepStarted(key="c1", kind=StepKind.TOOL, title="Read your calendar"),
        StepEnded(key="c1"),
        TextStarted(kind=MessageKind.REPLY),
        Text(text="You're free on Tuesday "),
        Delay(ms=100),
        Text(text="after three."),
        TextEnded(),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        sent = {"id": "msg-1", "text": "Am I free this week?"}
        assert (await phone.post("/v1/messages", json=sent)).status_code == 202
        taken = await changes.until(turn_ended)
    assert taken[-1]["value"]["outcome"] == "completed"


async def test_a_message_while_kumo_works(scenario: Scenario) -> None:
    """A message while Kumo works.

    While Kumo is writing, you add something. It joins the running turn instead of waiting, and
    the turn ends having taken both messages.
    """
    engine = scenario.server.engine
    engine.next_turn(TextStarted(kind=MessageKind.REPLY), Text(text="Reading your mail"), Hold())
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Check my mail"})
        await changes.until(
            lambda change: (
                change.get("op") == "put"
                and change["kind"] == "message"
                and change["value"]["role"] == "kumo"
            )
        )
        await phone.post("/v1/messages", json={"id": "msg-2", "text": "Also Halcyon's"})
        engine.release()
        taken = await changes.until(turn_ended)
    assert taken[-1]["value"]["inputs"] == ["msg-1", "msg-2"]


async def test_stopping_kumo(scenario: Scenario) -> None:
    """Stopping Kumo.

    Halfway through a reply you press Stop. The turn ends stopped, and so does the reply, with
    what it had written so far.
    """
    scenario.server.engine.next_turn(
        TextStarted(kind=MessageKind.REPLY), Text(text="Here's a long plan: first"), Hold()
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Plan my week"})
        await changes.until(lambda change: change.get("op") == "append")
        turn = (await phone.get("/v1/threads/main/messages")).json()["turns"][0]["id"]
        assert (await phone.post(f"/v1/turns/{turn}/stop")).status_code == 200
        taken = await changes.until(turn_ended)
    assert taken[-1]["value"]["outcome"] == "stopped"


async def test_trying_again_after_a_failure(scenario: Scenario) -> None:
    """Trying again after a failure.

    The engine fails before answering, so the turn ends failed with the reason. Trying again
    starts a new turn on the same message, which completes.
    """
    engine = scenario.server.engine
    engine.next_turn(Failed(error="The model didn't answer."))
    engine.next_turn(*reply("Here it is."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Summarise my day"})
        failed = (await changes.until(turn_ended))[-1]["value"]
        assert failed["outcome"] == "failed"
        assert (await phone.post(f"/v1/turns/{failed['id']}/retry")).status_code == 202
        taken = await changes.until(turn_ended)
    assert taken[-1]["value"]["outcome"] == "completed"


async def test_catching_up_mid_reply(scenario: Scenario) -> None:
    """Catching up mid-reply.

    The phone wasn't listening while Kumo started writing. Following from its cursor, it gets the
    reply so far first, then the rest as it's written.
    """
    engine = scenario.server.engine
    engine.next_turn(
        TextStarted(kind=MessageKind.REPLY),
        Text(text="Your Tuesday "),
        Hold(),
        Delay(ms=100),
        Text(text="is clear."),
        TextEnded(),
    )
    async with scenario.client() as phone:
        cursor = (await phone.get("/v1/threads/main/messages")).json()["cursor"]
        async with scenario.follow(after=cursor) as watching:
            await phone.post("/v1/messages", json={"id": "msg-1", "text": "How's Tuesday?"})
            await watching.until(
                lambda change: change["kind"] == "message" and change["value"]["role"] == "kumo"
            )
    async with scenario.follow(after=cursor) as changes:
        await changes.until(lambda change: change.get("op") == "append")
        engine.release()
        taken = await changes.until(turn_ended)
    assert taken[-1]["value"]["outcome"] == "completed"


async def test_a_side_thread(scenario: Scenario) -> None:
    """A side thread.

    You start a side thread for one subject and talk there; Kumo answers in it, the threads list
    shows it, and you mark it done.
    """
    async with scenario.client() as phone:
        thread = (await phone.post("/v1/threads", json={"title": "Job offers"})).json()
        sent = {"id": "msg-1", "thread": thread["id"], "text": "Compare the two offers"}
        await phone.post("/v1/messages", json=sent)
        async with scenario.follow(after=0) as changes:
            await changes.until(turn_ended)
        listed = (await phone.get("/v1/threads")).json()["threads"]
        assert [t["title"] for t in listed] == ["Kumo", "Job offers"]
        done = await phone.patch(f"/v1/threads/{thread['id']}", json={"state": "done"})
        assert done.json()["state"] == "done"


async def test_sending_the_same_message_twice(scenario: Scenario) -> None:
    """Sending the same message twice.

    The app retries a send it isn't sure arrived. The same id is the same message: nothing new
    is stored and no second turn starts.
    """
    async with scenario.client() as phone:
        message = {"id": "msg-1", "text": "Remind me about the dentist"}
        first = (await phone.post("/v1/messages", json=message)).json()
        again = (await phone.post("/v1/messages", json=message)).json()
        assert again["id"] == first["id"]
        async with scenario.follow(after=0) as changes:
            await changes.until(turn_ended)
        page = (await phone.get("/v1/threads/main/messages")).json()
    assert len(page["turns"]) == 1
    assert [m["role"] for m in page["messages"]] == ["you", "kumo"]
