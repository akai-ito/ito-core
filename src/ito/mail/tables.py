from sqlalchemy import Column, Index, Integer, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

mail_accounts = Table(
    "mail_accounts",
    metadata,
    Column("id", String, primary_key=True),
    Column("provider", String, nullable=False),
    Column("address", String, nullable=False),
    Column("name", String, nullable=True),
    Column("aliases", String, nullable=False),
    Column("servers", String, nullable=False),
    Column("watermark", Integer, nullable=False),
    Column("last_mail_at", UtcDateTime, nullable=True),
)

# Why: Kumo names a mail by its Message-ID; this remembers where each one seen lives, so finding
# it again doesn't mean searching every folder.
mail_index = Table(
    "mail_index",
    metadata,
    Column("account", String, primary_key=True),
    Column("message_id", String, primary_key=True),
    Column("folder", String, nullable=False),
    Column("uid", Integer, nullable=False),
)

mail_blocked = Table(
    "mail_blocked",
    metadata,
    Column("account", String, primary_key=True),
    Column("address", String, primary_key=True),
    Column("at", UtcDateTime, nullable=False),
)

mail_sends = Table(
    "mail_sends",
    metadata,
    Column("id", String, primary_key=True),
    Column("account", String, nullable=False),
    Column("raw", String, nullable=False),
    Column("due", UtcDateTime, nullable=False),
    Column("state", String, nullable=False),
    Column("done", String, nullable=False),
    Column("summary", String, nullable=False),
    Column("draft", String, nullable=True),
    Index(None, "state", "due"),
)
