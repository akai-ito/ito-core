import asyncio
import contextlib
import logging
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

from pydantic import JsonValue

from ito.capabilities.rpc import Rpc, RpcError
from ito.capabilities.sdk import Approval, CallResult
from ito.conversation.models import AskOption
from ito.core.models import Model
from ito.core.problems import ConflictError, NotFoundError, UpstreamError
from ito.health.issues import Issues, Trouble
from ito.tools.callers import Caller

log = logging.getLogger(__name__)

# Why: an operation such as reading a page answers in seconds; this stops a stuck one for good.
call_deadline = 300.0
start_deadline = 60.0


class OperationInfo(Model):
    name: str
    description: str
    input: dict[str, JsonValue]


class Manifest(Model):
    id: str
    title: str
    summary: str
    skill: str
    operations: tuple[OperationInfo, ...]


type Ask = Callable[[str, str, list[AskOption], str], Awaitable[str | None]]
type Topic = Callable[[str, JsonValue], Awaitable[None]]


class Process:
    def __init__(self, id_: str, command: Sequence[str], folder: Path, host: Host) -> None:
        self.id = id_
        self._command = list(command)
        self._folder = folder
        self._host = host
        self._child: asyncio.subprocess.Process | None = None
        self._rpc: Rpc | None = None
        self._reading: asyncio.Task[None] | None = None
        self.manifest: Manifest | None = None

    async def start(self, values: dict[str, JsonValue]) -> Manifest:
        self._folder.mkdir(parents=True, exist_ok=True)
        child = await asyncio.create_subprocess_exec(
            *self._command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            cwd=str(self._folder),
            limit=64 * 1024 * 1024,
        )
        stdin, stdout = child.stdin, child.stdout
        if stdin is None or stdout is None:
            message = f"{self.id} started without its pipes."
            raise UpstreamError(message)

        async def write(data: bytes) -> None:
            stdin.write(data)
            await stdin.drain()

        async def handle(method: str, params: JsonValue) -> JsonValue:
            return await self._host.answer(self.id, method, params)

        async def notified(method: str, params: JsonValue) -> None:
            await self._host.heard(self.id, method, params)

        rpc = Rpc(stdout, write, handle, notified)
        self._child, self._rpc = child, rpc
        self._reading = asyncio.create_task(rpc.run())
        try:
            found = await rpc.request("initialize", {}, start_deadline)
            self.manifest = Manifest.model_validate(found, strict=False)
            await rpc.request(
                "start", {"values": values, "folder": str(self._folder)}, start_deadline
            )
        except (RpcError, TimeoutError) as failed:
            await self.stop()
            message = f"{self.id} didn't start: {failed}"
            raise UpstreamError(message) from None
        return self.manifest

    async def call(self, operation: str, given: JsonValue, caller: Caller) -> CallResult:
        if self._rpc is None:
            message = f"{self.id} isn't running."
            raise ConflictError(message)
        asked: dict[str, JsonValue] = {
            "operation": operation,
            "input": given,
            "thread": caller.thread,
            "run": caller.run,
        }
        try:
            found = await self._rpc.request("call", asked, call_deadline)
        except RpcError as refused:
            raise UpstreamError(refused.message) from None
        except TimeoutError:
            message = f"{self.id} didn't finish {operation} in time."
            raise UpstreamError(message) from None
        return CallResult.model_validate(found, strict=False)

    async def control(self, name: str, given: JsonValue) -> JsonValue:
        if self._rpc is None:
            message = f"{self.id} isn't running."
            raise ConflictError(message)
        try:
            return await self._rpc.request("control", {"name": name, "input": given}, call_deadline)
        except RpcError as refused:
            raise UpstreamError(refused.message) from None

    async def stop(self) -> None:
        if self._rpc is not None and self._child is not None and self._child.returncode is None:
            with contextlib.suppress(RpcError, TimeoutError, ConnectionError):
                await self._rpc.request("stop", {}, 10.0)
        if self._child is not None and self._child.returncode is None:
            self._child.terminate()
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(5):
                    await self._child.wait()
            if self._child.returncode is None:
                self._child.kill()
        if self._reading is not None:
            self._reading.cancel()
        self._rpc = None


# Why: capabilities like the browser run as processes of their own, so a crash or a heavy page
# never takes Ito down, and each speaks to Ito the same small way.
class Host:
    def __init__(self, issues: Issues, folder: Path) -> None:
        self._issues = issues
        self._folder = folder
        self.processes: dict[str, Process] = {}
        self.ask: Ask | None = None
        self.topics: dict[str, list[Topic]] = {}

    async def launch(
        self, id_: str, command: Sequence[str], values: dict[str, JsonValue]
    ) -> Manifest:
        await self.stop(id_)
        process = Process(id_, command, self._folder / id_, self)
        manifest = await process.start(values)
        self.processes[id_] = process
        return manifest

    def python(self, module: str) -> list[str]:
        return [sys.executable, "-m", module]

    async def stop(self, id_: str) -> None:
        process = self.processes.pop(id_, None)
        if process is not None:
            await process.stop()

    def _process(self, id_: str) -> Process:
        process = self.processes.get(id_)
        if process is None:
            message = f"There's no capability {id_} running: it may be off in Settings."
            raise NotFoundError(message)
        return process

    async def call(self, id_: str, operation: str, given: JsonValue, caller: Caller) -> CallResult:
        return await self._process(id_).call(operation, given, caller)

    async def control(self, id_: str, name: str, given: JsonValue) -> JsonValue:
        return await self._process(id_).control(name, given)

    def operations(self, id_: str) -> Manifest:
        manifest = self._process(id_).manifest
        if manifest is None:
            message = f"{id_} hasn't started."
            raise ConflictError(message)
        return manifest

    async def answer(self, id_: str, method: str, params: JsonValue) -> JsonValue:
        if method != "approve":
            message = f"Ito doesn't answer {method}."
            raise RpcError(message)
        approval = Approval.model_validate(params, strict=False)
        where = params.get("where") if isinstance(params, dict) else None
        thread = where.get("thread") if isinstance(where, dict) else None
        if not isinstance(thread, str) or self.ask is None:
            message = "That needs their OK, which only the chat can ask: do it from the chat."
            raise RpcError(message)
        options = [AskOption(label=label, acts=n == 0) for n, label in enumerate(approval.options)]
        answer = await self.ask(thread, approval.question, options, approval.preview)
        approved = (
            answer is not None and bool(approval.options) and answer.strip() == approval.options[0]
        )
        log.info("%s asked for approval: %s", id_, "approved" if approved else "declined")
        return {"approved": approved}

    async def heard(self, id_: str, method: str, params: JsonValue) -> None:
        given = params if isinstance(params, dict) else {}
        if method == "status":
            state, detail = given.get("state"), given.get("detail")
            trouble = None
            if state == "needs_you":
                trouble = Trouble(
                    area="capabilities",
                    title=f"{id_.capitalize()} needs you",
                    detail=str(detail or "It stopped working."),
                    fix=f"Open Settings, Capabilities, {id_.capitalize()}, and do what it says.",
                )
            await self._issues.report(f"capability:{id_}", trouble, at_once=True)
        elif method == "publish":
            topic = str(given.get("topic", ""))
            for listener in self.topics.get(f"{id_}:{topic}", []):
                await listener(topic, given.get("data"))

    async def close(self) -> None:
        for id_ in list(self.processes):
            await self.stop(id_)
