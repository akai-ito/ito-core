from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from sqlalchemy import Connection, Row, delete, select
from sqlalchemy.dialects.sqlite import insert

from ito.core.clock import Clock
from ito.core.models import Model
from ito.health.models import Issue, IssueDelete, IssuePut, IssuesRead
from ito.health.tables import issues
from ito.store.database import Store, Tx, cursor

# Why: long enough that a reconnect, such as a mail server's hourly one, never shows.
lasting = timedelta(minutes=10)


class Trouble(Model):
    area: str
    title: str
    detail: str
    fix: str


def _issue(row: Row[tuple[object, ...]]) -> Issue:
    return Issue(
        id=row.id, area=row.area, title=row.title, detail=row.detail, fix=row.fix, since=row.since
    )


def read(connection: Connection) -> IssuesRead:
    rows = connection.execute(select(issues).order_by(issues.c.since, issues.c.id))
    return IssuesRead(issues=tuple(_issue(row) for row in rows), cursor=cursor(connection))


def _put(tx: Tx, id_: str, trouble: Trouble, since: datetime) -> Issue | None:
    known = tx.execute(select(issues).where(issues.c.id == id_)).first()
    if (
        known is not None
        and Trouble(area=known.area, title=known.title, detail=known.detail, fix=known.fix)
        == trouble
    ):
        return None
    values = trouble.model_dump() | {"since": since if known is None else known.since}
    statement = insert(issues).values(id=id_, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[issues.c.id], set_=values))
    issue = _issue(tx.execute(select(issues).where(issues.c.id == id_)).one())
    tx.change(IssuePut(**tx.stamp(), key=id_, value=issue))
    return issue if known is None else None


def _clear(tx: Tx, id_: str) -> None:
    if tx.execute(delete(issues).where(issues.c.id == id_)).rowcount:
        tx.change(IssueDelete(**tx.stamp(), key=id_))


class Issues:
    def __init__(self, store: Store, clock: Clock) -> None:
        self._store = store
        self._clock = clock
        self._failing: dict[str, tuple[datetime, Trouble]] = {}
        self.raised: list[Callable[[Issue], Awaitable[None]]] = []

    async def report(self, id_: str, trouble: Trouble | None, *, at_once: bool = False) -> None:
        if trouble is None:
            self._failing.pop(id_, None)
            await self._store.write(_clear, id_)
            return
        since = self._failing.get(id_, (self._clock.now(), trouble))[0]
        self._failing[id_] = (since, trouble)
        if at_once or self._clock.now() - since >= lasting:
            await self._raise(id_, trouble, since)

    async def _raise(self, id_: str, trouble: Trouble, since: datetime) -> None:
        raised = await self._store.write(_put, id_, trouble, since)
        if raised is not None:
            for listener in self.raised:
                await listener(raised)

    async def watch(self) -> None:
        while True:
            await self._clock.sleep_until(self._clock.now() + timedelta(minutes=1))
            for id_, (since, trouble) in list(self._failing.items()):
                if self._clock.now() - since >= lasting:
                    await self._raise(id_, trouble, since)
