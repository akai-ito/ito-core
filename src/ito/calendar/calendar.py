import datetime as dt
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from icalendar import Calendar, Event

from ito.calendar.dav import Collection, Dav, DavError, Resource, range_query, uid_query
from ito.calendar.ics import events_of, new_calendar, put
from ito.calendar.models import (
    Activity,
    BlockKind,
    CalendarChange,
    CalendarItem,
    CalendarRef,
    EventEdit,
    Guess,
)
from ito.core import prompts, times
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.problems import ConflictError, InvalidError, NotFoundError, UpstreamError
from ito.health.issues import Issues, Trouble
from ito.store.database import Store, Tx

icloud = "https://caldav.icloud.com"
kumo_name = "Kumo"
coming_hours = 24


def _when(value: object) -> tuple[datetime, bool]:
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC), False
    if isinstance(value, dt.date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC), True
    message = "an event without a time"
    raise ValueError(message)


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _changed(tx: Tx, uid: str) -> None:
    tx.change(CalendarChange(**tx.stamp(), value=uid))


class Calendars:
    def __init__(
        self,
        db: Store,
        clock: Clock,
        ids: Ids,
        issues: Issues,
        dav: Callable[[str, str, str], Dav],
    ) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self._issues = issues
        self._make_dav = dav
        self._dav: Dav | None = None
        self.base = icloud
        self.added: list[Callable[[CalendarItem], None]] = []

    async def connect(self, values: dict[str, str]) -> None:
        dav = self._make_dav(self.base, values["apple_id"], values["app_password"])
        try:
            await dav.collections()
        except DavError as failed:
            await dav.close()
            raise InvalidError(failed.reason) from None
        await self.disconnect()
        self._dav = dav

    async def disconnect(self) -> None:
        if self._dav is not None:
            await self._dav.close()
            self._dav = None

    @property
    def connected(self) -> bool:
        return self._dav is not None

    def _need(self) -> Dav:
        if self._dav is None:
            message = "No calendar is connected: they can connect iCloud in Settings."
            raise ConflictError(message)
        return self._dav

    async def _call[T](self, work: Callable[[Dav], Awaitable[T]]) -> T:
        try:
            result = await work(self._need())
        except DavError as failed:
            await self._issues.report(
                "calendar:icloud",
                Trouble(
                    area="calendar",
                    title="iCloud Calendar isn't working",
                    detail=f"Kumo can't read or change your calendar: {failed.reason}",
                    fix="Check the Apple ID and the app password in Settings."
                    if failed.auth
                    else "Kumo keeps trying. If it goes on, check the server's connection.",
                ),
                at_once=failed.auth,
            )
            raise UpstreamError(failed.reason) from None
        await self._issues.report("calendar:icloud", None)
        return result

    def _item(self, event: Event, collection: Collection) -> CalendarItem | None:
        try:
            start, all_day = _when(event.decoded("DTSTART"))
            end_value = event.get("DTEND")
            end = (
                _when(event.decoded("DTEND"))[0]
                if end_value is not None
                else start + timedelta(hours=1)
            )
        except ValueError, KeyError:
            return None
        block_text = str(event.get("X-ITO-KIND", "")) or None
        activity = str(event.get("X-ITO-ACTIVITY", "")) or None
        return CalendarItem(
            uid=str(event.get("UID")),
            title=str(event.get("SUMMARY", "(no title)")),
            start=start,
            end=end,
            all_day=all_day,
            location=str(event.get("LOCATION")) if event.get("LOCATION") else None,
            calendar=CalendarRef(
                name=collection.name, color=collection.color, kumo=collection.name == kumo_name
            ),
            block=BlockKind(block_text) if block_text in {b.value for b in BlockKind} else None,
            guess=None
            if activity is None
            else Guess(activity=Activity(activity), why=str(event.get("X-ITO-WHY", "")) or None),
            motion=str(event.get("X-ITO-MOTION")) if event.get("X-ITO-MOTION") else None,
        )

    async def events(self, start: datetime, end: datetime) -> list[CalendarItem]:
        if end <= start:
            return []
        found: list[CalendarItem] = []
        query = range_query(_stamp(start), _stamp(end))
        for collection in await self._call(lambda dav: dav.collections()):
            for resource in await self._call(lambda dav, c=collection: dav.report(c.href, query)):
                for component in events_of(resource.data)[1]:
                    item = self._item(component, collection)
                    if item is not None:
                        found.append(item)
        return sorted(found, key=lambda e: (e.start, e.uid))

    async def _find(self, uid: str) -> tuple[Collection, Resource, Calendar, Event]:
        for collection in await self._call(lambda dav: dav.collections()):
            found = await self._call(lambda dav, c=collection: dav.report(c.href, uid_query(uid)))
            for resource in found:
                calendar, parsed = events_of(resource.data)
                events = [e for e in parsed if str(e.get("UID")) == uid]
                if events:
                    return collection, resource, calendar, events[0]
        message = f"There's no event {uid} on their calendars."
        raise NotFoundError(message)

    async def _kumo(self) -> Collection:
        collections = await self._call(lambda dav: dav.collections())
        found = next((c for c in collections if c.name == kumo_name), None)
        if found is None:
            found = await self._call(lambda dav: dav.make(kumo_name, "kumo"))
        return found

    async def add(
        self,
        title: str,
        start: datetime,
        end: datetime,
        location: str | None,
        note: str | None,
        block: BlockKind | None,
        guess: Guess | None = None,
        motion: str | None = None,
        overlap: str | None = None,
    ) -> CalendarItem:
        if end <= start:
            message = "The end comes before the start."
            raise InvalidError(message)
        if block in {BlockKind.PLAN, BlockKind.GUESS} and overlap is None:
            clashes = [e for e in await self.events(start, end) if not e.all_day]
            if clashes:
                shown = ", ".join(f"{c.title} ({c.uid})" for c in clashes)
                message = (
                    f"It overlaps {shown}. Move it, or give overlap_reason when both are meant "
                    "to stand."
                )
                raise ConflictError(message)
        collection = await self._kumo() if block is not None else await self._first()
        uid = f"{self._ids.new('ev')}@ito"
        details = {
            "LOCATION": location,
            "DESCRIPTION": note,
            "X-ITO-KIND": None if block is None else block.value,
            "STATUS": "TENTATIVE" if block is BlockKind.HOLD else None,
            "X-ITO-ACTIVITY": None if guess is None else guess.activity.value,
            "X-ITO-WHY": None if guess is None else guess.why,
            "X-ITO-MOTION": motion,
            "X-ITO-OVERLAP": overlap,
        }
        event = self._event(uid, title, start, end, details)
        calendar = new_calendar([event])
        href = f"{collection.href}{uid.replace('@', '-')}.ics"
        await self._call(lambda dav: dav.put(href, calendar.to_ical().decode(), None))
        await self._store.write(_changed, uid)
        item = self._item(event, collection)
        if item is None:
            message = "The event couldn't be read back."
            raise UpstreamError(message)
        for heard in self.added:
            heard(item)
        return item

    def _event(
        self, uid: str, title: str, start: datetime, end: datetime, details: dict[str, str | None]
    ) -> Event:
        event = Event()
        for key, value in (
            ("UID", uid),
            ("SUMMARY", title),
            ("DTSTART", start),
            ("DTEND", end),
            ("DTSTAMP", self._clock.now()),
        ):
            put(event, key, value)
        for key, value in details.items():
            if value:
                put(event, key, value)
        return event

    async def _first(self) -> Collection:
        collections = await self._call(lambda dav: dav.collections())
        mine = [c for c in collections if c.name != kumo_name]
        if not mine:
            message = "They have no calendar of their own to add it to."
            raise ConflictError(message)
        return mine[0]

    async def change(self, uid: str, edit: EventEdit) -> CalendarItem:
        collection, resource, calendar, event = await self._find(uid)
        for key, value in (("SUMMARY", edit.title), ("LOCATION", edit.location)):
            if value is not None:
                put(event, key, value)
        for key, value in (("DTSTART", edit.start), ("DTEND", edit.end)):
            if value is not None:
                put(event, key, value)
        put(event, "DTSTAMP", self._clock.now())
        await self._call(
            lambda dav: dav.put(resource.href, calendar.to_ical().decode(), resource.etag)
        )
        await self._store.write(_changed, uid)
        item = self._item(event, collection)
        if item is None:
            message = "The event couldn't be read back."
            raise UpstreamError(message)
        for heard in self.added:
            heard(item)
        return item

    async def correct(self, uid: str, activity: Activity | None, text: str | None) -> CalendarItem:
        collection, resource, calendar, event = await self._find(uid)
        if str(event.get("X-ITO-KIND", "")) != BlockKind.GUESS:
            message = f"{uid} isn't one of your guesses."
            raise InvalidError(message)
        put(event, "X-ITO-KIND", BlockKind.PLAN.value)
        if activity is not None:
            put(event, "X-ITO-ACTIVITY", activity.value)
        if text:
            put(event, "SUMMARY", text)
        await self._call(
            lambda dav: dav.put(resource.href, calendar.to_ical().decode(), resource.etag)
        )
        await self._store.write(_changed, uid)
        item = self._item(event, collection)
        if item is None:
            message = "The event couldn't be read back."
            raise UpstreamError(message)
        for heard in self.added:
            heard(item)
        return item

    async def delete(self, uid: str) -> None:
        _, resource, _, _ = await self._find(uid)
        await self._call(lambda dav: dav.delete(resource.href, resource.etag))
        await self._store.write(_changed, uid)

    async def coming_up(self) -> list[CalendarItem]:
        if not self.connected:
            return []
        now = self._clock.now()
        return await self.events(now, now + timedelta(hours=coming_hours))

    async def event_line(self, uid: str) -> str:
        try:
            _, _, _, event = await self._find(uid)
        except NotFoundError:
            return "That event is no longer on their calendar."
        start, all_day = _when(event.decoded("DTSTART"))
        title = str(event.get("SUMMARY", "(no title)"))
        if all_day:
            return f"That event, {title}, is on {start.date().isoformat()}."
        return f"That event, {title}, is now {start.isoformat()}."

    async def in_mind(self, zone: str) -> str:
        if not self.connected:
            return ""
        try:
            items = await self.coming_up()
        except UpstreamError:
            return ""
        now = self._clock.now()
        lines = [
            f"- {times.short_when(e.start, now, zone)} to {times.local(e.end, zone):%H:%M} "
            f"{e.title}{f' ({e.location})' if e.location else ''}"
            f"{f', your {e.block}' if e.block else ''} [{e.uid}]"
            for e in items
        ]
        return prompts.render("calendar.md.jinja", lines=lines).strip()

    async def close(self) -> None:
        await self.disconnect()
