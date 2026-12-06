import re
from collections.abc import Awaitable, Callable
from datetime import timedelta

from pydantic import JsonValue
from sqlalchemy import Connection, delete, insert, select

from ito.calendar.dav import Collection, Dav, DavError, cards_query
from ito.contacts import vcard
from ito.contacts.tables import contacts
from ito.core.clock import Clock
from ito.core.models import Model
from ito.core.problems import ConflictError, InvalidError, NotFoundError, UpstreamError
from ito.desk.desk import Desk
from ito.desk.models import Card, CardAnswer, CardKind, CardOption, NewCard, NewDone
from ito.store.database import Store, Tx

icloud = "https://contacts.icloud.com"
refresh_every = timedelta(minutes=30)
shown = 10
# Why: fewer digits than this match too many numbers to mean one person.
shortest_number = 6
shortest_merge = 2


class Stored(Model):
    uid: str
    href: str
    etag: str | None
    card: str


def _replace(tx: Tx, cards: list[Stored]) -> None:
    tx.execute(delete(contacts))
    for card in cards:
        found = vcard.facts(vcard.parse(card.card), card.href)
        words = [found.name, found.nickname or "", found.organisation or ""]
        words += [e.value for e in found.emails] + [
            re.sub(r"\D", "", p.value) for p in found.phones
        ]
        words += [r.value for r in found.related]
        tx.execute(
            insert(contacts).values(
                uid=found.uid,
                href=card.href,
                etag=card.etag,
                card=card.card,
                name=found.name,
                search=" ".join(words).lower(),
            )
        )


def _all(connection: Connection) -> list[Stored]:
    rows = connection.execute(select(contacts).order_by(contacts.c.name))
    return [Stored(uid=r.uid, href=r.href, etag=r.etag, card=r.card) for r in rows]


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


