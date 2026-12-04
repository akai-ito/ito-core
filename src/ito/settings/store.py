"""Reading and saving settings."""

from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from ito.settings.models import Settings, SettingsChange, SettingsRead
from ito.settings.tables import settings
from ito.store.database import Tx, cursor


def read(connection: Connection) -> SettingsRead:
    row = connection.execute(select(settings.c.lead_name, settings.c.time_zone)).first()
    found = (
        Settings() if row is None else Settings(lead_name=row.lead_name, time_zone=row.time_zone)
    )
    return SettingsRead(settings=found, cursor=cursor(connection))


def save(tx: Tx, new: Settings) -> Settings:
    values = {"lead_name": new.lead_name, "time_zone": new.time_zone}
    upsert = insert(settings).values(id=1, **values)
    tx.execute(upsert.on_conflict_do_update(index_elements=[settings.c.id], set_=values))
    tx.change(SettingsChange(**tx.stamp(), value=new))
    return new
