import numpy as np
from numpy.typing import NDArray
from sqlalchemy import Connection, delete, insert, select, text

from ito.memory.models import Learnt, PageChangeDelete, PageChangePut, PageRef
from ito.memory.tables import learnt, passages
from ito.store.database import Tx


def replace_passages(tx: Tx, path: str, texts: list[str], vectors: NDArray[np.float32]) -> None:
    tx.execute(delete(passages).where(passages.c.path == path))
    for position, (passage, vector) in enumerate(zip(texts, vectors, strict=True)):
        blob = np.asarray(vector, dtype=np.float32).tobytes()
        tx.execute(insert(passages).values(path=path, position=position, text=passage, vector=blob))


def all_passages(connection: Connection) -> list[tuple[str, str, bytes]]:
    rows = connection.execute(select(passages).order_by(passages.c.path, passages.c.position))
    return [(row.path, row.text, row.vector) for row in rows]


def indexed_paths(connection: Connection) -> set[str]:
    return set(connection.execute(select(passages.c.path).distinct()).scalars())


def add_learnt(tx: Tx, id_: str, said: str, address: str | None, version: str) -> None:
    tx.execute(
        insert(learnt).values(id=id_, at=tx.now, text=said, address=address, version=version)
    )


def learnt_lines(connection: Connection, limit: int = 30) -> list[Learnt]:
    rows = connection.execute(select(learnt).order_by(learnt.c.at.desc()).limit(limit))
    return [Learnt(id=r.id, at=r.at, text=r.text, address=r.address) for r in rows]


def learnt_by_version(connection: Connection, versions: list[str]) -> dict[str, str]:
    rows = connection.execute(select(learnt).where(learnt.c.version.in_(versions)))
    return {row.version: row.text for row in rows}


def page_changed(tx: Tx, ref: PageRef | None, address: str) -> None:
    if ref is None:
        tx.change(PageChangeDelete(**tx.stamp(), key=address))
    else:
        tx.change(PageChangePut(**tx.stamp(), key=address, value=ref))


def search_messages(connection: Connection, query: str, limit: int) -> list[tuple[str, str, str]]:
    terms = [w for w in "".join(c if c.isalnum() else " " for c in query).split() if len(w) > 1]
    if not terms:
        return []
    match = " OR ".join(f'"{w}"' for w in terms)
    rows = connection.execute(
        text(
            "SELECT m.id, m.at, m.text FROM message_search s JOIN messages m ON m.rowid = s.rowid "
            "WHERE message_search MATCH :match ORDER BY rank LIMIT :limit"
        ),
        {"match": match, "limit": limit},
    )
    return [(row.id, str(row.at), row.text) for row in rows]
