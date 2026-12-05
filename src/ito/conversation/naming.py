import asyncio
import contextlib
import logging

from pydantic import JsonValue

from ito.conversation import store
from ito.conversation.models import Outcome, Role, Turn, main
from ito.core import prompts
from ito.core.problems import ItoError
from ito.engine.engine import Engine
from ito.engine.events import Failed
from ito.store.database import Store

log = logging.getLogger(__name__)

# Why: naming waits on the quick model, which answers in seconds; past this it's left unnamed and
# tried again after the next answer there.
name_deadline = 60.0
_schema: dict[str, JsonValue] = {
    "type": "object",
    "properties": {"title": {"type": "string"}},
    "required": ["title"],
    "additionalProperties": False,
}


def _title(answer: JsonValue) -> str | None:
    given = answer.get("title") if isinstance(answer, dict) else None
    if not isinstance(given, str):
        return None
    title = " ".join(given.split()).strip("\"'.\u201c\u201d\u2018\u2019")
    return title if 0 < len(title.split()) <= store.title_words else None


# Why: a thread you start carries your first words until Kumo names it, just after its first
# answer there, on the quick model, as main named them.
class Naming:
    def __init__(self, db: Store, engine: Engine) -> None:
        self._store = db
        self._engine = engine
        self._naming: set[asyncio.Task[None]] = set()

    async def turn_ended(self, turn: Turn, failure: Failed | None) -> None:
        del failure
        if turn.outcome is not Outcome.COMPLETED or turn.thread == main:
            return
        if await self._store.read(store.unnamed, turn.thread) is None:
            return
        task = asyncio.create_task(self._name(turn.thread))
        self._naming.add(task)
        task.add_done_callback(self._naming.discard)

    async def _name(self, thread: str) -> None:
        found = await self._store.read(store.unnamed, thread)
        page = await self._store.read(store.read_messages, thread, None, 6)
        if found is None or page is None:
            return
        _, anchor = found
        lines = [
            f"{'They said' if m.role is Role.YOU else 'Kumo answered'}: "
            + " ".join(m.text.split())[:600]
            for m in page.messages
            if m.role is Role.YOU or m.kind == "reply"
        ]
        replying = None if anchor is None else " ".join(anchor.text.split())[:600]
        prompt = prompts.render("thread-name.md.jinja", lines=lines, replying=replying)
        try:
            async with asyncio.timeout(name_deadline):
                answer = await self._engine.complete(prompt, _schema)
        except ItoError as failed:
            log.info("Kumo couldn't name a thread (%s): %s", thread, failed.title)
            return
        except TimeoutError:
            log.info("Kumo couldn't name a thread (%s) in time", thread)
            return
        title = _title(answer)
        if title is None:
            log.info("Kumo's name for a thread didn't fit (%s)", thread)
            return
        await self._store.write(store.name_thread, thread, title)

    async def close(self) -> None:
        for task in list(self._naming):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
