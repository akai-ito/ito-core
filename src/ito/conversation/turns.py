import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta

from ito.conversation import store
from ito.conversation.models import (
    Ask,
    AskOption,
    Message,
    NewMessage,
    Outcome,
    Shared,
    StartedBy,
    Thread,
    Turn,
    main,
)
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.problems import ConflictError, ItoError, NotFoundError
from ito.engine.engine import Engine
from ito.engine.events import (
    EngineEvent,
    Failed,
    Input,
    Progress,
    StepEnded,
    StepStarted,
    StepUpdated,
    Stopped,
    Text,
    TextEnded,
    TextStarted,
    TurnContext,
)
from ito.store.database import Store
from ito.tools.callers import Caller

log = logging.getLogger(__name__)

# Why: streamed text goes out in pieces at most this often, so a long reply isn't a write per word.
coalesce = timedelta(milliseconds=100)
# Why: Stop must always work; an engine that doesn't stop within this is cut off.
stop_grace = 5.0


class _Lane:
    def __init__(self) -> None:
        self.turn: str | None = None
        self.task: asyncio.Task[None] | None = None
        self.waiting: list[Input] = []
        self.ending = Outcome.STOPPED
        self.ask: tuple[str, asyncio.Future[str | None]] | None = None


class _Writer:
    def __init__(self, conversation: Conversation, thread: str, turn: str) -> None:
        self._db = conversation.store
        self._ids = conversation.ids
        self._clock = conversation.clock
        self._thread = thread
        self._turn = turn
        self._text: str | None = None
        self._buffer = ""
        self._flushed = self._clock.now()
        self._steps: dict[str, str] = {}

    async def flush(self) -> None:
        if self._text is not None and self._buffer:
            await self._db.write(store.append_text, self._text, self._buffer)
            self._buffer = ""
        self._flushed = self._clock.now()

    async def end_text(self, outcome: Outcome) -> None:
        await self.flush()
        if self._text is not None:
            await self._db.write(store.end_text, self._text, outcome)
            self._text = None

    async def take(self, event: EngineEvent) -> None:
        if isinstance(event, Text):
            # Why: what was buffered before a pause goes out first, so pieces follow the timing.
            if self._clock.now() - self._flushed >= coalesce:
                await self.flush()
            self._buffer += event.text
            return
        await self.flush()
        match event:
            case TextStarted(kind=kind):
                await self.end_text(Outcome.COMPLETED)
                self._text = self._ids.new("m")
                await self._db.write(store.start_text, self._text, self._turn, self._thread, kind)
            case TextEnded():
                await self.end_text(Outcome.COMPLETED)
            case StepStarted():
                self._steps[event.key] = self._ids.new("s")
                write = store.start_step
                await self._db.write(write, self._steps[event.key], self._turn, self._thread, event)
            case StepUpdated(key=key) if key in self._steps:
                await self._db.write(store.update_step, self._steps[key], event)
            case StepEnded(key=key, failed=failed) if key in self._steps:
                await self._db.write(store.end_step, self._steps[key], failed=failed)
            case Progress(label=label):
                await self._db.write(store.set_status, self._turn, label)
            case _:
                pass


type Contexts = Callable[[Caller], Awaitable[TurnContext]]
type TurnEnded = Callable[[Turn, Failed | None], Awaitable[None]]


