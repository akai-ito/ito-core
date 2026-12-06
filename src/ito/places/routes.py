from typing import Annotated, cast

from fastapi import APIRouter, Query, Request, status

from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.params import DayPath, DayText, parse_day
from ito.http.problems import problems
from ito.kumo.services import Kumo
from ito.life.life import place_details
from ito.places.models import (
    Batch,
    BatchResult,
    DayThread,
    Forget,
    Heat,
    Held,
    Photos,
    Place,
    PlaceEdit,
    PlaceGuess,
    PlacePage,
    PlaceSplit,
    PlacesRead,
    SplitPlaces,
    Trail,
    TripsRead,
    Visit,
    VisitEdit,
    Whereabouts,
)
from ito.places.places import Places
from ito.store.database import cursor

router = APIRouter(prefix="/v1", tags=["places"], dependencies=[Authorized])


def _places(request: Request) -> Places:
    return cast("Places", request.app.state.places)


@router.post("/location/batches", responses=problems(400, 401, 422))
async def send_location(given: Batch, request: Request) -> BatchResult:
    """Send points and visits from the phone; the same batch again changes nothing.

    Points less sure than 200 m, or that jump faster than a car could, are left out as noise.
    """
    return await _places(request).ingest(given)


@router.post("/location/photos", responses=problems(400, 401, 422))
async def send_photos(given: Photos, request: Request) -> Held:
    """Send where and when photos were taken, to fill in days the phone didn't record."""
    places = _places(request)
    await places.add_photos(given)
    return await places.held()


@router.get("/location", responses=problems(401))
async def read_location(request: Request) -> Held:
    """Read what Ito holds of where you've been, and when the phone last sent any (#225)."""
    return await _places(request).held()


@router.post("/location/forget", responses=problems(400, 401, 422))
async def forget_places(given: Forget, request: Request) -> Held:
    """Forget where you were over some days: points and visits go for good."""
    places = _places(request)
    await places.forget(given.start, given.end)
    return await places.held()


@router.put(
    "/devices/{device}/whereabouts",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=problems(400, 401, 422),
)
async def whereabouts(device: str, given: Whereabouts, request: Request) -> None:
    """Say the phone's time zone now, so Kumo's clock and repeating wake-ups follow you.

    With its area, kept to about 10 km, the Desk shows the weather there, read from Open-Meteo
    every half hour; without one, the weather goes.
    """
    del device
    kumo: Kumo = request.app.state.kumo
    await kumo.follow_zone(given.time_zone)
    await kumo.weather.follow(given.area)


@router.get("/places", responses=problems(401, 422))
async def list_places(
    request: Request, db: StoreDep, start: DayText | None = None, end: DayText | None = None
) -> PlacesRead:
    """List places, most time first; with start and end, only those visited then."""
    found = await _places(request).listed(
        None if start is None else parse_day(start), None if end is None else parse_day(end)
    )
    return PlacesRead(places=tuple(found), cursor=await db.read(cursor))


@router.get("/places/{place}", responses=problems(401, 404))
async def place_page(place: str, request: Request) -> PlacePage:
    """Read one place, with its latest visits and Kumo's line on it.

    The line is written on the quick model from what you wrote on days you were there and what's
    on your calendar there, and kept until that changes; absent until Kumo has written it.
    """
    page = await _places(request).page(place)
    kumo: Kumo = request.app.state.kumo
    return await place_details(kumo, page)


@router.patch("/places/{place}", responses=problems(400, 401, 404, 422))
async def edit_place(place: str, edit: PlaceEdit, request: Request) -> Place:
    """Change a place: its name, kind, whether it's your one home, or that it isn't a place."""
    return await _places(request).edit(place, edit)


@router.put("/places/{place}/guess", responses=problems(400, 401, 404, 422))
async def guess_place(place: str, given: PlaceGuess, request: Request) -> Place:
    """Give the phone's guess at a place's name, from Apple's map.

    Kept as the place's `guess` for you to confirm, and offered first when Kumo asks about it.
    Look one up for each unnamed place that matters, such as a new place made by moving a visit
    next door. A place with a name since drops the guess and comes back as it is; sending again
    replaces it.
    """
    return await _places(request).guess(place, given)


@router.post("/places/{place}/split", responses=problems(400, 401, 404, 422))
async def split_place(place: str, given: PlaceSplit, request: Request) -> SplitPlaces:
    """Split a place that was really two, such as a café and the shop next door.

    The visits you choose move to a new place at their middle, with its name and kind if you give
    them; the place keeps the rest and moves to their middle, so later visits go to whichever is
    nearer. Nothing is lost: every visit and photo stays.
    """
    return await _places(request).split(place, given)


@router.patch("/visits/{visit}", responses=problems(400, 401, 404, 422))
async def move_visit(visit: str, edit: VisitEdit, request: Request) -> Visit:
    """Wrong place? Put a visit at the place it really was, or next door (#242).

    With no `place`, the visit was next door: it moves to a new place at its own spot, for the
    phone's map to guess the name of (`PUT /v1/places/{place}/guess`) and you or Kumo to name.
    """
    return await _places(request).move_visit(visit, edit)


@router.get("/days/{day}", responses=problems(401, 422))
async def day_thread(day: DayPath, request: Request) -> DayThread:
    """Read a day as a thread of places and the moves between them."""
    return await _places(request).day(parse_day(day))


@router.get("/days/{day}/trail", responses=problems(401, 422))
async def read_trail(day: DayPath, request: Request) -> Trail:
    """Read a day's points, thinned to at most 500, to draw its route."""
    return await _places(request).trail(parse_day(day))


@router.get("/heat", responses=problems(401, 422))
async def read_heat(
    request: Request,
    start: DayText,
    end: DayText,
    precision: Annotated[int, Query(ge=1, le=5, description="Decimal places of a cell.")] = 3,
) -> Heat:
    """Read where you spent your time as a grid, each cell glowing by its hours."""
    return await _places(request).heat(parse_day(start), parse_day(end), precision)


@router.get("/trips", responses=problems(401, 422))
async def list_trips(request: Request, start: DayText, end: DayText) -> TripsRead:
    """List trips: days spent over 50 km from home, run together."""
    found = await _places(request).trips(parse_day(start), parse_day(end))
    return TripsRead(trips=tuple(found))
