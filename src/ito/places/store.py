import datetime as dt
import json
from datetime import datetime, timedelta

from sqlalchemy import Connection, Row, delete, func, insert, select, update

from ito.places.geo import degrees_for, metres
from ito.places.models import (
    Place,
    PlaceGuess,
    PlaceKind,
    Placemark,
    PlacePut,
    Sample,
    Visit,
    VisitIn,
    VisitPut,
)
from ito.places.tables import batches, places, points, visits
from ito.store.database import Tx

radius = 75
# Why: a point less sure than this is GPS noise, not where they were.
worst_accuracy = 200.0
# Why: faster than this between two points is a jump in the signal, unless hours apart (a flight).
fastest = 70.0
flight_gap = timedelta(minutes=10)


class Stats:
    def __init__(
        self, hours: float, count: int, first: datetime | None, last: datetime | None
    ) -> None:
        self.hours, self.count, self.first, self.last = hours, count, first, last


def _stats(
    connection: Connection, place_ids: list[str], start: datetime | None, end: datetime | None
) -> dict[str, Stats]:
    if not place_ids:
        return {}
    ended = func.coalesce(visits.c.departed_at, visits.c.arrived_at)
    query = select(
        visits.c.place,
        visits.c.arrived_at,
        ended.label("ended"),
    ).where(visits.c.place.in_(place_ids))
    if start is not None:
        query = query.where(visits.c.arrived_at >= start)
    if end is not None:
        query = query.where(visits.c.arrived_at < end)
    found: dict[str, Stats] = {}
    for row in connection.execute(query):
        arrived = (
            datetime.fromisoformat(str(row.arrived_at))
            if not isinstance(row.arrived_at, datetime)
            else row.arrived_at
        )
        left = (
            datetime.fromisoformat(str(row.ended))
            if not isinstance(row.ended, datetime)
            else row.ended
        )
        stat = found.setdefault(row.place, Stats(0.0, 0, None, None))
        stat.hours += max((left - arrived).total_seconds(), 0) / 3600
        stat.count += 1
        stat.first = arrived if stat.first is None or arrived < stat.first else stat.first
        stat.last = arrived if stat.last is None or arrived > stat.last else stat.last
    return found


def _place(row: Row[tuple[object, ...]], stat: Stats | None) -> Place:
    return Place(
        id=row.id,
        name=row.name,
        named_by=row.named_by,
        apple_name=row.apple_name,
        guess=None
        if row.guess is None
        else PlaceGuess.model_validate_json(row.guess, strict=False),
        kind=PlaceKind(row.kind),
        home=row.home,
        latitude=row.latitude,
        longitude=row.longitude,
        radius=row.radius,
        hours=round(stat.hours, 1) if stat else 0.0,
        visits=stat.count if stat else 0,
        first_visit=stat.first if stat else None,
        last_visit=stat.last if stat else None,
        locality=row.locality,
        country=row.country,
        country_code=row.country_code,
    )


def _visit(row: Row[tuple[object, ...]]) -> Visit:
    return Visit(
        id=row.id,
        place=row.place,
        candidates=tuple(json.loads(row.candidates)),
        arrived_at=row.arrived_at,
        departed_at=row.departed_at,
        latitude=row.latitude,
        longitude=row.longitude,
        accuracy=row.accuracy,
    )


def find_place(connection: Connection, id_: str) -> Place | None:
    row = connection.execute(select(places).where(places.c.id == id_)).first()
    if row is None:
        return None
    return _place(row, _stats(connection, [id_], None, None).get(id_))


def put_place(tx: Tx, id_: str) -> Place:
    place = find_place(tx.connection, id_)
    if place is None:
        message = f"There's no place {id_}."
        raise LookupError(message)
    tx.change(PlacePut(**tx.stamp(), key=id_, value=place))
    return place


def _put_visit(tx: Tx, id_: str) -> Visit:
    visit = _visit(tx.execute(select(visits).where(visits.c.id == id_)).one())
    tx.change(VisitPut(**tx.stamp(), key=id_, value=visit))
    return visit


