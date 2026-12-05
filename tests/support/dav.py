"""A stand-in for iCloud's calendar server: CalDAV over HTTP, calendars and events in memory."""

import hashlib
import re
from datetime import UTC, datetime

from icalendar import Calendar
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

_head = (
    '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
)


def _multi(*parts: str) -> Response:
    return Response(_head + "".join(parts) + "</d:multistatus>", 207, media_type="application/xml")


def _stamp(text: str) -> datetime:
    return datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


class FakeDav:
    def __init__(self) -> None:
        self.calendars: dict[str, str] = {"home": "Home"}
        self.events: dict[str, dict[str, tuple[str, str]]] = {"home": {}}
        self.cards: dict[str, tuple[str, str]] = {}
        self.app = Starlette(
            routes=[
                Route(
                    "/{path:path}",
                    self._handle,
                    methods=["PROPFIND", "REPORT", "MKCALENDAR", "PUT", "GET", "DELETE"],
                )
            ]
        )

    def add(self, calendar: str, name: str, ics: str) -> None:
        self.events.setdefault(calendar, {})[name] = (ics, hashlib.sha256(ics.encode()).hexdigest())

    def add_card(self, name: str, text: str) -> None:
        self.cards[name] = (text, hashlib.sha256(text.encode()).hexdigest())

    async def _handle(self, request: Request) -> Response:
        path = "/" + request.path_params["path"]
        body = (await request.body()).decode()
        parts = [p for p in path.split("/") if p]
        match request.method, parts:
            case "PROPFIND", []:
                return _multi(
                    "<d:response><d:href>/</d:href><d:propstat><d:prop><d:current-user-principal><d:href>/principal/</d:href></d:current-user-principal></d:prop></d:propstat></d:response>"
                )
            case "PROPFIND", ["principal"] if "addressbook-home-set" in body:
                return _multi(
                    '<d:response><d:href>/principal/</d:href><d:propstat><d:prop><card:addressbook-home-set xmlns:card="urn:ietf:params:xml:ns:carddav"><d:href>/books/</d:href></card:addressbook-home-set></d:prop></d:propstat></d:response>'
                )
            case "PROPFIND", ["books"]:
                return _multi(
                    '<d:response><d:href>/books/card/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/><card:addressbook xmlns:card="urn:ietf:params:xml:ns:carddav"/></d:resourcetype><d:displayname>Contacts</d:displayname></d:prop></d:propstat></d:response>'
                )
            case "REPORT", ["books", "card"]:
                return _multi(
                    *(
                        f'<d:response><d:href>/books/card/{name}</d:href><d:propstat><d:prop><d:getetag>{etag}</d:getetag><card:address-data xmlns:card="urn:ietf:params:xml:ns:carddav">{text.replace("&", "&amp;").replace("<", "&lt;")}</card:address-data></d:prop></d:propstat></d:response>'
                        for name, (text, etag) in self.cards.items()
                    )
                )
            case "PUT", ["books", "card", name]:
                if (etag := request.headers.get("If-Match")) and self.cards.get(name, ("", ""))[
                    1
                ] != etag:
                    return Response(status_code=412)
                self.add_card(name, body)
                return Response(status_code=201)
            case "DELETE", ["books", "card", name]:
                self.cards.pop(name, None)
                return Response(status_code=204)
            case "PROPFIND", ["principal"]:
                return _multi(
                    "<d:response><d:href>/principal/</d:href><d:propstat><d:prop><c:calendar-home-set><d:href>/calendars/</d:href></c:calendar-home-set></d:prop></d:propstat></d:response>"
                )
            case "PROPFIND", ["calendars"]:
                listed = "".join(
                    f"<d:response><d:href>/calendars/{slug}/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/><c:calendar/></d:resourcetype><d:displayname>{name}</d:displayname></d:prop></d:propstat></d:response>"
                    for slug, name in self.calendars.items()
                )
                return _multi(listed)
            case "MKCALENDAR", ["calendars", slug]:
                found = re.search(r"<d:displayname>([^<]*)</d:displayname>", body)
                self.calendars[slug] = found.group(1) if found else slug
                self.events.setdefault(slug, {})
                return Response(status_code=201)
            case "REPORT", ["calendars", slug]:
                return _multi(*self._report(slug, body))
            case "PUT", ["calendars", slug, name]:
                stored = self.events.setdefault(slug, {})
                if request.headers.get("If-None-Match") == "*" and name in stored:
                    return Response(status_code=412)
                if (etag := request.headers.get("If-Match")) and stored.get(name, ("", ""))[
                    1
                ] != etag:
                    return Response(status_code=412)
                self.add(slug, name, body)
                return Response(status_code=201)
            case "DELETE", ["calendars", slug, name]:
                self.events.get(slug, {}).pop(name, None)
                return Response(status_code=204)
            case _:
                return Response(status_code=404)

    def _report(self, slug: str, body: str) -> list[str]:
        uid = re.search(r"<c:text-match[^>]*>([^<]*)</c:text-match>", body)
        span = re.search(r'<c:time-range start="(\w+)" end="(\w+)"', body)
        found: list[str] = []
        for name, (ics, etag) in self.events.get(slug, {}).items():
            calendar = Calendar.from_ical(ics)
            for event in calendar.walk("VEVENT"):
                if uid is not None and str(event.get("UID")) != uid.group(1):
                    continue
                if span is not None:
                    start = event.decoded("DTSTART")
                    end = event.decoded("DTEND")
                    if not (start < _stamp(span.group(2)) and end > _stamp(span.group(1))):
                        continue
                escaped = ics.replace("&", "&amp;").replace("<", "&lt;")
                found.append(
                    f"<d:response><d:href>/calendars/{slug}/{name}</d:href><d:propstat><d:prop>"
                    f"<d:getetag>{etag}</d:getetag><c:calendar-data>{escaped}</c:calendar-data>"
                    "</d:prop></d:propstat></d:response>"
                )
        return found
