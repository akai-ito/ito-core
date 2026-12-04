"""The database: one thread writes, a few read, and the event loop never waits on the disk.

SQLite allows one writer at a time, and a durable commit waits for the disk (tens of milliseconds
on the box). So every write runs on a single writer thread that owns the only writing connection,
and reads run on a small pool of reader connections. Python's sqlite3 releases the GIL while
SQLite works, so the event loop keeps serving everyone else meanwhile.

A write is a plain function, run whole on the writer thread between BEGIN IMMEDIATE and COMMIT,
so nothing can interleave with it. The changes it records go out on the event loop only after the
commit, never for a transaction that rolled back.
"""

import asyncio
import sqlite3
from collections.abc import Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Concatenate, TypedDict

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import (
    Connection,
    CursorResult,
    Engine,
    Executable,
    create_engine,
    delete,
    event,
    insert,
    select,
    text,
)
from sqlalchemy.pool import QueuePool, StaticPool

from ito.core.clock import Clock
from ito.core.models import Model
from ito.store.changes import ChangeHub
from ito.store.tables import changes


class Stamp(TypedDict):
    id: int
    at: datetime


class Tx:
    """One transaction on the writer thread: run statements, and record what the app should hear."""

    def __init__(self, connection: Connection, now: datetime, next_id: Callable[[], int]) -> None:
        self._connection = connection
        self._next_id = next_id
        self.now = now
        self.recorded: list[Model] = []

    def execute(self, statement: Executable) -> CursorResult[Any]:
        return self._connection.execute(statement)

    def stamp(self) -> Stamp:
        """Give the id and time for the next change this transaction records."""
        return {"id": self._next_id(), "at": self.now}

    def change(self, change: Model) -> None:
        """Record a change: stored now, in this transaction, and announced after it commits."""
        values = change.model_dump()
        self._connection.execute(
            insert(changes).values(
                id=values["id"], at=values["at"], kind=values["kind"], body=change.model_dump_json()
            )
        )
        self.recorded.append(change)


def _engine(path: Path, *, begin: str, query_only: bool, readers: int) -> Engine:
    pool = (
        {"poolclass": StaticPool}
        if readers == 0
        else {"poolclass": QueuePool, "pool_size": readers}
    )
    engine = create_engine(
        f"sqlite+pysqlite:///{path}", connect_args={"check_same_thread": False}, **pool
    )

    @event.listens_for(engine, "connect")
    def connect(connection: sqlite3.Connection, _: object) -> None:
        # Take transactions out of the driver's hands, so BEGIN is ours (see "begin" below).
        connection.isolation_level = None
        cursor = connection.cursor()
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA synchronous = FULL")
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA busy_timeout = 5000")
        if query_only:
            cursor.execute("PRAGMA query_only = ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def on_begin(connection: Connection) -> None:
        connection.exec_driver_sql(begin)

    return engine


class Store:
    """The database file: open it, write to it, read from it, and hear what changed."""

    def __init__(self, path: Path, clock: Clock, readers: int = 3) -> None:
        self._path = path
        self._clock = clock
        self._readers = readers
        self.hub = ChangeHub()
        self._writer = ThreadPoolExecutor(1, thread_name_prefix="ito-writer")
        self._reading = ThreadPoolExecutor(readers, thread_name_prefix="ito-reader")
        self._last_id = 0
        self._write_engine: Engine | None = None
        self._read_engine: Engine | None = None
        self._connection: Connection | None = None

    async def open(self) -> None:
        """Create the file if needed, bring its schema up to date, and start the threads."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.get_running_loop().run_in_executor(self._writer, self._open_writer)
        self._read_engine = _engine(
            self._path, begin="BEGIN", query_only=True, readers=self._readers
        )

    def _open_writer(self) -> None:
        self._write_engine = _engine(
            self._path, begin="BEGIN IMMEDIATE", query_only=False, readers=0
        )
        self._connection = self._write_engine.connect()
        migrate(self._connection)
        self._connection.commit()
        with self._connection.begin():
            self._last_id = cursor(self._connection)

    async def close(self) -> None:
        loop = asyncio.get_running_loop()
        if self._connection is not None:
            await loop.run_in_executor(self._writer, self._connection.close)
        self._writer.shutdown(wait=True)
        self._reading.shutdown(wait=True)
        for engine in (self._write_engine, self._read_engine):
            if engine is not None:
                engine.dispose()

    async def write[T, **P](
        self, unit: Callable[Concatenate[Tx, P], T], *args: P.args, **kwargs: P.kwargs
    ) -> T:
        """Run `unit` as one transaction on the writer thread; announce its changes after COMMIT."""
        loop = asyncio.get_running_loop()
        result, recorded = await loop.run_in_executor(
            self._writer, lambda: self._transaction(unit, *args, **kwargs)
        )
        self.hub.publish(recorded)
        return result

    def _transaction[T, **P](
        self, unit: Callable[Concatenate[Tx, P], T], *args: P.args, **kwargs: P.kwargs
    ) -> tuple[T, list[Model]]:
        connection = self._connection
        if connection is None:
            message = "the store isn't open"
            raise RuntimeError(message)
        before = self._last_id

        def next_id() -> int:
            self._last_id += 1
            return self._last_id

        now = self._clock.now()
        # Milliseconds, as stored: what the app hears is exactly what a later read gives.
        now = now.replace(microsecond=now.microsecond // 1000 * 1000)
        tx = Tx(connection, now, next_id)
        try:
            with connection.begin():
                result = unit(tx, *args, **kwargs)
        except BaseException:
            self._last_id = before
            raise
        return result, tx.recorded

    async def read[T, **P](
        self, query: Callable[Concatenate[Connection, P], T], *args: P.args, **kwargs: P.kwargs
    ) -> T:
        """Run `query` in one read transaction on a reader, so everything it reads is consistent."""
        engine = self._read_engine
        if engine is None:
            message = "the store isn't open"
            raise RuntimeError(message)

        def run() -> T:
            with engine.connect() as connection, connection.begin():
                return query(connection, *args, **kwargs)

        return await asyncio.get_running_loop().run_in_executor(self._reading, run)


def cursor(connection: Connection) -> int:
    """Read the id of the newest change: where the app resumes from after this read.

    Read from SQLite's own sequence, so it stays right after old changes are pruned.
    """
    sequence = connection.execute(
        text("SELECT seq FROM sqlite_sequence WHERE name = 'changes'")
    ).scalar()
    return int(sequence or 0)


@contextmanager
def _alembic(connection: Connection) -> Generator[AlembicConfig]:
    config = AlembicConfig()
    config.set_main_option("script_location", "ito.store:migrations")
    config.attributes["connection"] = connection
    yield config


def migrate(connection: Connection) -> None:
    """Bring the schema to the newest migration, on the given connection."""
    with _alembic(connection) as config:
        command.upgrade(config, "head")


def prune(tx: Tx, before: datetime, limit: int) -> int:
    """Forget up to `limit` changes recorded before `before`; returns how many went."""
    oldest = select(changes.c.id).where(changes.c.at < before).order_by(changes.c.id).limit(limit)
    return tx.execute(delete(changes).where(changes.c.id.in_(oldest))).rowcount
