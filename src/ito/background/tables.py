from sqlalchemy import Boolean, CheckConstraint, Column, Integer, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

# Why: a pause outlives a restart, so the server comes back still waiting, and catches up after.
pause = Table(
    "background_pause",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("since", UtcDateTime, nullable=False),
    Column("until", UtcDateTime, nullable=False),
    Column("known", Boolean, nullable=False),
    Column("missed", String, nullable=False),
    CheckConstraint("id = 1", name="one_row"),
)
