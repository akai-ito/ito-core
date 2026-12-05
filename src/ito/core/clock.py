import asyncio
from datetime import UTC, datetime
from typing import Protocol

# Why: a long sleep wakes now and then to look at the clock again, so a laptop waking from sleep
# or a clock being set doesn't leave a timer hours late.
longest_sleep = 60.0


class Clock(Protocol):
    def now(self) -> datetime: ...

    async def sleep_until(self, at: datetime) -> None: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    async def sleep_until(self, at: datetime) -> None:
        while (left := (at - self.now()).total_seconds()) > 0:
            await asyncio.sleep(min(left, longest_sleep))
