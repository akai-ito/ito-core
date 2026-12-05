import json
from pathlib import Path

from pydantic import JsonValue
from sqlalchemy import Connection, Row, delete, insert, select, update

from ito.conversation import store as conversation_store
from ito.core.ids import Ids
from ito.core.problems import ConflictError, InvalidError, NotFoundError
from ito.core.schemas import problems
from ito.made.models import Made, MadeDelete, MadePut, Picture
from ito.made.tables import made
from ito.motion.changes import lists_of
from ito.store.database import Store, Tx

type Fields = dict[str, JsonValue]


def check(content: Fields) -> None:
    said = problems(Path(__file__).parent / "made.schema.json", "MadeContent", content)
    if said is not None:
        raise InvalidError(said)


def _made(row: Row[tuple[object, ...]]) -> Made:
    card = json.loads(row.card)
    cover = card.get("cover")
    return Made(
        id=row.id,
        title=card["title"],
        summary=card["summary"],
        cover=None if cover is None else Picture.model_validate(cover),
        for_day=card.get("for_day"),
        version=row.version,
        made_at=row.made_at,
        changed_at=row.changed_at,
        note=card.get("note"),
        thread=row.thread,
    )


def _put(tx: Tx, id_: str) -> Made:
    page = _made(tx.execute(select(made).where(made.c.id == id_)).one())
    tx.change(MadePut(**tx.stamp(), key=id_, value=page))
    return page


def _make(tx: Tx, id_: str, card: Fields, content: Fields, thread: str | None) -> Made:
    tx.execute(
        insert(made).values(
            id=id_,
            card=json.dumps(card),
            content=json.dumps(content),
            ticks="{}",
            version=1,
            made_at=tx.now,
            changed_at=tx.now,
            thread=thread,
        )
    )
    if thread is not None:
        conversation_store.holds_page(tx, thread)
    return _put(tx, id_)


def _save(tx: Tx, id_: str, card: Fields, content: Fields, ticks: dict[str, bool]) -> Made:
    version = int(tx.execute(select(made.c.version).where(made.c.id == id_)).scalar_one())
    tx.execute(
        update(made)
        .where(made.c.id == id_)
        .values(
            card=json.dumps(card),
            content=json.dumps(content),
            ticks=json.dumps(ticks),
            version=version + 1,
            changed_at=tx.now,
        )
    )
    return _put(tx, id_)


def _tick(tx: Tx, id_: str, ticks: dict[str, bool]) -> Made:
    tx.execute(update(made).where(made.c.id == id_).values(ticks=json.dumps(ticks)))
    return _put(tx, id_)


def _forget(tx: Tx, id_: str) -> bool:
    if tx.execute(delete(made).where(made.c.id == id_)).rowcount == 0:
        return False
    tx.change(MadeDelete(**tx.stamp(), key=id_))
    return True


def find(connection: Connection, id_: str) -> tuple[Made, Fields, Fields, dict[str, bool]] | None:
    row = connection.execute(select(made).where(made.c.id == id_)).first()
    if row is None:
        return None
    return _made(row), json.loads(row.card), json.loads(row.content), json.loads(row.ticks)


def listed(connection: Connection) -> list[Made]:
    return [_made(r) for r in connection.execute(select(made).order_by(made.c.changed_at.desc()))]


class MadePages:
    def __init__(self, db: Store, ids: Ids) -> None:
        self._store = db
        self._ids = ids

    async def _found(self, id_: str) -> tuple[Made, Fields, Fields, dict[str, bool]]:
        found = await self._store.read(find, id_)
        if found is None:
            message = f"There's no page {id_} on their Made shelf."
            raise NotFoundError(message)
        return found

    async def make(
        self,
        title: str,
        summary: str,
        content: Fields,
        cover: Picture | None,
        for_day: str | None,
        thread: str | None,
    ) -> Made:
        check(content)
        card: Fields = {"title": title, "summary": summary, "for_day": for_day}
        if cover is not None:
            card["cover"] = cover.model_dump(exclude_none=True)
        return await self._store.write(_make, self._ids.new("md"), card, content, thread)

    async def change(
        self,
        id_: str,
        version: int,
        note: str,
        updates: Fields,
        content: Fields | None,
    ) -> Made:
        page, card, old, ticks = await self._found(id_)
        if version != page.version:
            message = f"{page.title} has changed since version {version}: read it again."
            raise ConflictError(message)
        new_content = old if content is None else content
        check(new_content)
        ids = {str(i["id"]) for items in lists_of(new_content).values() for i in items}
        kept = {k: v for k, v in ticks.items() if k in ids}
        new_card = card | {k: v for k, v in updates.items() if v is not None} | {"note": note}
        return await self._store.write(_save, id_, new_card, new_content, kept)

    async def tick(self, id_: str, item: str, *, done: bool) -> Made:
        _, _, content, ticks = await self._found(id_)
        ids = {str(i["id"]) for items in lists_of(content).values() for i in items}
        if item not in ids:
            message = f"There's no item {item} on the page."
            raise NotFoundError(message)
        return await self._store.write(_tick, id_, ticks | {item: done})

    async def read(self, id_: str | None) -> str:
        if id_ is None:
            pages = await self._store.read(listed)
            if not pages:
                return "You haven't made any pages yet."
            return "\n".join(
                f"- {p.id} “{p.title}”, version {p.version}: {p.summary}" for p in pages
            )
        page, _, content, ticks = await self._found(id_)
        return (
            f"{page.id} “{page.title}”, version {page.version}: {page.summary}\n\n"
            f"{json.dumps(content, indent=1, ensure_ascii=False)}\n\n"
            f"Ticked: {json.dumps(ticks)}"
        )

    async def forget(self, id_: str) -> None:
        if not await self._store.write(_forget, id_):
            message = f"There's no page {id_} on their Made shelf."
            raise NotFoundError(message)

    async def listed(self) -> list[Made]:
        return await self._store.read(listed)

    async def detail(self, id_: str) -> tuple[Made, Fields, dict[str, bool]]:
        page, _, content, ticks = await self._found(id_)
        return page, content, ticks
