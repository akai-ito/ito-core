"""The FastAPI app: what it's built from, what it serves, and what runs beside it."""

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI

from ito import __version__
from ito.core.clock import Clock, SystemClock
from ito.core.config import Config
from ito.http import changes, problems, routes
from ito.settings import routes as settings
from ito.store.database import Store, prune

log = logging.getLogger(__name__)

# Changes are kept this long; an app further behind gets a reset and fetches state again.
keep_changes = timedelta(days=30)
# Pruned this many at a time, so other writes slip in between.
prune_batch = 1_000
# A wake-up this late means something held the event loop.
held_too_long_ms = 100


async def _prune_forever(store: Store, clock: Clock) -> None:
    while True:
        while await store.write(prune, clock.now() - keep_changes, prune_batch) == prune_batch:
            pass
        await asyncio.sleep(3_600)


async def _watch_the_loop() -> None:
    """Log whenever the event loop is held for more than 100 ms.

    A quarter-second sleep that wakes late means something held the loop, and every request
    waited for it.
    """
    while True:
        start = time.perf_counter()
        await asyncio.sleep(0.25)
        late = (time.perf_counter() - start - 0.25) * 1000
        if late > held_too_long_ms:
            log.warning("The event loop was held for %.0f ms", late)


def create_app(config: Config, clock: Clock, store: Store) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        await store.open()
        async with asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(_prune_forever(store, clock)),
                group.create_task(_watch_the_loop()),
            ]
            try:
                yield
            finally:
                for task in tasks:
                    task.cancel()
        with contextlib.suppress(Exception):
            await store.close()

    app = FastAPI(
        title="Ito",
        version=__version__,
        summary="Commands in, one resumable stream of changes out.",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        # Ito keeps its own logs and health; FastAPI's OpenTelemetry hooks stay off (they also
        # break against OpenTelemetry 1.46's renamed logs API).
        telemetry={"tracing": False, "metrics": False, "logs": False, "operation_spans": False},
    )
    # 3.2, because the change stream is described with 3.2's itemSchema.
    app.openapi_version = "3.2.0"
    app.state.config = config
    app.state.clock = clock
    app.state.store = store
    problems.install(app)
    for router in (routes.router, settings.router, changes.router):
        app.include_router(router)
    return app


def spec_json() -> str:
    """Build the OpenAPI document committed to protocol/openapi.json, opening nothing."""
    clock = SystemClock()
    app = create_app(Config(name="ito"), clock, Store(Path("unused.sqlite3"), clock))
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
