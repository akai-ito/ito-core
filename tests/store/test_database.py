"""The store: one writer thread, readers beside it, changes announced only once committed."""

import asyncio
import time
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, select
from support.fakes import FakeClock

from ito.settings import store as settings
from ito.settings.models import Settings
from ito.store import changes
from ito.store.database import Store, Tx, cursor, migrate, prune
from ito.store.migrations.ours import ours as _ours
from ito.store.schema import metadata
from ito.store.tables import changes as changes_table


@pytest.fixture
async def store(tmp_path: Path) -> AsyncIterator[Store]:
    opened = Store(tmp_path / "ito.sqlite3", FakeClock())
    await opened.open()
    yield opened
    await opened.close()


async def test_a_write_that_fails_leaves_nothing_and_announces_nothing(store: Store) -> None:
    class OopsError(Exception):
        pass

    def save_then_fail(tx: Tx) -> None:
        settings.save(tx, Settings(lead_name="Mira"))
        raise OopsError

    async with store.hub.listen() as heard:
        with pytest.raises(OopsError):
            await store.write(save_then_fail)
        await store.write(settings.save, Settings(lead_name="Leo"))
        # The failed write's change id is never seen: the next change takes it.
        change = await anext(heard)
    assert change.model_dump()["id"] == 1
    assert (await store.read(settings.read)).settings.lead_name == "Leo"


async def test_the_event_loop_keeps_answering_while_a_write_waits(store: Store) -> None:
    def slow(tx: Tx) -> None:
        time.sleep(0.3)  # waiting on the disk, as a commit does; the GIL is released meanwhile
        settings.save(tx, Settings())

    worst = 0.0

    async def tick() -> None:
        nonlocal worst
        while True:
            start = time.perf_counter()
            await asyncio.sleep(0.01)
            worst = max(worst, time.perf_counter() - start - 0.01)

    ticking = asyncio.create_task(tick())
    await store.write(slow)
    ticking.cancel()
    assert worst < 0.05


async def test_writes_run_one_at_a_time_in_order(store: Store) -> None:
    names = [f"Kumo {n}" for n in range(20)]
    await asyncio.gather(*(store.write(settings.save, Settings(lead_name=n)) for n in names))
    stored = await store.read(changes.after, 0, 100)
    assert len(stored) == 20
    assert await store.read(cursor) == 20


async def test_the_cursor_survives_pruning(tmp_path: Path) -> None:
    clock = FakeClock()
    pruned = Store(tmp_path / "pruned.sqlite3", clock)
    await pruned.open()
    await pruned.write(settings.save, Settings(lead_name="Mira"))
    clock.advance(timedelta(days=31))
    assert await pruned.write(prune, clock.now() - timedelta(days=30), 1_000) == 1
    kept = await pruned.read(changes.bounds)
    assert (kept.oldest, kept.newest) == (None, 1)
    assert await pruned.read(cursor) == 1
    await pruned.close()


def test_the_migrations_make_the_tables_in_code(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'migrated.db'}")
    with engine.connect() as connection:
        migrate(connection)
        connection.commit()
        options = {"include_object": _ours}
        context = MigrationContext.configure(connection, opts=options)
        differences = compare_metadata(context, metadata)
        assert connection.execute(select(changes_table.c.id)).first() is None
    engine.dispose()
    assert differences == []
