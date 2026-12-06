import asyncio
import html
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Request, status
from pydantic import Field
from sqlalchemy import Column, Connection, String, Table, insert, select, update

from ito.background.runs import Done
from ito.conversation import store as conversation_store
from ito.conversation.models import NewMessage, Role, Shared, SharedLink
from ito.conversation.turns import Conversation
from ito.core import prompts
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.models import Model, Moment
from ito.core.problems import ItoError, NotFoundError
from ito.core.sqltypes import UtcDateTime
from ito.http.auth import Authorized
from ito.http.problems import problems
from ito.store.database import Store, Tx
from ito.store.tables import metadata

log = logging.getLogger(__name__)

shares = Table(
    "shares",
    metadata,
    Column("id", String, primary_key=True),
    Column("at", UtcDateTime, nullable=False),
    Column("body", String, nullable=False),
    Column("thread", String, nullable=True),
)


class NewShare(Model):
    """Something shared from the phone's share sheet: a link, words, photos, or all of them.

    `text` is text shared from another app; `note` is what you added, which becomes the
    message's text.
    """

    id: Annotated[str, Field(min_length=1, max_length=64)]
    text: Annotated[str, Field(max_length=20_000)] = ""
    url: Annotated[str | None, Field(max_length=2_000)] = None
    note: Annotated[str, Field(max_length=20_000)] = ""
    attachments: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=64)]],
        Field(default_factory=list, max_length=20),
    ]


class Share(Model):
    """A share, sorting until Kumo places it in a thread, where it becomes your message."""

    id: str
    state: Literal["sorting", "placed"]
    at: Moment
    thread: str | None


class ShareChange(Model):
    id: int
    at: Moment
    kind: Literal["share"] = "share"
    op: Literal["put"] = "put"
    key: str
    value: Share


def _share(connection: Connection, id_: str) -> Share | None:
    row = connection.execute(select(shares).where(shares.c.id == id_)).first()
    if row is None:
        return None
    return Share(
        id=row.id, state="placed" if row.thread else "sorting", at=row.at, thread=row.thread
    )


def _put(tx: Tx, id_: str) -> Share:
    found = _share(tx.connection, id_)
    if found is None:
        message = f"There's no share {id_}."
        raise LookupError(message)
    tx.change(ShareChange(**tx.stamp(), key=id_, value=found))
    return found


def _accept(tx: Tx, given: NewShare) -> tuple[Share, bool]:
    known = _share(tx.connection, given.id)
    if known is not None:
        return known, False
    tx.execute(
        insert(shares).values(id=given.id, at=tx.now, body=given.model_dump_json(), thread=None)
    )
    return _put(tx, given.id), True


def _placed(tx: Tx, id_: str, thread: str) -> Share:
    tx.execute(update(shares).where(shares.c.id == id_).values(thread=thread))
    return _put(tx, id_)


def _unplaced(connection: Connection) -> list[NewShare]:
    rows = connection.execute(
        select(shares.c.body).where(shares.c.thread.is_(None)).order_by(shares.c.at)
    )
    return [NewShare.model_validate_json(r.body, strict=False) for r in rows]


class Shares:
    def __init__(
        self,
        db: Store,
        clock: Clock,
        ids: Ids,
        conversation: Conversation,
        work: Callable[[str], Awaitable[Done]],
    ) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self._conversation = conversation
        self._work = work
        self._queue: asyncio.Queue[NewShare] = asyncio.Queue()

    async def accept(self, given: NewShare) -> Share:
        share, fresh = await self._store.write(_accept, given)
        if fresh:
            self._queue.put_nowait(given)
        return share

    async def sort_forever(self) -> None:
        for left in await self._store.read(_unplaced):
            self._queue.put_nowait(left)
        while True:
            given = await self._queue.get()
            try:
                await self._sort(given)
            except Exception:
                log.exception("A share couldn't be placed")

    async def _sort(self, given: NewShare) -> None:
        link = await _link(given.url) if given.url else None
        about = None if link is None else " — ".join(p for p in (link.title, link.description) if p)
        parts = (given.note, given.text, given.url or "", about or "")
        said = "\n\n".join(part for part in parts if part)
        sides = await self._store.read(conversation_store.open_sides)
        prompt = prompts.render("share.md.jinja", said=said, threads=sides)
        try:
            done = await self._work(prompt)
            answer = done.text.strip().splitlines()[-1] if done.text.strip() else ""
        except ItoError:
            answer = ""
        thread = next((s.id for s in sides if s.id == answer.strip()), None)
        if thread is None:
            title = (
                answer.strip().strip('"“”.')[:40]
                or (given.note or given.text or given.url or "A share")[:40]
            )
            started = await self._store.write(
                conversation_store.start_thread, self._ids.new("th"), title, by=Role.KUMO
            )
            thread = started.id
        shared = Shared(link=link, text=given.text or None)
        # Why: a share's message is your note alone, which may be empty when what you shared is
        # a link or text; the app's rule that a message says something is for what it sends.
        message = NewMessage.model_construct(
            id=given.id, thread=thread, text=given.note, attachments=list(given.attachments)
        )
        await self._conversation.send(message, None if shared == Shared() else shared)
        await self._store.write(_placed, given.id, thread)

    async def find(self, id_: str) -> Share:
        found = await self._store.read(_share, id_)
        if found is None:
            message = f"There's no share {id_}."
            raise NotFoundError(message)
        return found


def _metas(page: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for tag in re.findall(r"<meta\b[^>]*>", page, re.IGNORECASE):
        attributes = {
            key.lower(): html.unescape(double or single).strip()
            for key, double, single in re.findall(
                r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', tag
            )
        }
        name = (attributes.get("property") or attributes.get("name") or "").lower()
        if name and attributes.get("content"):
            found.setdefault(name, attributes["content"])
    return found


async def _link(url: str) -> SharedLink:
    # Why: what the page says of itself makes the link a card; a page that doesn't answer is a
    # link with its host, never a made-up title.
    host = urlsplit(url).hostname or None
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            answer = await client.get(url, headers={"User-Agent": "Ito"})
    except httpx.HTTPError as failed:
        log.info("A shared link didn't answer: %s", failed)
        return SharedLink(url=url, site=host)
    if not answer.is_success or "html" not in answer.headers.get("content-type", ""):
        return SharedLink(url=url, site=host)
    page = answer.text[:200_000]
    metas = _metas(page)
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.DOTALL | re.IGNORECASE)
    named = metas.get("og:title") or (html.unescape(title.group(1)).strip() if title else "")
    return SharedLink(
        url=url,
        title=" ".join(named.split()) or None,
        description=metas.get("og:description") or metas.get("description"),
        site=metas.get("og:site_name") or host,
    )


router = APIRouter(prefix="/v1/shares", tags=["shares"], dependencies=[Authorized])


@router.post("", status_code=status.HTTP_202_ACCEPTED, responses=problems(400, 401, 422))
async def share(given: NewShare, request: Request) -> Share:
    """Share something from the phone: Kumo places it in the thread it belongs to, or a new one."""
    found: Shares = request.app.state.shares
    return await found.accept(given)


@router.get("/{share}", responses=problems(401, 404))
async def read_share(share: str, request: Request) -> Share:
    """Read where a share was placed."""
    found: Shares = request.app.state.shares
    return await found.find(share)
