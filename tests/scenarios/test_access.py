"""Full access: Kumo runs without its sandbox from its next turn, and it's noted in Done."""

from support.changes import turn_ended
from support.server import Scenario


async def test_you_give_kumo_full_access(scenario: Scenario) -> None:
    """You give Kumo full access, then take it back.

    After Face ID on the phone, you turn full access on: Done notes it and Kumo's next turn runs
    without its sandbox, told so in what's in mind. You turn it off again.
    """
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        assert (await phone.get("/v1/access")).json()["mode"] == "sandboxed"
        await phone.put("/v1/access", json={"mode": "full"})
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Install ffmpeg"})
        await changes.until(turn_ended)
        await phone.put("/v1/access", json={"mode": "sandboxed"})
        await changes.until(lambda change: change["kind"] == "access")
    context = scenario.server.engine.contexts[-1]
    assert context.full_access
    assert "<access>" in context.in_mind
