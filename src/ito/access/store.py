from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from ito.access.models import Access, AccessChange, Mode
from ito.access.tables import access
from ito.store.database import Tx


def current(connection: Connection) -> Access:
    row = connection.execute(select(access)).first()
    return (
        Access(mode=Mode.SANDBOXED) if row is None else Access(mode=Mode(row.mode), since=row.since)
    )


def change(tx: Tx, mode: Mode) -> Access | None:
    if current(tx.connection).mode is mode:
        return None
    since = tx.now if mode is Mode.FULL else None
    values = {"mode": mode, "since": since}
    statement = insert(access).values(id=1, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[access.c.id], set_=values))
    now = Access(mode=mode, since=since)
    tx.change(AccessChange(**tx.stamp(), value=now))
    return now
