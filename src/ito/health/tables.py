from sqlalchemy import Column, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

issues = Table(
    "issues",
    metadata,
    Column("id", String, primary_key=True),
    Column("area", String, nullable=False),
    Column("title", String, nullable=False),
    Column("detail", String, nullable=False),
    Column("fix", String, nullable=False),
    Column("since", UtcDateTime, nullable=False),
)
