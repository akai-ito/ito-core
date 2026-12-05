"""Shares: what you share from your phone lands in the thread it belongs to, or a new one."""

from support.changes import turn_ended
from support.engine import reply
from support.server import Scenario


async def test_kumo_places_what_you_share(scenario: Scenario) -> None:
    """Kumo places what you share.

    You share a restaurant's menu from your phone. Kumo sees no thread it belongs to, so it starts
    one named for it, and the share becomes your message there, which Kumo answers.
    """
    engine = scenario.server.engine
    engine.next_work(*reply("Kiln menu"))
    engine.next_turn(*reply("Their lunch set looks good: the laab and the noodles."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        shared = await phone.post(
            "/v1/shares", json={"id": "share-1", "text": "Kiln's lunch menu, worth a look?"}
        )
        assert shared.json()["state"] == "sorting"
        placed = await changes.until(lambda c: c["kind"] == "share" and c["value"]["thread"])
        await changes.until(turn_ended)
        await phone.get("/v1/shares/share-1")
    assert placed[-1]["value"]["thread"] != "main"
    assert any(change["kind"] == "thread" for change in placed)
