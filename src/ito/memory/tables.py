from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Index,
    Integer,
    LargeBinary,
    String,
    Table,
    text,
)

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

# Why: who signed in to Ito Memory, the repository it found or made, and its renewable token: the
# backup carries on by itself after a restart.
memory_backup = Table(
    "memory_backup",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("login", String, nullable=True),
    Column("user_id", Integer, nullable=True),
    Column("repository_id", Integer, nullable=True),
    Column("created", Boolean, nullable=False, server_default=text("0")),
    Column("is_on", Boolean, nullable=False, server_default=text("0")),
    Column("token", String, nullable=True),
    Column("pushed_at", UtcDateTime, nullable=True),
    CheckConstraint("id = 1", name="one_row"),
)
