import asyncio
import datetime as dt
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from ito.core import prompts
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.problems import ConflictError, InvalidError, NotFoundError
from ito.core.times import local
from ito.files.media import dimensions
from ito.memory import store
from ito.memory.models import (
    Chapter,
    DrawnFrom,
    InMindRead,
    MemoryChangeDetail,
    MemoryLink,
    MemoryPage,
    MemoryPhoto,
    PageRef,
    RecentChange,
    ShelfCount,
)
from ito.memory.pages import (
    AddressError,
    Location,
    Page,
    Shelf,
    address_of,
    image_sources,
    in_mind,
    in_mind_titles,
    in_mind_words,
    locate,
    media_folder,
    media_name,
    media_name_of,
    media_type_of,
    number_lines,
    parse,
    render,
    shelves,
    words_in,
)
from ito.memory.thread import Thread
from ito.memory.vectors import Embedder, normalised, passages
from ito.store.database import Store, Tx

log = logging.getLogger(__name__)

recall_passages = 6
# Why: a version is cited by its first characters, as git abbreviates commits.
shortest_version = 7
recall_messages = 5
_secretish = ("password", "passcode", "api key", "secret key", "token:")


def _title_of(path: str) -> str:
    name = path.removesuffix(".md").rsplit("/", 1)[-1]
    return name.replace("-", " ").capitalize()


def _day(value: str | None) -> dt.date | None:
    if value is None:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


class PageEdit(Page):
    note: str
    learnt: str | None = None


