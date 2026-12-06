from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy import Connection

from ito.access import store as access_store
from ito.access.models import Access, Mode
from ito.conversation import store as conversation_store
from ito.conversation.models import Message, Role, Thread, main
from ito.core import prompts, times
from ito.core.clock import Clock
from ito.core.models import Model
from ito.desk import store as desk_store
from ito.desk.models import DoneEntry
from ito.engine.events import TurnContext
from ito.settings.models import Settings
from ito.settings.store import current
from ito.store.database import Store
from ito.tools.callers import Caller

type Section = Callable[[], Awaitable[str]]


class _Read(Model):
    settings: Settings
    access: Access
    sides: tuple[Thread, ...]


def _read(connection: Connection) -> _Read:
    return _Read(
        settings=current(connection),
        access=access_store.current(connection),
        sides=tuple(conversation_store.open_sides(connection)),
    )


def _here(connection: Connection, thread: str) -> tuple[Thread | None, str | None]:
    found = conversation_store.read_thread(connection, thread)
    anchor = None if found is None else conversation_store.anchor_of(connection, found)
    return found, None if anchor is None else " ".join(anchor.text.split())[:600]


class _Today(Model):
    lines: tuple[Message, ...]
    done: tuple[DoneEntry, ...]


# Why: what Kumo is given is put together in one place, from each part's own text, so every turn
# and every piece of background work starts from the same picture.
class Mind:
    def __init__(
        self,
        db: Store,
        clock: Clock,
        address: Callable[[Caller, str | None], str],
        checkout: Path,
    ) -> None:
        self._store = db
        self._clock = clock
        self._address = address
        self._checkout = checkout
        self.sections: list[Section] = []

    async def context(self, caller: Caller) -> TurnContext:
        read = await self._store.read(_read)
        settings = read.settings
        zone = settings.time_zone
        now = self._clock.now()
        sections: list[str] = []
        if read.access.mode is Mode.FULL:
            since = "now" if read.access.since is None else times.spoken(read.access.since, zone)
            sections.append(
                prompts.render("access.md.jinja", since=since, checkout=self._checkout).strip()
            )
        written = [(await section()).strip() for section in self.sections]
        sections.extend(text for text in written if text)
        here: Thread | None = None
        anchor: str | None = None
        posts: list[dict[str, str]] = []
        moved: list[dict[str, str]] = []
        instructions = prompts.render("kumo.md.jinja", lead_name=settings.lead_name)
        if caller.thread is not None:
            heard, moved_in = await self._store.write(conversation_store.hear, caller.thread)
            posts = [{"when": times.short_when(m.at, now, zone), "text": m.text} for m in heard]
            moved = [
                {
                    "when": times.short_when(m.at, now, zone),
                    "who": "they" if m.role is Role.YOU else "you",
                    "text": " ".join(m.text.split())[:400],
                }
                for m in moved_in
            ]
            if caller.thread != main:
                here, anchor = await self._store.read(_here, caller.thread)
        else:
            instructions += "\n" + prompts.render("work.md.jinja")
            sections.append(await self._today(zone))
        return TurnContext(
            instructions=instructions,
            in_mind=prompts.render(
                "in-mind.md.jinja",
                thread=here,
                anchor=anchor,
                side_threads=read.sides,
                sections=sections,
            ),
            now=prompts.render(
                "now.md.jinja",
                now=f"{times.local(now, zone):%A} {times.local(now, zone).day} "
                f"{times.local(now, zone):%B %Y}, {times.local(now, zone):%H:%M}",
                time_zone=zone,
                posts=posts,
                moved=moved,
            ),
            model=settings.model,
            effort=settings.effort,
            tools=self._address(caller, None),
            cli=self._address(caller, "cli"),
            full_access=read.access.mode is Mode.FULL,
            compact_limit=settings.compaction.limit,
        )

    async def _today(self, zone: str) -> str:
        now = self._clock.now()
        start = times.start_of_day(now, zone)

        def read(connection: Connection) -> _Today:
            return _Today(
                lines=tuple(conversation_store.today_lines(connection, start)),
                done=tuple(desk_store.done_between(connection, start, now)),
            )

        today = await self._store.read(read)
        lines = [
            {
                "when": times.short_when(m.at, now, zone),
                "who": "they" if m.role is Role.YOU else "you",
                "text": " ".join(m.text.split())[:400],
            }
            for m in today.lines
        ]
        done = [{"when": times.short_when(d.at, now, zone), "text": d.text} for d in today.done]
        return prompts.render("today.md.jinja", lines=lines, done=done).strip()
