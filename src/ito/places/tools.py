import datetime as dt
from collections.abc import Awaitable
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ito.core.problems import ItoError
from ito.places.models import VisitEdit
from ito.places.places import Places


async def _run[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except ItoError as failed:
        raise ToolError(failed.title) from failed


def _day(text: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        message = f"{text} isn't a day, such as 2026-12-04."
        raise ToolError(message) from None


def register(tools: MCPServer, places: Places) -> None:
    @tools.tool()
    async def where_was_i(day: Annotated[str, Field(description="YYYY-MM-DD")]) -> str:
        """Where they were on a day, from their phone: places with arrive and leave, and moves."""
        return await _run(places.where_was_i(_day(day)))

    @tools.tool()
    async def time_at_places(start: str, end: str) -> str:
        """How much time they spent at each place over a range of days, most first, and trips."""
        found = await _run(places.listed(_day(start), _day(end)))
        trips = await _run(places.trips(_day(start), _day(end)))
        lines = [
            f"- {p.id} {p.name or p.apple_name or '(unnamed)'}: {p.hours} h, {p.visits} visits"
            for p in found[:30]
        ]
        lines += [f"Trip {t.start} to {t.end}: {', '.join(t.cities) or 'away'}" for t in trips]
        return "\n".join(lines) or "Nothing then."

    @tools.tool()
    async def list_places() -> str:
        """Every place their visits gathered into, most time first, with ids for unnamed ones."""
        found = await _run(places.listed(None, None))
        lines = [
            f"- {p.id} {p.name or p.apple_name or '(unnamed)'} "
            f"({p.kind}{', home' if p.home else ''}): {p.hours} h, {p.visits} visits"
            + ("" if p.guess is None else f"; the map suggests {p.guess.name}, to confirm")
            for p in found
        ]
        return "\n".join(lines) or "No places yet."

    @tools.tool()
    async def name_place(
        place: str, name: Annotated[str, Field(description="As they'd say it.")]
    ) -> str:
        """Name a place you couldn't name, once what they wrote or their calendar makes it plain.

        Only when you're sure; when it's only likely, ask with add_question. Never for a place
        they named.
        """
        named = await _run(places.name(place, name))
        return f"{named.id} is {named.name} now."

    @tools.tool()
    async def settle_visit(
        visit: str, place: Annotated[str, Field(description="Which of its places it was.")]
    ) -> str:
        """Settle a visit that could have been one of several places, from what you know (#243)."""
        moved = await _run(places.move_visit(visit, VisitEdit(place=place)))
        return f"Visit {moved.id} was at {moved.place}."
