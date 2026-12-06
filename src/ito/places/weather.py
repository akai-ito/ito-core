import asyncio
import contextlib
import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import httpx
from pydantic import JsonValue
from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from ito.core.clock import Clock
from ito.places.models import Ambient, AmbientChange, Area, Condition
from ito.places.tables import ambient
from ito.store.database import Store, Tx

log = logging.getLogger(__name__)

every = timedelta(minutes=30)
# Why: a reading older than this is no longer the weather around you, so it goes.
stale_after = timedelta(hours=2)
# Why: about 11 km of latitude: a town, never a street.
area_places = 1
weather_deadline = 10.0


def current_ambient(connection: Connection) -> Ambient | None:
    row = connection.execute(select(ambient.c.body)).first()
    return None if row is None or row.body is None else Ambient.model_validate_json(row.body)


def _area(connection: Connection) -> tuple[Area | None, datetime | None]:
    row = connection.execute(select(ambient)).first()
    if row is None or row.latitude is None or row.longitude is None:
        return None, None if row is None else row.read_at
    return Area(latitude=row.latitude, longitude=row.longitude, name=row.name), row.read_at


def _keep(tx: Tx, values: Mapping[str, object]) -> None:
    statement = insert(ambient).values(id=1, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[ambient.c.id], set_=values))


def _follow(tx: Tx, area: Area | None) -> None:
    if area is None:
        _keep(tx, {"latitude": None, "longitude": None, "name": None})
        return
    name = None if area.name is None else area.name.strip() or None
    latitude = round(area.latitude, area_places)
    longitude = round(area.longitude, area_places)
    _keep(tx, {"latitude": latitude, "longitude": longitude, "name": name})


def _show(tx: Tx, read: Ambient | None) -> None:
    body = None if read is None else read.model_dump_json()
    found = tx.execute(select(ambient.c.body)).first()
    _keep(tx, {"body": body} | ({} if read is None else {"read_at": tx.now}))
    if (None if found is None else found.body) != body:
        tx.change(AmbientChange(**tx.stamp(), value=read))


_conditions: dict[int, Condition] = {
    0: Condition.CLEAR,
    1: Condition.PARTLY_CLOUDY,
    2: Condition.PARTLY_CLOUDY,
    45: Condition.FOG,
    48: Condition.FOG,
    **dict.fromkeys(range(51, 58), Condition.DRIZZLE),
    **dict.fromkeys([*range(61, 68), *range(80, 83)], Condition.RAIN),
    **dict.fromkeys([*range(71, 78), 85, 86], Condition.SNOW),
    **dict.fromkeys(range(95, 100), Condition.THUNDER),
}


def _condition(code: int) -> Condition:
    return _conditions.get(code, Condition.CLOUDY)


def _number(value: JsonValue, *path: str) -> float | None:
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return float(value) if isinstance(value, (int, float)) else None


def _ambient(body: JsonValue, place: str | None) -> Ambient | None:
    temperature = _number(body, "current", "temperature_2m")
    code = _number(body, "current", "weather_code")
    offset = _number(body, "utc_offset_seconds")
    daily = body.get("daily") if isinstance(body, dict) else None
    sunsets = daily.get("sunset") if isinstance(daily, dict) else None
    first = sunsets[0] if isinstance(sunsets, list) and sunsets else None
    if temperature is None or code is None or offset is None or not isinstance(first, str):
        return None
    try:
        local = datetime.fromisoformat(first)
    except ValueError:
        return None
    return Ambient(
        temperature=round(temperature),
        condition=_condition(int(code)),
        is_day=_number(body, "current", "is_day") == 1,
        sunset=local.replace(tzinfo=UTC) - timedelta(seconds=offset),
        place=place,
    )


# Why: the Desk shows the weather where you roughly are, as main did: read from Open-Meteo, which
# needs no key, every half hour while the phone has said where it is, and gone when it hasn't.
class Weather:
    def __init__(self, db: Store, clock: Clock, base: str) -> None:
        self._store = db
        self._clock = clock
        self._base = base.rstrip("/")
        self._poked = asyncio.Event()

    async def follow(self, area: Area | None) -> None:
        await self._store.write(_follow, area)
        self._poked.set()

    async def read_now(self) -> None:
        area, read_at = await self._store.read(_area)
        if area is None:
            await self._store.write(_show, None)
            return
        params: dict[str, str | int | float] = {
            "latitude": area.latitude,
            "longitude": area.longitude,
            "current": "temperature_2m,weather_code,is_day",
            "daily": "sunset",
            "timezone": "auto",
            "forecast_days": 1,
        }
        try:
            async with httpx.AsyncClient(timeout=weather_deadline) as client:
                answer = await client.get(f"{self._base}/v1/forecast", params=params)
            found = _ambient(answer.json(), area.name) if answer.is_success else None
            reason = f"Open-Meteo answered {answer.status_code}"
        except (httpx.HTTPError, ValueError) as failed:
            found, reason = None, str(failed) or type(failed).__name__
        if found is not None:
            await self._store.write(_show, found)
            return
        log.info("The weather couldn't be read: %s", reason)
        if read_at is not None and self._clock.now() - read_at > stale_after:
            await self._store.write(_show, None)

    async def watch_forever(self) -> None:
        while True:
            await self.read_now()
            poked = asyncio.ensure_future(self._poked.wait())
            resting = asyncio.ensure_future(self._clock.sleep_until(self._clock.now() + every))
            try:
                await asyncio.wait({poked, resting}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for waiting in (poked, resting):
                    waiting.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await waiting
            self._poked.clear()
