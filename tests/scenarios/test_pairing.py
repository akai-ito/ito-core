"""Pairing: Ito on a new phone pairs with the server from the QR code ito pair shows."""

from datetime import timedelta

from support.server import Scenario

from ito.http import pairing


async def test_your_phone_pairs_with_the_server(scenario: Scenario) -> None:
    """Your phone pairs with the server.

    ito pair shows a code; the phone sends it with its name and gets its own token, which works
    at once. The same code again is refused, and so is one that ran out. A few wrong codes in a
    row and the server asks the phone to wait.
    """
    server = scenario.server
    await server.store.write(pairing.offer, "7F3K92QD")
    await server.store.write(pairing.offer, "HJKM4567")
    async with scenario.client(bearer=None) as phone:
        sent = {"code": "7F3K-92QD", "device_name": "Mira's iPhone"}
        token = (await phone.post("/v1/pair", json=sent)).json()["token"]
        again = await phone.post("/v1/pair", json=sent)
        assert again.status_code == 401
        server.clock.advance(timedelta(minutes=6))
        late = await phone.post("/v1/pair", json={"code": "HJKM-4567", "device_name": "iPad"})
        assert late.status_code == 401
        for _ in range(4):
            await phone.post("/v1/pair", json={"code": "2222-2222", "device_name": "Guess"})
        slowed = await phone.post("/v1/pair", json={"code": "2222-2222", "device_name": "Guess"})
        assert slowed.status_code == 429
    async with scenario.client(bearer=token) as paired:
        assert (await paired.get("/v1/server")).status_code == 200
