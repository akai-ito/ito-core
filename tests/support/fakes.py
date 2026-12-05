"""Stand-ins for the world: a clock that moves only when a test says so."""

import asyncio
from datetime import UTC, datetime, timedelta

epoch = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, start: datetime = epoch) -> None:
        self._now = start
        self._moved: set[asyncio.Event] = set()

    def now(self) -> datetime:
        return self._now

    def advance(self, by: timedelta) -> None:
        self._now += by
        for moved in self._moved:
            moved.set()

    async def sleep_until(self, at: datetime) -> None:
        moved = asyncio.Event()
        self._moved.add(moved)
        try:
            while self._now < at:
                await moved.wait()
                moved.clear()
        finally:
            self._moved.discard(moved)

    def ms(self) -> int:
        """Milliseconds since the fake epoch, for a transcript's `at`."""
        return int((self._now - epoch) / timedelta(milliseconds=1))


class SequentialIds:
    """Ids that come out the same every run: t_1, m_1, m_2 and so on."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}

    def new(self, prefix: str) -> str:
        self._counts[prefix] = self._counts.get(prefix, 0) + 1
        return f"{prefix}_{self._counts[prefix]}"
