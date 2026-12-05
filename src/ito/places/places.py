import datetime as dt
from collections.abc import Awaitable, Callable
from datetime import timedelta

from ito.core import times
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.problems import InvalidError, NotFoundError
from ito.health.issues import Issues, Trouble
from ito.places import store
from ito.places.geo import metres
from ito.places.models import (
    Batch,
    BatchResult,
    DayItem,
    DayThread,
    Heat,
    HeatCell,
    Held,
    Move,
    Photos,
    Place,
    PlaceEdit,
    PlaceGuess,
    PlacePage,
    PlaceSplit,
    SplitPlaces,
    Trail,
    TrailPoint,
    Trip,
    TripBounds,
    Visit,
    VisitEdit,
)
from ito.store.database import Store

# Why: a trip's map is at least about 2 km across, so a single spot isn't drawn at street level.
min_span_degrees = 0.02


def _hours(visit: Visit) -> float:
    left = visit.departed_at or visit.arrived_at
    return (left - visit.arrived_at).total_seconds() / 3600


# Why: no batch for this long, after some came, means the phone stopped sending (#225).
quiet_too_long = timedelta(hours=24)
trail_points = 500
away_metres = 50_000


class Places:
    def __init__(
        self, db: Store, clock: Clock, ids: Ids, issues: Issues, zone: Callable[[], Awaitable[str]]
    ) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self._issues = issues
        self._zone = zone

    async def ingest(self, batch: Batch) -> BatchResult:
        ids = [self._ids.new(p) for _ in batch.visits for p in ("p", "v")]
        repeated, samples, visits, dropped = await self._store.write(
            store.ingest, batch.batch, list(batch.samples), list(batch.visits), ids
        )
        await self._issues.report("places:quiet", None)
        return BatchResult(
            batch=batch.batch, repeated=repeated, samples=samples, visits=visits, dropped=dropped
        )

    async def watch(self) -> None:
        held = await self.held()
        if held.uploaded_at is not None and self._clock.now() - held.uploaded_at > quiet_too_long:
            await self._issues.report(
                "places:quiet",
                Trouble(
                    area="places",
                    title="Your phone hasn't sent where you've been",
                    detail="Nothing has arrived for a day, so your places and days have a gap.",
                    fix="Open Ito on your phone, and check Location is set to Always for it.",
                ),
                at_once=True,
            )

    async def add_photos(self, given: Photos) -> int:
        found = [(p.at, p.latitude, p.longitude) for p in given.photos]
        return await self._store.write(store.add_photos, found)

    async def forget(self, start: dt.date, end: dt.date) -> None:
        lower, upper = await self._bounds(start, end)
        await self._store.write(store.forget, lower, upper)

    async def held(self) -> Held:
        found = await self._store.read(store.held)
        samples, visits, photos, places, first, last, last_point, uploaded, home = found
        return Held(
            samples=samples,
            visits=visits,
            photos=photos,
            places=places,
            first_day=None if first is None else first.date(),
            last_day=None if last is None else last.date(),
            uploaded_at=uploaded,
            last_point_at=last_point,
            home=home,
        )

    async def _bounds(self, start: dt.date, end: dt.date) -> tuple[dt.datetime, dt.datetime]:
        zone = await self._zone()
        return times.day_bounds(start, zone)[0], times.day_bounds(end, zone)[1]

    async def listed(self, start: dt.date | None, end: dt.date | None) -> list[Place]:
        if start is None or end is None:
            return await self._store.read(store.all_places, None, None)
        lower, upper = await self._bounds(start, end)
        return await self._store.read(store.all_places, lower, upper)

    async def page(self, id_: str) -> PlacePage:
        place = await self._store.read(store.find_place, id_)
        if place is None:
            message = f"There's no place {id_}."
            raise NotFoundError(message)
        return PlacePage(place=place, visits=tuple(await self._store.read(store.visits_of, id_)))

    async def edit(self, id_: str, given: PlaceEdit) -> Place:
        if await self._store.read(store.find_place, id_) is None:
            message = f"There's no place {id_}."
            raise NotFoundError(message)
        return await self._store.write(
            store.edit_place, id_, given.name, given.kind, home=given.home, hidden=given.not_a_place
        )

    async def name(self, id_: str, name: str) -> Place:
        named = await self._store.write(store.name_by_kumo, id_, name.strip())
        if named is None:
            message = f"There's no place {id_} you can name: they may have named it."
            raise InvalidError(message)
        return named

    async def move_visit(self, visit: str, given: VisitEdit) -> Visit:
        if (
            given.place is not None
            and await self._store.read(store.find_place, given.place) is None
        ):
            message = f"There's no place {given.place}."
            raise NotFoundError(message)
        moved = await self._store.write(
            store.move_visit, visit, given.place, self._ids.new("p"), given.name
        )
        if moved is None:
            message = f"There's no visit {visit}."
            raise NotFoundError(message)
        return moved

    async def guess(self, id_: str, given: PlaceGuess) -> Place:
        place = await self._store.write(store.guess_place, id_, given)
        if place is None:
            message = f"There's no place {id_}."
            raise NotFoundError(message)
        return place

    async def split(self, id_: str, given: PlaceSplit) -> SplitPlaces:
        name = given.name.strip() if given.name else None
        done = await self._store.write(
            store.split_place, id_, given.visits, self._ids.new("p"), name or None, given.kind
        )
        if isinstance(done, str):
            if done.startswith("There's no place"):
                raise NotFoundError(done)
            raise InvalidError(done)
        return SplitPlaces(place=done[0], split=done[1])

    async def day(self, day: dt.date) -> DayThread:
        lower, upper = await self._bounds(day, day)
        found = await self._store.read(store.visits_between, lower, upper)
        items: list[DayItem] = []
        previous: Visit | None = None
        for visit in found:
            if previous is not None and previous.departed_at is not None:
                minutes = int((visit.arrived_at - previous.departed_at).total_seconds() // 60)
                distance = metres(
                    previous.latitude, previous.longitude, visit.latitude, visit.longitude
                )
                items.append(
                    DayItem(
                        move=Move(minutes=max(minutes, 0), kilometres=round(distance / 1000, 1))
                    )
                )
            place = (
                None
                if visit.place is None
                else await self._store.read(store.find_place, visit.place)
            )
            items.append(DayItem(visit=visit, place=place))
            previous = visit
        return DayThread(day=day, items=tuple(items))

    async def trail(self, day: dt.date) -> Trail:
        lower, upper = await self._bounds(day, day)
        found = await self._store.read(store.points_between, lower, upper)
        step = max(1, len(found) // trail_points)
        shown = [
            TrailPoint(at=at, latitude=lat, longitude=lon) for at, lat, lon, _ in found[::step]
        ]
        return Trail(day=day, points=tuple(shown))

    async def heat(self, start: dt.date, end: dt.date, precision: int) -> Heat:
        lower, upper = await self._bounds(start, end)
        hours: dict[tuple[float, float], float] = {}
        for visit in await self._store.read(store.visits_between, lower, upper):
            key = (round(visit.latitude, precision), round(visit.longitude, precision))
            left = visit.departed_at or visit.arrived_at
            hours[key] = (
                hours.get(key, 0) + max((left - visit.arrived_at).total_seconds(), 0) / 3600
            )
        for _, lat, lon, source in await self._store.read(store.points_between, lower, upper):
            if source == "photo":
                key = (round(lat, precision), round(lon, precision))
                hours[key] = hours.get(key, 0) + 0.25
        most = max(hours.values(), default=1) or 1
        half = 0.5 * 10**-precision
        cells = [
            HeatCell(
                cell=f"{lat},{lon}",
                latitude=lat,
                longitude=lon,
                hours=round(h, 2),
                glow=round(h / most, 3),
                south=round(lat - half, precision + 1),
                west=round(lon - half, precision + 1),
                north=round(lat + half, precision + 1),
                east=round(lon + half, precision + 1),
            )
            for (lat, lon), h in sorted(hours.items())
        ]
        full = round(most, 2)
        return Heat(start=start, end=end, precision=precision, full=full, cells=tuple(cells))

    async def trips(self, start: dt.date, end: dt.date) -> list[Trip]:
        home = await self._store.read(store.home_place)
        if home is None:
            return []
        zone = await self._zone()
        lower, upper = await self._bounds(start, end)
        away: dict[dt.date, list[Visit]] = {}
        for visit in await self._store.read(store.visits_between, lower, upper):
            if metres(home.latitude, home.longitude, visit.latitude, visit.longitude) > away_metres:
                away.setdefault(times.local(visit.arrived_at, zone).date(), []).append(visit)
        found: list[Trip] = []
        days = sorted(away)
        while days:
            run = [days.pop(0)]
            while days and days[0] - run[-1] <= timedelta(days=1):
                run.append(days.pop(0))
            visits = [v for d in run for v in away[d]]
            places = [await self._store.read(store.find_place, v.place) for v in visits if v.place]
            countries = sorted({p.country for p in places if p is not None and p.country})
            cities = sorted({p.locality for p in places if p is not None and p.locality})
            far = max(
                metres(home.latitude, home.longitude, v.latitude, v.longitude) for v in visits
            )
            longest = max(visits, key=_hours)
            lats, lons = [v.latitude for v in visits], [v.longitude for v in visits]
            pad = min_span_degrees / 2
            bounds = TripBounds(
                south=min(lats) - pad,
                west=min(lons) - pad,
                north=max(lats) + pad,
                east=max(lons) + pad,
            )
            found.append(
                Trip(
                    id=run[0],
                    start=run[0],
                    end=run[-1],
                    days=len(run),
                    countries=tuple(countries),
                    cities=tuple(cities),
                    kilometres=int(far // 1000),
                    latitude=longest.latitude,
                    longitude=longest.longitude,
                    bounds=bounds,
                )
            )
        return found

    async def where_was_i(self, day: dt.date) -> str:
        thread = await self.day(day)
        zone = await self._zone()
        lines: list[str] = []
        for item in thread.items:
            if item.move is not None:
                lines.append(f"  moved {item.move.kilometres} km in {item.move.minutes} min")
            elif item.visit is not None:
                visit = item.visit
                shown = (
                    item.place.name or item.place.apple_name or item.place.id
                    if item.place
                    else "one of " + ", ".join(visit.candidates)
                )
                until = (
                    ""
                    if visit.departed_at is None
                    else f" to {times.local(visit.departed_at, zone):%H:%M}"
                )
                start = times.local(visit.arrived_at, zone)
                lines.append(f"- {start:%H:%M}{until} {shown} (visit {visit.id})")
        return "\n".join(lines) or f"No places on {day.isoformat()}."

    async def in_mind(self) -> str:
        zone = await self._zone()
        since = times.start_of_day(self._clock.now(), zone)
        open_visits = await self._store.read(store.unsettled, since - timedelta(days=2))
        if not open_visits:
            return ""
        lines = [
            f"- visit {v.id} at {times.local(v.arrived_at, zone):%a %H:%M}: "
            f"one of {', '.join(v.candidates)}"
            for v in open_visits
        ]
        return (
            "<places>\nVisits whose circle covered several places; settle each from what you know "
            "(chat, calendar, mail, photos, how long, the time) with settle_visit, and ask only "
            "when unsure:\n" + "\n".join(lines) + "\n</places>"
        )
