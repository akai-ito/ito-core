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

# Why: a pairing code works once, for five minutes; only its hash is kept, with the device that
# used it, so ito pair can say who paired.
pairing_codes = Table(
    "pairing_codes",
    metadata,
    Column("hash", String, primary_key=True),
    Column("expires_at", UtcDateTime, nullable=False),
    Column("device_name", String, nullable=True),
)
