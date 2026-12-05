import asyncio
import contextlib
import datetime as dt
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta

from pydantic import JsonValue
from sqlalchemy import Connection, insert, select, update

from ito.background.runs import Background
from ito.conversation import store as conversation_store
from ito.conversation.models import Role, StartedBy
from ito.core import prompts, times
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.problems import ConflictError, InvalidError, ItoError, NotFoundError
from ito.desk import store as desk_store
from ito.desk.tables import done
from ito.dream.models import Dream, DreamChange, DreamLine, DreamRead, DreamStep, StepGroup, Trigger
from ito.dream.tables import day_notes, dreams
from ito.settings.store import current
from ito.store.database import Store, Tx, cursor

log = logging.getLogger(__name__)

budget = timedelta(hours=1)
# Why: the scheduler looks again at least this often, so a new dream time applies soon.
longest_wait = timedelta(minutes=15)
_steps: dict[str, tuple[StepGroup, str]] = {
    "read_page": (StepGroup.GATHERING, "Reading {title}"),
    "recall": (StepGroup.GATHERING, "Remembering {query}"),
    "find_in_memory": (StepGroup.GATHERING, "Looking through memory"),
    "read_thread": (StepGroup.GATHERING, "Reading back over a thread"),
    "edit_page": (StepGroup.TIDYING, "Tending {title}"),
    "write_page": (StepGroup.TIDYING, "Writing {title}"),
    "forget_page": (StepGroup.TIDYING, "Folding away {title}"),
    "restore_page": (StepGroup.TIDYING, "Bringing back {title}"),
    "journal": (StepGroup.JOURNAL, "Writing the journal for {day}"),
    "set_wake_up": (StepGroup.PLANNING, "Setting a wake-up: {title}"),
    "move_wake_up": (StepGroup.PLANNING, "Moving a wake-up"),
    "drop_wake_up": (StepGroup.PLANNING, "Dropping a wake-up"),
    "plan_block": (StepGroup.PLANNING, "Planning {title}"),
}


def _lined(connection: Connection, dream: Dream) -> Dream:
    # Why: whether a line's change can still be undone, or was, is the Done entry's, read now.
    ids = [line.done for line in dream.lines if line.done is not None]
    if not ids:
        return dream
    rows = connection.execute(
        select(done.c.id, done.c.undo, done.c.undone_at).where(done.c.id.in_(ids))
    )
    states = {
        row.id: (row.undo is not None and row.undone_at is None, row.undone_at is not None)
        for row in rows
    }
    lines = tuple(
        line
        if line.done not in states
        else line.model_copy(update={"undo": states[line.done][0], "undone": states[line.done][1]})
        for line in dream.lines
    )
    return dream.model_copy(update={"lines": lines})


def _dream(connection: Connection, id_: str) -> Dream | None:
    row = connection.execute(select(dreams.c.body).where(dreams.c.id == id_)).first()
    if row is None:
        return None
    return _lined(connection, Dream.model_validate_json(row.body, strict=False))


def latest(connection: Connection) -> Dream | None:
    row = connection.execute(
        select(dreams.c.body).order_by(dreams.c.started_at.desc()).limit(1)
    ).first()
    if row is None:
        return None
    return _lined(connection, Dream.model_validate_json(row.body, strict=False))


def read(connection: Connection) -> DreamRead:
    return DreamRead(dream=latest(connection), cursor=cursor(connection))


def _scheduled_on(connection: Connection, day: dt.date) -> bool:
    found = connection.execute(
        select(dreams.c.id).where(
            (dreams.c.day == day.isoformat()) & (dreams.c.trigger == Trigger.SCHEDULED)
        )
    ).first()
    return found is not None


def _save(tx: Tx, dream: Dream, *, new: bool) -> Dream:
    body = dream.model_dump_json()
    if new:
        tx.execute(
            insert(dreams).values(
                id=dream.id,
                day=dream.day.isoformat(),
                trigger=dream.trigger,
                started_at=dream.started_at,
                body=body,
            )
        )
    else:
        tx.execute(update(dreams).where(dreams.c.id == dream.id).values(body=body))
    dream = _lined(tx.connection, dream)
    tx.change(DreamChange(**tx.stamp(), key=dream.id, value=dream))
    return dream


def _add_note(tx: Tx, id_: str, day: dt.date, text: str, *, yours: bool) -> None:
    tx.execute(
        insert(day_notes).values(id=id_, day=day.isoformat(), at=tx.now, text=text, yours=yours)
    )


def _notes_since(connection: Connection, since: datetime) -> list[tuple[str, str, bool]]:
    rows = connection.execute(
        select(day_notes).where(day_notes.c.at >= since).order_by(day_notes.c.at)
    )
    return [(row.day, row.text, row.yours) for row in rows]


