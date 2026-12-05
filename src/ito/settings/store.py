from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from ito.engine.events import Effort
from ito.settings.models import Compaction, Notifications, Settings, SettingsChange, SettingsRead
from ito.settings.tables import settings
from ito.store.database import Tx, cursor


def read(connection: Connection) -> SettingsRead:
    return SettingsRead(settings=current(connection), cursor=cursor(connection))


def current(connection: Connection) -> Settings:
    row = connection.execute(select(settings)).first()
    if row is None:
        return Settings()
    return Settings(
        lead_name=row.lead_name,
        time_zone=row.time_zone,
        model=row.model,
        effort=None if row.effort is None else Effort(row.effort),
        notifications=Notifications.model_validate_json(row.notifications, strict=False),
        auto_send=row.auto_send,
        compaction=Compaction(allowed=row.compact_allowed, limit=row.compact_limit),
        dream_at=row.dream_at,
    )


def save(tx: Tx, new: Settings) -> Settings:
    values = {
        "lead_name": new.lead_name,
        "time_zone": new.time_zone,
        "model": new.model,
        "effort": new.effort,
        "notifications": new.notifications.model_dump_json(),
        "auto_send": new.auto_send,
        "compact_allowed": new.compaction.allowed,
        "compact_limit": new.compaction.limit,
        "dream_at": new.dream_at,
    }
    upsert = insert(settings).values(id=1, **values)
    tx.execute(upsert.on_conflict_do_update(index_elements=[settings.c.id], set_=values))
    tx.change(SettingsChange(**tx.stamp(), value=new))
    return new


def current_in(tx: Tx) -> Settings:
    return current(tx.connection)
