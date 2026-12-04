"""How Alembic runs Ito's migrations: on the connection it's handed, never one of its own."""

from alembic import context
from sqlalchemy import Connection

from ito.store.schema import metadata

connection: Connection = context.config.attributes["connection"]
# render_as_batch: SQLite can't alter most of a table in place, so changes are made by copying it.
context.configure(connection=connection, target_metadata=metadata, render_as_batch=True)
with context.begin_transaction():
    context.run_migrations()
