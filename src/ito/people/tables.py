from sqlalchemy import CheckConstraint, Column, Integer, String, Table

from ito.store.tables import metadata

circle_order = Table(
    "circle_order",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("circles", String, nullable=False),
    CheckConstraint("id = 1", name="one_row"),
)