class Conversation:
    def __init__(self, db: Store, engine: Engine, clock: Clock, ids: Ids) -> None:
        self.store = db
        self.engine = engine
        self.clock = clock
        self.ids = ids
        self.contexts: Contexts | None = None
        self.ended: list[TurnEnded] = []
        self.asked: list[Callable[[Ask], Awaitable[None]]] = []
        self.posted: list[Callable[[Message, bool], Awaitable[None]]] = []
        self._lanes: dict[str, _Lane] = {}

    async def context(self, thread: str) -> TurnContext:
        if self.contexts is None:
            message = "the conversation has no way to build Kumo's context"
            raise RuntimeError(message)
        return await self.contexts(Caller(thread=thread))

    async def say(self, thread: str, text: str, attachments: Sequence[str]) -> Message:
        lane = self._lanes.get(thread)
        if lane is None or lane.turn is None:
            raise ConflictError("Kumo isn't working in this thread.")
        return await self.store.write(
            store.say, self.ids.new("m"), lane.turn, thread, text, attachments
        )

    def working(self, thread: str) -> str | None:
        lane = self._lanes.get(thread)
        return None if lane is None else lane.turn

    async def post(
        self,
        text: str,
        by: StartedBy,
        *,
        urgent: bool = False,
        thread: str = main,
        new_thread: str | None = None,
    ) -> Message | None:
        ids = (self.ids.new("t"), self.ids.new("m"))
        side = None if new_thread is None else (self.ids.new("th"), new_thread)
        posted = await self.store.write(store.post, ids, thread, text, by, side)
        if posted is not None:
            for listener in self.posted:
                await listener(posted, urgent)
        return posted

    async def open(self) -> None:
        await self.store.write(store.ensure_main)
        await self.store.write(store.interrupt_unfinished)

    async def close(self) -> None:
        for lane in self._lanes.values():
            if lane.task is not None and not lane.task.done():
                lane.ending = Outcome.INTERRUPTED
                lane.task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await lane.task

    async def _destination(self, new: NewMessage, share: Shared | None) -> store.Destination:
        placed = await self.store.read(store.place, new)
        if placed.thread is not None:
            return store.Destination(thread=placed.thread, quotes=placed.quotes, share=share)
        thread = self.ids.new("th")
        return store.Destination(thread=thread, starts=True, anchor=placed.anchor, share=share)

    async def send(self, new: NewMessage, share: Shared | None = None) -> Message:
        to = await self._destination(new, share)
        lane = self._lanes.setdefault(to.thread, _Lane())
        if lane.ask is not None and lane.turn is not None:
            return await self._answer(lane, lane.turn, lane.ask, new, to)
        # Why: a message that starts a turn is stored with it in one transaction, heard once; the
        # lane is taken before awaiting, so a second message can't start a second turn.
        start = self.ids.new("t") if lane.turn is None else None
        if start is not None:
            lane.turn = start
        try:
            received = await self.store.write(store.receive, new, start, to)
        except ItoError:
            if start is not None:
                lane.turn = None
            raise
        if received is None or not received[1]:
            if start is not None:
                lane.turn = None
            if received is None:
                raise NotFoundError("There's no such thread.")
            return received[0]
        message = received[0]
        given = (await self.store.read(store.read_inputs, [message.id]))[0]
        if start is not None:
            self._run_in(lane, message.thread, start, [given])
            return message
        running = lane.turn
        # Why: a message while Kumo works joins that turn; one the engine can't take now starts the
        # next turn when this one ends, or at once if it ended while the message was stored.
        if running is not None and await self.engine.steer(running, given):
            await self.store.write(store.join_turn, running, message.id)
            return message.model_copy(update={"turn": running})
        if lane.turn is None:
            turn = await self._start(message.thread, lane, [given])
            return message.model_copy(update={"turn": turn.id})
        lane.waiting.append(given)
        return message

    async def _answer(
        self,
        lane: _Lane,
        turn: str,
        ask: tuple[str, asyncio.Future[str | None]],
        new: NewMessage,
        to: store.Destination,
    ) -> Message:
        # Why: while Kumo asks, whatever you say next in the thread is the answer.
        received = await self.store.write(store.receive, new, None, to)
        if received is None:
            raise NotFoundError("There's no such thread.")
        message, fresh = received
        if fresh:
            await self.store.write(store.join_turn, turn, message.id)
            await self.store.write(store.settle_ask, ask[0], message.text)
            lane.ask = None
            if not ask[1].done():
                ask[1].set_result(message.text)
        return message.model_copy(update={"turn": turn})

    async def ask(
        self,
        thread: str,
        question: str,
        options: Sequence[str | AskOption],
        *,
        preview: str | None = None,
        attachments: Sequence[str] = (),
        allows_text: bool = True,
    ) -> str | None:
        asking = store.Asking(
            question=question,
            options=tuple(AskOption(label=o) if isinstance(o, str) else o for o in options),
            preview=preview,
            attachments=tuple(attachments),
            allows_text=allows_text or not options,
        )
        lane = self._lanes.get(thread)
        if lane is None or lane.turn is None:
            raise ConflictError("Kumo isn't working in this thread.")
        ask_id = self.ids.new("a")
        # Why: the turn waits before the question is out, so an answer that comes back at once,
        # before the notification is even sent, is the answer and not a word in the middle.
        waiting: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()
        lane.ask = (ask_id, waiting)
        try:
            opened = await self.store.write(store.open_ask, ask_id, lane.turn, asking)
            for listener in self.asked:
                await listener(opened)
            await self.store.write(store.set_status, lane.turn, "Waiting for you")
            return await waiting
        finally:
            lane.ask = None

    async def branch(self, thread: str, title: str) -> Thread:
        lane = self._lanes.get(thread)
        if thread != main or lane is None or lane.turn is None:
            raise ConflictError("A side thread starts from Kumo working in the main chat.")
        turn = await self.store.read(store.read_turn, lane.turn)
        if turn is None:
            raise NotFoundError("There's no such turn.")
        side = await self.store.write(store.branch, self.ids.new("th"), title, turn.inputs)
        inputs = await self.store.read(store.read_inputs, turn.inputs)
        # Why: the main chat's turn ends quietly, as finished; the side thread answers instead.
        lane.ending = Outcome.COMPLETED
        await self.engine.interrupt(turn.id)
        await self._start(side.id, self._lanes.setdefault(side.id, _Lane()), inputs)
        return side

    async def stop(self, turn: str) -> Turn:
        lane = next((lane for lane in self._lanes.values() if lane.turn == turn), None)
        if lane is not None and lane.ask is not None:
            ask_id, waiting = lane.ask
            await self.store.write(store.settle_ask, ask_id, None)
            if not waiting.done():
                waiting.set_result(None)
        if lane is None or lane.task is None:
            found = await self.store.read(store.read_turn, turn)
            if found is None:
                raise NotFoundError("There's no such turn.")
            return found
        await self.store.write(store.stopping, turn)
        await self.engine.interrupt(turn)
        task = lane.task
        try:
            async with asyncio.timeout(stop_grace):
                await asyncio.shield(task)
        except TimeoutError:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        ended = await self.store.read(store.read_turn, turn)
        if ended is None:
            raise NotFoundError("There's no such turn.")
        return ended

    async def retry(self, turn: str) -> Turn:
        failed = await self.store.read(store.read_turn, turn)
        if failed is None:
            raise NotFoundError("There's no such turn.")
        if failed.outcome is not Outcome.FAILED:
            raise ConflictError("Only a turn that failed can be tried again.")
        lane = self._lanes.setdefault(failed.thread, _Lane())
        if lane.turn is not None:
            raise ConflictError("Kumo is already working in this thread.")
        texts = await self.store.read(store.read_inputs, failed.inputs)
        return await self._start(failed.thread, lane, texts)

    async def _start(self, thread: str, lane: _Lane, inputs: Sequence[Input]) -> Turn:
        turn = await self.store.write(
            store.start_turn, self.ids.new("t"), thread, [i.message for i in inputs], StartedBy.YOU
        )
        self._run_in(lane, thread, turn.id, inputs)
        return turn

    def _run_in(self, lane: _Lane, thread: str, turn: str, inputs: Sequence[Input]) -> None:
        lane.turn = turn
        lane.ending = Outcome.STOPPED
        lane.task = asyncio.create_task(self._run(thread, lane, turn, inputs))

    async def _run(self, thread: str, lane: _Lane, turn: str, inputs: Sequence[Input]) -> None:
        writer = _Writer(self, thread, turn)
        outcome, error, failure = Outcome.COMPLETED, None, None
        events = aiter(self.engine.start(turn, thread, inputs, await self.context(thread)))
        pending: asyncio.Task[EngineEvent] | None = None
        try:
            while True:
                pending = pending or asyncio.ensure_future(anext(events))
                # Why: buffered text goes out when the engine goes quiet, not only on its next
                # event; waiting on the task (not cancelling it) leaves the engine's wait untouched.
                done, _ = await asyncio.wait({pending}, timeout=coalesce.total_seconds())
                if not done:
                    await writer.flush()
                    continue
                try:
                    event = pending.result()
                except StopAsyncIteration:
                    break
                pending = None
                if isinstance(event, Stopped):
                    outcome = lane.ending
                    break
                if isinstance(event, Failed):
                    outcome, error, failure = Outcome.FAILED, event.error, event
                    break
                await writer.take(event)
        except asyncio.CancelledError:
            # Why: cancelled only by Stop's deadline or by shutting down; either way the turn
            # still ends properly below, so the cancellation is handled here.
            outcome = lane.ending
        except Exception as problem:
            outcome, error = Outcome.FAILED, str(problem) or type(problem).__name__
        finally:
            if pending is not None and not pending.done():
                pending.cancel()
        await writer.end_text(outcome)
        ended = await self.store.write(store.end_turn, turn, outcome, error)
        lane.turn, lane.task = None, None
        for listener in self.ended:
            try:
                await listener(ended, failure)
            except Exception:
                log.exception("A listener to a turn's end failed")
        if lane.waiting and outcome is not Outcome.INTERRUPTED:
            waiting, lane.waiting = lane.waiting, []
            await self._start(thread, lane, waiting)
