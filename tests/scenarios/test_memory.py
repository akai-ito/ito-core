"""Memory: Kumo keeps pages about you in a git repository, recalls them, and you read them."""

from support.changes import is_kind, turn_ended
from support.engine import Call, reply
from support.server import Scenario

from ito.memory.memory import PageEdit


async def test_kumo_remembers_and_recalls(scenario: Scenario) -> None:
    """Kumo remembers someone, then recalls them.

    You tell Kumo about Leo, your running partner. Kumo writes a page for him and you read it in
    the Library. Later, asked about running, Kumo recalls Leo's page by its meaning.
    """
    engine = scenario.server.engine
    engine.next_turn(
        Call(
            tool="write_page",
            arguments={
                "address": "memory:people/leo",
                "title": "Leo",
                "gist": "Your running partner from the Saturday club",
                "circle": "running club",
                "note": "Met Leo",
                "body": "You run with Leo on Saturdays. He's training for the Riverside 10K.",
                "learnt": "You like running with company.",
            },
        ),
        *reply("Noted Leo."),
    )
    engine.next_turn(Call(tool="recall", arguments={"query": "who do I run with"}), *reply("Leo."))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "Leo runs with me"})
        await changes.until(is_kind("page"))
        await changes.until(turn_ended)
        await phone.get("/v1/memory/shelves")
        await phone.get("/v1/memory/pages", params={"shelf": "people"})
        page = await phone.get("/v1/memory/page", params={"address": "memory:people/leo"})
        assert page.json()["gist"] == "Your running partner from the Saturday club"
        await phone.get("/v1/memory/learnt")
        await scenario.server.kumo.memory.settled()
        await phone.post("/v1/messages", json={"id": "msg-2", "text": "Who do I run with?"})
        await changes.until(turn_ended)
    recalled = engine.called[-1][1]
    assert "memory:people/leo" in recalled


async def test_an_edit_needs_the_version_read(scenario: Scenario) -> None:
    """An edit needs the version Kumo read.

    Kumo edits Now with an old version: refused, so it reads again before changing a page someone
    else changed.
    """
    memory = scenario.server.kumo.memory
    engine = scenario.server.engine
    await memory.write_page(
        "memory:now", PageEdit(title="Now", markdown="You're job hunting.", note="Start Now")
    )
    engine.next_turn(
        Call(
            tool="edit_page",
            arguments={
                "address": "memory:now",
                "version": "0000000000",
                "note": "Update",
                "old_text": "job hunting",
                "new_text": "starting at Northwind",
            },
        ),
        *reply("Updated."),
    )
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/messages", json={"id": "msg-1", "text": "I got the Northwind job!"})
        await changes.until(turn_ended)
        await phone.get("/v1/memory/in-mind")
    assert "has changed since version" in engine.called[-1][1]