def _near(
    connection: Connection, lat: float, lon: float, within: float
) -> list[tuple[float, Row[tuple[object, ...]]]]:
    span = degrees_for(within + 500)
    rows = connection.execute(
        select(places).where(
            (places.c.hidden.is_(False))
            & (places.c.latitude.between(lat - span, lat + span))
            & (places.c.longitude.between(lon - span * 2, lon + span * 2))
        )
    )
    found = [(metres(lat, lon, r.latitude, r.longitude), r) for r in rows]
    return sorted((d, r) for d, r in found if d <= within + r.radius)


def ingest(
    tx: Tx, batch: str, samples: list[Sample], arrived: list[VisitIn], new_id: list[str]
) -> tuple[bool, int, int, int]:
    if tx.execute(select(batches.c.id).where(batches.c.id == batch)).first() is not None:
        return True, 0, 0, 0
    tx.execute(insert(batches).values(id=batch, at=tx.now))
    kept, dropped = _kept(tx, samples)
    for sample in kept:
        tx.execute(
            insert(points).values(
                at=sample.at,
                latitude=sample.latitude,
                longitude=sample.longitude,
                accuracy=sample.accuracy,
                source="phone",
            )
        )
    added = 0
    for given in arrived:
        if given.accuracy > worst_accuracy * 5:
            dropped += 1
            continue
        known = tx.execute(
            select(visits.c.id).where(visits.c.arrived_at == given.arrived_at)
        ).first()
        if known is not None:
            tx.execute(
                update(visits).where(visits.c.id == known.id).values(departed_at=given.departed_at)
            )
            _put_visit(tx, known.id)
            continue
        place, candidates = _settle(tx, given, new_id.pop(0) if new_id else "p_x")
        id_ = new_id.pop(0) if new_id else "v_x"
        tx.execute(
            insert(visits).values(
                id=id_,
                place=place,
                candidates=json.dumps(candidates),
                arrived_at=given.arrived_at,
                departed_at=given.departed_at,
                latitude=given.latitude,
                longitude=given.longitude,
                accuracy=given.accuracy,
            )
        )
        _put_visit(tx, id_)
        if place is not None:
            put_place(tx, place)
        added += 1
    return False, len(kept), added, dropped


def _kept(tx: Tx, samples: list[Sample]) -> tuple[list[Sample], int]:
    last = tx.execute(select(points).order_by(points.c.at.desc()).limit(1)).first()
    previous = None if last is None else (last.at, last.latitude, last.longitude)
    kept: list[Sample] = []
    dropped = 0
    for sample in sorted(samples, key=lambda s: s.at):
        if sample.accuracy > worst_accuracy:
            dropped += 1
            continue
        if previous is not None:
            seconds = (sample.at - previous[0]).total_seconds()
            distance = metres(previous[1], previous[2], sample.latitude, sample.longitude)
            if 0 < seconds < flight_gap.total_seconds() and distance / seconds > fastest:
                dropped += 1
                continue
        kept.append(sample)
        previous = (sample.at, sample.latitude, sample.longitude)
    return kept, dropped


def _settle(tx: Tx, given: VisitIn, new_place: str) -> tuple[str | None, list[str]]:
    near = _near(tx.connection, given.latitude, given.longitude, given.accuracy)
    inside = [r for d, r in near if d <= r.radius]
    if len(near) > 1 and given.accuracy > radius:
        # Why: a circle that covers several places could be any of them; Kumo settles it from
        # what else it knows, and asks only when unsure (#243).
        return None, [r.id for _, r in near]
    if inside:
        return inside[0].id, []
    if near:
        return near[0][1].id, []
    mark = given.placemark or Placemark()
    tx.execute(
        insert(places).values(
            id=new_place,
            name=None,
            named_by=None,
            apple_name=mark.name,
            kind=PlaceKind.UNKNOWN,
            home=False,
            latitude=given.latitude,
            longitude=given.longitude,
            radius=radius,
            locality=mark.locality,
            country=mark.country,
            country_code=mark.country_code,
            hidden=False,
        )
    )
    return new_place, []


