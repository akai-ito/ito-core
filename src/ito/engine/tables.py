from sqlalchemy import Column, ForeignKey, String, Table

from ito.store.tables import metadata

engine_threads = Table(
    "engine_threads",
    metadata,
    Column("thread", String, ForeignKey("threads.id"), primary_key=True),
    Column("engine_thread", String, nullable=False),
    # Why: the in-mind message is sent again only when it changes, so each copy isn't paid twice.
    Column("in_mind", String, nullable=False),
)
