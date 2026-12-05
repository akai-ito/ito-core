from enum import StrEnum
from functools import cache
from typing import Annotated, Literal
from zoneinfo import available_timezones

from pydantic import AfterValidator, Field

from ito.core.models import Model, Moment
from ito.engine.events import Effort


@cache
def _zones() -> frozenset[str]:
    return frozenset(available_timezones())


def _known_zone(name: str) -> str:
    if name not in _zones():
        message = f"{name} isn't a time zone name, such as Europe/London"
        raise ValueError(message)
    return name


type TimeZoneName = Annotated[
    str,
    AfterValidator(_known_zone),
    Field(
        description="An IANA time zone name.",
        examples=["Europe/London", "Asia/Kolkata"],
        json_schema_extra={"format": "iana-time-zone"},
    ),
]

type ClockTime = Annotated[
    str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="HH:MM on your local clock.")
]


class Level(StrEnum):
    """How a kind of notification reaches you: not at all, as usual, or time-sensitive.

    Time-sensitive breaks through Focus. At `normal`, Kumo may still mark a message urgent.
    """

    OFF = "off"
    NORMAL = "normal"
    URGENT = "urgent"


# Why: FastAPI validates a body after parsing its JSON, where strict mode refuses an enum's string.
type LevelField = Annotated[Level, Field(strict=False)]


class Notifications(Model):
    """How each kind of notification reaches your phone."""

    messages: Annotated[LevelField, Field(description="Kumo's replies and messages.")] = (
        Level.NORMAL
    )
    mail_sent: Annotated[LevelField, Field(description="Mail Kumo sends for you.")] = Level.NORMAL
    asks: Annotated[LevelField, Field(description="Kumo asking you something.")] = Level.NORMAL
    dream: Annotated[LevelField, Field(description="Last night's dream.")] = Level.NORMAL
    issues: Annotated[LevelField, Field(description="Something's wrong.")] = Level.NORMAL


class Compaction(Model):
    """Whether Kumo may compact a long conversation, and from how many tokens it must."""

    allowed: bool = True
    limit: Annotated[
        int | None,
        Field(
            strict=False,
            ge=20_000,
            le=2_000_000,
            description="Compact at this many tokens; left out, the engine's own threshold.",
        ),
    ] = None


class Settings(Model):
    """What you've told Ito: who its lead is, where you live, and how Kumo works and reaches you."""

    lead_name: Annotated[str, Field(min_length=1, max_length=40, examples=["Kumo"])] = "Kumo"
    time_zone: TimeZoneName = "UTC"
    model: Annotated[str | None, Field(description="Left out, the engine's default model.")] = None
    # Why: FastAPI validates a body after parsing its JSON, where strict mode refuses the
    # enum's string.
    effort: Annotated[Effort | None, Field(strict=False)] = None
    notifications: Notifications = Notifications()
    auto_send: Annotated[
        bool,
        Field(
            description="Kumo may send low-stakes mail for you, each after two minutes to undo. "
            "Apps ask for Face ID before changing it."
        ),
    ] = False
    compaction: Compaction = Compaction()
    dream_at: Annotated[ClockTime, Field(description="When Kumo dreams each night.")] = "04:00"


class SettingsRead(Model):
    settings: Settings
    cursor: Annotated[int, Field(description="Resume the change feed from here.")]


class SettingsChange(Model):
    """Your settings changed; `value` is what they are now."""

    id: int
    at: Moment
    kind: Literal["settings"] = "settings"
    op: Literal["put"] = "put"
    key: Literal["settings"] = "settings"
    value: Settings
