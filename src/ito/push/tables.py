from sqlalchemy import Column, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

devices = Table(
    "devices",
    metadata,
    Column("id", String, primary_key=True),
    Column("token", String, nullable=False),
    Column("environment", String, nullable=False),
    Column("registered_at", UtcDateTime, nullable=False),
)
