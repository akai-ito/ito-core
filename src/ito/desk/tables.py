from sqlalchemy import Boolean, CheckConstraint, Column, Index, Integer, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

done = Table(
    "done",
    metadata,
    Column("id", String, primary_key=True),
    Column("at", UtcDateTime, nullable=False),
    Column("text", String, nullable=False),
    Column("reason", String, nullable=True),
    Column("quiet", Boolean, nullable=False),
    Column("undo", String, nullable=True),
    Column("undone_at", UtcDateTime, nullable=True),
    Column("wrong_at", UtcDateTime, nullable=True),
    Column("wrong_text", String, nullable=True),
    Column("refs", String, nullable=False),
    Index(None, "at"),
)

cards = Table(
    "cards",
    metadata,
    Column("id", String, primary_key=True),
    Column("kind", String, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Column("until", UtcDateTime, nullable=True),
    Column("changed_at", UtcDateTime, nullable=True),
    Column("state", String, nullable=False),
    Column("answer", String, nullable=True),
    Column("body", String, nullable=False),
)

desk_line = Table(
    "desk_line",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("text", String, nullable=False),
    Column("mood", String, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    CheckConstraint("id = 1", name="one_row"),
)
