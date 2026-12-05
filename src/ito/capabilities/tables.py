from sqlalchemy import Column, String, Table

from ito.core.sqltypes import UtcDateTime
from ito.store.tables import metadata

# Why: setup values (an app password) stay on this server only, in its database file, which
# lives on the full-disk-encrypted machine Ito runs on.
capabilities = Table(
    "capabilities",
    metadata,
    Column("id", String, primary_key=True),
    Column("state", String, nullable=False),
    Column("values", String, nullable=False),
    Column("detail", String, nullable=True),
    Column("since", UtcDateTime, nullable=True),
)
