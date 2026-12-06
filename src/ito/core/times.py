from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def local(at: datetime, zone: str) -> datetime:
    return at.astimezone(ZoneInfo(zone))


def at_local(day: date, clock: time, zone: str) -> datetime:
    # Why: zoneinfo settles a time skipped or repeated by a change of clock, as a wall clock would.
    return datetime.combine(day, clock, tzinfo=ZoneInfo(zone)).astimezone(UTC)


def start_of_day(at: datetime, zone: str) -> datetime:
    return at_local(local(at, zone).date(), time(0, 0), zone)


def day_bounds(day: date, zone: str) -> tuple[datetime, datetime]:
    return at_local(day, time(0, 0), zone), at_local(day + timedelta(days=1), time(0, 0), zone)


def spoken(at: datetime, zone: str) -> str:
    shown = local(at, zone)
    return f"{shown:%A} {shown.day} {shown:%B}, {shown:%H:%M}"


def when(at: datetime, zone: str) -> str:
    shown = local(at, zone)
    return f"{shown:%a} {shown.day} {shown:%b}, {shown:%H:%M}"


def short_when(at: datetime, now: datetime, zone: str) -> str:
    shown, today = local(at, zone), local(now, zone)
    if shown.date() == today.date():
        return f"{shown:%H:%M}"
    return when(at, zone)


def next_at_clock(after: datetime, clock: time, zone: str) -> datetime:
    day = local(after, zone).date()
    today = at_local(day, clock, zone)
    return today if today > after else at_local(day + timedelta(days=1), clock, zone)
