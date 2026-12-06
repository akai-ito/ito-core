from datetime import datetime
from typing import Annotated, cast

from fastapi import APIRouter, Query, Request, status

from ito.calendar.calendar import Calendars
from ito.calendar.models import CalendarItem, EventEdit, EventsRead, GuessAnswer
from ito.http.auth import Authorized
from ito.http.problems import problems

router = APIRouter(prefix="/v1/calendar", tags=["calendar"], dependencies=[Authorized])


def _calendars(request: Request) -> Calendars:
    return cast("Calendars", request.app.state.calendars)


@router.get("/events", responses=problems(401, 409, 422, 502))
async def list_events(
    request: Request,
    start: Annotated[datetime, Query(description="From this instant.")],
    end: Annotated[datetime, Query(description="Up to this instant.")],
) -> EventsRead:
    """List the events on every calendar between two instants, Kumo's blocks among them."""
    return EventsRead(events=tuple(await _calendars(request).events(start, end)))


@router.patch("/events/{uid}", responses=problems(400, 401, 404, 409, 422, 502))
async def change_event(uid: str, edit: EventEdit, request: Request) -> CalendarItem:
    """Move or rename an event by its uid, on any day (#224)."""
    return await _calendars(request).change(uid, edit)


@router.post("/events/{uid}/guess", responses=problems(400, 401, 404, 409, 422, 502))
async def answer_guess(uid: str, answer: GuessAnswer, request: Request) -> CalendarItem:
    """Answer one of Kumo's guesses at your day: right, what it really was, or your words.

    It becomes yours rather than a guess, and Kumo's next guesses learn from it.
    """
    return await _calendars(request).correct(uid, answer.activity, answer.text)


@router.delete(
    "/events/{uid}", status_code=status.HTTP_204_NO_CONTENT, responses=problems(401, 404, 409, 502)
)
async def delete_event(uid: str, request: Request) -> None:
    """Remove an event by its uid."""
    await _calendars(request).delete(uid)
