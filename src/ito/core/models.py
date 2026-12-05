import datetime as dt
import re
from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, PlainSerializer


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _instant(value: object) -> object:
    # Why: strict models take a datetime only as one, so text from a request body is read here,
    # and only as an ISO time with its offset: never a bare number or a time with no zone.
    if not isinstance(value, str):
        return value
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        message = f"{value} isn't a time, such as 2026-12-04T09:00:00Z"
        raise ValueError(message) from None
    if parsed.tzinfo is None:
        message = f"{value} needs its offset, such as Z or +01:00"
        raise ValueError(message)
    return parsed


def _day(value: object) -> object:
    if not isinstance(value, str):
        return value
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        message = f"{value} isn't a day, such as 2026-12-04"
        raise ValueError(message)
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        message = f"{value} isn't a day, such as 2026-12-04"
        raise ValueError(message) from None


# Why: one wire format for every time, UTC with milliseconds as stored, so apps parse one shape.
type Moment = Annotated[
    datetime,
    BeforeValidator(_instant),
    PlainSerializer(_iso, return_type=str, when_used="json"),
]

type Day = Annotated[dt.date, BeforeValidator(_day)]


class Model(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        strict=True,
        extra="ignore",
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )
