"""The change feed: what's been committed, for the live stream to send and to resume from."""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import asynccontextmanager

from sqlalchemy import Connection, func, select, text

from ito.core.models import Model
from ito.store.tables import changes

# How many committed changes one listener may fall behind before it's let go. A stream that can't
# keep up is closed; the app reconnects from its cursor and catches up from the database.
backlog = 1_000


class FellBehindError(Exception):
    """A listener didn't keep up with the changes being committed."""


class ChangeHub:
    """Hands each committed change to everyone listening, in commit order, on the event loop."""

    def __init__(self) -> None:
        self._listeners: set[asyncio.Queue[Model | FellBehindError]] = set()

    def publish(self, recorded: Sequence[Model]) -> None:
        for listener in list(self._listeners):
            for change in recorded:
                if listener.qsize() >= backlog - 1:
                    listener.put_nowait(FellBehindError())
                    self._listeners.discard(listener)
                    break
                listener.put_nowait(change)

    @asynccontextmanager
    async def listen(self) -> AsyncGenerator[AsyncIterator[Model]]:
        queue: asyncio.Queue[Model | FellBehindError] = asyncio.Queue(backlog)
        self._listeners.add(queue)

        async def changes() -> AsyncIterator[Model]:
            while True:
                item = await queue.get()
                if isinstance(item, FellBehindError):
                    raise item
                yield item

        try:
            yield changes()
        finally:
            self._listeners.discard(queue)


class Bounds(Model):
    """The oldest change still kept (None when none are), and the newest ever recorded."""

    oldest: int | None
    newest: int


def bounds(connection: Connection) -> Bounds:
    oldest = connection.execute(select(func.min(changes.c.id))).scalar()
    newest = connection.execute(
        text("SELECT seq FROM sqlite_sequence WHERE name = 'changes'")
    ).scalar()
    return Bounds(oldest=oldest, newest=int(newest or 0))


def after(connection: Connection, cursor: int, limit: int) -> list[str]:
    """Read the stored bodies of the changes after `cursor`, oldest first, at most `limit`."""
    query = select(changes.c.body).where(changes.c.id > cursor).order_by(changes.c.id).limit(limit)
    return list(connection.execute(query).scalars())
