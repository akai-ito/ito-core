from sqlalchemy import CheckConstraint, Column, Integer, String, Table

from ito.store.tables import metadata

settings = Table(
    "settings",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("lead_name", String, nullable=False),
    Column("time_zone", String, nullable=False),
    Column("model", String, nullable=True),
    Column("effort", String, nullable=True),
    CheckConstraint("id = 1", name="one_row"),
)
