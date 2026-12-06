import datetime as dt
import json
from typing import Annotated, Literal

import httpx
from pydantic import Field
from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from ito.contacts.contacts import Contacts
from ito.contacts.vcard import Facts
from ito.core.models import Model, Moment
from ito.core.problems import NotFoundError, UpstreamError
from ito.memory.memory import Memory
from ito.memory.pages import Shelf
from ito.people.tables import circle_order
from ito.store.database import Store, Tx, cursor


class PersonSummary(Model):
    """Someone in your life: their People page, and their card in Contacts when linked."""

    address: str
    name: str
    gist: str | None
    circle: str | None
    contact: str | None
    photo: bool
    changed_at: Moment | None


class Circle(Model):
    name: str
    people: tuple[PersonSummary, ...]


class PeopleRead(Model):
    circles: tuple[Circle, ...]
    count: int
    linked: int
    cursor: int


class ContactCard(Model):
    name: str
    emails: tuple[str, ...]
    phones: tuple[str, ...]
    addresses: tuple[str, ...]
    birthday: str | None
    work: str | None


class PersonMoment(Model):
    """A line from a journal day or a day note that mentions them."""

    day: dt.date
    text: str
    source: Literal["journal", "day_note"]
    page: Annotated[str | None, Field(description="The journal day it's from.")] = None


class ComingUp(Model):
    """Something coming up with them: their birthday, an event, or one of Kumo's wake-ups."""

    kind: Literal["birthday", "event", "wake_up"]
    day: dt.date
    at: Moment | None = None
    title: str
    event: str | None = None
    wake_up: str | None = None


class TimeTogether(Model):
    """Time together since `since` (the last 90 days), from the journal, notes and calendar."""

    since: dt.date
    days: int
    hours: Annotated[float, Field(description="From timed events with them, to the half hour.")]


class SharedPlace(Model):
    """A place page in memory that names them."""

    place: str
    title: str


class PersonPage(Model):
    """Someone's page, with lines that mention them, what's coming up and time together."""

    person: PersonSummary
    markdown: str
    card: ContactCard | None
    moments: Annotated[
        tuple[PersonMoment, ...], Field(description="Newest first, ten at most.")
    ] = ()
    coming_up: Annotated[
        tuple[ComingUp, ...], Field(description="Soonest first, five at most.")
    ] = ()
    places: tuple[SharedPlace, ...] = ()
    together: TimeTogether | None = None


class CircleOrder(Model):
    circles: tuple[str, ...]


class CircleOrderEdit(Model):
    circles: list[str]


class CircleOrderChange(Model):
    id: int
    at: Moment
    kind: Literal["circles"] = "circles"
    op: Literal["put"] = "put"
    key: Literal["circles"] = "circles"
    value: CircleOrder


def _order(connection: Connection) -> list[str]:
    row = connection.execute(select(circle_order)).first()
    return [] if row is None else list(json.loads(row.circles))


def _save_order(tx: Tx, circles: list[str]) -> CircleOrder:
    values = {"circles": json.dumps(circles)}
    statement = insert(circle_order).values(id=1, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[circle_order.c.id], set_=values))
    order = CircleOrder(circles=tuple(circles))
    tx.change(CircleOrderChange(**tx.stamp(), value=order))
    return order


class People:
    def __init__(self, db: Store, memory: Memory, contacts: Contacts) -> None:
        self._store = db
        self._memory = memory
        self._contacts = contacts

    async def _cards(self) -> dict[str, Facts]:
        return {f.uid: f for f in await self._contacts.everyone()}

    async def _summaries(self) -> list[PersonSummary]:
        cards = await self._cards()
        found: list[PersonSummary] = []
        for ref in await self._memory.shelf(Shelf.PEOPLE):
            page = await self._memory.parsed(ref.address)
            uid = await self._memory.contact_of(ref.address)
            card = None if uid is None else cards.get(uid)
            found.append(
                PersonSummary(
                    address=ref.address,
                    name=page.title,
                    gist=page.gist,
                    circle=page.circle,
                    contact=uid,
                    photo=card is not None and card.photo is not None,
                    changed_at=ref.changed_at,
                )
            )
        return found

    async def read(self) -> PeopleRead:
        everyone = await self._summaries()
        order = await self._store.read(_order)
        names = list(dict.fromkeys([*order, *sorted({p.circle or "Others" for p in everyone})]))
        circles = [
            Circle(name=n, people=tuple(p for p in everyone if (p.circle or "Others") == n))
            for n in names
        ]
        return PeopleRead(
            circles=tuple(c for c in circles if c.people),
            count=len(everyone),
            linked=sum(1 for p in everyone if p.contact),
            cursor=await self._store.read(cursor),
        )

    async def person(self, name: str) -> PersonPage:
        address = f"memory:people/{name}"
        summary = next((p for p in await self._summaries() if p.address == address), None)
        if summary is None:
            message = f"There's no one called {name} in their People."
            raise NotFoundError(message)
        page = await self._memory.parsed(address)
        cards = await self._cards()
        facts = None if summary.contact is None else cards.get(summary.contact)
        card = None
        if facts is not None:
            work = " · ".join(x for x in (facts.job_title, facts.organisation) if x) or None
            card = ContactCard(
                name=facts.name,
                emails=tuple(e.value for e in facts.emails),
                phones=tuple(p.value for p in facts.phones),
                addresses=tuple(a.value for a in facts.addresses),
                birthday=facts.birthday,
                work=work,
            )
        return PersonPage(person=summary, markdown=page.markdown, card=card)

    async def photo(self, uid: str) -> tuple[bytes, str]:
        facts = (await self._cards()).get(uid)
        if facts is None or facts.photo is None:
            message = "There's no photo for that card."
            raise NotFoundError(message)
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                answer = await client.get(facts.photo)
        except httpx.HTTPError as failed:
            raise UpstreamError(f"The photo didn't come: {failed}") from None
        if answer.is_error:
            raise UpstreamError(f"The photo didn't come: {answer.status_code}")
        return answer.content, answer.headers.get("content-type", "image/jpeg")

    async def order(self, circles: list[str]) -> CircleOrder:
        return await self._store.write(_save_order, [c.strip() for c in circles if c.strip()])
