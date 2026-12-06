import contextlib
import datetime as dt
import logging
import re
from collections.abc import Callable
from enum import StrEnum
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Query, Request
from pydantic import Field, JsonValue

from ito.calendar.models import CalendarItem
from ito.conversation import store as conversation_store
from ito.conversation.models import Role
from ito.core import prompts, times
from ito.core.models import Model, Moment
from ito.core.problems import ItoError
from ito.dream.dream import notes_since as dream_notes_since
from ito.http.auth import Authorized
from ito.http.params import DayText, parse_day
from ito.http.problems import problems
from ito.kumo.services import Kumo
from ito.life.lines import one_line
from ito.made.models import Made
from ito.memory import store as memory_store
from ito.memory.models import Chapter, Learnt, PageRef
from ito.memory.pages import Shelf
from ito.motion import store as motion_store
from ito.motion.models import Motion
from ito.people.people import (
    ComingUp,
    PersonMoment,
    PersonPage,
    PersonSummary,
    SharedPlace,
    TimeTogether,
)
from ito.places.models import (
    CompanionNext,
    DayThread,
    Place,
    PlaceCompanion,
    PlaceMoment,
    PlacePage,
    Trip,
)
from ito.understanding.models import QuestionState, Track
from ito.understanding.understanding import read as read_understanding

log = logging.getLogger(__name__)
# Why: a search says something when it has a character Python doesn't strip as space, written
# out so the spec, Pydantic's regex and Python agree.
_says_something = (
    r"[^\t\n\v\f\r \x1c-\x1f\x85\xa0\u1680"
    r"\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]"
)
router = APIRouter(prefix="/v1/life", tags=["life"], dependencies=[Authorized])
# Why: a year, with a leap day; up to a month each day has its thread of places, and up to two
# months each week has Kumo's line.
longest_range = 366
threads_up_to = 31
week_days = 7
weeks_up_to = 62
places_told = 8
most_helping = 5
most_tastes = 8
topic_chars = 800
coming_for = dt.timedelta(days=14)
moment_chars = 200
lines_told = 5
most_companions = 6
most_moments = 10
most_coming = 5
together_for = dt.timedelta(days=90)
found_most = 5
excerpt_chars = 240


class LifeDay(Model):
    """One day of your life: the journal's line, and its thread of places for up to a month."""

    day: dt.date
    gist: str | None
    journal: str | None
    places: int | None
    thread: DayThread | None


class LifeWeek(Model):
    """A week of a month, Monday to Sunday cut to the range, with Kumo's line."""

    start: dt.date
    end: dt.date
    line: str | None


class LifeDays(Model):
    """A week, month or year: its days newest first, and Kumo's line for it.

    `weeks` for a range of 8 to 62 days, newest first; the `chapters` it overlaps, earliest
    first; its `trips`. Kumo's lines are written on the quick model and kept until what they're
    written from changes; a line absent is one Kumo hasn't written (yet), never one made up.
    """

    start: dt.date
    end: dt.date
    line: str | None
    days: tuple[LifeDay, ...]
    weeks: tuple[LifeWeek, ...]
    chapters: tuple[Chapter, ...]
    trips: tuple[Trip, ...]


class SearchDay(Model):
    """A day the search found, to open in Days: from its journal page or a note about it."""

    day: dt.date
    gist: str | None
    journal: str | None
    excerpt: Annotated[str, Field(description="What it says that matched.")]


class SearchMessage(Model):
    """A message the search found; open it at its position in its thread."""

    message: str
    thread: str
    position: int
    at: Moment
    yours: bool
    excerpt: Annotated[str, Field(description="Its words, up to 240 characters.")]


