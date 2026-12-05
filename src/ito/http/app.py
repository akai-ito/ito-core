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
from ito.conversation import routes as conversation_routes
from ito.conversation.turns import Conversation
from ito.core.clock import Clock, SystemClock
from ito.core.config import Config
from ito.core.ids import Ids, RandomIds
from ito.engine import routes as engine_routes
from ito.engine.engine import Engine
from ito.engine.none import NoEngine
from ito.http import changes, problems, routes
from ito.settings import routes as settings
from ito.store.database import Store, prune
from ito.tools.server import build as build_tools

log = logging.getLogger(__name__)

# Why: an app away longer gets a reset and fetches state again, so the feed stays bounded.
keep_changes = timedelta(days=30)
# Why: small batches let other writes slip in between.
prune_batch = 1_000
held_too_long_ms = 100


async def _prune_forever(store: Store, clock: Clock) -> None:
    while True:
        while await store.write(prune, clock.now() - keep_changes, prune_batch) == prune_batch:
            pass
        await asyncio.sleep(3_600)


async def _watch_the_loop() -> None:
    while True:
        start = time.perf_counter()
        await asyncio.sleep(0.25)
        late = (time.perf_counter() - start - 0.25) * 1000
        if late > held_too_long_ms:
            log.warning("The event loop was held for %.0f ms", late)


def create_app(config: Config, clock: Clock, store: Store, engine: Engine, ids: Ids) -> FastAPI:
    def tools_address(thread: str) -> str:
        return f"http://127.0.0.1:{config.port}/tools/{conversation.tool_token(thread)}/mcp"

    conversation = Conversation(store, engine, clock, ids, tools_address)
    tools = build_tools(conversation)
    tools_app = tools.streamable_http_app(stateless_http=True, json_response=True)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        await store.open()
        await conversation.open()
        async with tools.session_manager.run(), asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(_prune_forever(store, clock)),
                group.create_task(_watch_the_loop()),
            ]
            try:
                yield
            finally:
                await conversation.close()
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
        # Why: Ito keeps its own logs and health, and FastAPI's OpenTelemetry hooks break against
        # OpenTelemetry 1.46.
        telemetry={"tracing": False, "metrics": False, "logs": False, "operation_spans": False},
    )
    # Why: 3.2's itemSchema is what describes each change in the stream.
    app.openapi_version = "3.2.0"
    app.state.config = config
    app.state.clock = clock
    app.state.store = store
    app.state.conversation = conversation
    app.state.engine = engine
    problems.install(app)
    routers = (
        routes.router,
        settings.router,
        conversation_routes.router,
        engine_routes.router,
        changes.router,
    )
    for router in routers:
        app.include_router(router)
    # Why: each thread's tools have their own address, so a tool knows which conversation called it.
    app.mount("/tools/{token}", tools_app)
    return app


def spec_json() -> str:
    clock = SystemClock()
    store = Store(Path("unused.sqlite3"), clock)
    app = create_app(Config(name="ito"), clock, store, NoEngine(), RandomIds())
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
