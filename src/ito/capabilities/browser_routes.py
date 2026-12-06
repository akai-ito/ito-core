import asyncio
import json
from typing import cast

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from pydantic import JsonValue

from ito.capabilities.hand import BrowserHand, BrowserState
from ito.core.models import Model
from ito.core.problems import ItoError
from ito.http import auth
from ito.http.auth import Authorized
from ito.http.problems import problems
from ito.store.database import Store

router = APIRouter(prefix="/v1/capabilities/browser", tags=["capabilities"])


class Tap(Model):
    """What you do to the page while you hold it, as main's stream carried it up.

    `type` (or `kind`, as before) is tap, touch, scroll, text, fill, key, navigate or viewport.
    """

    type: str | None = None
    kind: str | None = None
    phase: str | None = None
    x: float = 0
    y: float = 0
    dx: float = 0
    dy: float = 0
    text: str | None = None
    key: str | None = None
    url: str | None = None
    action: str | None = None
    width: float | None = None
    height: float | None = None
    keyboard: float = 0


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


@router.delete("/task", dependencies=[Authorized], responses=problems(401, 404, 409, 502))
async def stop_browser_task(request: Request) -> BrowserState:
    """Stop Kumo's browsing task: a step it's in, finishes; a takeover ends without waking Kumo.

    The page stays as it is, unpressed. Stopping with no task changes nothing.
    """
    return await _hand(request).stop()


async def _watched(socket: WebSocket, hand: BrowserHand) -> None:
    async with hand.watch() as frames:

        async def send() -> None:
            while True:
                frame = await frames.get()
                if isinstance(frame, bytes):
                    await socket.send_bytes(frame)
                else:
                    await socket.send_text(frame)

        sending = asyncio.create_task(send())
        try:
            while True:
                tapped = Tap.model_validate_json(await socket.receive_text(), strict=False)
                payload: dict[str, JsonValue] = tapped.model_dump(exclude_none=True)
                refused = await hand.tap(payload)
                if refused is not None:
                    await socket.send_text(json.dumps({"type": "refused", "message": refused}))
        finally:
            sending.cancel()


@router.websocket("/stream")
async def stream(socket: WebSocket) -> None:
    # Why: a socket isn't in the OpenAPI document, so what it carries is said here. Down, while
    # any socket is open: the page as JPEG binary frames, and JSON text frames `view` {url,
    # width, height} and, while you hold it, `focus` {field: {kind, label, box, length} | null}
    # and `refused` {message}. Up, JSON: tap, touch, scroll, text, fill, key, navigate, viewport.
    store = cast("Store", socket.app.state.store)
    given = socket.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not given or not await store.read(auth.known, auth.hashed(given)):
        await socket.close(code=4401)
        return
    await socket.accept()
    hand = cast("BrowserHand", socket.app.state.browser)
    try:
        await _watched(socket, hand)
    except WebSocketDisconnect:
        return
    except ItoError as failed:
        await socket.close(code=4503, reason=failed.title[:120])
