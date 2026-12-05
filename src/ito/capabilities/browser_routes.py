import asyncio
from typing import cast

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from pydantic import JsonValue

from ito.capabilities.hand import BrowserHand, BrowserState
from ito.core.models import Model
from ito.http import auth
from ito.http.auth import Authorized
from ito.http.problems import problems
from ito.store.database import Store

router = APIRouter(prefix="/v1/capabilities/browser", tags=["capabilities"])


class Tap(Model):
    """A touch on the page while you've taken over: a tap, typing, a key or a scroll."""

    kind: str
    x: float = 0
    y: float = 0
    text: str | None = None
    dy: float = 0


def _hand(request: Request) -> BrowserHand:
    return cast("BrowserHand", request.app.state.browser)


@router.get("/state", dependencies=[Authorized], responses=problems(401))
async def browser_state(request: Request) -> BrowserState:
    """Read how Kumo's browser stands, and what it needs you for."""
    return _hand(request).state


@router.post("/takeover", dependencies=[Authorized], responses=problems(401, 404, 409, 502))
async def take_over_browser(request: Request) -> BrowserState:
    """Take over the browser: its page streams to the stream socket, and your taps go to it."""
    return await _hand(request).take()


@router.post("/hand-back", dependencies=[Authorized], responses=problems(401, 404, 409, 502))
async def hand_back_browser(request: Request) -> BrowserState:
    """Hand the browser back; Kumo carries on in the thread that asked you."""
    return await _hand(request).hand_back()


@router.websocket("/stream")
async def stream(socket: WebSocket) -> None:
    # Why: a socket isn't in the OpenAPI document, so what it carries is said here: JPEG frames
    # as base64 text out while taken over, taps as JSON in.
    store = cast("Store", socket.app.state.store)
    given = socket.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not given or not await store.read(auth.known, auth.hashed(given)):
        await socket.close(code=4401)
        return
    await socket.accept()
    hand = cast("BrowserHand", socket.app.state.browser)
    async with hand.watch() as frames:

        async def send() -> None:
            while True:
                await socket.send_text(await frames.get())

        sending = asyncio.create_task(send())
        try:
            while True:
                tapped = Tap.model_validate_json(await socket.receive_text(), strict=False)
                payload: dict[str, JsonValue] = tapped.model_dump()
                await hand.tap(payload)
        except WebSocketDisconnect:
            return
        finally:
            sending.cancel()
