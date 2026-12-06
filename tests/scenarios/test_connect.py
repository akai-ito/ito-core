"""Connecting: discovery, and tokens."""

from support.server import Scenario

from ito.engine.events import AgentAbout, AgentAccount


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


async def test_the_server_says_what_runs_kumo(scenario: Scenario) -> None:
    """The server says what runs Kumo and what's set up.

    Kumo's engine is signed in to a ChatGPT plan. The server says which model Kumo last ran on,
    the plan and only the domain of the account's email; that it can notify you; and that memory
    isn't backed up yet.
    """
    account = AgentAccount(kind="chatgpt", plan="plus", email_domain="northwind.example")
    scenario.server.engine.signed_in = AgentAbout(model="kestrel-1", account=account)
    async with scenario.client() as app:
        server = (await app.get("/v1/server")).json()
    assert server["agent"]["account"]["email_domain"] == "northwind.example"
    assert server["setup"] == {"notifications": True, "memory_backup": False}
