"""Health: alive, and ready to work."""

from support.server import Scenario


async def test_live_and_ready(scenario: Scenario) -> None:
    """Alive and ready.

    Liveness needs no token and no database; readiness proves a write gets through the database
    thread, and says how far behind the event loop has been.
    """
    async with scenario.client(bearer=None) as app:
        assert (await app.get("/v1/health/live")).status_code == 200
        assert (await app.get("/v1/health/ready")).status_code == 200
