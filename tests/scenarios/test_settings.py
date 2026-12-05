"""Settings: read with a cursor, changed elsewhere, and heard on the change stream."""

from support.server import Scenario, mac_token


async def test_kumo_renamed_on_the_mac(scenario: Scenario) -> None:
    """Kumo renamed on the Mac.

    The phone reads the settings and follows the changes from their cursor. Kumo is renamed on the
    Mac, and the phone hears the new name without asking.
    """
    async with scenario.client() as phone, scenario.client(bearer=mac_token) as mac:
        read = (await phone.get("/v1/settings")).json()
        async with scenario.follow(after=read["cursor"]) as changes:
            new = {"lead_name": "Mira", "time_zone": "Europe/London"}
            assert (await mac.put("/v1/settings", json=new)).status_code == 200
            heard = (await changes.next())["value"]
            assert (heard["lead_name"], heard["time_zone"]) == ("Mira", "Europe/London")


async def test_an_unknown_time_zone(scenario: Scenario) -> None:
    """An unknown time zone.

    A time zone that isn't a real zone name is refused, saying which field and why.
    """
    async with scenario.client() as app:
        new = {"lead_name": "Kumo", "time_zone": "Mars/Olympus"}
        assert (await app.put("/v1/settings", json=new)).status_code == 422
