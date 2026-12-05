from sqlalchemy import Column, Index, Integer, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

made = Table(
    "made",
    metadata,
    Column("id", String, primary_key=True),
    Column("card", String, nullable=False),
    Column("content", String, nullable=False),
    Column("ticks", String, nullable=False),
    Column("version", Integer, nullable=False),
    Column("made_at", UtcDateTime, nullable=False),
    Column("changed_at", UtcDateTime, nullable=False),
    Column("thread", String, nullable=True),
    Index(None, "changed_at"),
)
