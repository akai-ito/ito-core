import asyncio
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Protocol, cast

from pydantic import JsonValue, ValidationError

from ito.capabilities.rpc import Rpc, RpcError
from ito.core.models import Model


class Approval(Model):
    """What a capability wants them to agree to, asked where the call came from."""

    question: str
    preview: str
    options: tuple[str, ...]
    pictures: tuple[str, ...] = ()


class CallResult(Model):
    text: str
    images: tuple[str, ...] = ()


class Context:
    def __init__(self, rpc: Rpc, values: dict[str, JsonValue], folder: Path) -> None:
        self.rpc = rpc
        self.values = values
        self.folder = folder

    async def status(self, state: str, detail: str | None = None) -> None:
        await self.rpc.notify("status", {"state": state, "detail": detail})

    async def publish(self, topic: str, data: JsonValue) -> None:
        await self.rpc.notify("publish", {"topic": topic, "data": data})


class CallContext(Context):
    def __init__(self, base: Context, thread: str | None, run: str | None) -> None:
        super().__init__(base.rpc, base.values, base.folder)
        self.thread = thread
        self.run = run

    async def approve(self, approval: Approval) -> bool:
        where: dict[str, JsonValue] = {"thread": self.thread, "run": self.run}
        asked = approval.model_dump(mode="json") | {"where": where}
        answered = await self.rpc.request("approve", asked)
        return isinstance(answered, dict) and answered.get("approved") is True


class Runs(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def description(self) -> str: ...

    def schema(self) -> dict[str, JsonValue]: ...

    async def call(self, raw: JsonValue, context: CallContext) -> CallResult: ...


class Controls(Protocol):
    @property
    def name(self) -> str: ...

    async def control(self, raw: JsonValue, context: Context) -> JsonValue: ...


class Operation[I: Model]:
    def __init__(
        self,
        name: str,
        description: str,
        given: type[I],
        run: Callable[[I, CallContext], Awaitable[CallResult]],
    ) -> None:
        self.name = name
        self.description = description
        self.given = given
        self.run = run

    def schema(self) -> dict[str, JsonValue]:
        return cast("dict[str, JsonValue]", self.given.model_json_schema())

    async def call(self, raw: JsonValue, context: CallContext) -> CallResult:
        try:
            parsed = self.given.model_validate(raw, strict=False)
        except ValidationError as wrong:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'input'}: {e['msg']}" for e in wrong.errors()
            )
            message = f"That input doesn't fit: {problems}."
            raise RpcError(message) from None
        return await self.run(parsed, context)


class Control[I: Model]:
    def __init__(
        self, name: str, given: type[I], run: Callable[[I, Context], Awaitable[JsonValue]]
    ) -> None:
        self.name = name
        self.given = given
        self.run = run

    async def control(self, raw: JsonValue, context: Context) -> JsonValue:
        return await self.run(self.given.model_validate(raw or {}, strict=False), context)


class Capability:
    def __init__(
        self,
        id_: str,
        title: str,
        summary: str,
        operations: Sequence[Runs],
        controls: Sequence[Controls] = (),
        start: Callable[[Context], Awaitable[None]] | None = None,
        stop: Callable[[], Awaitable[None]] | None = None,
        skill: str = "",
    ) -> None:
        self.id = id_
        self.title = title
        self.summary = summary
        self.operations = {o.name: o for o in operations}
        self.controls = {c.name: c for c in controls}
        self.start = start
        self.stop = stop
        self.skill = skill
        self._context: Context | None = None

    def manifest(self) -> dict[str, JsonValue]:
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "skill": self.skill,
            "operations": [
                {
                    "name": o.name,
                    "description": o.description,
                    "input": o.schema(),
                }
                for o in self.operations.values()
            ],
        }

    async def handle(self, rpc: Rpc, method: str, params: JsonValue) -> JsonValue:
        given = params if isinstance(params, dict) else {}
        match method:
            case "initialize":
                return self.manifest()
            case "start":
                values = given.get("values")
                self._context = Context(
                    rpc,
                    values if isinstance(values, dict) else {},
                    Path(str(given.get("folder", "."))),
                )
                if self.start is not None:
                    await self.start(self._context)
                return {}
            case "call":
                return await self._call(given)
            case "control":
                control = self.controls.get(str(given.get("name")))
                if control is None or self._context is None:
                    message = f"{self.title} has no control {given.get('name')}."
                    raise RpcError(message)
                return await control.control(given.get("input") or {}, self._context)
            case "stop":
                if self.stop is not None:
                    await self.stop()
                return {}
            case _:
                message = f"{self.title} doesn't handle {method}."
                raise RpcError(message)

    async def _call(self, given: dict[str, JsonValue]) -> JsonValue:
        if self._context is None:
            message = f"{self.title} hasn't started."
            raise RpcError(message)
        operation = self.operations.get(str(given.get("operation")))
        if operation is None:
            message = f"{self.title} has no operation {given.get('operation')}."
            raise RpcError(message)
        thread, run = given.get("thread"), given.get("run")
        context = CallContext(
            self._context,
            thread if isinstance(thread, str) else None,
            run if isinstance(run, str) else None,
        )
        result = await operation.call(given.get("input") or {}, context)
        return result.model_dump(mode="json")


def serve(capability: Capability) -> None:
    async def main() -> None:
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader()
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)

        async def write(data: bytes) -> None:
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()

        async def ignore(method: str, params: JsonValue) -> None:
            del method, params

        holder: list[Rpc] = []

        async def handle(method: str, params: JsonValue) -> JsonValue:
            return await capability.handle(holder[0], method, params)

        rpc = Rpc(reader, write, handle, ignore)
        holder.append(rpc)
        await rpc.run()

    asyncio.run(main())