class Dreams:
    def __init__(
        self,
        db: Store,
        clock: Clock,
        ids: Ids,
        background: Background,
        zone: Callable[[], Awaitable[str]],
    ) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self._background = background
        self._zone = zone
        self.finished: list[Callable[[Dream], Awaitable[None]]] = []
        self.digest_parts: list[Callable[[datetime], Awaitable[str]]] = []
        self._running: tuple[Dream, str | None] | None = None
        self._task: asyncio.Task[None] | None = None
        background.stepped.append(self._stepped)

    def run_of(self, run: str) -> Dream | None:
        if self._running is not None and self._running[1] == run:
            return self._running[0]
        return None

    async def note(self, text: str, day: dt.date | None, *, yours: bool) -> dt.date:
        shown = day or times.local(self._clock.now(), await self._zone()).date()
        await self._store.write(_add_note, self._ids.new("n"), shown, text, yours=yours)
        return shown

    async def dream_now(self) -> Dream:
        if self._task is not None and not self._task.done():
            message = "Kumo is dreaming already."
            raise ConflictError(message)
        zone = await self._zone()
        night = times.local(self._clock.now(), zone).date() - timedelta(days=1)
        dream = await self._start(night, Trigger.MANUAL)
        self._task = asyncio.create_task(self._run(dream))
        return dream

    async def schedule_forever(self) -> None:
        while True:
            settings = await self._store.read(current)
            zone = settings.time_zone
            hours, minutes = (int(part) for part in settings.dream_at.split(":"))
            now = self._clock.now()
            at = times.next_at_clock(now - timedelta(minutes=1), dt.time(hours, minutes), zone)
            if at <= now:
                night = times.local(now, zone).date() - timedelta(days=1)
                busy = self._task is not None and not self._task.done()
                if not busy and not await self._store.read(_scheduled_on, night):
                    dream = await self._start(night, Trigger.SCHEDULED)
                    self._task = asyncio.create_task(self._run(dream))
                at = times.next_at_clock(now, dt.time(hours, minutes), zone)
            await self._clock.sleep_until(min(at, now + longest_wait))

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _start(self, night: dt.date, trigger: Trigger) -> Dream:
        dream = Dream(
            id=self._ids.new("dr"),
            day=night,
            trigger=trigger,
            started_at=self._clock.now(),
            ended_at=None,
            headline=None,
            lines=(),
            steps=(
                DreamStep(
                    at=self._clock.now(),
                    group=StepGroup.GATHERING,
                    text="Reading back over the day",
                ),
            ),
            failed=None,
            seen_at=None,
        )
        return await self._store.write(_save, dream, new=True)

    async def _digest(self, since: datetime) -> str:
        zone = await self._zone()
        now = self._clock.now()

        def gather(
            connection: Connection,
        ) -> tuple[list[tuple[str, str, bool]], list[str], list[str]]:
            notes = _notes_since(connection, since)
            said = [
                f"{times.short_when(m.at, now, zone)} {'they' if m.role is Role.YOU else 'you'}: "
                f"{' '.join(m.text.split())[:300]}"
                for m in conversation_store.lines_since(connection, since)
            ]
            done = [
                f"{times.short_when(d.at, now, zone)}: {d.text}"
                for d in desk_store.done_between(connection, since, now)
            ]
            return notes, said, done

        notes, said, done = await self._store.read(gather)
        extra = [part for part in [await p(since) for p in self.digest_parts] if part.strip()]
        return prompts.render(
            "dream-digest.md.jinja",
            since=times.spoken(since, zone),
            notes=notes,
            said=said,
            done=done,
            extra=extra,
        ).strip()

    async def _run(self, dream: Dream) -> None:
        previous = await self._store.read(_before, dream.id)
        since = (
            previous.started_at if previous is not None else dream.started_at - timedelta(days=1)
        )
        prompt = prompts.render(
            "dream.md.jinja",
            digest=await self._digest(since),
            budget=int(budget.total_seconds() // 60),
        )
        self._running = (dream, None)
        try:
            await self._background.work(prompt, StartedBy.WORK, budget=budget, named=self._named)
        except ItoError as failed:
            log.info("The dream didn't finish: %s", failed.title)
            current_dream = await self._store.read(_dream, dream.id) or dream
            ended = current_dream.model_copy(
                update={"ended_at": self._clock.now(), "failed": failed.title}
            )
            await self._store.write(_save, ended, new=False)
            return
        finally:
            self._running = None
        current_dream = await self._store.read(_dream, dream.id) or dream
        ended = current_dream.model_copy(update={"ended_at": self._clock.now()})
        if ended.headline is None:
            ended = ended.model_copy(update={"headline": "A quiet night"})
        saved = await self._store.write(_save, ended, new=False)
        for listener in self.finished:
            await listener(saved)

    def _named(self, run: str) -> None:
        if self._running is not None:
            self._running = (self._running[0], run)

    async def _stepped(self, run: str, tool: str, arguments: dict[str, JsonValue]) -> None:
        dream = self.run_of(run)
        if dream is None or tool not in _steps:
            return
        group, shape = _steps[tool]
        address = str(arguments.get("address", ""))
        title = address.rsplit("/", 1)[-1].replace("-", " ") or str(arguments.get("title", ""))
        text = shape.format(
            title=title or "a page",
            query=str(arguments.get("query", "")),
            day=str(arguments.get("day", "")),
        )
        current_dream = await self._store.read(_dream, dream.id) or dream
        step = DreamStep(at=self._clock.now(), group=group, text=text)
        changed = current_dream.model_copy(update={"steps": (*current_dream.steps, step)})
        await self._store.write(_save, changed, new=False)

    async def record(self, run: str, headline: str, lines: Sequence[DreamLine]) -> Dream:
        dream = self.run_of(run)
        if dream is None:
            message = "record_dream is for a dream."
            raise InvalidError(message)
        current_dream = await self._store.read(_dream, dream.id) or dream
        changed = current_dream.model_copy(update={"headline": headline, "lines": tuple(lines)})
        return await self._store.write(_save, changed, new=False)

    async def seen(self, id_: str) -> Dream:
        found = await self._store.read(_dream, id_)
        if found is None:
            message = "There's no such dream."
            raise NotFoundError(message)
        return await self._store.write(
            _save, found.model_copy(update={"seen_at": self._clock.now()}), new=False
        )


def _before(connection: Connection, id_: str) -> Dream | None:
    row = connection.execute(
        select(dreams.c.body)
        .where(dreams.c.id != id_)
        .order_by(dreams.c.started_at.desc())
        .limit(1)
    ).first()
    return None if row is None else Dream.model_validate_json(row.body, strict=False)
