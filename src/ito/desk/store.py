import datetime as dt
import json
from datetime import datetime

from pydantic import JsonValue
from sqlalchemy import Connection, Row, delete, func, insert, select, update
from sqlalchemy.dialects.sqlite import insert as upsert

from ito.core import times
from ito.desk.models import (
    Card,
    CardAnswer,
    CardDelete,
    CardKind,
    CardOption,
    CardPut,
    CardState,
    DeskLine,
    DeskLineChange,
    DeskRead,
    DoneChange,
    DoneDay,
    DoneEntry,
    DoneMail,
    NewCard,
    NewDone,
    Slot,
)
from ito.desk.tables import cards, desk_line, done
from ito.places.weather import current_ambient
from ito.settings.store import current
from ito.store.database import Tx, cursor
from ito.wakeups.store import all_wake_ups

_refs = ("mail", "event", "motion", "track", "dream")


def _done(row: Row[tuple[object, ...]]) -> DoneEntry:
    refs = json.loads(row.refs)
    mail = refs.get("mail")
    return DoneEntry(
        id=row.id,
        at=row.at,
        text=row.text,
        reason=row.reason,
        quiet=row.quiet,
        undo=row.undo is not None and row.undone_at is None,
        undone_at=row.undone_at,
        wrong_at=row.wrong_at,
        mail=None if mail is None else DoneMail.model_validate(mail),
        event=refs.get("event"),
        motion=refs.get("motion"),
        track=refs.get("track"),
        dream=refs.get("dream"),
    )


def _put_done(tx: Tx, id_: str) -> DoneEntry:
    entry = _done(tx.execute(select(done).where(done.c.id == id_)).one())
    tx.change(DoneChange(**tx.stamp(), key=entry.id, value=entry))
    return entry


def add_done(tx: Tx, id_: str, new: NewDone) -> DoneEntry:
    refs = new.model_dump(include=set(_refs), exclude_none=True)
    tx.execute(
        insert(done).values(
            id=id_,
            at=tx.now,
            text=new.text[:200],
            reason=None if new.reason is None else new.reason[:400],
            quiet=new.quiet,
            undo=None if new.undo is None else json.dumps(new.undo),
            refs=json.dumps(refs),
        )
    )
    return _put_done(tx, id_)


def find_done(
    connection: Connection, id_: str
) -> tuple[DoneEntry, dict[str, JsonValue] | None] | None:
    row = connection.execute(select(done).where(done.c.id == id_)).first()
    if row is None:
        return None
    payload = None if row.undo is None or row.undone_at is not None else json.loads(row.undo)
    return _done(row), payload


def rewrite_done(tx: Tx, id_: str, text: str, *, keep_undo: bool) -> DoneEntry:
    values: dict[str, object] = {"text": text[:200]}
    if not keep_undo:
        values["undo"] = None
    tx.execute(update(done).where(done.c.id == id_).values(**values))
    return _put_done(tx, id_)


def mark_undone(tx: Tx, id_: str) -> DoneEntry:
    tx.execute(update(done).where(done.c.id == id_).values(undone_at=tx.now))
    return _put_done(tx, id_)


def mark_wrong(tx: Tx, id_: str, words: str | None) -> DoneEntry | None:
    found = tx.execute(
        update(done).where(done.c.id == id_).values(wrong_at=tx.now, wrong_text=words)
    )
    if found.rowcount == 0:
        return None
    return _put_done(tx, id_)


def done_between(connection: Connection, start: datetime, end: datetime) -> list[DoneEntry]:
    query = select(done).where((done.c.at >= start) & (done.c.at < end))
    return [_done(row) for row in connection.execute(query.order_by(done.c.at.desc(), done.c.id))]


def handled_since(connection: Connection, start: datetime) -> int:
    counted = (done.c.at >= start) & (done.c.quiet.is_(False))
    counted &= func.json_extract(done.c.refs, "$.dream").is_(None)
    return int(connection.execute(select(func.count()).where(counted)).scalar_one())


