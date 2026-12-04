"""Column types SQLite doesn't have built in."""

from datetime import UTC, datetime
from typing import override

from sqlalchemy import Dialect, String
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator[datetime]):
    """A moment, stored as UTC ISO 8601 text with milliseconds ("2026-12-04T09:12:00.000Z").

    Text sorts in time order and reads plainly in the database; values must be timezone-aware.
    """

    impl = String
    cache_ok = True

    @override
    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> str | None:
        if value is None:
            return None
        if value.tzinfo is None:
            message = "a stored time must be timezone-aware"
            raise ValueError(message)
        return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    @override
    def process_result_value(self, value: str | None, dialect: Dialect) -> datetime | None:
        return None if value is None else datetime.fromisoformat(value)
