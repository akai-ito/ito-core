"""A scripted engine: each turn plays the next script it's given, on the fake clock."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Sequence
from datetime import timedelta

from mcp.client.client import Client
from pydantic import JsonValue

from ito.core.models import Model
from ito.core.problems import UpstreamError
from ito.engine.events import (
    AgentAbout,
    EngineEvent,
    Input,
    MessageKind,
    ModelOption,
    StepKind,
    StepStarted,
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


class Call(Model):
    """Call one of Kumo's tools, as Codex would, at the address the turn was given.

    `door` "cli" is an `ito <group>` command run in Kumo's shell.
    """

    tool: str
    arguments: dict[str, JsonValue]
    door: str = "tools"


type Play = EngineEvent | Delay | Hold | Call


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
        self._work: deque[list[Play]] = deque()
        self._lines: deque[JsonValue] = deque()
        self.lined: list[str] = []
        self.worked: list[tuple[str, str]] = []
        self.working = asyncio.Event()
        self.compacted: list[str] = []
        self.called: list[tuple[str, str]] = []
        self.signed_in = AgentAbout(model=None, account=None)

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
        async for event in self._play(turn, script, context.tools):
            yield event

    async def _play(
        self, turn: str, script: list[Play], tools: str | None
    ) -> AsyncIterator[EngineEvent]:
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
                    case Call(tool=tool, arguments=arguments, door=door) if tools is not None:
                        facts: dict[str, JsonValue] = {"tool": tool, "arguments": arguments}
                        yield StepStarted(key=tool, kind=StepKind.TOOL, title=tool, facts=facts)
                        address = (
                            tools
                            if door == "tools"
                            else tools.replace("/tools/", "/cli/").replace("/work/", "/cli/")
                        )
                        async with Client(address) as client:
                            result = await client.call_tool(tool, arguments)
                        self.called.append((tool, str(result.content)))
                    case Call():
                        pass
                    case _:
                        yield play
            if turn in self._stopped:
                yield Stopped()
        finally:
            self._released.pop(turn, None)

    def next_line(self, answer: JsonValue) -> None:
        """Answer the next quick line, such as one of Life's, with this."""
        self._lines.append(answer)

    async def complete(self, prompt: str, schema: dict[str, JsonValue]) -> JsonValue:
        del schema
        self.lined.append(prompt)
        if not self._lines:
            message = "No line was scripted."
            raise UpstreamError(message)
        return self._lines.popleft()

    def next_work(self, *plays: Play) -> None:
        self._work.append(list(plays))

    async def work(self, run: str, prompt: str, context: TurnContext) -> AsyncIterator[EngineEvent]:
        self.worked.append((run, prompt))
        self.working.set()
        self.contexts.append(context)
        script = self._work.popleft() if self._work else reply("Nothing needed.")
        async for event in self._play(run, script, context.tools):
            yield event

    async def compact(self, thread: str) -> bool:
        self.compacted.append(thread)
        return True

    async def steer(self, turn: str, given: Input) -> bool:
        if turn not in self._released:
            return False
        self.steered.append((turn, given.text))
        return True

    async def models(self) -> Sequence[ModelOption]:
        return ()

    def about(self) -> AgentAbout:
        return self.signed_in

    async def interrupt(self, turn: str) -> None:
        self._stopped.add(turn)
        if turn in self._released:
            self._released[turn].set()
