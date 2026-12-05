"""Kumo's tools, called as Codex calls them (over MCP): asking you, and moving a subject out."""

import asyncio
import struct
from collections.abc import Callable
from typing import Any

from mcp.client.client import Client
from support.engine import Hold, reply
from support.server import Scenario

from ito.engine.events import MessageKind, Text, TextEnded, TextStarted


def turn_ended(change: dict[str, Any]) -> bool:
    return change["kind"] == "turn" and change["value"]["state"] == "ended"


def is_kind(kind: str) -> Callable[[dict[str, Any]], bool]:
    return lambda change: change["kind"] == kind


async def test_kumo_asks_you(scenario: Scenario) -> None:
    """Kumo asks you.

    Kumo needs one thing only you know, so it asks, with options to tap. Whatever you send next in
    the thread is the answer; Kumo carries on with it.
    """
    engine = scenario.server.engine
    engine.next_turn(
        TextStarted(kind=MessageKind.NOTE),
        Text(text="One question first."),
        TextEnded(),
        Hold(),
        *reply("Booked for Tuesday."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Book the dentist"})
        await changes.until(
            lambda change: (
                change.get("op") == "put"
                and change["kind"] == "message"
                and change["value"].get("outcome") == "completed"
            )
        )
        async with Client(scenario.server.tools("main")) as tools:
            asking = asyncio.create_task(
                tools.call_tool(
                    "ask", {"question": "Which day suits you?", "options": ["Tuesday", "Wednesday"]}
                )
            )
            await changes.until(is_kind("ask"))
            await phone.post("/v1/messages", json={"id": "msg-2", "text": "Tuesday"})
            answered = await asking
        assert "Tuesday" in str(answered.content)
        await changes.until(
            lambda change: change["kind"] == "ask" and change["value"]["state"] == "answered"
        )
        engine.release()
        await changes.until(turn_ended)


async def test_kumo_moves_a_subject_to_a_side_thread(scenario: Scenario) -> None:
    """Kumo moves a subject to a side thread.

    You ask about something that deserves its own thread. Kumo starts one: your message moves
    there, the main chat's turn ends quietly, and the side thread answers.
    """
    engine = scenario.server.engine
    engine.next_turn(Hold())
    engine.next_turn(*reply("Here's how the two offers compare."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Compare my two offers"})
        await changes.until(is_kind("turn"))
        async with Client(scenario.server.tools("main")) as tools:
            moved = await tools.call_tool("start_thread", {"title": "Job offers"})
        assert "Job offers" in str(moved.content)
        await changes.until(turn_ended)
        side = await changes.until(turn_ended)
    assert side[-1]["value"]["thread"] != "main"


async def test_kumo_asks_for_your_approval(scenario: Scenario) -> None:
    """Kumo asks for your approval.

    Before sending a mail Kumo shows you the draft and the picture that would go with it, with
    the option that goes ahead marked and a line under each. You tap Send; Kumo carries on.
    """
    engine = scenario.server.engine
    engine.next_turn(Hold(), *reply("Sent."))
    photo = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 4, 3) + b"0" * 48
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        params, headers = {"name": "plan.png"}, {"Content-Type": "image/png"}
        await phone.put("/v1/attachments/pic-1", params=params, content=photo, headers=headers)
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Mail Clara the plan"})
        await changes.until(is_kind("turn"))
        options = [
            {"label": "Send", "description": "To Clara Voss, now", "acts": True},
            {"label": "Not yet"},
        ]
        arguments = {
            "question": "Send this to Clara?",
            "options": options,
            "preview": "Hi Clara,\n\nHere's the plan for Saturday.",
            "attachments": ["pic-1"],
            "allows_text": False,
        }
        async with Client(scenario.server.tools("main")) as tools:
            asking = asyncio.create_task(tools.call_tool("ask", arguments))
            asked = await changes.until(is_kind("ask"))
            await phone.post("/v1/messages", json={"id": "msg-2", "text": "Send"})
            answered = await asking
        engine.release()
        await changes.until(turn_ended)
    ask = asked[-1]["value"]
    assert ask["options"][0] == {"label": "Send", "description": "To Clara Voss, now", "acts": True}
    assert ask["attachments"][0]["width"] == 4
    assert not ask["allows_text"]
    assert "Send" in str(answered.content)
