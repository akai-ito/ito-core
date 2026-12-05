"""The browser capability, driven as Kumo drives it, against a page of our own."""

import shutil
import sys
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse
from starlette.routing import Route
from support.server import on_a_port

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
