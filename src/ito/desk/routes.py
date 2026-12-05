import datetime as dt
import re
from typing import Annotated, cast

from fastapi import APIRouter, Query, Request, status

from ito.calendar.calendar import Calendars
from ito.core.problems import InvalidError, UpstreamError
from ito.desk import store
from ito.desk.desk import Desk
from ito.desk.models import Card, CardAnswer, DeskRead, DoneDay, DoneEntry, Wrong
from ito.http.auth import Authorized
from ito.http.deps import ClockDep, StoreDep
from ito.http.problems import problems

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


def _day(given: str | None) -> dt.date | None:
    if given is None:
        return None
    shown = f"{given} isn't a day, such as 2026-12-04."
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", given) is None:
        raise InvalidError(shown)
    try:
        return dt.date.fromisoformat(given)
    except ValueError:
        raise InvalidError(shown) from None


@router.post("/done/{entry}/undo", responses=problems(401, 404, 409))
async def undo(entry: str, request: Request) -> DoneEntry:
    """Undo something Kumo did, while it can still be undone."""
    return await _desk(request).undo(entry)


@router.post("/done/{entry}/wrong", responses=problems(400, 401, 404, 422))
async def wrong(entry: str, said: Wrong, request: Request) -> DoneEntry:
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
