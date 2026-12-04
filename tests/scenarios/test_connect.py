"""Connecting: discovery, and tokens."""

from support.server import Scenario


async def test_discovery(scenario: Scenario) -> None:
    """Discovery.

    Before it sends a token, an app asks which protocol versions the server speaks.
    """
    async with scenario.client(bearer=None) as app:
        assert (await app.get("/.well-known/ito")).status_code == 200


async def test_no_token(scenario: Scenario) -> None:
    """No token.

    A request without a token is refused, with a problem saying how to get one.
    """
    async with scenario.client(bearer=None) as app:
        assert (await app.get("/v1/server")).status_code == 401


async def test_a_wrong_token_then_the_right_one(scenario: Scenario) -> None:
    """A wrong token, then the right one.

    A mistyped token is refused; the right one is let in and learns what the server is.
    """
    async with scenario.client(bearer="ito_example_mistyped_token_000000000000000") as app:
        assert (await app.get("/v1/server")).status_code == 401
    async with scenario.client() as app:
        assert (await app.get("/v1/server")).status_code == 200
