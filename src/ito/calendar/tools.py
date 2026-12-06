from collections.abc import Awaitable
from datetime import datetime
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ito.calendar.calendar import Calendars
from ito.calendar.models import Activity, BlockKind, CalendarItem, EventEdit, Guess
from ito.core.problems import ItoError

Uid = Annotated[str, Field(description="The event's uid, from calendar_events or what's in mind.")]


async def _run[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except ItoError as failed:
        raise ToolError(failed.title) from failed


def _line(item: CalendarItem) -> str:
    where = f" at {item.location}" if item.location else ""
    kind = f", your {item.block}" if item.block else ""
    span = f"{item.start.isoformat()} to {item.end.isoformat()}"
    return f"- {item.uid}: {item.title}{where}, {span} ({item.calendar.name}{kind})"


def register(tools: MCPServer, calendars: Calendars) -> None:
    @tools.tool()
    async def calendar_events(start: datetime, end: datetime) -> str:
        """List the events on every calendar between two instants, with their uids."""
        found = await _run(calendars.events(start, end))
        return "\n".join(_line(e) for e in found) or "Nothing on their calendars then."

    @tools.tool()
    async def add_event(
        title: str,
        start: datetime,
        end: datetime,
        location: str | None = None,
        note: Annotated[str | None, Field(description="Where it came from.")] = None,
        kumo: Annotated[
            bool, Field(description="On your own calendar: a block or travel.")
        ] = False,
        hold: Annotated[bool, Field(description="A proposed time held on your calendar.")] = False,
    ) -> str:
        """Add a confirmed commitment to their calendar, or with kumo a block on yours.

        With hold, a proposed time held on your calendar; delete the hold once it's settled.
        """
        block = BlockKind.HOLD if hold else (BlockKind.PLAN if kumo else None)
        added = await _run(calendars.add(title, start, end, location, note, block))
        return f"Added {added.uid}."

    @tools.tool()
    async def change_event(
        uid: Uid,
        title: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        location: str | None = None,
    ) -> str:
        """Move or rename an event by its uid, on any day. Only yours, or ones they asked about."""
        edit = EventEdit(title=title, start=start, end=end, location=location)
        changed = await _run(calendars.change(uid, edit))
        return f"{changed.title} is {changed.start.isoformat()} to {changed.end.isoformat()} now."

    @tools.tool()
    async def delete_event(uid: Uid) -> str:
        """Remove an event by its uid, such as a hold or a block that's no longer needed."""
        await _run(calendars.delete(uid))
        return f"Removed {uid}."

    @tools.tool()
    async def plan_block(
        kind: Literal["plan", "guess"],
        title: str,
        start: datetime,
        end: datetime,
        activity: Literal[
            "working", "building", "training", "people", "studying", "chilling", "other"
        ],
        why: Annotated[str | None, Field(description="Why, in a line.")] = None,
        motion: Annotated[str | None, Field(description="The thing in motion it serves.")] = None,
        overlap_reason: Annotated[
            str | None, Field(description="When it's meant to stand beside what it overlaps.")
        ] = None,
    ) -> str:
        """Put a soft block on your own calendar as part of your picture of their day.

        Kind plan for what you plan or agree with them (the run from their training block,
        interview prep, a proper meal); kind guess for your guess at what they'll be doing. They
        see both in Coming up and iOS Calendar, guesses marked, and can correct a guess. It's
        refused if it overlaps anything, unless you say why both stand.
        """
        guess = Guess(activity=Activity(activity), why=why)
        block = await _run(
            calendars.add(
                title, start, end, None, why, BlockKind(kind), guess, motion, overlap_reason
            )
        )
        return f"Put {block.uid} on your calendar."

    @tools.tool()
    async def correct_guess(
        uid: Uid,
        right: Annotated[bool, Field(description="Your guess was right.")] = False,
        activity: Literal[
            "working", "building", "training", "people", "studying", "chilling", "other"
        ]
        | None = None,
        text: Annotated[str | None, Field(description="A few words for something else.")] = None,
    ) -> str:
        """Answer your guess on your calendar with what they say they're really doing.

        It becomes theirs rather than a guess, and teaches your next guesses.
        """
        given = None if right or activity is None else Activity(activity)
        corrected = await _run(calendars.correct(uid, given, text))
        return f"{corrected.title} is theirs now."
