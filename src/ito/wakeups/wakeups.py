import asyncio
import contextlib
import datetime as dt
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta

from ito.background.runs import Background, PausedError
from ito.conversation.models import StartedBy
from ito.core import prompts, times
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.problems import InvalidError, ItoError, NotFoundError
from ito.desk.desk import Desk, last_line
from ito.desk.models import NewDone
from ito.store.database import Store
from ito.wakeups import store
from ito.wakeups.models import (
    Repeat,
    SetBy,
    SourceKind,
    WakeUp,
    WakeUpEdit,
    WakeUpSource,
    weekdays,
)

log = logging.getLogger(__name__)

# Why: long enough for a model that didn't answer to come back, short enough to catch up soon.
retry_after = timedelta(minutes=15)
longest_title = 60
_day_names = {d: d.value.capitalize() for d in weekdays}


def title_key(title: str) -> str:
    return re.sub(r"[\W_]+", " ", title.lower()).strip()


def title_problem(title: str) -> str | None:
    if not title:
        return (
            "Give it a title: a few plain words for their plans, such as "
            "“Ask how the technical went”."
        )
    if len(title) > longest_title:
        return (
            f"Keep the title to a few plain words, under {longest_title} characters: the rest goes "
            "in what."
        )
    return None


def next_of(repeat: Repeat, after: datetime, zone: str) -> datetime:
    start = times.local(after, zone).date()
    for offset in range(8):
        day = start + timedelta(days=offset)
        if weekdays[day.weekday()] not in repeat.days:
            continue
        hours, minutes = (int(part) for part in repeat.time.split(":"))
        at = times.at_local(day, dt.time(hours, minutes), zone)
        if at > after:
            return at
    return after + timedelta(days=7)


def days_words(repeat: Repeat) -> str:
    chosen = [d for d in weekdays if d in repeat.days]
    if len(chosen) == len(weekdays):
        return f"every day at {repeat.time}"
    if chosen == list(weekdays[:5]):
        return f"weekdays at {repeat.time}"
    if chosen == list(weekdays[5:]):
        return f"weekends at {repeat.time}"
    return f"{', '.join(_day_names[d] for d in chosen)} at {repeat.time}"


def repeat_words(repeat: Repeat) -> str:
    left = (
        ""
        if repeat.left is None
        else f", {repeat.left} {'time' if repeat.left == 1 else 'times'} left"
    )
    until = "" if repeat.until is None else f", until {repeat.until.isoformat()}"
    return days_words(repeat) + left + until


def source_words(source: WakeUpSource) -> str:
    match source.kind:
        case SourceKind.CHAT:
            return f"your chat ({source.title})"
        case SourceKind.MAIL:
            return f"a mail: {source.title}"
        case SourceKind.CALENDAR:
            return f"their calendar: {source.title}"
        case SourceKind.WAKE_UP:
            return f"an earlier wake-up: {source.title}"


class SetWakeUp(WakeUpEdit):
    source: WakeUpSource
    asked: bool
    motion: str | None = None


