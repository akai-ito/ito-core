from typing import Annotated, Literal

from pydantic import Field, JsonValue

from ito.core.models import Model, Moment


class Picture(Model):
    """A picture Ito keeps, with where it came from."""

    attachment: str
    alt: str
    source_url: str | None = None
    credit: str | None = None


class Made(Model):
    """A page Kumo made for a rich, lasting answer: a gallery guide, a menu pick, a day's plan.

    Its content follows `made.schema.json`: sections that fold, things to tick, pictures.
    """

    id: str
    title: str
    summary: str
    cover: Picture | None
    for_day: Annotated[str | None, Field(description="The day it's for, YYYY-MM-DD, if any.")]
    version: int
    made_at: Moment
    changed_at: Moment
    note: Annotated[str | None, Field(description="What changed last, shown on the page.")]
    thread: str | None


class MadeDetail(Model):
    made: Made
    content: dict[str, JsonValue]
    ticks: dict[str, bool]
    cursor: int


class MadeRead(Model):
    made: tuple[Made, ...]
    cursor: int


class MadeTick(Model):
    item: Annotated[str, Field(min_length=1, max_length=80)]
    done: bool


class MadePut(Model):
    id: int
    at: Moment
    kind: Literal["made"] = "made"
    op: Literal["put"] = "put"
    key: str
    value: Made


class MadeDelete(Model):
    id: int
    at: Moment
    kind: Literal["made"] = "made"
    op: Literal["delete"] = "delete"
    key: str


type MadeChange = Annotated[MadePut | MadeDelete, Field(discriminator="op")]
