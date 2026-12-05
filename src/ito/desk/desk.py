import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Protocol

from pydantic import JsonValue

from ito.background.runs import Done
from ito.core import prompts, times
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.problems import ConflictError, InvalidError, NotFoundError
from ito.desk import store
from ito.desk.models import (
    Card,
    CardAnswer,
    CardKind,
    CardState,
    DeskLine,
    DoneEntry,
    NewCard,
    NewDone,
)
from ito.store.database import Store
from ito.understanding.models import EvidenceKind

log = logging.getLogger(__name__)

type Undoer = Callable[[dict[str, JsonValue]], Awaitable[None]]
type CardHandler = Callable[[Card, CardAnswer], Awaitable[NewCard | None]]
type Work = Callable[[str], Awaitable[Done]]


class Corrections(Protocol):
    async def note(self, id_: str, kind: EvidenceKind, text: str, done: str | None) -> object: ...


# Why: a timer can't wait for weeks, so the Desk looks again at least this often.
longest_wait = timedelta(hours=6)
longest_line = 140
longest_mood = 24
moods = ("bright", "calm", "cosy", "focused", "drowsy", "proud", "concerned")


def answer_text(card: Card, answer: CardAnswer) -> str:
    if answer.option is not None:
        return answer.option
    if answer.slots is not None:
        chosen = [card.slots[i] for i in answer.slots if i < len(card.slots)]
        return "; ".join(
            f"{slot.start:%Y-%m-%dT%H:%MZ} to {slot.end:%Y-%m-%dT%H:%MZ}"
            + (f" ({slot.note})" if slot.note else "")
            for slot in chosen
        )
    return answer.text or ""


def quote(text: str, limit: int = 60) -> str:
    sentence = text.split(". ", maxsplit=1)[0].rstrip(".;")
    if len(sentence) <= limit:
        return sentence
    return sentence[: limit - 1].rsplit(" ", 1)[0] + "…"


def last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:200] if lines else ""


