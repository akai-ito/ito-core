import datetime as dt
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment


class Trigger(StrEnum):
    SCHEDULED = "scheduled"
    MANUAL = "manual"


class LineGroup(StrEnum):
    """What a line of the dream is: tomorrow planned, memory tidied, noticed, or saved for you."""

    PLANNED = "planned"
    TIDIED = "tidied"
    NOTICED = "noticed"
    SAVED = "saved"


class StepGroup(StrEnum):
    GATHERING = "gathering"
    TIDYING = "tidying"
    PLANNING = "planning"
    JOURNAL = "journal"


class DreamStep(Model):
    """What Kumo was doing at a moment of its dream, for the app to weave while it dreams."""

    at: Moment
    group: StepGroup
    text: str


class DreamLine(Model):
    """One line of the dream's record, pointing at what it changed, so you can open it."""

    group: LineGroup
    text: str
    page: str | None = None
    wake_up: str | None = None
    event: str | None = None
    message: str | None = None
    done: Annotated[
        str | None, Field(description="The Done entry its change made, to undo or call wrong.")
    ] = None
    undo: Annotated[bool, Field(description="Whether that change can still be taken back.")] = False
    undone: Annotated[bool, Field(description="Whether it was taken back.")] = False


class Dream(Model):
    """Kumo's nightly look back: a headline, a few lines, and its steps while it dreamt."""

    id: str
    day: Annotated[dt.date, Field(description="The night it was, as the day before it.")]
    trigger: Trigger
    started_at: Moment
    ended_at: Moment | None
    headline: str | None
    lines: tuple[DreamLine, ...]
    steps: tuple[DreamStep, ...]
    failed: str | None
    seen_at: Moment | None


class DreamRead(Model):
    dream: Dream | None
    cursor: int


class DreamChange(Model):
    id: int
    at: Moment
    kind: Literal["dream"] = "dream"
    op: Literal["put"] = "put"
    key: str
    value: Dream
