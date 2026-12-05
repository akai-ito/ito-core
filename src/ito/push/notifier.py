import asyncio
import contextlib
import logging
import re
from datetime import timedelta

from pydantic import JsonValue

from ito.conversation import store as conversation_store
from ito.conversation.models import Ask, Message, Outcome, StartedBy, Turn, main
from ito.core.clock import Clock
from ito.engine.events import Failed
from ito.health.issues import Issues, Trouble
from ito.health.models import Issue
from ito.push import store
from ito.push.apns import Apns, RefusedError
from ito.push.models import Push, PushAsk, PushKind
from ito.settings.models import Level, Notifications
from ito.settings.store import current
from ito.store.database import Store

log = logging.getLogger(__name__)

push_text_length = 200
expiry = timedelta(hours=24)
delivery_issue = "push:delivery"
key_issue = "push"

_category: dict[PushKind, str] = {
    PushKind.REPLY: "messages",
    PushKind.FAILED: "messages",
    PushKind.POST: "messages",
    PushKind.ASK: "asks",
    PushKind.TAKEOVER: "asks",
    PushKind.MAIL_SENT: "mail_sent",
    PushKind.DREAM: "dream",
    PushKind.ISSUE: "issues",
}


def first_line(markdown: str) -> str:
    for raw in markdown.splitlines():
        line = re.sub(r"^#+\s+|^\s*[-*+]\s+|^\s*>\s?", "", raw)
        line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"[*_`~]", "", line).strip()
        if line:
            if len(line) <= push_text_length:
                return line
            cut = line.rfind(" ", 0, push_text_length - 1)
            return line[: cut if cut > 0 else push_text_length - 1] + "…"
    return ""


def level_for(notifications: Notifications, kind: PushKind) -> Level:
    level = getattr(notifications, _category[kind])
    return level if isinstance(level, Level) else Level.NORMAL


class Notifier:
    def __init__(self, db: Store, clock: Clock, apns: Apns, issues: Issues) -> None:
        self._store = db
        self._clock = clock
        self._apns = apns
        self._issues = issues
        self._queue: asyncio.Queue[tuple[Push, bool]] = asyncio.Queue()
        self._asking: set[str] = set()
        self._worker: asyncio.Task[None] | None = None

    async def open(self) -> None:
        self._worker = asyncio.create_task(self._deliver_forever())
        if self._apns.key is None and await self._store.read(store.tokens):
            await self._issues.report(key_issue, _no_key, at_once=True)

    async def close(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker
        await self._apns.close()

    async def push(self, push: Push, *, urgent: bool = False) -> None:
        self._queue.put_nowait((push, urgent))

    async def turn_ended(self, turn: Turn, failure: Failed | None) -> None:
        del failure
        asked = turn.id in self._asking
        self._asking.discard(turn.id)
        if turn.started_by is not StartedBy.YOU:
            return
        place = await self._place(turn.thread)
        if turn.outcome is Outcome.FAILED and turn.error:
            text = f"Couldn't finish: {turn.error}"
            await self.push(
                Push(
                    kind=PushKind.FAILED,
                    text=text,
                    turn=turn.id,
                    thread=place[0],
                    thread_title=place[1],
                )
            )
            return
        if asked or turn.outcome is not Outcome.COMPLETED:
            return
        reply = await self._store.read(conversation_store.last_reply, turn.id)
        if reply is not None and (text := first_line(reply.text)):
            push = Push(
                kind=PushKind.REPLY,
                text=text,
                turn=turn.id,
                message=reply.id,
                thread=place[0],
                thread_title=place[1],
            )
            await self.push(push)

    async def asked(self, ask: Ask) -> None:
        self._asking.add(ask.turn)
        place = await self._place(ask.thread)
        shown = PushAsk(id=ask.id, options=ask.options)
        await self.push(
            Push(
                kind=PushKind.ASK,
                text=ask.question,
                ask=shown,
                thread=place[0],
                thread_title=place[1],
            )
        )

    async def posted(self, message: Message, urgent: bool) -> None:
        text = first_line(message.text)
        if not text:
            return
        place = await self._place(message.thread)
        push = Push(
            kind=PushKind.POST,
            text=text,
            message=message.id,
            thread=place[0],
            thread_title=place[1],
        )
        await self.push(push, urgent=urgent)

    async def issue_raised(self, issue: Issue) -> None:
        if issue.id in {key_issue, delivery_issue}:
            return
        await self.push(Push(kind=PushKind.ISSUE, text=issue.title, issue=issue.id))

    async def _place(self, thread: str) -> tuple[str | None, str | None]:
        if thread == main:
            return None, None
        found = await self._store.read(conversation_store.read_thread, thread)
        return thread, None if found is None else found.title

    async def _deliver_forever(self) -> None:
        while True:
            push, urgent = await self._queue.get()
            try:
                await self._deliver(push, urgent=urgent)
            except Exception:
                log.exception("A notification didn't go out")

    async def _deliver(self, push: Push, *, urgent: bool) -> None:
        settings = await self._store.read(current)
        level = level_for(settings.notifications, push.kind)
        if level is Level.OFF:
            return
        devices = await self._store.read(store.tokens)
        if not devices:
            return
        if self._apns.key is None:
            await self._issues.report(key_issue, _no_key, at_once=True)
            return
        sensitive = level is Level.URGENT or urgent
        aps: dict[str, JsonValue] = {
            "alert": {"title": settings.lead_name, "body": push.text},
            "sound": "default",
            "interruption-level": "time-sensitive" if sensitive else "active",
        }
        if push.thread is not None:
            aps["thread-id"] = push.thread
        if push.ask is not None:
            aps["category"] = "ask"
        envelope: dict[str, JsonValue] = {
            "aps": aps,
            "ito": push.model_dump(mode="json", exclude_none=True),
        }
        expires = int((self._clock.now() + expiry).timestamp())
        failure: RefusedError | None = None
        for device, token, environment in devices:
            try:
                if await self._apns.send(token, environment, envelope, expires) == "gone":
                    await self._store.write(store.forget, device)
            except RefusedError as refused:
                log.info("A notification didn't go out: %s", refused.reason)
                failure = refused
        if failure is None:
            await self._issues.report(delivery_issue, None)
            return
        fix = (
            "On the server, run ito push setup again and check the key ID, team ID and bundle ID "
            "match your Apple developer account. If Apple says BadDeviceToken, open Ito on your "
            "phone so it registers again."
            if failure.refused
            else "Ito keeps trying. If it goes on, check the server's internet connection."
        )
        await self._issues.report(
            delivery_issue,
            Trouble(
                area="notifications",
                title="Notifications aren't getting through",
                detail="The last one didn't reach your phone, so nothing does while Ito is closed. "
                f"{failure.reason}.",
                fix=fix,
            ),
            at_once=failure.refused,
        )


_no_key = Trouble(
    area="notifications",
    title="Notifications can't be sent",
    detail="This server has no Apple push key, so nothing reaches your phone while Ito is closed.",
    fix="On the server, run ito push setup with your APNs key.",
)
