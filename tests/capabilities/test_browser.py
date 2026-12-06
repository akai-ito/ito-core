"""The browser capability, driven as Kumo drives it, against a page of our own."""

import asyncio
import json
import shutil
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Route
from support.engine import Call, reply
from support.server import Running, on_a_port, token
from websockets.asyncio.client import connect

from ito.capabilities.host import Host
from ito.conversation.models import AskOption
from ito.core.clock import SystemClock
from ito.health.issues import Issues
from ito.store.database import Store
from ito.tools.callers import Caller

page = """<html><head><title>Kestrel Bakery</title></head><body>
<label>Name <input name="name"></label>
<label>Password <input type="password" name="password"></label>
<button>Place order</button>
<button onclick="document.title='Booked'">Book a table</button>
</body></html>"""

cached = Path.home() / "Library" / "Caches" / "ms-playwright" / "chromium_headless_shell-1255"
linux = Path.home() / ".cache" / "ms-playwright" / "chromium_headless_shell-1255"
needs_chromium = pytest.mark.skipif(
    not cached.exists() and not linux.exists() and shutil.which("chromium") is None,
    reason="Playwright's Chromium isn't installed here: uv run playwright install",
)


def _refs(text: str) -> dict[str, str]:
    return {
        line.split('"')[1]: line.split("[ref=")[1].split("]")[0]
        for line in text.splitlines()
        if "[ref=" in line and '"' in line
    }


@needs_chromium
async def test_kumo_browses_and_its_hand_stops_where_it_should(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ITO_BROWSER_HEADLESS", "1")

    async def home(_: Request) -> HTMLResponse:
        return HTMLResponse(page)

    site = Starlette(routes=[Route("/", home)])
    store = Store(tmp_path / "ito.sqlite3", SystemClock())
    await store.open()
    host = Host(Issues(store, SystemClock()), tmp_path / "capabilities")
    asked: list[str] = []

    async def ask(thread: str, question: str, options: list[AskOption], preview: str) -> str | None:
        del thread
        asked.append(f"{question}\n\n{preview}")
        return options[0].label

    host.ask = ask
    caller = Caller(thread="main")
    try:
        await host.launch("browser", [sys.executable, "-m", "ito.capabilities.browser"], {})
        async with on_a_port(site) as url:
            opened = await host.call("browser", "open", {"url": url}, caller)
            assert "Kestrel Bakery" in opened.text
            refs = _refs(opened.text)
            typed = await host.call(
                "browser", "act", {"ref": refs["Name"], "action": "type", "text": "Mira"}, caller
            )
            assert "Mira" in typed.text
            refs = _refs(typed.text)
            with pytest.raises(Exception, match="never typed by you"):
                await host.call(
                    "browser",
                    "act",
                    {"ref": refs["Password"], "action": "type", "text": "x"},
                    caller,
                )
            with pytest.raises(Exception, match="#218"):
                await host.call("browser", "act", {"ref": refs["Place order"]}, caller)
            pressed = await host.call(
                "browser",
                "commit",
                {"ref": refs["Book a table"], "summary": "A table for two at eight"},
                caller,
            )
            assert "Pressed" in pressed.text
            assert asked
            shot = await host.call("browser", "read", {"screenshot": True}, caller)
            assert shot.images
    finally:
        await host.close()
        await store.close()


form = """<html><head><title>Kestrel Bakery</title></head><body style="margin:0">
<label>Name <input name="name" style="position:absolute;left:0;top:0;width:390px;height:60px">
</label></body></html>"""


async def _until[T](read: Callable[[], Awaitable[T]], done: Callable[[T], bool]) -> T:
    async with asyncio.timeout(20):
        while not done(found := await read()):
            await asyncio.sleep(0.05)
    return found


@needs_chromium
async def test_you_take_the_page_and_hand_it_back_to_kumo(
    ito: Running, monkeypatch: pytest.MonkeyPatch
) -> None:
    """You take the page from Kumo, and handing it back wakes Kumo in its thread.

    You watch while Kumo opens a bakery's page: it streams as Kumo works, and your taps don't
    reach it. Kumo asks you to sign in. You take the page, keeping the thread that asked; tapping
    the field says it has the focus, and you fill it. Handing back wakes Kumo in that thread.
    Stopping the task leaves the browser idle.
    """
    monkeypatch.setenv("ITO_BROWSER_HEADLESS", "1")

    async def home(_: Request) -> HTMLResponse:
        return HTMLResponse(form)

    headers = {"Authorization": f"Bearer {token}"}
    socket_url = ito.url.replace("http://", "ws://") + "/v1/capabilities/browser/stream"
    pictures: list[bytes] = []
    said: list[dict[str, Any]] = []
    async with (
        on_a_port(Starlette(routes=[Route("/", home)])) as site,
        httpx.AsyncClient(base_url=ito.url, headers=headers) as phone,
    ):
        assert (await phone.put("/v1/capabilities/browser", json={"values": {}})).is_success
        ito.engine.next_turn(
            Call(
                tool="capability_call",
                arguments={"capability": "browser", "operation": "open", "params": {"url": site}},
            ),
            Call(
                tool="capability_call",
                arguments={
                    "capability": "browser",
                    "operation": "takeover",
                    "params": {"need": "login", "why": "Sign in to Kestrel Bakery"},
                },
            ),
            *reply("Over to you."),
        )
        async with connect(socket_url, additional_headers=headers, proxy=None) as socket:

            async def read() -> None:
                async for frame in socket:
                    if isinstance(frame, bytes):
                        pictures.append(frame)
                    else:
                        said.append(json.loads(frame))

            reading = asyncio.create_task(read())

            async def state() -> dict[str, Any]:
                return (await phone.get("/v1/capabilities/browser/state")).json()

            await phone.post("/v1/messages", json={"id": "msg-1", "text": "Book the bakery"})
            asked = await _until(state, lambda s: s["state"] == "needs_you")
            assert asked["thread"] == "main"
            await _until(lambda: asyncio.sleep(0, pictures), bool)
            await socket.send(json.dumps({"type": "tap", "x": 10, "y": 10}))
            await _until(lambda: asyncio.sleep(0, said), lambda s: s[-1]["type"] == "refused")
            taken = (await phone.post("/v1/capabilities/browser/takeover")).json()
            assert (taken["state"], taken["thread"]) == ("taken", "main")
            await socket.send(json.dumps({"kind": "tap", "x": 100, "y": 30}))
            focus = await _until(lambda: asyncio.sleep(0, said), lambda s: s[-1]["type"] == "focus")
            assert focus[-1]["field"]["kind"] == "text"
            await socket.send(json.dumps({"type": "fill", "text": "Mira"}))
            ito.engine.next_turn(*reply("Signed in, carrying on."))
            await phone.post("/v1/capabilities/browser/hand-back")
            await _until(lambda: asyncio.sleep(0, ito.engine.started), lambda s: len(s) == 2)
            stopped = (await phone.delete("/v1/capabilities/browser/task")).json()
            reading.cancel()
    assert ito.engine.started[-1] == ("main", ["I've handed the browser back."])
    assert any(s["type"] == "view" and s["url"].startswith(site) for s in said)
    assert not any(s["type"] == "refused" for s in said[said.index(focus[-1]) :])
    assert stopped["state"] == "idle"
