from collections.abc import AsyncIterator, Sequence

from pydantic import JsonValue

from ito.core.problems import UnavailableError
from ito.engine.events import AgentAbout, EngineEvent, Failed, Input, ModelOption, TurnContext


# Why: until an engine is set up, a turn fails with a plain reason instead of pretending to answer.
class NoEngine:
    async def start(
        self, turn: str, thread: str, inputs: Sequence[Input], context: TurnContext
    ) -> AsyncIterator[EngineEvent]:
        yield Failed(error="Kumo has no engine on this server yet.")

    async def work(self, run: str, prompt: str, context: TurnContext) -> AsyncIterator[EngineEvent]:
        yield Failed(error="Kumo has no engine on this server yet.")

    async def compact(self, thread: str) -> bool:
        return False

    async def steer(self, turn: str, given: Input) -> bool:
        return False

    async def interrupt(self, turn: str) -> None:
        return None

    async def models(self) -> Sequence[ModelOption]:
        return ()

    def about(self) -> AgentAbout:
        return AgentAbout(model=None, account=None)

    async def complete(self, prompt: str, schema: dict[str, JsonValue]) -> JsonValue:
        message = "Kumo has no engine on this server yet."
        raise UnavailableError(message)
