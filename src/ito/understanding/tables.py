from sqlalchemy import Column, Index, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

tracks = Table(
    "tracks",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=False, unique=True),
    Column("since", UtcDateTime, nullable=False),
    Column("body", String, nullable=False),
)

questions = Table(
    "questions",
    metadata,
    Column("id", String, primary_key=True),
    Column("state", String, nullable=False),
    Column("changed_at", UtcDateTime, nullable=False),
    Column("body", String, nullable=False),
    Index(None, "state", "changed_at"),
)
