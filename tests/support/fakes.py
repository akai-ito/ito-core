"""Stand-ins for the world: a clock that moves only when a test says so."""

from datetime import UTC, datetime, timedelta

epoch = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, start: datetime = epoch) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, by: timedelta) -> None:
        self._now += by

    def ms(self) -> int:
        """Milliseconds since the fake epoch, for a transcript's `at`."""
        return int((self._now - epoch) / timedelta(milliseconds=1))
