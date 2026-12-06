from sqlalchemy import Boolean, CheckConstraint, Column, Integer, String, Table, text

from ito.store.tables import metadata

settings = Table(
    "settings",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("lead_name", String, nullable=False),
    Column("time_zone", String, nullable=False),
    Column("model", String, nullable=True),
    Column("effort", String, nullable=True),
    Column("notifications", String, nullable=False, server_default=text("'{}'")),
    Column("auto_send", Boolean, nullable=False, server_default=text("0")),
    Column("compact_allowed", Boolean, nullable=False, server_default=text("1")),
    Column("compact_limit", Integer, nullable=True),
    Column("dream_at", String, nullable=False, server_default=text("'04:00'")),
    CheckConstraint("id = 1", name="one_row"),
)
