from sqlalchemy import Boolean, Column, Index, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

dreams = Table(
    "dreams",
    metadata,
    Column("id", String, primary_key=True),
    Column("day", String, nullable=False),
    Column("trigger", String, nullable=False),
    Column("started_at", UtcDateTime, nullable=False),
    Column("body", String, nullable=False),
    Index(None, "started_at"),
)

day_notes = Table(
    "day_notes",
    metadata,
    Column("id", String, primary_key=True),
    Column("day", String, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Column("text", String, nullable=False),
    Column("yours", Boolean, nullable=False),
    Index(None, "at"),
)
