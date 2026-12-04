"""Settings in the database: one row, there once anything's been set."""

from sqlalchemy import CheckConstraint, Column, Integer, String, Table

from ito.store.tables import metadata

settings = Table(
    "settings",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("lead_name", String, nullable=False),
    Column("time_zone", String, nullable=False),
    CheckConstraint("id = 1", name="one_row"),
)
