from typing import cast

from fastapi import APIRouter, Request, Response

from ito.http.auth import Authorized
from ito.http.problems import problems
from ito.life.life import person_extras
from ito.people.people import CircleOrder, CircleOrderEdit, People, PeopleRead, PersonPage

router = APIRouter(prefix="/v1/people", tags=["people"], dependencies=[Authorized])


def _people(request: Request) -> People:
    return cast("People", request.app.state.people)


@router.get("", responses=problems(401))
async def list_people(request: Request) -> PeopleRead:
    """List the people in your life by circle, from People pages and Contacts."""
    return await _people(request).read()


@router.put("/circles", responses=problems(400, 401, 422))
async def order_circles(given: CircleOrderEdit, request: Request) -> CircleOrder:
    """Put your circles in the order you want them shown."""
    return await _people(request).order(given.circles)


@router.get(
    "/photos/{contact}",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}}, **problems(401, 404, 502)},
)
async def contact_photo(contact: str, request: Request) -> Response:
    """Download the photo on someone's card in Contacts."""
    data, media = await _people(request).photo(contact)
    return Response(data, media_type=media)


@router.get("/{person}", responses=problems(401, 404))
async def read_person(person: str, request: Request) -> PersonPage:
    """Read someone's People page, with their card in Contacts when it's linked.

    With lines from the journal and day notes that mention them, what's coming up with them
    (their birthday, events, Kumo's wake-ups), place pages that name them, and time together in
    the last 90 days.
    """
    page = await _people(request).person(person)
    return await person_extras(request.app.state.kumo, page)
