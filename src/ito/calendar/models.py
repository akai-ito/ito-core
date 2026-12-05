from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment


class Activity(StrEnum):
    """What Kumo guesses you're doing in a block of time."""

    WORKING = "working"
    BUILDING = "building"
    TRAINING = "training"
    PEOPLE = "people"
    STUDYING = "studying"
    CHILLING = "chilling"
    OTHER = "other"


class BlockKind(StrEnum):
    """On Kumo's own calendar: a plan it made or agreed with you, a guess, or a held time."""

    PLAN = "plan"
    GUESS = "guess"
    HOLD = "hold"


class CalendarRef(Model):
    name: str
    color: str | None
    kumo: Annotated[bool, Field(description="Kumo's own calendar, for its plans and guesses.")]


class Guess(Model):
    activity: Activity
    why: str | None


class CalendarItem(Model):
    """An event on one of your calendars, by its uid; Kumo's blocks say what kind they are."""

    uid: str
    title: str
    start: Moment
    end: Moment
    all_day: bool
    location: str | None
    calendar: CalendarRef
    block: BlockKind | None
    guess: Guess | None
    motion: str | None


class EventsRead(Model):
    events: tuple[CalendarItem, ...]


class EventEdit(Model):
    """A change from you to an event: a new title, time or place."""

    title: Annotated[str | None, Field(max_length=200)] = None
    start: Moment | None = None
    end: Moment | None = None
    location: Annotated[str | None, Field(max_length=200)] = None


class CalendarChange(Model):
    """Something on your calendars changed; fetch the days you show again."""

    id: int
    at: Moment
    kind: Literal["calendar"] = "calendar"
    op: Literal["put"] = "put"
    key: Literal["calendar"] = "calendar"
    value: Annotated[str, Field(description="The uid that changed.")]
