"""Kumo's tools, called as Codex calls them (over MCP): asking you, and moving a subject out."""

import asyncio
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
