"""Memory: Kumo keeps pages about you in a git repository, recalls them, and you read them."""

import struct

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


def _jpeg(width: int, height: int) -> bytes:
    frame = struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8\xff\xc0" + frame + b"\xff\xd9"


async def test_a_chapter_shows_its_photos_and_what_it_drew_on(scenario: Scenario) -> None:
    """A chapter shows its photos, the pages it links to, and what it drew on.

    Memory came from the old server with two photos in its media folder, and a journal day that
    shows both. Kumo writes a chapter about Florence that opens with one of them. You open it in
    the Library: its links are named, those to pages that don't exist are left out, its photo
    has its size, and it says when Kumo noticed it and that it drew on one day and two photos.
    The Library's row opens with the same photo, and the app fetches its bytes.
    """
    memory = scenario.server.kumo.memory
    cover, other = (
        _jpeg(400, 300),
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 4, 3),
    )
    media = memory.thread.folder / "media"
    media.mkdir()
    (media / "3f9a1c2b4d5e6f70.jpg").write_bytes(cover)
    (media / "a1b2c3d4e5f60718.png").write_bytes(other)
    await memory.thread.git("add", "media")
    await memory.journal(
        "2026-11-07",
        "Mira found the bookshop café.\n\n"
        "![Mira in the bookshop café](../media/a1b2c3d4e5f60718.png)\n\n"
        "![The bridge at dusk](../media/3f9a1c2b4d5e6f70.jpg)",
        "Bookshop café with Mira",
        "The day in Florence",
        [],
        None,
    )
    await memory.write_page(
        "memory:places/florence",
        PageEdit(title="Florence", aliases=("Firenze",), markdown="Where you went.", note="Place"),
    )
    await memory.write_page(
        "memory:chapters/florence-with-mira",
        PageEdit(
            title="Florence with Mira",
            gist="Four days in Florence",
            began="2026-11-06",
            ended="2026-11-09",
            links=(
                "memory:places/florence",
                "memory:journal/2026-11-07",
                "memory:journal/2026-11-08",
                "memory:people/omar",
                "Florence",
            ),
            markdown="![Mira on the bridge](../media/3f9a1c2b4d5e6f70.jpg)\n\n"
            "Four days in Florence with Mira. ![A lost one](../media/0000000000000000.jpg)\n\n"
            "![From the web](https://example.com/duomo.jpg)",
            note="Florence",
        ),
    )
    async with scenario.client() as phone:
        read = await phone.get(
            "/v1/memory/page", params={"address": "memory:chapters/florence-with-mira"}
        )
        page = read.json()
        assert [link["title"] for link in page["links"]] == [
            "Florence",
            "Saturday 7 November 2026",
        ]
        assert page["links"][0]["aliases"] == ["Firenze"]
        assert page["photos"] == [
            {
                "source": "../media/3f9a1c2b4d5e6f70.jpg",
                "name": "3f9a1c2b4d5e6f70.jpg",
                "width": 400,
                "height": 300,
            }
        ]
        assert page["noticed"] == "2026-12-04"
        assert page["drawn_from"] == {"journal_days": 1, "photos": 2}
        chapters = (await phone.get("/v1/memory/chapters")).json()["chapters"]
        assert chapters[0]["cover"] == page["photos"][0]
        photo = await phone.get("/v1/memory/photos/3f9a1c2b4d5e6f70.jpg")
        assert photo.content == cover
        assert photo.headers["Content-Type"] == "image/jpeg"
        lost = await phone.get("/v1/memory/photos/0000000000000000.jpg")
        assert lost.status_code == 404
