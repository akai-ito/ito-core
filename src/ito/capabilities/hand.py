import asyncio
import contextlib
from collections.abc import AsyncGenerator
from typing import Literal

from pydantic import JsonValue

from ito.capabilities.host import Host
from ito.conversation.models import NewMessage
from ito.conversation.turns import Conversation
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.models import Model, Moment
from ito.core.text import first_line
from ito.push.models import Push, PushKind
from ito.push.notifier import Notifier
from ito.store.database import Store, Tx

# Why: a watcher that falls behind skips frames rather than queueing a stale picture.
backlog = 2


class BrowserState(Model):
    """How Kumo's browser stands: idle, working, needing your hand, or taken over by you."""

    state: Literal["off", "idle", "working", "needs_you", "taken"]
    need: str | None = None
    why: str | None = None
    site: str | None = None
    step: str | None = None
    thread: str | None = None
    at: Moment | None = None


class BrowserChange(Model):
    id: int
    at: Moment
    kind: Literal["browser"] = "browser"
    op: Literal["put"] = "put"
    key: Literal["browser"] = "browser"
    value: BrowserState


def _announce(tx: Tx, state: BrowserState) -> None:
    tx.change(BrowserChange(**tx.stamp(), value=state))


# Why: the browser is a hand Kumo uses for them; when it needs them, their phone shows the page
# live and their taps go to it, until they hand it back and Kumo carries on in the same thread.
class BrowserHand:
    def __init__(
        self,
        host: Host,
        conversation: Conversation,
        notifier: Notifier,
        clock: Clock,
        ids: Ids,
        db: Store | None = None,
    ) -> None:
        self._host = host
        self._conversation = conversation
        self._notifier = notifier
        self._clock = clock
        self._ids = ids
        self.state = BrowserState(state="off")
        self.store = db
        self._watchers: set[asyncio.Queue[str]] = set()
        host.topics["browser:state"] = [self._changed]
        host.topics["browser:frame"] = [self._frame]

    async def _changed(self, topic: str, data: JsonValue) -> None:
        del topic
        given = data if isinstance(data, dict) else {}
        before = self.state
        self.state = BrowserState.model_validate(given, strict=False).model_copy(
            update={"at": self._clock.now()}
        )
        if self.store is not None and self.state != before:
            await self.store.write(_announce, self.state)
        if self.state.state == "needs_you" and before.state != "needs_you":
            text = first_line(self.state.why or "Kumo's browser needs your hand")
            await self._notifier.push(
                Push(kind=PushKind.TAKEOVER, text=text, thread=self.state.thread)
            )

    async def _frame(self, topic: str, data: JsonValue) -> None:
        del topic
        frame = data.get("data") if isinstance(data, dict) else None
        if not isinstance(frame, str):
            return
        for queue in list(self._watchers):
            if queue.qsize() < backlog:
                queue.put_nowait(frame)

    async def take(self) -> BrowserState:
        await self._host.control("browser", "take", {})
        return self.state

    async def tap(self, given: dict[str, JsonValue]) -> None:
        await self._host.control("browser", "input", given)

    async def hand_back(self) -> BrowserState:
        answered = await self._host.control("browser", "hand_back", {})
        thread = answered.get("thread") if isinstance(answered, dict) else None
        if isinstance(thread, str):
            await self._conversation.send(
                NewMessage(
                    id=self._ids.new("m"),
                    thread=thread,
                    text="I've handed the browser back.",
                    attachments=[],
                )
            )
        return self.state

    @contextlib.asynccontextmanager
    async def watch(self) -> AsyncGenerator[asyncio.Queue[str]]:
        queue: asyncio.Queue[str] = asyncio.Queue()
        self._watchers.add(queue)
        try:
            yield queue
        finally:
            self._watchers.discard(queue)
