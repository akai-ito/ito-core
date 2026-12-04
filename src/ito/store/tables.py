"""The schema's shared registry, and the store's own table: the feed of changes."""

from sqlalchemy import Column, Index, Integer, MetaData, String, Table

from ito.core.sqltypes import UtcDateTime

# Every domain declares its tables on this one registry, so Alembic sees the whole schema. The
# naming convention gives constraints stable names, which SQLite migrations need to alter them.
metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

# One row per change the app should hear about, written in the same transaction as the change.
# AUTOINCREMENT means an id is never reused, even after old rows are pruned, so a cursor always
# means the same point in time.
changes = Table(
    "changes",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("at", UtcDateTime, nullable=False),
    Column("kind", String, nullable=False),
    Column("body", String, nullable=False),
    Index(None, "at"),
    sqlite_autoincrement=True,
)