def edit_place(
    tx: Tx,
    id_: str,
    name: str | None,
    kind: PlaceKind | None,
    *,
    home: bool | None,
    hidden: bool,
) -> Place:
    values: dict[str, object] = {}
    if name is not None:
        values |= {"name": name.strip() or None, "named_by": "you" if name.strip() else None}
        if name.strip():
            values["guess"] = None
    if kind is not None:
        values["kind"] = kind
    if hidden:
        values["hidden"] = True
    if home is not None:
        if home:
            # Why: one home, chosen by them; setting it here moves it from wherever it was.
            for row in tx.execute(select(places.c.id).where(places.c.home.is_(True))).scalars():
                tx.execute(update(places).where(places.c.id == row).values(home=False))
                put_place(tx, row)
        values["home"] = home
    if values:
        tx.execute(update(places).where(places.c.id == id_).values(**values))
    return put_place(tx, id_)


def name_by_kumo(tx: Tx, id_: str, name: str) -> Place | None:
    row = tx.execute(select(places).where(places.c.id == id_)).first()
    if row is None or row.named_by == "you":
        return None
    tx.execute(
        update(places).where(places.c.id == id_).values(name=name, named_by="kumo", guess=None)
    )
    return put_place(tx, id_)


def guess_place(tx: Tx, id_: str, guess: PlaceGuess) -> Place | None:
    row = tx.execute(select(places).where(places.c.id == id_)).first()
    if row is None:
        return None
    # Why: a guess is only for a place still without a name; one named since drops it.
    kept = None if row.name else guess.model_dump_json()
    if kept != row.guess:
        tx.execute(update(places).where(places.c.id == id_).values(guess=kept))
        return put_place(tx, id_)
    return find_place(tx.connection, id_)


def move_visit(
    tx: Tx, visit: str, place: str | None, new_place: str, name: str | None
) -> Visit | None:
    row = tx.execute(select(visits).where(visits.c.id == visit)).first()
    if row is None:
        return None
    target = place
    if target is None:
        tx.execute(
            insert(places).values(
                id=new_place,
                name=name,
                named_by="you" if name else None,
                apple_name=None,
                kind=PlaceKind.UNKNOWN,
                home=False,
                latitude=row.latitude,
                longitude=row.longitude,
                radius=radius,
                locality=None,
                country=None,
                country_code=None,
                hidden=False,
            )
        )
        target = new_place
    old = row.place
    tx.execute(update(visits).where(visits.c.id == visit).values(place=target, candidates="[]"))
    changed = _put_visit(tx, visit)
    for touched in {old, target} - {None}:
        put_place(tx, str(touched))
    return changed


def split_place(
    tx: Tx, id_: str, chosen: list[str], new_place: str, name: str | None, kind: PlaceKind | None
) -> tuple[Place, Place] | str:
    row = tx.execute(select(places).where(places.c.id == id_)).first()
    if row is None:
        return f"There's no place {id_}."
    at_place = list(tx.execute(select(visits).where(visits.c.place == id_)))
    moving = [v for v in at_place if v.id in set(chosen)]
    staying = [v for v in at_place if v.id not in set(chosen)]
    if len(moving) != len(set(chosen)):
        return "Choose visits that are at this place."
    if not staying:
        return "Leave at least one visit here; to rename the place, change its name instead."
    # Why: each place sits at the middle of its own visits, so a later visit goes to whichever
    # of the two it's nearer.
    tx.execute(
        insert(places).values(
            id=new_place,
            name=name,
            named_by="you" if name else None,
            apple_name=None,
            kind=kind or PlaceKind.UNKNOWN,
            home=False,
            latitude=sum(v.latitude for v in moving) / len(moving),
            longitude=sum(v.longitude for v in moving) / len(moving),
            radius=row.radius,
            locality=row.locality,
            country=row.country,
            country_code=row.country_code,
            hidden=False,
        )
    )
    tx.execute(
        update(places)
        .where(places.c.id == id_)
        .values(
            latitude=sum(v.latitude for v in staying) / len(staying),
            longitude=sum(v.longitude for v in staying) / len(staying),
        )
    )
    tx.execute(
        update(visits)
        .where(visits.c.id.in_([v.id for v in moving]))
        .values(place=new_place, candidates="[]")
    )
    for visit in moving:
        _put_visit(tx, visit.id)
    return put_place(tx, id_), put_place(tx, new_place)


