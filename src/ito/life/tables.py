from sqlalchemy import Column, Index, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

# Why: Kumo's lines in Life are kept under their key with a hash of what they were written from,
# so a line is written again only once what it reads changes; `at` is when it was last asked for.
life_lines = Table(
    "life_lines",
    metadata,
    Column("key", String, primary_key=True),
    Column("basis", String, nullable=False),
    Column("body", String, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Index(None, "at"),
)