class Contacts:
    def __init__(
        self, db: Store, clock: Clock, desk: Desk, dav: Callable[[str, str, str], Dav]
    ) -> None:
        self._store = db
        self._clock = clock
        self._desk = desk
        self._make = dav
        self._dav: Dav | None = None
        self._book: Collection | None = None
        self.base = icloud
        self.pages: Callable[[str], Awaitable[str | None]] | None = None
        desk.undoers["contacts.restore"] = self._restore
        desk.actions["contacts.merge"] = self._merge_answered
        desk.actions["contacts.delete"] = self._delete_answered

    async def connect(self, values: dict[str, str]) -> None:
        dav = self._make(self.base, values["apple_id"], values["app_password"])
        try:
            books = await dav.collections()
        except DavError as failed:
            await dav.close()
            raise InvalidError(failed.reason) from None
        await self.disconnect()
        self._dav, self._book = dav, books[0] if books else None
        await self.refresh()

    async def disconnect(self) -> None:
        if self._dav is not None:
            await self._dav.close()
        self._dav, self._book = None, None
        await self._store.write(_replace, [])

    def _need(self) -> tuple[Dav, Collection]:
        if self._dav is None or self._book is None:
            message = "Contacts aren't connected: they can connect iCloud in Settings."
            raise ConflictError(message)
        return self._dav, self._book

    async def refresh(self) -> None:
        dav, book = self._need()
        try:
            found = await dav.report(book.href, cards_query())
        except DavError as failed:
            raise UpstreamError(failed.reason) from None
        cards = [Stored(uid="", href=r.href, etag=r.etag, card=r.data) for r in found]
        await self._store.write(_replace, cards)

    async def refresh_forever(self) -> None:
        while True:
            await self._clock.sleep_until(self._clock.now() + refresh_every)
            if self._dav is not None:
                try:
                    await self.refresh()
                except UpstreamError:
                    continue

    async def everyone(self) -> list[vcard.Facts]:
        return [vcard.facts(vcard.parse(s.card), s.href) for s in await self._store.read(_all)]

    async def _stored(self, uid: str) -> Stored:
        found = next(
            (
                s
                for s in await self._store.read(_all)
                if vcard.facts(vcard.parse(s.card), s.href).uid == uid
            ),
            None,
        )
        if found is None:
            message = f"There's no card {uid} in their Contacts."
            raise NotFoundError(message)
        return found

    async def search(self, query: str, *, duplicates: bool) -> str:
        people = await self.everyone()
        if duplicates:
            groups: dict[str, list[vcard.Facts]] = {}
            for person in people:
                for key in [_plain(person.name), *(e.value.lower() for e in person.emails)]:
                    groups.setdefault(key, []).append(person)
            alike = {tuple(sorted(p.uid for p in g)) for g in groups.values() if len(g) > 1}
            if not alike:
                return "No cards look like the same person."
            return "\n".join(", ".join(uids) for uids in sorted(alike))
        words = _plain(query)
        digits = re.sub(r"\D", "", query)
        found = [
            p
            for p in people
            if words
            in _plain(
                " ".join(
                    [
                        p.name,
                        p.nickname or "",
                        p.organisation or "",
                        *(e.value for e in p.emails),
                        *(r.value for r in p.related),
                    ]
                )
            )
            or (
                len(digits) >= shortest_number
                and any(digits in re.sub(r"\D", "", t.value) for t in p.phones)
            )
        ]
        if not found:
            return "No one in their Contacts matches that."
        return "\n".join(self._line(p) for p in found[:shown])

    def _line(self, person: vcard.Facts) -> str:
        emails = ", ".join(e.value for e in person.emails[:2])
        work = f" ({person.organisation})" if person.organisation else ""
        reach = f", {emails}" if emails else ""
        return f"- {person.uid}: {person.name}{work}{reach}"

    async def read(self, uid: str) -> str:
        stored = await self._stored(uid)
        person = vcard.facts(vcard.parse(stored.card), stored.href)
        lines = [f"{person.name} (uid {person.uid})"]
        for title, values in (
            ("Email", person.emails),
            ("Phone", person.phones),
            ("Address", person.addresses),
            ("Related", person.related),
        ):
            lines += [f"{title}: {f'{v.label}: ' if v.label else ''}{v.value}" for v in values]
        for title, value in (
            ("Birthday", person.birthday),
            ("Work", " · ".join(x for x in (person.job_title, person.organisation) if x)),
            ("Nickname", person.nickname),
            ("Note", person.note),
        ):
            if value:
                lines.append(f"{title}: {value}")
        page = None if self.pages is None else await self.pages(person.uid)
        lines.append(f"People page: {page or 'none linked'}")
        return "\n".join(lines)

    async def add(self, name: str, change: vcard.Change, reason: str, *, different: bool) -> str:
        dav, book = self._need()
        people = await self.everyone()
        emails = {e.split(": ", 1)[-1].lower() for e in change.add_email}
        sharing = next((p for p in people if emails & {e.value.lower() for e in p.emails}), None)
        if sharing is not None:
            message = (
                f"{sharing.name} already has that email (uid {sharing.uid}): update that card."
            )
            raise ConflictError(message)
        namesake = next((p for p in people if _plain(p.name) == _plain(name)), None)
        if namesake is not None and not different:
            message = (
                f"{namesake.name} is already in their Contacts (uid {namesake.uid}). Update that "
                "card, or give --different if this is someone else."
            )
            raise ConflictError(message)
        uid, props = vcard.new_card(name, change, self._clock.now())
        href = f"{book.href}{uid}.vcf"
        try:
            await dav.put(href, vcard.render(props), None)
        except DavError as failed:
            raise UpstreamError(failed.reason) from None
        await self._desk.add_done(
            NewDone(
                text=f"Added {name} to Contacts",
                reason=reason,
                undo={"kind": "contacts.restore", "href": href, "card": None},
            )
        )
        await self.refresh()
        return f"Added {name} to their Contacts as uid {uid}."

    async def update(self, uid: str, change: vcard.Change, reason: str) -> str:
        dav, _ = self._need()
        stored = await self._stored(uid)
        props = vcard.apply(vcard.without_end(vcard.parse(stored.card)), change, self._clock.now())
        props.append(vcard.Prop(group=None, name="END", params=(), value="VCARD"))
        try:
            await dav.put(stored.href, vcard.render(props), stored.etag)
        except DavError as failed:
            raise UpstreamError(failed.reason) from None
        name = vcard.facts(props, stored.href).name
        await self._desk.add_done(
            NewDone(
                text=f"Updated {name}'s contact",
                reason=reason,
                undo={"kind": "contacts.restore", "href": stored.href, "card": stored.card},
            )
        )
        await self.refresh()
        return f"Updated {name}'s card."

    async def _restore(self, payload: dict[str, JsonValue]) -> None:
        dav, _ = self._need()
        href = str(payload["href"])
        card = payload.get("card")
        current = next((s for s in await self._store.read(_all) if s.href == href), None)
        try:
            if card is None:
                await dav.delete(href, None if current is None else current.etag)
            else:
                await dav.put(href, str(card), None if current is None else current.etag)
        except DavError as failed:
            raise UpstreamError(failed.reason) from None
        await self.refresh()

    async def propose(self, action: str, uids: list[str], reason: str) -> str:
        names = [vcard.facts(vcard.parse((await self._stored(u)).card), u).name for u in uids]
        if action == "contacts.merge":
            if len(uids) < shortest_merge:
                message = "Give two or more cards to merge."
                raise InvalidError(message)
            title, text, yes = (
                f"Merge {names[0]}'s cards?",
                f"{reason} ({len(uids)} cards)",
                "Merge",
            )
        else:
            title, text, yes = f"Delete {names[0]} from Contacts?", reason, "Delete"
        detail: dict[str, JsonValue] = {"action": action, "uids": list(uids)}
        card = await self._desk.add_card(
            NewCard(
                kind=CardKind.QUESTION,
                title=title,
                text=text,
                options=(CardOption(label=yes, acts=True), CardOption(label="Keep", acts=True)),
                detail=detail,
            )
        )
        return f"Asked them on the Desk as {card.id}; don't ask again in the chat."

    async def _merge_answered(self, card: Card, answer: CardAnswer) -> NewCard | None:
        if answer.option != "Merge":
            return None
        uids = _uids(card)
        dav, _ = self._need()
        first = await self._stored(uids[0])
        keep = vcard.without_end(vcard.parse(first.card))
        seen = {(p.name, p.value) for p in keep}
        for uid in uids[1:]:
            other = await self._stored(uid)
            for prop in vcard.parse(other.card):
                if (
                    prop.name in {"EMAIL", "TEL", "ADR", "X-ABRELATEDNAMES", "BDAY", "ORG", "TITLE"}
                    and (prop.name, prop.value) not in seen
                ):
                    keep.append(prop.model_copy(update={"group": None}))
                    seen.add((prop.name, prop.value))
        keep.append(vcard.Prop(group=None, name="END", params=(), value="VCARD"))
        try:
            await dav.put(first.href, vcard.render(keep), first.etag)
            for uid in uids[1:]:
                other = await self._stored(uid)
                await dav.delete(other.href, other.etag)
        except DavError as failed:
            raise UpstreamError(failed.reason) from None
        await self._desk.add_done(
            NewDone(text=f"Merged {len(uids)} cards into one", reason="You agreed on the Desk")
        )
        await self.refresh()
        return None

    async def _delete_answered(self, card: Card, answer: CardAnswer) -> NewCard | None:
        if answer.option != "Delete":
            return None
        dav, _ = self._need()
        for uid in _uids(card):
            stored = await self._stored(uid)
            try:
                await dav.delete(stored.href, stored.etag)
            except DavError as failed:
                raise UpstreamError(failed.reason) from None
            await self._desk.add_done(
                NewDone(
                    text=f"Deleted {vcard.facts(vcard.parse(stored.card), uid).name} from Contacts",
                    undo={"kind": "contacts.restore", "href": stored.href, "card": stored.card},
                )
            )
        await self.refresh()
        return None

    async def close(self) -> None:
        if self._dav is not None:
            await self._dav.close()


def _uids(card: Card) -> list[str]:
    given = (card.detail or {}).get("uids")
    return [u for u in given if isinstance(u, str)] if isinstance(given, list) else []