class Desk:
    def __init__(
        self, db: Store, clock: Clock, ids: Ids, zone: Callable[[], Awaitable[str]]
    ) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self._zone = zone
        self.work: Work | None = None
        self.tracks: Corrections | None = None
        self.undoers: dict[str, Undoer] = {}
        self.handlers: dict[CardKind, CardHandler] = {}
        self.actions: dict[str, CardHandler] = {}
        self._changed = asyncio.Event()
        self._acting: set[asyncio.Task[None]] = set()

    async def add_done(self, new: NewDone) -> DoneEntry:
        return await self._store.write(store.add_done, self._ids.new("d"), new)

    async def undo(self, id_: str) -> DoneEntry:
        found = await self._store.read(store.find_done, id_)
        if found is None:
            raise NotFoundError("There's no such entry in Done.")
        entry, payload = found
        if payload is None:
            raise ConflictError("This can't be undone.")
        kind = str(payload.get("kind", ""))
        undoer = self.undoers.get(kind)
        if undoer is None:
            raise ConflictError("This can't be undone any more.")
        await undoer(payload)
        undone = await self._store.write(store.mark_undone, entry.id)
        await self.add_done(NewDone(text=f"Undid “{quote(entry.text)}”", quiet=True))
        return undone

    async def wrong(self, id_: str, words: str | None) -> DoneEntry:
        marked = await self._store.write(store.mark_wrong, id_, words)
        if marked is None:
            raise NotFoundError("There's no such entry in Done.")
        undone = "Put it right with your tools if anything can be; otherwise leave it."
        if marked.undo:
            try:
                marked = await self.undo(id_)
                undone = "It's been undone."
            except (ConflictError, NotFoundError) as failed:
                undone = (
                    f"Undoing it failed ({failed.title}): put it right with your tools if you can."
                )
        if marked.track is not None and self.tracks is not None:
            said = words or f"“{quote(marked.text)}” was wrong"
            await self.tracks.note(marked.track, EvidenceKind.CORRECTED, said, marked.id)
        prompt = prompts.render("wrong.md.jinja", entry=marked, undone=undone, words=words)
        self._act(self._learn(marked, words, prompt))
        return marked

    async def _learn(self, entry: DoneEntry, words: str | None, prompt: str) -> None:
        said = f"You said “{quote(entry.text)}” was wrong" + (f": {words}" if words else "")
        if self.work is None:
            return
        try:
            done = await self.work(prompt)
        except Exception as failed:
            log.info("A correction couldn't be taken in: %s", failed)
            await self.add_done(
                NewDone(text=f"Couldn't take in what you said about “{quote(entry.text)}”")
            )
            return
        await self.add_done(NewDone(text=said, reason=last_line(done.text) or None))

    def _act(self, job: Awaitable[None]) -> None:
        async def run() -> None:
            try:
                await job
            except Exception:
                log.exception("A card or correction couldn't be finished")

        task = asyncio.create_task(run())
        self._acting.add(task)
        task.add_done_callback(self._acting.discard)

    async def add_card(self, new: NewCard) -> Card:
        card = await self._store.write(store.add_card, self._ids.new("k"), new)
        self._changed.set()
        return card

    async def change_card(self, id_: str, new: NewCard) -> Card:
        card = await self._store.read(store.find_card, id_)
        if card is None:
            raise NotFoundError(f"No card {id_} is waiting on them.")
        if card.state is CardState.WORKING:
            raise ConflictError(f"{card.title} is being acted on, with their answer.")
        changed = await self._store.write(store.change_card, id_, new)
        self._changed.set()
        return changed

    async def answer(self, id_: str, answer: CardAnswer, *, by_kumo: bool = False) -> Card | None:
        card = await self._store.read(store.find_card, id_)
        if card is None:
            raise NotFoundError(f"No card {id_} is waiting on them.")
        if card.state is CardState.WORKING:
            if card.answer == answer:
                return card
            raise ConflictError("Kumo is already acting on your answer.")
        _check(card, answer)
        action = (card.detail or {}).get("action")
        handler = self.actions.get(action) if isinstance(action, str) else None
        handler = handler or self.handlers.get(card.kind)
        if handler is not None:
            working = await self._store.write(store.set_card_state, id_, CardState.WORKING, answer)
            self._act(self._handle(working, answer, handler))
            return working
        said = answer_text(card, answer)
        if by_kumo:
            await self._settle(card, NewDone(text=f"Answered “{card.title}” for you: {said}"))
            return None
        working = await self._store.write(store.set_card_state, id_, CardState.WORKING, answer)
        self._act(self._follow_up(working, said))
        return working

    async def _handle(self, card: Card, answer: CardAnswer, handler: CardHandler) -> None:
        try:
            replacement = await handler(card, answer)
        except Exception:
            await self._store.write(store.set_card_state, card.id, CardState.WAITING, None)
            raise
        if replacement is None:
            await self._store.write(store.remove_card, card.id)
        else:
            await self._store.write(store.change_card, card.id, replacement)
            await self._store.write(store.set_card_state, card.id, CardState.WAITING, None)
        self._changed.set()

    async def _follow_up(self, card: Card, said: str) -> None:
        asked = card.text or card.purpose or None
        prompt = prompts.render("card-answered.md.jinja", card=card, asked=asked, said=said)
        if self.work is None:
            return
        try:
            done = await self.work(prompt)
        except Exception:
            await self._store.write(store.set_card_state, card.id, CardState.WAITING, None)
            raise
        await self._settle(
            card,
            NewDone(
                text=f"You answered “{card.title}”: {said}", reason=last_line(done.text) or None
            ),
        )

    async def _settle(self, card: Card, done: NewDone) -> None:
        await self._store.write(store.remove_card, card.id)
        await self.add_done(done.model_copy(update={"motion": card.motion}))
        self._changed.set()

    async def clear(self, id_: str, reason: str | None) -> Card:
        card = await self._store.read(store.find_card, id_)
        if card is None:
            raise NotFoundError(f"No card {id_} is waiting on them.")
        if card.state is CardState.WORKING:
            raise ConflictError(f"{card.title} is being acted on, with their answer.")
        await self._settle(
            card, NewDone(text=f"Took “{card.title}” off Waiting on you", reason=reason)
        )
        return card

    async def set_line(self, text: str, mood: str) -> DeskLine | None:
        shown = " ".join(text.split())
        if len(shown) > longest_line:
            message = f"Keep it to {longest_line} characters."
            raise InvalidError(message)
        if not shown:
            return await self._store.write(store.set_line, None, "")
        feeling = mood.strip().lower()
        if not feeling.isalpha() or len(feeling) > longest_mood:
            message = f"Give your mood in one word, such as {', '.join(moods)}."
            raise InvalidError(message)
        return await self._store.write(store.set_line, shown, feeling)

    async def retire_forever(self) -> None:
        while True:
            now = self._clock.now()
            for card in await self._store.read(store.passed, now):
                await self._settle(
                    card,
                    NewDone(text=f"“{card.title}” left the Desk: its moment passed", quiet=True),
                )
            soonest = await self._store.read(store.next_until)
            wait_until = min(soonest or now + longest_wait, now + longest_wait)
            self._changed.clear()
            sleeping = asyncio.ensure_future(self._clock.sleep_until(wait_until))
            changed = asyncio.ensure_future(self._changed.wait())
            await asyncio.wait({sleeping, changed}, return_when=asyncio.FIRST_COMPLETED)
            for pending in (sleeping, changed):
                pending.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pending

    async def close(self) -> None:
        for task in list(self._acting):
            task.cancel()

    async def in_mind(self, now: datetime) -> str:
        zone = await self._zone()
        cards = await self._store.read(store.waiting)
        line = await self._store.read(store.line)
        return prompts.render(
            "desk.md.jinja",
            cards=[_describe(card, now, zone) for card in cards],
            line=line,
            set=None if line is None else times.spoken(line.at, zone),
        )


