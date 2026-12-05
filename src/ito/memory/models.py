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


class MemoryPage(Model):
    """One page of Kumo's memory: second-person Markdown, with what the server parses."""

    address: str
    title: str
    gist: str | None
    shelf: Shelf
    circle: str | None
    began: dt.date | None
    ended: dt.date | None
    aliases: tuple[str, ...]
    links: tuple[str, ...]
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
