from collections.abc import AsyncIterator, Sequence
from typing import Protocol

from pydantic import JsonValue

from ito.engine.events import AgentAbout, EngineEvent, Input, ModelOption, TurnContext


# Why: Ito speaks its own vocabulary to every engine, so Codex is one adapter and a local model on
# the Mac Studio can be another.
class Engine(Protocol):
    def start(
        self, turn: str, thread: str, inputs: Sequence[Input], context: TurnContext
    ) -> AsyncIterator[EngineEvent]: ...

    # Why: background work starts fresh each time and is forgotten after, so what Kumo does
    # unseen never crowds the conversation it has with you.
    def work(self, run: str, prompt: str, context: TurnContext) -> AsyncIterator[EngineEvent]: ...

    async def steer(self, turn: str, given: Input) -> bool: ...

    async def interrupt(self, turn: str) -> None: ...

    async def compact(self, thread: str) -> bool: ...

    async def models(self) -> Sequence[ModelOption]: ...

    def about(self) -> AgentAbout: ...

    # Why: a short line, such as Life's, is one quick answer in the shape asked for, on the quick
    # model, with no tools and nothing remembered after.
    async def complete(self, prompt: str, schema: dict[str, JsonValue]) -> JsonValue: ...
