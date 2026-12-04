"""The change stream: catching up from a cursor, and being told to start again."""

from datetime import timedelta

from support.server import Scenario

from ito.settings import store as settings
from ito.settings.models import Settings
from ito.store.database import prune


async def test_catching_up_from_a_cursor(scenario: Scenario) -> None:
    """Catching up from a cursor.

    Changes made while the app wasn't listening are sent first, oldest first, when it follows
    from its last cursor.
    """
    async with scenario.client() as app:
        cursor = (await app.get("/v1/settings")).json()["cursor"]
        for name in ("Mira", "Leo"):
            await app.put("/v1/settings", json={"lead_name": name, "time_zone": "UTC"})
    async with scenario.follow(after=cursor) as changes:
        assert (await changes.next())["value"]["lead_name"] == "Mira"
        assert (await changes.next())["value"]["lead_name"] == "Leo"


async def test_a_cursor_older_than_kept(scenario: Scenario) -> None:
    """A cursor older than the changes kept.

    Changes are kept for 30 days. Following from a cursor before the oldest one kept gets a reset:
    fetch state again and follow from its cursor.
    """
    store, clock = scenario.server.store, scenario.server.clock
    await store.write(settings.save, Settings(lead_name="Mira"))
    clock.advance(timedelta(days=31))
    await store.write(settings.save, Settings(lead_name="Leo"))
    await store.write(prune, clock.now() - timedelta(days=30), 1_000)
    async with scenario.follow(after=0) as changes:
        assert (await changes.next()) == {"kind": "reset", "newest": 2}


async def test_a_cursor_from_another_database(scenario: Scenario) -> None:
    """A cursor from another database.

    A cursor past the newest change can't be followed either, and gets a reset.
    """
    async with scenario.follow(after=99) as changes:
        assert (await changes.next()) == {"kind": "reset", "newest": 0}
