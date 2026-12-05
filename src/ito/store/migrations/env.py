from alembic import context
from sqlalchemy import Connection

from ito.store.migrations.ours import ours
from ito.store.schema import metadata

connection: Connection = context.config.attributes["connection"]


# Why: SQLite can't alter most of a table in place; batch mode copies it instead.
context.configure(
    connection=connection,
    target_metadata=metadata,
    render_as_batch=True,
    include_object=ours,
)
with context.begin_transaction():
    context.run_migrations()