class Memory:
    def __init__(
        self,
        db: Store,
        clock: Clock,
        ids: Ids,
        thread: Thread,
        embedder: Embedder,
        zone: Callable[[], Awaitable[str]],
    ) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self.thread = thread
        self._embedder = embedder
        self._zone = zone
        self._lock = asyncio.Lock()
        self._index: tuple[list[str], list[str], NDArray[np.float32]] | None = None
        self._indexing: set[asyncio.Task[None]] = set()

    async def open(self) -> None:
        await self.thread.open()
        known = await self._store.read(store.indexed_paths)
        missing = [p for p in await self.thread.files() if p not in known]
        if missing:
            self._later(self._reindex_all(missing))

    async def close(self) -> None:
        for task in list(self._indexing):
            task.cancel()

    def _later(self, job: Awaitable[None]) -> None:
        async def run() -> None:
            try:
                await job
            except Exception:
                log.exception("Memory couldn't be indexed for recall")

        task = asyncio.create_task(run())
        self._indexing.add(task)
        task.add_done_callback(self._indexing.discard)

    async def _reindex_all(self, paths: list[str]) -> None:
        for path in paths:
            await self._reindex(path)

    async def _reindex(self, path: str) -> None:
        text = await self.thread.read(path)
        found = [] if text is None else passages(parse(text, _title_of(path)).markdown)
        heading = "" if text is None else parse(text, _title_of(path)).title
        texts = [f"{heading}\n\n{p}" for p in found]
        vectors = await self._embedder.embed(texts)
        await self._store.write(store.replace_passages, path, texts, vectors)
        self._index = None

    def caught_up(self, paths: list[str]) -> None:
        self._later(self._reindex_all(paths))

    async def settled(self) -> None:
        while self._indexing:
            await asyncio.gather(*self._indexing, return_exceptions=True)

    def _locate(self, address: str) -> Location:
        try:
            return locate(address)
        except AddressError as wrong:
            raise InvalidError(str(wrong)) from None

    async def _page(self, location: Location, version: str | None = None) -> Page | None:
        text = await self.thread.read(location.path, version)
        return None if text is None else parse(text, _title_of(location.path))

    async def _ref(self, path: str) -> PageRef | None:
        text = await self.thread.read(path)
        if text is None:
            return None
        page = parse(text, _title_of(path))
        history = await self.thread.history(path, 1)
        return PageRef(
            address=address_of(path),
            title=page.title,
            gist=page.gist,
            shelf=locate(address_of(path)).shelf,
            changed_at=history[0].at if history else None,
        )

    async def _saved(self, location: Location, page: Page, what: str, said: str | None) -> str:
        version = await self.thread.write(location.path, render(page), what)
        ref = await self._ref(location.path)

        def record(tx: Tx) -> None:
            store.page_changed(tx, ref, location.address)
            if said:
                store.add_learnt(tx, self._ids.new("l"), said, location.address, version)

        await self._store.write(record)
        self._later(self._reindex(location.path))
        return version

    def _check_safe(self, *texts: str | None) -> None:
        for given in texts:
            if given and any(word in given.lower() for word in _secretish):
                message = "Never store passwords or tokens in memory."
                raise InvalidError(message)

    async def in_mind_text(self) -> str:
        sections: list[dict[str, object]] = []
        for shelf in in_mind:
            page = await self._page(locate(f"memory:{shelf}"))
            sections.append(
                {
                    "title": in_mind_titles[shelf],
                    "address": f"memory:{shelf}",
                    "markdown": None if page is None else page.markdown.strip(),
                    "long": page is not None and words_in(page.markdown) > in_mind_words,
                }
            )
        return prompts.render("memory.md.jinja", pages=sections, words=in_mind_words).strip()

    async def recall(self, query: str) -> str:
        if not query.strip():
            message = "Say what you're looking for."
            raise InvalidError(message)
        found: list[str] = []
        index = await self._loaded()
        if index is not None and len(index[0]):
            paths, texts, matrix = index
            asked = normalised(await self._embedder.embed([query]))[0]
            scores = matrix @ asked
            best: list[int] = [int(i) for i in np.argsort(-scores)[:recall_passages]]
            found.extend(f"[{address_of(paths[i])}]\n{texts[i]}" for i in best)
        said = await self._store.read(store.search_messages, query, recall_messages)
        found.extend(f"[chat {at[:16]}] {text[:600]}" for _, at, text in said)
        return "\n\n".join(found) if found else "Nothing in memory matches that."

    async def _loaded(self) -> tuple[list[str], list[str], NDArray[np.float32]] | None:
        if self._index is None:
            rows = await self._store.read(store.all_passages)
            if not rows:
                return None
            matrix = normalised(np.stack([np.frombuffer(r[2], dtype=np.float32) for r in rows]))
            self._index = ([r[0] for r in rows], [r[1] for r in rows], matrix)
        return self._index

    async def find(self, words: list[str]) -> str:
        wanted = [w.strip() for w in words if w.strip()]
        if not wanted:
            message = "Give a few distinctive words."
            raise InvalidError(message)
        hits = await self.thread.grep(wanted)
        if not hits:
            return "No page says any of those words."
        by_page: dict[str, list[str]] = {}
        for path, number, line in hits:
            by_page.setdefault(path, []).append(f"{number:>4}  {line}")
        parts: list[str] = []
        for path, lines in by_page.items():
            version = await self.thread.version(path)
            parts.append(f"{address_of(path)} (version {version})\n" + "\n".join(lines))
        return "\n\n".join(parts)

    async def read_page(self, address: str, version: str | None = None) -> str:
        location = self._locate(address)
        page = await self._page(location, version)
        if page is None:
            message = f"There's no page {address}" + (f" at {version}." if version else ".")
            raise NotFoundError(message)
        current = version or await self.thread.version(location.path)
        front = render(page.model_copy(update={"markdown": ""})).strip()
        return f"{front}\n\nversion: {current}\n\n{number_lines(page.markdown)}"

    async def write_page(self, address: str, given: PageEdit) -> str:
        location = self._locate(address)
        self._check_safe(given.markdown, given.gist)
        async with self._lock:
            if await self._page(location) is not None:
                message = f"{address} already exists: read it and use edit_page."
                raise ConflictError(message)
            if location.shelf is Shelf.PEOPLE and not given.circle:
                message = "A people page needs its circle."
                raise InvalidError(message)
            if location.shelf is Shelf.CHAPTERS and _day(given.began) is None:
                message = "A chapter needs the day it began, as YYYY-MM-DD."
                raise InvalidError(message)
            page = Page(**given.model_dump(exclude={"note", "learnt"}))
            if location.shelf in in_mind:
                page = page.model_copy(update={"title": in_mind_titles[location.shelf]})
            if location.shelf is Shelf.CHAPTERS:
                # Why: the phone says when Kumo noticed a chapter: the day, where you are, it was
                # first written, kept through every edit after.
                today = local(self._clock.now(), await self._zone()).date()
                page = page.model_copy(update={"noticed": today.isoformat()})
            version = await self._saved(location, page, given.note, given.learnt)
        return f"Wrote {address} (version {version})."

    async def edit_page(
        self,
        address: str,
        version: str,
        note: str,
        change: Callable[[Page], Page],
        learnt: str | None,
    ) -> str:
        location = self._locate(address)
        async with self._lock:
            page = await self._page(location)
            if page is None:
                message = f"There's no page {address}: write it with write_page."
                raise NotFoundError(message)
            current = await self.thread.version(location.path) or ""
            if len(version) < shortest_version or not current.startswith(version[:10]):
                message = f"{address} has changed since version {version}: read it again."
                raise ConflictError(message)
            try:
                changed = change(page)
            except ValueError as wrong:
                raise InvalidError(str(wrong)) from None
            self._check_safe(changed.markdown, changed.gist)
            saved = await self._saved(location, changed, note, learnt)
        return f"Changed {address} (version {saved})."

    async def forget(self, address: str, reason: str) -> str:
        location = self._locate(address)
        async with self._lock:
            if await self._page(location) is None:
                message = f"There's no page {address}."
                raise NotFoundError(message)
            await self.thread.remove(location.path, f"Forgot: {reason}")
            await self._store.write(store.page_changed, None, address)
            self._later(self._reindex(location.path))
        return f"Forgot {address}; restore_page can bring it back."

    async def history(self, address: str) -> str:
        location = self._locate(address)
        versions = await self.thread.history(location.path)
        if not versions:
            message = f"{address} has no history."
            raise NotFoundError(message)
        return "\n".join(f"{v.version}  {v.at:%Y-%m-%d %H:%M}  {v.what}" for v in versions)

    async def restore(self, address: str, version: str, note: str) -> str:
        location = self._locate(address)
        async with self._lock:
            old = await self.thread.read(location.path, version)
            if old is None:
                message = f"{address} has no version {version}."
                raise NotFoundError(message)
            page = parse(old, _title_of(location.path))
            saved = await self._saved(location, page, f"Restored {version}: {note}", None)
        return f"Brought back {address} as it was at {version} (now version {saved})."

    async def journal(
        self, day: str, text: str, gist: str, note: str, links: list[str], learnt: str | None
    ) -> str:
        location = self._locate(f"memory:journal/{day}")
        self._check_safe(text, gist)
        when = _day(day)
        if when is None:
            message = f"{day} isn't a day, such as 2026-12-04."
            raise InvalidError(message)
        page = Page(
            title=f"{when:%A} {when.day} {when:%B %Y}", gist=gist, links=tuple(links), markdown=text
        )
        async with self._lock:
            version = await self._saved(location, page, note, learnt)
        return f"Wrote the journal for {day} (version {version})."

    async def parsed(self, address: str) -> Page:
        page = await self._page(self._locate(address))
        if page is None:
            message = f"There's no page {address}."
            raise NotFoundError(message)
        return page

    async def page(self, address: str) -> MemoryPage:
        location = self._locate(address)
        page = await self.parsed(address)
        history = await self.thread.history(location.path, 1)
        chapter = location.shelf is Shelf.CHAPTERS
        return MemoryPage(
            address=address,
            title=page.title,
            gist=page.gist,
            shelf=location.shelf,
            circle=page.circle,
            began=_day(page.began),
            ended=_day(page.ended),
            noticed=_day(page.noticed) if chapter else None,
            drawn_from=await self._drawn_from(location, page) if chapter else None,
            aliases=page.aliases,
            links=tuple(await self._links(page.links)),
            photos=tuple(await self._photos(location.path, page.markdown)),
            changed_at=history[0].at if history else None,
            version=history[0].version if history else None,
            markdown=page.markdown,
        )

    async def _links(self, addresses: tuple[str, ...]) -> list[MemoryLink]:
        found: list[MemoryLink] = []
        for address in addresses:
            try:
                location = locate(address)
            except AddressError:
                continue
            page = await self._page(location)
            if page is not None:
                found.append(
                    MemoryLink(address=location.address, title=page.title, aliases=page.aliases)
                )
        return found

    def media(self, name: str) -> Path | None:
        if not media_name.match(name):
            return None
        file = self.thread.folder / media_folder / name
        return file if file.is_file() and not file.is_symlink() else None

    def _photo_names(self, page_path: str, markdown: str) -> dict[str, str]:
        named = ((s, media_name_of(page_path, s)) for s in image_sources(markdown))
        kept = {source: name for source, name in named if name is not None}
        return {source: name for source, name in kept.items() if self.media(name) is not None}

    def _photos_now(self, page_path: str, markdown: str, most: int | None) -> list[MemoryPhoto]:
        found: list[MemoryPhoto] = []
        for source, name in list(self._photo_names(page_path, markdown).items())[:most]:
            file = self.thread.folder / media_folder / name
            size = dimensions(file, media_type_of(name))
            width, height = size if size is not None else (None, None)
            found.append(MemoryPhoto(source=source, name=name, width=width, height=height))
        return found

    async def _photos(
        self, page_path: str, markdown: str, most: int | None = None
    ) -> list[MemoryPhoto]:
        # Why: a photo's size is read from its file's header, off the event loop.
        return await asyncio.to_thread(self._photos_now, page_path, markdown, most)

    async def _drawn_from(self, location: Location, page: Page) -> DrawnFrom:
        names = set(self._photo_names(location.path, page.markdown).values())
        days = 0
        for address in dict.fromkeys(page.links):
            try:
                day = locate(address)
            except AddressError:
                continue
            journal = await self._page(day) if day.shelf is Shelf.JOURNAL else None
            if journal is not None:
                days += 1
                names |= set(self._photo_names(day.path, journal.markdown).values())
        return DrawnFrom(journal_days=days, photos=len(names))

    async def contact_of(self, address: str) -> str | None:
        page = await self._page(self._locate(address))
        return None if page is None else page.contact

    async def in_mind_pages(self) -> InMindRead:
        found: list[MemoryPage] = []
        for shelf in in_mind:
            try:
                found.append(await self.page(f"memory:{shelf}"))
            except NotFoundError:
                continue
        return InMindRead(pages=tuple(found), cursor=0)

    async def shelf(self, shelf: Shelf) -> list[PageRef]:
        refs = [await self._ref(p) for p in await self.thread.files() if p.startswith(f"{shelf}/")]
        listed = [r for r in refs if r is not None]
        oldest = datetime.min.replace(tzinfo=UTC)
        return sorted(listed, key=lambda r: r.changed_at or oldest, reverse=True)

    async def shelf_counts(self) -> list[ShelfCount]:
        files = await self.thread.files()
        return [
            ShelfCount(shelf=s, pages=sum(1 for p in files if p.startswith(f"{s}/")))
            for s in shelves
        ]

    async def recent(self, limit: int = 30) -> list[RecentChange]:
        commits = await self.thread.log(limit)
        said = await self._store.read(store.learnt_by_version, [c.version for c in commits])
        return [
            RecentChange(
                version=c.version,
                at=c.at,
                what=c.what,
                pages=tuple(address_of(p) for p in c.paths),
                learnt=said.get(c.version),
            )
            for c in commits
            if c.paths
        ]

    async def change(self, version: str) -> MemoryChangeDetail:
        if not await self.thread.is_known(version):
            message = f"Memory has no change {version}."
            raise NotFoundError(message)
        commits = await self.thread.log(400)
        found = next((c for c in commits if c.version.startswith(version[:10])), None)
        if found is None or not found.paths:
            message = f"Memory has no change {version}."
            raise NotFoundError(message)
        path = found.paths[0]
        after = await self.thread.read(path, found.version) or ""
        before = await self.thread.read(path, f"{found.version}~1") or ""
        title = parse(after or before, _title_of(path)).title
        return MemoryChangeDetail(
            version=found.version,
            address=address_of(path),
            title=title,
            at=found.at,
            what=found.what,
            before=parse(before, title).markdown if before else "",
            after=parse(after, title).markdown if after else "",
        )

    async def chapters(self) -> list[Chapter]:
        found: list[Chapter] = []
        for ref in await self.shelf(Shelf.CHAPTERS):
            page = await self._page(locate(ref.address))
            if page is None:
                continue
            path = locate(ref.address).path
            photos = await self._photos(path, page.markdown, most=1)
            found.append(
                Chapter(
                    address=ref.address,
                    title=page.title,
                    gist=page.gist,
                    began=_day(page.began),
                    ended=_day(page.ended),
                    cover=photos[0] if photos else None,
                    changed_at=ref.changed_at,
                )
            )
        return sorted(found, key=lambda c: c.began or dt.date.min, reverse=True)
