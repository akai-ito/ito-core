"""Memory's backup: to your private ito-thread on GitHub, through Ito Memory."""

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from support.server import Scenario

from ito.memory.memory import PageEdit


def backup_is(state: str) -> Callable[[dict[str, Any]], bool]:
    def matches(change: dict[str, Any]) -> bool:
        return change["kind"] == "backup" and change["value"]["state"] == state

    return matches


def pushed(after: str | None) -> Callable[[dict[str, Any]], bool]:
    def matches(change: dict[str, Any]) -> bool:
        at = change["value"].get("pushed_at") if change["kind"] == "backup" else None
        return at is not None and at != after

    return matches


async def test_you_back_memory_up_to_github(scenario: Scenario) -> None:
    """You back memory up to GitHub.

    You connect GitHub in Settings: the phone shows a code and you approve it on GitHub. There's
    no ito-thread yet, so the server makes it, private, and asks for Ito Memory to be installed on
    just that repository. Once you install it, memory is pushed there, and again soon after Kumo
    changes a page. An hour on, the app's token is renewed by itself before the push. You
    disconnect: the backup stops and the repository stays.
    """
    server = scenario.server
    clock, github, memory = server.clock, server.github, server.kumo.memory
    github.expires_in = 3600
    await memory.write_page(
        "memory:now", PageEdit(title="Now", markdown="You're settling in.", note="Start Now")
    )
    await clock.asleep_until(clock.now() + timedelta(seconds=10))
    clock.advance(timedelta(seconds=10))
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        code = (await phone.post("/v1/memory/backup")).json()
        assert code["code"] == "WDJB-MJHT"
        github.approved = True
        await clock.asleep_until(clock.now() + timedelta(seconds=1))
        clock.advance(timedelta(seconds=1))
        await changes.until(backup_is("installing"))
        await clock.asleep_until(clock.now() + timedelta(seconds=30))
        assert github.repositories["ito-thread"].private
        github.install("ito-thread")
        clock.advance(timedelta(seconds=30))
        first = (await changes.until(pushed(None)))[-1]["value"]["pushed_at"]
        assert github.repositories["ito-thread"].log() == ["Start Now"]

        leo = PageEdit(
            title="Leo", circle="running club", markdown="You run with Leo.", note="Met Leo"
        )
        await memory.write_page("memory:people/leo", leo)
        await clock.asleep_until(clock.now() + timedelta(seconds=10))
        clock.advance(timedelta(seconds=10))
        second = (await changes.until(pushed(first)))[-1]["value"]["pushed_at"]
        assert github.repositories["ito-thread"].log() == ["Met Leo", "Start Now"]

        await clock.asleep_until(clock.now() + timedelta(hours=1))
        clock.advance(timedelta(hours=1))
        await changes.until(pushed(second))
        assert github.refreshes == 1

        shown = (await phone.get("/v1/memory/backup")).json()
        assert shown["repository"] == "octo-person/ito-thread"
        await phone.delete("/v1/memory/backup")
        await changes.until(backup_is("off"))
    assert await server.kumo.backups.where() is None


async def test_memory_carries_on_from_its_backup(scenario: Scenario) -> None:
    """Memory carries on from its backup.

    On a new server you connect GitHub, and your private ito-thread is already there with Ito
    Memory installed. The server catches up with it, so the Library has your pages from before,
    and what Kumo writes next goes on top.
    """
    server = scenario.server
    clock, github, memory = server.clock, server.github, server.kumo.memory
    thread = github.add_repository("ito-thread")
    thread.seed(
        "people/leo.md",
        "---\ntitle: Leo\ncircle: running club\n---\n\nYou run with Leo.\n",
        "Met Leo",
    )
    github.install("ito-thread")
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        await phone.post("/v1/memory/backup")
        github.approved = True
        await clock.asleep_until(clock.now() + timedelta(seconds=1))
        clock.advance(timedelta(seconds=1))
        first = (await changes.until(pushed(None)))[-1]["value"]["pushed_at"]
        await memory.settled()
        page = await phone.get("/v1/memory/page", params={"address": "memory:people/leo"})
        assert page.json()["title"] == "Leo"

        await memory.write_page(
            "memory:now", PageEdit(title="Now", markdown="You're settling in.", note="Start Now")
        )
        await clock.asleep_until(clock.now() + timedelta(seconds=10))
        clock.advance(timedelta(seconds=10))
        await changes.until(pushed(first))
    assert thread.log() == ["Start Now", "Met Leo"]


async def test_a_backup_set_on_the_server_stays(scenario: Scenario) -> None:
    """A backup set on the server stays.

    Memory already backs up to a remote set with ito memory backup, so connecting GitHub is
    refused, with how to remove it first.
    """
    await scenario.server.kumo.backups.set("git@git.example:mira/notes.git")
    async with scenario.client() as phone:
        shown = (await phone.get("/v1/memory/backup")).json()
        assert shown["remote"] == "git@git.example:mira/notes.git"
        refused = await phone.post("/v1/memory/backup")
        assert refused.status_code == 409
