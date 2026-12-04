"""Settings as they cross the wire."""

from datetime import datetime
from functools import cache
from typing import Annotated, Literal
from zoneinfo import available_timezones

from pydantic import AfterValidator, Field

from ito.core.models import Model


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


class Settings(Model):
    """What you've told Ito: the name its lead goes by, and the time zone you live in."""

    lead_name: Annotated[str, Field(min_length=1, max_length=40, examples=["Kumo"])] = "Kumo"
    time_zone: TimeZoneName = "UTC"


class SettingsRead(Model):
    settings: Settings
    cursor: Annotated[int, Field(description="Resume the change feed from here.")]


class SettingsChange(Model):
    """Your settings changed; `value` is what they are now."""

    id: int
    at: datetime
    kind: Literal["settings"] = "settings"
    op: Literal["put"] = "put"
    key: Literal["settings"] = "settings"
    value: Settings
