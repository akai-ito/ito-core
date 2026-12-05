import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from typing import ClassVar, Protocol, cast

from pydantic import JsonValue

from ito.background import store
from ito.background.models import Pause
from ito.conversation.models import StartedBy
from ito.core import prompts, times
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.models import Model
from ito.core.problems import ItoError, ProblemCode
from ito.engine.engine import Engine
from ito.engine.events import EngineEvent, Failed, StepStarted, Text, TextStarted, TurnContext
from ito.health.issues import Issues, Trouble
from ito.store.database import Store
from ito.tools.callers import Caller

log = logging.getLogger(__name__)

# Why: generous, long enough for a long document written in one tool call, which shows nothing
# while it's written.
silence = timedelta(minutes=15)
# Why: when the provider doesn't say when its limit resets: an hour, then one look.
unknown_reset = timedelta(hours=1)
# Why: a catch-up the model didn't answer waits as a wake-up would.
retry_after = timedelta(minutes=15)

work_issue = "kumo:work"
paused_issue = "kumo:paused"


class PausedError(ItoError):
    status = 503
    code = ProblemCode.UNAVAILABLE

    def __init__(self) -> None:
        super().__init__("Kumo is paused until its usage limit resets.")


class WorkFailedError(ItoError):
    status = 502
    code = ProblemCode.UPSTREAM


class Done(Model):
    text: str
    run: str
    posted: bool


class Held[T](Protocol):
    def overdue(self) -> Sequence[T]: ...

    async def describe(self, held: T) -> str: ...

    async def caught_up(self, looked: Sequence[T], run: str) -> None: ...

    def resume(self) -> None: ...


class _LimitedError(Exception):
    def __init__(self, resets_at: datetime | None) -> None:
        super().__init__("usage limit")
        self.resets_at = resets_at


class _QuietError(Exception): ...


type Contexts = Callable[[Caller], Awaitable[TurnContext]]
type Post = Callable[[str, StartedBy], Awaitable[None]]
type Stepped = Callable[[str, str, dict[str, JsonValue]], Awaitable[None]]


