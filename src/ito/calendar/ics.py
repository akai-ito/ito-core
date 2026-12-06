from typing import Protocol, cast

from icalendar import Calendar, Component, Event


class _Typed(Protocol):
    def walk(self, name: str) -> list[Component]: ...

    def add(self, name: str, value: object) -> None: ...


def events_of(data: str | bytes) -> tuple[Calendar, list[Event]]:
    calendar = Calendar.from_ical(data)
    found = [e for e in cast("_Typed", calendar).walk("VEVENT") if isinstance(e, Event)]
    return calendar, found


def put(component: Component, key: str, value: object) -> None:
    component.pop(key, None)
    cast("_Typed", component).add(key, value)


def new_calendar(events: list[Event]) -> Calendar:
    calendar = Calendar()
    put(calendar, "PRODID", "-//Ito//Kumo//EN")
    put(calendar, "VERSION", "2.0")
    for event in events:
        calendar.add_component(event)
    return calendar
