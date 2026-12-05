from sqlalchemy import Column, Index, Integer, LargeBinary, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

# Why: each page is cut into passages with their meaning as a vector, rebuilt when the page
# changes, so recall finds what a page says without reading every page.
passages = Table(
    "passages",
    metadata,
    Column("path", String, primary_key=True),
    Column("position", Integer, primary_key=True),
    Column("text", String, nullable=False),
    Column("vector", LargeBinary, nullable=False),
)

learnt = Table(
    "learnt",
    metadata,
    Column("id", String, primary_key=True),
    Column("at", UtcDateTime, nullable=False),
    Column("text", String, nullable=False),
    Column("address", String, nullable=True),
    Column("version", String, nullable=True),
    Index(None, "at"),
)