class Background:
    retry_note: ClassVar[str] = (
        "(An earlier try at this went quiet for a long while and was stopped. It may have done "
        "part of it already: look before you act again.)"
    )

    def __init__(
        self,
        db: Store,
        engine: Engine,
        clock: Clock,
        ids: Ids,
        issues: Issues,
        contexts: Contexts,
        post: Post,
        zone: Callable[[], Awaitable[str]],
    ) -> None:
        self._store = db
        self._engine = engine
        self._clock = clock
        self._ids = ids
        self._issues = issues
        self._contexts = contexts
        self._post = post
        self._zone = zone
        self.held: Held[object] | None = None
        self._pause: Pause | None = None
        self._missed: list[str] = []
        self._catching_up = False
        self._waking: asyncio.Task[None] | None = None
        self._posted: set[str] = set()
        self._running: dict[str, Caller] = {}
        self.stepped: list[Stepped] = []

    async def open(self) -> None:
        saved = await self._store.read(store.read_pause)
        if saved is not None:
            self._pause, self._missed = saved
            self._arm(self._pause.until)

    async def close(self) -> None:
        if self._waking is not None:
            self._waking.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._waking

    def holding(self) -> bool:
        return self._pause is not None or self._catching_up

    def caller(self, run: str) -> Caller | None:
        return self._running.get(run)

    def posted(self, run: str) -> None:
        self._posted.add(run)

    async def work(
        self,
        prompt: str,
        by: StartedBy = StartedBy.WORK,
        *,
        missed: str | None = None,
        budget: timedelta | None = None,
        named: Callable[[str], None] | None = None,
    ) -> Done:
        if self._pause is not None:
            if missed is not None and missed not in self._missed:
                self._missed.append(missed)
                await self._save_pause()
            raise PausedError
        run = self._ids.new("r")
        if named is not None:
            named(run)
        try:
            text = await self._attempt(prompt, run, by, budget)
        except _LimitedError as limited:
            await self.limit_reached(limited.resets_at, missed)
            raise PausedError from None
        except ItoError as failed:
            await self._issues.report(
                work_issue,
                Trouble(
                    area="kumo",
                    title="Kumo can't work in the background",
                    detail="Its model didn't answer, so what it was doing waits until it does: "
                    + failed.title,
                    fix="Kumo catches up on its own. If it goes on, check the model in "
                    "Settings, or sign in again with ito login on the server.",
                ),
            )
            raise
        finally:
            posted = run in self._posted
            self._posted.discard(run)
        await self._issues.report(work_issue, None)
        return Done(text=text, run=run, posted=posted)

    async def _attempt(self, prompt: str, run: str, by: StartedBy, budget: timedelta | None) -> str:
        try:
            return await self._once(prompt, run, by, budget)
        except _QuietError:
            log.info("Background work went quiet, so it was stopped and is tried once more")
        try:
            return await self._once(f"{self.retry_note}\n\n{prompt}", run, by, budget)
        except _QuietError:
            minutes = int(silence.total_seconds() // 60)
            message = f"The model showed no sign of life for {minutes} minutes."
            raise WorkFailedError(message) from None

    async def _once(self, prompt: str, run: str, by: StartedBy, budget: timedelta | None) -> str:
        caller = Caller(run=run, by=by)
        self._running[run] = caller
        context = await self._contexts(caller)
        events = aiter(self._engine.work(run, prompt, context))
        loop = asyncio.get_running_loop()
        try:
            async with asyncio.timeout(None if budget is None else budget.total_seconds()):
                return await self._answer(run, events, loop)
        except TimeoutError:
            await self._engine.interrupt(run)
            message = "The work ran past its time, so it was stopped."
            raise WorkFailedError(message) from None
        finally:
            self._running.pop(run, None)
            await _close(events)

    async def _answer(
        self, run: str, events: AsyncIterator[EngineEvent], loop: asyncio.AbstractEventLoop
    ) -> str:
        last = ""
        try:
            async with asyncio.timeout(silence.total_seconds()) as quiet:
                async for event in events:
                    quiet.reschedule(loop.time() + silence.total_seconds())
                    match event:
                        case TextStarted():
                            last = ""
                        case Text(text=text):
                            last += text
                        case Failed(limited=True, resets_at=resets_at):
                            raise _LimitedError(resets_at)
                        case Failed(error=error):
                            raise WorkFailedError(error)
                        case StepStarted(facts=facts) if isinstance(facts.get("tool"), str):
                            await self._step(run, facts)
                        case _:
                            pass
        except TimeoutError:
            raise _QuietError from None
        return last.strip()

    async def _step(self, run: str, facts: dict[str, JsonValue]) -> None:
        given = facts.get("arguments")
        arguments = cast("dict[str, JsonValue]", given) if isinstance(given, dict) else {}
        for listener in self.stepped:
            try:
                await listener(run, str(facts["tool"]), arguments)
            except Exception:
                log.exception("A listener to background work's steps failed")

    async def limit_reached(self, resets_at: datetime | None, missed: str | None = None) -> None:
        now = self._clock.now()
        known = resets_at is not None and resets_at > now
        until = resets_at if resets_at is not None and known else now + unknown_reset
        if missed is not None and missed not in self._missed:
            self._missed.append(missed)
        if self._pause is not None and self._pause.until >= until:
            await self._save_pause()
            return
        since = now if self._pause is None else self._pause.since
        self._pause = Pause(since=since, until=until, known=known)
        log.info("Kumo's model reached its usage limit; background work pauses until it resets")
        await self._save_pause()
        zone = await self._zone()
        await self._issues.report(
            paused_issue,
            Trouble(
                area="kumo",
                title="Kumo is paused",
                detail="Its plan's usage limit was reached, so nothing runs in the background "
                "until "
                + (times.when(until, zone) if known else "it resets; Kumo looks again in an hour")
                + ".",
                fix="Nothing to do: Kumo catches up once, after.",
            ),
            at_once=True,
        )
        self._arm(until)

    async def answered(self) -> None:
        if self._pause is not None and not self._catching_up:
            await self._catch_up()

    async def _save_pause(self) -> None:
        if self._pause is not None:
            p = self._pause
            await self._store.write(
                store.save_pause, p.since, p.until, list(self._missed), known=p.known
            )

    def _arm(self, at: datetime) -> None:
        if self._waking is not None:
            self._waking.cancel()

        async def wake() -> None:
            await self._clock.sleep_until(at)
            self._waking = None
            await self._catch_up()

        self._waking = asyncio.create_task(wake())

    async def _catch_up(self) -> None:
        if self._pause is None or self._catching_up:
            return
        since = self._pause.since
        self._catching_up = True
        self._pause = None
        try:
            await self._catch_up_from(since)
        finally:
            self._catching_up = False

    async def _catch_up_from(self, since: datetime) -> None:
        held = self.held
        overdue = list(held.overdue()) if held is not None else []
        missed, self._missed = self._missed, []
        await self._store.write(store.end_pause)
        await self._issues.report(paused_issue, None)
        if not overdue and not missed:
            if held is not None:
                held.resume()
            return
        zone = await self._zone()
        prompt = prompts.render(
            "catch-up.md.jinja",
            since=times.short_when(since, self._clock.now(), zone),
            wake_ups=[await held.describe(item) for item in overdue] if held is not None else [],
            missed=missed,
        )
        try:
            done = await self.work(prompt)
        except PausedError:
            self._missed = missed
            return
        except ItoError:
            self._pause = Pause(since=since, until=self._clock.now() + retry_after, known=False)
            self._missed = missed
            await self._save_pause()
            self._arm(self._pause.until)
            return
        if held is not None:
            await held.caught_up(overdue, done.run)
        if done.text:
            await self._post(done.text, StartedBy.WORK)
        if held is not None:
            held.resume()


async def _close(events: AsyncIterator[EngineEvent]) -> None:
    if isinstance(events, AsyncGenerator):
        with contextlib.suppress(Exception):
            await events.aclose()
