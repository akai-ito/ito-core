import json
from datetime import datetime

from sqlalchemy import Connection, delete, select
from sqlalchemy.dialects.sqlite import insert

from ito.background.models import Pause, PauseChange
from ito.background.tables import pause
from ito.store.database import Tx


def read_pause(connection: Connection) -> tuple[Pause, list[str]] | None:
    row = connection.execute(select(pause)).first()
    if row is None:
        return None
    return Pause(since=row.since, until=row.until, known=row.known), json.loads(row.missed)


def save_pause(tx: Tx, since: datetime, until: datetime, missed: list[str], *, known: bool) -> None:
    values = {"since": since, "until": until, "known": known, "missed": json.dumps(missed)}
    statement = insert(pause).values(id=1, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[pause.c.id], set_=values))
    shown = Pause(since=since, until=until, known=known)
    tx.change(PauseChange(**tx.stamp(), value=shown))


def end_pause(tx: Tx) -> None:
    if tx.execute(delete(pause)).rowcount:
        tx.change(PauseChange(**tx.stamp(), value=None))
