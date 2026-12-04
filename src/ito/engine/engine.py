from collections.abc import AsyncIterator, Sequence
from typing import Protocol

from ito.engine.events import EngineEvent, Input


# Why: Ito speaks its own vocabulary to every engine, so Codex is one adapter and a local model on
# the Mac Studio can be another.
class Engine(Protocol):
    def start(
        self, turn: str, thread: str, inputs: Sequence[Input]
    ) -> AsyncIterator[EngineEvent]: ...

    async def steer(self, turn: str, given: Input) -> bool: ...

    async def interrupt(self, turn: str) -> None: ...
