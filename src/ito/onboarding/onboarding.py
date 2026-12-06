import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import cast

from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from ito.background.runs import Background
from ito.calendar.models import CalendarItem
from ito.core import prompts
from ito.core.ids import Ids
from ito.core.models import Model
from ito.core.problems import ConflictError, InvalidError, ItoError, NotFoundError
from ito.mail.mail import Mails
from ito.onboarding.models import (
    Belief,
    BeliefAnswer,
    Onboarding,
    OnboardingChange,
    OnboardingState,
    Progress,
    Proposal,
)
from ito.onboarding.tables import onboarding
from ito.store.database import Store, Tx

log = logging.getLogger(__name__)

_page = re.compile(r"^memory:[\w/-]+$")


class Saved(Model):
    shown: Onboarding
    asked: bool
    read: tuple[str, ...]
    replay: bool


def read(connection: Connection) -> Saved:
    row = connection.execute(select(onboarding)).first()
    if row is None:
        return Saved(
            shown=Onboarding(state=OnboardingState.READING), asked=False, read=(), replay=False
        )
    return Saved(
        shown=Onboarding.model_validate_json(row.shown, strict=False),
        asked=row.asked,
        read=tuple(cast("list[str]", json.loads(row.read_accounts))),
        replay=row.replay,
    )


def save(tx: Tx, saved: Saved, *, announce: bool = True) -> None:
    values = {
        "shown": saved.shown.model_dump_json(),
        "asked": saved.asked,
        "read_accounts": json.dumps(list(saved.read)),
        "replay": saved.replay,
    }
    statement = insert(onboarding).values(id=1, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[onboarding.c.id], set_=values))
    if announce:
        tx.change(OnboardingChange(**tx.stamp(), value=saved.shown))


def finished(tx: Tx, read_accounts: tuple[str, ...] = ()) -> None:
    done = Saved(
        shown=Onboarding(state=OnboardingState.DONE), asked=True, read=read_accounts, replay=False
    )
    save(tx, done, announce=False)