class WakeUps:
    def __init__(
        self,
        db: Store,
        clock: Clock,
        ids: Ids,
        background: Background,
        desk: Desk,
        zone: Callable[[], Awaitable[str]],
    ) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self._background = background
        self._desk = desk
        self._zone = zone
        self.event_line: Callable[[str], Awaitable[str]] | None = None
        self.is_motion: Callable[[str], Awaitable[bool]] | None = None
        self._changed = asyncio.Event()
        self._running: set[str] = set()
        self._working: dict[str, str] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._overdue: list[WakeUp] = []

    async def all(self) -> list[WakeUp]:
        return await self._store.read(store.all_wake_ups)

    async def _save(self, wake_up: WakeUp) -> WakeUp:
        saved = await self._store.write(store.save, wake_up)
        self._changed.set()
        return saved

    async def _remove(self, id_: str) -> bool:
        removed = await self._store.write(store.remove, id_)
        self._changed.set()
        return removed

    async def _found(self, id_: str) -> WakeUp:
        found = await self._store.read(store.find, id_)
        if found is None:
            message = f"There's no wake-up {id_ or 'with that id'}."
            raise NotFoundError(message)
        return found

    def _within(self, repeat: Repeat, at: datetime, zone: str) -> bool:
        return repeat.until is None or times.local(at, zone).date() <= repeat.until

    def _following(self, wake_up: WakeUp, after: datetime, zone: str) -> WakeUp | None:
        repeat = wake_up.repeat
        if repeat is None or (repeat.left is not None and repeat.left <= 1):
            return None
        at = next_of(repeat, after, zone)
        if not self._within(repeat, at, zone):
            return None
        left = None if repeat.left is None else repeat.left - 1
        return wake_up.model_copy(
            update={"at": at, "repeat": repeat.model_copy(update={"left": left})}
        )

    async def describe(self, held: object) -> str:
        return self._describe(held, await self._zone()) if isinstance(held, WakeUp) else str(held)

    def _describe(self, wake_up: WakeUp, zone: str) -> str:
        repeat = "" if wake_up.repeat is None else f", repeating {repeat_words(wake_up.repeat)}"
        who = "they asked" if wake_up.by is SetBy.YOU else "yours"
        what = (
            ""
            if title_key(wake_up.what) == title_key(wake_up.title)
            else f". You'll: {wake_up.what}"
        )
        return (
            f"- {wake_up.id}: “{wake_up.title}” at {times.when(wake_up.at, zone)}{repeat}; {who}, "
            f"from {source_words(wake_up.source)}{what}"
        )

    async def in_mind(self) -> str:
        listed = await self.all()
        if not listed:
            return ""
        zone = await self._zone()
        lines = [self._describe(w, zone) for w in listed]
        return prompts.render("wake-ups.md.jinja", wake_ups=lines)

    async def set(self, given: SetWakeUp) -> WakeUp:
        now = self._clock.now()
        zone = await self._zone()
        title = " ".join((given.title or "").split())
        if (problem := title_problem(title)) is not None:
            raise InvalidError(problem)
        what, why = " ".join((given.what or "").split()), (given.why or "").strip()
        if not what or not why:
            message = "Say what you'll do in a line, and why."
            raise InvalidError(message)
        if given.at is not None and given.at <= now:
            message = f"{given.at.isoformat()} has already passed: give a time to come."
            raise InvalidError(message)
        if given.at is None and given.repeat is None:
            message = "Say when: at, or a repeat."
            raise InvalidError(message)
        if not given.source.title.strip():
            message = "Say where it came from: source with its kind and a title."
            raise InvalidError(message)
        if given.motion and self.is_motion is not None and not await self.is_motion(given.motion):
            message = f"There's no thing {given.motion} in motion."
            raise InvalidError(message)
        for other in await self.all():
            if title_key(other.title) == title_key(title):
                message = (
                    f"You already have “{other.title}” ({other.id}) at "
                    f"{times.when(other.at, zone)}. "
                    "Move that one, or give it a repeat if this comes round, rather than setting "
                    "another; if it's something else, give it a title that tells them apart."
                )
                raise InvalidError(message)
        every_day = Repeat(days=list(weekdays), time="09:00")
        first = given.at or next_of(given.repeat or every_day, now, zone)
        if given.repeat is not None and not self._within(given.repeat, first, zone):
            message = f"Its last day, {given.repeat.until}, comes before its first time."
            raise InvalidError(message)
        made = WakeUp(
            id=self._ids.new("w"),
            at=first,
            title=title,
            what=what,
            why=why,
            repeat=given.repeat,
            by=SetBy.YOU if given.asked else SetBy.KUMO,
            source=given.source,
            motion=given.motion or None,
            set_at=now,
        )
        return await self._save(made)

    async def change(self, id_: str, edit: WakeUpEdit) -> WakeUp:
        current = await self._found(id_)
        now = self._clock.now()
        zone = await self._zone()
        if edit.at is not None and edit.at <= now:
            message = f"{edit.at.isoformat()} has already passed: give a time to come."
            raise InvalidError(message)
        title = " ".join((edit.title or "").split())
        if title and (problem := title_problem(title)) is not None:
            raise InvalidError(problem)
        repeat = None if edit.one_off else (edit.repeat or current.repeat)
        if edit.at is not None:
            at = edit.at
        elif edit.repeat is not None and not edit.one_off:
            at = next_of(edit.repeat, now, zone)
        else:
            at = current.at
        if repeat is not None and not self._within(repeat, at, zone):
            message = f"Its last day, {repeat.until}, comes before its next time."
            raise InvalidError(message)
        changed = current.model_copy(
            update={
                "at": at,
                "repeat": repeat,
                "title": title or current.title,
                "what": " ".join((edit.what or "").split()) or current.what,
                "why": (edit.why or "").strip() or current.why,
            }
        )
        return await self._save(changed)

    async def drop(self, id_: str) -> WakeUp:
        found = await self._found(id_)
        await self._remove(id_)
        return found

    async def skip(self, id_: str) -> WakeUp | None:
        current = await self._found(id_)
        if current.repeat is None:
            message = "A one-off has no next time to skip: cancel it instead."
            raise InvalidError(message)
        zone = await self._zone()
        following = self._following(current, max(current.at, self._clock.now()), zone)
        if following is None:
            await self._remove(id_)
            return None
        return await self._save(following)

    async def put(self, wake_up: WakeUp) -> WakeUp:
        now = self._clock.now()
        if wake_up.at <= now:
            if wake_up.repeat is None:
                zone = await self._zone()
                message = f"Its time, {times.when(wake_up.at, zone)}, has passed."
                raise InvalidError(message)
            wake_up = wake_up.model_copy(
                update={"at": next_of(wake_up.repeat, now, await self._zone())}
            )
        return await self._save(wake_up)

    async def refit(self) -> None:
        zone = await self._zone()
        now = self._clock.now()
        for wake_up in await self.all():
            if wake_up.repeat is not None:
                await self._save(
                    wake_up.model_copy(update={"at": next_of(wake_up.repeat, now, zone)})
                )

    async def tied_to(self, uids: Sequence[str]) -> list[WakeUp]:
        return [
            w for w in await self.all() if w.source.event is not None and w.source.event in uids
        ]

    def overdue(self) -> Sequence[object]:
        return list(self._overdue)

    async def caught_up(self, looked: Sequence[object], run: str) -> None:
        for before in looked:
            if isinstance(before, WakeUp):
                await self._record(before, run, "", catching_up=True)

    def resume(self) -> None:
        self._overdue = []
        self._changed.set()

    async def schedule_forever(self) -> None:
        while True:
            self._changed.clear()
            now = self._clock.now()
            listed = await self.all()
            due = [w for w in listed if w.at <= now and w.id not in self._running]
            for wake_up in due:
                if self._background.holding():
                    if all(w.id != wake_up.id for w in self._overdue):
                        self._overdue.append(wake_up)
                    continue
                self._running.add(wake_up.id)
                task = asyncio.create_task(self._run(wake_up))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
            waiting = [w.at for w in listed if w.at > now and w.id not in self._running]
            soonest = min(waiting, default=now + timedelta(hours=6))
            sleeping = asyncio.ensure_future(self._clock.sleep_until(soonest))
            changed = asyncio.ensure_future(self._changed.wait())
            await asyncio.wait({sleeping, changed}, return_when=asyncio.FIRST_COMPLETED)
            for pending in (sleeping, changed):
                pending.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pending

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _prompt(self, wake_up: WakeUp, zone: str) -> str:
        event = None
        if wake_up.source.event is not None and self.event_line is not None:
            event = await self.event_line(wake_up.source.event)
        last = self._following(wake_up, self._clock.now(), zone) is None
        return prompts.render(
            "wake-up.md.jinja",
            now=times.spoken(self._clock.now(), zone),
            wake_up=wake_up,
            asked=wake_up.by is SetBy.YOU,
            source=source_words(wake_up.source),
            event=event,
            repeat=None if wake_up.repeat is None else repeat_words(wake_up.repeat),
            last=last,
        )

    def working_on(self) -> set[str]:
        return set(self._working.values())

    async def _run(self, due: WakeUp) -> None:
        if due.motion:
            self._working[due.id] = due.motion
        try:
            zone = await self._zone()
            try:
                done = await self._background.work(await self._prompt(due, zone), StartedBy.WAKE_UP)
            except PausedError:
                log.info("A wake-up waits for the catch-up after Kumo's pause")
                if all(w.id != due.id for w in self._overdue):
                    self._overdue.append(due)
                return
            except ItoError as failed:
                log.info("A wake-up couldn't be looked at, so it waits: %s", failed.title)
                after = await self._store.read(store.find, due.id)
                if after is not None and after.at <= self._clock.now():
                    await self._save(
                        after.model_copy(update={"at": self._clock.now() + retry_after})
                    )
                return
            await self._record(due, done.run, done.text, posted=done.posted)
        finally:
            self._running.discard(due.id)
            self._working.pop(due.id, None)
            self._changed.set()

    async def _record(
        self,
        before: WakeUp,
        run: str,
        answer: str,
        *,
        posted: bool = False,
        catching_up: bool = False,
    ) -> None:
        del run
        zone = await self._zone()
        reason = "Caught up after Kumo's pause" if catching_up else last_line(answer) or None
        after = await self._store.read(store.find, before.id)
        if after is None:
            await self._desk.add_done(NewDone(text=f"Dropped “{before.title}”", reason=reason))
            return
        if after.at != before.at and after.at > self._clock.now():
            moved = f"Moved “{before.title}” to {times.when(after.at, zone)}"
            await self._desk.add_done(NewDone(text=moved, reason=reason))
            return
        messaged = posted and not catching_up
        if catching_up:
            text = f"Woke up late for “{before.title}”"
        elif messaged:
            text = f"Woke up for “{before.title}” and messaged you"
        else:
            text = f"Woke up for “{before.title}”"
        await self._desk.add_done(NewDone(text=text, reason=reason, quiet=not messaged))
        following = self._following(after, self._clock.now(), zone)
        if following is None:
            await self._remove(after.id)
        else:
            await self._save(following)
