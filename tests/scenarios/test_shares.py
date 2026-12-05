"""Shares: what you share from your phone lands in the thread it belongs to, or a new one."""

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Route
from support.changes import turn_ended
from support.engine import reply
from support.server import Scenario, on_a_port

page = """<html><head><title>Kiln | Soho</title>
<meta property="og:title" content="Kiln, Soho">
<meta name="description" content="Thai grill: small plates, cooked over wood.">
<meta property="og:site_name" content="Kiln">
</head><body>Menu</body></html>"""


async def _menu(_: Request) -> HTMLResponse:
    return HTMLResponse(page)


site = Starlette(routes=[Route("/menu", _menu)])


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
            "/v1/shares", json={"id": "share-1", "note": "Kiln's lunch menu, worth a look?"}
        )
        assert shared.json()["state"] == "sorting"
        placed = await changes.until(lambda c: c["kind"] == "share" and c["value"]["thread"])
        await changes.until(turn_ended)
        await phone.get("/v1/shares/share-1")
    assert placed[-1]["value"]["thread"] != "main"
    assert any(change["kind"] == "thread" for change in placed)


async def test_a_link_you_share_with_a_passage_and_a_note(scenario: Scenario) -> None:
    """A link you share, with a passage and a note.

    You share a restaurant's page with a line you selected and a note. Your message says only
    your note; what you shared rides with it, the link as a card with what the page says of
    itself. Kumo is told all of it.
    """
    engine = scenario.server.engine
    engine.next_work(*reply("Kiln menu"))
    engine.next_turn(*reply("Saturday lunch, then?"))
    async with on_a_port(site) as address:
        url = f"{address}/menu"
        scenario.transcript.hide(url, "{site}/menu")
        given = {
            "id": "share-1",
            "url": url,
            "text": "Wood-fired, open till late.",
            "note": "For Saturday?",
        }
        async with scenario.follow(after=0) as changes, scenario.client() as phone:
            await phone.post("/v1/shares", json=given)
            placed = await changes.until(lambda c: c["kind"] == "share" and c["value"]["thread"])
            await changes.until(turn_ended)
    message = next(c["value"] for c in placed if c["kind"] == "message")
    assert message["text"] == "For Saturday?"
    assert message["share"]["link"]["title"] == "Kiln, Soho"
    assert message["share"]["link"]["site"] == "Kiln"
    assert message["share"]["text"] == "Wood-fired, open till late."
    assert "Thai grill" in engine.started[-1][1][0]
