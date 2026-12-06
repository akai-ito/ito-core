from sqlalchemy import Connection, Row, delete, select
from sqlalchemy.dialects.sqlite import insert

from ito.store.database import Tx, cursor
from ito.wakeups.models import WakeUp, WakeUpDelete, WakeUpPut, WakeUpsRead
from ito.wakeups.tables import wake_ups


def _wake_up(row: Row[tuple[object, ...]]) -> WakeUp:
    return WakeUp.model_validate_json(row.body, strict=False)


def all_wake_ups(connection: Connection) -> list[WakeUp]:
    rows = connection.execute(select(wake_ups).order_by(wake_ups.c.at, wake_ups.c.id))
    return [_wake_up(row) for row in rows]


def read(connection: Connection) -> WakeUpsRead:
    return WakeUpsRead(wake_ups=tuple(all_wake_ups(connection)), cursor=cursor(connection))


def find(connection: Connection, id_: str) -> WakeUp | None:
    row = connection.execute(select(wake_ups).where(wake_ups.c.id == id_)).first()
    return None if row is None else _wake_up(row)


def save(tx: Tx, wake_up: WakeUp) -> WakeUp:
    values = {"at": wake_up.at, "body": wake_up.model_dump_json()}
    statement = insert(wake_ups).values(id=wake_up.id, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[wake_ups.c.id], set_=values))
    tx.change(WakeUpPut(**tx.stamp(), key=wake_up.id, value=wake_up))
    return wake_up


def remove(tx: Tx, id_: str) -> bool:
    if tx.execute(delete(wake_ups).where(wake_ups.c.id == id_)).rowcount == 0:
        return False
    tx.change(WakeUpDelete(**tx.stamp(), key=id_))
    return True
