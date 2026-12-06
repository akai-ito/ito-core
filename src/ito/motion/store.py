import json
from datetime import datetime

from pydantic import JsonValue
from sqlalchemy import Connection, Row, delete, insert, select, update

from ito.conversation.store import came_from
from ito.motion.models import (
    Motion,
    MotionDelete,
    MotionOutcome,
    MotionPut,
    MotionStatus,
    Salience,
    WhatChanged,
)
from ito.motion.tables import motion_versions, motions
from ito.store.database import Tx

type Fields = dict[str, JsonValue]


def _motion(row: Row[tuple[object, ...]]) -> Motion:
    card = json.loads(row.card)
    return Motion(
        id=row.id,
        kind=row.kind,
        title=card["title"],
        summary=card["summary"],
        status=MotionStatus(row.status),
        pinned=bool(card.get("pinned", row.status == MotionStatus.ACTIVE)),
        salience=Salience(card.get("salience", "normal")),
        version=row.version,
        started_at=row.started_at,
        changed_at=row.changed_at,
        done_at=row.done_at,
        outcome=None if row.outcome is None else MotionOutcome(row.outcome),
        merged_into=row.merged_into,
        position=row.position,
    )


class Saved:
    def __init__(self, row: Row[tuple[object, ...]]) -> None:
        self.motion = _motion(row)
        self.card: Fields = json.loads(row.card)
        self.content: Fields = json.loads(row.content)
        self.state: Fields = json.loads(row.state)


def find(connection: Connection, id_: str) -> Saved | None:
    row = connection.execute(select(motions).where(motions.c.id == id_)).first()
    return None if row is None else Saved(row)


def listed(connection: Connection) -> list[Motion]:
    rows = connection.execute(select(motions).order_by(motions.c.changed_at.desc()))
    return [_motion(row) for row in rows]


def active(connection: Connection) -> list[Saved]:
    rows = connection.execute(
        select(motions)
        .where(motions.c.status == MotionStatus.ACTIVE)
        .order_by(motions.c.started_at)
    )
    return [Saved(row) for row in rows]


def _put(tx: Tx, id_: str) -> Motion:
    motion = _motion(tx.execute(select(motions).where(motions.c.id == id_)).one())
    tx.change(MotionPut(**tx.stamp(), key=id_, value=motion))
    return motion


def _version(tx: Tx, id_: str, version: int, note: str, thread: str | None) -> None:
    row = tx.execute(select(motions).where(motions.c.id == id_)).one()
    tx.execute(
        insert(motion_versions).values(
            motion=id_,
            version=version,
            at=tx.now,
            note=note,
            kind=row.kind,
            card=row.card,
            content=row.content,
            position=came_from(tx.connection, thread),
        )
    )


def start(
    tx: Tx, id_: str, kind: str, card: Fields, content: Fields, note: str, thread: str | None
) -> Motion:
    tx.execute(
        insert(motions).values(
            id=id_,
            kind=kind,
            card=json.dumps(card),
            content=json.dumps(content),
            state="{}",
            status=MotionStatus.ACTIVE,
            version=1,
            started_at=tx.now,
            changed_at=tx.now,
            position=came_from(tx.connection, thread),
        )
    )
    _version(tx, id_, 1, note, thread)
    return _put(tx, id_)


def save(
    tx: Tx,
    id_: str,
    kind: str,
    card: Fields,
    content: Fields,
    state: Fields,
    note: str,
    thread: str | None,
) -> Motion:
    version = int(tx.execute(select(motions.c.version).where(motions.c.id == id_)).scalar_one()) + 1
    tx.execute(
        update(motions)
        .where(motions.c.id == id_)
        .values(
            kind=kind,
            card=json.dumps(card),
            content=json.dumps(content),
            state=json.dumps(state),
            version=version,
            changed_at=tx.now,
        )
    )
    _version(tx, id_, version, note, thread)
    return _put(tx, id_)


def tap(tx: Tx, id_: str, state: Fields) -> Motion:
    tx.execute(
        update(motions)
        .where(motions.c.id == id_)
        .values(state=json.dumps(state), changed_at=tx.now)
    )
    return _put(tx, id_)


def finish(
    tx: Tx,
    id_: str,
    outcome: MotionOutcome,
    merged_into: str | None,
    card: Fields,
    note: str,
    thread: str | None,
) -> Motion:
    tx.execute(
        update(motions)
        .where(motions.c.id == id_)
        .values(
            status=MotionStatus.DONE,
            outcome=outcome,
            merged_into=merged_into,
            card=json.dumps(card | {"pinned": False}),
            done_at=tx.now,
            changed_at=tx.now,
        )
    )
    version = int(tx.execute(select(motions.c.version).where(motions.c.id == id_)).scalar_one())
    tx.execute(update(motions).where(motions.c.id == id_).values(version=version + 1))
    _version(tx, id_, version + 1, note, thread)
    return _put(tx, id_)


def forget(tx: Tx, id_: str) -> bool:
    tx.execute(delete(motion_versions).where(motion_versions.c.motion == id_))
    if tx.execute(delete(motions).where(motions.c.id == id_)).rowcount == 0:
        return False
    tx.change(MotionDelete(**tx.stamp(), key=id_))
    return True


def version_of(connection: Connection, id_: str, version: int) -> tuple[str, Fields, Fields] | None:
    row = connection.execute(
        select(motion_versions).where(
            (motion_versions.c.motion == id_) & (motion_versions.c.version == version)
        )
    ).first()
    return None if row is None else (row.kind, json.loads(row.card), json.loads(row.content))


def notes_since(connection: Connection, id_: str, since: datetime) -> list[tuple[datetime, str]]:
    rows = connection.execute(
        select(motion_versions.c.at, motion_versions.c.note)
        .where((motion_versions.c.motion == id_) & (motion_versions.c.at >= since))
        .order_by(motion_versions.c.version)
    )
    return [(row.at, row.note) for row in rows]


def recent_notes(
    connection: Connection, id_: str, limit: int = 5
) -> list[tuple[int, datetime, str]]:
    rows = connection.execute(
        select(motion_versions.c.version, motion_versions.c.at, motion_versions.c.note)
        .where(motion_versions.c.motion == id_)
        .order_by(motion_versions.c.version.desc())
        .limit(limit)
    )
    return [(row.version, row.at, row.note) for row in rows]


def changes(connection: Connection, id_: str, limit: int = 20) -> list[WhatChanged]:
    rows = connection.execute(
        select(
            motion_versions.c.version,
            motion_versions.c.at,
            motion_versions.c.note,
            motion_versions.c.position,
        )
        .where(motion_versions.c.motion == id_)
        .order_by(motion_versions.c.version.desc())
        .limit(limit)
    )
    return [WhatChanged(version=r.version, at=r.at, note=r.note, position=r.position) for r in rows]
