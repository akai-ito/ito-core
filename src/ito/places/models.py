import datetime as dt
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Day, Model, Moment


class PlaceKind(StrEnum):
    """What a place is to you. Home is set apart: there's only ever one, and you choose it."""

    HOME = "home"
    WORK = "work"
    GYM = "gym"
    FRIEND = "friend"
    FAMILY = "family"
    CAFE = "cafe"
    RESTAURANT = "restaurant"
    BAR = "bar"
    SHOP = "shop"
    SCHOOL = "school"
    HEALTH = "health"
    OUTDOORS = "outdoors"
    TRAVEL = "travel"
    OTHER = "other"
    UNKNOWN = "unknown"


class Placemark(Model):
    """What the phone's map says is there."""

    name: str | None = None
    street: str | None = None
    locality: str | None = None
    area: str | None = None
    country: str | None = None
    country_code: str | None = None


class Sample(Model):
    at: Moment
    latitude: Annotated[float, Field(ge=-90, le=90)]
    longitude: Annotated[float, Field(ge=-180, le=180)]
    accuracy: Annotated[float, Field(ge=0)]
    speed: float | None = None


class VisitIn(Model):
    arrived_at: Moment
    departed_at: Moment | None = None
    latitude: Annotated[float, Field(ge=-90, le=90)]
    longitude: Annotated[float, Field(ge=-180, le=180)]
    accuracy: Annotated[float, Field(ge=0)]
    placemark: Placemark | None = None


class Batch(Model):
    """Points and visits from the phone, sent again safely under the same batch id."""

    batch: Annotated[str, Field(min_length=1, max_length=64)]
    time_zone: str | None = None
    samples: Annotated[list[Sample], Field(default_factory=list, max_length=10_000)]
    visits: Annotated[list[VisitIn], Field(default_factory=list, max_length=1_000)]


class BatchResult(Model):
    batch: str
    repeated: bool
    samples: int
    visits: int
    dropped: Annotated[int, Field(description="Points left out as GPS noise.")]


class PlaceGuess(Model):
    """The nearest point of interest the phone found for a place you haven't named.

    From Apple's map data: a guess to confirm, never its name. Naming the place settles it.
    """

    name: Annotated[str, Field(min_length=1, max_length=120)]
    category: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=64,
            description="Its MapKit category without the MKPOICategory prefix, such as Restaurant.",
        ),
    ] = None
    metres: Annotated[
        int | None, Field(ge=0, le=5000, strict=False, description="How far from the centre.")
    ] = None


class Place(Model):
    """Somewhere your visits gathered: named by you or Kumo, or by the phone's map until then."""

    id: str
    name: str | None
    named_by: Literal["you", "kumo"] | None
    apple_name: str | None
    guess: PlaceGuess | None = None
    kind: PlaceKind
    home: bool
    latitude: float
    longitude: float
    radius: int
    hours: float
    visits: int
    first_visit: Moment | None
    last_visit: Moment | None
    locality: str | None
    country: str | None
    country_code: str | None


class Visit(Model):
    """Time spent at a place. When its circle covers several places, it's one of `candidates`."""

    id: str
    place: str | None
    candidates: tuple[str, ...]
    arrived_at: Moment
    departed_at: Moment | None
    latitude: float
    longitude: float
    accuracy: float


class PlacesRead(Model):
    places: tuple[Place, ...]
    cursor: int


class CompanionNext(Model):
    """The next time you're on the calendar there together."""

    day: dt.date
    at: Moment | None = None


class PlaceCompanion(Model):
    """Someone you went there with, from what's written and the calendar, never from tracking."""

    person: Annotated[str, Field(description="Their People page.")]
    name: str
    photo: Annotated[str | None, Field(description="Their card, for the photo route.")] = None
    visits: Annotated[int, Field(description="The days you were there together.")]
    last: dt.date | None = None
    next: CompanionNext | None = None


class PlaceMoment(Model):
    """The newest line in the journal, on a day you were there, that names the place."""

    day: dt.date
    text: str
    journal: str


class PlacePage(Model):
    """A place with its latest visits, and Kumo's line on what it is to you, once written.

    `companions`: who you went with, most days together first, at most six: someone named beside
    the place in the journal on a day you were there, the one it's named after (Leo's), or on the
    calendar there with you in the next two weeks (`next`).
    """

    place: Place
    visits: tuple[Visit, ...]
    line: str | None = None
    companions: tuple[PlaceCompanion, ...] = ()
    moment: PlaceMoment | None = None


class PlaceEdit(Model):
    """Your change to a place: its name, its kind, whether it's home, or that it isn't a place."""

    name: Annotated[str | None, Field(max_length=80)] = None
    kind: Annotated[PlaceKind | None, Field(strict=False)] = None
    home: bool | None = None
    not_a_place: bool = False


