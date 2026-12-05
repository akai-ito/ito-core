import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncGenerator, Callable, Coroutine
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import Depends, FastAPI

from ito import __version__
from ito.access import routes as access_routes
from ito.calendar import routes as calendar_routes
from ito.calendar.dav import Dav, DavKind, make_dav
from ito.capabilities import browser_routes
from ito.capabilities import routes as capability_routes
from ito.conversation import routes as conversation_routes
from ito.core.clock import Clock, SystemClock
from ito.core.config import Config
from ito.core.ids import Ids, RandomIds
from ito.desk import routes as desk_routes
from ito.dream import routes as dream_routes
from ito.engine import routes as engine_routes
from ito.engine.engine import Engine
from ito.engine.none import NoEngine
from ito.files import routes as files_routes
from ito.health import routes as health_routes
from ito.http import auth, changes, pairing, problems, routes
from ito.http.deps import known_query
from ito.kumo.services import Kumo
from ito.life import life
from ito.made import routes as made_routes
from ito.mail.imap import ImapMailbox, Mailbox, Servers
from ito.memory import routes as memory_routes
from ito.memory.vectors import Embedder
from ito.motion import routes as motion_routes
from ito.onboarding import routes as onboarding_routes
from ito.people import routes as people_routes
from ito.places import routes as places_routes
from ito.push import routes as push_routes
from ito.push.apns import Apns
from ito.settings import routes as settings
from ito.shares import shares as shares_routes
from ito.store.database import Store, prune
from ito.tools.server import build_chat, build_cli, build_work
from ito.understanding import routes as understanding_routes
from ito.wakeups import routes as wake_up_routes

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


async def _beside(work: Coroutine[object, object, None]) -> None:
    try:
        await work
    except Exception:
        log.exception("What runs beside the server failed")


def _forever(
    kumo: Kumo, store: Store, clock: Clock, group: asyncio.TaskGroup
) -> list[asyncio.Task[None]]:
    return [
        group.create_task(_prune_forever(store, clock)),
        group.create_task(_watch_the_loop()),
        group.create_task(kumo.wake_ups.schedule_forever()),
        group.create_task(kumo.desk.retire_forever()),
        group.create_task(kumo.issues.watch()),
        group.create_task(kumo.dreams.schedule_forever()),
        group.create_task(kumo.mails.watch_forever()),
        group.create_task(kumo.mails.send_forever()),
        group.create_task(kumo.contacts.refresh_forever()),
        group.create_task(kumo.watch_places_forever()),
        group.create_task(kumo.weather.watch_forever()),
        group.create_task(kumo.shares.sort_forever()),
        group.create_task(kumo.backups.push_forever()),
    ]


def _remember(
    app: FastAPI, config: Config, clock: Clock, store: Store, engine: Engine, kumo: Kumo
) -> None:
    app.state.config = config
    app.state.pairing = pairing.Gate(clock)
    app.state.new_token = auth.new_token
    app.state.clock = clock
    app.state.store = store
    app.state.kumo = kumo
    app.state.conversation = kumo.conversation
    app.state.engine = engine
    app.state.desk = kumo.desk
    app.state.wake_ups = kumo.wake_ups
    app.state.memory = kumo.memory
    app.state.files = kumo.files
    app.state.motions = kumo.motions
    app.state.made = kumo.made
    app.state.understanding = kumo.understanding
    app.state.dreams = kumo.dreams
    app.state.capabilities = kumo.capabilities
    app.state.calendars = kumo.calendars
    app.state.places = kumo.places
    app.state.people = kumo.people
    app.state.browser = kumo.browser
    app.state.shares = kumo.shares


def create_app(
    config: Config,
    clock: Clock,
    store: Store,
    engine: Engine,
    ids: Ids,
    apns: Apns | None = None,
    embedder: Embedder | None = None,
    mailbox: Callable[[Servers], Mailbox] = ImapMailbox,
    dav: Callable[[str, str, str, DavKind], Dav] = make_dav,
    *,
    opened: Callable[[Kumo], Coroutine[object, object, None]] | None = None,
) -> FastAPI:
    kumo = Kumo(config, store, clock, engine, ids, apns, embedder, mailbox, dav)
    chat_tools = build_chat(kumo)
    work_tools = build_work(kumo)
    chat_app = chat_tools.streamable_http_app(stateless_http=True, json_response=True)
    work_app = work_tools.streamable_http_app(stateless_http=True, json_response=True)
    cli_tools = build_cli(kumo)
    cli_app = cli_tools.streamable_http_app(stateless_http=True, json_response=True)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        await store.open()
        await kumo.open()
        async with (
            chat_tools.session_manager.run(),
            work_tools.session_manager.run(),
            cli_tools.session_manager.run(),
            asyncio.TaskGroup() as group,
        ):
            tasks = _forever(kumo, store, clock, group)
            if opened is not None:
                # Why: what runs once the server is up, such as the demo's data, runs beside it.
                tasks.append(group.create_task(_beside(opened(kumo))))
            try:
                yield
            finally:
                await kumo.close()
                for task in tasks:
                    task.cancel()
        with contextlib.suppress(Exception):
            await store.close()

    app = FastAPI(
        title="Ito",
        # Why: one schema per model, read and written alike, so apps generate one type for each.
        separate_input_output_schemas=False,
        # Why: each operation is named by its function, such as read_desk, so apps generate
        # calls with plain names.
        generate_unique_id_function=lambda route: route.name,
        version=__version__,
        summary="Commands in, one resumable stream of changes out.",
        lifespan=lifespan,
        dependencies=[Depends(known_query)],
        docs_url=None,
        redoc_url=None,
        # Why: Ito keeps its own logs and health, and FastAPI's OpenTelemetry hooks break against
        # OpenTelemetry 1.46.
        telemetry={"tracing": False, "metrics": False, "logs": False, "operation_spans": False},
    )
    # Why: 3.2's itemSchema is what describes each change in the stream.
    app.openapi_version = "3.2.0"
    _remember(app, config, clock, store, engine, kumo)
    problems.install(app)
    routers = (
        routes.router,
        pairing.router,
        settings.router,
        conversation_routes.router,
        engine_routes.router,
        desk_routes.router,
        wake_up_routes.router,
        access_routes.router,
        push_routes.router,
        health_routes.router,
        memory_routes.router,
        files_routes.router,
        motion_routes.router,
        made_routes.router,
        understanding_routes.router,
        dream_routes.router,
        capability_routes.router,
        calendar_routes.router,
        places_routes.router,
        people_routes.router,
        life.router,
        browser_routes.router,
        shares_routes.router,
        onboarding_routes.router,
        changes.router,
    )
    for router in routers:
        app.include_router(router)
    push_routes.describe_push(app)
    # Why: each thread and each run of background work has its own tool address, so a tool knows
    # who called it.
    app.mount("/tools/{token}", chat_app)
    app.mount("/work/{token}", work_app)
    app.mount("/cli/{token}", cli_app)
    return app


def spec_json() -> str:
    clock = SystemClock()
    store = Store(Path("unused.sqlite3"), clock)
    app = create_app(Config(name="ito"), clock, store, NoEngine(), RandomIds())
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
