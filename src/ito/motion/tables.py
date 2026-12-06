from sqlalchemy import Column, ForeignKey, Index, Integer, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

motions = Table(
    "motions",
    metadata,
    Column("id", String, primary_key=True),
    Column("kind", String, nullable=False),
    Column("card", String, nullable=False),
    Column("content", String, nullable=False),
    Column("state", String, nullable=False),
    Column("status", String, nullable=False),
    Column("version", Integer, nullable=False),
    Column("started_at", UtcDateTime, nullable=False),
    Column("changed_at", UtcDateTime, nullable=False),
    Column("done_at", UtcDateTime, nullable=True),
    Column("outcome", String, nullable=True),
    Column("merged_into", String, nullable=True),
    # Why: the main-chat message Kumo was answering when it started the thing, to scroll back to.
    Column("position", Integer, nullable=True),
    Index(None, "status", "changed_at"),
)

# Why: every version is kept, so a wrong change can be undone and an old one read.
motion_versions = Table(
    "motion_versions",
    metadata,
    Column("motion", String, ForeignKey("motions.id", ondelete="CASCADE"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("at", UtcDateTime, nullable=False),
    Column("note", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("card", String, nullable=False),
    Column("content", String, nullable=False),
    Column("position", Integer, nullable=True),
)
