from sqlalchemy import Column, Index, Integer, MetaData, String, Table

from ito.core.sqltypes import UtcDateTime

# Why: one registry, so Alembic sees the whole schema; stable constraint names, because SQLite
# migrations alter tables by name.
metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

# Why: AUTOINCREMENT never reuses an id, even after pruning, so a cursor always means the same
# point in time.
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