def all_places(connection: Connection, start: datetime | None, end: datetime | None) -> list[Place]:
    rows = list(connection.execute(select(places).where(places.c.hidden.is_(False))))
    stats = _stats(connection, [r.id for r in rows], start, end)
    found = [_place(r, stats.get(r.id)) for r in rows]
    if start is not None:
        found = [p for p in found if p.visits]
    return sorted(found, key=lambda p: -p.hours)


def visits_between(connection: Connection, start: datetime, end: datetime) -> list[Visit]:
    rows = connection.execute(
        select(visits)
        .where((visits.c.arrived_at >= start) & (visits.c.arrived_at < end))
        .order_by(visits.c.arrived_at)
    )
    return [_visit(r) for r in rows]


def visits_of(connection: Connection, place: str, limit: int = 30) -> list[Visit]:
    rows = connection.execute(
        select(visits)
        .where(visits.c.place == place)
        .order_by(visits.c.arrived_at.desc())
        .limit(limit)
    )
    return [_visit(r) for r in rows]


def points_between(
    connection: Connection, start: datetime, end: datetime
) -> list[tuple[datetime, float, float, str]]:
    rows = connection.execute(
        select(points).where((points.c.at >= start) & (points.c.at < end)).order_by(points.c.at)
    )
    return [(r.at, r.latitude, r.longitude, r.source) for r in rows]


def add_photos(tx: Tx, given: list[tuple[datetime, float, float]]) -> int:
    for at, lat, lon in given:
        tx.execute(
            insert(points).values(at=at, latitude=lat, longitude=lon, accuracy=50.0, source="photo")
        )
    return len(given)


def forget(tx: Tx, start: datetime, end: datetime) -> tuple[int, int]:
    gone_points = tx.execute(
        delete(points).where((points.c.at >= start) & (points.c.at < end))
    ).rowcount
    gone_visits = tx.execute(
        delete(visits).where((visits.c.arrived_at >= start) & (visits.c.arrived_at < end))
    ).rowcount
    return gone_points, gone_visits


def held(
    connection: Connection,
) -> tuple[
    int,
    int,
    int,
    int,
    datetime | None,
    datetime | None,
    datetime | None,
    datetime | None,
    str | None,
]:
    count_points = connection.execute(
        select(func.count()).where(points.c.source == "phone")
    ).scalar_one()
    count_photos = connection.execute(
        select(func.count()).where(points.c.source == "photo")
    ).scalar_one()
    count_visits = connection.execute(select(func.count()).select_from(visits)).scalar_one()
    count_places = connection.execute(
        select(func.count()).where(places.c.hidden.is_(False))
    ).scalar_one()
    first = connection.execute(select(func.min(points.c.at))).scalar()
    last = connection.execute(select(func.max(points.c.at))).scalar()
    uploaded = connection.execute(select(func.max(batches.c.at))).scalar()
    home = connection.execute(select(places.c.id).where(places.c.home.is_(True))).scalar()
    return count_points, count_visits, count_photos, count_places, first, last, last, uploaded, home


def home_place(connection: Connection) -> Place | None:
    row = connection.execute(select(places).where(places.c.home.is_(True))).first()
    return None if row is None else _place(row, None)


def unsettled(connection: Connection, since: datetime) -> list[Visit]:
    rows = connection.execute(
        select(visits)
        .where((visits.c.place.is_(None)) & (visits.c.arrived_at >= since))
        .order_by(visits.c.arrived_at)
    )
    return [_visit(r) for r in rows]


def day_of(at: datetime) -> dt.date:
    return at.date()