# Why: getting started is Kumo's first talk with you and its first read of your recent mail,
# ending in what it found for you to look over. It begins when an app first follows the
# changes, reads each mail account once as it connects, and runs again on request without
# resetting anything.
class GettingStarted:
    def __init__(
        self,
        db: Store,
        ids: Ids,
        background: Background,
        mails: Mails,
        active_motions: Callable[[], Awaitable[list[str]]],
    ) -> None:
        self._store = db
        self._ids = ids
        self._background = background
        self._mails = mails
        self._active_motions = active_motions
        self._reading = False
        self._beliefs: list[Belief] = []
        self._added: list[CalendarItem] = []
        self._tasks: set[asyncio.Task[None]] = set()

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _later(self, job: Awaitable[None]) -> None:
        async def run() -> None:
            try:
                await job
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Getting started failed")

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def state(self) -> Onboarding:
        return (await self._store.read(read)).shown

    async def _keep(self, saved: Saved) -> Onboarding:
        await self._store.write(save, saved)
        return saved.shown

    async def in_mind(self) -> str:
        saved = await self._store.read(read)
        if saved.shown.state is OnboardingState.DONE:
            return ""
        return prompts.render("getting-started.md.jinja", replay=saved.replay)

    def calendar_added(self, item: CalendarItem) -> None:
        if self._reading:
            self._added.append(item)

    def believe(self, text: str, page: str) -> Belief:
        if not text.strip() or not _page.match(page.strip()):
            message = "Give the belief and its page, such as memory:now."
            raise InvalidError(message)
        if not self._reading:
            message = "Beliefs are only for the catch-up, while it reads."
            raise ConflictError(message)
        belief = Belief(id=self._ids.new("b"), text=text.strip(), page=page.strip())
        self._beliefs.append(belief)
        return belief

    async def begin(self) -> None:
        saved = await self._store.read(read)
        if saved.shown.state is OnboardingState.DONE:
            return
        if not saved.asked:
            await self._store.write(save, saved.model_copy(update={"asked": True}), announce=False)
            self._later(self._ask(replay=False))
        await self.start_reading()

    async def _ask(self, *, replay: bool) -> None:
        try:
            await self._background.work(
                prompts.render("onboarding-question.md.jinja", replay=replay)
            )
        except ItoError as failed:
            log.info("Kumo couldn't ask its first question: %s", failed.title)

    def soon(self) -> None:
        self._later(self.start_reading())

    async def start_reading(self) -> None:
        if self._reading:
            return
        saved = await self._store.read(read)
        if saved.shown.state is OnboardingState.DONE:
            return
        fresh = [a.id for a in await self._mails.accounts() if a.id not in saved.read]
        recap = saved.replay and saved.shown.proposal is None
        if not recap and not fresh:
            return
        # Why: set before the work starts, so two callers at once start one read.
        self._reading = True
        self._later(self._read(fresh))

    async def _progress(self, done: int, total: int) -> None:
        saved = await self._store.read(read)
        if saved.shown.state is OnboardingState.DONE:
            return
        shown = Onboarding(
            state=OnboardingState.READING,
            progress=Progress(mails_read=done, mails_total=total),
            proposal=saved.shown.proposal,
        )
        await self._keep(saved.model_copy(update={"shown": shown}))

    async def _recap(self) -> None:
        try:
            await self._background.work(prompts.render("onboarding-recap.md.jinja"))
        except ItoError as failed:
            log.info("Kumo couldn't name what it believes: %s", failed.title)

    async def _read(self, accounts: list[str]) -> None:
        before = set(await self._active_motions())
        self._beliefs, self._added = [], []
        try:
            if accounts:
                await self._mails.catch_up(accounts, self._progress)
            else:
                await self._recap()
        except ItoError as failed:
            self._reading = False
            log.info("The catch-up couldn't read the mail, so it tries again: %s", failed.title)
            saved = await self._store.read(read)
            if saved.shown.state is not OnboardingState.DONE:
                shown = Onboarding(state=OnboardingState.READING, proposal=saved.shown.proposal)
                await self._keep(saved.model_copy(update={"shown": shown}))
            return
        self._reading = False
        saved = await self._store.read(read)
        if saved.shown.state is OnboardingState.DONE:
            return
        active = await self._active_motions()
        found = active if saved.replay else [m for m in active if m not in before]
        earlier = saved.shown.proposal or Proposal(beliefs=(), added=(), motions=())
        proposal = Proposal(
            beliefs=(*earlier.beliefs, *self._beliefs),
            added=(*earlier.added, *self._added),
            motions=tuple(dict.fromkeys((*earlier.motions, *found))),
        )
        ready = Onboarding(state=OnboardingState.READY, proposal=proposal)
        read_now = tuple(dict.fromkeys((*saved.read, *accounts)))
        await self._keep(saved.model_copy(update={"shown": ready, "read": read_now}))
        await self.start_reading()

    async def _change_belief(self, id_: str, answer: BeliefAnswer) -> Onboarding:
        saved = await self._store.read(read)
        proposal = saved.shown.proposal
        if proposal is None:
            return saved.shown
        beliefs = tuple(
            b.model_copy(update={"answer": answer}) if b.id == id_ else b for b in proposal.beliefs
        )
        shown = saved.shown.model_copy(
            update={"proposal": proposal.model_copy(update={"beliefs": beliefs})}
        )
        return await self._keep(saved.model_copy(update={"shown": shown}))

    async def answer(self, id_: str, correction: str | None) -> Onboarding:
        saved = await self._store.read(read)
        proposal = saved.shown.proposal
        belief = next((b for b in proposal.beliefs if b.id == id_), None) if proposal else None
        if belief is None:
            message = f"There's no belief {id_}."
            raise NotFoundError(message)
        if correction is None:
            return await self._change_belief(id_, BeliefAnswer.TRUE)
        self._later(self._correct(belief, correction))
        return saved.shown

    async def _correct(self, belief: Belief, correction: str) -> None:
        prompt = prompts.render(
            "onboarding-correction.md.jinja", belief=belief, correction=correction
        )
        try:
            await self._background.work(prompt)
        except ItoError as failed:
            log.info("A belief couldn't be corrected: %s", failed.title)
            return
        await self._change_belief(belief.id, BeliefAnswer.CORRECTED)

    async def finish(self) -> Onboarding:
        saved = await self._store.read(read)
        done = Onboarding(state=OnboardingState.DONE)
        if saved.shown == done and not saved.replay:
            return done
        return await self._keep(saved.model_copy(update={"shown": done, "replay": False}))

    async def replay(self) -> Onboarding:
        saved = await self._store.read(read)
        if saved.shown.state is not OnboardingState.DONE:
            return saved.shown
        accounts = tuple(a.id for a in await self._mails.accounts())
        again = Onboarding(state=OnboardingState.READING)
        shown = await self._keep(
            saved.model_copy(
                update={
                    "shown": again,
                    "replay": True,
                    "read": tuple(dict.fromkeys((*saved.read, *accounts))),
                }
            )
        )

        async def ask_then_read() -> None:
            await self._ask(replay=True)
            await self.start_reading()

        self._later(ask_then_read())
        return shown
