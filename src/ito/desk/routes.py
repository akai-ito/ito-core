import datetime as dt
from typing import Annotated, cast

from fastapi import APIRouter, Query, Request, status

from ito.calendar.calendar import Calendars
from ito.core.problems import UpstreamError
from ito.desk import store
from ito.desk.desk import Desk
from ito.desk.models import Card, CardAnswer, DeskRead, DoneDay, DoneEntry, KumoWork, Wrong
from ito.http.auth import Authorized
from ito.http.deps import ClockDep, StoreDep
from ito.http.params import parse_day
from ito.http.problems import problems
from ito.understanding.understanding import read as read_understanding

router = APIRouter(prefix="/v1", tags=["desk"], dependencies=[Authorized])


def _desk(request: Request) -> Desk:
    return cast("Desk", request.app.state.desk)


@router.get("/desk", responses=problems(401))
async def read_desk(db: StoreDep, clock: ClockDep, request: Request) -> DeskRead:
    """Your Desk as it is now, and the cursor to follow its changes from."""
    desk = await db.read(store.read_desk, clock.now())
    calendars = cast("Calendars", request.app.state.calendars)
    try:
        coming = await calendars.coming_up()
    except UpstreamError:
        coming = []
    return desk.model_copy(update={"coming_up": tuple(coming)})


@router.get("/done", responses=problems(401, 422))
async def read_done(
    db: StoreDep,
    clock: ClockDep,
    day: Annotated[
        str | None,
        Query(
            description="A day on your local clock, YYYY-MM-DD; left out, today.",
            json_schema_extra={"format": "date"},
        ),
    ] = None,
) -> DoneDay:
    """Read what Kumo did on a day, newest first."""
    return await db.read(store.read_day, _day(day), clock.now())


@router.get("/work", responses=problems(401, 422))
async def read_work(
    db: StoreDep,
    clock: ClockDep,
    day: Annotated[
        str | None,
        Query(
            description="A day on your local clock, YYYY-MM-DD; left out, today.",
            json_schema_extra={"format": "date"},
        ),
    ] = None,
) -> KumoWork:
    """Read Kumo's work for a day: what it handled and cleared, and the areas it's learning."""
    found = await db.read(store.read_day, _day(day), clock.now())
    tracks = (await db.read(read_understanding)).tracks
    return KumoWork(
        day=found.day,
        handled=tuple(e for e in found.entries if not e.quiet),
        cleared=tuple(e for e in found.entries if e.quiet),
        tracks=tracks,
        cursor=found.cursor,
    )


def _day(given: str | None) -> dt.date | None:
    return None if given is None else parse_day(given)


@router.post("/done/{entry}/undo", responses=problems(401, 404, 409))
async def undo_done(entry: str, request: Request) -> DoneEntry:
    """Undo something Kumo did, while it can still be undone."""
    return await _desk(request).undo(entry)


@router.post("/done/{entry}/wrong", responses=problems(400, 401, 404, 422))
async def mark_wrong(entry: str, said: Wrong, request: Request) -> DoneEntry:
    """Tell Kumo something it did was wrong: undone where it can be, and learnt from."""
    return await _desk(request).wrong(entry, said.text)


@router.post(
    "/cards/{card}/answer",
    status_code=status.HTTP_202_ACCEPTED,
    responses=problems(400, 401, 404, 409, 422),
)
async def answer_card(card: str, answer: CardAnswer, request: Request) -> Card | None:
    """Answer a card on your Desk. Kumo acts on it; the card leaves once that's done."""
    return await _desk(request).answer(card, answer)
