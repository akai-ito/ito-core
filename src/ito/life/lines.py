import asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from pydantic import JsonValue
from sqlalchemy import Connection, delete, select, update
from sqlalchemy.dialects.sqlite import insert

from ito.core.clock import Clock
from ito.core.problems import ItoError
from ito.engine.engine import Engine
from ito.life.tables import life_lines
from ito.store.database import Store, Tx

log = logging.getLogger(__name__)

# Why: a line still being written when the app asks is waited for briefly; past that the answer
# goes without it, and the next ask finds it kept.
wait_for_line = 12.0
kept_for = timedelta(days=60)


def _kept(connection: Connection, key: str, basis: str) -> str | None:
    row = connection.execute(
        select(life_lines.c.basis, life_lines.c.body).where(life_lines.c.key == key)
    ).first()
    return row.body if row is not None and row.basis == basis else None


def _keep(tx: Tx, key: str, basis: str, body: str, asked: dict[str, datetime]) -> None:
    for known, at in asked.items():
        tx.execute(update(life_lines).where(life_lines.c.key == known).values(at=at))
    values = {"basis": basis, "body": body, "at": tx.now}
    statement = insert(life_lines).values(key=key, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[life_lines.c.key], set_=values))
    tx.execute(delete(life_lines).where(life_lines.c.at < tx.now - kept_for))


# Why: Kumo's lines in Life (a range's, a place's, a search's answer, the short versions of what
# it knows) are written on the quick model and kept until what they're written from changes. A
# line absent is one not written yet, never one made up.
class Lines:
    def __init__(self, db: Store, clock: Clock, engine: Engine) -> None:
        self._store = db
        self._clock = clock
        self._engine = engine
        self._writing: dict[str, asyncio.Task[JsonValue]] = {}
        # Why: reads never write, so when each kept line was last asked for goes in with the next
        # line written.
        self._asked: dict[str, datetime] = {}

    async def write[T](
        self,
        key: str,
        prompt: str,
        schema: dict[str, JsonValue],
        read: Callable[[JsonValue], T | None],
    ) -> T | None:
        basis = hashlib.sha256(prompt.encode()).hexdigest()[:32]
        body = await self._store.read(_kept, key, basis)
        if body is not None:
            self._asked[key] = self._clock.now()
            found: JsonValue = json.loads(body)
            return read(found)
        writing = f"{key}\n{basis}"
        task = self._writing.get(writing)
        if task is None:
            task = asyncio.create_task(self._run(key, basis, prompt, schema, read))
            self._writing[writing] = task
            task.add_done_callback(lambda _: self._writing.pop(writing, None))
        try:
            async with asyncio.timeout(wait_for_line):
                answer = await asyncio.shield(task)
        except TimeoutError:
            return None
        return None if answer is None else read(answer)

    async def _run[T](
        self,
        key: str,
        basis: str,
        prompt: str,
        schema: dict[str, JsonValue],
        read: Callable[[JsonValue], T | None],
    ) -> JsonValue:
        try:
            answer = await self._engine.complete(prompt, schema)
        except ItoError as failed:
            log.info("Kumo couldn't write a line in Life (%s): %s", key, failed.title)
            return None
        if read(answer) is None:
            log.info("Kumo's line in Life didn't fit (%s)", key)
            return None
        asked, self._asked = self._asked, {}
        await self._store.write(_keep, key, basis, json.dumps(answer), asked)
        return answer


def one_line(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""