def _check(card: Card, answer: CardAnswer) -> None:
    given = [answer.option is not None, answer.slots is not None, answer.text is not None]
    if sum(given) != 1:
        message = "Give the answer as one of option, slots or text."
        raise InvalidError(message)
    if answer.option is not None and all(o.label != answer.option for o in card.options):
        message = f"{card.title} has no option {answer.option}."
        raise InvalidError(message)
    if answer.slots is not None:
        if not card.slots:
            message = f"{card.title} has no times to pick."
            raise InvalidError(message)
        if any(i >= len(card.slots) or i < 0 for i in answer.slots):
            message = f"{card.title} has {len(card.slots)} times."
            raise InvalidError(message)
    if answer.text is not None and not card.allows_text and card.kind is not CardKind.DRAFT:
        message = f"{card.title} takes one of its options."
        raise InvalidError(message)


def _describe(card: Card, now: datetime, zone: str) -> str:
    asks = card.text or ""
    if card.kind is CardKind.TIMES:
        if card.slots and all(slot.end <= now for slot in card.slots):
            asks = (
                f"{card.purpose}. Every time on it has passed: offer new ones with change_card, "
                "or clear it."
            )
        else:
            when = "; ".join(times.when(slot.start, zone) for slot in card.slots)
            asks = f"{card.purpose}, {when}."
    options = f" Options: {', '.join(o.label for o in card.options)}." if card.options else ""
    acting = (
        f" They answered “{answer_text(card, card.answer)}”; it's being acted on."
        if card.state is CardState.WORKING and card.answer is not None
        else ""
    )
    until = "" if card.until is None else f" Leaves by itself {times.when(card.until, zone)}."
    changed = "" if card.changed_at is None else f", changed {times.when(card.changed_at, zone)}"
    return (
        f"- {card.id} {card.kind} “{card.title}”, since {times.when(card.at, zone)}{changed}: "
        f"{asks}{options}{acting}{until}"
    )