def _card(row: Row[tuple[object, ...]]) -> Card:
    body = json.loads(row.body)
    return Card(
        id=row.id,
        kind=CardKind(row.kind),
        at=row.at,
        until=row.until,
        changed_at=row.changed_at,
        title=body["title"],
        options=tuple(CardOption.model_validate(o) for o in body.get("options", [])),
        allows_text=body.get("allows_text", False),
        state=CardState(row.state),
        answer=None if row.answer is None else CardAnswer.model_validate_json(row.answer),
        motion=body.get("motion"),
        text=body.get("text"),
        purpose=body.get("purpose"),
        slots=tuple(Slot.model_validate(s, strict=False) for s in body.get("slots", [])),
        detail=body.get("detail"),
    )


def _body(new: NewCard) -> str:
    return new.model_dump_json(exclude={"kind", "until"}, exclude_none=True)


def _put_card(tx: Tx, id_: str) -> Card:
    card = _card(tx.execute(select(cards).where(cards.c.id == id_)).one())
    tx.change(CardPut(**tx.stamp(), key=card.id, value=card))
    return card


def add_card(tx: Tx, id_: str, new: NewCard) -> Card:
    tx.execute(
        insert(cards).values(
            id=id_,
            kind=new.kind,
            at=tx.now,
            until=new.until,
            state=CardState.WAITING,
            body=_body(new),
        )
    )
    return _put_card(tx, id_)


def change_card(tx: Tx, id_: str, new: NewCard) -> Card:
    tx.execute(
        update(cards)
        .where(cards.c.id == id_)
        .values(kind=new.kind, until=new.until, changed_at=tx.now, body=_body(new))
    )
    return _put_card(tx, id_)


def set_card_state(tx: Tx, id_: str, state: CardState, answer: CardAnswer | None) -> Card:
    stored = None if answer is None else answer.model_dump_json(exclude_none=True)
    tx.execute(update(cards).where(cards.c.id == id_).values(state=state, answer=stored))
    return _put_card(tx, id_)


def remove_card(tx: Tx, id_: str) -> bool:
    if tx.execute(delete(cards).where(cards.c.id == id_)).rowcount == 0:
        return False
    tx.change(CardDelete(**tx.stamp(), key=id_))
    return True


def find_card(connection: Connection, id_: str) -> Card | None:
    row = connection.execute(select(cards).where(cards.c.id == id_)).first()
    return None if row is None else _card(row)


def waiting(connection: Connection) -> list[Card]:
    rows = connection.execute(select(cards).order_by(cards.c.at, cards.c.id))
    return [_card(row) for row in rows]


def passed(connection: Connection, now: datetime) -> list[Card]:
    gone = (cards.c.until <= now) & (cards.c.state == CardState.WAITING)
    return [_card(row) for row in connection.execute(select(cards).where(gone))]


def next_until(connection: Connection) -> datetime | None:
    query = select(func.min(cards.c.until)).where(cards.c.state == CardState.WAITING)
    found = connection.execute(query).scalar()
    return None if found is None else _card_time(found)


def _card_time(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


def line(connection: Connection) -> DeskLine | None:
    row = connection.execute(select(desk_line)).first()
    return None if row is None else DeskLine(text=row.text, mood=row.mood, at=row.at)


def set_line(tx: Tx, text: str | None, mood: str) -> DeskLine | None:
    if text is None:
        tx.execute(delete(desk_line))
        shown = None
    else:
        values = {"text": text, "mood": mood, "at": tx.now}
        statement = upsert(desk_line).values(id=1, **values)
        tx.execute(statement.on_conflict_do_update(index_elements=[desk_line.c.id], set_=values))
        shown = DeskLine(text=text, mood=mood, at=tx.now)
    tx.change(DeskLineChange(**tx.stamp(), value=shown))
    return shown


def read_desk(connection: Connection, now: datetime) -> DeskRead:
    zone = current(connection).time_zone
    return DeskRead(
        line=line(connection),
        plans=tuple(all_wake_ups(connection)),
        waiting=tuple(waiting(connection)),
        handled=handled_since(connection, times.start_of_day(now, zone)),
        ambient=current_ambient(connection),
        cursor=cursor(connection),
    )


def read_day(connection: Connection, day: dt.date | None, now: datetime) -> DoneDay:
    zone = current(connection).time_zone
    shown = day or times.local(now, zone).date()
    start, end = times.day_bounds(shown, zone)
    entries = done_between(connection, start, end)
    return DoneDay(day=shown, entries=tuple(entries), cursor=cursor(connection))
