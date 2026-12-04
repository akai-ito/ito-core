from datetime import UTC, datetime
from typing import override

from sqlalchemy import Dialect, String
from sqlalchemy.types import TypeDecorator


# Why: SQLite has no date-time type, and SQLAlchemy's DateTime drops the zone there; UTC text
# keeps it and sorts in time order.
class UtcDateTime(TypeDecorator[datetime]):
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
