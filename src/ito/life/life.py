import datetime as dt
from collections.abc import Callable
from typing import Annotated, cast

from fastapi import APIRouter, Query, Request
from pydantic import JsonValue

from ito.core import prompts, times
from ito.core.models import Model
from ito.core.problems import ItoError
from ito.http.auth import Authorized
from ito.http.params import DayText, parse_day
from ito.http.problems import problems
from ito.kumo.services import Kumo
from ito.life.lines import one_line
from ito.memory import store as memory_store
from ito.memory.models import Chapter, Learnt
from ito.memory.pages import Shelf
from ito.motion.models import Motion
from ito.people.people import PersonSummary
from ito.places.models import DayThread, Place, PlacePage, Trip
from ito.understanding.models import QuestionState, Track
from ito.understanding.understanding import read as read_understanding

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


class LifeSearch(Model):
    """What your life holds about something.

    Kumo's answer first, then Kumo's memory and past chat, places, people and what's going on.
    """

    query: str
    answer: str | None
    found: str
    places: tuple[Place, ...]
    people: tuple[PersonSummary, ...]
    going_on: tuple[Motion, ...]


class GoingOn(Model):
    """What's in motion in your life now, loudest first."""

    things: tuple[Motion, ...]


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
    request: Request, query: Annotated[str, Query(min_length=1, max_length=200, pattern=r"\S")]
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
    )


@router.get("/going-on", responses=problems(401))
async def going_on(request: Request) -> GoingOn:
    """List what's in motion in your life now, loudest first."""
    order = {"loud": 0, "normal": 1, "quiet": 2}
    active = [m for m in await _kumo(request).motions.listed() if m.status == "active"]
    return GoingOn(things=tuple(sorted(active, key=lambda m: order[m.salience])))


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
        page = await kumo.memory.page(ref.address)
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


async def place_line(kumo: Kumo, page: PlacePage) -> str | None:
    place = page.place
    title = place.name or place.apple_name
    if title is None:
        return None
    zone = await kumo.zone()
    now = kumo.clock.now()
    wanted = title.lower()
    try:
        ahead = await kumo.calendars.events(now, now + coming_for)
    except ItoError:
        ahead = []
    coming = [
        f"- {times.when(e.start, zone)}: {e.title}" + (f" ({e.location})" if e.location else "")
        for e in ahead
        if wanted in f"{e.title} {e.location or ''}".lower()
    ]
    written: list[str] = []
    for day in dict.fromkeys(times.local(v.arrived_at, zone).date() for v in page.visits):
        try:
            journal = await kumo.memory.page(f"memory:journal/{day.isoformat()}")
        except ItoError:
            continue
        written += [
            f"- {_weekday(day)}: {line.strip()[:moment_chars]}"
            for line in journal.markdown.splitlines()
            if wanted in line.lower()
        ]
    if not coming and not written:
        return None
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
        written=written[:lines_told],
    )
    return await kumo.lines.write(f"place:{place.id}", prompt, line_schema, read_line)
