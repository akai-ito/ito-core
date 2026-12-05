from sqlalchemy import Column, Index, String, Table

from ito.store.tables import metadata

# Why: a copy of their contacts, refreshed from iCloud, so a search is a query, not a download.
contacts = Table(
    "contacts",
    metadata,
    Column("uid", String, primary_key=True),
    Column("href", String, nullable=False),
    Column("etag", String, nullable=True),
    Column("card", String, nullable=False),
    Column("name", String, nullable=False),
    Column("search", String, nullable=False),
    Index(None, "name"),
)
