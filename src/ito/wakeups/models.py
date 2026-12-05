from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Day, Model, Moment
from ito.settings.models import ClockTime


class Weekday(StrEnum):
    MON = "mon"
    TUE = "tue"
    WED = "wed"
    THU = "thu"
    FRI = "fri"
    SAT = "sat"
    SUN = "sun"


weekdays = tuple(Weekday)


class Repeat(Model):
    """When a wake-up comes back, on your local clock wherever you are, and when it ends."""

    days: Annotated[
        list[Annotated[Weekday, Field(strict=False)]], Field(min_length=1, max_length=7)
    ]
    time: ClockTime
    left: Annotated[
        int | None,
        Field(
            strict=False, ge=1, description="How many more times it comes round, counting the next."
        ),
    ] = None
    until: Annotated[Day | None, Field(description="Its last day; it ends after that day.")] = None


class SourceKind(StrEnum):
    CHAT = "chat"
    MAIL = "mail"
    CALENDAR = "calendar"
    WAKE_UP = "wake_up"


class SourceMail(Model):
    account: str | None = None
    message_id: str


class WakeUpSource(Model):
    """Where a wake-up came from: your chat, a mail, a calendar event or an earlier wake-up."""

    kind: Annotated[SourceKind, Field(strict=False)]
    title: str
    mail: SourceMail | None = None
    event: Annotated[str | None, Field(description="calendar: the event's uid.")] = None


class SetBy(StrEnum):
    """Whether you asked for it, or Kumo set it itself."""

    YOU = "you"
    KUMO = "kumo"


class WakeUp(Model):
    """A time Kumo will wake and look at something, one-off or repeating.

    When it comes due Kumo looks first, then messages you, moves it or drops it, and Done says
    which. Kumo's own show in its plans on the Desk.
    """

    id: str
    at: Moment
    title: str
    what: str
    why: str
    repeat: Repeat | None
    by: SetBy
    source: WakeUpSource
    motion: str | None
    set_at: Moment


class WakeUpEdit(Model):
    """A change from you: a new time, how it repeats (or `one_off`), or new words."""

    at: Moment | None = None
    repeat: Repeat | None = None
    one_off: bool = False
    title: Annotated[str | None, Field(max_length=60)] = None
    what: str | None = None
    why: str | None = None


class WakeUpsRead(Model):
    wake_ups: tuple[WakeUp, ...]
    cursor: int


class Skipped(Model):
    """A repeating wake-up's next time was skipped: here it is at the one after, or gone."""

    wake_up: WakeUp | None


class WakeUpPut(Model):
    id: int
    at: Moment
    kind: Literal["wake_up"] = "wake_up"
    op: Literal["put"] = "put"
    key: str
    value: WakeUp


class WakeUpDelete(Model):
    id: int
    at: Moment
    kind: Literal["wake_up"] = "wake_up"
    op: Literal["delete"] = "delete"
    key: str


type WakeUpChange = Annotated[WakeUpPut | WakeUpDelete, Field(discriminator="op")]
