import datetime as dt
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment
from ito.memory.pages import Shelf


class PageRef(Model):
    """A page in Kumo's memory, as a shelf lists it."""

    address: Annotated[str, Field(examples=["memory:people/leo"])]
    title: str
    gist: str | None
    shelf: Shelf
    changed_at: Moment | None


class MemoryLink(Model):
    """A page another links to, as it is now: its name and the other names it goes by."""

    address: str
    title: str
    aliases: tuple[str, ...]


class MemoryPhoto(Model):
    """A photo a page keeps with its story, from memory's media folder; its bytes never change."""

    source: Annotated[str, Field(description="The image's source, as the Markdown has it.")]
    name: Annotated[str, Field(description="Its name in memory, for GET /v1/memory/photos/{name}.")]
    width: int | None
    height: int | None


class DrawnFrom(Model):
    """What a chapter drew on, as the server counts it."""

    journal_days: Annotated[int, Field(description="The journal days it links to that exist.")]
    photos: Annotated[int, Field(description="Different photos on it and on those days.")]


class MemoryPage(Model):
    """One page of Kumo's memory: second-person Markdown, with what the server parses."""

    address: str
    title: str
    gist: str | None
    shelf: Shelf
    circle: str | None
    began: dt.date | None
    ended: dt.date | None
    noticed: Annotated[
        dt.date | None, Field(description="A chapter's: the day Kumo first wrote it.")
    ]
    drawn_from: Annotated[DrawnFrom | None, Field(description="A chapter's; null on other pages.")]
    aliases: tuple[str, ...]
    links: Annotated[
        tuple[MemoryLink, ...], Field(description="The pages it links to that exist, in order.")
    ]
    photos: Annotated[
        tuple[MemoryPhoto, ...], Field(description="The photos it shows from memory, in order.")
    ]
    changed_at: Moment | None
    version: str | None
    markdown: str


class ShelfCount(Model):
    shelf: Shelf
    pages: int


class Shelves(Model):
    shelves: tuple[ShelfCount, ...]
    cursor: int


class PagesRead(Model):
    pages: tuple[PageRef, ...]
    cursor: int


class InMindRead(Model):
    """Portrait, Now and How to help you: what Kumo has in mind on every turn."""

    pages: tuple[MemoryPage, ...]
    cursor: int


class RecentChange(Model):
    """One change to memory, with why, newest first."""

    version: str
    at: Moment
    what: str
    pages: tuple[str, ...]
    learnt: str | None


class RecentRead(Model):
    changes: tuple[RecentChange, ...]


class MemoryChangeDetail(Model):
    """What one change did to a page: the page before and after."""

    version: str
    address: str
    title: str
    at: Moment
    what: str
    before: str
    after: str


class Learnt(Model):
    """Something Kumo learnt about you lately, in its own words, to you."""

    id: str
    at: Moment
    text: str
    address: str | None


class LearntRead(Model):
    learnt: tuple[Learnt, ...]


class Chapter(Model):
    """A chapter of your life, from the chapters shelf."""

    address: str
    title: str
    gist: str | None
    began: dt.date | None
    ended: dt.date | None
    cover: Annotated[MemoryPhoto | None, Field(description="The first photo its page shows.")]
    changed_at: Moment | None


class ChaptersRead(Model):
    chapters: tuple[Chapter, ...]


class PageChangePut(Model):
    id: int
    at: Moment
    kind: Literal["page"] = "page"
    op: Literal["put"] = "put"
    key: str
    value: PageRef


class PageChangeDelete(Model):
    id: int
    at: Moment
    kind: Literal["page"] = "page"
    op: Literal["delete"] = "delete"
    key: str


type PageChange = Annotated[PageChangePut | PageChangeDelete, Field(discriminator="op")]
