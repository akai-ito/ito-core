"""Capabilities: processes of their own that Kumo calls, which ask in the chat before acting."""

import asyncio
import sys
from pathlib import Path

from mcp.client.client import Client
from support.changes import is_kind, turn_ended
from support.engine import Call, Hold, reply
from support.server import Scenario

echo = Path(__file__).parents[1] / "support" / "echo.py"


async def test_kumo_calls_a_capability_that_asks_first(scenario: Scenario) -> None:
    """Kumo calls a capability that asks first.

    A capability runs as its own process. Kumo calls it; for the operation that needs their OK,
    it asks in the chat, and acts only on their yes.
    """
    host = scenario.server.kumo.host
    await host.launch("echo", [sys.executable, str(echo)], {})
    engine = scenario.server.engine
    engine.next_turn(
        Call(
            tool="capability_call",
            arguments={"capability": "echo", "operation": "echo", "params": {"text": "hi"}},
        ),
        Hold(),
        *reply("Done."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Echo hi"})
        await changes.until(is_kind("step"))
        caller = scenario.server.tools("main")
        async with Client(caller) as tools:
            shouting = asyncio.create_task(
                tools.call_tool(
                    "capability_call",
                    {"capability": "echo", "operation": "shout", "params": {"text": "hello"}},
                )
            )
            await changes.until(is_kind("ask"))
            await phone.post("/v1/messages", json={"id": "msg-2", "text": "Shout"})
            shouted = await shouting
        engine.release()
        await changes.until(turn_ended)
    assert "HELLO" in str(shouted.content)
    assert "echo: hi" in engine.called[0][1]
    await host.stop("echo")