class VisitEdit(Model):
    """Wrong place? Say which place a visit was, or that it was somewhere new."""

    place: Annotated[str | None, Field(description="A place id; left out, a new place.")] = None
    name: Annotated[str | None, Field(max_length=80)] = None


class PlaceSplit(Model):
    """A place that was really two: the visits that belong to the other one, and its name."""

    visits: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=64)]],
        Field(min_length=1, max_length=1000),
    ]
    name: Annotated[str | None, Field(max_length=80)] = None
    kind: Annotated[PlaceKind | None, Field(strict=False)] = None


class SplitPlaces(Model):
    """The place as it is now, and the new place its chosen visits moved to."""

    place: Place
    split: Place


class Move(Model):
    minutes: int
    kilometres: float


class DayItem(Model):
    visit: Visit | None = None
    place: Place | None = None
    move: Move | None = None


class DayThread(Model):
    day: dt.date
    items: tuple[DayItem, ...]


class TrailPoint(Model):
    at: Moment
    latitude: float
    longitude: float


class Trail(Model):
    day: dt.date
    points: tuple[TrailPoint, ...]


class HeatCell(Model):
    cell: str
    latitude: float
    longitude: float
    hours: float
    glow: float
    south: float = 0
    west: float = 0
    north: float = 0
    east: float = 0


class Heat(Model):
    start: dt.date
    end: dt.date
    precision: int
    full: Annotated[float, Field(description="The hours at which a cell is fully lit.")] = 0
    cells: tuple[HeatCell, ...]


class TripBounds(Model):
    """The box around the time spent away, to fit the trip's map to; at least 2 km across."""

    south: float
    west: float
    north: float
    east: float


class Trip(Model):
    """A stretch away from home, for the year's globe and its trip cards."""

    id: dt.date
    start: dt.date
    end: dt.date
    days: int
    countries: tuple[str, ...]
    cities: tuple[str, ...]
    kilometres: int
    latitude: Annotated[float, Field(description="Where most of the time went.")] = 0
    longitude: float = 0
    bounds: TripBounds | None = None


class TripsRead(Model):
    trips: tuple[Trip, ...]


class Held(Model):
    """What Ito holds of where you've been, and whether the phone's been sending it (#225)."""

    samples: int
    visits: int
    photos: int
    places: int
    first_day: dt.date | None
    last_day: dt.date | None
    uploaded_at: Moment | None
    last_point_at: Moment | None
    home: str | None


class PhotoPoint(Model):
    at: Moment
    latitude: Annotated[float, Field(ge=-90, le=90)]
    longitude: Annotated[float, Field(ge=-180, le=180)]


class Photos(Model):
    photos: Annotated[list[PhotoPoint], Field(max_length=10_000)]


class Forget(Model):
    start: Day
    end: Day


class Area(Model):
    """Roughly where you are; the server keeps it to about 10 km."""

    latitude: Annotated[float, Field(ge=-90, le=90)]
    longitude: Annotated[float, Field(ge=-180, le=180)]
    name: Annotated[
        str | None,
        Field(min_length=1, max_length=80, description="The town, as the phone names it."),
    ] = None


class Whereabouts(Model):
    """Where the phone is now, roughly: its time zone, and its area when you allow it.

    Kumo's clock follows the time zone; the area brings the weather to your Desk.
    """

    time_zone: str
    area: Area | None = None


class Condition(StrEnum):
    """The weather's look. Show one you don't recognise as cloudy."""

    CLEAR = "clear"
    PARTLY_CLOUDY = "partly_cloudy"
    CLOUDY = "cloudy"
    FOG = "fog"
    DRIZZLE = "drizzle"
    RAIN = "rain"
    SNOW = "snow"
    THUNDER = "thunder"


class Ambient(Model):
    """The weather where you roughly are, read from Open-Meteo every half hour."""

    temperature: Annotated[int, Field(description="Now, in degrees Celsius, rounded.")]
    condition: Condition
    is_day: Annotated[bool, Field(description="Whether it's daylight there now.")]
    sunset: Annotated[Moment, Field(description="Today's sunset there.")]
    place: Annotated[str | None, Field(description="Where, when the phone named it.")] = None


class AmbientChange(Model):
    id: int
    at: Moment
    kind: Literal["ambient"] = "ambient"
    op: Literal["put"] = "put"
    key: Literal["ambient"] = "ambient"
    value: Ambient | None


class PlacePut(Model):
    id: int
    at: Moment
    kind: Literal["place"] = "place"
    op: Literal["put"] = "put"
    key: str
    value: Place


class VisitPut(Model):
    id: int
    at: Moment
    kind: Literal["visit"] = "visit"
    op: Literal["put"] = "put"
    key: str
    value: Visit
