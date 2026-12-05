import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from typing import cast

from pydantic import JsonValue

log = logging.getLogger(__name__)

type Handler = Callable[[str, JsonValue], Awaitable[JsonValue]]
type Listener = Callable[[str, JsonValue], Awaitable[None]]


class RpcError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# Why: Ito and a capability talk JSON-RPC 2.0, one message per line on the child's stdin and
# stdout, so a capability can be any process and a crash is just a closed pipe.
class Rpc:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        write: Callable[[bytes], Awaitable[None]],
        handle: Handler,
        notified: Listener,
    ) -> None:
        self._reader = reader
        self._write = write
        self._handle = handle
        self._notified = notified
        self._next = 0
        self._waiting: dict[int, asyncio.Future[JsonValue]] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    async def _send(self, message: dict[str, JsonValue]) -> None:
        await self._write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode())

    async def notify(self, method: str, params: JsonValue) -> None:
        await self._send({"method": method, "params": params})

    async def request(
        self, method: str, params: JsonValue, deadline: float | None = None
    ) -> JsonValue:
        self._next += 1
        id_ = self._next
        waiting: asyncio.Future[JsonValue] = asyncio.get_running_loop().create_future()
        self._waiting[id_] = waiting
        await self._send({"id": id_, "method": method, "params": params})
        try:
            async with asyncio.timeout(deadline):
                return await waiting
        finally:
            self._waiting.pop(id_, None)

    async def run(self) -> None:
        try:
            while line := await self._reader.readline():
                with contextlib.suppress(json.JSONDecodeError):
                    message = json.loads(line)
                    if isinstance(message, dict):
                        self._take(cast("dict[str, JsonValue]", message))
        finally:
            for waiting in self._waiting.values():
                if not waiting.done():
                    waiting.set_exception(RpcError("The capability stopped."))

    def _take(self, message: dict[str, JsonValue]) -> None:
        method = message.get("method")
        id_ = message.get("id")
        if not isinstance(method, str):
            if isinstance(id_, int) and id_ in self._waiting:
                waiting = self._waiting[id_]
                error = message.get("error")
                if isinstance(error, dict):
                    waiting.set_exception(RpcError(str(error.get("message", "refused"))))
                else:
                    waiting.set_result(message.get("result"))
            return
        params = message.get("params")
        task = asyncio.create_task(self._answer(method, params, id_))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _answer(self, method: str, params: JsonValue, id_: JsonValue) -> None:
        if id_ is None:
            try:
                await self._notified(method, params)
            except Exception:
                log.exception("A notification couldn't be handled")
            return
        try:
            result = await self._handle(method, params)
        except RpcError as refused:
            await self._send({"id": id_, "error": {"code": 1, "message": refused.message}})
            return
        except Exception as failed:
            log.exception("A request couldn't be answered")
            await self._send({"id": id_, "error": {"code": -32603, "message": str(failed)}})
            return
        await self._send({"id": id_, "result": result})
