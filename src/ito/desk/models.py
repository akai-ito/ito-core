import datetime as dt
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, JsonValue

from ito.calendar.models import CalendarItem
from ito.core.models import Model, Moment
from ito.places.models import Ambient
from ito.understanding.models import Track
from ito.wakeups.models import WakeUp


class DoneMail(Model):
    account: str
    message_id: str
    sender: str | None = None
    subject: str | None = None


class DoneEntry(Model):
    """Something Kumo did without you, with why, for your Done list.

    Quiet ones are Kumo's own housekeeping, shown only when you look. `undo` says whether Undo
    still works; `wrong_at` is when you said it was wrong.
    """

    id: str
    at: Moment
    text: str
    reason: str | None
    quiet: bool
    undo: bool
    undone_at: Moment | None
    wrong_at: Moment | None
    mail: DoneMail | None
    event: Annotated[str | None, Field(description="The calendar event's uid.")]
    motion: str | None
    track: str | None
    dream: str | None


class NewDone(Model):
    text: str
    reason: str | None = None
    quiet: bool = False
    undo: dict[str, JsonValue] | None = None
    mail: DoneMail | None = None
    event: str | None = None
    motion: str | None = None
    track: str | None = None
    dream: str | None = None


class CardKind(StrEnum):
    """What a card on your Desk asks. Apps show the title of a kind they don't know."""

    DRAFT = "draft"
    INVITE = "invite"
    TIMES = "times"
    QUESTION = "question"
    OFFER = "offer"
    COMMIT = "commit"


class CardState(StrEnum):
    """Waiting on you, or being acted on with your answer."""

    WAITING = "waiting"
    WORKING = "working"


class CardOption(Model):
    label: Annotated[str, Field(min_length=1, max_length=60)]
    acts: Annotated[bool, Field(description="Choosing it makes Kumo act at once.")] = False


class Slot(Model):
    start: Moment
    end: Moment
    note: str | None = None


class CardAnswer(Model):
    """Your answer to a card: one of its options, the times that are clear, or words."""

    option: str | None = None
    slots: list[Annotated[int, Field(strict=False, ge=0)]] | None = None
    text: Annotated[str | None, Field(max_length=2_000)] = None


class Card(Model):
    """Something waiting on you on your Desk: a draft, an invite, times, a question or an offer."""

    id: str
    kind: CardKind
    at: Moment
    until: Annotated[Moment | None, Field(description="It leaves by itself then.")]
    changed_at: Moment | None
    title: str
    options: tuple[CardOption, ...]
    allows_text: bool
    state: CardState
    answer: CardAnswer | None
    motion: str | None
    text: Annotated[str | None, Field(description="question and offer: what Kumo asks or offers.")]
    purpose: Annotated[str | None, Field(description="times: what the times are for.")]
    slots: tuple[Slot, ...]
    detail: Annotated[
        dict[str, JsonValue] | None,
        Field(description="draft, invite and commit: what the card is about, by kind."),
    ]


class NewCard(Model):
    kind: CardKind
    title: Annotated[str, Field(min_length=1, max_length=120)]
    options: tuple[CardOption, ...] = ()
    allows_text: bool = False
    until: Moment | None = None
    motion: str | None = None
    text: str | None = None
    purpose: str | None = None
    slots: tuple[Slot, ...] = ()
    detail: dict[str, JsonValue] | None = None


class DeskLine(Model):
    """Kumo's line at the top of your Desk, with its mood. It never notifies."""

    text: str
    mood: str
    at: Moment


class DonePage(Model):
    entries: tuple[DoneEntry, ...]
    more: bool
    cursor: int


class Wrong(Model):
    text: Annotated[
        str | None, Field(max_length=2_000, description="What was wrong, if you say.")
    ] = None


class DoneChange(Model):
    id: int
    at: Moment
    kind: Literal["done"] = "done"
    op: Literal["put"] = "put"
    key: str
    value: DoneEntry


class CardPut(Model):
    id: int
    at: Moment
    kind: Literal["card"] = "card"
    op: Literal["put"] = "put"
    key: str
    value: Card


class CardDelete(Model):
    id: int
    at: Moment
    kind: Literal["card"] = "card"
    op: Literal["delete"] = "delete"
    key: str


type CardChange = Annotated[CardPut | CardDelete, Field(discriminator="op")]


class DeskLineChange(Model):
    id: int
    at: Moment
    kind: Literal["desk_line"] = "desk_line"
    op: Literal["put"] = "put"
    key: Literal["desk_line"] = "desk_line"
    value: DeskLine | None


class DeskRead(Model):
    """Your Desk: Kumo's line, its plans, what waits on you, and how much it handled today."""

    line: DeskLine | None
    plans: tuple[WakeUp, ...]
    waiting: tuple[Card, ...]
    handled: int
    coming_up: Annotated[
        tuple[CalendarItem, ...], Field(description="The next day on your calendars.")
    ] = ()
    ambient: Annotated[
        Ambient | None, Field(description="The weather where you are, while it's known.")
    ] = None
    cursor: int


class KumoWork(Model):
    """Kumo's work for a day: what it handled, and the mail it read and cleared, newest first.

    With the areas it's learning, for "47 in: 3 need you, 6 handled, 38 cleared". What needs you
    is the Desk's `waiting`.
    """

    day: dt.date
    handled: tuple[DoneEntry, ...]
    cleared: tuple[DoneEntry, ...]
    tracks: tuple[Track, ...]
    cursor: int


class DoneDay(Model):
    """One day of Kumo's work, newest first."""

    day: dt.date
    entries: tuple[DoneEntry, ...]
    cursor: int
