"""The real server, on a local port, with its data in a temporary folder and a fake clock."""

import asyncio
import json
import threading
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from httpx_sse import aconnect_sse
from pydantic import BaseModel, ConfigDict
from starlette.types import ASGIApp

from ito.calendar.dav import Dav
from ito.conversation.turns import Conversation
from ito.core.config import Config
from ito.http import auth
from ito.http.app import create_app
from ito.kumo.services import Kumo
from ito.onboarding import onboarding
from ito.push.apns import Apns
from ito.push.models import Environment
from ito.store.database import Store
from ito.tools.callers import Caller
from support.apple import FakeApple, fake_key
from support.dav import FakeDav
from support.engine import ScriptedEngine
from support.fakes import FakeClock, SequentialIds
from support.github import FakeGitHub
from support.golden import Transcript, recording_hooks
from support.mailbox import FakeMailbox, FakeServer
from support.oauth import FakeSignIn
from support.weather import FakeWeather
from support.words import WordEmbedder

# Why: fictional tokens, so transcripts carry the same Authorization every run. The phone's is the
# usual one and left out of transcripts; the Mac's shows, so you can tell who sent what.
token = "ito_example_phone_token_00000000000000000000000000000"
mac_token = "ito_example_mac_token_0000000000000000000000000000000"


class Running(BaseModel):
    """A server that's up: where it is, its parts, and the spec it generates."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    url: str
    clock: FakeClock
    store: Store
    engine: ScriptedEngine
    conversation: Conversation
    kumo: Kumo
    apple: FakeApple
    mail: FakeServer
    calendars: FakeDav
    microsoft: FakeSignIn
    github: FakeGitHub
    weather: FakeWeather
    spec: dict[str, Any]

    def tools(self, thread: str) -> str:
        token = self.kumo.callers.token(Caller(thread=thread))
        return f"{self.url}/tools/{token}/mcp"


@asynccontextmanager
async def on_a_port(app: ASGIApp) -> AsyncGenerator[str]:
    """Serve an app on a free local port and give its address."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.005)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        await serving


@asynccontextmanager
async def running(
    home: Path, clock: FakeClock, *, onboarded: bool = True
) -> AsyncGenerator[Running]:
    apple = FakeApple()
    calendars = FakeDav()
    microsoft = FakeSignIn("ms")
    github = FakeGitHub(home.with_name(f"{home.name}-github"))
    weather = FakeWeather()
    async with (
        on_a_port(apple.app) as apple_url,
        on_a_port(calendars.app) as dav_url,
        on_a_port(microsoft.app) as microsoft_url,
        on_a_port(github.app) as github_url,
        on_a_port(weather.app) as weather_url,
    ):
        hosts = dict.fromkeys(Environment, apple_url)
        config = Config(
            home=home,
            name="studio",
            port=0,
            microsoft=microsoft_url,
            github=github_url,
            github_api=github_url,
            weather=weather_url,
        )
        store = Store(config.database, clock)
        engine = ScriptedEngine(clock)
        apns = Apns(fake_key(), hosts)
        mail = FakeServer()
        app = create_app(
            config,
            clock,
            store,
            engine,
            SequentialIds(),
            apns,
            WordEmbedder(),
            lambda servers: FakeMailbox(mail, servers),
            lambda _, user, password, kind: Dav(dav_url, user, password, cards=kind == "cards"),
        )
        settings = uvicorn.Config(
            app, host="127.0.0.1", port=0, log_config=None, timeout_graceful_shutdown=1
        )
        server = uvicorn.Server(settings)
        serving = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.005)
        port = server.servers[0].sockets[0].getsockname()[1]
        kumo: Kumo = app.state.kumo
        # Why: tokens a phone pairs for are the same every run, so transcripts are.
        minted = iter(f"ito_paired_{n}" for n in range(1, 1000))
        app.state.new_token = lambda: next(minted)
        # Why: the tools' address carries the port, known only once the server is up.
        kumo.config = config.model_copy(update={"port": port})
        await store.write(auth.add, token, "phone")
        await store.write(auth.add, mac_token, "mac")
        if onboarded:
            # Why: most scenarios are about a server already set up; getting started's own say so.
            await store.write(onboarding.finished)
        try:
            conversation: Conversation = app.state.conversation
            url = f"http://127.0.0.1:{port}"
            yield Running(
                url=url,
                clock=clock,
                store=store,
                engine=engine,
                conversation=conversation,
                kumo=kumo,
                apple=apple,
                mail=mail,
                calendars=calendars,
                microsoft=microsoft,
                github=github,
                weather=weather,
                spec=app.openapi(),
            )
        finally:
            server.should_exit = True
            await serving


class Following:
    """A change stream being read, its changes waiting until the test takes them.

    Taking them in order keeps a transcript's order independent of network timing.
    """

    def __init__(self, transcript: Transcript) -> None:
        self._transcript = transcript
        self._arrived: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def arrive(self, change: dict[str, Any]) -> None:
        self._arrived.put_nowait(change)

    async def next(self) -> dict[str, Any]:
        """Take the next change (within five seconds) and record it."""
        async with asyncio.timeout(5):
            change = await self._arrived.get()
        self._transcript.event(change)
        return change

    async def until(self, done: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
        """Take changes, recording each, up to and including the first one `done` accepts."""
        taken = [await self.next()]
        while not done(taken[-1]):
            taken.append(await self.next())
        return taken


class Scenario:
    """A scenario's way in: clients whose every request and answer is recorded."""

    def __init__(self, server: Running, transcript: Transcript) -> None:
        self.server = server
        self.transcript = transcript

    def client(self, bearer: str | None = token) -> httpx.AsyncClient:
        headers = {} if bearer is None else {"Authorization": f"Bearer {bearer}"}
        usual = {"Authorization": f"Bearer {token}"}
        return httpx.AsyncClient(
            base_url=self.server.url,
            headers=headers,
            event_hooks=recording_hooks(self.transcript, usual),
        )

    @asynccontextmanager
    async def follow(self, after: int) -> AsyncGenerator[Following]:
        """Follow the change stream from `after` for as long as the block runs."""
        following = Following(self.transcript)
        async with self.client() as app:
            source = aconnect_sse(app, "GET", "/v1/changes", params={"after": after})
            async with source as events:

                async def read() -> None:
                    async for sse in events.aiter_sse():
                        following.arrive(json.loads(sse.data))

                reading = asyncio.create_task(read())
                try:
                    yield following
                finally:
                    reading.cancel()


@contextmanager
def in_a_thread(home: Path) -> Generator[str]:
    """Run the real server on its own thread and event loop, and give its URL.

    For tools that call it synchronously, such as Schemathesis.
    """
    started = threading.Event()
    where: list[str] = []
    stopping: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []

    async def serve() -> None:
        stop = asyncio.Event()
        async with running(home, FakeClock()) as server:
            where.append(server.url)
            stopping.append((asyncio.get_running_loop(), stop))
            started.set()
            await stop.wait()

    thread = threading.Thread(target=lambda: asyncio.run(serve()), daemon=True)
    thread.start()
    started.wait(10)
    try:
        yield where[0]
    finally:
        loop, stop = stopping[0]
        loop.call_soon_threadsafe(stop.set)
        thread.join(10)
