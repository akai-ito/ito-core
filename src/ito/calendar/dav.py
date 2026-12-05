from http import HTTPStatus
from typing import Literal
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

import httpx

from ito.core.models import Model

deadline = 20.0
_ns = {
    "d": "DAV:",
    "c": "urn:ietf:params:xml:ns:caldav",
    "card": "urn:ietf:params:xml:ns:carddav",
    "a": "http://apple.com/ns/ical/",
}


class DavError(Exception):
    def __init__(self, reason: str, *, auth: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.auth = auth


class Collection(Model):
    href: str
    name: str
    color: str | None


class Resource(Model):
    href: str
    etag: str | None
    data: str


def _propfind(*props: str) -> str:
    inner = "".join(props)
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" '
        'xmlns:card="urn:ietf:params:xml:ns:carddav" '
        f'xmlns:a="http://apple.com/ns/ical/"><d:prop>{inner}</d:prop></d:propfind>'
    )


# Why: CalDAV is WebDAV with a few XML reports; httpx speaks it directly, async, with deadlines.
class Dav:
    def __init__(self, base: str, username: str, password: str, *, cards: bool = False) -> None:
        self._base = base
        self._cards = cards
        self._client = httpx.AsyncClient(
            auth=(username, password), timeout=deadline, follow_redirects=True
        )
        self._home: str | None = None

    async def _request(
        self, method: str, url: str, body: str | None = None, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        sent = {"Content-Type": "application/xml; charset=utf-8"} | (headers or {})
        try:
            answer = await self._client.request(method, url, content=body, headers=sent)
        except httpx.HTTPError as failed:
            message = f"The calendar server couldn't be reached: {failed}"
            raise DavError(message) from None
        if answer.status_code in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
            message = "The calendar server refused the sign-in."
            raise DavError(message, auth=True)
        return answer

    async def _href(self, url: str, tag: str) -> str:
        answer = await self._request("PROPFIND", url, _propfind(f"<{tag}/>"), {"Depth": "0"})
        found = None
        if not answer.is_error:
            found = ET.fromstring(answer.content).findtext(f".//{tag}/d:href", None, _ns)
        if not found:
            message = f"The calendar server didn't say where things are ({answer.status_code})."
            raise DavError(message)
        return urljoin(str(answer.url), found.strip())

    async def home(self) -> str:
        if self._home is None:
            principal = await self._href(self._base, "d:current-user-principal")
            kind = "card:addressbook-home-set" if self._cards else "c:calendar-home-set"
            self._home = await self._href(principal, kind)
        return self._home

    async def collections(self) -> list[Collection]:
        home = await self.home()
        body = _propfind("<d:resourcetype/>", "<d:displayname/>", "<a:calendar-color/>")
        answer = await self._request("PROPFIND", home, body, {"Depth": "1"})
        found: list[Collection] = []
        for response in ET.fromstring(answer.content).findall("d:response", _ns):
            kinds = response.find(".//d:resourcetype", _ns)
            wanted = "card:addressbook" if self._cards else "c:calendar"
            if kinds is None or kinds.find(wanted, _ns) is None:
                continue
            href = urljoin(home, (response.findtext("d:href", "", _ns) or "").strip())
            name = (
                response.findtext(".//d:displayname", "", _ns)
                or href.rstrip("/").rsplit("/", 1)[-1]
            )
            color = response.findtext(".//a:calendar-color", None, _ns)
            found.append(Collection(href=href, name=name, color=color))
        return found

    async def make(self, name: str, slug: str) -> Collection:
        home = await self.home()
        href = urljoin(home, f"{slug}/")
        body = (
            '<?xml version="1.0" encoding="utf-8"?><c:mkcalendar xmlns:d="DAV:" '
            'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>'
            f"<d:displayname>{name}</d:displayname></d:prop></d:set></c:mkcalendar>"
        )
        answer = await self._request("MKCALENDAR", href, body)
        if answer.is_error and answer.status_code != HTTPStatus.METHOD_NOT_ALLOWED:
            message = f"The calendar {name} couldn't be made ({answer.status_code})."
            raise DavError(message)
        return Collection(href=href, name=name, color=None)

    async def report(self, href: str, body: str) -> list[Resource]:
        answer = await self._request("REPORT", href, body, {"Depth": "1"})
        if answer.is_error:
            message = f"The calendar server didn't answer the search ({answer.status_code})."
            raise DavError(message)
        found: list[Resource] = []
        for response in ET.fromstring(answer.content).findall("d:response", _ns):
            data = response.findtext(
                ".//card:address-data" if self._cards else ".//c:calendar-data", None, _ns
            )
            if data is None:
                continue
            found.append(
                Resource(
                    href=urljoin(href, (response.findtext("d:href", "", _ns) or "").strip()),
                    etag=response.findtext(".//d:getetag", None, _ns),
                    data=data,
                )
            )
        return found

    async def put(self, href: str, data: str, etag: str | None) -> str | None:
        kind = "text/vcard" if self._cards else "text/calendar"
        headers = {"Content-Type": f"{kind}; charset=utf-8"}
        headers |= {"If-Match": etag} if etag else {"If-None-Match": "*"}
        answer = await self._request("PUT", href, data, headers)
        if answer.status_code == HTTPStatus.PRECONDITION_FAILED:
            message = "It changed on the calendar meanwhile: read it again."
            raise DavError(message)
        if answer.is_error:
            message = f"The server didn't keep it ({answer.status_code})."
            raise DavError(message)
        return answer.headers.get("ETag")

    async def delete(self, href: str, etag: str | None) -> None:
        answer = await self._request("DELETE", href, None, {"If-Match": etag} if etag else {})
        if answer.is_error and answer.status_code != HTTPStatus.NOT_FOUND:
            message = f"The calendar didn't remove it ({answer.status_code})."
            raise DavError(message)

    async def close(self) -> None:
        await self._client.aclose()


def range_query(start: str, end: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?><c:calendar-query xmlns:d="DAV:" '
        'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/><c:calendar-data>'
        f'<c:expand start="{start}" end="{end}"/></c:calendar-data></d:prop><c:filter>'
        '<c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
        f'<c:time-range start="{start}" end="{end}"/></c:comp-filter></c:comp-filter>'
        "</c:filter></c:calendar-query>"
    )


def uid_query(uid: str) -> str:
    safe = uid.replace("&", "&amp;").replace("<", "&lt;")
    return (
        '<?xml version="1.0" encoding="utf-8"?><c:calendar-query xmlns:d="DAV:" '
        'xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/><c:calendar-data/>'
        '</d:prop><c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
        f'<c:prop-filter name="UID"><c:text-match collation="i;octet">{safe}</c:text-match>'
        "</c:prop-filter></c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"
    )


type DavKind = Literal["calendar", "cards"]


def make_dav(base: str, username: str, password: str, kind: DavKind) -> Dav:
    return Dav(base, username, password, cards=kind == "cards")


def cards_query() -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?><card:addressbook-query xmlns:d="DAV:" '
        'xmlns:card="urn:ietf:params:xml:ns:carddav"><d:prop><d:getetag/><card:address-data/>'
        "</d:prop></card:addressbook-query>"
    )