class LifeSearch(Model):
    """What your life holds about something.

    Kumo's answer first, then Kumo's memory and past chat, places, people and what's going on,
    with the days, pages Kumo made and messages that say it, at most five each.
    """

    query: str
    answer: str | None
    found: str
    places: tuple[Place, ...]
    people: tuple[PersonSummary, ...]
    going_on: tuple[Motion, ...]
    days: tuple[SearchDay, ...] = ()
    made: tuple[Made, ...] = ()
    messages: tuple[SearchMessage, ...] = ()


class GoingOnGroup(StrEnum):
    """Matters, projects (and trips), or goals (training, learning); unknown ones are matters."""

    MATTERS = "matters"
    PROJECTS = "projects"
    GOALS = "goals"


class GoingOnMark(Model):
    at: Moment
    note: str | None


class GoingOnStep(Model):
    title: str
    status: Literal["done", "doing", "planned"]


class GoingOnNext(Model):
    text: str
    at: Annotated[str | None, Field(description="Local time or a day, if it has one.")]


class GoingOnThread(Model):
    """Something going on, as a thread beside time: a thing in motion, its page, or both."""

    id: Annotated[str, Field(description="motion:<id>, or else the page's address.")]
    group: GoingOnGroup
    title: str
    status: Annotated[str | None, Field(description="Where it stands, short.")]
    line: Annotated[str | None, Field(description="Kumo's line on it, from its page.")]
    began: dt.date
    ends: Annotated[dt.date | None, Field(description="A goal's end or a trip's last day.")]
    marks: Annotated[
        tuple[GoingOnMark, ...],
        Field(description="Its changes of the last 120 days, oldest first."),
    ]
    steps: tuple[GoingOnStep, ...]
    next: GoingOnNext | None
    working: Annotated[bool, Field(description="Kumo is working on it right now.")]
    motion: str | None
    kind: str | None
    salience: str | None
    page: Annotated[str | None, Field(description="Its page on the projects or goals shelf.")]


class GoingOn(Model):
    """What's in motion in your life now, loudest first, and the same as threads beside time."""

    things: tuple[Motion, ...]
    threads: tuple[GoingOnThread, ...] = ()


class Short(Model):
    """A short version of one of Kumo's pages, with the page it comes from."""

    text: str
    address: str


class ShortLines(Model):
    """How to help you, in a few short lines, with its page."""

    lines: tuple[str, ...]
    address: str


class AboutYou(Model):
    """What Kumo knows about you, short.

    Your Portrait and How to help you, short; your tastes, from the topic pages; what it learnt
    lately; and how getting to know you goes.

    The short versions are written on the quick model and kept until the pages change; one that's
    absent is one Kumo hasn't written (yet).
    """

    portrait: Short | None
    helping: ShortLines | None
    tastes: tuple[Short, ...]
    learnt: tuple[Learnt, ...]
    tracks: tuple[Track, ...]
    to_ask: int


class _Written(Model):
    line: str | None
    weeks: dict[str, str]


