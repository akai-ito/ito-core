from sqlalchemy import Column, ForeignKey, Index, Integer, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

attachments = Table(
    "attachments",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("media_type", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("size", Integer, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Column("path", String, nullable=False),
    Column("width", Integer, nullable=True),
    Column("height", Integer, nullable=True),
    Index(None, "kind", "at"),
)

message_attachments = Table(
    "message_attachments",
    metadata,
    Column("message", String, ForeignKey("messages.id"), primary_key=True),
    Column("attachment", String, ForeignKey("attachments.id"), primary_key=True),
    Column("position", Integer, nullable=False),
    Index(None, "attachment"),
)

uploads = Table(
    "uploads",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("media_type", String, nullable=False),
    Column("size", Integer, nullable=False),
    Column("received", Integer, nullable=False),
    Column("expires_at", UtcDateTime, nullable=False),
    Column("attachment", String, nullable=True),
)

shown_files = Table(
    "shown_files",
    metadata,
    Column("id", String, primary_key=True),
    Column("name", String, nullable=False),
    Column("path", String, nullable=False, unique=True),
    Column("changed_at", UtcDateTime, nullable=False),
)

file_versions = Table(
    "file_versions",
    metadata,
    Column("file", String, ForeignKey("shown_files.id"), primary_key=True),
    Column("attachment", String, ForeignKey("attachments.id"), primary_key=True),
    Column("note", String, nullable=True),
    Column("at", UtcDateTime, nullable=False),
)
