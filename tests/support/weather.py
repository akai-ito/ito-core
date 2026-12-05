"""A stand-in for Open-Meteo's forecast API: the weather now and today's sunset, as it answers."""

from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route


class FakeWeather:
    """Answers /v1/forecast with the weather set here, and remembers what was asked."""

    def __init__(self) -> None:
        self.temperature = 9.4
        self.code = 61
        self.asked: list[dict[str, str]] = []
        self.app = Starlette(routes=[Route("/v1/forecast", self._forecast)])

    async def _forecast(self, request: Request) -> JSONResponse:
        self.asked.append(dict(request.query_params))
        body: dict[str, Any] = {
            "utc_offset_seconds": 0,
            "current": {"temperature_2m": self.temperature, "weather_code": self.code, "is_day": 1},
            "daily": {"sunset": ["2026-12-04T15:53"]},
        }
        return JSONResponse(body)
