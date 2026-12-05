from sqlalchemy import CheckConstraint, Column, Integer, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

access = Table(
    "access",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("mode", String, nullable=False),
    Column("since", UtcDateTime, nullable=True),
    CheckConstraint("id = 1", name="one_row"),
)