_days_schema: dict[str, JsonValue] = {
    "type": "object",
    "properties": {
        "line": {"type": "string"},
        "weeks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"from": {"type": "string"}, "line": {"type": "string"}},
                "required": ["from", "line"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["line", "weeks"],
    "additionalProperties": False,
}

line_schema: dict[str, JsonValue] = {
    "type": "object",
    "properties": {"line": {"type": "string"}},
    "required": ["line"],
    "additionalProperties": False,
}

_short_schema: dict[str, JsonValue] = {
    "type": "object",
    "properties": {
        "portrait": {"type": "string"},
        "helping": {"type": "array", "items": {"type": "string"}},
        "tastes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"taste": {"type": "string"}, "page": {"type": "string"}},
                "required": ["taste", "page"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["portrait", "helping", "tastes"],
    "additionalProperties": False,
}


def _field(answer: JsonValue, key: str) -> JsonValue:
    return answer.get(key) if isinstance(answer, dict) else None


def _items(value: JsonValue) -> list[JsonValue]:
    return value if isinstance(value, list) else []


def _written(answer: JsonValue) -> _Written | None:
    weeks: dict[str, str] = {}
    for week in _items(_field(answer, "weeks")):
        text, start = one_line(_field(week, "line")), _field(week, "from")
        if text and isinstance(start, str):
            weeks[start] = text
    line = one_line(_field(answer, "line"))
    return _Written(line=line or None, weeks=weeks) if line or weeks else None


def read_line(answer: JsonValue) -> str | None:
    return one_line(_field(answer, "line")) or None


def _kumo(request: Request) -> Kumo:
    return cast("Kumo", request.app.state.kumo)


def _scale(span: int) -> str:
    return "week" if span <= week_days else "month" if span <= weeks_up_to else "year"


def _weekday(day: dt.date) -> str:
    return f"{day:%a} {day.day} {day:%b}"


def place_name(place: Place) -> str:
    return place.name or place.apple_name or f"somewhere ({place.kind})"


def _weeks(first: dt.date, last: dt.date, span: int) -> list[LifeWeek]:
    if span <= week_days or span > weeks_up_to or last < first:
        return []
    found: list[LifeWeek] = []
    monday = first - dt.timedelta(days=first.weekday())
    while monday <= last:
        start, end = max(monday, first), min(monday + dt.timedelta(days=6), last)
        found.append(LifeWeek(start=start, end=end, line=None))
        monday += dt.timedelta(days=7)
    return list(reversed(found))


async def _where_time_went(
    kumo: Kumo, first: dt.date, last: dt.date, trips: list[Trip]
) -> list[str]:
    places = sorted(await kumo.places.listed(first, last), key=lambda p: p.hours, reverse=True)
    lines = [
        f"{place_name(p)} ({p.kind}): {p.hours} h over {p.visits} visit"
        + ("" if p.visits == 1 else "s")
        for p in places[:places_told]
        if p.visits > 0
    ]
    lines += [
        f"A trip, {t.start} to {t.end} ({t.days} days): {', '.join((*t.cities, *t.countries))}"
        for t in trips
    ]
    return lines


@router.get("/days", responses=problems(401, 422))
async def life_days(request: Request, start: DayText, end: DayText) -> LifeDays:
    """Read a week, month or year of your life, with Kumo's line for it.

    At most 366 days: a longer range gives its latest 366.
    """
    kumo = _kumo(request)
    asked_last = parse_day(end)
    # Why: a longer range gives its latest year; one that ends before it starts has no days.
    first = max(parse_day(start), asked_last - dt.timedelta(days=longest_range - 1))
    span = max((asked_last - first).days + 1, 0)
    zone = await kumo.zone()
    last = min(asked_last, times.local(kumo.clock.now(), zone).date())
    journal = {
        ref.address.removeprefix("memory:journal/"): ref
        for ref in await kumo.memory.shelf(Shelf.JOURNAL)
    }
    found: list[LifeDay] = []
    day = last
    while day >= first:
        ref = journal.get(day.isoformat())
        thread = await kumo.places.day(day) if span <= threads_up_to else None
        found.append(
            LifeDay(
                day=day,
                gist=None if ref is None else ref.gist,
                journal=None if ref is None else ref.address,
                places=None if thread is None else sum(1 for i in thread.items if i.visit),
                thread=thread if thread is not None and thread.items else None,
            )
        )
        day -= dt.timedelta(days=1)
    weeks = _weeks(first, last, span)
    chapters = sorted(
        (
            c
            for c in await kumo.memory.chapters()
            if c.began is not None
            and c.began <= asked_last
            and (c.ended is None or c.ended >= first)
        ),
        key=lambda c: c.began or first,
    )
    trips = await kumo.places.trips(first, asked_last)
    gists = (
        [f"{_weekday(d.day)}: {d.gist}" for d in reversed(found) if d.gist]
        if span <= weeks_up_to
        else []
    )
    chapter_lines = [
        f"{c.title}, {c.began} to {c.ended or 'now'}" + (f": {c.gist}" if c.gist else "")
        for c in chapters
    ]
    places = await _where_time_went(kumo, first, asked_last, trips)
    written: _Written | None = None
    if gists or chapter_lines or places:
        prompt = prompts.render(
            "life-days.md.jinja",
            scale=_scale(span),
            start=first,
            end=asked_last,
            gists=gists,
            weeks=weeks,
            chapters=chapter_lines,
            places=places,
        )
        written = await kumo.lines.write(
            f"days:{first}:{asked_last}", prompt, _days_schema, _written
        )
    lined = [
        w.model_copy(
            update={
                "line": None
                if written is None
                else written.weeks.get(w.start.isoformat())
                or written.weeks.get((w.start - dt.timedelta(days=w.start.weekday())).isoformat())
            }
        )
        for w in weeks
    ]
    return LifeDays(
        start=first,
        end=asked_last,
        line=None if written is None else written.line,
        days=tuple(found),
        weeks=tuple(lined),
        chapters=tuple(chapters),
        trips=tuple(trips),
    )


@router.get("/search", responses=problems(401, 422))
async def search_life(
    request: Request,
    query: Annotated[str, Query(min_length=1, max_length=200, pattern=_says_something)],
) -> LifeSearch:
    """Search your life: Kumo's answer, memory and past chat, places, people, what's going on."""
    kumo = _kumo(request)
    words = query.lower()
    found = await kumo.memory.recall(query)
    places = [
        p
        for p in await kumo.places.listed(None, None)
        if words in (p.name or p.apple_name or "").lower()
    ][:10]
    people = [
        p for c in (await kumo.people.read()).circles for p in c.people if words in p.name.lower()
    ][:10]
    motions = [m for m in await kumo.motions.listed() if words in f"{m.title} {m.summary}".lower()][
        :10
    ]
    lines = [line for line in found.splitlines() if line.strip()]
    lines += [f"A place: {place_name(p)}, {p.hours} h over {p.visits} visits" for p in places]
    lines += [f"Someone: {p.name}" for p in people]
    lines += [f"Going on: {m.title}, {m.summary}" for m in motions]
    answer: str | None = None
    if lines and not found.startswith("Nothing"):
        zone = await kumo.zone()
        prompt = prompts.render(
            "life-search.md.jinja",
            query=query,
            today=times.spoken(kumo.clock.now(), zone),
            found=lines,
        )
        answer = await kumo.lines.write(f"search:{words}", prompt, line_schema, read_line)
    return LifeSearch(
        query=query,
        answer=answer,
        found=found,
        places=tuple(places),
        people=tuple(people),
        going_on=tuple(motions),
        days=tuple(await _found_days(kumo, query)),
        made=tuple(
            m for m in await kumo.made.listed() if words in f"{m.title} {m.summary}".lower()
        )[:found_most],
        messages=tuple(
            SearchMessage(
                message=m.id,
                thread=m.thread,
                position=m.position,
                at=m.at,
                yours=m.role is Role.YOU,
                excerpt=" ".join(m.text.split())[:excerpt_chars],
            )
            for m in await kumo.store.read(conversation_store.find_messages, query, found_most)
        ),
    )


def _journal_day(path: str) -> dt.date | None:
    if not path.startswith("journal/"):
        return None
    return _day_in(path.removeprefix("journal/").removesuffix(".md"))


async def _journal_line(kumo: Kumo, day: dt.date, names: re.Pattern[str]) -> str | None:
    try:
        page = await kumo.memory.parsed(f"memory:journal/{day.isoformat()}")
    except ItoError:
        return None
    line = next((ln for ln in page.markdown.splitlines() if names.search(ln)), None)
    return None if line is None else " ".join(line.split())[:moment_chars]


async def _found_days(kumo: Kumo, query: str) -> list[SearchDay]:
    # Why: the journal is the record of days; git grep finds the words in it without reading
    # every page.
    # Why: git takes the words as an argument, which can't hold a control character.
    said = " ".join("".join(c if c.isprintable() else " " for c in query).split())
    if not said:
        return []
    hits = await kumo.memory.thread.grep([said])
    gists = {ref.address: ref.gist for ref in await kumo.memory.shelf(Shelf.JOURNAL)}
    named = sorted({d for path, _, _ in hits if (d := _journal_day(path)) is not None})
    found: dict[dt.date, SearchDay] = {}
    for day in reversed(named[-found_most:]):
        line = await _journal_line(kumo, day, mentions([said]))
        address = f"memory:journal/{day.isoformat()}"
        excerpt = (line or gists.get(address) or "")[:excerpt_chars]
        found[day] = SearchDay(day=day, gist=gists.get(address), journal=address, excerpt=excerpt)
    return sorted(found.values(), key=lambda d: d.day, reverse=True)[:found_most]


@router.get("/going-on", responses=problems(401))
async def going_on(request: Request) -> GoingOn:
    """List what's in motion in your life now, loudest first, and as threads beside time.

    Threads are things in motion, and pages on the projects and goals shelves changed in the
    last 90 days; a page that names a thing in motion, or has its title, is one thread with it.
    """
    kumo = _kumo(request)
    order = {"loud": 0, "normal": 1, "quiet": 2}
    active = [m for m in await kumo.motions.listed() if m.status == "active"]
    things = sorted(active, key=lambda m: order[m.salience])
    return GoingOn(things=tuple(things), threads=tuple(await going_on_threads(kumo, things)))


_statuses: dict[str, Literal["done", "doing", "planned"]] = {
    "done": "done",
    "doing": "doing",
    "planned": "planned",
}
_kind_groups = {
    "project": GoingOnGroup.PROJECTS,
    "trip": GoingOnGroup.PROJECTS,
    "body": GoingOnGroup.GOALS,
    "training": GoingOnGroup.GOALS,
    "learning": GoingOnGroup.GOALS,
}
marks_for = dt.timedelta(days=120)
most_marks = 12
lively_for = dt.timedelta(days=90)


def _day_in(value: JsonValue) -> dt.date | None:
    if isinstance(value, str):
        with contextlib.suppress(ValueError):
            return dt.date.fromisoformat(value[: len("2026-12-04")])
    return None


def _steps(content: dict[str, JsonValue]) -> tuple[GoingOnStep, ...]:
    listed = content.get("parts") or content.get("steps")
    found: list[GoingOnStep] = []
    for part in listed if isinstance(listed, list) else []:
        title, status = _field(part, "title"), _field(part, "status")
        if isinstance(title, str) and title and isinstance(status, str) and status in _statuses:
            found.append(GoingOnStep(title=title, status=_statuses[status]))
    return tuple(found)


def _next(content: dict[str, JsonValue]) -> GoingOnNext | None:
    text, at = _field(content.get("next"), "text"), _field(content.get("next"), "at")
    if not isinstance(text, str) or not text:
        return None
    return GoingOnNext(text=text, at=at if isinstance(at, str) and at else None)


async def going_on_threads(kumo: Kumo, active: list[Motion]) -> list[GoingOnThread]:
    zone = await kumo.zone()
    now = kumo.clock.now()
    working = kumo.wake_ups.working_on()
    pages: list[tuple[PageRef, str, GoingOnGroup]] = []
    shelves = ((Shelf.PROJECTS, GoingOnGroup.PROJECTS), (Shelf.GOALS, GoingOnGroup.GOALS))
    for shelf, group in shelves:
        pages += [
            (ref, (await kumo.memory.parsed(ref.address)).markdown, group)
            for ref in await kumo.memory.shelf(shelf)
        ]
    joined: set[str] = set()
    found: list[GoingOnThread] = []
    for motion in active:
        saved = await kumo.motions.detail(motion.id)
        page = next(
            (
                p
                for p in pages
                if f"motion:{motion.id}" in p[1] or p[0].title.lower() == motion.title.lower()
            ),
            None,
        )
        if page is not None:
            joined.add(page[0].address)
        notes = await kumo.store.read(motion_store.notes_since, motion.id, now - marks_for)
        content = saved.content
        ends = _day_in(_field(content.get("dates"), "end")) or _day_in(
            _field(content.get("goal"), "by")
        )
        found.append(
            GoingOnThread(
                id=f"motion:{motion.id}",
                group=page[2] if page else _kind_groups.get(motion.kind, GoingOnGroup.MATTERS),
                title=motion.title,
                status=motion.summary or None,
                line=None if page is None else page[0].gist,
                began=times.local(motion.started_at, zone).date(),
                ends=ends,
                marks=tuple(GoingOnMark(at=at, note=note) for at, note in notes[-most_marks:]),
                steps=_steps(content),
                next=_next(content),
                working=motion.id in working,
                motion=motion.id,
                kind=motion.kind,
                salience=motion.salience,
                page=None if page is None else page[0].address,
            )
        )
    for ref, _, group in pages:
        changed = ref.changed_at
        if ref.address in joined or changed is None or now - changed > lively_for:
            continue
        found.append(
            GoingOnThread(
                id=ref.address,
                group=group,
                title=ref.title,
                status=None,
                line=ref.gist,
                began=times.local(changed, zone).date(),
                ends=None,
                marks=(GoingOnMark(at=changed, note=None),),
                steps=(),
                next=None,
                working=False,
                motion=None,
                kind=None,
                salience=None,
                page=ref.address,
            )
        )
    groups = list(GoingOnGroup)
    saliences = ["loud", "normal", "quiet"]
    return sorted(
        found,
        key=lambda t: (groups.index(t.group), saliences.index(t.salience or "normal")),
    )


class _Shortened(Model):
    portrait: str | None
    helping: tuple[str, ...]
    tastes: tuple[Short, ...]


def _shortened(known: set[str]) -> Callable[[JsonValue], _Shortened | None]:
    def read(answer: JsonValue) -> _Shortened | None:
        if not isinstance(answer, dict):
            return None
        helping = [one_line(h) for h in _items(_field(answer, "helping"))]
        tastes = [
            Short(text=one_line(_field(t, "taste")), address=one_line(_field(t, "page")))
            for t in _items(_field(answer, "tastes"))
        ]
        return _Shortened(
            portrait=one_line(_field(answer, "portrait")) or None,
            helping=tuple(h for h in helping if h)[:most_helping],
            tastes=tuple(t for t in tastes if t.text and t.address in known)[:most_tastes],
        )

    return read


@router.get("/about-you", responses=problems(401))
async def about_you(request: Request) -> AboutYou:
    """Read what Kumo knows about you, short, with what it learnt lately."""
    kumo = _kumo(request)
    pages = {p.shelf: p for p in (await kumo.memory.in_mind_pages()).pages}
    portrait = pages.get(Shelf.PORTRAIT)
    helping = pages.get(Shelf.HELPING_YOU)
    topics: list[dict[str, str]] = []
    for ref in await kumo.memory.shelf(Shelf.TOPICS):
        page = await kumo.memory.parsed(ref.address)
        text = one_line(f"{ref.gist or ''} {page.markdown}")[:topic_chars]
        topics.append({"address": ref.address, "title": ref.title, "text": text})
    portrait_text = "" if portrait is None else portrait.markdown.strip()
    helping_text = "" if helping is None else helping.markdown.strip()
    short: _Shortened | None = None
    if portrait_text or helping_text or topics:
        prompt = prompts.render(
            "life-about-you.md.jinja",
            portrait=portrait_text,
            helping=helping_text,
            topics=topics,
            most_helping=most_helping,
            most_tastes=most_tastes,
        )
        read = _shortened({t["address"] for t in topics})
        short = await kumo.lines.write("about-you", prompt, _short_schema, read)
    understanding = await kumo.store.read(read_understanding)
    return AboutYou(
        portrait=None
        if short is None or short.portrait is None
        else Short(text=short.portrait, address="memory:portrait"),
        helping=None
        if short is None or not short.helping
        else ShortLines(lines=short.helping, address="memory:helping-you"),
        tastes=() if short is None else short.tastes,
        learnt=tuple(await kumo.store.read(memory_store.learnt_lines, 10)),
        tracks=understanding.tracks,
        to_ask=sum(1 for q in understanding.questions if q.state is QuestionState.OPEN),
    )


def mentions(names: list[str]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(n) for n in dict.fromkeys(names) if n)
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)


def names_of(person: PersonSummary) -> list[str]:
    return [person.name, person.name.split()[0]] if person.name.split() else [person.name]


async def _ahead(kumo: Kumo, start: dt.datetime, end: dt.datetime) -> list[CalendarItem]:
    # Why: what's on the calendar adds to a page when calendars are connected; without them the
    # page shows what's written, and says nothing of the calendar.
    try:
        return await kumo.calendars.events(start, end)
    except ItoError as failed:
        log.info("Life read no calendar: %s", failed.title)
        return []


async def place_details(kumo: Kumo, page: PlacePage) -> PlacePage:
    place = page.place
    title = place.name or place.apple_name
    if title is None:
        return page
    zone = await kumo.zone()
    now = kumo.clock.now()
    names_it = mentions([title])
    ahead = [
        e
        for e in await _ahead(kumo, now, now + coming_for)
        if names_it.search(f"{e.title} {e.location or ''}")
    ]
    coming = [
        f"- {times.when(e.start, zone)}: {e.title}" + (f" ({e.location})" if e.location else "")
        for e in ahead
    ]
    visit_days = list(dict.fromkeys(times.local(v.arrived_at, zone).date() for v in page.visits))
    written: list[tuple[dt.date, str]] = []
    for day in sorted(visit_days, reverse=True):
        try:
            journal = await kumo.memory.parsed(f"memory:journal/{day.isoformat()}")
        except ItoError:
            continue
        written += [
            (day, line.strip()[:moment_chars])
            for line in journal.markdown.splitlines()
            if names_it.search(line)
        ]
    moment = None
    if written:
        day, text = written[0]
        moment = PlaceMoment(day=day, text=text, journal=f"memory:journal/{day.isoformat()}")
    companions = await _companions(kumo, title, visit_days, written, ahead, zone)
    found = page.model_copy(update={"companions": tuple(companions), "moment": moment})
    if not coming and not written:
        return found
    visits = [
        f"- {times.when(v.arrived_at, zone)}"
        + ("" if v.departed_at is None else f" to {times.local(v.departed_at, zone):%H:%M}")
        for v in page.visits[:places_told]
    ]
    shown = (
        title
        if place.apple_name in {None, title}
        else f"{title} (Apple calls it {place.apple_name})"
    )
    prompt = prompts.render(
        "life-place.md.jinja",
        place=shown,
        today=times.spoken(now, zone) if coming else None,
        visits=visits,
        coming=coming,
        written=[f"- {_weekday(d)}: {text}" for d, text in written[:lines_told]],
    )
    line = await kumo.lines.write(f"place:{place.id}", prompt, line_schema, read_line)
    return found.model_copy(update={"line": line})


async def _companions(
    kumo: Kumo,
    title: str,
    visit_days: list[dt.date],
    written: list[tuple[dt.date, str]],
    ahead: list[CalendarItem],
    zone: str,
) -> list[PlaceCompanion]:
    # Why: who you went with comes only from what's written and the calendar, never from
    # tracking anyone: a line naming them and the place, the place named after them (Leo's), or
    # an event there with them still to come.
    found: list[PlaceCompanion] = []
    for circle in (await kumo.people.read()).circles:
        for person in circle.people:
            names = mentions(names_of(person))
            days = {d for d, text in written if names.search(text)}
            if names.search(title):
                days |= set(visit_days)
            upcoming = next((e for e in ahead if names.search(e.title)), None)
            if not days and upcoming is None:
                continue
            found.append(
                PlaceCompanion(
                    person=person.address,
                    name=person.name,
                    photo=person.contact if person.photo else None,
                    visits=len(days),
                    last=max(days, default=None),
                    next=None
                    if upcoming is None
                    else CompanionNext(
                        day=times.local(upcoming.start, zone).date(), at=upcoming.start
                    ),
                )
            )
    found.sort(key=lambda c: (-c.visits, -(c.last or dt.date.min).toordinal(), c.name))
    return found[:most_companions]


async def person_extras(kumo: Kumo, page: PersonPage) -> PersonPage:
    zone = await kumo.zone()
    now = kumo.clock.now()
    today = times.local(now, zone).date()
    since = today - together_for
    names = mentions(names_of(page.person))
    hits = await kumo.memory.thread.grep(names_of(page.person))
    days: set[dt.date] = set()
    named = {d for path, _, _ in hits if (d := _journal_day(path)) is not None}
    days |= {d for d in named if d >= since}
    moments = [
        PersonMoment(day=d, text=line, source="journal", page=f"memory:journal/{d.isoformat()}")
        for d in sorted(named, reverse=True)[:most_moments]
        if (line := await _journal_line(kumo, d, names)) is not None
    ]
    start = times.day_bounds(since, zone)[0]
    for day_text, text, _ in await kumo.store.read(dream_notes_since, start):
        if names.search(text) and (day := _day_in(day_text)) is not None:
            moments.append(PersonMoment(day=day, text=text[:moment_chars], source="day_note"))
            days.add(day)
    events = [e for e in await _ahead(kumo, start, now + coming_for) if names.search(e.title)]
    hours = 0.0
    for event in events:
        if event.start <= now:
            days.add(times.local(event.start, zone).date())
            if not event.all_day:
                hours += (event.end - event.start).total_seconds() / 3600
    coming = [
        ComingUp(
            kind="event",
            day=times.local(e.start, zone).date(),
            at=None if e.all_day else e.start,
            title=e.title,
            event=e.uid,
        )
        for e in events
        if e.start > now
    ]
    if (birthday := _birthday(page, today)) is not None:
        coming.append(ComingUp(kind="birthday", day=birthday, title="Birthday"))
    coming += [
        ComingUp(
            kind="wake_up",
            day=times.local(w.at, zone).date(),
            at=w.at,
            title=w.title,
            wake_up=w.id,
        )
        for w in await kumo.wake_ups.all()
        if w.at > now and names.search(f"{w.title} {w.what}")
    ]
    coming.sort(key=lambda c: (c.day, c.at or now))
    moments.sort(key=lambda m: m.day, reverse=True)
    places = [
        SharedPlace(place=ref.address, title=ref.title)
        for ref in await kumo.memory.shelf(Shelf.PLACES)
        if names.search((await kumo.memory.parsed(ref.address)).markdown)
    ]
    return page.model_copy(
        update={
            "moments": tuple(moments[:most_moments]),
            "coming_up": tuple(coming[:most_coming]),
            "together": TimeTogether(since=since, days=len(days), hours=round(hours * 2) / 2),
            "places": tuple(places),
        }
    )


def _birthday(page: PersonPage, today: dt.date) -> dt.date | None:
    given = None if page.card is None else page.card.birthday
    found = re.search(r"(\d{2})-?(\d{2})$", given or "")
    if found is None:
        return None
    month, day = int(found.group(1)), int(found.group(2))
    for year in (today.year, today.year + 1):
        with contextlib.suppress(ValueError):
            if (next_one := dt.date(year, month, day)) >= today:
                return next_one
    return None
