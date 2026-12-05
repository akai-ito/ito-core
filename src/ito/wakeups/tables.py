from sqlalchemy import Column, Index, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

wake_ups = Table(
    "wake_ups",
    metadata,
    Column("id", String, primary_key=True),
    Column("at", UtcDateTime, nullable=False),
    Column("body", String, nullable=False),
    Index(None, "at"),
)
