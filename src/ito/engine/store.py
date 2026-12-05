from sqlalchemy import Connection, select, update
from sqlalchemy.dialects.sqlite import insert

from ito.engine.tables import engine_threads
from ito.store.database import Tx


def find(connection: Connection, thread: str) -> tuple[str, str] | None:
    row = connection.execute(
        select(engine_threads.c.engine_thread, engine_threads.c.in_mind).where(
            engine_threads.c.thread == thread
        )
    ).first()
    return None if row is None else (row.engine_thread, row.in_mind)


def remember(tx: Tx, thread: str, engine_thread: str) -> None:
    values = {"thread": thread, "engine_thread": engine_thread, "in_mind": ""}
    tx.execute(insert(engine_threads).values(**values).on_conflict_do_nothing())


def sent_in_mind(tx: Tx, thread: str, text: str) -> None:
    tx.execute(update(engine_threads).where(engine_threads.c.thread == thread).values(in_mind=text))
