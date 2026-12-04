"""Settings: read with a cursor, changed, and heard on the change stream."""

from support.server import Scenario


async def test_renaming_the_lead(scenario: Scenario) -> None:
    """Renaming the lead.

    The app reads the settings with a cursor and follows the changes from it. A new name for Kumo
    arrives as a put of the settings, and reading again shows it.
    """
    async with scenario.client() as app:
        read = (await app.get("/v1/settings")).json()
        async with scenario.follow(after=read["cursor"]) as changes:
            new = {"lead_name": "Mira", "time_zone": "Europe/London"}
            assert (await app.put("/v1/settings", json=new)).status_code == 200
            assert (await changes.next())["value"] == new
        assert (await app.get("/v1/settings")).json()["settings"] == new


async def test_an_unknown_time_zone(scenario: Scenario) -> None:
    """An unknown time zone.

    A time zone that isn't a real zone name is refused, saying which field and why.
    """
    async with scenario.client() as app:
        new = {"lead_name": "Kumo", "time_zone": "Mars/Olympus"}
        assert (await app.put("/v1/settings", json=new)).status_code == 422
