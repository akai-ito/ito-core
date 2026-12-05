from sqlalchemy import Connection, delete, select
from sqlalchemy.dialects.sqlite import insert

from ito.push.models import Device, DeviceDelete, DevicePut, DeviceRegistration, Environment
from ito.push.tables import devices
from ito.store.database import Tx


def register(tx: Tx, id_: str, given: DeviceRegistration) -> Device:
    values = {
        "token": given.token.lower(),
        "environment": given.environment,
        "registered_at": tx.now,
    }
    statement = insert(devices).values(id=id_, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[devices.c.id], set_=values))
    device = Device(id=id_, environment=given.environment, registered_at=tx.now)
    tx.change(DevicePut(**tx.stamp(), key=id_, value=device))
    return device


def forget(tx: Tx, id_: str) -> bool:
    if tx.execute(delete(devices).where(devices.c.id == id_)).rowcount == 0:
        return False
    tx.change(DeviceDelete(**tx.stamp(), key=id_))
    return True


def tokens(connection: Connection) -> list[tuple[str, str, Environment]]:
    rows = connection.execute(select(devices).order_by(devices.c.registered_at))
    return [(row.id, row.token, Environment(row.environment)) for row in rows]
