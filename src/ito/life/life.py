import datetime as dt
from typing import Annotated, cast

from fastapi import APIRouter, Query, Request

from ito.core.models import Model, Moment
from ito.core.problems import NotFoundError
from ito.http.auth import Authorized
from ito.http.params import DayText, parse_day
from ito.http.problems import problems
from ito.kumo.services import Kumo
from ito.memory import store as memory_store
from ito.memory.models import Learnt
from ito.memory.pages import Shelf
from ito.motion.models import Motion
from ito.people.people import PersonSummary
from ito.places.models import Place
from ito.understanding.models import QuestionState, Track
from ito.understanding.understanding import read as read_understanding

router = APIRouter(prefix="/v1/life", tags=["life"], dependencies=[Authorized])
longest_range = 62


class LifeDay(Model):
    """One day of your life: the journal's line for it, and how many places you were."""

    day: dt.date
    gist: str | None
    journal: str | None
    places: int


class LifeDays(Model):
    days: tuple[LifeDay, ...]


class LifeSearch(Model):
    """What your life holds about something: Kumo's memory, places, people and what's going on."""

    query: str
    found: str
    places: tuple[Place, ...]
    people: tuple[PersonSummary, ...]
    going_on: tuple[Motion, ...]


class GoingOn(Model):
    """What's in motion in your life now, loudest first."""

    things: tuple[Motion, ...]


class AboutYou(Model):
    """What Kumo understands about you: your portrait, how to help you, and what it's learning."""

    portrait: str | None
    helping: str | None
    learnt: tuple[Learnt, ...]
    tracks: tuple[Track, ...]
    to_ask: int
    changed_at: Moment | None


def _kumo(request: Request) -> Kumo:
    return cast("Kumo", request.app.state.kumo)


@router.get("/days", responses=problems(401, 422))
async def days(request: Request, start: DayText, end: DayText) -> LifeDays:
    """List days of your life, at most two months at a time, each with its journal line."""
    kumo = _kumo(request)
    first, last = parse_day(start), parse_day(end)
    found: list[LifeDay] = []
    day = first
    while day <= last and len(found) < longest_range:
        address = f"memory:journal/{day.isoformat()}"
        try:
            page = await kumo.memory.page(address)
            gist, journal = page.gist, address
        except NotFoundError:
            gist, journal = None, None
        thread = await kumo.places.day(day)
        found.append(
            LifeDay(
                day=day, gist=gist, journal=journal, places=sum(1 for i in thread.items if i.visit)
            )
        )
        day += dt.timedelta(days=1)
    return LifeDays(days=tuple(found))


@router.get("/search", responses=problems(401, 422))
async def search(
    request: Request, query: Annotated[str, Query(min_length=1, max_length=200)]
) -> LifeSearch:
    """Search your life: Kumo's memory and past chat, places, people and what's going on."""
    kumo = _kumo(request)
    words = query.lower()
    found = await kumo.memory.recall(query)
    places = [
        p
        for p in await kumo.places.listed(None, None)
        if words in (p.name or p.apple_name or "").lower()
    ]
    people = [
        p for c in (await kumo.people.read()).circles for p in c.people if words in p.name.lower()
    ]
    motions = [m for m in await kumo.motions.listed() if words in f"{m.title} {m.summary}".lower()]
    return LifeSearch(
        query=query,
        found=found,
        places=tuple(places[:10]),
        people=tuple(people[:10]),
        going_on=tuple(motions[:10]),
    )


@router.get("/going-on", responses=problems(401))
async def going_on(request: Request) -> GoingOn:
    """List what's in motion in your life now, loudest first."""
    order = {"loud": 0, "normal": 1, "quiet": 2}
    active = [m for m in await _kumo(request).motions.listed() if m.status == "active"]
    return GoingOn(things=tuple(sorted(active, key=lambda m: order[m.salience])))


@router.get("/about-you", responses=problems(401))
async def about_you(request: Request) -> AboutYou:
    """Read what Kumo understands about you."""
    kumo = _kumo(request)
    pages = {p.shelf: p for p in (await kumo.memory.in_mind_pages()).pages}
    understanding = await kumo.store.read(read_understanding)
    portrait = pages.get(Shelf.PORTRAIT)
    helping = pages.get(Shelf.HELPING_YOU)
    return AboutYou(
        portrait=None if portrait is None else portrait.markdown,
        helping=None if helping is None else helping.markdown,
        learnt=tuple(await kumo.store.read(memory_store.learnt_lines, 10)),
        tracks=understanding.tracks,
        to_ask=sum(1 for q in understanding.questions if q.state is QuestionState.OPEN),
        changed_at=None if portrait is None else portrait.changed_at,
    )
