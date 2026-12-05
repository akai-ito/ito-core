"""A scripted engine: each turn plays the next script it's given, on the fake clock."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Sequence
from datetime import timedelta

from ito.core.models import Model
from ito.engine.events import (
    EngineEvent,
    Input,
    MessageKind,
    ModelOption,
    Stopped,
    Text,
    TextEnded,
    TextStarted,
    TurnContext,
)
from support.fakes import FakeClock


class Delay(Model):
    """Move the fake clock on, as time passing while Kumo writes."""

    ms: int


class Hold(Model):
    """Wait here until the test releases the turn, or it's stopped."""


type Play = EngineEvent | Delay | Hold


def reply(text: str) -> list[Play]:
    return [TextStarted(kind=MessageKind.REPLY), Text(text=text), TextEnded()]


class ScriptedEngine:
    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self._scripts: deque[list[Play]] = deque()
        self._released: dict[str, asyncio.Event] = {}
        self._stopped: set[str] = set()
        self.started: list[tuple[str, list[str]]] = []
        self.steered: list[tuple[str, str]] = []
        self.contexts: list[TurnContext] = []

    def next_turn(self, *plays: Play) -> None:
        self._scripts.append(list(plays))

    def release(self) -> None:
        for released in self._released.values():
            released.set()

    async def start(
        self, turn: str, thread: str, inputs: Sequence[Input], context: TurnContext
    ) -> AsyncIterator[EngineEvent]:
        self.started.append((thread, [given.text for given in inputs]))
        self.contexts.append(context)
        script = self._scripts.popleft() if self._scripts else reply("Done.")
        self._released[turn] = asyncio.Event()
        try:
            for play in script:
                if turn in self._stopped:
                    yield Stopped()
                    return
                match play:
                    case Delay(ms=ms):
                        self._clock.advance(timedelta(milliseconds=ms))
                    case Hold():
                        await self._released[turn].wait()
                        self._released[turn].clear()
                    case _:
                        yield play
            if turn in self._stopped:
                yield Stopped()
        finally:
            self._released.pop(turn, None)

    async def steer(self, turn: str, given: Input) -> bool:
        if turn not in self._released:
            return False
        self.steered.append((turn, given.text))
        return True

    async def models(self) -> Sequence[ModelOption]:
        return ()

    async def interrupt(self, turn: str) -> None:
        self._stopped.add(turn)
        if turn in self._released:
            self._released[turn].set()
