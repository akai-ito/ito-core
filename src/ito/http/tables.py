from sqlalchemy import Column, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

tokens = Table(
    "tokens",
    metadata,
    Column("hash", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
)
