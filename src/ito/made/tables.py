from sqlalchemy import Column, Index, Integer, String, Table, text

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
    Column("position", Integer, nullable=True),
    # Why: when each item was ticked, beside ticks, so the page says when you did it.
    Column("ticked_at", String, nullable=False, server_default=text("'{}'")),
    Index(None, "changed_at"),
)
